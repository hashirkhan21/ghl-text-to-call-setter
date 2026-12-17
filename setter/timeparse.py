"""Turn phrases like "Thursday after 3" or "Friday morning" into a time window
in the coach's time zone. Deterministic on purpose: the LLM only gets used when
this returns None, so the common cases are cheap and testable."""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DAY_RE = r"\b(mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)(day|nesday|rsday|urday)?\b"
PARTS = {"morning": (9, 12), "afternoon": (12, 17), "evening": (17, 20), "night": (17, 20)}
DAY_START, DAY_END = 9, 19  # coach's bookable hours when the lead names only a day


def _hour(num: str, ampm: str | None) -> int:
    h = int(num)
    if ampm:
        ampm = ampm.lower()
        if ampm.startswith("p") and h < 12:
            h += 12
        if ampm.startswith("a") and h == 12:
            h = 0
    elif 1 <= h <= 7:  # "after 3" in a sales context means 3 pm
        h += 12
    return h


def _day(text: str, today: date) -> date | None:
    """The LAST day named wins: "can't do Thursday, how about Friday" means Friday."""
    t = text.lower()
    found: list[tuple[int, date]] = []
    for m in re.finditer(r"\b(today|tonight)\b", t):
        found.append((m.start(), today))
    for m in re.finditer(r"\btomorrow\b", t):
        found.append((m.start(), today + timedelta(days=1)))
    for m in re.finditer(DAY_RE, t):
        target = [d[:3] for d in DAYS].index(m.group(1)[:3])
        ahead = (target - today.weekday()) % 7 or 7  # "Thursday" said on a Thursday means next week
        found.append((m.start(), today + timedelta(days=ahead)))
    return max(found)[1] if found else None


def parse_window(text: str, now: datetime) -> tuple[datetime, datetime] | None:
    """Return (start, end) in now's time zone, or None if no day is named."""
    day = _day(text, now.date())
    if day is None:
        return None
    t = text.lower()
    start, end = DAY_START, DAY_END
    for word, (s, e) in PARTS.items():
        if word in t:
            start, end = s, e
    num = r"(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?"
    if m := re.search(r"\b(?:after|from)\s+" + num, t):
        start, end = _hour(m.group(1), m.group(3)), DAY_END
    elif m := re.search(r"\bbefore\s+" + num, t):
        start, end = DAY_START, _hour(m.group(1), m.group(3))
    elif m := re.search(r"\b(?:at|around)\s+" + num, t):
        start = _hour(m.group(1), m.group(3))
        end = start + 1
    tz = now.tzinfo
    s = datetime.combine(day, time(start), tz)
    e = datetime.combine(day, time(min(end, 23)), tz)
    return (s, e) if e > s else None


def describe(window: tuple[datetime, datetime]) -> str:
    s, e = window
    def fmt(d):
        return d.strftime("%-I%p").lower() if d.minute == 0 else d.strftime("%-I:%M%p").lower()
    return f"{s.strftime('%A')} between {fmt(s)} and {fmt(e)}"
