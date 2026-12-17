"""Cost per conversation. Rates come from your own accounts (Twilio, Vapi or Retell, LLM),
so nothing here is a quote: set them in the environment or pass a Rates object."""
from __future__ import annotations

import math
import os
from dataclasses import dataclass


@dataclass
class Rates:
    sms_per_segment: float
    voice_per_minute: float  # telephony + voice platform, all-in per minute
    llm_per_1k_input: float
    llm_per_1k_output: float

    @classmethod
    def from_env(cls) -> "Rates":
        return cls(*(float(os.environ[k]) for k in (
            "RATE_SMS_PER_SEGMENT", "RATE_VOICE_PER_MINUTE", "RATE_LLM_PER_1K_INPUT", "RATE_LLM_PER_1K_OUTPUT")))


def sms_segments(text: str) -> int:
    gsm = all(ord(ch) < 128 for ch in text)
    single, multi = (160, 153) if gsm else (70, 67)
    return 1 if len(text) <= single else math.ceil(len(text) / multi)


@dataclass
class Usage:
    sms_segments: int = 0
    call_seconds: float = 0
    llm_input_tokens: int = 0
    llm_output_tokens: int = 0
    platform_reported_cost: float | None = None  # Vapi sends its own total; used when present

    def cost(self, r: Rates) -> dict:
        sms = self.sms_segments * r.sms_per_segment
        voice = (self.platform_reported_cost if self.platform_reported_cost is not None
                 else math.ceil(self.call_seconds / 60) * r.voice_per_minute)
        llm = self.llm_input_tokens / 1000 * r.llm_per_1k_input + self.llm_output_tokens / 1000 * r.llm_per_1k_output
        return {"sms": round(sms, 4), "voice": round(voice, 4), "llm": round(llm, 4),
                "total": round(sms + voice + llm, 4)}
