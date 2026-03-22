"""
Dynamic scheduler — all jobs come from the Notion Automations database.

Calling reload_from_notion() re-reads the Automations database and rebuilds
all jobs. This is triggered on startup and whenever the user texts
"reload automations".
"""
import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from config import settings
from tools.automation_tools import load_automations, parse_schedule, stamp_last_run

logger = logging.getLogger(__name__)

_scheduler: BackgroundScheduler | None = None

# Job IDs we manage (prefixed so we never collide with future built-ins)
_AUTOMATION_PREFIX = "automation:"


# ── Helpers ──────────────────────────────────────────────────────────────────

def _fmt_time(iso: str) -> str:
    try:
        dt = datetime.fromisoformat(iso.replace("Z", ""))
        return dt.strftime("%-I:%M %p")
    except Exception:
        return iso[:16]


def _fmt_date(iso: str) -> str:
    try:
        dt = datetime.fromisoformat(iso[:10])
        return dt.strftime("%b %-d")
    except Exception:
        return iso


def _send(message: str) -> None:
    from main import send_sms  # noqa: PLC0415
    send_sms(message)


# ── Built-in action executors ─────────────────────────────────────────────────

def _run_morning_digest(automation_id: str | None = None) -> None:
    try:
        from tools.calendar_tools import get_events
        from tools.note_tools import list_notes
        from tools.notion_tools import get_todos

        today = datetime.now()
        tomorrow = today + timedelta(days=1)

        today_events = get_events(days_ahead=1)
        tomorrow_events = get_events(
            date_str=tomorrow.replace(hour=0, minute=0, second=0).isoformat(),
            days_ahead=1,
        )
        todos = get_todos(filter_done=True)
        notes = list_notes(limit=5)

        lines = [f"Good morning! {today.strftime('%a %b %-d')}"]

        if today_events:
            lines.append("\nToday:")
            for e in today_events[:6]:
                t = _fmt_time(e["start"]) if "T" in e["start"] else "All day"
                cal = (e.get("calendar") or "").strip()
                tag = f" [{cal}]" if cal else ""
                lines.append(f"  {t}  {e['title']}{tag}")
        else:
            lines.append("\nNo events today.")

        if tomorrow_events:
            lines.append("\nTomorrow:")
            for e in tomorrow_events[:3]:
                t = _fmt_time(e["start"]) if "T" in e["start"] else "All day"
                cal = (e.get("calendar") or "").strip()
                tag = f" [{cal}]" if cal else ""
                lines.append(f"  {t}  {e['title']}{tag}")

        if todos:
            lines.append("\nOpen TODOs:")
            for t in todos[:5]:
                due = f" (due {_fmt_date(t['due'])})" if t.get("due") else ""
                lines.append(f"  {t['title']}{due}")
            if len(todos) > 5:
                lines.append(f"  ...and {len(todos) - 5} more")

        if notes:
            lines.append("\nRecent notes:")
            for n in notes[:3]:
                snippet = (n.get("body") or "")[:60]
                if len(n.get("body") or "") > 60:
                    snippet += "…"
                extra = f" — {snippet}" if snippet else ""
                lines.append(f"  {n['title']}{extra}")

        _send("\n".join(lines))

        if automation_id:
            stamp_last_run(automation_id, datetime.now(timezone.utc).isoformat())

    except Exception as exc:
        logger.error("Morning digest failed: %s", exc)
        _send(f"Morning digest error: {exc}")


def _run_send_message(message: str, automation_id: str | None = None) -> None:
    try:
        _send(message)
        if automation_id:
            stamp_last_run(automation_id, datetime.now(timezone.utc).isoformat())
    except Exception as exc:
        logger.error("Send message automation failed: %s", exc)


def _run_agent_task(prompt: str, automation_id: str | None = None) -> None:
    try:
        from agent import run_agent
        reply = run_agent(prompt, history=None)
        _send(reply)
        if automation_id:
            stamp_last_run(automation_id, datetime.now(timezone.utc).isoformat())
    except Exception as exc:
        logger.error("Agent task automation failed: %s", exc)


# ── Build one job from an automation row ─────────────────────────────────────

def _make_job_fn(automation: dict):
    """Return a zero-argument callable for the given automation."""
    action_type = automation["action_type"]
    action_config = automation.get("action_config", "")
    aid = automation["id"]

    if action_type == "morning_digest":
        return lambda: _run_morning_digest(aid)
    elif action_type == "check_reminders":
        logger.warning(
            "Automation '%s' uses deprecated action check_reminders (removed). "
            "Edit the row in Notion to morning_digest, agent_task, or send_message.",
            automation["name"],
        )
        return None
    elif action_type == "send_message":
        return lambda: _run_send_message(action_config, aid)
    elif action_type == "agent_task":
        return lambda: _run_agent_task(action_config, aid)
    else:
        logger.warning("Unknown action type '%s' in automation '%s'", action_type, automation["name"])
        return None


def _make_trigger(schedule_str: str):
    parsed = parse_schedule(schedule_str)
    tz = settings.google_timezone
    if parsed["trigger_type"] == "cron":
        return CronTrigger(**parsed["kwargs"], timezone=tz)
    else:
        return IntervalTrigger(**parsed["kwargs"])


# ── Public API ────────────────────────────────────────────────────────────────

def reload_from_notion() -> list[str]:
    """
    Re-read the Automations database and rebuild all automation jobs.
    Returns a list of summary strings (one per automation) for user feedback.
    """
    global _scheduler
    if _scheduler is None:
        return ["Scheduler not started yet."]

    for job in _scheduler.get_jobs():
        if job.id.startswith(_AUTOMATION_PREFIX):
            job.remove()

    automations = load_automations(enabled_only=True)
    summaries = []
    loaded = 0

    for auto in automations:
        job_id = f"{_AUTOMATION_PREFIX}{auto['id']}"
        try:
            fn = _make_job_fn(auto)
            if fn is None:
                summaries.append(f"  {auto['name']} — skipped (unsupported or deprecated action)")
                continue
            trigger = _make_trigger(auto["schedule"])
            _scheduler.add_job(
                fn,
                trigger,
                id=job_id,
                replace_existing=True,
            )
            summaries.append(f"  {auto['name']} — {auto['schedule']}")
            loaded += 1
        except Exception as exc:
            logger.error("Failed to load automation '%s': %s", auto["name"], exc)
            summaries.append(f"  {auto['name']} — ERROR: {exc}")

    logger.info("Loaded %d automation(s) from Notion.", loaded)
    return summaries


def start_scheduler() -> BackgroundScheduler:
    global _scheduler

    _scheduler = BackgroundScheduler(timezone=settings.google_timezone)
    _scheduler.start()
    logger.info("Scheduler started (automations only, from Notion).")

    summaries = reload_from_notion()
    if summaries:
        logger.info("Automations loaded:\n%s", "\n".join(summaries))

    return _scheduler
