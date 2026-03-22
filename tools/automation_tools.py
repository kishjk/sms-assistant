"""
Automation tools — Notion is the config store.

Automations database properties:
  - Name          (title)       — human-readable name e.g. "Morning digest"
  - Schedule      (rich_text)   — cron expression OR natural-language shorthand
                                   e.g. "0 7 * * *"  |  "every 10 minutes"
  - Action Type   (select)      — one of:
                                   morning_digest | agent_task | send_message
  - Action Config (rich_text)   — JSON or plain text, interpreted per Action Type:
                                   agent_task  → the prompt to send the agent
                                   send_message → the literal SMS text
                                   morning_digest → unused
  - Enabled       (checkbox)    — toggle without deleting
  - Last Run      (date)        — stamped by the scheduler after each execution

Supported Action Types
----------------------
morning_digest   — today's events + open todos + recent notes → SMS
send_message     — send a static SMS (Action Config = message text)
agent_task       — run the agent with a prompt (Action Config = prompt text);
                   useful for "every Sunday, summarise next week's calendar"

Supported Schedule Formats
---------------------------
Cron (5 fields):   "0 7 * * *"          →  daily at 7am
Every N minutes:   "every 5 minutes"    →  IntervalTrigger(minutes=5)
Every N hours:     "every 2 hours"      →  IntervalTrigger(hours=2)
"""
import json
import re

from notion_client import Client

from config import settings
from tools.notion_api import (
    AUTOMATION_DS_PROPERTIES,
    ensure_data_source_row_schema,
    query_database,
)

_notion = Client(auth=settings.notion_api_key)
_DB = settings.notion_automations_database_id


def _ensure_automation_schema() -> None:
    ensure_data_source_row_schema(_notion, _DB, AUTOMATION_DS_PROPERTIES)

# ── Valid action types ────────────────────────────────────────────────────────
VALID_ACTION_TYPES = {"morning_digest", "agent_task", "send_message"}


def _rich_text(props: dict, key: str) -> str:
    blocks = (props.get(key) or {}).get("rich_text", [])
    return " ".join(b.get("plain_text", "") for b in blocks).strip()


def _page_to_automation(page: dict) -> dict:
    props = page.get("properties") or {}

    title = (props.get("Name") or {}).get("title", [])
    name = title[0]["plain_text"] if title else "Untitled"

    schedule = _rich_text(props, "Schedule")
    action_type_raw = (props.get("Action Type") or {}).get("select") or {}
    action_type = action_type_raw.get("name", "")
    action_config = _rich_text(props, "Action Config")
    enabled = bool((props.get("Enabled") or {}).get("checkbox", False))
    last_run_raw = (props.get("Last Run") or {}).get("date") or {}
    last_run = last_run_raw.get("start", "")

    return {
        "id": page["id"],
        "name": name,
        "schedule": schedule,
        "action_type": action_type,
        "action_config": action_config,
        "enabled": enabled,
        "last_run": last_run,
        "url": page.get("url"),
    }


def load_automations(enabled_only: bool = True) -> list[dict]:
    """
    Fetch all automations from Notion.

    Args:
        enabled_only: If True (default), only return rows where Enabled = checked.
    """
    _ensure_automation_schema()
    query_kwargs: dict = {}
    if enabled_only:
        query_kwargs["filter"] = {
            "property": "Enabled",
            "checkbox": {"equals": True},
        }

    response = query_database(_notion, _DB, **query_kwargs)
    return [_page_to_automation(p) for p in response["results"]]


def stamp_last_run(automation_id: str, timestamp: str) -> None:
    """Update the Last Run date on an automation page."""
    _ensure_automation_schema()
    _notion.pages.update(
        page_id=automation_id,
        properties={"Last Run": {"date": {"start": timestamp}}},
    )


def parse_schedule(schedule_str: str) -> dict:
    """
    Parse a schedule string into APScheduler trigger kwargs.

    Returns a dict with keys: trigger_type ("cron" | "interval"), kwargs dict.

    Examples:
        "0 7 * * *"         → {"trigger_type": "cron", "kwargs": {minute:0, hour:7, ...}}
        "every 5 minutes"   → {"trigger_type": "interval", "kwargs": {"minutes": 5}}
        "every 2 hours"     → {"trigger_type": "interval", "kwargs": {"hours": 2}}
    """
    s = schedule_str.strip().lower()

    # "every N minutes/hours"
    m = re.match(r"every\s+(\d+)\s+(minute|minutes|hour|hours)", s)
    if m:
        n = int(m.group(1))
        unit = "minutes" if "minute" in m.group(2) else "hours"
        return {"trigger_type": "interval", "kwargs": {unit: n}}

    # 5-field cron
    parts = schedule_str.strip().split()
    if len(parts) == 5:
        minute, hour, day, month, day_of_week = parts
        return {
            "trigger_type": "cron",
            "kwargs": {
                "minute": minute,
                "hour": hour,
                "day": day,
                "month": month,
                "day_of_week": day_of_week,
            },
        }

    raise ValueError(
        f"Unrecognised schedule format: '{schedule_str}'. "
        "Use a 5-field cron string or 'every N minutes/hours'."
    )
