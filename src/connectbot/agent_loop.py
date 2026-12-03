"""
Two calls per question (plan revisions R1 and R2).

1. Plan: Haiku reads a one-line index of the tools offered to this audience and
   returns the calls to make as JSON, and marks the question simple or full.
2. Fetch: code runs those calls in parallel through the GET-only clients and the
   money gate. Each result becomes an Evidence item with a key.
3. Explain: the fast model (Haiku) answers a simple question; the careful model
   (Sonnet) answers a full one and takes over any second round. The explainer
   gets the question and every gated result and calls
   submit_answer. It may say what data is still missing (fetch_more, up to
   CLAUDE_MAX_FETCHES times, naming ids from earlier results so a trail can be
   followed; the planner picks those calls too) or record a gap (report_gap). It never sees
   the tool list. The renderer fills KPI and table values from the evidence,
   the number check bounces an invented figure once, and the bot adds its own
   labels.

All math happens in Core and FastAPI; the model only chooses calls and explains.
Only offered tools ever run, parameters are type-checked before any request,
and the explainer conversation is append-only.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from slack_sdk.models.blocks import Block, SectionBlock

from .answer_renderer import render
from .answer_spec import SUBMIT_ANSWER_TOOL, AnswerSpec, Evidence, parse_answer_spec, resolve_path
from .catalog import Entry
from .claude_client import ClaudeClient, ClaudeRequestError, ClaudeUnavailable
from .config import BotSettings
from .core_client import CoreClient
from .gate import Audience, apply_gate
from .grounding import ungrounded_numbers
from .labels import footer_lines
from .prompt import (
    FETCH_MORE_TOOL,
    MAX_CALLS,
    REPORT_GAP_TOOL,
    calls_schema,
    more_turn,
    planner_system,
    system_prompt,
    user_turn,
)
from .question_log import QuestionLog
from .readonly_http import DataResponse, fill_path
from .sign import MAX_COMMANDS as MAX_SIGN_COMMANDS
from .sign import SignClient
from .usage import Spend
from .v2_client import V2Client

logger = logging.getLogger(__name__)

Outcome = Literal["answered", "worked_out", "no_data", "no_endpoint", "error"]

EVIDENCE_CHARS = 15_000
MAX_BOUNCES = 1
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
NO_DATA_FETCHED = "No data was fetched for this question."
NO_MORE = "There are no more fetches for this question; answer with what you have, or report_gap."
NEAR_LIMIT = (
    "This question is close to its time or spend limit, so no more fetching; answer with what you have, "
    "or report_gap for what is missing."
)
SOFT_LIMIT = 2 / 3  # share of the hard time and spend limits past which fetch_more is refused
CACHED_RESULT_MESSAGES = 2  # cache markers on fetch_more results (system + 2 = 3 of 4 breakpoints)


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
    context: str = ""
    spend: Spend = field(default_factory=Spend)
    evidence: dict[str, Evidence] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=dict)
    tools_called: list[str] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)
    body_chars: int | None = None
    gaps: list[dict[str, Any]] = field(default_factory=list)
    bounces: int = 0
    rounds: int = 0
    fetches: int = 0
    trail: list[list[str]] = field(default_factory=list)
    cache_marks: int = 0
    fetched: dict[str, str] = field(default_factory=dict)
    depth: str = "full"
    sign_commands: list[dict[str, Any]] = field(default_factory=list)
    sign_done: bool = False
    explainer: str = ""
    timings: dict[str, float] = field(default_factory=lambda: {"plan": 0.0, "fetch": 0.0, "explain": 0.0})

    def next_key(self, name: str) -> str:
        self.counters[name] = self.counters.get(name, 0) + 1
        return f"{name}#{self.counters[name]}"


@dataclass
class _Call:
    entry: Entry
    params: dict[str, Any]


class Agent:
    def __init__(
        self,
        planner: ClaudeClient,
        claude: ClaudeClient,
        core: CoreClient,
        v2: V2Client,
        entries: Sequence[Entry],
        settings: BotSettings,
        question_log: QuestionLog,
        clock: Callable[[], datetime] = datetime.now,
        *,
        fast: ClaudeClient | None = None,
        sign: SignClient | None = None,
    ) -> None:
        self._sign = sign
        self._planner = planner
        self._claude = claude
        self._fast = fast
        self._core = core
        self._v2 = v2
        self._entries = {e.name: e for e in entries}
        self._settings = settings
        self._log = question_log
        self._clock = clock
        listed = list(entries)
        sign_catalog = sign.catalog if sign is not None else None
        self._plan_system = {sales: planner_system(listed, sales, sign_catalog) for sales in (False, True)}
        self._plan_schema = {sales: calls_schema(listed, sales, sign is not None) for sales in (False, True)}
        self._system = system_prompt()
        self._tools = [SUBMIT_ANSWER_TOOL, REPORT_GAP_TOOL, FETCH_MORE_TOOL]
        self._offered = {
            sales: set(self._plan_schema[sales]["properties"]["calls"]["items"]["properties"]["tool"]["enum"])
            for sales in (False, True)
        }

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
            worked_out_rows=None,
            seconds=time.monotonic() - turn.started,
            spend=turn.spend.as_dict(),
            timings=turn.timings,
            explainer=turn.explainer or self._claude.model,
            body_chars=turn.body_chars,
            fetches=turn.fetches,
            trail=turn.trail,
        )
        logger.info(
            "Answered (%s) in %.1fs, %s Claude calls, ~$%.4f",
            result.outcome,
            time.monotonic() - turn.started,
            turn.spend.calls,
            turn.spend.dollars,
        )
        return result

    # --- the three steps ----------------------------------------------------

    def _run(self, turn: _Turn, history: Sequence[tuple[str, str]]) -> AgentResult:
        context = turn.context = user_turn(turn.question, turn.audience, self._clock(), history)
        planned, turn.depth = self._plan(turn, context)
        notes = self._fetch(turn, planned)
        notes += self._apply_sign(turn)
        data = "\n\n".join(notes) if notes else NO_DATA_FETCHED
        messages: list[Any] = [
            {
                "role": "user",
                "content": f"{context}\n\nData fetched for this question (already filtered for this asker):\n\n{data}",
            }
        ]
        system = self._system
        tools = self._tools

        while True:
            if turn.rounds >= self._settings.claude_max_rounds:
                raise _Stop(TOO_LONG)
            if self._over_limit(turn, 1.0):
                raise _Stop(TOO_LONG)
            turn.rounds += 1
            explainer = self._explainer(turn)
            turn.explainer = explainer.model
            began = time.monotonic()
            response = explainer.create(system=system, tools=tools, messages=messages)
            turn.timings["explain"] += time.monotonic() - began
            turn.spend.add(explainer.model, getattr(response, "usage", None))
            messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "refusal":
                raise _Stop(REFUSED)
            if response.stop_reason == "max_tokens":
                raise _Stop(TOO_LONG)
            if response.stop_reason == "pause_turn":
                continue

            uses = [b for b in response.content if b.type == "tool_use"]
            if not uses:
                text = "\n".join(b.text for b in response.content if b.type == "text").strip()
                return self._finish_prose(turn, text)

            results: list[dict[str, Any]] = []
            final: AgentResult | None = None
            fetches_before = turn.fetches
            for block in uses:
                if block.name == "submit_answer":
                    outcome = self._submit(turn, block)
                    if isinstance(outcome, AgentResult):
                        final = outcome
                    else:
                        results.append(outcome)
                elif block.name == "report_gap":
                    turn.gaps.append({k: str(v) for k, v in dict(block.input or {}).items()})
                    results.append(_tool_result(block.id, "logged"))
                elif block.name == "fetch_more":
                    results.append(self._fetch_more(turn, block))
                else:
                    results.append(_tool_result(block.id, f"tool {block.name!r} is not offered", error=True))
            if final is not None:
                return final
            if turn.fetches > fetches_before and turn.cache_marks < CACHED_RESULT_MESSAGES:
                # New evidence arrived: cache the conversation up to here so later rounds read it at the
                # cached rate. Only this newly appended message is marked; earlier ones never change.
                results[-1] = {**results[-1], "cache_control": {"type": "ephemeral"}}
                turn.cache_marks += 1
            messages.append({"role": "user", "content": results})

    def _explainer(self, turn: _Turn) -> ClaudeClient:
        """The fast model answers a question the planner marked simple, and only its first
        round: a bounced number, an extra fetch or a bad answer goes to the careful model.
        The fast model runs without thinking, so the conversation it hands over has no
        thinking blocks tied to another model."""
        if self._fast is not None and turn.depth == "simple" and turn.rounds == 1:
            return self._fast
        return self._claude

    def _plan(self, turn: _Turn, context: str) -> tuple[list[Any], str]:
        """The calls to make, and "simple" or "full" (anything unreadable is "full")."""
        began = time.monotonic()
        response = self._planner.create(
            system=self._plan_system[turn.audience.sales],
            messages=[{"role": "user", "content": context}],
            output_format=self._plan_schema[turn.audience.sales],
        )
        turn.timings["plan"] += time.monotonic() - began
        turn.spend.add(self._planner.model, getattr(response, "usage", None))
        if response.stop_reason == "refusal":
            return [], "full"
        text = "".join(b.text for b in response.content if b.type == "text")
        try:
            reply = json.loads(text)
            calls = reply.get("calls")
        except (ValueError, AttributeError):
            logger.warning("Planner reply was not JSON; answering without data")
            return [], "full"
        depth = "simple" if reply.get("depth") == "simple" else "full"
        wanted = reply.get("sign")
        if self._sign is not None and not turn.sign_done and not turn.sign_commands and isinstance(wanted, list):
            turn.sign_commands = [c for c in wanted if isinstance(c, dict)][:MAX_SIGN_COMMANDS]
        return (list(calls)[:MAX_CALLS] if isinstance(calls, list) else []), depth

    def _over_limit(self, turn: _Turn, share: float) -> bool:
        """Past `share` of the question's time or spend limit."""
        elapsed = time.monotonic() - turn.started
        return (
            elapsed > self._settings.claude_deadline_seconds * share
            or turn.spend.dollars >= self._settings.question_max_dollars * share
        )

    def _fetch_more(self, turn: _Turn, block: Any) -> dict[str, Any]:
        if turn.fetches >= self._settings.claude_max_fetches:
            return _tool_result(block.id, NO_MORE, error=True)
        if self._over_limit(turn, SOFT_LIMIT):
            return _tool_result(block.id, NEAR_LIMIT, error=True)
        turn.fetches += 1
        need = str(dict(block.input or {}).get("need", "")).strip()
        planned, _ = self._plan(turn, more_turn(turn.context, turn.calls, need))
        notes = self._fetch(turn, planned)
        return _tool_result(block.id, "\n\n".join(notes) if notes else NO_DATA_FETCHED)

    # --- fetching -------------------------------------------------------------

    def _fetch(self, turn: _Turn, planned: list[Any]) -> list[str]:
        """Run planned calls (offered, valid ones in parallel); one note per call, in order.
        A call already fetched for this question is not sent again."""
        began = time.monotonic()
        unique: dict[str, Any] = {}
        for raw in planned:  # the same call twice in one plan runs once
            unique.setdefault(json.dumps(raw, sort_keys=True, default=str), raw)
        prepared: list[_Call | str] = [self._prepare(turn, raw) for raw in unique.values()]
        runnable = [c for c in prepared if isinstance(c, _Call)]
        if runnable:
            turn.trail.append([c.entry.name for c in runnable])
        with ThreadPoolExecutor(max_workers=max(1, len(runnable))) as pool:
            responses = list(pool.map(self._get, runnable))
        turn.timings["fetch"] += time.monotonic() - began
        by_call = dict(zip(map(id, runnable), responses, strict=True))
        notes: list[str] = []
        for item in prepared:
            if isinstance(item, str):
                notes.append(item)
            else:
                response, seconds = by_call[id(item)]
                notes.append(self._record(turn, item, response, seconds))
        return notes

    def _apply_sign(self, turn: _Turn) -> list[str]:
        """Run the planner's sign commands, once per question; anyone may ask.
        The outcome becomes evidence `sign#1` so the explainer reports it truthfully."""
        if self._sign is None or turn.sign_done or not turn.sign_commands:
            return []
        turn.sign_done = True
        began = time.monotonic()
        result = self._sign.apply(turn.sign_commands)
        turn.timings["fetch"] += time.monotonic() - began
        turn.tools_called.append("sign")
        key = turn.next_key("sign")
        turn.calls.append({"tool": "sign", "params": result.commands, "status": 200 if result.ok else 0, "rows": 0})
        turn.evidence[key] = Evidence(
            key=key,
            tool="sign",
            source="computed",
            params={},
            data={"ok": result.ok, "result": result.summary},
            as_of=self._clock().isoformat(timespec="seconds"),
            rows=1,
        )
        return [f"[{key}] sign: {result.summary}"]

    def _prepare(self, turn: _Turn, raw: Any) -> _Call | str:
        name = str(raw.get("tool", "")) if isinstance(raw, dict) else ""
        if name not in self._offered[turn.audience.sales] or name not in self._entries:
            return f"[error] {name or '?'}: tool is not offered to this asker"
        entry = self._entries[name]
        params, problem = _convert(entry, raw.get("params"))
        if problem is None:
            problem = _validate(entry, params) or _access(entry, params, turn.audience)
        if problem:
            return f"[error] {name}: {problem}"
        key = turn.fetched.get(_signature(entry, params))
        if key:
            return f"[already fetched] {name} {json.dumps(params, default=str)}: the result is [{key}] above"
        return _Call(entry=entry, params=params)

    def _get(self, call: _Call) -> tuple[DataResponse, float]:
        params = dict(call.params)
        path_values = {p.name: params.pop(p.name) for p in call.entry.params if p.in_path}
        client: CoreClient | V2Client = self._core if call.entry.source == "core" else self._v2
        started = time.monotonic()
        response = client.get(fill_path(call.entry.path, path_values), params)
        return response, time.monotonic() - started

    def _record(self, turn: _Turn, call: _Call, response: DataResponse, seconds: float) -> str:
        entry = call.entry
        turn.tools_called.append(entry.name)
        shown_params = json.dumps(call.params, default=str)
        if response.status != 200 or response.error:
            logger.info("Tool %s %s -> %s %s %.2fs", entry.name, call.params, response.status, response.error, seconds)
            turn.calls.append({"tool": entry.name, "params": call.params, "status": response.status, "rows": 0})
            body: dict[str, Any] = {"error": response.error or "failed", "status": response.status}
            if isinstance(response.body, dict):
                for key in ("title", "detail", "allowed", "errors"):
                    if key in response.body:
                        body[key] = response.body[key]
            return f"[error] {entry.name} {shown_params}: {json.dumps(body, default=str)}"

        gated = apply_gate(entry, response.body, turn.audience)
        rows = _row_count(entry, gated)
        key = turn.next_key(entry.name)
        as_of = _as_of(entry, gated, response.fetched_at)
        turn.evidence[key] = Evidence(
            key=key, tool=entry.name, source=entry.source, params=dict(call.params), data=gated, as_of=as_of, rows=rows
        )
        turn.fetched[_signature(entry, call.params)] = key
        logger.info("Tool %s %s -> 200 rows=%s %.2fs", entry.name, call.params, rows, seconds)
        turn.calls.append({"tool": entry.name, "params": call.params, "status": 200, "rows": rows, "key": key})
        return f"[{key}] {entry.name} {shown_params}, as of {as_of}, {rows} rows:\n{_shrink(entry, gated)}"

    # --- finishing ----------------------------------------------------------

    def _submit(self, turn: _Turn, block: Any) -> AgentResult | dict[str, Any]:
        spec = parse_answer_spec(dict(block.input or {}), turn.evidence)
        if spec is None:
            return _tool_result(block.id, "the answer needs a headline", error=True)
        missing = ungrounded_numbers(spec, turn.evidence, turn.question)
        if missing and turn.bounces < MAX_BOUNCES:
            turn.bounces += 1
            note = (
                f"These numbers are not in any fetched result: {', '.join(missing)}. "
                "Name the evidence field instead, or leave them out."
            )
            return _tool_result(block.id, note, error=True)
        return self._render(turn, spec, ungrounded=bool(missing))

    def _finish_prose(self, turn: _Turn, text: str) -> AgentResult:
        spec = AnswerSpec(layout="prose", headline="", body=text or "I don't have an answer for that.")
        missing = ungrounded_numbers(spec, turn.evidence, turn.question)
        return self._render(turn, spec, ungrounded=bool(missing))

    def _render(self, turn: _Turn, spec: AnswerSpec, ungrounded: bool) -> AgentResult:
        lines = footer_lines(spec, turn.evidence, turn.question, None, ungrounded, self._clock().date())
        text, blocks = render(spec, turn.evidence, lines, native_tables=self._settings.slack_native_tables)
        turn.body_chars = len(spec.body) + sum(len(section.body) for section in spec.sections)
        if turn.gaps:
            outcome: Outcome = "no_endpoint"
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
            "model": turn.explainer or self._claude.model,
            "planner": self._planner.model,
            "depth": turn.depth,
            "effort": self._claude.effort,
            "outcome": outcome,
            "rounds": turn.rounds,
            "calls": turn.calls,
            "evidence_keys": list(turn.evidence),
            "worked_out_rows": None,
            "gaps": turn.gaps,
            "bounces": turn.bounces,
            "fetches": turn.fetches,
            "trail": turn.trail,
            "spend": turn.spend.as_dict(),
            "timings": {step: round(seconds, 2) for step, seconds in turn.timings.items()},
            "seconds": round(time.monotonic() - turn.started, 2),
        }


# --- helpers ------------------------------------------------------------------


def _signature(entry: Entry, params: dict[str, Any]) -> str:
    return f"{entry.name} {json.dumps(params, sort_keys=True, default=str)}"


def _tool_result(use_id: str, content: str, error: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {"type": "tool_result", "tool_use_id": use_id, "content": content}
    if error:
        result["is_error"] = True
    return result


def _convert(entry: Entry, raw_params: Any) -> tuple[dict[str, Any], str | None]:
    """[{"name", "value": str}] -> typed params. Blank values are dropped."""
    known = {p.name: p for p in entry.params}
    params: dict[str, Any] = {}
    for pair in raw_params if isinstance(raw_params, list) else []:
        if not isinstance(pair, dict):
            continue
        name, value = str(pair.get("name", "")), pair.get("value")
        if name not in known:
            return {}, f"unknown parameter {name!r}; allowed are {sorted(known)}"
        if value is None or str(value).strip() == "":
            continue
        text = str(value).strip()
        kind = known[name].type
        try:
            if kind == "integer":
                params[name] = int(text)
            elif kind == "number":
                params[name] = float(text)
            elif kind == "boolean":
                if text.lower() not in ("true", "false"):
                    raise ValueError(text)
                params[name] = text.lower() == "true"
            else:
                params[name] = text
        except ValueError:
            return {}, f"parameter {name!r} must be a {kind}"
    return params, None


def _validate(entry: Entry, tool_input: dict[str, Any]) -> str | None:
    known = {p.name: p for p in entry.params}
    extra = sorted(set(tool_input) - set(known))
    if extra:
        return f"unknown parameter(s) {extra}; allowed are {sorted(known)}"
    for p in entry.params:
        if p.required and tool_input.get(p.name) in (None, ""):
            return f"parameter {p.name!r} is required"
    for name, value in tool_input.items():
        if known[name].in_path and not str(value).strip("."):
            return f"parameter {name!r} must name a record"  # "." or ".." would step out of the route
        expected = _JSON_TYPES[known[name].type]
        if value is not None and (
            not isinstance(value, expected) or (known[name].type != "boolean" and isinstance(value, bool))
        ):
            return f"parameter {name!r} must be a {known[name].type}"
        allowed_values = known[name].enum
        if allowed_values and value not in allowed_values:
            return f"parameter {name!r} must be one of {list(allowed_values)}"
    return None


def _access(entry: Entry, params: dict[str, Any], audience: Audience) -> str | None:
    if audience.sales:
        return None
    for name, values in entry.sales_only:
        if str(params.get(name, "")) in values:
            return f"{name}={params[name]} needs sales access; leave it out or use another value"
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
    return fetched_at.astimezone().isoformat(timespec="seconds")  # server local time (Eastern)


def _shrink(entry: Entry, data: Any) -> str:
    """Gated data as JSON, cut to EVIDENCE_CHARS by halving the entry's row list."""
    text = json.dumps(data, ensure_ascii=False, default=str)
    if len(text) <= EVIDENCE_CHARS:
        return text
    if entry.rows and isinstance(data, dict) and "." not in entry.rows:
        rows = data.get(entry.rows)
        if isinstance(rows, list):
            kept = list(rows)
            while len(kept) > 1:
                kept = kept[: len(kept) // 2]
                shown = json.dumps({**data, entry.rows: kept}, ensure_ascii=False, default=str)
                if len(shown) <= EVIDENCE_CHARS:
                    return (
                        f"{shown}\n(showing the first {len(kept)} of {len(rows)} rows; narrow the filters for the rest)"
                    )
    return text[:EVIDENCE_CHARS] + "\n(cut short; narrow the filters for the rest)"
