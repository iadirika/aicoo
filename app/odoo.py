"""Small Odoo 19 client using the JSON-2 API and the AI COO user's API key.

Odoo 19: POST {url}/json/2/{model}/{method}
Headers: Authorization: bearer <api key>, X-Odoo-Database: <db>
Body: named arguments, e.g. {"domain": [...], "fields": [...]} or {"ids": [...], "vals": {...}}
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

import httpx

from .config import settings

TASK_FIELDS = [
    "id", "name", "project_id", "company_id", "user_ids", "date_deadline", "stage_id", "priority",
    "tag_ids", "x_assigned_by", "x_acknowledged_at", "x_last_update_at", "x_last_checkin",
    "x_missed_checkins", "x_escalation_level", "x_needs_new_date", "x_original_deadline",
]
EMPLOYEE_FIELDS = ["id", "name", "user_id", "parent_id", "mobile_phone", "work_email",
                   "department_id", "job_title", "company_id", "x_system_role", "x_can_assign"]

OPEN_STAGES = ("To do", "In progress", "Blocked", "Waiting on others")


class OdooError(RuntimeError):
    pass


class Odoo:
    def __init__(self, url: str | None = None, db: str | None = None, api_key: str | None = None,
                 client: httpx.Client | None = None):
        self.url = (url or settings.odoo_url).rstrip("/")
        self.db = db or settings.odoo_db
        self.api_key = api_key or settings.odoo_api_key
        self.http = client or httpx.Client(timeout=30)
        self._stage_ids: dict[str, int] | None = None

    def call(self, model: str, method: str, **kwargs: Any) -> Any:
        resp = self.http.post(
            f"{self.url}/json/2/{model}/{method}",
            json=kwargs,
            headers={"Authorization": f"bearer {self.api_key}", "X-Odoo-Database": self.db},
        )
        if resp.status_code >= 400:
            raise OdooError(f"{model}.{method} failed ({resp.status_code}): {resp.text[:300]}")
        return resp.json()

    # ---- reads -------------------------------------------------------------
    def stage_ids(self) -> dict[str, int]:
        if self._stage_ids is None:
            rows = self.call("project.task.type", "search_read", domain=[], fields=["name"])
            self._stage_ids = {r["name"]: r["id"] for r in rows}
        return self._stage_ids

    def employees(self, company_ids: tuple[int, ...] = settings.live_company_ids) -> list[dict]:
        return self.call("hr.employee", "search_read",
                         domain=[["company_id", "in", list(company_ids)]], fields=EMPLOYEE_FIELDS)

    def open_tasks(self, company_ids: tuple[int, ...] = settings.live_company_ids) -> list[dict]:
        return self.call("project.task", "search_read",
                         domain=[["company_id", "in", list(company_ids)],
                                 ["stage_id.name", "in", list(OPEN_STAGES)]],
                         fields=TASK_FIELDS)

    def tasks_closed_between(self, start: datetime, end: datetime,
                             company_ids: tuple[int, ...] = settings.live_company_ids) -> list[dict]:
        return self.call("project.task", "search_read",
                         domain=[["company_id", "in", list(company_ids)], ["stage_id.name", "=", "Done"],
                                 ["date_last_stage_update", ">=", _fmt(start)],
                                 ["date_last_stage_update", "<", _fmt(end)]],
                         fields=TASK_FIELDS + ["date_last_stage_update"])

    def projects(self, company_ids: tuple[int, ...] = settings.live_company_ids) -> list[dict]:
        return self.call("project.project", "search_read",
                         domain=[["company_id", "in", list(company_ids)]], fields=["id", "name", "user_id"])

    # ---- writes ------------------------------------------------------------
    def write_task(self, task_id: int, vals: dict) -> None:
        self.call("project.task", "write", ids=[task_id], vals=vals,
                  context={"tracking_disable": False})

    def set_stage(self, task_id: int, stage_name: str) -> None:
        self.write_task(task_id, {"stage_id": self.stage_ids()[stage_name]})

    def create_task(self, *, name: str, project_id: int, owner_user_id: int, deadline: date,
                    assigned_by_user_id: int, company_id: int, description: str = "") -> int:
        ids = self.call("project.task", "create", vals_list=[{
            "name": name, "project_id": project_id, "company_id": company_id,
            "user_ids": [[6, 0, [owner_user_id]]],
            "date_deadline": f"{deadline.isoformat()} 16:00:00",  # 5pm Lagos, stored in UTC
            "stage_id": self.stage_ids()["To do"],
            "x_assigned_by": assigned_by_user_id, "x_escalation_level": "0", "x_missed_checkins": 0,
            "description": description,
        }])
        return ids[0]

    def post_note(self, task_id: int, body: str) -> None:
        """Log what happened on the task's chatter, so people can see the history."""
        self.call("project.task", "message_post", ids=[task_id], body=body,
                  message_type="comment", subtype_xmlid="mail.mt_note")


def _fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")
