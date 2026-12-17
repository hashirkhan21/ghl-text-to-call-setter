"""Small JSON-over-HTTPS helper with retries, shared by the GHL and voice clients.

Retries:
  429 (rate limited)          any method; the request wasn't processed. Waits Retry-After if given.
  5xx and network errors      GET / PUT / DELETE only. A POST that failed mid-way (book, send SMS,
                              start call) may have gone through, so it's not repeated blindly:
                              the engine's pre-dial guard and booking re-check decide what happens next.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

IDEMPOTENT = {"GET", "PUT", "DELETE"}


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
            wait = e.headers.get("Retry-After") if e.headers else None
            sleep(float(wait) if wait and wait.replace(".", "", 1).isdigit() else backoff * 2 ** attempt)
        except urllib.error.URLError as e:
            if method not in IDEMPOTENT or attempt == retries:
                raise APIError(None, method, url, str(e.reason)) from None
            sleep(backoff * 2 ** attempt)
    raise AssertionError("unreachable")
