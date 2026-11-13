"""The question log: one JSON line per question; dollar amounts masked."""

from __future__ import annotations

import json
from pathlib import Path

from src.connectbot.question_log import QuestionLog


def test_record_writes_one_masked_line(tmp_path: Path) -> None:
    path = tmp_path / "logs" / "questions.jsonl"
    log = QuestionLog(str(path))
    log.record(
        question="where did the $39,800 quota come from? and $5k?",
        user_id="U1",
        is_dm=False,
        tools=["v2_sales_summary"],
        outcome="no_endpoint",
        gaps=[{"asked": "quota of $1,200.50", "missing": "no quota", "would_need": "a target table"}],
        worked_out_rows=None,
        seconds=3.25,
    )
    log.record(
        question="hi",
        user_id="U2",
        is_dm=True,
        tools=[],
        outcome="answered",
        gaps=[],
        worked_out_rows=None,
        seconds=1.0,
    )

    lines = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2
    first = lines[0]
    assert first["question"] == "where did the $[masked] quota come from? and $[masked]?"
    assert first["gaps"][0]["asked"] == "quota of $[masked]"
    assert first["user_id"] == "U1" and first["is_dm"] is False and first["outcome"] == "no_endpoint"
    assert first["seconds"] == 3.25 and "ts" in first


def test_unwritable_log_never_raises(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    log = QuestionLog(str(blocker / "questions.jsonl"))  # parent is a file
    log.record(
        question="hi", user_id="U", is_dm=True, tools=[], outcome="answered", gaps=[], worked_out_rows=None, seconds=0.1
    )
