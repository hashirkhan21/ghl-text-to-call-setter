"""Outbound calls on Vapi or Retell. Either way the agent gets the contact's memory as variables and
calls the same five tools (get_available_slots, update_preference, book_appointment,
transfer_to_human, opt_out), which the engine answers.

  Vapi    POST https://api.vapi.ai/call, assistantOverrides.variableValues;
          tools and the end-of-call report arrive at /webhooks/vapi (vapi/assistant.json)
  Retell  POST https://api.retellai.com/v2/create-phone-call, retell_llm_dynamic_variables;
          custom functions arrive at /webhooks/retell/function, call events at /webhooks/retell/events
          (retell/README.md)

Neither client has been run against a live Vapi or Retell account yet."""
from __future__ import annotations

import json

from .http import request_json


class VapiClient:
    def __init__(self, api_key: str, assistant_id: str, phone_number_id: str, **retry):
        self.api_key, self.assistant_id, self.phone_number_id = api_key, assistant_id, phone_number_id
        self.retry = retry

    def start_call(self, phone: str, variables: dict) -> str:
        body = {"assistantId": self.assistant_id, "phoneNumberId": self.phone_number_id,
                "customer": {"number": phone},
                "assistantOverrides": {"variableValues": variables}}
        return request_json("POST", "https://api.vapi.ai/call", {
            "Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}, body, **self.retry)["id"]


class RetellClient:
    def __init__(self, api_key: str, from_number: str, agent_id: str | None = None, **retry):
        self.api_key, self.from_number, self.agent_id, self.retry = api_key, from_number, agent_id, retry

    def start_call(self, phone: str, variables: dict) -> str:
        body = {"from_number": self.from_number, "to_number": phone,
                "retell_llm_dynamic_variables": {k: str(v) for k, v in variables.items()}}
        if self.agent_id:
            body["override_agent_id"] = self.agent_id
        return request_json("POST", "https://api.retellai.com/v2/create-phone-call", {
            "Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}, body,
            **self.retry)["call_id"]


class FakeVoice:
    def __init__(self):
        self.calls: list[dict] = []

    def start_call(self, phone, variables):
        self.calls.append({"phone": phone, "variables": variables})
        return f"call-{len(self.calls)}"


def parse_tool_calls(payload: dict) -> tuple[str | None, list[tuple[str, str, dict]]]:
    """Vapi 'tool-calls' server message -> (customer phone, [(tool_call_id, name, args)])."""
    msg = payload.get("message", payload)
    phone = (msg.get("call") or {}).get("customer", {}).get("number") or (msg.get("customer") or {}).get("number")
    out = []
    for tc in msg.get("toolCallList") or msg.get("toolCalls") or []:
        fn = tc.get("function", {})
        args = fn.get("arguments") or {}
        if isinstance(args, str):
            args = json.loads(args or "{}")
        out.append((tc.get("id"), fn.get("name"), args))
    return phone, out


def parse_retell_function(payload: dict) -> tuple[str | None, str, dict]:
    """Retell custom function request {name, args, call} -> (lead's phone, tool name, args)."""
    call = payload.get("call") or {}
    phone = call.get("to_number") if call.get("direction", "outbound") == "outbound" else call.get("from_number")
    args = payload.get("args") or {}
    if isinstance(args, str):
        args = json.loads(args or "{}")
    return phone, payload.get("name", ""), args


def parse_retell_call_ended(payload: dict) -> dict | None:
    """Retell 'call_ended' webhook -> the fields Engine.on_call_ended takes. Other events -> None."""
    if payload.get("event") != "call_ended":
        return None
    call = payload.get("call") or {}
    cost = (call.get("call_cost") or {}).get("combined_cost")  # Retell reports cents
    return {"phone": call.get("to_number") if call.get("direction", "outbound") == "outbound" else call.get("from_number"),
            "seconds": (call.get("duration_ms") or 0) / 1000,
            "transcript": call.get("transcript") or "",
            "platform_cost": cost / 100 if cost is not None else None,
            "ended_reason": call.get("disconnection_reason"),
            "call_id": call.get("call_id")}
