"""Daily 7am brief and Monday scorecard, built straight from Odoo and the request log.
Figures are counted in code, never estimated by the AI."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta

from .config import settings
from .coo import COO, local_date, parse_odoo_dt
from .store import utcnow


def daily_brief(coo: COO, now: datetime | None = None) -> str:
    now = now or utcnow()
    local = now.astimezone(settings.tz)
    today = local.date()
    tasks = coo.odoo.open_tasks()
    d = coo.directory

    def owner(t):
        p = d.owner_of(t)
        return p.name if p else "no owner"

    due_today, overdue, blocked, no_date = [], [], [], []
    for t in tasks:
        dl = parse_odoo_dt(t.get("date_deadline"))
        stage = t["stage_id"][1] if t.get("stage_id") else ""
        if t.get("x_needs_new_date"):
            no_date.append(t)
        elif dl and dl.astimezone(settings.tz).date() == today:
            due_today.append(t)
        elif dl and dl < now:
            overdue.append(t)
        if stage == "Blocked":
            blocked.append(t)

    start = (local - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    finished = coo.odoo.tasks_closed_between(start, start + timedelta(days=1))

    lines = [f"*NativeTalk brief, {local:%a %d %b}*",
             f"Open tasks: {len(tasks)}. Due today: {len(due_today)}. Overdue: {len(overdue)}. "
             f"Blocked: {len(blocked)}. Finished yesterday: {len(finished)}."]
    if no_date:
        lines.append(f"Waiting for a new date: {len(no_date)}.")

    def section(title, items, limit=8):
        if not items:
            return
        lines.append(f"\n*{title}*")
        for t in items[:limit]:
            dl = parse_odoo_dt(t.get("date_deadline"))
            lines.append(f"- {t['name']} ({owner(t)}{', due ' + local_date(dl) if dl else ''})")
        if len(items) > limit:
            lines.append(f"- and {len(items) - limit} more")

    section("Overdue", sorted(overdue, key=lambda t: t["date_deadline"]))
    section("Blocked", blocked)
    section("Due today", due_today)

    load = defaultdict(int)
    for t in tasks:
        load[owner(t)] += 1
    top = sorted(load.items(), key=lambda kv: -kv[1])[:3]
    lines.append("\n*Heaviest load:* " + ", ".join(f"{n} ({c})" for n, c in top))
    return "\n".join(lines)


def scorecard(coo: COO, now: datetime | None = None, days: int = 7) -> str:
    """Per person, last 7 days: average time to respond, missed check-ins, on-time completion, overdue now."""
    now = now or utcnow()
    start = now - timedelta(days=days)
    d = coo.directory
    resp_mins, missed = defaultdict(list), defaultdict(int)
    for r in coo.store.requests_between(start, now):
        if r.acked_at:
            resp_mins[r.employee_id].append((r.acked_at - r.sent_at).total_seconds() / 60)
        elif r.closed:
            missed[r.employee_id] += 1
    on_time, closed = defaultdict(int), defaultdict(int)
    for t in coo.odoo.tasks_closed_between(start, now):
        p = d.owner_of(t)
        if not p:
            continue
        closed[p.id] += 1
        dl, fin = parse_odoo_dt(t.get("date_deadline")), parse_odoo_dt(t.get("date_last_stage_update"))
        if dl and fin and fin <= dl:
            on_time[p.id] += 1
    overdue = defaultdict(int)
    for t in coo.odoo.open_tasks():
        dl, p = parse_odoo_dt(t.get("date_deadline")), d.owner_of(t)
        if p and dl and dl < now and not t.get("x_needs_new_date"):
            overdue[p.id] += 1

    rows = []
    for p in d.by_id.values():
        if p.role == "executive":
            continue
        avg = sum(resp_mins[p.id]) / len(resp_mins[p.id]) if resp_mins[p.id] else None
        if avg is None and not missed[p.id] and not closed[p.id] and not overdue[p.id]:
            continue
        rows.append((p.name, avg, missed[p.id], closed[p.id], on_time[p.id], overdue[p.id]))
    rows.sort(key=lambda r: (-(r[5]), -(r[2]), r[1] or 0))
    out = [f"*Weekly scorecard to {now.astimezone(settings.tz):%a %d %b}*",
           "Name: avg reply time | missed check-ins | done on time | overdue now"]
    for name, avg, miss, done, ontime, od in rows:
        avg_txt = f"{avg:.0f} min" if avg is not None else "n/a"
        out.append(f"- {name}: {avg_txt} | {miss} | {ontime}/{done} | {od}")
    if len(out) == 2:
        out.append("No activity recorded yet.")
    return "\n".join(out)
