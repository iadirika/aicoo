# NativeTalk AI COO

The AI COO keeps work on track at NativeTalk, and later at Connekt Broadband and Cybervilla. It runs on top of Odoo (Project and Employees) and talks to staff on WhatsApp through NativeTalk.

## What it does

| When (Lagos time, weekdays) | What happens |
| --- | --- |
| 07:00 | Daily brief to the CEO and ops champions: open, due today, overdue, blocked, finished yesterday, heaviest workloads |
| 09:00 | Owners of tasks marked "Needs new date" are asked for a date |
| Every 15 min, 08:00–18:00 | Escalation sweep (below) |
| 17:00 | Evening chase: a check-in with reply options (Done, On track, Blocked, Need more time) on every open task not updated today. An unanswered earlier check-in counts as a missed check-in |
| Monday 08:00 | Weekly scorecard per person: average reply time, missed check-ins, finished on time, overdue now |
| Any time | Staff and managers message the COO in plain English: update a task, set a new date, ask what's late, or (if allowed) assign a task |

**Unanswered messages:** after 2 working hours, a second nudge; after 4, an automated phone call ("press 1 to acknowledge"); at the end of the day, the person's manager is told.

**Late tasks:** after 1 working day the owner is nudged; after 3, the manager is told; after 7, or 1 day for a critical task, the CEO is told. Tasks marked "Needs new date" are skipped until the owner gives a date.

Everything is written back to Odoo: the task's **AI COO tracking** tab (acknowledged at, last update, last check-in reply, missed check-ins, escalation level) and a note in the task's history.

## Safety switch

`DRY_RUN=true` (the default) sends nothing to staff. Every message and call is written to the log instead. Switch it to `false` only on go-live day.

## Set-up (developer)

1. **Odoo API key.** Log in to Odoo as the **AI COO** user (login `ai-coo`; set its password from Settings > Users first), then My Profile > Account Security > New API Key. Put the key in `ODOO_API_KEY`. Never commit it or paste it into a chat.
2. **Claude API key** from console.anthropic.com into `ANTHROPIC_API_KEY`.
3. **NativeTalk WhatsApp and voice** details into the `NATIVETALK_*` settings, and agree a `WEBHOOK_SECRET`.
4. Copy `.env.example` to `.env`, fill it in, then:

```bash
docker build -t ai-coo .
docker run -d --name ai-coo --env-file .env -p 8080:8080 -v ai-coo-data:/data ai-coo
curl http://localhost:8080/health
```

5. Put it behind HTTPS (for example `https://coo.nativetalk.io`) and point NativeTalk's webhooks at:
   - `POST /webhooks/whatsapp` (incoming messages and button replies)
   - `POST /webhooks/voice` (call results)
   Both must send the header `X-Webhook-Secret`.

## NativeTalk API (to confirm)

`app/messaging.py` and `parse_inbound` in `app/server.py` use placeholder paths and payloads, marked `TODO(NativeTalk)`. Adjust them to the real NativeTalk API:

- send a text, send reply buttons (max 3) and list messages (up to 10 rows)
- place an automated call with text-to-speech and one-digit input, with a callback
- the shape of incoming message and button-reply webhooks

WhatsApp message templates must be approved for messages the COO starts after 24 hours of silence: check-in, reminder, new-date request, overdue notice, assignment, daily brief.

## Tests

```bash
pip install -r requirements.txt pytest
pytest -q
```

## Layout

| File | What it holds |
| --- | --- |
| `app/config.py` | All settings and response standards |
| `app/odoo.py` | Odoo 19 JSON-2 client |
| `app/coo.py` | Check-ins, replies, evening chase, escalation sweep |
| `app/escalation.py` | The two escalation ladders as plain rules |
| `app/workhours.py` | Working-hours clock (Mon–Fri, 08:00–18:00) |
| `app/reports.py` | Daily brief and weekly scorecard |
| `app/agent.py` | Claude understanding free-text messages, with three tools |
| `app/messaging.py` | WhatsApp and voice through NativeTalk |
| `app/store.py` | SQLite log of every request and reply (response times) |
| `app/server.py` | Webhooks and health check |
| `app/scheduler.py` | The daily rhythm |
