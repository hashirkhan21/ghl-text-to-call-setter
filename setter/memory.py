"""Per-contact memory: consent per channel, application answers, SMS and call history,
latest time preference and any open question. Stored in SQLite."""
from dataclasses import dataclass, field


@dataclass
class Contact:
    contact_id: str
    phone: str
    first_name: str
    consent_sms: bool = False
    consent_voice: bool = False
    opted_out: bool = False
    application: dict = field(default_factory=dict)
    preference_text: str | None = None
    open_question: str | None = None


class Memory:
    def get_by_phone(self, phone: str) -> Contact | None: ...
    def save(self, contact: Contact) -> None: ...
    def log_message(self, contact_id: str, channel: str, direction: str, text: str) -> None: ...
    def history(self, contact_id: str) -> list[dict]: ...
