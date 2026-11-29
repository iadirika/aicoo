from datetime import date, datetime, timedelta, timezone

import pytest

from app import escalation as esc
from app.agent import Agent
from app.coo import COO
from app.messaging import LogMessenger, normalise_phone
from app.reports import daily_brief, scorecard
from app.server import quick_date
from app.store import Store
from app.workhours import working_days_late, working_hours_between

LAGOS = timezone(timedelta(hours=1))


def at(y, m, d, h, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=LAGOS).astimezone(timezone.utc)


def odoo_dt(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class FakeOdoo:
    def __init__(self):
        self.stages = {"To do": 1, "In progress": 2, "Blocked": 3, "Waiting on others": 4, "Done": 5}
        self.emps = [
            dict(id=1, name="Ifeanyi Adirika", user_id=[2, "x"], parent_id=False, mobile_phone="+2348000000001",
                 x_system_role="executive", x_can_assign=True),
            dict(id=10, name="Esther Ukachi", user_id=[20, "x"], parent_id=[1, "x"], mobile_phone="0800 000 0002",
                 x_system_role="manager", x_can_assign=True),
            dict(id=11, name="Joseph Olorunmeyan", user_id=[21, "x"], parent_id=[10, "x"],
                 mobile_phone="234 800 000 0003", x_system_role="staff", x_can_assign=False),
        ]
        self.tasks = {}
        self.notes = []
        self.next_id = 100

    def add_task(self, name, owner_uid, deadline, stage="To do", **extra):
        self.next_id += 1
        t = dict(id=self.next_id, name=name, user_ids=[owner_uid], date_deadline=odoo_dt(deadline),
                 stage_id=[self.stages[stage], stage], project_id=[1, "Infrastructure"], priority="0",
                 x_escalation_level="0", x_missed_checkins=0, x_needs_new_date=False, x_last_update_at=False)
        t.update(extra)
        self.tasks[t["id"]] = t
        return t

    def employees(self):
        return self.emps

    def open_tasks(self):
        return [dict(t) for t in self.tasks.values() if t["stage_id"][1] != "Done"]

    def tasks_closed_between(self, s, e):
        return [dict(t) for t in self.tasks.values() if t["stage_id"][1] == "Done"]

    def projects(self):
        return [{"id": 1, "name": "Infrastructure"}]

    def write_task(self, tid, vals):
        self.tasks[tid].update(vals)

    def set_stage(self, tid, name):
        self.tasks[tid]["stage_id"] = [self.stages[name], name]

    def post_note(self, tid, body):
        self.notes.append((tid, body))

    def create_task(self, **kw):
        t = self.add_task(kw["name"], kw["owner_user_id"], at(kw["deadline"].year, kw["deadline"].month,
                                                               kw["deadline"].day, 17))
        return t["id"]


@pytest.fixture
def env(tmp_path):
    odoo, msg = FakeOdoo(), LogMessenger()
    return odoo, msg, COO(odoo, Store(str(tmp_path / "t.db")), msg)


def test_phone_normalisation():
    assert normalise_phone("0800 000 0002") == "+2348000000002"
    assert normalise_phone("234 800 000 0003") == "+2348000000003"


def test_working_hours_skip_nights_and_weekends():
    # Friday 4pm to Monday 10am = 2h Friday + 2h Monday
    assert working_hours_between(at(2026, 12, 4, 16), at(2026, 12, 7, 10)) == pytest.approx(4)
    assert working_days_late(at(2026, 12, 4, 17), at(2026, 12, 7, 9)) == 1  # Fri -> Mon


def test_message_ladder(env):
    odoo, msg, coo = env
    t = odoo.add_task("Lock down server", 21, at(2026, 12, 10, 17))
    coo.send_checkin(t, at(2026, 12, 2, 9))
    assert msg.sent[-1]["to"] == "+2348000000003" and len(msg.sent[-1]["choices"]) == 4
    assert coo.escalation_sweep(at(2026, 12, 2, 10)) == []                 # 1h: nothing yet
    assert coo.escalation_sweep(at(2026, 12, 2, 11, 5)) == ["nudge:Joseph Olorunmeyan"]
    assert coo.escalation_sweep(at(2026, 12, 2, 13, 5)) == ["call:Joseph Olorunmeyan"]
    assert msg.sent[-1]["type"] == "call"
    assert coo.escalation_sweep(at(2026, 12, 2, 17, 15)) == ["tell_manager:Joseph Olorunmeyan"]
    assert msg.sent[-1]["to"] == "+2348000000002"  # Esther, his manager


def test_reply_stops_the_ladder_and_updates_odoo(env):
    odoo, msg, coo = env
    t = odoo.add_task("Fix DID renewals", 21, at(2026, 12, 10, 17))
    req = coo.send_checkin(t, at(2026, 12, 2, 9))
    joseph = coo.person_for_phone("+2348000000003")
    reply = coo.handle_choice(joseph, f"blocked:{t['id']}:{req}", at(2026, 12, 2, 9, 20))
    assert "blocking" in reply
    assert odoo.tasks[t["id"]]["stage_id"][1] == "Blocked"
    assert odoo.tasks[t["id"]]["x_last_checkin"] == "blocked"
    assert coo.escalation_sweep(at(2026, 12, 2, 15)) == []


def test_task_ladder_and_needs_new_date(env):
    odoo, msg, coo = env
    late = odoo.add_task("Move CRM to Vercel", 21, at(2026, 11, 30, 17))
    flagged = odoo.add_task("Old task", 21, at(2026, 11, 25, 17), x_needs_new_date=True)
    out = coo.escalation_sweep(at(2026, 12, 1, 9))           # 1 working day late
    assert f"task1:{late['id']}" in out and f"task1:{flagged['id']}" not in out
    out = coo.escalation_sweep(at(2026, 12, 3, 9))           # 3 working days late
    assert f"task3:{late['id']}" in out
    assert any(m["to"] == "+2348000000002" and "Overdue in your team" in m["text"] for m in msg.sent)
    assert coo.escalation_sweep(at(2026, 12, 3, 9, 15)) == []  # not repeated


def test_new_date_flow(env):
    odoo, msg, coo = env
    t = odoo.add_task("Old task", 21, at(2026, 11, 25, 17), x_needs_new_date=True, x_original_deadline="2026-11-25")
    assert coo.ask_for_missing_dates(at(2026, 12, 1, 9)) == 1
    assert coo.ask_for_missing_dates(at(2026, 12, 1, 9, 5)) == 0  # does not ask twice
    joseph = coo.person_for_phone("+2348000000003")
    d = quick_date("Friday", date(2026, 12, 1))
    assert d == date(2026, 12, 4)
    coo.set_new_date(joseph, t["id"], d)
    assert odoo.tasks[t["id"]]["x_needs_new_date"] is False
    assert quick_date("4 Dec", date(2026, 12, 1)) == date(2026, 12, 4)


def test_evening_chase_counts_missed_checkins(env):
    odoo, msg, coo = env
    t = odoo.add_task("Report AI usage", 21, at(2026, 12, 10, 17))
    assert coo.evening_chase(at(2026, 12, 1, 17)) == 1
    assert coo.evening_chase(at(2026, 12, 2, 17)) == 1
    assert odoo.tasks[t["id"]]["x_missed_checkins"] == 1
    assert odoo.tasks[t["id"]]["x_last_checkin"] == "no_reply"


def test_brief_and_scorecard(env):
    odoo, msg, coo = env
    odoo.add_task("Overdue one", 21, at(2026, 11, 30, 17))
    odoo.add_task("Due today", 20, at(2026, 12, 2, 17))
    odoo.add_task("Stuck", 21, at(2026, 12, 9, 17), stage="Blocked")
    brief = daily_brief(coo, at(2026, 12, 2, 7))
    assert "Overdue: 1" in brief and "Due today: 1" in brief and "Blocked: 1" in brief
    assert "Joseph Olorunmeyan (2)" in brief
    card = scorecard(coo, at(2026, 12, 7, 8))
    assert "Joseph Olorunmeyan" in card


def test_agent_permissions(env):
    odoo, msg, coo = env
    agent = Agent(coo, client=object())
    joseph = coo.person_for_phone("+2348000000003")
    esther = coo.person_for_phone("+2348000000002")
    r = agent.run_tool(joseph, "create_task", dict(title="x", owner_name="Esther", deadline="2026-12-10",
                                                   project_name="Infra"))
    assert "not set up to assign" in r["error"]
    r = agent.run_tool(esther, "create_task", dict(title="Rotate keys", owner_name="Joseph", deadline="2026-12-10",
                                                   project_name="Infra"))
    assert r["ok"] and msg.sent[-1]["to"] == "+2348000000003"
    t = odoo.add_task("Esther's own", 20, at(2026, 12, 10, 17))
    r = agent.run_tool(joseph, "update_task", dict(task_id=t["id"], status="Done"))
    assert "Only the owner" in r["error"]
