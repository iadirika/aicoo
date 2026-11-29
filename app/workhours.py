"""Working-hours arithmetic, so response clocks only run during the working day."""
from __future__ import annotations

from datetime import datetime, timedelta

from .config import settings


def is_working_time(t: datetime) -> bool:
    t = t.astimezone(settings.tz)
    return (t.weekday() in settings.workdays
            and settings.workday_start_hour <= t.hour < settings.workday_end_hour)


def working_hours_between(start: datetime, end: datetime) -> float:
    """Working hours elapsed between two moments (time zone aware)."""
    if end <= start:
        return 0.0
    start, end = start.astimezone(settings.tz), end.astimezone(settings.tz)
    total = 0.0
    day = start.replace(hour=0, minute=0, second=0, microsecond=0)
    while day <= end:
        if day.weekday() in settings.workdays:
            open_ = day.replace(hour=settings.workday_start_hour)
            close = day.replace(hour=settings.workday_end_hour)
            lo, hi = max(open_, start), min(close, end)
            if hi > lo:
                total += (hi - lo).total_seconds() / 3600
        day += timedelta(days=1)
    return total


def working_days_late(deadline: datetime, now: datetime) -> int:
    """Whole working days since the deadline passed (0 if not yet late)."""
    if now <= deadline:
        return 0
    d, n = deadline.astimezone(settings.tz).date(), now.astimezone(settings.tz).date()
    days, cur = 0, d
    while cur < n:
        cur += timedelta(days=1)
        if cur.weekday() in settings.workdays:
            days += 1
    return days


def is_end_of_day(now: datetime) -> bool:
    now = now.astimezone(settings.tz)
    return now.hour >= settings.workday_end_hour - 1
