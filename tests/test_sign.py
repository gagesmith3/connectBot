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
from src.connectbot.sign import ACTIONS, MAX_COMMANDS, SignClient, SignError, build_state, load_sign_catalog, sign_tool
from tests.conftest import FakeClaude, FakeDataServer, make_settings
from tests.test_agent_loop import NOW, call, msg, submit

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


def _set_sign(use_id: str, *commands: dict[str, str]) -> Any:
    return call(use_id, "set_sign", commands=list(commands))


def _agent(tmp_path: Path, replies: list[Any], sign: SignClient) -> tuple[Agent, FakeClaude]:
    claude = FakeClaude(replies)
    agent = Agent(
        claude=ClaudeClient(claude, model="claude-sonnet-5-5", effort="medium"),
        core=FakeDataServer().core(),
        v2=FakeDataServer().v2(),
        entries=load_catalog()[0],
        settings=make_settings(),
        question_log=QuestionLog(str(tmp_path / "q.jsonl")),
        clock=lambda: NOW,
        sign=sign,
        map_text="THE MAP",
    )
    return agent, claude


def _results(claude: FakeClaude, request_index: int) -> list[dict[str, Any]]:
    return list(claude.requests[request_index]["messages"][-1]["content"])


def test_set_sign_tool_applies_once_and_is_evidence_sign_1(tmp_path: Path) -> None:
    sign = FakeSign()
    replies = [msg(_set_sign("toolu_s", cmd("preset", "Halloween"))), msg(submit())]
    agent, claude = _agent(tmp_path, replies, sign.client())
    result = agent.answer("put the sign on halloween", for_user("U_ANYONE", False, set()), [])
    assert result.outcome == "answered" and result.tools_called == ["sign"] and result.tools_ok == ["sign"]
    assert json.loads(sign.requests[0].content)["ps"] == 5
    note = _results(claude, 1)[0]
    assert note["tool_use_id"] == "toolu_s" and note["content"] == "[sign#1] sign: done: preset Halloween"
    assert result.evidence["sign#1"].data["ok"] is True
    first = claude.requests[0]
    assert "set_sign" in [t["name"] for t in first["tools"]] and "set_sign" in first["system"][0]["text"]


def test_second_set_sign_is_not_sent(tmp_path: Path) -> None:
    sign = FakeSign()
    replies = [
        msg(_set_sign("toolu_a", cmd("power", "on")), _set_sign("toolu_b", cmd("power", "off"))),
        msg(_set_sign("toolu_c", cmd("power", "off"))),
        msg(submit()),
    ]
    agent, claude = _agent(tmp_path, replies, sign.client())
    agent.answer("sign on then off", for_user("U_ANY", True, set()), [])
    assert len(sign.requests) == 1
    assert "already done" in _results(claude, 1)[1]["content"] and "already done" in _results(claude, 2)[0]["content"]


def test_sign_failure_is_reported_to_the_model(tmp_path: Path) -> None:
    sign = FakeSign(error=httpx.ConnectError("x"))
    agent, claude = _agent(tmp_path, [msg(_set_sign("toolu_s", cmd("power", "off"))), msg(submit())], sign.client())
    result = agent.answer("turn the sign off", for_user("U_ANY", True, set()), [])
    assert "not done: the sign is offline" in _results(claude, 1)[0]["content"]
    assert result.tools_called == ["sign"] and result.tools_ok == []


def test_a_command_outside_the_closed_list_never_reaches_the_sign(tmp_path: Path) -> None:
    sign = FakeSign()
    replies = [msg(_set_sign("toolu_s", {"action": "text", "value": "HELLO", "segment": ""})), msg(submit())]
    agent, claude = _agent(tmp_path, replies, sign.client())
    agent.answer("write HELLO on the sign", for_user("U_ANY", True, set()), [])
    assert sign.requests == [] and "not done" in _results(claude, 1)[0]["content"]


def test_no_sign_tool_without_a_sign_url(tmp_path: Path) -> None:
    from tests.test_agent_loop import Harness

    h = Harness(tmp_path, [msg(_set_sign("toolu_s", cmd("power", "on"))), msg(submit())])
    h.ask("sign red")
    assert "set_sign" not in [t["name"] for t in h.claude.requests[0]["tools"]]
    assert "set_sign" not in h.claude.requests[0]["system"][0]["text"]
    note = h.results(1)[0]
    assert note["is_error"] is True and "not offered" in note["content"]


def test_sign_tool_lists_only_catalogue_names() -> None:
    tool = sign_tool(CATALOG)
    command = tool["input_schema"]["properties"]["commands"]["items"]
    assert tool["name"] == "set_sign" and command["properties"]["action"]["enum"] == list(ACTIONS)
    assert set(command["required"]) == {"action", "value", "segment"} and command["additionalProperties"] is False
    assert tool["input_schema"]["properties"]["commands"]["maxItems"] == MAX_COMMANDS
    for name in [*CATALOG.presets, *CATALOG.colors, *CATALOG.effects, *CATALOG.segments]:
        assert name in tool["description"], name


def test_an_answer_beside_set_sign_waits_for_the_sign_result(tmp_path: Path) -> None:
    sign = FakeSign(error=httpx.ConnectError("down"))
    replies = [
        msg(submit("toolu_early", headline="Done: the sign is off"), _set_sign("toolu_s", cmd("power", "off"))),
        msg(submit(headline="Not done: the sign did not answer")),
    ]
    agent, claude = _agent(tmp_path, replies, sign.client())
    result = agent.answer("turn the sign off", for_user("U_ANY", True, set()), [])
    early, sign_note = _results(claude, 1)
    assert early["tool_use_id"] == "toolu_early" and early["is_error"] is True
    assert sign_note["tool_use_id"] == "toolu_s" and "[sign#1]" in sign_note["content"]
    assert "Not done" in result.text and "Done: the sign is off" not in result.text
