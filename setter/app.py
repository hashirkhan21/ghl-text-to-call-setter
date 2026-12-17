"""Webhook endpoints. Run: uvicorn setter.app:app

  POST /webhooks/ghl/inbound-sms   GHL workflow "Customer Replied" -> custom webhook (phone, message)
  POST /webhooks/ghl/appointment   GHL workflow "Appointment Status" or the AppointmentCreate webhook
  POST /webhooks/vapi              Vapi server URL: tool-calls and end-of-call-report
  POST /tasks/run-callbacks        call every minute from a cron
Requests must carry the shared secret in X-Webhook-Secret.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

from fastapi import FastAPI, Header, HTTPException, Request

from .engine import Engine
from .ghl import GHLClient
from .memory import Memory
from .voice import VapiClient, parse_tool_calls


def build_engine() -> Engine:
    return Engine(Memory(os.environ.get("SETTER_DB", "setter.db")),
                  GHLClient(os.environ["GHL_TOKEN"], os.environ["GHL_LOCATION_ID"]),
                  VapiClient(os.environ["VAPI_API_KEY"], os.environ["VAPI_ASSISTANT_ID"],
                             os.environ["VAPI_PHONE_NUMBER_ID"]),
                  calendar_id=os.environ["GHL_CALENDAR_ID"], tz=os.environ.get("COACH_TZ", "America/Chicago"))


def create_app(engine: Engine | None = None, secret: str | None = None, clock=None) -> FastAPI:
    app = FastAPI(title="GHL text-to-call setter")
    state = {"engine": engine}
    secret = secret if secret is not None else os.environ.get("WEBHOOK_SECRET", "")
    clock = clock or (lambda: datetime.now(timezone.utc))

    def eng() -> Engine:
        if state["engine"] is None:
            state["engine"] = build_engine()
        return state["engine"]

    def check(token: str | None):
        if not secret or token != secret:
            raise HTTPException(401, "bad secret")

    @app.post("/webhooks/ghl/inbound-sms")
    async def inbound_sms(req: Request, x_webhook_secret: str | None = Header(None)):
        check(x_webhook_secret)
        body = await req.json()
        phone = body.get("phone") or body.get("contact", {}).get("phone")
        text = body.get("message") or body.get("body") or ""
        if isinstance(text, dict):
            text = text.get("body", "")
        return {"result": eng().on_inbound_sms(phone, text, clock())}

    @app.post("/webhooks/ghl/appointment")
    async def appointment(req: Request, x_webhook_secret: str | None = Header(None)):
        check(x_webhook_secret)
        return {"result": eng().on_appointment_webhook(await req.json(), clock())}

    @app.post("/webhooks/vapi")
    async def vapi(req: Request, x_webhook_secret: str | None = Header(None)):
        check(x_webhook_secret)
        payload = await req.json()
        msg = payload.get("message", payload)
        if msg.get("type") == "tool-calls":
            phone, calls = parse_tool_calls(payload)
            return {"results": [{"toolCallId": tid, "result": eng().handle_tool(phone, name, args, clock())}
                                for tid, name, args in calls]}
        if msg.get("type") == "end-of-call-report":
            call = msg.get("call") or {}
            phone = (call.get("customer") or {}).get("number")
            eng().on_call_ended(phone, clock(), float(msg.get("durationSeconds") or 0),
                                (msg.get("artifact") or {}).get("transcript") or msg.get("transcript") or "",
                                msg.get("cost"), ended_reason=msg.get("endedReason"))
        return {"ok": True}

    @app.post("/tasks/run-callbacks")
    async def run_callbacks(x_webhook_secret: str | None = Header(None)):
        check(x_webhook_secret)
        return {"results": eng().run_due_callbacks(clock())}

    return app


app = create_app() if os.environ.get("GHL_TOKEN") else None
