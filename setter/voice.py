"""Vapi outbound calls. The assistant (vapi/assistant.json) gets the contact's memory as
variableValues and calls back into /webhooks/vapi for tools. Retell works the same way with
its own payload shape. Not run against a live Vapi account yet."""
from __future__ import annotations

import json
import urllib.request


class VapiClient:
    def __init__(self, api_key: str, assistant_id: str, phone_number_id: str):
        self.api_key, self.assistant_id, self.phone_number_id = api_key, assistant_id, phone_number_id

    def start_call(self, phone: str, variables: dict) -> str:
        body = {"assistantId": self.assistant_id, "phoneNumberId": self.phone_number_id,
                "customer": {"number": phone},
                "assistantOverrides": {"variableValues": variables}}
        req = urllib.request.Request("https://api.vapi.ai/call", method="POST", data=json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {self.api_key}",
                                              "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read())["id"]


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
