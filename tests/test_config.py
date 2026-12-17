import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import NOW
from setter import app as app_module
from setter.config import problems
from setter.http import APIError

GOOD = {"GHL_TOKEN": "t", "GHL_LOCATION_ID": "l", "GHL_CALENDAR_ID": "c", "WEBHOOK_SECRET": "x" * 24,
        "VAPI_API_KEY": "k", "VAPI_ASSISTANT_ID": "a", "VAPI_PHONE_NUMBER_ID": "p"}


def test_complete_vapi_config_passes():
    assert problems(GOOD) == []


def test_every_problem_is_listed_at_once():
    found = problems({"VOICE_PROVIDER": "retell", "WEBHOOK_SECRET": "short", "COACH_TZ": "Central",
                      "RETELL_FROM_NUMBER": "512-555-0100", "RATE_SMS_PER_SEGMENT": "cheap"})
    text = "\n".join(found)
    for expected in ["GHL_TOKEN is not set", "RETELL_API_KEY is not set", "at least 16 characters",
                     "COACH_TZ", "E.164", "RATE_SMS_PER_SEGMENT must be a number"]:
        assert expected in text
    assert "VAPI_API_KEY" not in text  # only the chosen provider's keys are required


def test_unknown_provider():
    assert "VOICE_PROVIDER must be" in problems({**GOOD, "VOICE_PROVIDER": "bland"})[0]


def test_live_app_refuses_to_start_with_missing_config(monkeypatch):
    for k in GOOD:
        monkeypatch.delenv(k, raising=False)
    app_module.__dict__.pop("app", None)
    with pytest.raises(RuntimeError, match="GHL_TOKEN is not set"):
        app_module.app  # noqa: B018


def test_cli_exit_code():
    root = Path(__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, "-m", "setter.config"], cwd=root, capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 1 and "GHL_TOKEN is not set" in r.stdout


def test_health_and_upstream_failure_returns_502(world):
    eng, ghl, *_ = world
    c = TestClient(app_module.create_app(eng, secret="s", clock=lambda: NOW))
    assert c.get("/health").json() == {"ok": True}

    def down(*a, **k):
        raise APIError(503, "GET", "https://services.leadconnectorhq.com/calendars/cal/free-slots", "maintenance")

    ghl.free_slots = down
    r = c.post("/webhooks/ghl/inbound-sms", headers={"X-Webhook-Secret": "s"},
               json={"phone": "+15550000002", "message": "Friday after 2"})  # SMS-only lead: needs slots now
    assert r.status_code == 502 and r.json() == {"error": "upstream API failed", "status": 503}


def test_a_failed_text_is_processed_when_the_platform_retries(world):
    eng, ghl, *_ = world
    c = TestClient(app_module.create_app(eng, secret="s", clock=lambda: NOW))
    h = {"X-Webhook-Secret": "s"}
    body = {"phone": "+15550000002", "message": "Friday after 2", "messageId": "m-9"}
    real = ghl.free_slots

    def down(*a, **k):
        raise APIError(503, "GET", "free-slots", "maintenance")

    ghl.free_slots = down
    assert c.post("/webhooks/ghl/inbound-sms", headers=h, json=body).status_code == 502
    ghl.free_slots = real
    assert c.post("/webhooks/ghl/inbound-sms", headers=h, json=body).json()["result"] == "slots_offered_by_sms"
