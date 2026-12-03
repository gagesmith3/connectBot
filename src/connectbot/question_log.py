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
        explainer: str | None = None,
        body_chars: int | None = None,
        fetches: int | None = None,
        trail: list[list[str]] | None = None,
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
        if explainer:
            line["explainer"] = explainer
        if body_chars is not None:
            line["body_chars"] = body_chars
        if fetches is not None:
            line["fetches"] = fetches
        if trail is not None:
            line["trail"] = trail  # tool names per fetch round: which trails questions follow
        for step, step_seconds in (timings or {}).items():
            line[f"{step}_s"] = round(step_seconds, 2)
        try:
            with self._lock:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                with self._path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(line, ensure_ascii=False) + "\n")
        except OSError as error:
            logger.warning("Could not write the question log: %s", type(error).__name__)
