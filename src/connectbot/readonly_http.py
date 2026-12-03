"""
GET-only HTTP for the bot's two data APIs (Core API and FastAPI /v2).

The class has exactly two public methods, `get` and `close`; there is no way
to send a body or choose a method, and redirects are never followed. Every
outcome comes back as a DataResponse (a problem+json 4xx included) so the
agent loop can hand it to Claude instead of crashing.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

_RETRYABLE = frozenset({502, 503, 504})


@dataclass(frozen=True)
class DataResponse:
    status: int  # HTTP status, or 0 when nothing answered
    body: Any  # parsed JSON (problem+json on 4xx); None when nothing usable came back
    fetched_at: datetime
    error: str | None  # "timeout" | "unavailable" | "redirect" | "not_json" | "http_<status>" | None


def fill_path(template: str, values: Mapping[str, Any]) -> str:
    """Put path values into a template, each kept inside its own segment.

    Slashes and dots are percent-encoded, so neither "a/b" nor ".." can reach
    another route.
    """
    path = template
    for name in _path_names(template):
        segment = quote(str(values[name]), safe="").replace(".", "%2E")
        path = path.replace("{" + name + "}", segment)
    return path


def _path_names(template: str) -> list[str]:
    names: list[str] = []
    rest = template
    while "{" in rest:
        start = rest.index("{")
        end = rest.index("}", start)
        names.append(rest[start + 1 : end])
        rest = rest[end + 1 :]
    return names


class ReadOnlyHttp:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        timeout_seconds: float,
        max_retries: int = 1,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._max_retries = max(0, max_retries)
        self._http = httpx.Client(timeout=timeout_seconds, follow_redirects=False, transport=transport)

    def _check_path(self, path: str) -> None:
        if not path.startswith("/"):
            raise ValueError("path must start with '/'")

    def get(self, path: str, params: Mapping[str, Any] | None = None) -> DataResponse:
        self._check_path(path)
        sent = {k: v for k, v in (params or {}).items() if v is not None and str(v).strip() != ""}
        url = self._base_url + path
        attempts = self._max_retries + 1
        for attempt in range(1, attempts + 1):
            try:
                response = self._http.get(url, params=sent, headers={"X-API-Key": self._api_key})
            except httpx.TimeoutException:
                # Not retried: a hung endpoint hangs again, and the question has a time limit.
                return DataResponse(0, None, _now(), "timeout")
            except httpx.TransportError:
                if attempt < attempts:
                    time.sleep(0.2 * attempt)
                    continue
                return DataResponse(0, None, _now(), "unavailable")
            if response.status_code in _RETRYABLE and attempt < attempts:
                time.sleep(0.2 * attempt)
                continue
            return _to_data_response(response)
        return DataResponse(0, None, _now(), "unavailable")  # pragma: no cover - loop always returns

    def close(self) -> None:
        self._http.close()


def _now() -> datetime:
    return datetime.now(UTC)


def _to_data_response(response: httpx.Response) -> DataResponse:
    status = response.status_code
    if 300 <= status < 400:
        return DataResponse(status, None, _now(), "redirect")
    try:
        body = response.json()
    except ValueError:
        return DataResponse(status, None, _now(), "not_json" if status < 400 else f"http_{status}")
    if status >= 400:
        return DataResponse(status, body, _now(), f"http_{status}")
    return DataResponse(status, body, _now(), None)
