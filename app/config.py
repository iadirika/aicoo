"""Settings for the AI COO, read from environment variables.

Secrets (API keys) are never written in code. Put them in the server's
environment or a .env file that is not committed (see .env.example).
"""
import os
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo


def _env(name: str, default: str | None = None, required: bool = False) -> str | None:
    value = os.environ.get(name, default)
    if required and not value:
        raise RuntimeError(f"Missing required setting: {name}")
    return value


@dataclass(frozen=True)
class Settings:
    # Odoo
    odoo_url: str = field(default_factory=lambda: _env("ODOO_URL", ""))
    odoo_db: str = field(default_factory=lambda: _env("ODOO_DB", ""))
    odoo_api_key: str = field(default_factory=lambda: _env("ODOO_API_KEY", ""))

    # Claude
    anthropic_api_key: str = field(default_factory=lambda: _env("ANTHROPIC_API_KEY", ""))
    model_fast: str = field(default_factory=lambda: _env("CLAUDE_MODEL_FAST", "claude-haiku-5-5"))
    model_reports: str = field(default_factory=lambda: _env("CLAUDE_MODEL_REPORTS", "claude-sonnet-5-5"))

    # NativeTalk messaging and voice (endpoints confirmed with the NativeTalk team)
    wa_api_base: str = field(default_factory=lambda: _env("NATIVETALK_WA_API_BASE", ""))
    wa_api_key: str = field(default_factory=lambda: _env("NATIVETALK_WA_API_KEY", ""))
    wa_sender: str = field(default_factory=lambda: _env("NATIVETALK_WA_SENDER", ""))
    voice_api_base: str = field(default_factory=lambda: _env("NATIVETALK_VOICE_API_BASE", ""))
    voice_api_key: str = field(default_factory=lambda: _env("NATIVETALK_VOICE_API_KEY", ""))
    voice_caller_id: str = field(default_factory=lambda: _env("NATIVETALK_VOICE_CALLER_ID", ""))
    webhook_secret: str = field(default_factory=lambda: _env("WEBHOOK_SECRET", ""))

    # Which companies are live (Odoo company ids). NativeTalk = 1.
    live_company_ids: tuple[int, ...] = field(
        default_factory=lambda: tuple(int(x) for x in _env("LIVE_COMPANY_IDS", "1").split(",") if x)
    )

    # Response standards (decision 11 in the build plan). Change here, not in code.
    tz: ZoneInfo = field(default_factory=lambda: ZoneInfo(_env("TIMEZONE", "Africa/Lagos")))
    workday_start_hour: int = int(_env("WORKDAY_START_HOUR", "8"))
    workday_end_hour: int = int(_env("WORKDAY_END_HOUR", "18"))
    workdays: tuple[int, ...] = (0, 1, 2, 3, 4)  # Monday to Friday
    ack_nudge_after_hours: float = float(_env("ACK_NUDGE_AFTER_HOURS", "2"))
    ack_call_after_hours: float = float(_env("ACK_CALL_AFTER_HOURS", "4"))
    overdue_nudge_days: int = int(_env("OVERDUE_NUDGE_DAYS", "1"))
    overdue_manager_days: int = int(_env("OVERDUE_MANAGER_DAYS", "3"))
    overdue_ceo_days: int = int(_env("OVERDUE_CEO_DAYS", "7"))
    brief_hour: int = int(_env("BRIEF_HOUR", "7"))
    chase_hour: int = int(_env("CHASE_HOUR", "17"))

    # Safety switch: when true, nothing is sent to staff; messages go to the log only.
    dry_run: bool = _env("DRY_RUN", "true").lower() == "true"

    db_path: str = field(default_factory=lambda: _env("COO_DB_PATH", "ai_coo.sqlite3"))


settings = Settings()
