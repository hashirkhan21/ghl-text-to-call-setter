"""Webhook endpoints. Run: uvicorn setter.app:app

  POST /webhooks/ghl/inbound-sms   GHL workflow "Customer Replied" -> custom webhook (phone, message)
  POST /webhooks/ghl/appointment   GHL workflow "Appointment Status" or the AppointmentCreate webhook
  POST /webhooks/ghl/rep-takeover  GHL workflow "Contact Tag added: ai-setter-paused" (contact_id)
  POST /webhooks/vapi              Vapi server URL: tool-calls and end-of-call-report
  POST /webhooks/retell/function   Retell custom functions (same five tools)
  POST /webhooks/retell/events     Retell agent webhook: call_ended
  POST /tasks/run-callbacks        call every minute from a cron
  GET  /health                     no secret needed; checks the database answers
Requests must carry the shared secret in X-Webhook-Secret, or as ?secret= on the URL where a
platform can't add headers. VOICE_PROVIDER=vapi (default) or retell picks who places the calls.
"""
from __future__ import annotations

import hmac
import os
import re
from datetime import datetime, UTC

import logging

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from . import config
from .http import APIError

from .engine import Engine
from .ghl import GHLClient
from .memory import Memory
from .voice import RetellClient, VapiClient, parse_retell_call_ended, parse_retell_function, parse_tool_calls


log = logging.getLogger("setter")


class _HideSecretInAccessLog(logging.Filter):
    """uvicorn's access log prints the full path, so a webhook sent with ?secret=... would put the
    shared secret in every log line. Replace its value before the line is written."""

    _SECRET = re.compile(r"(secret=)[^&\s\"]+", re.I)

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(self._SECRET.sub(r"\1***", a) if isinstance(a, str) else a for a in record.args)
        if isinstance(record.msg, str):
            record.msg = self._SECRET.sub(r"\1***", record.msg)
        return True


_ACCESS_FILTER = _HideSecretInAccessLog()


def build_voice():
    if os.environ.get("VOICE_PROVIDER", "vapi").lower() == "retell":
        return RetellClient(os.environ["RETELL_API_KEY"], os.environ["RETELL_FROM_NUMBER"],
                            os.environ.get("RETELL_AGENT_ID"))
    return VapiClient(os.environ["VAPI_API_KEY"], os.environ["VAPI_ASSISTANT_ID"], os.environ["VAPI_PHONE_NUMBER_ID"])


def build_engine() -> Engine:
    found = config.problems()
    if found:
        raise RuntimeError("Setter config is incomplete:\n" + "\n".join(f"- {p}" for p in found))
    return Engine(Memory(os.environ.get("SETTER_DB", "setter.db")),
                  GHLClient(os.environ["GHL_TOKEN"], os.environ["GHL_LOCATION_ID"]),
                  build_voice(),
                  calendar_id=os.environ["GHL_CALENDAR_ID"], tz=os.environ.get("COACH_TZ", "America/Chicago"),
                  coach_name=os.environ.get("COACH_NAME", "the coach"),
                  business_name=os.environ.get("BUSINESS_NAME", "the coaching team"))


def create_app(engine: Engine | None = None, secret: str | None = None, clock=None) -> FastAPI:
    app = FastAPI(title="GHL text-to-call setter")
    access = logging.getLogger("uvicorn.access")
    if _ACCESS_FILTER not in access.filters:
        access.addFilter(_ACCESS_FILTER)
    state = {"engine": engine}
    secret = secret if secret is not None else os.environ.get("WEBHOOK_SECRET", "")
    clock = clock or (lambda: datetime.now(UTC))

    def eng() -> Engine:
        if state["engine"] is None:
            state["engine"] = build_engine()
        return state["engine"]

    @app.exception_handler(APIError)
    async def upstream_failed(req: Request, e: APIError):
        # GHL / Vapi / Retell said no or timed out. 502 tells the caller to retry later; GHL and
        # the voice platforms retry webhooks, and the inbound-SMS dedupe keeps a retry from doubling up.
        log.error("upstream API failed on %s: %s", req.url.path, e)
        return JSONResponse({"error": "upstream API failed", "status": e.status}, status_code=502)

    @app.get("/health")
    async def health():
        eng().m.db.execute("select 1")
        return {"ok": True}

    async def json_object(req: Request) -> dict:
        """The request body as a JSON object, or a 400. A malformed webhook used to raise a 500,
        which GHL and the voice platforms retry over and over."""
        try:
            body = await req.json()
        except ValueError:
            raise HTTPException(400, "body must be JSON") from None
        if not isinstance(body, dict):
            raise HTTPException(400, "body must be a JSON object")
        return body

    def check(token: str | None, req: Request | None = None):
        token = token or (req.query_params.get("secret") if req else None)
        if not secret or not token or not hmac.compare_digest(token, secret):
            raise HTTPException(401, "bad secret")

    @app.post("/webhooks/ghl/inbound-sms")
    async def inbound_sms(req: Request, x_webhook_secret: str | None = Header(None)):
        check(x_webhook_secret, req)
        body = await json_object(req)
        contact = body.get("contact") if isinstance(body.get("contact"), dict) else {}
        phone = body.get("phone") or contact.get("phone")
        text = body.get("message") or body.get("body") or ""
        message_id = body.get("messageId") or body.get("message_id")
        if isinstance(text, dict):
            message_id = message_id or text.get("id")
            text = text.get("body", "")
        text = text if isinstance(text, str) else str(text)
        if message_id and not eng().m.first_time(str(message_id)):
            return {"result": "duplicate_ignored"}  # a retried webhook must not queue or text twice
        try:
            tz = body.get("timezone") or contact.get("timezone")
            return {"result": eng().on_inbound_sms(phone, text, clock(), lead_timezone=tz)}
        except Exception:
            if message_id:
                eng().m.forget_message(str(message_id))  # failed, so the retry must be processed
            raise

    @app.post("/webhooks/ghl/appointment")
    async def appointment(req: Request, x_webhook_secret: str | None = Header(None)):
        check(x_webhook_secret, req)
        return {"result": eng().on_appointment_webhook(await json_object(req), clock())}

    @app.post("/webhooks/ghl/rep-takeover")
    async def rep_takeover(req: Request, x_webhook_secret: str | None = Header(None)):
        check(x_webhook_secret, req)
        body = await json_object(req)
        contact = body.get("contact") if isinstance(body.get("contact"), dict) else {}
        cid = body.get("contact_id") or body.get("contactId") or contact.get("id")
        return {"result": eng().on_rep_takeover(cid, clock(), body.get("rep") or body.get("user"))}

    @app.post("/webhooks/vapi")
    async def vapi(req: Request, x_webhook_secret: str | None = Header(None)):
        check(x_webhook_secret, req)
        payload = await json_object(req)
        msg = payload.get("message", payload)
        if msg.get("type") == "tool-calls":
            phone, calls = parse_tool_calls(payload)
            return {"results": [{"toolCallId": tid, "result": eng().handle_tool(phone, name, args, clock())}
                                for tid, name, args in calls]}
        if msg.get("type") == "end-of-call-report":
            call = msg.get("call") or {}
            phone = (call.get("customer") or {}).get("number")
            result = eng().on_call_ended(phone, clock(), float(msg.get("durationSeconds") or 0),
                                         (msg.get("artifact") or {}).get("transcript") or msg.get("transcript") or "",
                                         msg.get("cost"), ended_reason=msg.get("endedReason"), call_id=call.get("id"))
            return {"ok": True, "result": result}
        return {"ok": True}

    @app.post("/webhooks/retell/function")
    async def retell_function(req: Request, x_webhook_secret: str | None = Header(None)):
        check(x_webhook_secret, req)
        phone, name, args = parse_retell_function(await json_object(req))
        return {"result": eng().handle_tool(phone, name, args, clock())}

    @app.post("/webhooks/retell/events")
    async def retell_events(req: Request, x_webhook_secret: str | None = Header(None)):
        check(x_webhook_secret, req)
        ended = parse_retell_call_ended(await json_object(req))
        if ended:
            phone = ended.pop("phone")
            result = eng().on_call_ended(phone, clock(), ended.pop("seconds"), ended.pop("transcript"), **ended)
            return {"ok": True, "result": result}
        return {"ok": True}

    @app.post("/tasks/run-callbacks")
    async def run_callbacks(req: Request, x_webhook_secret: str | None = Header(None)):
        check(x_webhook_secret, req)
        return {"results": eng().run_due_callbacks(clock())}

    return app


def __getattr__(name: str):
    # `uvicorn setter.app:app` builds the live app on first access, so importing this module in
    # tests needs no environment, and a live start with missing settings fails with the full list.
    if name == "app":
        found = config.problems()
        if found:
            raise RuntimeError("Setter config is incomplete:\n" + "\n".join(f"- {p}" for p in found))
        globals()["app"] = application = create_app()
        return application
    raise AttributeError(name)
