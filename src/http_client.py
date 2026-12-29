"""Resilient stdlib HTTP helpers with retries, timeouts, and clean errors."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any

USER_AGENT = "daily-tech-digest/1.0 (+https://github.com/features/actions)"
DEFAULT_TIMEOUT = 20
DEFAULT_RETRIES = 2


def http_get_bytes(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: int = DEFAULT_TIMEOUT,
    retries: int = DEFAULT_RETRIES,
) -> bytes:
    """Fetch raw bytes from a URL with retry on transient 429/5xx/network errors."""
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)

    last_err: Exception | None = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, headers=req_headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code in {429, 500, 502, 503, 504} and attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
    assert last_err is not None
    raise last_err


def http_get_json(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: int = DEFAULT_TIMEOUT,
    retries: int = DEFAULT_RETRIES,
) -> Any:
    raw = http_get_bytes(url, headers=headers, timeout=timeout, retries=retries)
    return json.loads(raw.decode("utf-8", errors="replace"))


def http_post_bytes(
    url: str,
    data: bytes,
    *,
    headers: dict[str, str] | None = None,
    timeout: int = DEFAULT_TIMEOUT,
    method: str = "POST",
) -> tuple[int, bytes]:
    """Send a POST/PATCH request and return (status_code, response_body)."""
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.read()


def http_post_json(
    url: str,
    payload: Any,
    *,
    headers: dict[str, str] | None = None,
    timeout: int = DEFAULT_TIMEOUT,
    method: str = "POST",
) -> tuple[int, Any]:
    body = json.dumps(payload).encode("utf-8")
    req_headers = {"Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    status, resp_body = http_post_bytes(
        url, body, headers=req_headers, timeout=timeout, method=method
    )
    if not resp_body:
        return status, None
    try:
        return status, json.loads(resp_body.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return status, resp_body.decode("utf-8", errors="replace")
