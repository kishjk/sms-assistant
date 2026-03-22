# Personal SMS Assistant

Text your own number to manage Google Calendar and Notion — powered by LiteLLM + Claude.
No external database. Notion is the source of truth for everything except calendar events.

---

## Architecture

```
Your phone ↔ Twilio ↔ FastAPI /sms ↔ LiteLLM agent
                                           ↕
                          Google Calendar  |  Notion
                          (events)         |  (TODOs · Notes · Automations)

APScheduler jobs ← loaded from Notion Automations database at startup
                 ← reload any time by texting "reload automations"
```

---

## What it does

| Text this | What happens |
|---|---|
| "What do I have Thursday?" | Checks Calendar + Notion TODOs |
| "Hanging with Jake Thurs 3-6pm" | Creates Google Calendar event |
| "Note: lease questions for lawyer" | Saves to Notion Notes |
| "Add TODO: review lease by Friday" | Adds to Notion TODOs |
| "What are my open todos?" | Lists Notion TODOs |
| "Done with the lease review" | Marks Notion TODO complete |
| "reload automations" | Re-reads Notion Automations DB, rebuilds jobs |
| "what automations are loaded?" | Lists current scheduled jobs |
| 7am (configured in Notion) | Morning digest SMS |

---

## Notion databases required

Create three databases and share them with your integration (or run `create_notion_databases.py`).

### 1. TODOs
| Property | Type |
|---|---|
| Name | Title |
| Done | Checkbox |
| Due | Date |
| Notes | Text |

### 2. Notes
| Property | Type | Notes |
|---|---|---|
| Name | Title | Short headline |
| Body | Text | Full note / details |

To rename an old “Reminders” database in the Notion sidebar after migrating:

`uv run python rename_notion_notes_db.py`

### 3. Automations
| Property | Type | Notes |
|---|---|---|
| Name | Title | e.g. "Morning digest" |
| Schedule | Text | Cron or shorthand (see below) |
| Action Type | Select | See action types below |
| Action Config | Text | Depends on action type |
| Enabled | Checkbox | Uncheck to pause without deleting |
| Last Run | Date | Stamped automatically |

#### Schedule formats
```
0 7 * * *          →  daily at 7:00am  (5-field cron)
0 9 * * 1          →  every Monday at 9am
every 5 minutes    →  interval trigger
every 2 hours      →  interval trigger
```

#### Action types
| Value | What it does | Action Config |
|---|---|---|
| `morning_digest` | Today's events + open TODOs + recent notes → SMS | (unused) |
| `send_message` | Send a fixed SMS | The message text |
| `agent_task` | Run the agent with a prompt → SMS reply | The prompt |

#### Example automation rows
| Name | Schedule | Action Type | Action Config | Enabled |
|---|---|---|---|---|
| Morning digest | `0 7 * * *` | morning_digest | | ✓ |
| Weekly prep | `0 18 * * 0` | agent_task | Check my calendar for next week and send me a summary with things I might be forgetting to prepare. | ✓ |
| Friday EOD nudge | `0 17 * * 5` | send_message | End of week — any loose ends to close? | ✓ |

---

## Setup

### 1. Install
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Twilio
1. Sign up at [twilio.com](https://twilio.com) → grab Account SID, Auth Token, phone number.
2. Webhook URL (after deploy): Console → Phone Numbers → your number → Messaging → Webhook → `https://your-domain/sms`

### 3. Google Calendar OAuth
1. [Google Cloud Console](https://console.cloud.google.com) → New project → Enable Calendar API
2. Credentials → OAuth 2.0 Client ID → Desktop app → download → save as `credentials.json`
3. One-time auth flow:
   ```bash
   python -c "from tools.calendar_tools import get_calendar_service; get_calendar_service()"
   ```
   Browser opens → approve → `token.json` saved (auto-refreshes forever).

> **Work calendar**: Share your work calendar with your personal Google account.
> It appears automatically in the primary calendar feed.

### 4. Notion
1. [notion.so/my-integrations](https://www.notion.so/my-integrations) → New integration
2. Enable: Read, Insert, Update content
3. Copy the Internal Integration Secret
4. Create the three databases (or run `create_notion_databases.py`), share each with the integration
5. Copy each database ID from its URL: `notion.so/<workspace>/<DATABASE_ID>?v=...`

### 5. Configure
```bash
cp .env.example .env
# Fill in all values
```

### 6. Run locally
```bash
python main.py
# In another terminal:
ngrok http 8000  # paste the https URL into Twilio webhook
```

### 7. Deploy (Fly.io — free tier)
```bash
flyctl launch
flyctl secrets import < .env
flyctl deploy
```

---

## Project layout

```
sms-assistant/
├── main.py                  ← FastAPI + Twilio webhook
├── agent.py                 ← LiteLLM loop, tool schemas, in-memory history
├── scheduler.py             ← Dynamic APScheduler — jobs from Notion
├── config.py                ← Settings from .env
├── tools/
│   ├── calendar_tools.py    ← Google Calendar read/create
│   ├── notion_tools.py      ← TODOs CRUD + search
│   ├── note_tools.py        ← Notion Notes CRUD
│   └── automation_tools.py  ← Load/parse Notion Automations
├── credentials.json         ← Google OAuth (you add this)
├── token.json               ← Auto-generated after first auth
├── .env
└── requirements.txt
```

No `db.py`. No `assistant.db`. All state lives in Notion or Google Calendar.

---

## Reloading automations

Any time you edit the Automations database in Notion, text:
```
reload automations
```
The service re-reads Notion, tears down all existing automation jobs, and rebuilds them.

---

## Adding a new action type

1. Write an executor function in `scheduler.py` following the `_run_*` pattern.
2. Add a `elif action_type == "your_type":` branch in `_make_job_fn()`.
3. Add your new select option to the Notion Automations database.
4. Text "reload automations".
