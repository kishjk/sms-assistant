"""
Notion API 2025-09+: database rows are queried via data_sources, not databases.query.

Query responses often return partial pages (id only). We expand those with pages.retrieve
so callers always get ``properties``.
"""
from __future__ import annotations

import re

from notion_client import Client

# normalized database_id -> default data source id (one lookup per DB per process)
_ds_cache: dict[str, str] = {}

# DBs we've already synced row schema onto the default data source (this process only)
_row_schema_ok: set[str] = set()

# Columns expected on each app's Notion DB (beyond the default title column "Name").
# Under API 2025-09+, ``databases.create`` may not copy these onto the data source; pages and
# queries use the data source schema, so we PATCH missing keys once per database.
TODO_DS_PROPERTIES = {
    "Done": {"checkbox": {}},
    "Due": {"date": {}},
    "Notes": {"rich_text": {}},
}
NOTE_DS_PROPERTIES = {
    "Body": {"rich_text": {}},
}
AUTOMATION_DS_PROPERTIES = {
    "Schedule": {"rich_text": {}},
    "Action Type": {
        "select": {
            "options": [
                {"name": "morning_digest", "color": "blue"},
                {"name": "agent_task", "color": "purple"},
                {"name": "send_message", "color": "orange"},
            ]
        }
    },
    "Action Config": {"rich_text": {}},
    "Enabled": {"checkbox": {}},
    "Last Run": {"date": {}},
}


def normalize_notion_uuid(value: str) -> str:
    """Canonical hyphenated lowercase UUID for Notion paths (env may omit dashes)."""
    s = value.strip()
    hex_only = re.sub(r"[^0-9a-fA-F]", "", s)
    if len(hex_only) == 32:
        h = hex_only.lower()
        return f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"
    if re.fullmatch(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
        s,
    ):
        return s.lower()
    return s

_MAX_QUERY_PAGES = 100


def data_source_id_for_database(client: Client, database_id: str) -> str:
    nid = normalize_notion_uuid(database_id)
    if nid in _ds_cache:
        return _ds_cache[nid]
    db = client.databases.retrieve(nid)
    sources = db.get("data_sources") or []
    if not sources:
        raise ValueError(
            f"Notion database {nid!r} has no data_sources; cannot query rows."
        )
    ds_id = sources[0]["id"]
    _ds_cache[nid] = ds_id
    return ds_id


def ensure_data_source_row_schema(
    client: Client, database_id: str, properties: dict
) -> None:
    """Add any missing properties on the database's primary data source (idempotent)."""
    nid = normalize_notion_uuid(database_id)
    if nid in _row_schema_ok:
        return
    ds_id = data_source_id_for_database(client, nid)
    current = client.data_sources.retrieve(ds_id).get("properties") or {}
    missing = {k: v for k, v in properties.items() if k not in current}
    if missing:
        client.data_sources.update(ds_id, properties=missing)
    _row_schema_ok.add(nid)


def parent_for_new_database_row(client: Client, database_id: str) -> dict:
    """
    Parent payload for ``pages.create`` when adding a database row.

    Current Notion versions reject ``type: data_source_id`` here; ``database_id`` alone is valid.
    """
    _ = client
    return {"database_id": normalize_notion_uuid(database_id)}


def _expand_result_pages(client: Client, results: list) -> list[dict]:
    out: list[dict] = []
    for item in results:
        if item.get("object") != "page":
            continue
        if item.get("properties"):
            out.append(item)
        else:
            out.append(client.pages.retrieve(item["id"]))
    return out


def query_database(client: Client, database_id: str, **kwargs) -> dict:
    """
    Run data-source query(ies) for a database id.

    Follows pagination and expands partial page stubs to full page objects.

    Pass ``max_results`` to stop after enough rows (not sent to Notion; used locally).
    """
    max_results = kwargs.pop("max_results", None)

    ds_id = data_source_id_for_database(client, database_id)
    body = dict(kwargs)
    body["result_type"] = "page"
    # We paginate internally; strip any single-page cursor from caller
    body.pop("start_cursor", None)

    merged: list[dict] = []
    start_cursor: str | None = None

    for _ in range(_MAX_QUERY_PAGES):
        req_body = {**body}
        if start_cursor:
            req_body["start_cursor"] = start_cursor
        resp = client.data_sources.query(ds_id, **req_body)
        merged.extend(_expand_result_pages(client, resp.get("results") or []))
        if max_results is not None and len(merged) >= max_results:
            merged = merged[:max_results]
            break
        if not resp.get("has_more"):
            break
        start_cursor = resp.get("next_cursor")
        if not start_cursor:
            break

    return {"results": merged, "has_more": False, "next_cursor": None}
