"""The orchestrator. Every entry point takes `now` so the whole flow is testable.

inbound SMS  -> memory (+ callback queue if the lead consented to calls)
cron tick    -> pre-dial guard -> outbound call with memory loaded
voice tools  -> live slots, booking, change of time, person, opt-out
GHL webhook  -> any booking cancels the queued callback; a rep taking over cancels it too
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .cost import Usage, sms_segments
from .intents import classify
from .memory import Contact, Memory
from .timeparse import describe, parse_window

BOOKED = {"booked", "confirmed", "new", "showed"}
TAKEOVER_TAG = "ai-setter-paused"  # a rep adds this in GHL to take the lead over from the AI


ZONE_NAMES = {"America/New_York": "Eastern", "America/Detroit": "Eastern", "America/Chicago": "Central",
              "America/Denver": "Mountain", "America/Phoenix": "Arizona", "America/Los_Angeles": "Pacific",
              "America/Anchorage": "Alaska", "Pacific/Honolulu": "Hawaii"}


def fmt_slot(s: datetime, tz: ZoneInfo | None = None) -> str:
    s = s.astimezone(tz) if tz else s
    return s.strftime("%a %b %-d at %-I:%M %p").replace(":00 ", " ")


def zone_label(tz: ZoneInfo, at: datetime) -> str:
    return ZONE_NAMES.get(str(tz)) or at.astimezone(tz).strftime("%Z")


def valid_zone(name: str | None) -> str | None:
    try:
        return str(ZoneInfo(name)) if name else None
    except (ZoneInfoNotFoundError, ValueError):
        return None


# Call outcomes that mean nobody talked to the lead (Vapi endedReason / Retell disconnection_reason).
NO_ANSWER = {"customer-did-not-answer", "customer-busy", "voicemail", "did-not-answer", "no-answer",
             "busy", "failed-to-connect", "dial_no_answer", "dial_busy", "dial_failed", "voicemail_reached",
             "user_declined"}


def missed(ended_reason: str | None, seconds: float) -> bool:
    r = (ended_reason or "").lower()
    return r in NO_ANSWER or any(k in r for k in ("did-not-answer", "voicemail", "busy", "no-answer"))


class Engine:
    def __init__(self, memory: Memory, ghl, voice, calendar_id: str, tz: str = "America/Chicago",
                 callback_delay=timedelta(minutes=5), slot_minutes: int = 30,
                 call_hours: tuple[int, int] = (9, 20), coach_name: str = "the coach",
                 max_attempts: int = 2, retry_delay=timedelta(hours=3), business_name: str = "the coaching team"):
        self.m, self.ghl, self.voice = memory, ghl, voice
        self.calendar_id, self.tz = calendar_id, ZoneInfo(tz)
        self.callback_delay, self.slot_minutes, self.call_hours = callback_delay, slot_minutes, call_hours
        self.coach_name, self.business_name = coach_name, business_name
        self.max_attempts, self.retry_delay = max_attempts, retry_delay
        self.usage: dict[str, Usage] = {}
        self.audit: list[str] = []  # human-readable log of every decision

    # helpers
    def lead_tz(self, c: Contact) -> ZoneInfo:
        """Times the lead reads or says, and calling hours, are in the lead's zone; the calendar stays the coach's."""
        return ZoneInfo(c.timezone) if valid_zone(c.timezone) else self.tz

    def callable_at(self, c: Contact, when: datetime) -> datetime:
        """`when`, or the next start of calling hours on the lead's clock if `when` falls outside them."""
        tz = self.lead_tz(c)
        local = when.astimezone(tz)
        start_h, end_h = self.call_hours
        if start_h <= local.hour < end_h:
            return when
        return datetime.combine(local.date() + timedelta(days=local.hour >= end_h), time(start_h), tz)

    def _note(self, now: datetime, text: str) -> None:
        self.audit.append(f"{now.astimezone(self.tz):%a %H:%M} {text}")

    def _use(self, cid: str) -> Usage:
        return self.usage.setdefault(cid, Usage())

    def _sms(self, c: Contact, text: str, now: datetime) -> None:
        if not c.consent_sms or c.opted_out:
            self._note(now, f"[{c.first_name}] SMS not sent: no SMS consent")
            return
        self.ghl.send_sms(c.contact_id, text)
        self.m.log(c.contact_id, now, "sms", "out", text)
        self._use(c.contact_id).sms_segments += sms_segments(text)

    def upcoming(self, c: Contact, now: datetime) -> list[dict]:
        out = []
        for a in self.ghl.contact_appointments(c.contact_id):
            status = (a.get("appointmentStatus") or "confirmed").lower()
            if status in BOOKED and datetime.fromisoformat(a["startTime"]) > now:
                out.append(a)
        return out

    def slots(self, c: Contact, now: datetime, window=None, limit: int = 3) -> list[datetime]:
        start, end = window or (c.window_start, c.window_end)
        if not start or end <= now:
            start, end = now, now + timedelta(days=3)
        start = max(start, now + timedelta(hours=1))
        found = self.ghl.free_slots(self.calendar_id, start, end, str(self.tz))
        return found[:limit]

    def book(self, c: Contact, start: datetime, now: datetime, via: str) -> dict:
        end = start + timedelta(minutes=self.slot_minutes)
        existing = self.upcoming(c, now)
        if existing:  # a lead who's already booked gets their booking moved, never a second one
            action = f"moved from {fmt_slot(datetime.fromisoformat(existing[0]['startTime']), self.tz)} to"
            appt = self.ghl.update_appointment(existing[0]["id"], start, end)
        else:
            appt = self.ghl.create_appointment(self.calendar_id, c.contact_id, start, end,
                                               f"Strategy call with {c.first_name} (booked by AI setter)")
            action = "booked"
        n = self.m.cancel_callbacks(c.contact_id, f"booked on {via}")
        c.open_question, c.offered_slots = None, []
        self.m.save(c)
        self._note(now, f"[{c.first_name}] {action} {fmt_slot(start, self.tz)} via {via}; {n} queued callback(s) cancelled")
        verb = "moved to" if existing else f"booked with {self.coach_name} for"
        tz = self.lead_tz(c)
        self._sms(c, f"You're {verb} {fmt_slot(start, tz)} ({zone_label(tz, start)} time). "
                     "Reply here if you need to change it.", now)
        return appt

    def offer_slots_by_sms(self, c: Contact, now: datetime, lead_in: str) -> str:
        found = self.slots(c, now)
        c.offered_slots = [s.isoformat() for s in found]
        self.m.save(c)
        if not found:
            self._sms(c, "I don't see an open time then. Is there another day that works?", now)
            return "no_slots"
        lines = " ".join(f"{i + 1}) {fmt_slot(s, self.lead_tz(c))}" for i, s in enumerate(found))
        self._sms(c, f"{lead_in} {lines}. Reply 1, 2 or 3 to book.", now)
        return "slots_offered_by_sms"

    # 1. inbound SMS
    def on_inbound_sms(self, phone: str, text: str, now: datetime, lead_timezone: str | None = None) -> str:
        c = self.m.get_by_phone(phone)
        if not c:
            self._note(now, "SMS from unknown number ignored")
            return "unknown_contact"
        if valid_zone(lead_timezone) and lead_timezone != c.timezone:
            c.timezone = valid_zone(lead_timezone)
            self.m.save(c)
        self.m.log(c.contact_id, now, "sms", "in", text)
        self._use(c.contact_id).sms_segments += sms_segments(text)
        intents = classify(text, now)

        if "help" in intents:  # carriers expect a HELP reply even from a contact who opted out
            self._sms(c, f"{self.business_name}: AI assistant for booking your strategy call. "
                         "Reply STOP to stop all texts and calls, or TEXT ONLY for no calls. "
                         "Msg & data rates may apply.", now)
            self._note(now, f"[{c.first_name}] HELP keyword: sent who we are and how to stop")
            return "help_sent"

        if c.opted_out:
            if text.strip().lower() in ("start", "unstop", "yes"):
                c.opted_out = False  # carrier re-subscribe keyword: SMS only, calls stay off until re-consented
                c.consent_voice = False
                self.m.save(c)
                self._note(now, f"[{c.first_name}] re-subscribed to SMS by keyword; calls stay off")
                return "resubscribed_sms"
            self._note(now, f"[{c.first_name}] opted out earlier: message logged, no reply, no call")
            return "ignored_opted_out"

        if c.rep_took_over and "opt_out" not in intents:
            self._note(now, f"[{c.first_name}] a rep has this lead: message logged for them, no AI reply, no call")
            return "logged_for_rep"

        if "opt_out" in intents:
            c.opted_out = True
            self.m.save(c)
            n = self.m.cancel_callbacks(c.contact_id, "lead texted STOP")
            self.ghl.add_tags(c.contact_id, ["ai-setter-opted-out"])
            self._note(now, f"[{c.first_name}] STOP: opted out of all channels, {n} callback(s) cancelled")
            return "opted_out"  # the carrier / GHL sends the STOP confirmation itself

        if "no_calls" in intents:
            c.consent_voice = False
            n = self.m.cancel_callbacks(c.contact_id, "lead asked not to be called")
            self._note(now, f"[{c.first_name}] voice consent withdrawn, {n} callback(s) cancelled")

        if "human" in intents:
            c.needs_human = True
            self.m.save(c)
            n = self.m.cancel_callbacks(c.contact_id, "lead asked for a person")
            self.ghl.add_tags(c.contact_id, ["ai-setter-needs-human"])
            self._note(now, f"[{c.first_name}] asked for a person: tagged for the team, {n} callback(s) cancelled")
            self._sms(c, "Got it. Someone from the team will reach out to you personally.", now)
            return "handed_to_human"

        if "slot_pick" in intents and c.offered_slots:
            pick = int(text.strip()) - 1
            if pick < len(c.offered_slots):
                self.book(c, datetime.fromisoformat(c.offered_slots[pick]), now, "SMS")
                return "booked"

        window = parse_window(text, now.astimezone(self.lead_tz(c)))
        if window:
            c.window_start, c.window_end, c.preference_text = *window, text
            self._note(now, f"[{c.first_name}] remembered preference: {describe(window)}")
        if "question" in intents:
            c.open_question = text
        self.m.save(c)

        if not (window or "question" in intents):
            if "no_calls" in intents:
                self._sms(c, "No problem, we'll keep it to text.", now)
                return "voice_off"
            return "logged"

        booked = self.upcoming(c, now)
        if booked and not (window and "reschedule" in intents):
            when = fmt_slot(datetime.fromisoformat(booked[0]["startTime"]), self.lead_tz(c))
            self._sms(c, f"You're already booked for {when}. "
                         "Reply with a new day if you'd like to move it.", now)
            return "already_booked"
        if booked:  # someone already booked never needs a sales call; move it by text
            self._note(now, f"[{c.first_name}] wants to reschedule: offering new times by SMS, no call")
            r = self.offer_slots_by_sms(c, now, "No problem. Here's what's open to move it to:")
            return "reschedule_offered" if r == "slots_offered_by_sms" else r

        if c.consent_voice and not c.opted_out:
            due = self.callable_at(c, now + self.callback_delay)
            self.m.queue_callback(c.contact_id, due)
            goals = (["answer that"] if c.open_question else []) + ([f"lock in {describe(window)}"] if window else [])
            why = " and ".join(goals) or "find a time that works"
            if due == now + self.callback_delay:
                when = f"in about {int(self.callback_delay.total_seconds() // 60)} minutes"
            else:  # don't promise a call in 5 minutes at 6:30 AM their time
                local = due.astimezone(self.lead_tz(c))
                day = "today" if local.date() == now.astimezone(self.lead_tz(c)).date() else local.strftime("%A")
                when = f"at {local:%-I %p} your time {day}".replace("AM", "am").replace("PM", "pm")
            self._sms(c, f"Thanks {c.first_name}! I'll give you a quick call {when} to {why}. "
                         "Reply 'text only' if you'd rather not get a call.", now)
            self._note(now, f"[{c.first_name}] callback queued for {due.astimezone(self.tz):%H:%M}")
            return "callback_queued"

        self._note(now, f"[{c.first_name}] no voice consent: offering slots by SMS")
        return self.offer_slots_by_sms(c, now, f"Here's what {self.coach_name} has open:")

    # 2. callback queue
    def pre_dial_guard(self, c: Contact, now: datetime) -> str | None:
        if c.opted_out:
            return "lead opted out"
        if not c.consent_voice:
            return "no consent for calls"
        if c.needs_human:
            return "lead asked for a person"
        if c.rep_took_over:
            return "a rep took over the conversation"
        if TAKEOVER_TAG in (self.ghl.contact(c.contact_id).get("tags") or []):
            c.rep_took_over = True  # the takeover webhook was missed; the tag in GHL still counts
            self.m.save(c)
            return "a rep took over the conversation (found on the contact right before dialing)"
        if self.upcoming(c, now):
            return "lead already booked (found on the calendar right before dialing)"
        return None

    def run_due_callbacks(self, now: datetime) -> list[tuple[str, str]]:
        results = []
        for cb in self.m.queued():
            if cb.due_at > now:
                continue
            c = self.m.get(cb.contact_id)
            reason = self.pre_dial_guard(c, now)
            if reason:
                self.m.set_callback(cb.id, "cancelled", reason)
                self._note(now, f"[{c.first_name}] call stopped: {reason}")
                results.append((c.first_name, f"stopped: {reason}"))
                continue
            tz = self.lead_tz(c)  # calling hours are the lead's local hours
            local = now.astimezone(tz)
            start_h, end_h = self.call_hours
            if not (start_h <= local.hour < end_h):
                nxt = datetime.combine(local.date() + timedelta(days=local.hour >= end_h), time(start_h), tz)
                self.m.queue_callback(c.contact_id, nxt)
                self._note(now, f"[{c.first_name}] outside calling hours, moved to {nxt:%a %H:%M}")
                results.append((c.first_name, "deferred"))
                continue
            call_id = self.voice.start_call(c.phone, self.call_variables(c, now))
            self.m.set_callback(cb.id, "dialing", call_id)
            self.m.log(c.contact_id, now, "voice", "out", f"call started ({call_id})")
            self._note(now, f"[{c.first_name}] dialing with memory: {c.preference_text!r}")
            results.append((c.first_name, f"dialing {call_id}"))
        return results

    def call_variables(self, c: Contact, now: datetime) -> dict:
        history = self.m.history(c.contact_id)[-6:]
        return {
            "first_name": c.first_name,
            "preferred_time": describe((c.window_start, c.window_end)) if c.window_start else "not given yet",
            "their_words": c.preference_text or "",
            "open_question": c.open_question or "none",
            "application": "; ".join(f"{k}: {v}" for k, v in c.application.items()),
            "recent_messages": " | ".join(f"{h['direction']} {h['channel']}: {h['text']}" for h in history),
            "today": now.astimezone(self.lead_tz(c)).strftime("%A %B %-d"),
            "lead_time_zone": zone_label(self.lead_tz(c), now),
        }

    # 3. GoHighLevel appointment webhook
    def on_appointment_webhook(self, payload: dict, now: datetime) -> str:
        appt = payload.get("appointment") or payload.get("calendar") or payload
        cid = payload.get("contact_id") or payload.get("contactId") or appt.get("contactId")
        status = (appt.get("appointmentStatus") or appt.get("status") or "confirmed").lower()
        c = self.m.get(cid) if cid else None
        if not c:
            return "unknown_contact"
        if status not in BOOKED:
            self._note(now, f"[{c.first_name}] appointment webhook ({status}): nothing to cancel")
            return "ignored"
        n = self.m.cancel_callbacks(c.contact_id, "lead booked independently (calendar webhook)")
        self._note(now, f"[{c.first_name}] booked independently: {n} queued callback(s) cancelled by webhook")
        return f"cancelled_{n}"

    # 3b. a rep takes the lead over (GHL workflow on the takeover tag)
    def on_rep_takeover(self, contact_id: str, now: datetime, rep: str | None = None) -> str:
        """A team member takes over: cancel the queued call and keep the AI out of the conversation."""
        c = self.m.get(contact_id)
        if not c:
            return "unknown_contact"
        c.rep_took_over = True
        self.m.save(c)
        n = self.m.cancel_callbacks(c.contact_id, f"{rep or 'a rep'} took over the conversation")
        self._note(now, f"[{c.first_name}] {rep or 'a rep'} took over: {n} queued callback(s) cancelled, AI paused")
        return f"cancelled_{n}"

    # 4. voice agent tools
    def handle_tool(self, phone: str, name: str, args: dict, now: datetime) -> str:
        c = self.m.get_by_phone(phone)
        if not c:
            return "I couldn't find this contact. Offer to have the team follow up."
        self.m.log(c.contact_id, now, "voice", "tool", f"{name}({args})")
        if name == "get_available_slots":
            window = parse_window(args.get("day_hint", ""), now.astimezone(self.lead_tz(c))) if args.get("day_hint") else None
            found = self.slots(c, now, window)
            c.offered_slots = [s.isoformat() for s in found]
            self.m.save(c)
            if not found:
                return "No open times in that window. Ask what other day works."
            tz = self.lead_tz(c)
            return (f"Open times, in the lead's {zone_label(tz, now)} time: "
                    + "; ".join(f"{fmt_slot(s, tz)} (start_time {s.isoformat()})" for s in found))
        if name == "update_preference":
            window = parse_window(args.get("text", ""), now.astimezone(self.lead_tz(c)))
            if not window:
                return "Couldn't tell which day they mean. Ask them to name a day."
            c.window_start, c.window_end, c.preference_text = *window, args["text"]
            self.m.save(c)
            self._note(now, f"[{c.first_name}] changed their mind on the call: {describe(window)}")
            return f"Saved: {describe(window)}. Now call get_available_slots."
        if name == "book_appointment":
            start = datetime.fromisoformat(args["start_time"])
            if start not in self.ghl.free_slots(self.calendar_id, start, start + timedelta(minutes=1), str(self.tz)):
                return "That time was just taken. Call get_available_slots and offer another."
            self.book(c, start, now, "the call")
            return f"Booked {fmt_slot(start, self.lead_tz(c))}. Confirm it and tell them a text confirmation is on its way."
        if name == "transfer_to_human":
            c.needs_human = True
            self.m.save(c)
            self.m.cancel_callbacks(c.contact_id, "lead asked for a person on the call")
            self.ghl.add_tags(c.contact_id, ["ai-setter-needs-human"])
            self._note(now, f"[{c.first_name}] asked for a person on the call: tagged for the team")
            return "Tell them a team member will call them back today, then end the call politely."
        if name == "opt_out":
            channel = args.get("channel", "all")
            if channel in ("voice", "all"):
                c.consent_voice = False
            if channel == "all":
                c.opted_out = True
            self.m.save(c)
            self.m.cancel_callbacks(c.contact_id, f"opted out of {channel} on the call")
            self._note(now, f"[{c.first_name}] opted out of {channel} on the call")
            return "Confirm they won't be contacted again on that channel and end the call."
        return f"Unknown tool {name}"

    def on_call_ended(self, phone: str, now: datetime, seconds: float, transcript: str = "",
                      platform_cost: float | None = None, tokens: tuple[int, int] = (0, 0),
                      ended_reason: str | None = None, call_id: str | None = None) -> str:
        """Vapi and Retell retry this webhook, so the same call can end twice. With the call's id, the
        repeat is ignored: no second "Sorry I missed you" text, no second retry, no double-counted minutes."""
        c = self.m.get_by_phone(phone)
        if not c:
            return "unknown_contact"
        if call_id and not self.m.first_time(f"call-ended:{call_id}"):
            self._note(now, f"[{c.first_name}] call-ended for {call_id} arrived again: ignored")
            return "duplicate_ignored"
        try:
            return self._record_call_end(c, now, seconds, transcript, platform_cost, tokens, ended_reason)
        except Exception:
            if call_id:
                self.m.forget_message(f"call-ended:{call_id}")  # failed (e.g. GHL down): the retry must go through
            raise

    def _record_call_end(self, c: Contact, now: datetime, seconds: float, transcript: str,
                         platform_cost: float | None, tokens: tuple[int, int], ended_reason: str | None) -> str:
        u = self._use(c.contact_id)
        u.call_seconds += seconds
        u.llm_input_tokens += tokens[0]
        u.llm_output_tokens += tokens[1]
        if platform_cost is not None:
            u.platform_reported_cost = (u.platform_reported_cost or 0) + platform_cost
        self.m.log(c.contact_id, now, "voice", "summary", transcript[:2000])
        if not missed(ended_reason, seconds):
            self.m.finish_dialing(c.contact_id)
            self._note(now, f"[{c.first_name}] call ended after {int(seconds)}s")
            return "recorded"
        self.m.finish_dialing(c.contact_id, "no_answer", ended_reason)
        return self.on_missed_call(c, now, ended_reason)

    def on_missed_call(self, c: Contact, now: datetime, ended_reason: str | None) -> str:
        """Nobody picked up: text the times instead, and try one more call later (up to max_attempts)."""
        c = self.m.get(c.contact_id)
        if c.opted_out or c.needs_human or c.rep_took_over or self.upcoming(c, now):
            self._note(now, f"[{c.first_name}] missed call ({ended_reason}); no follow-up needed")
            return "no_follow_up"
        attempts = sum(cb.status == "no_answer" for cb in self.m.all_callbacks(c.contact_id))
        last = attempts >= self.max_attempts
        if c.consent_sms:
            lead_in = (f"Sorry I missed you again, {c.first_name}. I won't keep calling, so here's what's open:"
                       if last else f"Sorry I missed you, {c.first_name}! Here's what's open:")
            self.offer_slots_by_sms(c, now, lead_in)
        if not last:
            due = self.callable_at(c, now + self.retry_delay)
            self.m.queue_callback(c.contact_id, due)
            self._note(now, f"[{c.first_name}] missed call {attempts}/{self.max_attempts} ({ended_reason}); "
                            f"times sent by text, one more try {due.astimezone(self.tz):%a %H:%M}")
            return "retry_queued"
        self._note(now, f"[{c.first_name}] missed call {attempts}/{self.max_attempts}; no more calls, text only")
        return "text_only"
