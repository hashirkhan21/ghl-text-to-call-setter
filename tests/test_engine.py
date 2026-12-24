from datetime import datetime, timedelta

import pytest

from conftest import NOW, TZ

J, A = "+15550000001", "+15550000002"


def test_text_queues_callback_and_call_carries_memory(world):
    eng, ghl, voice, mem = world
    assert eng.on_inbound_sms(J, "I can do Thursday after 3, but how does the coaching work?", NOW) == "callback_queued"
    assert eng.run_due_callbacks(NOW + timedelta(minutes=4)) == []  # not due yet
    eng.run_due_callbacks(NOW + timedelta(minutes=5))
    assert len(voice.calls) == 1
    v = voice.calls[0]["variables"]
    assert v["preferred_time"] == "Thursday between 3pm and 7pm"
    assert "coaching" in v["open_question"]


def test_second_text_moves_the_callback_instead_of_adding_one(world):
    eng, *_ , mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW)
    eng.on_inbound_sms(J, "actually Friday morning", NOW + timedelta(minutes=2))
    assert len(mem.queued("c1")) == 1
    assert mem.get("c1").window_start.day == 8


def test_independent_booking_webhook_cancels_callback(world):
    eng, ghl, voice, mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW)
    ghl.create_appointment("cal", "c1", datetime(2027, 1, 7, 16, tzinfo=TZ), datetime(2027, 1, 7, 16, 30, tzinfo=TZ), "x")
    assert eng.on_appointment_webhook({"contact_id": "c1", "calendar": {"appointmentStatus": "confirmed"}}, NOW) == "cancelled_1"
    eng.run_due_callbacks(NOW + timedelta(minutes=10))
    assert voice.calls == []
    assert mem.all_callbacks("c1")[0].reason == "lead booked independently (calendar webhook)"


def test_missed_webhook_still_stopped_by_pre_dial_guard(world):
    eng, ghl, voice, mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW)
    ghl.create_appointment("cal", "c1", datetime(2027, 1, 7, 16, tzinfo=TZ), datetime(2027, 1, 7, 16, 30, tzinfo=TZ), "x")
    res = eng.run_due_callbacks(NOW + timedelta(minutes=5))
    assert voice.calls == [] and "already booked" in res[0][1]


def test_cancelled_appointment_webhook_does_not_cancel_callback(world):
    eng, *_ , mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW)
    assert eng.on_appointment_webhook({"contact_id": "c1", "appointmentStatus": "cancelled"}, NOW) == "ignored"
    assert len(mem.queued("c1")) == 1


def test_stop_cancels_and_silences(world):
    eng, ghl, voice, mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW)
    sent = len(ghl.sms)
    assert eng.on_inbound_sms(J, "STOP", NOW) == "opted_out"
    assert eng.on_inbound_sms(J, "friday?", NOW) == "ignored_opted_out"
    eng.run_due_callbacks(NOW + timedelta(hours=1))
    assert voice.calls == [] and len(ghl.sms) == sent
    assert "ai-setter-opted-out" in ghl.tags["c1"]


def test_text_only_withdraws_voice_consent(world):
    eng, ghl, voice, mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW)
    eng.on_inbound_sms(J, "text only please, don't call", NOW)
    eng.run_due_callbacks(NOW + timedelta(minutes=10))
    assert voice.calls == [] and mem.get("c1").consent_voice is False


def test_person_request_tags_and_cancels(world):
    eng, ghl, voice, mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW)
    assert eng.on_inbound_sms(J, "can I talk to a real person", NOW) == "handed_to_human"
    eng.run_due_callbacks(NOW + timedelta(minutes=10))
    assert voice.calls == [] and "ai-setter-needs-human" in ghl.tags["c1"]


def test_sms_only_contact_gets_slots_by_text_and_books_by_number(world):
    eng, ghl, voice, mem = world
    assert eng.on_inbound_sms(A, "Friday after 2", NOW) == "slots_offered_by_sms"
    assert "Reply 1, 2 or 3" in ghl.sms[-1]["message"]
    assert eng.on_inbound_sms(A, "2", NOW) == "booked"
    assert ghl.appointments[0]["startTime"] == "2027-01-08T15:00:00-06:00"
    assert voice.calls == []


def test_voice_tools_change_of_mind_and_booking(world):
    eng, ghl, voice, mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW)
    eng.run_due_callbacks(NOW + timedelta(minutes=5))
    t = NOW + timedelta(minutes=6)
    assert "Thu Jan 7 at 3 PM" in eng.handle_tool(J, "get_available_slots", {}, t)
    assert "Friday" in eng.handle_tool(J, "update_preference", {"text": "friday morning instead"}, t)
    assert "Fri Jan 8 at 9 AM" in eng.handle_tool(J, "get_available_slots", {}, t)
    assert eng.handle_tool(J, "book_appointment", {"start_time": "2027-01-08T09:00:00-06:00"}, t).startswith("Booked")
    assert "You're booked" in ghl.sms[-1]["message"]
    eng.on_call_ended(J, t, 120)
    assert [c.status for c in mem.all_callbacks("c1")] == ["done"]


def test_booking_a_taken_slot_is_refused(world):
    eng, ghl, *_ = world
    start = datetime(2027, 1, 8, 9, tzinfo=TZ)
    ghl.create_appointment("cal", "someone-else", start, start + timedelta(minutes=30), "x")
    assert "just taken" in eng.handle_tool(J, "book_appointment", {"start_time": start.isoformat()}, NOW)


def test_already_booked_lead_is_not_called_again(world):
    eng, ghl, voice, mem = world
    ghl.create_appointment("cal", "c1", datetime(2027, 1, 7, 16, tzinfo=TZ), datetime(2027, 1, 7, 16, 30, tzinfo=TZ), "x")
    assert eng.on_inbound_sms(J, "what should I bring thursday after 3?", NOW) == "already_booked"
    assert mem.queued("c1") == []


def test_callback_outside_calling_hours_is_deferred(world):
    eng, ghl, voice, mem = world
    late = datetime(2027, 1, 5, 21, 0, tzinfo=TZ)
    eng.on_inbound_sms(J, "Thursday after 3", late)
    assert "call at 9 am your time Wednesday" in ghl.sms[-1]["message"]  # no "in 5 minutes" at 9 PM
    assert mem.queued("c1")[0].due_at == datetime(2027, 1, 6, 9, 0, tzinfo=TZ)
    assert eng.run_due_callbacks(late + timedelta(minutes=5)) == [] and voice.calls == []


def test_a_due_callback_outside_calling_hours_is_still_deferred(world):
    eng, *_, mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW)
    late = datetime(2027, 1, 5, 20, 30, tzinfo=TZ)  # e.g. a missed-call retry that came due late
    assert eng.run_due_callbacks(late) == [("Jordan", "deferred")]
    assert mem.queued("c1")[0].due_at == datetime(2027, 1, 6, 9, 0, tzinfo=TZ)


def test_opt_out_on_call(world):
    eng, *_ , mem = world
    eng.handle_tool(J, "opt_out", {"channel": "voice"}, NOW)
    c = mem.get("c1")
    assert c.consent_voice is False and c.opted_out is False


def test_booked_lead_reschedules_by_text_without_a_call(world):
    eng, ghl, voice, mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW)
    eng.handle_tool(J, "book_appointment", {"start_time": "2027-01-07T15:00:00-06:00"}, NOW)
    t = NOW + timedelta(hours=2)
    assert eng.on_inbound_sms(J, "can't make it thursday, can we move it to friday morning?", t) == "reschedule_offered"
    assert mem.queued("c1") == [] and voice.calls == []
    assert eng.on_inbound_sms(J, "1", t) == "booked"
    assert len(ghl.appointments) == 1  # moved, not double-booked
    assert ghl.appointments[0]["startTime"] == "2027-01-08T09:00:00-06:00"
    assert ghl.sms[-1]["message"].startswith("You're moved to Fri Jan 8 at 9 AM")


def test_reschedule_on_the_call_moves_the_booking(world):
    eng, ghl, *_ = world
    eng.handle_tool(J, "book_appointment", {"start_time": "2027-01-07T15:00:00-06:00"}, NOW)
    eng.handle_tool(J, "book_appointment", {"start_time": "2027-01-07T17:00:00-06:00"}, NOW)
    assert [a["startTime"] for a in ghl.appointments] == ["2027-01-07T17:00:00-06:00"]


def test_missed_call_texts_times_and_retries_once_then_stops(world):
    eng, ghl, voice, mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW)
    t = NOW + timedelta(minutes=5)
    eng.run_due_callbacks(t)
    eng.on_call_ended(J, t, 0, ended_reason="customer-did-not-answer")
    assert ghl.sms[-1]["message"].startswith("Sorry I missed you, Jordan! Here's what's open: 1) Thu Jan 7 at 3 PM")
    [cb] = mem.queued("c1")
    assert cb.due_at == t + timedelta(hours=3)
    t2 = t + timedelta(hours=3)
    eng.run_due_callbacks(t2)
    assert len(voice.calls) == 2
    eng.on_call_ended(J, t2, 0, ended_reason="voicemail")
    assert mem.queued("c1") == []  # two attempts is the limit
    assert len(voice.calls) == 2
    assert eng.on_inbound_sms(J, "2", t2) == "booked"  # they can still book from the text


def test_missed_call_after_lead_booked_sends_nothing(world):
    eng, ghl, voice, mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW)
    t = NOW + timedelta(minutes=5)
    eng.run_due_callbacks(t)
    ghl.create_appointment("cal", "c1", datetime(2027, 1, 7, 16, tzinfo=TZ), datetime(2027, 1, 7, 16, 30, tzinfo=TZ), "x")
    sent = len(ghl.sms)
    eng.on_call_ended(J, t, 0, ended_reason="customer-busy")
    assert len(ghl.sms) == sent and mem.queued("c1") == []


def test_answered_call_is_not_treated_as_missed(world):
    eng, ghl, voice, mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW)
    t = NOW + timedelta(minutes=5)
    eng.run_due_callbacks(t)
    eng.on_call_ended(J, t, 140, ended_reason="customer-ended-call")
    assert mem.queued("c1") == []
    assert [cb.status for cb in mem.all_callbacks("c1")] == ["done"]


def test_pacific_lead_gets_times_and_calling_hours_on_their_own_clock(world):
    eng, ghl, voice, mem = world
    early = datetime(2027, 1, 5, 8, 30, tzinfo=TZ)  # 8:30 Central = 6:30 Pacific
    assert eng.on_inbound_sms(J, "Thursday after 3", early, lead_timezone="America/Los_Angeles") == "callback_queued"
    c = mem.get("c1")
    assert c.timezone == "America/Los_Angeles"
    assert c.window_start.isoformat() == "2027-01-07T15:00:00-08:00"  # 3 PM their time, 5 PM the coach's
    eng.run_due_callbacks(early + timedelta(minutes=5))
    assert voice.calls == []  # 9 AM Central is still 7 AM for them
    [cb] = mem.queued("c1")
    assert cb.due_at.isoformat() == "2027-01-05T09:00:00-08:00"
    slots = eng.handle_tool(J, "get_available_slots", {}, early)
    assert slots.startswith("Open times, in the lead's Pacific time: Thu Jan 7 at 3 PM (start_time 2027-01-07T17:00:00-06:00)")
    eng.handle_tool(J, "book_appointment", {"start_time": "2027-01-07T17:00:00-06:00"}, early)
    assert ghl.sms[-1]["message"].startswith("You're booked with the coach for Thu Jan 7 at 3 PM (Pacific time)")


def test_unknown_time_zone_falls_back_to_the_coach(world):
    eng, _, _, mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW, lead_timezone="Pacific Standard")
    assert mem.get("c1").timezone is None and mem.get("c1").window_start.hour == 15


def test_help_reply_names_the_sender_and_how_to_stop_even_after_stop(world):
    eng, ghl, voice, mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW)
    assert eng.on_inbound_sms(J, "HELP", NOW) == "help_sent"
    assert "Reply STOP" in ghl.sms[-1]["message"] and len(mem.queued("c1")) == 1  # the callback stays
    eng.on_inbound_sms(J, "STOP", NOW)
    assert eng.on_inbound_sms(J, "help", NOW) == "help_sent"


def test_same_call_ended_event_twice_is_handled_once(world):
    eng, ghl, voice, mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW)
    t = NOW + timedelta(minutes=5)
    [(_, dialing)] = eng.run_due_callbacks(t)
    call_id = dialing.split()[-1]
    assert eng.on_call_ended(J, t, 0, ended_reason="customer-did-not-answer", call_id=call_id) == "retry_queued"
    texts, [retry] = len(ghl.sms), mem.queued("c1")
    assert eng.on_call_ended(J, t + timedelta(seconds=30), 0, ended_reason="customer-did-not-answer",
                             call_id=call_id) == "duplicate_ignored"
    assert len(ghl.sms) == texts  # one "Sorry I missed you", not two
    assert mem.queued("c1") == [retry] and retry.due_at == t + timedelta(hours=3)  # retry not pushed back
    assert [cb.status for cb in mem.all_callbacks("c1")] == ["no_answer", "queued"]  # counted as one missed call
    # the retry is a new call with its own id, so its end is still handled
    t2 = t + timedelta(hours=3)
    eng.run_due_callbacks(t2)
    assert eng.on_call_ended(J, t2, 0, ended_reason="voicemail", call_id="call-2") == "text_only"


def test_repeated_answered_call_end_counts_minutes_once(world):
    eng, *_ , mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW)
    t = NOW + timedelta(minutes=5)
    eng.run_due_callbacks(t)
    for _ in range(2):
        eng.on_call_ended(J, t, 140, ended_reason="customer-ended-call", call_id="call-1", platform_cost=0.3)
    assert eng.usage["c1"].call_seconds == 140 and eng.usage["c1"].platform_reported_cost == 0.3
    assert sum(h["direction"] == "summary" for h in mem.history("c1")) == 1


def test_call_end_that_failed_is_processed_on_the_retry(world):
    eng, ghl, voice, mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW)
    t = NOW + timedelta(minutes=5)
    eng.run_due_callbacks(t)
    real_send, ghl.send_sms = ghl.send_sms, lambda *a: (_ for _ in ()).throw(RuntimeError("GHL down"))
    with pytest.raises(RuntimeError):
        eng.on_call_ended(J, t, 0, ended_reason="customer-busy", call_id="call-1")
    ghl.send_sms = real_send
    assert eng.on_call_ended(J, t, 0, ended_reason="customer-busy", call_id="call-1") == "retry_queued"
    assert ghl.sms[-1]["message"].startswith("Sorry I missed you")


def test_rep_takes_over_while_a_call_is_queued(world):
    eng, ghl, voice, mem = world
    assert eng.on_inbound_sms(J, "Thursday after 3", NOW) == "callback_queued"
    t = NOW + timedelta(minutes=2)  # callback due at 10:05; the rep steps in at 10:02
    assert eng.on_rep_takeover("c1", t, rep="Maria") == "cancelled_1"
    assert mem.all_callbacks("c1")[0].reason == "Maria took over the conversation"
    assert eng.run_due_callbacks(NOW + timedelta(minutes=10)) == [] and voice.calls == []
    # the lead keeps texting: the rep sees it in GHL, the AI neither replies nor queues a new call
    sent = len(ghl.sms)
    assert eng.on_inbound_sms(J, "friday morning works better", t + timedelta(minutes=5)) == "logged_for_rep"
    assert mem.queued("c1") == [] and len(ghl.sms) == sent
    assert mem.history("c1")[-1]["text"] == "friday morning works better"


def test_rep_takeover_webhook_missed_but_tag_stops_the_call(world):
    eng, ghl, voice, mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW)
    ghl.add_tags("c1", ["ai-setter-paused"])  # rep tagged the contact; the workflow webhook never arrived
    res = eng.run_due_callbacks(NOW + timedelta(minutes=5))
    assert voice.calls == [] and "a rep took over" in res[0][1]
    assert mem.get("c1").rep_took_over is True
    assert eng.on_inbound_sms(J, "hello?", NOW + timedelta(minutes=6)) == "logged_for_rep"


def test_rep_takes_over_during_a_call_that_goes_unanswered(world):
    eng, ghl, voice, mem = world
    eng.on_inbound_sms(J, "Thursday after 3", NOW)
    t = NOW + timedelta(minutes=5)
    eng.run_due_callbacks(t)  # dialing
    eng.on_rep_takeover("c1", t)
    sent = len(ghl.sms)
    assert eng.on_call_ended(J, t, 0, ended_reason="customer-did-not-answer", call_id="call-1") == "no_follow_up"
    assert len(ghl.sms) == sent and mem.queued("c1") == []  # no "Sorry I missed you", no retry


def test_stop_still_works_after_a_rep_took_over(world):
    eng, ghl, voice, mem = world
    eng.on_rep_takeover("c1", NOW)
    assert eng.on_inbound_sms(J, "STOP", NOW) == "opted_out"
    assert mem.get("c1").opted_out and "ai-setter-opted-out" in ghl.tags["c1"]
