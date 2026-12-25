"""Classify an inbound text. Rules first, so compliance words never depend on a model."""
from __future__ import annotations

import re

from .timeparse import parse_window

HELP = {"help", "info"}
# Compared with spaces and end punctuation removed, so "STOP ALL" and "Opt-out." match too.
OPT_OUT = {"stop", "stopall", "unsubscribe", "cancel", "end", "quit", "optout", "revoke"}
# Opt-outs written as a sentence. Carriers and the FCC expect "any reasonable" way of saying
# stop to be honoured, not just the bare keyword. "Stop by Thursday" and "stop calling" don't match.
OPT_OUT_PHRASES = [
    r"\bstop (texting|txting|messaging|contacting|sending|emailing)\b",
    r"^(please )?stop( it)?( now)?( please)?[.!]*$",
    r"\b(don'?t|do not|never) (text|message|contact) me\b",
    r"\bremove me\b", r"\btake me off\b", r"\bunsubscribe\b", r"\bopt(-| )?out\b",
    r"\bleave me alone\b", r"\bwrong number\b", r"\blose my number\b",
]
NO_CALLS = [r"\bdon'?t call\b", r"\bdo not call\b", r"\bno calls?\b", r"\btext only\b", r"\bstop calling\b"]
HUMAN = [r"\b(real |actual )?(person|human)\b", r"\bspeak (to|with) (someone|the coach|a coach)\b",
         r"\btalk (to|with) (someone|the coach|a coach)\b"]
RESCHEDULE = [r"\breschedul", r"\bchange (my|the) (time|appointment|call)\b", r"\bmove (my|the) (call|appointment)\b",
              r"\bmove it\b", r"\bpush it\b", r"\bcan'?t make it\b", r"\bcannot make it\b",
              r"\bactually\b", r"\binstead\b", r"\bchanged my mind\b"]


def classify(text: str, now) -> set[str]:
    t = text.strip().lower()
    found: set[str] = set()
    if re.sub(r"[\s.!-]", "", t) in OPT_OUT:
        return {"opt_out"}  # a bare STOP keyword ends all contact, nothing else matters
    if any(re.search(p, t) for p in OPT_OUT_PHRASES):
        return {"opt_out"}
    if t.replace(".", "").replace("?", "").replace("!", "") in HELP:
        return {"help"}  # bare HELP keyword: who's texting and how to stop ("can you help me" is not this)
    if any(re.search(p, t) for p in NO_CALLS):
        found.add("no_calls")
    if any(re.search(p, t) for p in HUMAN):
        found.add("human")
    if any(re.search(p, t) for p in RESCHEDULE):
        found.add("reschedule")
    if parse_window(text, now):
        found.add("time_preference")
    # "can we do wednesday at 11?" is a time request, not a question for the call to answer
    asks = re.search(r"\b(how|what|why|who|is it|does it|do you|cost|price|much)\b", t)
    if asks or ("?" in t and "time_preference" not in found):
        found.add("question")
    if re.fullmatch(r"[1-3]", t):
        found.add("slot_pick")
    return found
