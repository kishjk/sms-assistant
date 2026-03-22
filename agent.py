"""
LiteLLM agent with an agentic tool-use loop.
All state (todos, notes, automations) lives in Notion or Google Calendar.
Conversation history is held in-memory per process (ring buffer, last 20 turns).
"""
import json
from collections import deque
from datetime import datetime

import litellm

from config import settings
from tools.calendar_tools import create_event, get_events
from tools.notion_tools import complete_todo, create_todo, get_todos, search_notion
from tools.note_tools import create_note, delete_note, list_notes
from tools.automation_tools import load_automations

# ── In-memory history (ring buffer, last 20 turns) ───────────────────────────
_history: deque = deque(maxlen=20)


def get_history() -> list[dict]:
    return list(_history)


def append_history(role: str, content: str) -> None:
    _history.append({"role": role, "content": content})


def clear_history() -> None:
    _history.clear()


# ── Tool schemas ──────────────────────────────────────────────────────────────

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_calendar_events",
            "description": (
                "Get calendar events for a date range across all Google calendars. "
                "Calendar = fixed time blocks (meetings, appointments). "
                "Not the same as todos or free-form notes."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "date_str": {
                        "type": "string",
                        "description": "ISO datetime for start of window e.g. '2025-01-15T00:00:00'. Defaults to today.",
                    },
                    "days_ahead": {
                        "type": "integer",
                        "description": "Days to include from date_str (default 1).",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_calendar_event",
            "description": (
                "Put something on Google Calendar as a timed block (start + end). "
                "Use when the user wants an actual appointment or event at a specific time — "
                "not for a vague 'do this sometime' task (that's a todo) or a scratch note."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "start_datetime": {"type": "string", "description": "ISO 8601 e.g. '2025-01-15T15:00:00'"},
                    "end_datetime": {"type": "string", "description": "ISO 8601 e.g. '2025-01-15T18:00:00'"},
                    "description": {"type": "string"},
                    "location": {"type": "string"},
                },
                "required": ["title", "start_datetime", "end_datetime"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_todos",
            "description": "Get TODO items from Notion.",
            "parameters": {
                "type": "object",
                "properties": {
                    "filter_done": {
                        "type": "boolean",
                        "description": "Only return incomplete TODOs (default true).",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_todo",
            "description": (
                "Add a task to the Notion todo list. due_date is ONLY the day the task should be "
                "done by — not when a calendar event occurs. Omit due_date if none; do not guess "
                "from vague phrases like 'week of Mar 30' unless the user clearly meant a deadline."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "due_date": {
                        "type": "string",
                        "description": "YYYY-MM-DD deadline for finishing the task, if any. Leave unset if open-ended.",
                    },
                    "notes": {"type": "string"},
                },
                "required": ["title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "complete_todo",
            "description": "Mark a Notion TODO as done.",
            "parameters": {
                "type": "object",
                "properties": {
                    "todo_id": {"type": "string", "description": "Notion page ID from get_todos"}
                },
                "required": ["todo_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_notion",
            "description": (
                "Full-text search across Notion (pages shared with the integration). "
                "Use for finding old content; for the dedicated Notes database prefer list_notes."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"}
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_note",
            "description": (
                "Save a note to the Notes database (headline + optional body). "
                "Use when the user wants to capture ideas, lists, or context — not a dated task "
                "(todo) or a calendar block. For 'remind me to X by Tuesday', use create_todo instead."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Short title / subject line"},
                    "body": {
                        "type": "string",
                        "description": "Full note text (optional).",
                    },
                },
                "required": ["title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_notes",
            "description": (
                "List recent notes from the Notes database (most recently edited first). "
                "Use when the user asks what they wrote down, their notes, or similar."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "Max notes to return (default 20, max ~100).",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_note",
            "description": "Archive a note from the Notes database by its Notion page ID.",
            "parameters": {
                "type": "object",
                "properties": {
                    "page_id": {"type": "string"}
                },
                "required": ["page_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "reload_automations",
            "description": (
                "Re-read the Automations database in Notion and rebuild all scheduled jobs. "
                "Call this when the user says 'reload automations' or asks to refresh the schedule."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_automations",
            "description": "Show the current automation jobs loaded from Notion (name + schedule).",
            "parameters": {
                "type": "object",
                "properties": {
                    "enabled_only": {
                        "type": "boolean",
                        "description": "Only show enabled automations (default true).",
                    }
                },
            },
        },
    },
]

# ── Tool dispatch ─────────────────────────────────────────────────────────────

def _reload_automations_tool() -> dict:
    from scheduler import reload_from_notion
    summaries = reload_from_notion()
    return {"loaded": len(summaries), "automations": summaries}


def _list_automations_tool(enabled_only: bool = True) -> list[dict]:
    return load_automations(enabled_only=enabled_only)


TOOL_MAP = {
    "get_calendar_events": get_events,
    "create_calendar_event": create_event,
    "get_todos": get_todos,
    "create_todo": create_todo,
    "complete_todo": complete_todo,
    "search_notion": search_notion,
    "create_note": create_note,
    "list_notes": list_notes,
    "delete_note": delete_note,
    "reload_automations": _reload_automations_tool,
    "list_automations": _list_automations_tool,
}


def _execute_tool(name: str, args: dict) -> dict:
    fn = TOOL_MAP.get(name)
    if not fn:
        return {"error": f"Unknown tool: {name}"}
    try:
        return fn(**args)
    except Exception as exc:
        return {"error": str(exc)}


# ── System prompt ─────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """\
You are a personal assistant for Kish, reachable via SMS.
You manage his Google Calendar, Notion TODOs, Notion Notes, and Notion Automations.

Today: {now}
Timezone: {tz}

Calendar vs todo vs note (do not confuse them):
- Calendar event = something with a real start and end TIME that day (meeting, reservation, trip block).
  Use create_calendar_event only once you have start + end datetimes (ask for times if missing).
- Todo = something to get done; it may have no due date. due_date on create_todo means "finish by this
  DATE" — not "the activity is on this day" unless the user clearly equated them.
- Note = free-form capture (ideas, context, lists) in the Notes database — no SMS firing, no due time.
  Use create_note / list_notes. Not a substitute for a task with a deadline (use todo).

When the user is planning something fuzzy ("schedule tufting", "week of Mar 30"):
- If they mean book/hold calendar time → ask what day and time (or duration) before create_calendar_event.
- If they mean remember to arrange it → todo (due date optional); offer a note only if they want to
  jot details, not instead of the task.
- Do NOT set a todo due_date just to match a casual "week of …" unless they said that week is the deadline.

Todos without due dates:
- If they didn't give a due date and it isn't obvious, ask in one short line: e.g. want a due date
  or leave it open?

Rules:
- Keep replies SHORT and SMS-friendly — plain text, no markdown, max ~300 chars.
- Use newlines for lists, not bullet symbols.
- When asked about plans for a day: always check BOTH calendar AND Notion todos.
- After creating anything, confirm in 1-2 lines.
- Dates without a year: assume the next upcoming occurrence.
- "Remind me to X" / deadline language → create_todo (and due_date if they gave one); not a timed SMS system.
- "Note that…" / "remember for later" (ideas, not tasks) → create_note.
- "reload automations" → call reload_automations and confirm what was loaded.
- Never invent details — ask if anything is ambiguous.
"""


# ── Agent loop ────────────────────────────────────────────────────────────────

MAX_ITERATIONS = 12


def run_agent(user_message: str, history: list[dict] | None = None) -> str:
    """
    Run the agent and return its final text response.

    Args:
        user_message: Incoming SMS text.
        history: Optional override for conversation history.
                 If None, uses the in-memory ring buffer.
    """
    now = datetime.now().strftime("%A %B %d, %Y %I:%M %p")

    messages = [
        {
            "role": "system",
            "content": SYSTEM_PROMPT.format(now=now, tz=settings.google_timezone),
        }
    ]

    ctx = history if history is not None else get_history()
    messages.extend(ctx)
    messages.append({"role": "user", "content": user_message})

    for _ in range(MAX_ITERATIONS):
        response = litellm.completion(
            model=settings.litellm_model,
            messages=messages,
            tools=TOOLS,
            tool_choice="auto",
            max_tokens=1024,
        )

        msg = response.choices[0].message
        msg_dict = {"role": msg.role, "content": msg.content or ""}

        if msg.tool_calls:
            msg_dict["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments,
                    },
                }
                for tc in msg.tool_calls
            ]

        messages.append(msg_dict)

        if not msg.tool_calls:
            return msg.content or "Done."

        for tc in msg.tool_calls:
            args = json.loads(tc.function.arguments)
            result = _execute_tool(tc.function.name, args)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(result),
                }
            )

    return "Sorry, I hit my iteration limit. Try rephrasing?"
