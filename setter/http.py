"""Small JSON-over-HTTPS helper with retries, shared by the GHL and voice clients.

Retries:
  429 (rate limited)          any method; the request wasn't processed. Waits Retry-After if given
                              (seconds or an HTTP date, at most MAX_RETRY_WAIT seconds).
  5xx and network errors      GET / PUT / DELETE only. A POST that failed mid-way (book, send SMS,
                              start call) may have gone through, so it's not repeated blindly:
                              the engine's pre-dial guard and booking re-check decide what happens next.
"""
from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

IDEMPOTENT = {"GET", "PUT", "DELETE"}
MAX_RETRY_WAIT = 30.0  # a webhook reply shouldn't hang for an hour because a server said "3600"


def retry_after_seconds(value: str | None) -> float | None:
    """Seconds from a Retry-After header ("2" or an HTTP date), capped; None if unusable."""
    value = (value or "").strip()
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        seconds = (when - datetime.now(UTC)).total_seconds()
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return min(seconds, MAX_RETRY_WAIT)


class APIError(Exception):
    def __init__(self, status: int | None, method: str, url: str, body: str = ""):
        super().__init__(f"{method} {url} failed ({status}): {body[:300]}")
        self.status, self.body = status, body


def request_json(method: str, url: str, headers: dict, body: dict | None = None, timeout: float = 15,
                 retries: int = 3, backoff: float = 1.0, sleep=time.sleep) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, method=method, data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace") if e.fp else ""
            retryable = e.code == 429 or (e.code >= 500 and method in IDEMPOTENT)
            if not retryable or attempt == retries:
                raise APIError(e.code, method, url, text) from None
            wait = retry_after_seconds(e.headers.get("Retry-After") if e.headers else None)
            sleep(wait if wait is not None else backoff * 2 ** attempt)
        except urllib.error.URLError as e:
            if method not in IDEMPOTENT or attempt == retries:
                raise APIError(None, method, url, str(e.reason)) from None
            sleep(backoff * 2 ** attempt)
    raise AssertionError("unreachable")
