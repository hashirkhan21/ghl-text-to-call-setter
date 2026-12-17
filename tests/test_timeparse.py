from datetime import datetime

from conftest import NOW, TZ
from setter.timeparse import describe, parse_window


def w(text):
    return parse_window(text, NOW)


def test_thursday_after_3_is_afternoon_this_week():
    s, e = w("I can do Thursday after 3, but I need to know how the coaching works first.")
    assert s == datetime(2027, 1, 7, 15, 0, tzinfo=TZ)
    assert e.hour == 19
    assert describe((s, e)) == "Thursday between 3pm and 7pm"


def test_parts_of_day_and_at():
    assert w("Friday morning")[0].hour == 9 and w("Friday morning")[1].hour == 12
    s, e = w("tomorrow at 10am")
    assert (s.day, s.hour, e.hour) == (6, 10, 11)
    assert w("wed before 1")[1].hour == 13


def test_same_weekday_means_next_week_and_no_day_is_none():
    assert w("Tuesday after 2")[0].day == 12
    assert w("sometime after 3") is None
    assert w("how does the coaching work?") is None


def test_last_day_named_wins():
    assert w("can't do Thursday, how about Friday morning?")[0].day == 8
