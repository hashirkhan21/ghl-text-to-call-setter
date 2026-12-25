"""Request-level tests for the live API clients: no network, urlopen is replaced."""
import io
import json
import urllib.error
from datetime import UTC, datetime, timedelta
from email.message import Message

import pytest

from conftest import TZ
from setter import http
from setter.ghl import GHLClient
from setter.voice import VapiClient


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_urlopen(monkeypatch, *outcomes):
    """Each outcome is a dict (JSON reply) or an int (HTTP error status). Records every request."""
    seen, queue = [], list(outcomes)

    def urlopen(req, timeout):
        seen.append({"method": req.get_method(), "url": req.full_url, "headers": dict(req.header_items()),
                     "body": json.loads(req.data) if req.data else None})
        out = queue.pop(0)
        if isinstance(out, int):
            h = Message()
            if out == 429:
                h["Retry-After"] = "2"
            raise urllib.error.HTTPError(req.full_url, out, "err", h, io.BytesIO(b'{"message":"nope"}'))
        return Resp(json.dumps(out).encode())

    monkeypatch.setattr(http.urllib.request, "urlopen", urlopen)
    return seen


def client(**kw):
    return GHLClient("tok", "loc1", sleep=lambda s: client.waits.append(s), **kw)


client.waits = []


def test_free_slots_request_and_parsing(monkeypatch):
    seen = fake_urlopen(monkeypatch, {"2027-01-07": {"slots": ["2027-01-07T15:00:00-06:00", "2027-01-07T16:00:00-06:00"]},
                                      "traceId": "x"})
    start, end = datetime(2027, 1, 7, 15, tzinfo=TZ), datetime(2027, 1, 7, 16, tzinfo=TZ)
    slots = client().free_slots("cal9", start, end, "America/Chicago")
    assert slots == [start]  # 4 PM is outside the window
    r = seen[0]
    assert r["method"] == "GET" and r["url"].startswith("https://services.leadconnectorhq.com/calendars/cal9/free-slots?")
    assert f"startDate={int(start.timestamp() * 1000)}" in r["url"] and "timezone=America%2FChicago" in r["url"]
    assert r["headers"]["Authorization"] == "Bearer tok" and r["headers"]["Version"] == "2021-04-15"


def test_create_and_move_appointment_bodies(monkeypatch):
    seen = fake_urlopen(monkeypatch, {"id": "a1"}, {"id": "a1"})
    s, e = datetime(2027, 1, 7, 15, tzinfo=TZ), datetime(2027, 1, 7, 15, 30, tzinfo=TZ)
    g = client()
    g.create_appointment("cal9", "c1", s, e, "Strategy call")
    g.update_appointment("a1", s, e)
    assert seen[0]["method"] == "POST" and seen[0]["url"].endswith("/calendars/events/appointments")
    assert seen[0]["body"] == {"calendarId": "cal9", "locationId": "loc1", "contactId": "c1",
                               "startTime": "2027-01-07T15:00:00-06:00", "endTime": "2027-01-07T15:30:00-06:00",
                               "title": "Strategy call", "appointmentStatus": "confirmed"}
    assert seen[1]["method"] == "PUT" and seen[1]["url"].endswith("/calendars/events/appointments/a1")


def test_sms_and_tags(monkeypatch):
    seen = fake_urlopen(monkeypatch, {}, {})
    client().send_sms("c1", "hi")
    client().add_tags("c1", ["ai-setter: opted out"])
    assert seen[0]["body"] == {"type": "SMS", "contactId": "c1", "message": "hi"}
    assert seen[1]["url"].endswith("/contacts/c1/tags") and seen[1]["body"] == {"tags": ["ai-setter: opted out"]}


def test_rate_limit_is_retried_with_retry_after(monkeypatch):
    client.waits = []
    seen = fake_urlopen(monkeypatch, 429, {"events": [{"id": "a1"}]})
    assert client().contact_appointments("c1") == [{"id": "a1"}]
    assert len(seen) == 2 and client.waits == [2.0]


def test_server_error_retried_for_reads_not_for_bookings(monkeypatch):
    client.waits = []
    seen = fake_urlopen(monkeypatch, 502, 503, {"events": []})
    assert client().contact_appointments("c1") == []
    assert len(seen) == 3 and client.waits == [1.0, 2.0]

    seen = fake_urlopen(monkeypatch, 502)
    s = datetime(2027, 1, 7, 15, tzinfo=TZ)
    with pytest.raises(http.APIError) as e:
        client().create_appointment("cal9", "c1", s, s, "x")
    assert e.value.status == 502 and len(seen) == 1  # a booking is never sent twice


def test_client_error_is_not_retried(monkeypatch):
    seen = fake_urlopen(monkeypatch, 422)
    with pytest.raises(http.APIError) as e:
        client().contact_appointments("c1")
    assert e.value.status == 422 and "nope" in e.value.body and len(seen) == 1


def test_vapi_start_call_body(monkeypatch):
    seen = fake_urlopen(monkeypatch, {"id": "call_123"})
    assert VapiClient("key", "asst", "pn").start_call("+15550000001", {"first_name": "Jordan"}) == "call_123"
    assert seen[0]["url"] == "https://api.vapi.ai/call"
    assert seen[0]["body"] == {"assistantId": "asst", "phoneNumberId": "pn", "customer": {"number": "+15550000001"},
                               "assistantOverrides": {"variableValues": {"first_name": "Jordan"}}}


def test_retell_create_phone_call_body(monkeypatch):
    from setter.voice import RetellClient
    seen = fake_urlopen(monkeypatch, {"call_id": "r_1"})
    assert RetellClient("key", "+15559990000", "agent_1").start_call("+15550000001", {"first_name": "Jordan"}) == "r_1"
    assert seen[0]["url"] == "https://api.retellai.com/v2/create-phone-call"
    assert seen[0]["body"] == {"from_number": "+15559990000", "to_number": "+15550000001",
                               "retell_llm_dynamic_variables": {"first_name": "Jordan"},
                               "override_agent_id": "agent_1"}


def test_contact_read_for_the_takeover_tag(monkeypatch):
    seen = fake_urlopen(monkeypatch, {"contact": {"id": "c1", "tags": ["lead", "ai-setter-paused"]}})
    assert "ai-setter-paused" in client().contact("c1")["tags"]
    assert seen[0]["method"] == "GET" and seen[0]["url"] == "https://services.leadconnectorhq.com/contacts/c1"


def test_retry_after_is_read_as_seconds_or_a_date_and_capped():
    from email.utils import format_datetime

    from setter.http import MAX_RETRY_WAIT, retry_after_seconds

    assert retry_after_seconds("2") == 2
    assert retry_after_seconds("0") == 0
    assert retry_after_seconds("3600") == MAX_RETRY_WAIT
    soon = format_datetime(datetime.now(UTC) + timedelta(seconds=10), usegmt=True)
    assert 5 <= retry_after_seconds(soon) <= 10
    for bad in [None, "", "soon", "-1", "nan", "Mon, 01 Jan 2001 00:00:00 GMT"]:
        assert retry_after_seconds(bad) is None, bad
