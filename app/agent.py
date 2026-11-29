"""Understanding free-text WhatsApp messages with Claude.

Staff and managers write normally ("done with the SMS campaign", "give Joseph the Vercel move
by Friday", "what's late in infrastructure?"). Claude picks a tool; the tool does the work in
Odoo. Claude never makes up tasks, people or dates: it asks when unsure.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone

import anthropic

from .config import settings
from .coo import COO, Person, local_date, parse_odoo_dt

SYSTEM = """You are the AI COO for {company}. You talk to staff on WhatsApp.
Today is {today}. The person writing is {name} ({role}).
Rules:
- Replies are short, plain English, friendly and direct. No jargon. At most 4 short lines.
- Use the tools to read and change tasks. Never invent a task, person, project or date.
- If you are not sure which task or person is meant, ask one short question listing the options.
- Dates: turn words like "Friday" or "4 Dec" into a real date on or after today.
- Only people allowed to assign tasks may create tasks for others. Anyone may update their own tasks.
- You never approve spending, change someone else's deadline without them, or reassign work unless
  the writer is that person's manager or the CEO.
"""

TOOLS = [
    {"name": "list_tasks", "description": "List open tasks. Without owner_name, lists the writer's own tasks.",
     "input_schema": {"type": "object", "properties": {
         "owner_name": {"type": "string"}, "project_name": {"type": "string"},
         "only_overdue": {"type": "boolean"}}}},
    {"name": "update_task", "description": "Update one task: status and/or a note and/or a new deadline.",
     "input_schema": {"type": "object", "required": ["task_id"], "properties": {
         "task_id": {"type": "integer"},
         "status": {"type": "string", "enum": ["To do", "In progress", "Blocked", "Waiting on others", "Done"]},
         "note": {"type": "string"},
         "new_deadline": {"type": "string", "description": "YYYY-MM-DD"}}}},
    {"name": "create_task", "description": "Create and assign a task. Only for writers allowed to assign.",
     "input_schema": {"type": "object", "required": ["title", "owner_name", "deadline", "project_name"],
                      "properties": {"title": {"type": "string"}, "owner_name": {"type": "string"},
                                     "deadline": {"type": "string", "description": "YYYY-MM-DD"},
                                     "project_name": {"type": "string"}, "details": {"type": "string"}}}},
]


class Agent:
    def __init__(self, coo: COO, client: anthropic.Anthropic | None = None):
        self.coo = coo
        self.client = client or anthropic.Anthropic(api_key=settings.anthropic_api_key)

    # ---- tools -------------------------------------------------------------
    def _find_person(self, name: str) -> list[Person]:
        n = name.lower().strip()
        return [p for p in self.coo.directory.by_id.values() if n in p.name.lower()]

    def _list_tasks(self, writer: Person, owner_name=None, project_name=None, only_overdue=False):
        people = self._find_person(owner_name) if owner_name else [writer]
        if not people:
            return {"error": f"No one called {owner_name}."}
        ids = {p.user_id for p in people}
        now = datetime.now().astimezone()
        out = []
        for t in self.coo.odoo.open_tasks():
            if not ids & set(t.get("user_ids") or []):
                continue
            if project_name and project_name.lower() not in (t["project_id"][1] if t.get("project_id") else "").lower():
                continue
            dl = parse_odoo_dt(t.get("date_deadline"))
            if only_overdue and not (dl and dl < now):
                continue
            out.append({"task_id": t["id"], "name": t["name"], "status": t["stage_id"][1],
                        "due": local_date(dl) if dl else None, "needs_new_date": t.get("x_needs_new_date")})
        return {"tasks": out[:25], "count": len(out)}

    def _update_task(self, writer: Person, task_id, status=None, note=None, new_deadline=None):
        tasks = {t["id"]: t for t in self.coo.odoo.open_tasks()}
        t = tasks.get(task_id)
        if not t:
            return {"error": "That task is not open or does not exist."}
        owner = self.coo.directory.owner_of(t)
        is_boss = writer.role == "executive" or (owner and owner.manager_id == writer.id)
        if owner and owner.id != writer.id and not is_boss:
            return {"error": "Only the owner, their manager or the CEO can update this task."}
        if new_deadline:
            self.coo.set_new_date(writer, task_id, date.fromisoformat(new_deadline))
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        self.coo.odoo.write_task(task_id, {"x_last_update_at": stamp})
        if status:
            self.coo.odoo.set_stage(task_id, status)
        if note:
            self.coo.odoo.post_note(task_id, f"{writer.name} (via WhatsApp): {note}")
        for r in self.coo.store.open_for(writer.id, task_id):
            self.coo.store.resolve(r.id, status or "update")
        return {"ok": True}

    def _create_task(self, writer: Person, title, owner_name, deadline, project_name, details=""):
        if not writer.can_assign:
            return {"error": "You are not set up to assign tasks. Ask your manager."}
        people = self._find_person(owner_name)
        if len(people) != 1:
            return {"error": "Which person?", "matches": [p.name for p in people]}
        projects = [p for p in self.coo.odoo.projects() if project_name.lower() in p["name"].lower()]
        if len(projects) != 1:
            return {"error": "Which project?", "matches": [p["name"] for p in self.coo.odoo.projects()]}
        owner, due = people[0], date.fromisoformat(deadline)
        tid = self.coo.odoo.create_task(name=title, project_id=projects[0]["id"], owner_user_id=owner.user_id,
                                        deadline=due, assigned_by_user_id=writer.user_id,
                                        company_id=settings.live_company_ids[0], description=details)
        self.coo.notify_assignment(tid, title, owner, writer, due)
        return {"ok": True, "task_id": tid, "owner": owner.name, "due": deadline}

    def run_tool(self, writer: Person, name: str, args: dict) -> dict:
        fn = {"list_tasks": self._list_tasks, "update_task": self._update_task,
              "create_task": self._create_task}.get(name)
        if not fn:
            return {"error": f"Unknown tool {name}"}
        try:
            return fn(writer, **args)
        except Exception as e:  # report back to the model rather than crash
            return {"error": str(e)[:300]}

    # ---- conversation --------------------------------------------------------
    def reply(self, writer: Person, text: str, today: date | None = None) -> str:
        today = today or datetime.now(settings.tz).date()
        system = SYSTEM.format(company="NativeTalk", today=today.strftime("%A %d %B %Y"),
                               name=writer.name, role=writer.role)
        messages = [{"role": "user", "content": text}]
        for _ in range(5):
            resp = self.client.messages.create(model=settings.model_fast, max_tokens=600, system=system,
                                               tools=TOOLS, messages=messages)
            if resp.stop_reason != "tool_use":
                return "".join(b.text for b in resp.content if b.type == "text").strip() or "Noted."
            messages.append({"role": "assistant", "content": resp.content})
            results = [{"type": "tool_result", "tool_use_id": b.id,
                        "content": json.dumps(self.run_tool(writer, b.name, b.input))}
                       for b in resp.content if b.type == "tool_use"]
            messages.append({"role": "user", "content": results})
        return "Sorry, that took too many steps. Could you say it more simply?"
