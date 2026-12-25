# GHL text-to-call appointment setter

[![tests](https://github.com/hashirkhan21/ghl-text-to-call-setter/actions/workflows/tests.yml/badge.svg)](https://github.com/hashirkhan21/ghl-text-to-call-setter/actions/workflows/tests.yml)

An AI appointment setter for people who apply after a video sales letter but leave without booking.
It texts them, hands off to a voice call when they've agreed to calls, carries what they said by text
into the call, and books into a GoHighLevel calendar. A queued callback stands down the moment the
lead books on their own.

**Status:** the engine, webhooks, voice tools and test scenarios run end to end on test contacts and a
fake GoHighLevel calendar (all tests pass, see [samples/sample-run.md](samples/sample-run.md)). The GHL and
Vapi/Retell clients follow their APIs but have **not been run against live accounts yet**; that's the
first step of a pilot.

## The handoff

```mermaid
flowchart TD
    A[Lead applies, leaves without booking] --> B[SMS conversation]
    B -->|STOP| X[Opted out: callbacks cancelled, tagged, silent]
    B -->|text only / SMS consent only| S[Three open times by text, reply 1-3 books]
    B -->|talk to a person| H[Tagged for the team, no call]
    B -->|time or question, voice consent| Q[Callback queued, one per lead]
    Q --> G{Pre-dial guard: opted out? booked in GHL? asked for a person? calling hours?}
    G -->|stop| C[Callback cancelled or moved to 9am]
    G -->|ok| V[Voice call with SMS memory as variables]
    V -->|get slots / change of mind / book| K[GHL appointment created or moved + confirmation text]
    V -->|no answer, busy, voicemail| M[Times by text, one retry 3h later, max 2 calls]
    L[Lead books via link: GHL webhook] -->|cancels| Q
    R[Rep tags ai-setter-paused: takeover webhook] -->|cancels, AI stays silent| Q
```

```
Lead texts "Thursday after 3, but how does the coaching work?"
  -> memory: Thursday 3pm-7pm + open question          (setter/memory.py, timeparse.py)
  -> SMS: "I'll call you in about 5 minutes..."         only if the lead consented to calls
  -> callback queued (one per lead; a new text moves it)
cron tick (every minute)
  -> pre-dial guard: opted out? calls withdrawn? asked for a person? a rep took over?
                     (live check of the contact's tags in GHL)
                     already booked? (live check of the lead's GHL appointments)
                     inside 9am-8pm on the LEAD's clock? (GHL contact time zone, else the coach's)
  -> Vapi call with memory as variables: preferred time, their words, open question, application answers
on the call (tools hit /webhooks/vapi)
  -> get_available_slots   live free slots from the coach's GHL calendar, inside the saved window
  -> update_preference     "actually Friday morning" -> new window, new slots
  -> book_appointment      re-checks the slot is still free, books, cancels callbacks, texts a confirmation
  -> transfer_to_human / opt_out
end-of-call report says no answer / busy / voicemail
  -> "Sorry I missed you" + three open times by text, one retry 3h later, never more than 2 calls
  -> the same report delivered twice (Vapi/Retell retry webhooks) is ignored by call id:
     one text, one retry, minutes counted once
GHL appointment webhook (lead booked via the link)
  -> cancels any queued callback; the pre-dial guard catches it if that webhook is missed
Rep takes the lead over (tags the contact ai-setter-paused in GHL)
  -> takeover webhook cancels the queued call; later texts are logged for the rep, no AI reply, no call
  -> the pre-dial guard catches it if that webhook is missed; a STOP still opts the lead out
Booked lead texts "can't make Thursday, can we do Friday morning?"
  -> new times by text, no call; the pick MOVES the existing GHL appointment (never a second booking)
```

## What the scenarios show ([samples/sample-run.md](samples/sample-run.md))

1. Text-to-call handoff: "Thursday after 3" reaches the call, the caller switches to Friday morning, the agent books it, the lead gets a text confirmation
2. Lead books on their own while a callback is queued: the booking webhook cancels it
3. Same, with the webhook missed: the pre-dial guard sees the appointment and doesn't dial
4. STOP after a callback was queued: cancelled, tagged, and later texts get no reply
5. "Can I talk to a real person?": tagged for the team, no call
6. SMS-only consent: times offered by text, booked by replying "2", never called
7. Nobody picks up: open times by text right away, one more call three hours later, then text only (2 calls max)
8. A booked lead texts that they can't make it: new times by text, the existing appointment is moved, no call
9. A lead on Pacific time texts at 6:30 AM their time: "after 3" means 3 PM Pacific, and the text promises a call at 9 AM their time, not in 5 minutes

Each run prints the conversation, the calendar entry, what stopped each call, a decision log and the
cost per conversation (with example rates you replace with your own).

Interruptions (barge-in) live in the voice platform's audio layer, so they're tested on a live test
number, not in this simulation.

## Run it

```bash
pip install -r requirements.txt
pytest -q
python scripts/simulate.py                 # prints the scenarios above
```

Live setup (pilot): copy `.env.example` to `.env`, fill in the GHL, voice and `WEBHOOK_SECRET` values,
run `python -m setter.config` (lists every missing or malformed setting at once; the server refuses to
start until it passes), then `uvicorn setter.app:app`, or `docker build -t setter . && docker run --env-file .env -p 8000:8000 -v setter-data:/data setter`.
Point a cron at `POST /tasks/run-callbacks` every minute and an uptime check at `GET /health`.
If GHL or the voice platform is down, webhooks answer 502 so the platform retries, and a text that
failed is processed again on that retry.
See [docs/ghl-setup.md](docs/ghl-setup.md) for the GHL workflows and [vapi/assistant.json](vapi/assistant.json)
for the agent prompt and tools.

**Retell instead of Vapi:** set `VOICE_PROVIDER=retell`, `RETELL_API_KEY` and `RETELL_FROM_NUMBER`; the same
five tools and memory are used. Setup in [retell/README.md](retell/README.md). Also not live-tested yet.

## Layout

```
setter/memory.py     one record per contact: consent per channel, application answers, SMS + call timeline, callback queue (SQLite)
setter/timeparse.py  "Thursday after 3", "Friday morning", "tomorrow at 10" -> a time window, no LLM needed
setter/intents.py    STOP (and opt-out sentences like "stop texting me"), HELP, text only, talk to a person, reschedule, time, question, slot pick
setter/ghl.py        GoHighLevel API v2 client + FakeGHL test calendar
setter/voice.py      Vapi and Retell outbound calls + their tool-call / call-ended payloads
setter/http.py       retries: 429 on any call (honours Retry-After), 5xx/network only on reads and updates,
                     never on a booking, SMS or dial, so a flaky API can't double-book or double-text
setter/engine.py     the orchestrator and the pre-dial guard
setter/cost.py       cost per conversation from SMS segments, call minutes and LLM tokens
setter/app.py        webhook endpoints (FastAPI), /health, 502 on upstream API failures
setter/config.py     `python -m setter.config`: checks the environment before going live
tests/               engine scenarios, webhook payloads, and request-level tests of the GHL and Vapi clients
                     (URLs, headers, bodies, retry rules) with the network stubbed out
```
