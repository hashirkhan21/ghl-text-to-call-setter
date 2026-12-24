# GoHighLevel setup for the pilot

Use a test sub-account or test contacts and a test calendar.

1. **Private integration token** with calendars, contacts and conversations scopes -> `GHL_TOKEN`, plus `GHL_LOCATION_ID` and the coach's `GHL_CALENDAR_ID`.
2. **Consent fields:** two contact fields (or tags) set by the application form: SMS consent and call consent. The setter only texts or calls on the channel the lead agreed to.
3. **Workflow "Customer Replied" (SMS)** -> Custom Webhook `POST /webhooks/ghl/inbound-sms` with `phone`, `message`, the message id as `messageId` (so a retried webhook is ignored) and the contact's time zone as `timezone`, e.g. `{{contact.timezone}}` (check the merge field name in your sub-account). Calling hours and offered times then follow the lead's clock; without it they follow `COACH_TZ`, header `X-Webhook-Secret`.
4. **Workflow "Appointment Status" (booked / confirmed)** for the coach's calendar -> Custom Webhook `POST /webhooks/ghl/appointment` with `contact_id` and the appointment status. This is what cancels a queued callback when the lead books through the link.
5. **Rep takeover:** when someone on the team wants a lead for themselves, they add the tag `ai-setter-paused` to the contact. A workflow "Contact Tag added: ai-setter-paused" -> Custom Webhook `POST /webhooks/ghl/rep-takeover` with `contact_id` (and the user's name as `user` if you want it in the log) cancels any queued call and keeps the AI from replying to that lead's texts. If that webhook is missed, the pre-dial guard reads the contact's tags in GHL right before dialing and stops the call anyway. A STOP from the lead still opts them out. Removing the tag does not restart the AI; that would be its own workflow.
6. **Cron** hitting `POST /tasks/run-callbacks` every minute.
7. **Team handoff:** a workflow on tag `ai-setter-needs-human` that assigns the contact and notifies the setter team. Tag `ai-setter-opted-out` should remove the contact from other nurture workflows.
8. **Phone number:** calls can go out from a Vapi-imported Twilio number or the number the sub-account already uses; texts go out through GHL Conversations from the sub-account's number.
