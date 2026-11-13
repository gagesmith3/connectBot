"""
One Claude tool loop per question.

Each question is a fresh conversation: earlier exchanges are replayed as plain
text, and inside the loop every response is appended verbatim, so the request
history only ever grows (Claude Opus 5.5's history-editing check is enforced on
this account). Tools run through the GET-only clients and the money gate; only
tools offered for this audience ever run. Claude finishes with submit_answer;
the renderer fills KPI and table values from the evidence, and the bot adds its
own labels.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from slack_sdk.models.blocks import Block, SectionBlock

from .answer_renderer import render
from .answer_spec import SUBMIT_ANSWER_TOOL, AnswerSpec, Evidence, parse_answer_spec, resolve_path
from .catalog import Entry, tool_definitions
from .claude_client import CODE_EXECUTION_TOOL, ClaudeClient, ClaudeRequestError, ClaudeUnavailable
from .config import BotSettings
from .core_client import CoreClient
from .gate import Audience, apply_gate
from .grounding import ungrounded_numbers
from .labels import footer_lines
from .prompt import REPORT_GAP_TOOL, system_prompt, user_turn
from .question_log import QuestionLog
from .readonly_http import fill_path
from .v2_client import V2Client

logger = logging.getLogger(__name__)

Outcome = Literal["answered", "worked_out", "no_data", "no_endpoint", "error"]

MAX_RESULT_CHARS = 60_000
MAX_BOUNCES = 2
_CODE_RESULT_TYPES = {"code_execution_tool_result", "bash_code_execution_tool_result"}
_JSON_TYPES: dict[str, type | tuple[type, ...]] = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
}

BUSY = "Claude is busy or unreachable right now, so I can't answer. Try again in a minute."
CONFIG = "I hit a configuration problem talking to Claude; the error is logged."
TOO_LONG = (
    "That question took too long to work out. Try narrowing it (a shorter date range, or one header or customer)."
)
REFUSED = "Sorry, I can't help with that one."


@dataclass
class AgentResult:
    text: str
    blocks: list[Block]
    outcome: Outcome
    tools_called: list[str] = field(default_factory=list)
    evidence: dict[str, Evidence] = field(default_factory=dict)
    dev_info: dict[str, Any] = field(default_factory=dict)


class _Stop(Exception):
    def __init__(self, reply: str) -> None:
        super().__init__(reply)
        self.reply = reply


@dataclass
class _Turn:
    question: str
    audience: Audience
    started: float
    evidence: dict[str, Evidence] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=dict)
    tools_called: list[str] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)
    gaps: list[dict[str, Any]] = field(default_factory=list)
    code_ran: bool = False
    programmatic_rows: int = 0
    bounces: int = 0
    tool_executions: int = 0
    rounds: int = 0

    def next_key(self, name: str) -> str:
        self.counters[name] = self.counters.get(name, 0) + 1
        return f"{name}#{self.counters[name]}"

    @property
    def worked_out_rows(self) -> int | None:
        return self.programmatic_rows if self.code_ran else None


class Agent:
    def __init__(
        self,
        claude: ClaudeClient,
        core: CoreClient,
        v2: V2Client,
        entries: Sequence[Entry],
        settings: BotSettings,
        question_log: QuestionLog,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        self._claude = claude
        self._core = core
        self._v2 = v2
        self._entries = {e.name: e for e in entries}
        self._settings = settings
        self._log = question_log
        self._clock = clock
        fixed = [REPORT_GAP_TOOL, SUBMIT_ANSWER_TOOL, CODE_EXECUTION_TOOL]
        self._tools = {sales: tool_definitions(list(entries), sales) + fixed for sales in (False, True)}
        self._system = {sales: system_prompt(list(entries), sales) for sales in (False, True)}

    # --- public -----------------------------------------------------------

    def answer(self, question: str, audience: Audience, history: Sequence[tuple[str, str]]) -> AgentResult:
        turn = _Turn(question=question, audience=audience, started=time.monotonic())
        try:
            result = self._run(turn, history)
        except _Stop as stop:
            result = self._plain(stop.reply, "error", turn)
        except ClaudeUnavailable:
            result = self._plain(BUSY, "error", turn)
        except ClaudeRequestError:
            result = self._plain(CONFIG, "error", turn)
        self._log.record(
            question=question,
            user_id=audience.user_id,
            is_dm=audience.is_dm,
            tools=turn.tools_called,
            outcome=result.outcome,
            gaps=turn.gaps,
            worked_out_rows=turn.worked_out_rows,
            seconds=time.monotonic() - turn.started,
        )
        return result

    # --- the loop ---------------------------------------------------------

    def _run(self, turn: _Turn, history: Sequence[tuple[str, str]]) -> AgentResult:
        messages: list[Any] = []
        for asked, answered in history:
            messages.append({"role": "user", "content": asked})
            messages.append({"role": "assistant", "content": answered})
        messages.append({"role": "user", "content": user_turn(turn.question, turn.audience, self._clock())})
        system = self._system[turn.audience.sales]
        tools = self._tools[turn.audience.sales]
        offered = {t["name"] for t in tools}
        container: str | None = None

        while True:
            if turn.rounds >= self._settings.claude_max_rounds:
                raise _Stop(TOO_LONG)
            if time.monotonic() - turn.started > self._settings.claude_deadline_seconds:
                raise _Stop(TOO_LONG)
            turn.rounds += 1
            response = self._claude.create(system=system, tools=tools, messages=messages, container=container)
            if getattr(response, "container", None):
                container = response.container.id
            messages.append({"role": "assistant", "content": response.content})
            self._read_code_results(turn, response.content)

            if response.stop_reason == "refusal":
                raise _Stop(REFUSED)
            if response.stop_reason == "pause_turn":
                continue
            if response.stop_reason == "max_tokens":
                raise _Stop(TOO_LONG)

            uses = [b for b in response.content if b.type == "tool_use"]
            if not uses:
                text = "\n".join(b.text for b in response.content if b.type == "text").strip()
                return self._finish_prose(turn, text)

            results: list[dict[str, Any]] = []
            final: AgentResult | None = None
            for block in uses:
                if block.name == "submit_answer":
                    outcome = self._submit(turn, block)
                    if isinstance(outcome, AgentResult):
                        final = outcome
                    else:
                        results.append(outcome)
                elif block.name == "report_gap":
                    turn.gaps.append({k: str(v) for k, v in dict(block.input).items()})
                    results.append(_tool_result(block.id, "logged"))
                elif block.name not in offered or block.name not in self._entries:
                    results.append(_tool_result(block.id, f"tool {block.name!r} is not offered", error=True))
                else:
                    results.append(self._call_tool(turn, block))
            if final is not None:
                return final
            messages.append({"role": "user", "content": results})

    # --- tools --------------------------------------------------------------

    def _call_tool(self, turn: _Turn, block: Any) -> dict[str, Any]:
        turn.tool_executions += 1
        if turn.tool_executions > self._settings.claude_max_tool_calls:
            raise _Stop(TOO_LONG)
        entry = self._entries[block.name]
        tool_input = dict(block.input or {})
        from_code = getattr(getattr(block, "caller", None), "type", "direct") != "direct"
        problem = _validate(entry, tool_input)
        if problem:
            return _tool_result(block.id, problem, error=True)

        path_values = {p.name: tool_input.pop(p.name) for p in entry.params if p.in_path}
        client: CoreClient | V2Client = self._core if entry.source == "core" else self._v2
        started = time.monotonic()
        response = client.get(fill_path(entry.path, path_values), tool_input)
        seconds = time.monotonic() - started
        turn.tools_called.append(entry.name)

        if response.status != 200 or response.error:
            logger.info("Tool %s %s -> %s %s %.2fs", entry.name, tool_input, response.status, response.error, seconds)
            turn.calls.append({"tool": entry.name, "params": tool_input, "status": response.status, "rows": 0})
            body: dict[str, Any] = {"error": response.error or "failed", "status": response.status}
            if isinstance(response.body, dict):
                for key in ("title", "detail", "allowed", "errors"):
                    if key in response.body:
                        body[key] = response.body[key]
            return _tool_result(block.id, json.dumps(body), error=True)

        gated = apply_gate(entry, response.body, turn.audience)
        rows = _row_count(entry, gated)
        key = turn.next_key(entry.name)
        turn.evidence[key] = Evidence(
            key=key,
            tool=entry.name,
            source=entry.source,
            params={**path_values, **tool_input},
            data=gated,
            as_of=_as_of(entry, gated, response.fetched_at),
            rows=rows,
        )
        if from_code:
            turn.programmatic_rows += rows
        logger.info(
            "Tool %s %s -> 200 rows=%s %.2fs%s", entry.name, tool_input, rows, seconds, " (code)" if from_code else ""
        )
        turn.calls.append(
            {
                "tool": entry.name,
                "params": {**path_values, **tool_input},
                "status": 200,
                "rows": rows,
                "key": key,
                "from_code": from_code,
            }
        )
        payload = json.dumps({"evidence_key": key, "data": gated}, ensure_ascii=False, default=str)
        if len(payload) > MAX_RESULT_CHARS:
            payload = _truncate(key, entry, gated)
        return _tool_result(block.id, payload)

    def _read_code_results(self, turn: _Turn, content: list[Any]) -> None:
        for block in content:
            if block.type == "server_tool_use" or (
                block.type == "tool_use" and getattr(getattr(block, "caller", None), "type", "direct") != "direct"
            ):
                turn.code_ran = True
            elif block.type in _CODE_RESULT_TYPES:
                turn.code_ran = True
                stdout = getattr(getattr(block, "content", None), "stdout", None) or ""
                parsed = _last_json_line(stdout)
                if parsed is not None:
                    key = turn.next_key("computed")
                    turn.evidence[key] = Evidence(
                        key=key,
                        tool="code_execution",
                        source="computed",
                        params={},
                        data=parsed,
                        as_of=self._clock().isoformat(timespec="seconds"),
                        rows=1,
                    )

    # --- finishing ----------------------------------------------------------

    def _submit(self, turn: _Turn, block: Any) -> AgentResult | dict[str, Any]:
        spec = parse_answer_spec(dict(block.input or {}), turn.evidence)
        if spec is None:
            return _tool_result(block.id, "the answer needs a headline", error=True)
        missing = ungrounded_numbers(spec, turn.evidence, turn.question)
        if missing and turn.bounces < MAX_BOUNCES:
            turn.bounces += 1
            note = (
                f"These numbers are not in any tool result or code output: {', '.join(missing)}. "
                "Name the evidence field instead, work the figure out in code, or leave it out."
            )
            return _tool_result(block.id, note, error=True)
        return self._render(turn, spec, ungrounded=bool(missing))

    def _finish_prose(self, turn: _Turn, text: str) -> AgentResult:
        spec = AnswerSpec(layout="prose", headline="", body=text or "I don't have an answer for that.")
        missing = ungrounded_numbers(spec, turn.evidence, turn.question)
        return self._render(turn, spec, ungrounded=bool(missing))

    def _render(self, turn: _Turn, spec: AnswerSpec, ungrounded: bool) -> AgentResult:
        lines = footer_lines(spec, turn.evidence, turn.question, turn.worked_out_rows, ungrounded, self._clock().date())
        text, blocks = render(spec, turn.evidence, lines)
        if turn.gaps:
            outcome: Outcome = "no_endpoint"
        elif turn.worked_out_rows is not None:
            outcome = "worked_out"
        elif spec.status == "no_data":
            outcome = "no_data"
        else:
            outcome = "answered"
        return AgentResult(
            text=text,
            blocks=blocks,
            outcome=outcome,
            tools_called=list(turn.tools_called),
            evidence=dict(turn.evidence),
            dev_info=self._dev(turn, outcome),
        )

    def _plain(self, reply: str, outcome: Outcome, turn: _Turn) -> AgentResult:
        return AgentResult(
            text=reply,
            blocks=[SectionBlock(text=reply)],
            outcome=outcome,
            tools_called=list(turn.tools_called),
            evidence=dict(turn.evidence),
            dev_info=self._dev(turn, outcome),
        )

    def _dev(self, turn: _Turn, outcome: Outcome) -> dict[str, Any]:
        return {
            "model": self._claude.model,
            "effort": self._claude.effort,
            "outcome": outcome,
            "rounds": turn.rounds,
            "calls": turn.calls,
            "evidence_keys": list(turn.evidence),
            "worked_out_rows": turn.worked_out_rows,
            "gaps": turn.gaps,
            "bounces": turn.bounces,
            "seconds": round(time.monotonic() - turn.started, 2),
        }


# --- helpers ------------------------------------------------------------------


def _tool_result(use_id: str, content: str, error: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {"type": "tool_result", "tool_use_id": use_id, "content": content}
    if error:
        result["is_error"] = True
    return result


def _validate(entry: Entry, tool_input: dict[str, Any]) -> str | None:
    known = {p.name: p for p in entry.params}
    extra = sorted(set(tool_input) - set(known))
    if extra:
        return f"unknown parameter(s) {extra}; allowed are {sorted(known)}"
    for p in entry.params:
        if p.required and tool_input.get(p.name) in (None, ""):
            return f"parameter {p.name!r} is required"
    for name, value in tool_input.items():
        expected = _JSON_TYPES[known[name].type]
        if value is not None and (
            not isinstance(value, expected) or (known[name].type != "boolean" and isinstance(value, bool))
        ):
            return f"parameter {name!r} must be a {known[name].type}"
        allowed_values = known[name].enum
        if allowed_values and value not in allowed_values:
            return f"parameter {name!r} must be one of {list(allowed_values)}"
    return None


def _row_count(entry: Entry, data: Any) -> int:
    if entry.rows:
        rows = resolve_path(data, entry.rows)
        if isinstance(rows, list):
            return len(rows)
    return 1


def _as_of(entry: Entry, data: Any, fetched_at: datetime) -> str:
    if entry.source == "v2" and isinstance(data, dict):
        raw_meta = data.get("meta")
        meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
        for where in (meta, data):
            for key in ("loadedAt", "capturedAt"):
                if isinstance(where.get(key), str):
                    return str(where[key])
    return fetched_at.isoformat()


def _last_json_line(stdout: str) -> dict[str, Any] | None:
    for line in reversed(stdout.strip().splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _truncate(key: str, entry: Entry, data: Any) -> str:
    hint = "page with page/perPage, narrow the filters, or read it in code execution"
    if entry.rows and isinstance(data, dict):
        rows = resolve_path(data, entry.rows)
        if isinstance(rows, list):
            kept = list(rows)
            while kept:
                kept = kept[: max(1, len(kept) // 2)] if len(kept) > 1 else []
                shown = dict(data)
                shown[entry.rows.split(".")[0]] = kept if "." not in entry.rows else data[entry.rows.split(".")[0]]
                payload = json.dumps(
                    {
                        "evidence_key": key,
                        "data": shown,
                        "truncated": True,
                        "rows_shown": len(kept),
                        "rows_total": len(rows),
                        "hint": hint,
                    },
                    ensure_ascii=False,
                    default=str,
                )
                if len(payload) <= MAX_RESULT_CHARS:
                    return payload
    return json.dumps({"evidence_key": key, "truncated": True, "hint": hint})
