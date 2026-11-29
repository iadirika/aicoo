"""The AI COO's day-to-day work: check-ins, replies, chasing and escalation."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timezone

from . import escalation as esc
from .config import settings
from .messaging import Messenger, normalise_phone
from .odoo import Odoo
from .store import Store, utcnow

log = logging.getLogger("ai_coo")

CHECKIN_CHOICES = [("done", "Done"), ("on_track", "On track"), ("blocked", "Blocked"),
                   ("need_time", "Need more time")]


def parse_odoo_dt(value: str | bool | None) -> datetime | None:
    if not value:
        return None
    return datetime.strptime(value[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)


def local_date(dt: datetime) -> str:
    return dt.astimezone(settings.tz).strftime("%a %d %b")


@dataclass
class Person:
    id: int
    name: str
    user_id: int | None
    phone: str
    manager_id: int | None
    can_assign: bool
    role: str

    @property
    def first_name(self) -> str:
        return self.name.split()[0]


class Directory:
    """Who is who, loaded from Odoo employees."""

    def __init__(self, employees: list[dict]):
        self.by_id: dict[int, Person] = {}
        for e in employees:
            p = Person(e["id"], e["name"], e["user_id"][0] if e.get("user_id") else None,
                       normalise_phone(e.get("mobile_phone") or ""),
                       e["parent_id"][0] if e.get("parent_id") else None,
                       bool(e.get("x_can_assign")), e.get("x_system_role") or "staff")
            self.by_id[p.id] = p
        self.by_user = {p.user_id: p for p in self.by_id.values() if p.user_id}
        self.by_phone = {p.phone: p for p in self.by_id.values() if p.phone}

    def manager_of(self, p: Person) -> Person | None:
        return self.by_id.get(p.manager_id) if p.manager_id else None

    def ceo(self) -> Person | None:
        return next((p for p in self.by_id.values() if p.role == "executive" and not p.manager_id), None)

    def owner_of(self, task: dict) -> Person | None:
        users = task.get("user_ids") or []
        return self.by_user.get(users[0]) if users else None


class COO:
    def __init__(self, odoo: Odoo, store: Store, messenger: Messenger):
        self.odoo, self.store, self.msg = odoo, store, messenger
        self._dir: Directory | None = None

    @property
    def directory(self) -> Directory:
        if self._dir is None:
            self._dir = Directory(self.odoo.employees())
        return self._dir

    def refresh(self) -> None:
        self._dir = None

    # ---- outbound ----------------------------------------------------------
    def send_checkin(self, task: dict, now: datetime | None = None) -> int | None:
        owner = self.directory.owner_of(task)
        if not owner or not owner.phone:
            log.warning("No owner phone for task %s", task["id"])
            return None
        due = parse_odoo_dt(task.get("date_deadline"))
        due_txt = f" (due {local_date(due)})" if due else ""
        text = f"Hi {owner.first_name}, quick check-in on: *{task['name']}*{due_txt}. How is it going?"
        req = self.store.open_request(owner.id, owner.phone, "checkin", task["id"], now)
        self.msg.send_choices(owner.phone, text, [(f"{cid}:{task['id']}:{req}", t) for cid, t in CHECKIN_CHOICES])
        return req

    def ask_new_date(self, task: dict, now: datetime | None = None) -> int | None:
        owner = self.directory.owner_of(task)
        if not owner or not owner.phone or self.store.open_for(owner.id, task["id"]):
            return None
        orig = task.get("x_original_deadline") or "an earlier date"
        req = self.store.open_request(owner.id, owner.phone, "new_date", task["id"], now)
        self.msg.send_text(owner.phone,
                           f"Hi {owner.first_name}, *{task['name']}* was due {orig}. "
                           f"What date will it be done? Reply with a date, e.g. 'Friday' or '4 Dec'.")
        return req

    def notify_assignment(self, task_id: int, task_name: str, owner: Person, by: Person, due: date) -> None:
        req = self.store.open_request(owner.id, owner.phone, "assignment", task_id)
        self.msg.send_choices(owner.phone,
                              f"Hi {owner.first_name}, {by.name} has assigned you: *{task_name}*, "
                              f"due {due.strftime('%a %d %b')}. Can you confirm?",
                              [(f"accept:{task_id}:{req}", "Confirmed"), (f"need_time:{task_id}:{req}", "Need more time")])

    # ---- inbound -----------------------------------------------------------
    def person_for_phone(self, phone: str) -> Person | None:
        return self.directory.by_phone.get(normalise_phone(phone))

    def on_message_received(self, person: Person, at: datetime | None = None) -> None:
        """Any reply counts as acknowledgement of everything that person was asked."""
        self.store.acknowledge(person.id, at)
        self.store.log("inbound", employee_id=person.id)

    def handle_choice(self, person: Person, choice_id: str, at: datetime | None = None) -> str:
        at = at or utcnow()
        self.on_message_received(person, at)
        try:
            action, task_id, req_id = choice_id.split(":")
            task_id, req_id = int(task_id), int(req_id)
        except ValueError:
            return "Sorry, I didn't catch that. Please reply in words and I'll sort it out."
        stamp = at.strftime("%Y-%m-%d %H:%M:%S")
        vals = {"x_last_update_at": stamp, "x_last_checkin": action if action != "accept" else "on_track",
                "x_missed_checkins": 0}
        if action == "accept":
            vals["x_acknowledged_at"] = stamp
            reply = "Thanks, noted."
        elif action == "done":
            self.odoo.set_stage(task_id, "Done")
            reply = "Brilliant, marked as done. Thank you."
        elif action == "on_track":
            reply = "Great, thanks for the update."
        elif action == "blocked":
            self.odoo.set_stage(task_id, "Blocked")
            reply = "Thanks. What is blocking it, and who can unblock it? Reply in a sentence and I'll log it."
        elif action == "need_time":
            reply = "Understood. What date can it be done by? Reply with a date, e.g. 'Friday' or '4 Dec'."
        else:
            return "Sorry, I didn't catch that."
        self.odoo.write_task(task_id, vals)
        self.odoo.post_note(task_id, f"AI COO: {person.name} replied '{action.replace('_', ' ')}'.")
        if action != "need_time":
            self.store.resolve(req_id, action, at)
        return reply

    def set_new_date(self, person: Person, task_id: int, new_date: date, at: datetime | None = None) -> str:
        at = at or utcnow()
        self.odoo.write_task(task_id, {"date_deadline": f"{new_date.isoformat()} 16:00:00",
                                       "x_needs_new_date": False, "x_escalation_level": "0",
                                       "x_last_update_at": at.strftime("%Y-%m-%d %H:%M:%S")})
        self.odoo.post_note(task_id, f"AI COO: {person.name} set a new deadline of {new_date:%d %b %Y}.")
        for r in self.store.open_for(person.id, task_id):
            self.store.resolve(r.id, f"new_date:{new_date.isoformat()}", at)
        return f"Thanks, the new deadline is {new_date:%a %d %b}."

    # ---- scheduled work ----------------------------------------------------
    def evening_chase(self, now: datetime | None = None) -> int:
        """5pm: check in on every open task with no update today."""
        now = now or utcnow()
        today = now.astimezone(settings.tz).date()
        sent = 0
        for t in self.odoo.open_tasks():
            if t.get("x_needs_new_date"):
                continue
            last = parse_odoo_dt(t.get("x_last_update_at"))
            if last and last.astimezone(settings.tz).date() == today:
                continue
            owner = self.directory.owner_of(t)
            if owner and self.store.open_for(owner.id, t["id"]):
                for r in self.store.open_for(owner.id, t["id"]):
                    if r.kind == "checkin" and not r.acked_at:
                        self.store.close_unanswered(r.id)
                        self.odoo.write_task(t["id"], {"x_missed_checkins": int(t.get("x_missed_checkins") or 0) + 1,
                                                       "x_last_checkin": "no_reply"})
            if self.send_checkin(t, now):
                sent += 1
        return sent

    def ask_for_missing_dates(self, now: datetime | None = None) -> int:
        return sum(1 for t in self.odoo.open_tasks() if t.get("x_needs_new_date") and self.ask_new_date(t, now))

    def escalation_sweep(self, now: datetime | None = None) -> list[str]:
        """Every 15 minutes in working hours: move unanswered requests and late tasks up the ladders."""
        now = now or utcnow()
        done: list[str] = []
        d = self.directory
        for r in self.store.open_requests():
            step = esc.message_step(r, now)
            person = d.by_id.get(r.employee_id)
            if not step or not person:
                continue
            if step == esc.NUDGE:
                self.msg.send_text(person.phone, f"Hi {person.first_name}, a reminder: I'm waiting for your reply "
                                                 f"above. One tap is enough.")
                self.store.set_level(r.id, 1)
            elif step == esc.CALL:
                self.msg.place_call(person.phone, f"Hello {person.first_name}. This is the NativeTalk AI COO. "
                                                  f"You have an unanswered request on WhatsApp. Please reply now.",
                                    ref=f"req:{r.id}")
                self.store.set_level(r.id, 2)
            elif step == esc.TELL_MANAGER:
                mgr = d.manager_of(person)
                if mgr and mgr.phone:
                    self.msg.send_text(mgr.phone, f"Heads up: {person.name} has not replied today to a request from "
                                                  f"the AI COO, despite a reminder and a call.")
                self.store.set_level(r.id, 3)
            self.store.log(f"message_{step}", employee_id=r.employee_id, task_id=r.task_id)
            done.append(f"{step}:{person.name}")

        for t in self.odoo.open_tasks():
            deadline = parse_odoo_dt(t.get("date_deadline"))
            level = esc.task_step(t, now, deadline)
            owner = d.owner_of(t)
            if level is None or not owner:
                continue
            late = f"*{t['name']}* (due {local_date(deadline)})"
            if level >= 1 and owner.phone:
                self.msg.send_text(owner.phone, f"Hi {owner.first_name}, {late} is now overdue. "
                                                f"Please update it or give a new date.")
            if level >= 3:
                mgr = d.manager_of(owner)
                if mgr and mgr.phone:
                    self.msg.send_text(mgr.phone, f"Overdue in your team: {late}, owned by {owner.name}.")
            if level >= 4:
                ceo = d.ceo()
                if ceo and ceo.phone and ceo.id != owner.manager_id:
                    self.msg.send_text(ceo.phone, f"Escalation: {late}, owned by {owner.name}, is well overdue.")
            self.odoo.write_task(t["id"], {"x_escalation_level": str(level)})
            self.odoo.post_note(t["id"], f"AI COO: escalation level {level} ({esc_label(level)}).")
            done.append(f"task{level}:{t['id']}")
        return done


def esc_label(level: int) -> str:
    return {1: "owner nudged", 2: "owner called", 3: "manager told", 4: "CEO told"}.get(level, "none")
