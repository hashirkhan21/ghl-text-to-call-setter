from datetime import timedelta

from fastapi.testclient import TestClient

from conftest import NOW
from setter.app import create_app
from setter.cost import Rates, Usage, sms_segments


def client(world, now=NOW):
    eng = world[0]
    return TestClient(create_app(eng, secret="s", clock=lambda: now)), {"X-Webhook-Secret": "s"}


def test_rejects_missing_secret(world):
    c, _ = client(world)
    assert c.post("/webhooks/ghl/inbound-sms", json={"phone": "+15550000001", "message": "hi"}).status_code == 401


def test_vapi_tool_call_payload_round_trip(world):
    c, h = client(world)
    c.post("/webhooks/ghl/inbound-sms", headers=h, json={"phone": "+15550000001", "message": "Thursday after 3"})
    r = c.post("/webhooks/vapi", headers=h, json={"message": {
        "type": "tool-calls", "call": {"customer": {"number": "+15550000001"}},
        "toolCallList": [{"id": "abc", "type": "function",
                          "function": {"name": "get_available_slots", "arguments": "{}"}}]}})
    body = r.json()
    assert body["results"][0]["toolCallId"] == "abc"
    assert "Thu Jan 7" in body["results"][0]["result"]


def test_end_of_call_report_records_usage(world):
    c, h = client(world)
    c.post("/webhooks/vapi", headers=h, json={"message": {
        "type": "end-of-call-report", "call": {"customer": {"number": "+15550000001"}},
        "durationSeconds": 95, "cost": 0.21}})
    u = world[0].usage["c1"]
    assert u.call_seconds == 95 and u.platform_reported_cost == 0.21


def test_end_of_call_report_with_no_answer_texts_and_retries(world):
    c, h = client(world)
    c.post("/webhooks/ghl/inbound-sms", headers=h, json={"phone": "+15550000001", "message": "Thursday after 3"})
    client(world, NOW + timedelta(minutes=5))[0].post("/tasks/run-callbacks", headers=h)
    c.post("/webhooks/vapi", headers=h, json={"message": {
        "type": "end-of-call-report", "call": {"customer": {"number": "+15550000001"}},
        "endedReason": "customer-did-not-answer", "durationSeconds": 0}})
    assert len(world[3].queued("c1")) == 1
    assert world[1].sms[-1]["message"].startswith("Sorry I missed you")


def test_cost_math():
    r = Rates(0.01, 0.10, 0.5, 1.5)
    u = Usage(sms_segments=3, call_seconds=61, llm_input_tokens=2000, llm_output_tokens=1000)
    assert u.cost(r) == {"sms": 0.03, "voice": 0.2, "llm": 2.5, "total": 2.73}
    assert sms_segments("x" * 160) == 1 and sms_segments("x" * 161) == 2 and sms_segments("ç" * 71) == 2


def test_retell_function_and_call_ended(world):
    c, _ = client(world)
    q = "?secret=s"  # Retell custom functions can carry the secret on the URL
    c.post("/webhooks/ghl/inbound-sms" + q, json={"phone": "+15550000001", "message": "Thursday after 3"})
    call = {"call_id": "r1", "direction": "outbound", "to_number": "+15550000001", "from_number": "+15559990000"}
    r = c.post("/webhooks/retell/function" + q, json={"name": "get_available_slots", "args": {}, "call": call})
    assert "Thu Jan 7" in r.json()["result"]
    r = c.post("/webhooks/retell/function" + q, json={
        "name": "book_appointment", "args": {"start_time": "2027-01-07T15:00:00-06:00"}, "call": call})
    assert "Booked" in r.json()["result"] or "booked" in r.json()["result"]
    c.post("/webhooks/retell/events" + q, json={"event": "call_ended", "call": {
        **call, "duration_ms": 95000, "disconnection_reason": "user_hangup", "transcript": "...",
        "call_cost": {"combined_cost": 21}}})
    u = world[0].usage["c1"]
    assert u.call_seconds == 95 and u.platform_reported_cost == 0.21
    assert c.post("/webhooks/retell/events?secret=wrong", json={}).status_code == 401


def test_retell_no_answer_is_a_missed_call(world):
    eng, ghl, voice, mem = world
    c, _ = client(world)
    eng.on_inbound_sms("+15550000001", "Thursday after 3", NOW)
    eng.run_due_callbacks(NOW + timedelta(minutes=5))
    c.post("/webhooks/retell/events?secret=s", json={"event": "call_ended", "call": {
        "direction": "outbound", "to_number": "+15550000001", "duration_ms": 0,
        "disconnection_reason": "dial_no_answer"}})
    assert len(mem.queued("c1")) == 1 and ghl.sms[-1]["message"].startswith("Sorry I missed you")


def test_retried_sms_webhook_is_ignored(world):
    c, h = client(world)
    body = {"phone": "+15550000001", "message": "Thursday after 3", "messageId": "m-1"}
    assert c.post("/webhooks/ghl/inbound-sms", headers=h, json=body).json()["result"] == "callback_queued"
    assert c.post("/webhooks/ghl/inbound-sms", headers=h, json=body).json()["result"] == "duplicate_ignored"
    assert len(world[1].sms) == 1


def test_inbound_sms_carries_the_lead_time_zone(world):
    c, h = client(world)
    c.post("/webhooks/ghl/inbound-sms", headers=h, json={"phone": "+15550000001", "message": "Thursday after 3",
                                                          "timezone": "America/New_York"})
    assert world[3].get("c1").timezone == "America/New_York"
    assert world[3].get("c1").window_start.isoformat() == "2027-01-07T15:00:00-05:00"


def test_vapi_end_of_call_report_delivered_twice_texts_once(world):
    eng, ghl, voice, mem = world
    c, h = client(world, NOW + timedelta(minutes=5))
    eng.on_inbound_sms("+15550000001", "Thursday after 3", NOW)
    eng.run_due_callbacks(NOW + timedelta(minutes=5))
    report = {"message": {"type": "end-of-call-report",
                          "call": {"id": "call-1", "customer": {"number": "+15550000001"}},
                          "endedReason": "customer-did-not-answer", "durationSeconds": 0}}
    assert c.post("/webhooks/vapi", headers=h, json=report).json()["result"] == "retry_queued"
    assert c.post("/webhooks/vapi", headers=h, json=report).json()["result"] == "duplicate_ignored"
    assert sum(m["message"].startswith("Sorry I missed you") for m in ghl.sms) == 1
    assert len(mem.queued("c1")) == 1


def test_retell_call_ended_delivered_twice_counts_once(world):
    c, _ = client(world)
    event = {"event": "call_ended", "call": {"call_id": "r1", "direction": "outbound", "to_number": "+15550000001",
                                             "duration_ms": 95000, "disconnection_reason": "user_hangup",
                                             "call_cost": {"combined_cost": 21}}}
    assert c.post("/webhooks/retell/events?secret=s", json=event).json()["result"] == "recorded"
    assert c.post("/webhooks/retell/events?secret=s", json=event).json()["result"] == "duplicate_ignored"
    u = world[0].usage["c1"]
    assert u.call_seconds == 95 and u.platform_reported_cost == 0.21


def test_rep_takeover_webhook_cancels_the_queued_call(world):
    c, h = client(world)
    c.post("/webhooks/ghl/inbound-sms", headers=h, json={"phone": "+15550000001", "message": "Thursday after 3"})
    assert c.post("/webhooks/ghl/rep-takeover", json={"contact_id": "c1"}).status_code == 401
    r = c.post("/webhooks/ghl/rep-takeover", headers=h, json={"contactId": "c1", "user": "Maria"})
    assert r.json()["result"] == "cancelled_1"
    assert client(world, NOW + timedelta(minutes=10))[0].post("/tasks/run-callbacks", headers=h).json()["results"] == []
    assert world[2].calls == []


def test_malformed_webhooks_get_400_not_500(world):
    c, h = client(world)
    for path in ("/webhooks/ghl/inbound-sms", "/webhooks/ghl/appointment", "/webhooks/ghl/rep-takeover",
                 "/webhooks/vapi", "/webhooks/retell/function", "/webhooks/retell/events"):
        assert c.post(path, headers=h, json=[]).status_code == 400, path
        bad = c.post(path, headers={**h, "Content-Type": "application/json"}, content=b"not json")
        assert bad.status_code == 400, path


def test_inbound_sms_tolerates_null_contact_and_non_text_message(world):
    c, h = client(world)
    assert c.post("/webhooks/ghl/inbound-sms", headers=h, json={"contact": None, "message": "hi"}).status_code == 200
    r = c.post("/webhooks/ghl/inbound-sms", headers=h, json={"phone": "+15550000001", "message": 5})
    assert r.status_code == 200


def test_sms_segments_follow_the_gsm_alphabet():
    assert sms_segments("é" * 160) == 1        # é is in GSM-7, so 160 still fit in one
    assert sms_segments("[]" * 80) == 3         # [ and ] take two slots each: 320 -> 3 parts of 153
    assert sms_segments("\U0001F600" * 36) == 2  # each emoji is 2 UTF-16 units: 72 > 70
    assert sms_segments("Hi Jordan, it\u2019s Sam") == 1  # a curly quote switches to UCS-2, still short
    assert sms_segments("x" * 69 + "\u2019") == 1 and sms_segments("x" * 70 + "\u2019") == 2


def test_secret_in_query_string_is_hidden_in_access_logs(world):
    import logging

    client(world)  # create_app installs the filter
    access = logging.getLogger("uvicorn.access")
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                               ("1.2.3.4:5", "POST", "/webhooks/ghl/inbound-sms?secret=abc123&x=1", "1.1", 200),
                               None)
    for f in access.filters:
        f.filter(record)
    assert "abc123" not in record.getMessage() and "secret=***&x=1" in record.getMessage()
