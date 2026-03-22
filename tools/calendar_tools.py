"""
Google Calendar tools.

First run (from repo root): uv run python -c \\
  "from tools.calendar_tools import get_calendar_service; get_calendar_service()"

Google Cloud setup (same project as ``credentials.json``):

1. **OAuth client type** — Prefer **Desktop app** when creating the client ID, then
   download the JSON as ``credentials.json``. Desktop clients are meant for this
   loopback flow.

   If you use **Web application** instead, open *that* client in Credentials and
   under **Authorized redirect URIs** add the URI printed when this script runs
   (must match **exactly**, including trailing ``/`` and host — we use loopback IP).

2. **OAuth consent screen** — For **Testing** mode, add your Google account under
   **Audience → Test users**. Calendar is a sensitive scope; non–test users are
   blocked until the app is published/verified.

3. Enable **Google Calendar API** for the project (APIs & Services → Library).
"""
import os
import pickle
from datetime import datetime, timedelta

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from config import settings

SCOPES = ["https://www.googleapis.com/auth/calendar"]

# Must match an authorized redirect URI on your OAuth client (Google uses 127.0.0.1 in desktop docs).
_OAUTH_LOOPBACK_HOST = "127.0.0.1"


def get_calendar_service():
    creds = None
    if os.path.exists(settings.google_token_path):
        with open(settings.google_token_path, "rb") as fh:
            creds = pickle.load(fh)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(
                settings.google_credentials_path, SCOPES
            )
            port = settings.google_oauth_local_port
            redirect = f"http://{_OAUTH_LOOPBACK_HOST}:{port}/"
            print(
                "Calendar OAuth: register this exact redirect URI on your OAuth client "
                f"(Credentials → your client ID → Authorized redirect URIs):\n  {redirect}\n"
                f"(Port from GOOGLE_OAUTH_LOCAL_PORT; default {port}.)"
            )
            creds = flow.run_local_server(
                host=_OAUTH_LOOPBACK_HOST,
                port=port,
            )
        with open(settings.google_token_path, "wb") as fh:
            pickle.dump(creds, fh)

    return build("calendar", "v3", credentials=creds)


def _parse_event(
    e: dict,
    *,
    calendar_label: str = "",
    calendar_id: str = "",
) -> dict:
    return {
        "id": e["id"],
        "title": e.get("summary", "Untitled"),
        "start": e["start"].get("dateTime", e["start"].get("date")),
        "end": e["end"].get("dateTime", e["end"].get("date")),
        "description": e.get("description", ""),
        "location": e.get("location", ""),
        "calendar": calendar_label
        or e.get("organizer", {}).get("email")
        or "",
        "calendar_id": calendar_id,
    }


def _iter_calendar_entries(service) -> list[tuple[str, str]]:
    """(calendar_id, human label) for each list entry we should read events from."""
    entries: list[tuple[str, str]] = []
    page_token: str | None = None
    while True:
        kwargs: dict = {"maxResults": 250}
        if page_token:
            kwargs["pageToken"] = page_token
        cl = service.calendarList().list(**kwargs).execute()
        for c in cl.get("items", []):
            if c.get("deleted"):
                continue
            # Need at least reader to list event details
            role = c.get("accessRole", "")
            if role in ("freeBusyReader",):
                continue
            if role not in ("reader", "writer", "owner"):
                continue
            cal_id = c["id"]
            label = c.get("summaryOverride") or c.get("summary") or cal_id
            entries.append((cal_id, label))
        page_token = cl.get("nextPageToken")
        if not page_token:
            break
    return entries


def get_events(date_str: str = None, days_ahead: int = 1) -> list[dict]:
    """
    Get calendar events from every calendar in the user's calendar list (not only primary).

    Args:
        date_str: ISO datetime string for the start of the range (defaults to today).
        days_ahead: Number of days to include (default 1 = just that day).
    """
    service = get_calendar_service()

    if date_str:
        start = datetime.fromisoformat(date_str.replace("Z", ""))
        # Snap to start of day so "Thursday" queries get all-day events too
        start = start.replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

    end = start + timedelta(days=days_ahead)
    time_min = start.isoformat() + "Z"
    time_max = end.isoformat() + "Z"

    combined: list[dict] = []
    for cal_id, cal_label in _iter_calendar_entries(service):
        try:
            page_token: str | None = None
            while True:
                kwargs: dict = {
                    "calendarId": cal_id,
                    "timeMin": time_min,
                    "timeMax": time_max,
                    "singleEvents": True,
                    "orderBy": "startTime",
                    "maxResults": 250,
                }
                if page_token:
                    kwargs["pageToken"] = page_token
                events_result = service.events().list(**kwargs).execute()
                for e in events_result.get("items", []):
                    combined.append(
                        _parse_event(
                            e,
                            calendar_label=cal_label,
                            calendar_id=cal_id,
                        )
                    )
                page_token = events_result.get("nextPageToken")
                if not page_token:
                    break
        except HttpError:
            continue

    combined.sort(key=lambda ev: ev.get("start") or "")
    return combined


def create_event(
    title: str,
    start_datetime: str,
    end_datetime: str,
    description: str = "",
    location: str = "",
) -> dict:
    """
    Create a calendar event.

    Args:
        title: Event name.
        start_datetime: ISO 8601 string e.g. "2025-01-15T15:00:00".
        end_datetime: ISO 8601 string e.g. "2025-01-15T18:00:00".
        description: Optional notes.
        location: Optional location.
    """
    service = get_calendar_service()

    event_body = {
        "summary": title,
        "description": description,
        "location": location,
        "start": {"dateTime": start_datetime, "timeZone": settings.google_timezone},
        "end": {"dateTime": end_datetime, "timeZone": settings.google_timezone},
    }

    created = service.events().insert(calendarId="primary", body=event_body).execute()
    return {
        "id": created["id"],
        "title": created.get("summary"),
        "start": created["start"].get("dateTime"),
        "end": created["end"].get("dateTime"),
        "link": created.get("htmlLink"),
    }
