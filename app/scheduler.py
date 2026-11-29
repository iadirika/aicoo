"""The daily rhythm, in Lagos time. Weekdays only unless stated."""
from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler

from .config import settings
from .coo import COO
from .reports import daily_brief, scorecard

log = logging.getLogger("ai_coo.scheduler")


def _safe(name, fn):
    def run():
        try:
            log.info("%s: %s", name, fn())
        except Exception:
            log.exception("%s failed", name)
    return run


def send_to_leaders(coo: COO, text: str) -> int:
    """Send a report to the CEO and to everyone marked as manager or ops champion."""
    sent = 0
    for p in coo.directory.by_id.values():
        if p.role in ("executive", "ops_champion") and p.phone:
            coo.msg.send_text(p.phone, text)
            sent += 1
    return sent


def start_scheduler(coo: COO) -> BackgroundScheduler:
    s = BackgroundScheduler(timezone=settings.tz)
    wk = "mon-fri"
    s.add_job(_safe("refresh directory", coo.refresh), "cron", day_of_week=wk, hour=6, minute=30)
    s.add_job(_safe("daily brief", lambda: send_to_leaders(coo, daily_brief(coo))),
              "cron", day_of_week=wk, hour=settings.brief_hour, minute=0)
    s.add_job(_safe("ask for missing dates", coo.ask_for_missing_dates), "cron", day_of_week=wk, hour=9, minute=0)
    s.add_job(_safe("evening chase", coo.evening_chase), "cron", day_of_week=wk, hour=settings.chase_hour, minute=0)
    s.add_job(_safe("escalation sweep", coo.escalation_sweep), "cron", day_of_week=wk,
              hour=f"{settings.workday_start_hour}-{settings.workday_end_hour - 1}", minute="*/15")
    s.add_job(_safe("weekly scorecard", lambda: send_to_leaders(coo, scorecard(coo))),
              "cron", day_of_week="mon", hour=8, minute=0)
    s.start()
    return s
