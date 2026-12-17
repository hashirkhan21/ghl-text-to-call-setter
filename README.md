# GHL text-to-call appointment setter (demo)

An AI appointment setter for leads who apply after a video sales letter but leave without booking.
It texts them, hands off to a voice call when they've consented to calls, remembers what they said
by text, and books into a GoHighLevel calendar.

> Status: **work in progress.** This is the starting structure of the demo. Modules are being
> filled in now. Everything runs on test contacts and a test calendar; nothing here has been run
> against live GoHighLevel, Twilio, Vapi or Retell accounts yet.

## The flow it demonstrates

1. A qualified applicant texts: *"I can do Thursday after 3, but I need to know how the coaching works first."*
2. The setter saves **Thursday after 3** and the open question to that contact's memory, and queues a callback a few minutes out (only if the contact consented to calls).
3. Right before dialing, a guard re-checks: still opted in? any appointment booked since? asked for a person?
4. The voice agent calls with the contact's memory loaded: it mentions Thursday, answers the coaching question, and offers times the coach actually has open.
5. The caller changes their mind ("actually Friday morning"), the agent updates the preference and offers new slots.
6. The agent books a slot in the GoHighLevel test calendar and the lead gets an SMS confirmation.
7. **If the lead books on their own first**, the GoHighLevel appointment webhook cancels the queued callback, and the pre-dial guard stops the call even if that webhook was missed.

Each run logs the conversation, the calendar entry, what stopped any call, and the cost of the conversation.

## Layout

```
setter/
  memory.py      one record per contact: consent per channel, application answers, SMS + call history, time preference
  timeparse.py   "Thursday after 3", "Friday morning", "tomorrow at 10" -> a time window
  intents.py     STOP / don't call / talk to a person / reschedule / time preference / question
  ghl.py         GoHighLevel API v2 client (free slots, appointments, SMS, tags) + an in-memory fake for tests
  voice.py       Vapi outbound call + tool-call handler (get slots, book, change time, transfer, opt out)
  engine.py      the orchestrator: inbound SMS, callback queue, pre-dial guard, booking webhook
  cost.py        cost per conversation from SMS segments, call minutes and LLM tokens
  app.py         webhook endpoints for GoHighLevel and Vapi
vapi/assistant.json   voice agent prompt, first message and tool definitions
scripts/simulate.py   runs the test scenarios end to end on fake data
tests/               pytest
```

## Test scenarios (from the pilot brief)

- Text-to-call handoff with "Thursday after 3" carried into the call
- Caller changes their mind about the time mid-call
- Lead books independently while a callback is queued (webhook path, and missed-webhook path)
- STOP and "talk to a person" on SMS and on the call
- Lead who consented to SMS only gets times by text, never a call

Interruptions (barge-in) are handled by the voice platform's audio layer and get tested on a live test number, not in this simulation.
