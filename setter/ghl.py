"""GoHighLevel API v2 client and an in-memory fake with the same interface.

Real endpoints (base https://services.leadconnectorhq.com, header Version: 2021-04-15):
  GET  /calendars/{calendarId}/free-slots?startDate=<ms>&endDate=<ms>&timezone=<tz>
  POST /calendars/events/appointments
  PUT  /calendars/events/appointments/{eventId}
  GET  /contacts/{contactId}/appointments
  GET  /contacts/{contactId}               (tags: the pre-dial guard looks for the rep takeover tag)
  POST /conversations/messages            (type SMS, sent from the sub-account's number)
  POST /contacts/{contactId}/tags
The real client has not been run against a live sub-account yet.
"""
from __future__ import annotations

import urllib.parse
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .http import request_json

BASE = "https://services.leadconnectorhq.com"


class GHLClient:
    def __init__(self, token: str, location_id: str, timeout: float = 15, **retry):
        self.token, self.location_id, self.timeout, self.retry = token, location_id, timeout, retry

    def _req(self, method: str, path: str, body: dict | None = None, query: dict | None = None) -> dict:
        url = BASE + path + ("?" + urllib.parse.urlencode(query) if query else "")
        return request_json(method, url, {
            "Authorization": f"Bearer {self.token}", "Version": "2021-04-15",
            "Content-Type": "application/json", "Accept": "application/json"}, body, self.timeout, **self.retry)

    def free_slots(self, calendar_id: str, start: datetime, end: datetime, tz: str) -> list[datetime]:
        data = self._req("GET", f"/calendars/{calendar_id}/free-slots", query={
            "startDate": int(start.timestamp() * 1000), "endDate": int(end.timestamp() * 1000), "timezone": tz})
        out = []
        for val in data.values():
            if isinstance(val, dict) and "slots" in val:
                out += [datetime.fromisoformat(s) for s in val["slots"]]
        return sorted(s for s in out if start <= s < end)

    def create_appointment(self, calendar_id: str, contact_id: str, start: datetime, end: datetime, title: str) -> dict:
        return self._req("POST", "/calendars/events/appointments", {
            "calendarId": calendar_id, "locationId": self.location_id, "contactId": contact_id,
            "startTime": start.isoformat(), "endTime": end.isoformat(), "title": title,
            "appointmentStatus": "confirmed"})

    def update_appointment(self, appointment_id: str, start: datetime, end: datetime) -> dict:
        return self._req("PUT", f"/calendars/events/appointments/{appointment_id}", {
            "startTime": start.isoformat(), "endTime": end.isoformat()})

    def contact_appointments(self, contact_id: str) -> list[dict]:
        return self._req("GET", f"/contacts/{contact_id}/appointments").get("events", [])

    def contact(self, contact_id: str) -> dict:
        return self._req("GET", f"/contacts/{contact_id}").get("contact", {})

    def send_sms(self, contact_id: str, text: str) -> dict:
        return self._req("POST", "/conversations/messages", {"type": "SMS", "contactId": contact_id, "message": text})

    def add_tags(self, contact_id: str, tags: list[str]) -> dict:
        return self._req("POST", f"/contacts/{contact_id}/tags", {"tags": tags})


class FakeGHL:
    """Test calendar: 30 minute slots on the hour, 9 am to 7 pm, Monday to Friday."""

    def __init__(self, tz: str = "America/Chicago", busy: list[datetime] | None = None):
        self.tz = ZoneInfo(tz)
        self.appointments: list[dict] = []
        self.sms: list[dict] = []
        self.tags: dict[str, set] = {}
        self.busy = set(busy or [])

    def free_slots(self, calendar_id, start, end, tz):
        taken = {datetime.fromisoformat(a["startTime"]) for a in self.appointments} | self.busy
        out, day = [], start.astimezone(self.tz).replace(hour=0, minute=0, second=0, microsecond=0)
        while day < end:
            if day.weekday() < 5:
                for h in range(9, 19):
                    s = day.replace(hour=h)
                    if start <= s < end and s not in taken:
                        out.append(s)
            day += timedelta(days=1)
        return out

    def create_appointment(self, calendar_id, contact_id, start, end, title):
        if start not in self.free_slots(calendar_id, start, start + timedelta(minutes=1), str(self.tz)):
            raise ValueError("slot no longer free")
        appt = {"id": f"appt-{len(self.appointments) + 1}", "calendarId": calendar_id, "contactId": contact_id,
                "startTime": start.isoformat(), "endTime": end.isoformat(), "title": title,
                "appointmentStatus": "confirmed"}
        self.appointments.append(appt)
        return appt

    def update_appointment(self, appointment_id, start, end):
        appt = next(a for a in self.appointments if a["id"] == appointment_id)
        others = [a for a in self.appointments if a is not appt]
        if start.isoformat() in {a["startTime"] for a in others} or start in self.busy:
            raise ValueError("slot no longer free")
        appt.update(startTime=start.isoformat(), endTime=end.isoformat())
        return appt

    def contact_appointments(self, contact_id):
        return [a for a in self.appointments if a["contactId"] == contact_id]

    def contact(self, contact_id):
        return {"id": contact_id, "tags": sorted(self.tags.get(contact_id, set()))}

    def send_sms(self, contact_id, text):
        self.sms.append({"contactId": contact_id, "message": text})
        return {"ok": True}

    def add_tags(self, contact_id, tags):
        self.tags.setdefault(contact_id, set()).update(tags)
        return {"ok": True}
