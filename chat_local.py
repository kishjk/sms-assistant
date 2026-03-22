#!/usr/bin/env python3
"""
Chat with the SMS agent locally — no Twilio, same logic as POST /sms.

Uses your .env (LLM, Notion, Google Calendar, etc.). Does not start the web server
or scheduler; for scheduled automations run main.py separately if needed.

  uv run python chat_local.py

Commands:
  /quit, /exit   — leave the loop
  /clear         — wipe in-memory conversation history (same process)
"""
from __future__ import annotations

import sys

# Enables line editing / history in the terminal
try:
    import readline  # noqa: F401
except ImportError:
    pass

from agent import append_history, clear_history, run_agent


def main() -> int:
    print(
        "Local agent — type a message and press Enter. "
        "/quit to exit, /clear to reset history.\n"
    )
    while True:
        try:
            line = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        low = line.lower()
        if low in ("/quit", "/exit", "quit", "exit"):
            break
        if low == "/clear":
            clear_history()
            print("(conversation history cleared)\n")
            continue

        try:
            reply = run_agent(line)
        except Exception as exc:
            print(f"error> {exc}\n", file=sys.stderr)
            continue

        append_history("user", line)
        append_history("assistant", reply)
        print(f"bot> {reply}\n")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
