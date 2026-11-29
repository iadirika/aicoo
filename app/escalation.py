"""The escalation ladders, as plain decisions with no side effects (easy to test).

Message ladder (a request nobody has acknowledged):
    2 working hours -> second nudge on WhatsApp
    4 working hours -> automated phone call through NativeTalk voice
    end of the working day -> the person's manager is told

Task ladder (a task past its deadline):
    1 working day late -> owner nudged
    3 working days late -> manager told
    7 working days late, or critical and 1 day late -> CEO told
Tasks marked "Needs new date" skip the task ladder; the owner is asked for a date instead.
"""
from __future__ import annotations

from datetime import datetime

from .config import settings
from .store import Request
from .workhours import is_end_of_day, working_days_late, working_hours_between

NUDGE, CALL, TELL_MANAGER = "nudge", "call", "tell_manager"
TASK_LEVEL = {"0": 0, "1": 1, "2": 2, "3": 3, "4": 4}


def message_step(req: Request, now: datetime) -> str | None:
    if req.acked_at or req.closed:
        return None
    hours = working_hours_between(req.sent_at, now)
    if req.level == 0 and hours >= settings.ack_nudge_after_hours:
        return NUDGE
    if req.level == 1 and hours >= settings.ack_call_after_hours:
        return CALL
    if req.level == 2 and is_end_of_day(now):
        return TELL_MANAGER
    return None


def task_target_level(deadline: datetime, critical: bool, now: datetime) -> int:
    late = working_days_late(deadline, now)
    if late <= 0:
        return 0
    if late >= settings.overdue_ceo_days or (critical and late >= 1):
        return 4
    if late >= settings.overdue_manager_days:
        return 3
    if late >= settings.overdue_nudge_days:
        return 1
    return 0


def task_step(task: dict, now: datetime, deadline: datetime | None) -> int | None:
    """Return the new escalation level to act on, or None if nothing to do."""
    if task.get("x_needs_new_date") or not deadline:
        return None
    current = TASK_LEVEL.get(str(task.get("x_escalation_level") or "0"), 0)
    target = task_target_level(deadline, task.get("priority") == "1", now)
    return target if target > current else None
