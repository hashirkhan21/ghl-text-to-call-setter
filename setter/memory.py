"""Per-contact memory shared by SMS and voice: consent per channel, application answers,
every message and call in one timeline, the latest time preference and any open question.
SQLite so it survives restarts; a pilot can swap it for Postgres or GHL custom fields."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Contact:
    contact_id: str
    phone: str
    first_name: str
    consent_sms: bool = False
    consent_voice: bool = False
    opted_out: bool = False
    needs_human: bool = False
    rep_took_over: bool = False  # a team member owns the conversation now; the AI stays out of it
    application: dict = field(default_factory=dict)
    window_start: datetime | None = None
    window_end: datetime | None = None
    preference_text: str | None = None
    open_question: str | None = None
    offered_slots: list[str] = field(default_factory=list)
    timezone: str | None = None  # the lead's own zone (GHL contact.timezone); None means the coach's


@dataclass
class Callback:
    id: int
    contact_id: str
    due_at: datetime
    status: str  # queued, dialing, done, cancelled
    reason: str | None = None


SCHEMA = """
create table if not exists contacts (contact_id text primary key, phone text unique, data text);
create table if not exists events (id integer primary key, contact_id text, at text, channel text,
    direction text, text text);
create table if not exists callbacks (id integer primary key, contact_id text, due_at text,
    status text, reason text);
create table if not exists seen_messages (message_id text primary key);
"""


class Memory:
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.executescript(SCHEMA)

    def first_time(self, message_id: str) -> bool:
        """True the first time a webhook's id is seen (an SMS message id, or "call-ended:<call id>");
        GHL and the voice platforms may deliver the same event twice."""
        return self.db.execute("insert or ignore into seen_messages values (?)", (message_id,)).rowcount == 1

    def forget_message(self, message_id: str) -> None:
        """Handling failed (e.g. GHL was down): let the platform's retry through."""
        self.db.execute("delete from seen_messages where message_id=?", (message_id,))

    # contacts
    def save(self, c: Contact) -> None:
        data = dict(c.__dict__)
        for k in ("window_start", "window_end"):
            data[k] = data[k].isoformat() if data[k] else None
        self.db.execute("insert or replace into contacts values (?,?,?)", (c.contact_id, c.phone, json.dumps(data)))

    def _load(self, row) -> Contact | None:
        if not row:
            return None
        data = json.loads(row[0])
        for k in ("window_start", "window_end"):
            data[k] = datetime.fromisoformat(data[k]) if data[k] else None
        return Contact(**data)

    def get(self, contact_id: str) -> Contact | None:
        return self._load(self.db.execute("select data from contacts where contact_id=?", (contact_id,)).fetchone())

    def get_by_phone(self, phone: str) -> Contact | None:
        return self._load(self.db.execute("select data from contacts where phone=?", (phone,)).fetchone())

    # timeline
    def log(self, contact_id: str, at: datetime, channel: str, direction: str, text: str) -> None:
        self.db.execute("insert into events (contact_id, at, channel, direction, text) values (?,?,?,?,?)",
                        (contact_id, at.isoformat(), channel, direction, text))

    def history(self, contact_id: str) -> list[dict]:
        rows = self.db.execute("select at, channel, direction, text from events where contact_id=? order by id",
                               (contact_id,)).fetchall()
        return [dict(at=r[0], channel=r[1], direction=r[2], text=r[3]) for r in rows]

    # callback queue
    def queue_callback(self, contact_id: str, due_at: datetime) -> Callback:
        existing = self.queued(contact_id)
        if existing:  # one pending callback per contact; a new text just moves it
            self.db.execute("update callbacks set due_at=? where id=?", (due_at.isoformat(), existing[0].id))
            return self.callback(existing[0].id)
        cur = self.db.execute("insert into callbacks (contact_id, due_at, status) values (?,?, 'queued')",
                              (contact_id, due_at.isoformat()))
        return self.callback(cur.lastrowid)

    def callback(self, cb_id: int) -> Callback:
        r = self.db.execute("select id, contact_id, due_at, status, reason from callbacks where id=?", (cb_id,)).fetchone()
        return Callback(r[0], r[1], datetime.fromisoformat(r[2]), r[3], r[4])

    def queued(self, contact_id: str | None = None) -> list[Callback]:
        q, args = "select id from callbacks where status='queued'", []
        if contact_id:
            q += " and contact_id=?"
            args.append(contact_id)
        return [self.callback(r[0]) for r in self.db.execute(q, args).fetchall()]

    def set_callback(self, cb_id: int, status: str, reason: str | None = None) -> None:
        self.db.execute("update callbacks set status=?, reason=? where id=?", (status, reason, cb_id))

    def cancel_callbacks(self, contact_id: str, reason: str) -> int:
        cbs = self.queued(contact_id)
        for cb in cbs:
            self.set_callback(cb.id, "cancelled", reason)
        return len(cbs)

    def finish_dialing(self, contact_id: str, status: str = "done", reason: str | None = None) -> None:
        self.db.execute("update callbacks set status=?, reason=coalesce(?, reason) where contact_id=? "
                        "and status='dialing'", (status, reason, contact_id))

    def all_callbacks(self, contact_id: str) -> list[Callback]:
        ids = self.db.execute("select id from callbacks where contact_id=? order by id", (contact_id,)).fetchall()
        return [self.callback(r[0]) for r in ids]
