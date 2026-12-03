"""
The question log (`logs/questions.jsonl`): one line per question with who asked,
which tools ran and how it ended. It drives what gets built next in Core and
compute. Answers are never logged; dollar amounts in the question or a gap
report are masked.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_DOLLARS = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?(?:\s?[KkMm](?![A-Za-z]))?")


def mask_dollars(text: str) -> str:
    return _DOLLARS.sub("$[masked]", text)


def _masked_request(request: dict[str, Any]) -> dict[str, Any]:
    params = request.get("params")
    shown = (
        {k: mask_dollars(v) if isinstance(v, str) else v for k, v in params.items()} if isinstance(params, dict) else {}
    )
    return {
        "round": request.get("round"),
        "tool": request.get("tool"),
        "params": shown,
        "status": request.get("status"),
    }


class QuestionLog:
    def __init__(self, path: str) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()

    def record(
        self,
        *,
        question: str,
        user_id: str,
        is_dm: bool,
        tools: list[str],
        outcome: str,
        gaps: list[dict[str, Any]],
        worked_out_rows: int | None,
        seconds: float,
        spend: dict[str, Any] | None = None,
        timings: dict[str, float] | None = None,
        model: str | None = None,
        body_chars: int | None = None,
        rounds: int | None = None,
        requests: list[dict[str, Any]] | None = None,
    ) -> None:
        line = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "question": mask_dollars(question),
            "user_id": user_id,
            "is_dm": is_dm,
            "tools": tools,
            "outcome": outcome,
            "gaps": [{k: mask_dollars(str(v)) for k, v in gap.items()} for gap in gaps],
            "worked_out_rows": worked_out_rows,
            "seconds": round(seconds, 2),
        }
        if spend:
            for key in ("calls", "input_tokens", "output_tokens", "cache_read_tokens", "dollars"):
                line[key] = spend.get(key)
        if model:
            line["model"] = model
        if body_chars is not None:
            line["body_chars"] = body_chars
        if rounds is not None:
            line["rounds"] = rounds
        if requests is not None:
            # Every endpoint call the model asked for, with its parameters and how it ended:
            # which trails questions follow, and which parameter values go wrong. Never a response.
            line["requests"] = [_masked_request(request) for request in requests]
        for step, step_seconds in (timings or {}).items():
            line[f"{step}_s"] = round(step_seconds, 2)
        try:
            with self._lock:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                with self._path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(line, ensure_ascii=False) + "\n")
        except OSError as error:
            logger.warning("Could not write the question log: %s", type(error).__name__)
