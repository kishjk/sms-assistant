"""
FastAPI app — Twilio webhook + outbound send_sms().
Conversation history is in-memory (agent.py ring buffer).
No SQLite — all persistence is Notion or Google Calendar.
"""
import logging

import uvicorn
from fastapi import FastAPI, Form, Response
from twilio.rest import Client as TwilioClient
from twilio.twiml.messaging_response import MessagingResponse

from agent import append_history, get_history, run_agent
from config import settings
from scheduler import start_scheduler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
)
logger = logging.getLogger(__name__)

app = FastAPI(title="SMS Assistant")
_twilio = TwilioClient(settings.twilio_account_sid, settings.twilio_auth_token)


def send_sms(message: str) -> None:
    """Send an outbound SMS to your own number. Splits at 1550 chars if needed."""
    chunks = [message[i : i + 1550] for i in range(0, len(message), 1550)]
    for chunk in chunks:
        _twilio.messages.create(
            body=chunk,
            from_=settings.twilio_phone_number,
            to=settings.my_phone_number,
        )


@app.on_event("startup")
async def on_startup() -> None:
    start_scheduler()
    logger.info("SMS assistant ready.")


@app.get("/")
async def health():
    return {"status": "ok"}


@app.post("/sms")
async def receive_sms(From: str = Form(...), Body: str = Form(...)):
    """Twilio webhook for inbound SMS."""
    if From != settings.my_phone_number:
        logger.warning("Ignored message from unknown number: %s", From)
        return Response(content="", media_type="application/xml")

    logger.info("IN  [%s]: %s", From, Body[:120])

    reply = run_agent(Body)

    append_history("user", Body)
    append_history("assistant", reply)

    logger.info("OUT [%s]: %s", From, reply[:120])

    twiml = MessagingResponse()
    twiml.message(reply)
    return Response(content=str(twiml), media_type="application/xml")


if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
