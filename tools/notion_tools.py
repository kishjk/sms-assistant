"""
Notion tools.

Your Notion database must have these properties:
  - Name        (title)
  - Done        (checkbox)
  - Due         (date)
  - Notes       (rich_text)   ← optional but recommended

Share the database with your integration at:
  https://www.notion.so/<your-db>?v=... → Share → invite integration
"""
from notion_client import Client

from config import settings
from tools.notion_api import (
    TODO_DS_PROPERTIES,
    ensure_data_source_row_schema,
    parent_for_new_database_row,
    query_database,
)

_notion = Client(auth=settings.notion_api_key)


def _ensure_todo_schema() -> None:
    ensure_data_source_row_schema(
        _notion, settings.notion_todo_database_id, TODO_DS_PROPERTIES
    )


def _title_text(page: dict) -> str:
    props = page.get("properties") or {}
    block = props.get("Name") or {}
    title = block.get("title", [])
    return title[0]["plain_text"] if title else "Untitled"


def _prop_checkbox(props: dict, key: str) -> bool:
    block = props.get(key) or {}
    if block.get("type") == "checkbox":
        return bool(block.get("checkbox"))
    if "checkbox" in block:
        return bool(block["checkbox"])
    return False


def _prop_date_start(props: dict, key: str) -> str | None:
    block = props.get(key) or {}
    d = block.get("date") or {}
    return d.get("start")


def _prop_notes_plain(props: dict, key: str) -> str:
    block = props.get(key) or {}
    parts = block.get("rich_text", [])
    return " ".join(b.get("plain_text", "") for b in parts)


def get_todos(filter_done: bool = True) -> list[dict]:
    """
    Fetch TODOs from Notion.

    Args:
        filter_done: If True (default), only return incomplete items.
    """
    _ensure_todo_schema()
    db_id = settings.notion_todo_database_id
    # Avoid server-side checkbox filters — some data-source queries reject them;
    # fetch rows and filter in process (fine for personal todo DB sizes).
    response = query_database(_notion, db_id, page_size=100)

    todos = []
    for page in response["results"]:
        props = page.get("properties")
        if not props:
            continue
        done = _prop_checkbox(props, "Done")
        if filter_done and done:
            continue
        due_raw = _prop_date_start(props, "Due")
        notes = _prop_notes_plain(props, "Notes")

        todos.append(
            {
                "id": page["id"],
                "title": _title_text(page),
                "due": due_raw,
                "done": done,
                "notes": notes,
                "url": page.get("url"),
            }
        )

    todos.sort(key=lambda t: (t["due"] is None, t["due"] or ""))
    return todos


def create_todo(title: str, due_date: str = None, notes: str = "") -> dict:
    """
    Create a TODO in Notion.

    Args:
        title: The task name.
        due_date: ISO date string e.g. "2025-01-15" (optional).
        notes: Extra context (optional).
    """
    properties: dict = {
        "Name": {
            "title": [{"type": "text", "text": {"content": title[:2000]}}],
        },
        "Done": {"checkbox": False},
    }

    if due_date:
        properties["Due"] = {"date": {"start": due_date}}

    if notes:
        properties["Notes"] = {
            "rich_text": [{"type": "text", "text": {"content": notes[:2000]}}]
        }

    _ensure_todo_schema()
    db_id = settings.notion_todo_database_id
    page = _notion.pages.create(
        parent=parent_for_new_database_row(_notion, db_id),
        properties=properties,
    )
    if not page.get("properties"):
        page = _notion.pages.retrieve(page["id"])

    return {
        "id": page["id"],
        "title": title,
        "due": due_date,
        "url": page.get("url"),
    }


def complete_todo(todo_id: str) -> dict:
    """Mark a TODO as done by its Notion page ID."""
    _ensure_todo_schema()
    _notion.pages.update(
        page_id=todo_id,
        properties={"Done": {"checkbox": True}},
    )
    return {"id": todo_id, "status": "completed"}


def search_notion(query: str) -> list[dict]:
    """
    Full-text search across all Notion pages/databases shared with the integration.

    Args:
        query: What to search for.
    """
    response = _notion.search(query=query, page_size=8)
    results = []
    for item in response["results"]:
        if item["object"] == "page":
            props = item.get("properties", {})
            # Try common title property names
            title = ""
            for key in ("Name", "Title", "title"):
                raw = props.get(key, {}).get("title", [])
                if raw:
                    title = raw[0]["plain_text"]
                    break
            results.append(
                {
                    "id": item["id"],
                    "title": title or "Untitled",
                    "url": item.get("url"),
                    "last_edited": item.get("last_edited_time"),
                }
            )
    return results
