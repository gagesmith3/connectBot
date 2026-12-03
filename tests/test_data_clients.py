"""CoreClient / V2Client behaviour: errors come back as data, never raise."""

from __future__ import annotations

import httpx
import pytest

from src.connectbot.readonly_http import fill_path
from tests.conftest import FakeDataServer


def test_core_400_body_reaches_caller(data_server: FakeDataServer) -> None:
    problem = {"title": "Bad Request", "detail": "Unknown query parameter(s): id", "allowed": ["name"]}
    data_server.routes["/api/v1/orders/customer"] = (400, problem)

    response = data_server.core().get("/orders/customer", {"id": "7"})

    assert response.status == 400
    assert response.body["allowed"] == ["name"]
    assert response.error == "http_400"


def test_success_carries_body_and_fetch_time(data_server: FakeDataServer) -> None:
    data_server.routes["/api/v1/equipment/stock"] = {"data": [{"name": "QUICKSHOT", "units": 3}]}
    response = data_server.core().get("/equipment/stock")
    assert response.status == 200 and response.error is None
    assert response.body["data"][0]["units"] == 3
    assert response.fetched_at.tzinfo is not None


def test_timeout_returns_status_zero(data_server: FakeDataServer) -> None:
    data_server.routes["/api/v1/heading/planning"] = httpx.ReadTimeout("slow")
    response = data_server.core().get("/heading/planning")
    assert (response.status, response.error, response.body) == (0, "timeout", None)


def test_connection_refused_returns_unavailable(data_server: FakeDataServer) -> None:
    data_server.routes["/v2/heading/summary"] = httpx.ConnectError("refused")
    response = data_server.v2().get("/v2/heading/summary")
    assert (response.status, response.error) == (0, "unavailable")


def test_non_json_body_is_an_error_not_a_crash(data_server: FakeDataServer) -> None:
    data_server.routes["/api/v1/health"] = lambda request: httpx.Response(200, text="<html>oops</html>")
    response = data_server.core().get("/health")
    assert (response.status, response.error) == (200, "not_json")


def test_blank_params_are_not_sent(data_server: FakeDataServer) -> None:
    data_server.routes["/api/v1/livewire/spools"] = {"data": []}
    data_server.core().get("/livewire/spools", {"location": "SHED", "heat": "", "vendor": "  ", "owner": None})
    params = data_server.requests[0].url.params
    assert dict(params) == {"location": "SHED"}


def test_fill_path_cannot_escape() -> None:
    path = fill_path("/equipment/serials/{serial}", {"serial": "../../platform/users"})
    assert path == "/equipment/serials/%2E%2E%2F%2E%2E%2Fplatform%2Fusers"
    assert path.count("/") == 3


def test_fill_path_dot_segment_cannot_climb(data_server: FakeDataServer) -> None:
    data_server.routes["/api/v1/equipment/serials/%2E%2E"] = {"serial": ".."}
    data_server.core().get(fill_path("/equipment/serials/{serial}", {"serial": ".."}))
    assert data_server.requests[0].url.raw_path == b"/api/v1/equipment/serials/%2E%2E"


def test_fill_path_requires_every_value() -> None:
    with pytest.raises(KeyError):
        fill_path("/studhub/lots/{lot}", {})


def test_v2_client_refuses_non_v2_paths(data_server: FakeDataServer) -> None:
    with pytest.raises(ValueError):
        data_server.v2().get("/v1/metrics/backlog")
    assert data_server.requests == []


def test_a_timeout_is_not_retried(data_server: FakeDataServer) -> None:
    # A hung endpoint hangs again: retrying doubles the wait and blows the question's time limit.
    from src.connectbot.core_client import CoreClient

    data_server.routes["/api/v1/heading/planning"] = httpx.ReadTimeout("slow")
    client = CoreClient(data_server.CORE_BASE, "k", timeout_seconds=1, max_retries=1, transport=data_server.transport)
    assert client.get("/heading/planning").error == "timeout"
    assert len(data_server.requests) == 1
