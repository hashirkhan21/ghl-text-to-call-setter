"""Check the environment before going live: `python -m setter.config` lists every missing or
invalid setting at once, instead of the server failing on the first webhook."""
from __future__ import annotations

import os
import re
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

COMMON = ["GHL_TOKEN", "GHL_LOCATION_ID", "GHL_CALENDAR_ID", "WEBHOOK_SECRET"]
VOICE = {"vapi": ["VAPI_API_KEY", "VAPI_ASSISTANT_ID", "VAPI_PHONE_NUMBER_ID"],
         "retell": ["RETELL_API_KEY", "RETELL_FROM_NUMBER"]}
RATES = ["RATE_SMS_PER_SEGMENT", "RATE_VOICE_PER_MINUTE", "RATE_LLM_PER_1K_INPUT", "RATE_LLM_PER_1K_OUTPUT"]


def problems(env: dict | None = None) -> list[str]:
    env = os.environ if env is None else env
    out = []
    provider = env.get("VOICE_PROVIDER", "vapi").strip().lower()
    if provider not in VOICE:
        out.append(f"VOICE_PROVIDER must be 'vapi' or 'retell', not {provider!r}")
    for key in COMMON + VOICE.get(provider, []):
        if not env.get(key, "").strip():
            out.append(f"{key} is not set")
    secret = env.get("WEBHOOK_SECRET", "")
    if secret and len(secret) < 16:
        out.append("WEBHOOK_SECRET should be at least 16 characters (it's the only lock on the webhooks)")
    try:
        ZoneInfo(env.get("COACH_TZ", "America/Chicago"))
    except (ZoneInfoNotFoundError, ValueError):
        out.append(f"COACH_TZ {env.get('COACH_TZ')!r} is not a time zone name like America/Chicago")
    number = env.get("RETELL_FROM_NUMBER", "")
    if provider == "retell" and number and not re.fullmatch(r"\+[1-9]\d{6,14}", number):
        out.append("RETELL_FROM_NUMBER must be in E.164 form, like +15125550100")
    for key in RATES:
        if env.get(key):
            try:
                float(env[key])
            except ValueError:
                out.append(f"{key} must be a number")
    return out


if __name__ == "__main__":
    found = problems()
    print("\n".join(f"- {p}" for p in found) if found else "Config looks complete.")
    sys.exit(1 if found else 0)
