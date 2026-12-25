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


def test_minutes_are_kept():
    w = parse_window("Thursday at 3:30", NOW)
    assert (w[0].hour, w[0].minute) == (15, 30)
    assert (w[1].hour, w[1].minute) == (16, 30)
    assert describe(w) == "Thursday between 3:30pm and 4:30pm"
    assert parse_window("Friday after 4:45pm", NOW)[0].minute == 45


def test_a_number_that_is_not_a_time_does_not_crash():
    # "around 30 min" used to raise ValueError (hour 30) inside the webhook.
    w = parse_window("Thursday, around 30 min after lunch", NOW)
    assert w is not None and (w[0].hour, w[1].hour) == (9, 19)
    assert parse_window("wed before 25", NOW)[1].hour == 19
    assert parse_window("sat at 13pm", NOW)[0].hour == 9


def test_late_slot_stays_on_the_same_day():
    s, e = parse_window("Friday at 11:30pm", NOW)
    assert e.date() == s.date() and e > s


def test_noon_tmrw_ranges_and_bare_clock_times():
    day = NOW.date()

    def hours(text):
        s, e = parse_window(text, NOW)
        return (s.date() - day).days, s.strftime("%H:%M"), e.strftime("%H:%M")

    assert hours("tomorrow at noon")[1:] == ("12:00", "13:00")
    assert hours("tmrw 3pm") == (1, "15:00", "16:00")
    assert hours("tomorrow 10am-12pm")[1:] == ("10:00", "12:00")
    assert hours("tomorrow 2 to 4")[1:] == ("14:00", "16:00")
    assert hours("tomorrow 2:30")[1:] == ("14:30", "15:30")
    assert parse_window("tomorrow 3-2", NOW) is None  # backwards range: let the model ask


def test_this_afternoon_means_today():
    s, e = parse_window("this afternoon works", NOW)
    assert s.date() == NOW.date() and (s.hour, e.hour) == (12, 17)
