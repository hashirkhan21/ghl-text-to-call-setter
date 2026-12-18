# Running the calls on Retell instead of Vapi

The engine doesn't care which platform dials. Set `VOICE_PROVIDER=retell` and the same memory,
tools, pre-dial guard and missed-call handling apply.

**Not run against a live Retell account yet.** Payload shapes follow Retell's API reference
(create-phone-call, custom functions, the `call_ended` webhook).

1. Create a single-prompt agent. Paste [prompt.md](prompt.md) as its prompt; the `{{first_name}}`,
   `{{preferred_time}}`, `{{their_words}}`, `{{open_question}}`, `{{application}}`, `{{recent_messages}}`,
   `{{today}}` and `{{lead_time_zone}}` placeholders are filled from `retell_llm_dynamic_variables` on every call.
2. Add the five functions in [functions.json](functions.json) as Custom Functions, each POSTing to
   `https://<your-host>/webhooks/retell/function?secret=<WEBHOOK_SECRET>` with the full payload
   (`name`, `args`, `call`), not "args only".
3. Set the agent webhook to `https://<your-host>/webhooks/retell/events?secret=<WEBHOOK_SECRET>`.
   On `call_ended` the engine records duration and cost (Retell reports `combined_cost` in cents)
   and treats `dial_no_answer`, `dial_busy`, `dial_failed`, `voicemail_reached` and `user_declined`
   as a missed call: open times by text, one retry later, never more than two calls.
4. Env: `VOICE_PROVIDER=retell`, `RETELL_API_KEY`, `RETELL_FROM_NUMBER` (a number bought in or imported
   to Retell), optional `RETELL_AGENT_ID` (otherwise the number's default outbound agent is used).

Retell also signs requests with `X-Retell-Signature`; checking that signature is a pilot task.
Until then the shared secret on the URL is what keeps the endpoints closed.
