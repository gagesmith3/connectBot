"""Guard: the bot's data clients can only READ.

Both the Core API client and the FastAPI /v2 client are checked: every request
is a GET carrying the key, the classes expose nothing but get/close, and a
redirect is never followed (a redirect could turn into a request the bot did
not choose).
"""

from __future__ import annotations

import inspect

import httpx

from src.connectbot.core_client import CoreClient
from src.connectbot.readonly_http import ReadOnlyHttp
from src.connectbot.v2_client import V2Client
from tests.conftest import FakeDataServer


def test_both_clients_issue_only_get_with_key(data_server: FakeDataServer) -> None:
    data_server.routes["/api/v1/equipment/stock"] = {"data": []}
    data_server.routes["/v2/heading/summary"] = {"periods": {}}

    data_server.core().get("/equipment/stock", {"q": "x"})
    data_server.v2().get("/v2/heading/summary", {"date": "2026-11-12"})

    assert [r.method for r in data_server.requests] == ["GET", "GET"]
    assert data_server.requests[0].headers["X-API-Key"] == "core-key"
    assert data_server.requests[1].headers["X-API-Key"] == "fast-key"


def test_clients_expose_no_method_but_get_and_close() -> None:
    for cls in (ReadOnlyHttp, CoreClient, V2Client):
        public = {name for name, _ in inspect.getmembers(cls, callable) if not name.startswith("_")}
        assert public == {"get", "close"}, (cls.__name__, public)


def test_redirect_is_not_followed(data_server: FakeDataServer) -> None:
    def redirect(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://core.test/api/v1/platform/users"})

    data_server.routes["/api/v1/equipment/stock"] = redirect
    data_server.routes["/api/v1/platform/users"] = {"data": ["should never be fetched"]}

    response = data_server.core().get("/equipment/stock")

    assert (response.status, response.error) == (302, "redirect")
    assert len(data_server.requests) == 1
