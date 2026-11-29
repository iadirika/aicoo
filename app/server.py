"""Web server: receives WhatsApp messages and call results from NativeTalk, and runs the schedule.

Run: uvicorn app.server:app --host 0.0.0.0 --port 8080
"""
from __future__ import annotations

import logging
import re
from contextlib import asynccontextmanager
from datetime import date, timedelta

from fastapi import FastAPI, Header, HTTPException, Request

from .agent import Agent
from .config import settings
from .coo import COO
from .messaging import get_messenger
from .odoo import Odoo
from .scheduler import start_scheduler
from .store import Store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("ai_coo.server")

coo = COO(Odoo(), Store(), get_messenger())
agent = Agent(coo)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    sched = start_scheduler(coo)
    yield
    sched.shutdown()


app = FastAPI(title="NativeTalk AI COO", lifespan=lifespan)


def _check(secret: str | None):
    if settings.webhook_secret and secret != settings.webhook_secret:
        raise HTTPException(status_code=401, detail="bad secret")


def parse_inbound(payload: dict) -> tuple[str, str | None, str | None]:
    """Return (phone, text, choice_id). TODO(NativeTalk): map to the real payload shape."""
    phone = payload.get("from") or payload.get("phone") or ""
    text = payload.get("text") if isinstance(payload.get("text"), str) else (payload.get("text") or {}).get("body")
    choice = payload.get("button_id") or payload.get("list_reply_id") or (
        (payload.get("interactive") or {}).get("button_reply", {}).get("id")
        or (payload.get("interactive") or {}).get("list_reply", {}).get("id"))
    return phone, text, choice


DATE_ONLY = re.compile(r"^\s*(\d{1,2})\s+([A-Za-z]{3,9})\s*$")


def quick_date(text: str, today: date) -> date | None:
    """Understand the common short replies to 'what date?' without calling the AI."""
    t = text.strip().lower()
    days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    if t in ("today",):
        return today
    if t in ("tomorrow", "tmrw"):
        return today + timedelta(days=1)
    for i, d in enumerate(days):
        if t in (d, d[:3]):
            return today + timedelta(days=(i - today.weekday()) % 7 or 7)
    m = DATE_ONLY.match(text)
    if m:
        from datetime import datetime
        for fmt in ("%d %b %Y", "%d %B %Y"):
            try:
                d = datetime.strptime(f"{m.group(1)} {m.group(2)} {today.year}", fmt).date()
                return d if d >= today else d.replace(year=today.year + 1)
            except ValueError:
                continue
    return None


@app.get("/health")
def health():
    return {"ok": True, "dry_run": settings.dry_run}


@app.post("/webhooks/whatsapp")
async def whatsapp(request: Request, x_webhook_secret: str | None = Header(default=None)):
    _check(x_webhook_secret)
    phone, text, choice = parse_inbound(await request.json())
    person = coo.person_for_phone(phone)
    if not person:
        log.info("Message from unknown number %s ignored", phone)
        return {"ok": True}
    if choice:
        reply = coo.handle_choice(person, choice)
    elif text:
        coo.on_message_received(person)
        pending = [r for r in coo.store.open_for(person.id) if r.kind in ("new_date", "checkin") and r.task_id]
        from datetime import datetime
        today = datetime.now(settings.tz).date()
        d = quick_date(text, today)
        if d and len(pending) == 1:
            reply = coo.set_new_date(person, pending[0].task_id, d)
        else:
            reply = agent.reply(person, text, today)
    else:
        return {"ok": True}
    coo.msg.send_text(person.phone, reply)
    return {"ok": True}


@app.post("/webhooks/voice")
async def voice(request: Request, x_webhook_secret: str | None = Header(default=None)):
    """Call result: {"ref": "req:<id>", "to": "+234...", "digits": "1"}."""
    _check(x_webhook_secret)
    data = await request.json()
    person = coo.person_for_phone(data.get("to", ""))
    if person and str(data.get("digits")) == "1":
        coo.on_message_received(person)
        coo.store.log("call_acknowledged", detail=data.get("ref", ""), employee_id=person.id)
    return {"ok": True}
