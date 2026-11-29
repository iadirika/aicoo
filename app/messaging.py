"""Sending WhatsApp messages and automated calls.

LogMessenger is used while DRY_RUN=true: nothing reaches staff, everything is logged.
NativeTalkMessenger talks to the NativeTalk API. The paths and payload shapes below are
placeholders until the NativeTalk team confirms them (see README, "NativeTalk API").
WhatsApp allows at most 3 reply buttons, so 4 or more choices are sent as a list.
"""
from __future__ import annotations

import logging
import re
from typing import Protocol

import httpx

from .config import settings

log = logging.getLogger("ai_coo.messaging")


def normalise_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("0"):
        digits = "234" + digits[1:]
    return "+" + digits if digits else ""


class Messenger(Protocol):
    def send_text(self, to: str, text: str) -> str: ...
    def send_choices(self, to: str, text: str, choices: list[tuple[str, str]]) -> str: ...
    def place_call(self, to: str, spoken_text: str, ref: str) -> str: ...


class LogMessenger:
    def __init__(self):
        self.sent: list[dict] = []

    def _rec(self, **kw) -> str:
        self.sent.append(kw)
        log.info("DRY RUN %s", kw)
        return f"dry-{len(self.sent)}"

    def send_text(self, to, text):
        return self._rec(type="text", to=to, text=text)

    def send_choices(self, to, text, choices):
        return self._rec(type="choices", to=to, text=text, choices=choices)

    def place_call(self, to, spoken_text, ref):
        return self._rec(type="call", to=to, text=spoken_text, ref=ref)


class NativeTalkMessenger:
    def __init__(self):
        self.http = httpx.Client(timeout=20)

    def _post(self, base: str, key: str, path: str, payload: dict) -> str:
        r = self.http.post(f"{base.rstrip('/')}{path}", json=payload,
                           headers={"Authorization": f"Bearer {key}"})
        r.raise_for_status()
        data = r.json() if r.content else {}
        return str(data.get("id") or data.get("message_id") or data.get("call_id") or "")

    def send_text(self, to, text):
        # TODO(NativeTalk): confirm path and payload
        return self._post(settings.wa_api_base, settings.wa_api_key, "/messages",
                          {"from": settings.wa_sender, "to": to, "type": "text", "text": {"body": text}})

    def send_choices(self, to, text, choices):
        if len(choices) <= 3:
            interactive = {"type": "button", "body": {"text": text}, "action": {"buttons": [
                {"type": "reply", "reply": {"id": cid, "title": title[:20]}} for cid, title in choices]}}
        else:
            interactive = {"type": "list", "body": {"text": text}, "action": {
                "button": "Choose", "sections": [{"title": "Options", "rows": [
                    {"id": cid, "title": title[:24]} for cid, title in choices[:10]]}]}}
        # TODO(NativeTalk): confirm path and payload
        return self._post(settings.wa_api_base, settings.wa_api_key, "/messages",
                          {"from": settings.wa_sender, "to": to, "type": "interactive", "interactive": interactive})

    def place_call(self, to, spoken_text, ref):
        # TODO(NativeTalk): confirm path and payload. Callback should POST /webhooks/voice
        # with {"ref": ref, "to": to, "digits": "1"} when the person presses 1.
        return self._post(settings.voice_api_base, settings.voice_api_key, "/calls",
                          {"from": settings.voice_caller_id, "to": to, "tts": spoken_text,
                           "gather": {"digits": 1, "prompt": "Press 1 to acknowledge."}, "ref": ref})


def get_messenger() -> Messenger:
    return LogMessenger() if settings.dry_run else NativeTalkMessenger()
