from conftest import NOW
from setter.intents import classify


def test_stop_keyword_wins_alone():
    assert classify("STOP", NOW) == {"opt_out"}
    assert classify("Unsubscribe.", NOW) == {"opt_out"}


def test_stop_inside_a_sentence_is_not_a_keyword():
    assert "opt_out" not in classify("can you stop by thursday after 3?", NOW)


def test_mixed_message():
    found = classify("I can do Thursday after 3, but how does the coaching work?", NOW)
    assert {"time_preference", "question"} <= found


def test_person_no_calls_reschedule():
    assert "human" in classify("can I talk to a real person", NOW)
    assert "no_calls" in classify("please don't call me, text only", NOW)
    assert "reschedule" in classify("actually friday works better", NOW)
