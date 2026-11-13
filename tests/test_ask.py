"""The command-line runner: one question through the real Agent, no Slack."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from src.connectbot import ask
from src.connectbot.handlers import build_agent
from tests.conftest import FakeClaude, FakeDataServer, make_message

NOW = datetime(2026, 10, 7, 14, 5)


def _submit(body: str, **extra: Any) -> Any:
    spec = {"layout": "prose", "headline": "Stock", "body": body, "status": "answered", **extra}
    block = {"type": "tool_use", "id": "toolu_s", "name": "submit_answer", "input": spec, "caller": {"type": "direct"}}
    return make_message([block], stop_reason="tool_use")


def _stock_call() -> Any:
    block = {
        "type": "tool_use",
        "id": "toolu_1",
        "name": "core_equipment_stock",
        "input": {},
        "caller": {"type": "direct"},
    }
    return make_message([block], stop_reason="tool_use")


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[FakeClaude, FakeDataServer]:
    for key in ("SLACK_BOT_TOKEN", "SLACK_SIGNING_SECRET", "SLACK_APP_TOKEN", "SALES_ACCESS_USERS"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("QUESTION_LOG_FILE", str(tmp_path / "q.jsonl"))
    claude = FakeClaude()
    data = FakeDataServer({"/api/v1/equipment/stock": {"data": [{"model": "Quick Shot", "units": 7}]}})

    def fake_build(settings: Any) -> Any:
        return build_agent(settings, sdk=claude, core=data.core(), v2=data.v2(), clock=lambda: NOW)

    monkeypatch.setattr(ask, "build_agent", fake_build)
    return claude, data


def test_ask_cli_runs_without_slack(
    wired: tuple[FakeClaude, FakeDataServer], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    claude, data = wired
    claude.replies += [
        _stock_call(),
        _submit(
            "You said $5,000; 7 in stock.",
            kpis=[
                {"label": "Quick Shot", "source": "core_equipment_stock#1", "field": "data[0].units", "format": "int"}
            ],
            layout="quick",
        ),
    ]
    empty_env = tmp_path / "empty.env"
    empty_env.write_text("", encoding="utf-8")

    code = ask.main(["is $5,000 of Quick Shots a lot?", "--user", "U1", "--env-file", str(empty_env)])

    out = capsys.readouterr().out
    assert code == 0
    assert "$[masked]" in out and "5,000" not in out  # dollars masked without --show-money
    assert "Quick Shot" in out and "7" in out  # KPI values come from the blocks
    assert "Core: live" in out  # footer
    assert [r.method for r in data.requests] == ["GET"]
    assert "outcome: answered" in out and "core_equipment_stock" in out


def test_show_money_prints_amounts(
    wired: tuple[FakeClaude, FakeDataServer], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    claude, _ = wired
    claude.replies += [_submit("You said $5,000.")]
    empty_env = tmp_path / "empty.env"
    empty_env.write_text("", encoding="utf-8")

    assert ask.main(["is $5,000 a lot?", "--show-money", "--env-file", str(empty_env)]) == 0
    assert "$5,000" in capsys.readouterr().out


def test_channel_flag_and_user_set_the_audience(
    wired: tuple[FakeClaude, FakeDataServer], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude, _ = wired
    monkeypatch.setenv("SALES_ACCESS_USERS", "U_SALES")
    empty_env = tmp_path / "empty.env"
    empty_env.write_text("", encoding="utf-8")
    claude.replies += [_submit("hi"), _submit("hi")]

    ask.main(["sales today?", "--user", "U_SALES", "--env-file", str(empty_env)])
    ask.main(["sales today?", "--user", "U_SALES", "--channel", "--env-file", str(empty_env)])

    dm_tools = {t["name"] for t in claude.requests[0]["tools"]}
    channel_tools = {t["name"] for t in claude.requests[1]["tools"]}
    assert "v2_sales_summary" in dm_tools and "v2_sales_summary" not in channel_tools
