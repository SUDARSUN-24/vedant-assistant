"""Tiny JSON-over-HTTP helper on the standard library (no `requests` dependency)."""
from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from typing import Any


class HttpStatusError(Exception):
    """The server answered with a non-2xx status."""

    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"HTTP {status}")
        self.status = status
        self.body = body

    def json(self) -> Any:
        try:
            return json.loads(self.body)
        except ValueError:
            return None


class ConnectionFailed(Exception):
    """The server could not be reached, or did not answer in time."""


def request_json(
    url: str,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 60.0,
) -> Any:
    """POST `payload` as JSON (or GET when it is None) and return the decoded JSON reply."""
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="GET" if data is None else "POST")
    request.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed schemes
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise HttpStatusError(exc.code, exc.read().decode("utf-8", errors="replace")) from exc
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, ConnectionRefusedError):
            reason = "connection refused"
        elif isinstance(reason, (socket.timeout, TimeoutError)):
            reason = f"no answer within {timeout:g} seconds"
        raise ConnectionFailed(str(reason)) from exc
    try:
        return json.loads(body)
    except ValueError as exc:
        raise ConnectionFailed(f"the server sent a reply that is not JSON: {body[:120]!r}") from exc
