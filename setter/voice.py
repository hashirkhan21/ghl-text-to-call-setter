"""Vapi outbound calls and the tool calls the voice agent makes:
get_available_slots, book_appointment, update_preference, transfer_to_human, opt_out."""


class VapiClient:
    def start_call(self, phone: str, variables: dict) -> str: ...


def handle_tool_call(engine, contact, name: str, args: dict) -> str:
    raise NotImplementedError
