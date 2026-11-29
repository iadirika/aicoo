"""Local log of every request the AI COO sends, so response clocks and
response-time figures survive restarts. One SQLite file, no server needed."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    phone TEXT NOT NULL,
    task_id INTEGER,
    kind TEXT NOT NULL,              -- checkin | assignment | new_date | question
    sent_at TEXT NOT NULL,
    acked_at TEXT,
    acted_at TEXT,
    level INTEGER NOT NULL DEFAULT 0, -- 0 sent, 1 nudged, 2 called, 3 manager told
    reply TEXT,
    closed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_req_open ON requests(closed, employee_id);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL, employee_id INTEGER, task_id INTEGER, kind TEXT NOT NULL, detail TEXT
);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat() if dt else None


def _dt(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


@dataclass
class Request:
    id: int
    employee_id: int
    phone: str
    task_id: int | None
    kind: str
    sent_at: datetime
    acked_at: datetime | None
    acted_at: datetime | None
    level: int
    reply: str | None
    closed: bool


class Store:
    def __init__(self, path: str | None = None):
        self.path = path or settings.db_path
        with self._conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _row(r) -> Request:
        return Request(r["id"], r["employee_id"], r["phone"], r["task_id"], r["kind"], _dt(r["sent_at"]),
                       _dt(r["acked_at"]), _dt(r["acted_at"]), r["level"], r["reply"], bool(r["closed"]))

    def open_request(self, employee_id: int, phone: str, kind: str, task_id: int | None = None,
                     at: datetime | None = None) -> int:
        with self._conn() as c:
            cur = c.execute("INSERT INTO requests(employee_id, phone, task_id, kind, sent_at) VALUES (?,?,?,?,?)",
                            (employee_id, phone, task_id, kind, _iso(at or utcnow())))
            return cur.lastrowid

    def open_requests(self) -> list[Request]:
        with self._conn() as c:
            return [self._row(r) for r in c.execute("SELECT * FROM requests WHERE closed = 0")]

    def open_for(self, employee_id: int, task_id: int | None = None) -> list[Request]:
        q, args = "SELECT * FROM requests WHERE closed = 0 AND employee_id = ?", [employee_id]
        if task_id is not None:
            q += " AND task_id = ?"
            args.append(task_id)
        with self._conn() as c:
            return [self._row(r) for r in c.execute(q + " ORDER BY sent_at", args)]

    def acknowledge(self, employee_id: int, at: datetime | None = None) -> None:
        """Any message from a person acknowledges all their unanswered requests."""
        with self._conn() as c:
            c.execute("UPDATE requests SET acked_at = ? WHERE closed = 0 AND employee_id = ? AND acked_at IS NULL",
                      (_iso(at or utcnow()), employee_id))

    def resolve(self, request_id: int, reply: str, at: datetime | None = None) -> None:
        t = _iso(at or utcnow())
        with self._conn() as c:
            c.execute("UPDATE requests SET acked_at = COALESCE(acked_at, ?), acted_at = ?, reply = ?, closed = 1 "
                      "WHERE id = ?", (t, t, reply, request_id))

    def set_level(self, request_id: int, level: int) -> None:
        with self._conn() as c:
            c.execute("UPDATE requests SET level = ? WHERE id = ?", (level, request_id))

    def close_unanswered(self, request_id: int) -> None:
        with self._conn() as c:
            c.execute("UPDATE requests SET closed = 1, reply = COALESCE(reply, 'no_reply') WHERE id = ?",
                      (request_id,))

    def log(self, kind: str, detail: str = "", employee_id: int | None = None, task_id: int | None = None) -> None:
        with self._conn() as c:
            c.execute("INSERT INTO events(at, employee_id, task_id, kind, detail) VALUES (?,?,?,?,?)",
                      (_iso(utcnow()), employee_id, task_id, kind, detail))

    def requests_between(self, start: datetime, end: datetime) -> list[Request]:
        with self._conn() as c:
            return [self._row(r) for r in c.execute(
                "SELECT * FROM requests WHERE sent_at >= ? AND sent_at < ?", (_iso(start), _iso(end)))]
