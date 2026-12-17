import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from setter.engine import Engine  # noqa: E402
from setter.ghl import FakeGHL  # noqa: E402
from setter.memory import Contact, Memory  # noqa: E402
from setter.voice import FakeVoice  # noqa: E402

TZ = ZoneInfo("America/Chicago")
NOW = datetime(2027, 1, 5, 10, 0, tzinfo=TZ)  # a Tuesday


@pytest.fixture
def world():
    ghl, voice, mem = FakeGHL(), FakeVoice(), Memory()
    eng = Engine(mem, ghl, voice, calendar_id="cal")
    mem.save(Contact("c1", "+15550000001", "Jordan", consent_sms=True, consent_voice=True))
    mem.save(Contact("c2", "+15550000002", "Alex", consent_sms=True, consent_voice=False))
    return eng, ghl, voice, mem
