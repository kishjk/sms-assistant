"""
Notion notes — quick capture and recall (no SMS scheduling).

Notes DB properties:
  - Name  (title)      — short headline
  - Body  (rich_text)  — full text / details
"""
from notion_client import Client

from config import settings
from tools.notion_api import (
    NOTE_DS_PROPERTIES,
    ensure_data_source_row_schema,
    parent_for_new_database_row,
    query_database,
)

_notion = Client(auth=settings.notion_api_key)
_DB = settings.notion_notes_database_id


def _ensure_note_schema() -> None:
    ensure_data_source_row_schema(_notion, _DB, NOTE_DS_PROPERTIES)


def _title_text(page: dict) -> str:
    props = page.get("properties") or {}
    t = (props.get("Name") or {}).get("title", [])
    return t[0]["plain_text"] if t else "Untitled"


def _body_plain(page: dict) -> str:
    props = page.get("properties") or {}
    blocks = (props.get("Body") or {}).get("rich_text", [])
    return " ".join(b.get("plain_text", "") for b in blocks).strip()


def create_note(title: str, body: str = "") -> dict:
    """Save a note to the Notes database."""
    _ensure_note_schema()
    properties: dict = {
        "Name": {"title": [{"type": "text", "text": {"content": title[:2000]}}]},
    }
    if body:
        properties["Body"] = {
            "rich_text": [{"type": "text", "text": {"content": body[:8000]}}]
        }

    page = _notion.pages.create(
        parent=parent_for_new_database_row(_notion, _DB),
        properties=properties,
    )
    if not page.get("properties"):
        page = _notion.pages.retrieve(page["id"])

    return {
        "id": page["id"],
        "title": title,
        "body": body,
        "url": page.get("url"),
    }


def list_notes(limit: int = 20) -> list[dict]:
    """Return most recently edited notes first."""
    _ensure_note_schema()
    response = query_database(_notion, _DB, page_size=100)
    rows: list[dict] = []
    for p in response["results"]:
        rows.append(
            {
                "id": p["id"],
                "title": _title_text(p),
                "body": _body_plain(p),
                "url": p.get("url"),
                "last_edited": p.get("last_edited_time"),
            }
        )
    rows.sort(key=lambda x: x["last_edited"] or "", reverse=True)
    return rows[:limit]


def delete_note(page_id: str) -> dict:
    """Archive a note."""
    _ensure_note_schema()
    _notion.pages.update(page_id=page_id, archived=True)
    return {"id": page_id, "status": "deleted"}
