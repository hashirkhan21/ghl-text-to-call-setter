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


def test_a_time_asked_as_a_question_is_not_an_open_question():
    assert "question" not in classify("can we do wednesday at 11?", NOW)
    assert "question" in classify("wednesday at 11, how much does it cost?", NOW)


def test_help_keyword_only_when_bare():
    assert classify("HELP", NOW) == {"help"}
    assert classify("info?", NOW) == {"help"}
    assert "help" not in classify("can you help me pick a time?", NOW)


def test_opt_out_written_as_a_sentence():
    for text in ("stop texting me", "Please stop!", "remove me from your list", "wrong number",
                 "Do not text me again", "I want to opt out", "leave me alone"):
        assert classify(text, NOW) == {"opt_out"}, text


def test_opt_out_keywords_with_spaces_or_punctuation():
    for text in ("STOP ALL", "Stop all.", "Opt-out", "REVOKE", "Quit!"):
        assert classify(text, NOW) == {"opt_out"}, text
    assert "opt_out" not in classify("the end of the week works", NOW)


def test_stop_calling_is_still_only_no_calls():
    assert classify("please stop calling, text only", NOW) == {"no_calls"}
    assert "opt_out" not in classify("Stop by my office Thursday at 3", NOW)
