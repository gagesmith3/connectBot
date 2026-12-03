"""The shop sign actuator: closed command list, one fixed endpoint, allowlisted askers. Fakes only."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from src.connectbot.agent_loop import Agent
from src.connectbot.catalog import load_catalog
from src.connectbot.claude_client import ClaudeClient
from src.connectbot.gate import for_user
from src.connectbot.question_log import QuestionLog
from src.connectbot.sign import SignClient, SignError, build_state, load_sign_catalog
from tests.conftest import FakeClaude, FakeDataServer, make_message, make_settings
from tests.test_agent_loop import NOW, USAGE, msg, submit

CATALOG = load_sign_catalog()


def cmd(action: str, value: str = "", segment: str = "") -> dict[str, str]:
    return {"action": action, "value": value, "segment": segment}


class FakeSign:
    def __init__(self, status: int = 200, error: Exception | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self._status = status
        self._error = error

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self._error:
            raise self._error
        return httpx.Response(self._status, json={"success": True})

    def client(self, **kw: Any) -> SignClient:
        return SignClient("http://sign.test", CATALOG, transport=httpx.MockTransport(self.handler), **kw)


# --- translation -------------------------------------------------------------


def test_preset_power_and_brightness_translate() -> None:
    state, said = build_state([cmd("preset", "halloween"), cmd("brightness", "50%")], CATALOG)
    assert state == {"ps": 5, "on": True, "bri": 128}
    assert said == ["preset Halloween", "brightness 50%"]
    assert build_state([cmd("power", "off")], CATALOG)[0] == {"on": False}


def test_color_targets_segments_but_never_the_off_full_segment() -> None:
    state, _ = build_state([cmd("color", "red")], CATALOG)
    assert [s["id"] for s in state["seg"]] == [1, 2, 3, 4, 5]
    assert all(s["col"] == [[255, 0, 0]] and s["pal"] == 0 for s in state["seg"])
    one, _ = build_state([cmd("color", "#0000ff", "IWT_top")], CATALOG)
    assert one["seg"] == [{"id": 3, "col": [[0, 0, 255]], "pal": 0}]


def test_effect_translates() -> None:
    state, _ = build_state([cmd("effect", "Fire 2012", "stud_welding")], CATALOG)
    assert state["seg"] == [{"id": 5, "fx": 66}] and state["on"] is True


@pytest.mark.parametrize(
    "bad",
    [
        cmd("reboot"),
        cmd("preset", "nuke"),
        cmd("effect", "PS Fire"),
        cmd("color", "chartreuse"),
        cmd("color", "300,0,0"),
        cmd("color", "red", "full"),
        cmd("brightness", "0"),
        cmd("brightness", "101"),
        cmd("brightness", "bright"),
        cmd("power", "maybe"),
    ],
)
def test_anything_outside_the_closed_list_is_refused(bad: dict[str, str]) -> None:
    with pytest.raises(SignError):
        build_state([bad], CATALOG)


def test_brightness_cap_comes_from_settings() -> None:
    assert build_state([cmd("brightness", "40")], CATALOG, 40)[0] == {"bri": 102}
    with pytest.raises(SignError):
        build_state([cmd("brightness", "41")], CATALOG, 40)


# --- the client --------------------------------------------------------------


def test_only_post_json_state_to_the_configured_host() -> None:
    sign = FakeSign()
    result = sign.client().apply([cmd("preset", "RWB")])
    assert result.ok and result.summary == "done: preset RWB"
    (request,) = sign.requests
    assert (request.method, str(request.url)) == ("POST", "http://sign.test/json/state")
    assert json.loads(request.content) == {"ps": 1, "on": True, "v": False}


def test_preset_goes_first_then_brightness_in_a_second_request() -> None:
    sign = FakeSign()
    assert sign.client().apply([cmd("preset", "White"), cmd("brightness", "20")]).ok
    assert [json.loads(r.content) for r in sign.requests] == [
        {"ps": 2, "on": True, "v": False},
        {"bri": 51, "v": False},
    ]


def test_invalid_command_sends_nothing() -> None:
    sign = FakeSign()
    result = sign.client().apply([cmd("preset", "nuke")])
    assert not result.ok and "unknown preset" in result.summary and sign.requests == []


def test_sign_offline_and_refusal_are_reported() -> None:
    assert "offline" in FakeSign(error=httpx.ConnectError("x")).client().apply([cmd("power", "on")]).summary
    assert "timeout" in FakeSign(error=httpx.ReadTimeout("x")).client().apply([cmd("power", "on")]).summary
    assert "HTTP 500" in FakeSign(status=500).client().apply([cmd("power", "on")]).summary


def test_rate_limit() -> None:
    sign = FakeSign()
    client = sign.client(max_per_minute=2, clock=lambda: 0.0)
    assert client.apply([cmd("power", "on")]).ok and client.apply([cmd("power", "off")]).ok
    third = client.apply([cmd("power", "on")])
    assert not third.ok and "too many" in third.summary and len(sign.requests) == 2


def test_client_exposes_only_apply_and_close() -> None:
    import inspect

    public = {n for n, _ in inspect.getmembers(SignClient, callable) if not n.startswith("_")}
    assert public == {"apply", "close"}


# --- through the agent ---------------------------------------------------------


def _plan_with_sign(*commands: dict[str, str]) -> Any:
    body = {"calls": [], "depth": "simple", "sign": list(commands)}
    return make_message([{"type": "text", "text": json.dumps(body)}], usage=USAGE)


def _agent(tmp_path: Path, replies: list[Any], sign: SignClient) -> tuple[Agent, FakeClaude]:
    claude = FakeClaude(replies)
    agent = Agent(
        planner=ClaudeClient(claude, model="claude-haiku-5-5", effort="low", thinking=False, max_tokens=2000),
        claude=ClaudeClient(claude, model="claude-sonnet-5-5", effort="low"),
        core=FakeDataServer().core(),
        v2=FakeDataServer().v2(),
        entries=load_catalog()[0],
        settings=make_settings(),
        question_log=QuestionLog(str(tmp_path / "q.jsonl")),
        clock=lambda: NOW,
        sign=sign,
    )
    return agent, claude


def test_any_user_changes_sign_and_explainer_sees_result(tmp_path: Path) -> None:
    sign = FakeSign()
    agent, claude = _agent(tmp_path, [_plan_with_sign(cmd("preset", "Halloween")), msg(submit())], sign.client())
    result = agent.answer("put the sign on halloween", for_user("U_ANYONE", False, set()), [])
    assert result.outcome == "answered" and "sign" in result.tools_called
    assert json.loads(sign.requests[0].content)["ps"] == 5
    assert "[sign#1] sign: done: preset Halloween" in str(claude.requests[1]["messages"][0]["content"])
    planner = claude.requests[0]
    assert "The shop sign" in planner["system"][0]["text"]
    assert "sign" in planner["output_config"]["format"]["schema"]["properties"]


def test_sign_failure_is_reported_to_the_explainer(tmp_path: Path) -> None:
    sign = FakeSign(error=httpx.ConnectError("x"))
    agent, claude = _agent(tmp_path, [_plan_with_sign(cmd("power", "off")), msg(submit())], sign.client())
    agent.answer("turn the sign off", for_user("U_ANY", True, set()), [])
    assert "not done: the sign is offline" in str(claude.requests[1]["messages"][0]["content"])


def test_no_sign_client_means_no_sign_in_the_schema(tmp_path: Path) -> None:
    from tests.test_agent_loop import Harness, plan

    h = Harness(tmp_path, [plan(), msg(submit())])
    h.ask("sign red")
    assert "sign" not in h.claude.requests[0]["output_config"]["format"]["schema"]["properties"]
    assert "The shop sign" not in h.claude.requests[0]["system"][0]["text"]
