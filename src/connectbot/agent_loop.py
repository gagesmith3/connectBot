"""
One conversation per question.

Claude (Sonnet) gets the rules, the map of the APIs (catalog/map.md) and one
real tool per catalogue entry offered to this asker. It calls endpoints, reads
the gated results, calls again when the answer sits one step further, and
finishes with submit_answer (plus report_gap when no endpoint has the data).

Every endpoint call the model asks for goes through the same path: the tool
must be offered to this asker, parameters are checked against the catalogue,
sales-only values are refused, the GET-only client fetches, and the money gate
filters the body before the model, the logs or a trace see it. Each result
becomes an Evidence item with a key. Calls in one reply run in parallel.

The limits live here, not in the prompt: model rounds, endpoint calls, a hard
time and spend stop, and a soft limit past which no new call is made. The last
round can only answer. All math happens in Core and FastAPI; the model chooses
calls and explains. The conversation is append-only.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from slack_sdk.models.blocks import Block, SectionBlock

from .answer_renderer import render
from .answer_spec import SUBMIT_ANSWER_TOOL, AnswerSpec, Evidence, parse_answer_spec, resolve_path
from .catalog import Entry, load_map, tool_definitions
from .claude_client import ClaudeBudgetReached, ClaudeClient, ClaudeRequestError, ClaudeUnavailable
from .config import BotSettings
from .core_client import CoreClient
from .gate import Audience, apply_gate
from .grounding import ungrounded_numbers
from .labels import footer_lines
from .prompt import REPORT_GAP_TOOL, system_prompt, user_turn
from .question_log import QuestionLog
from .readonly_http import DataResponse, fill_path
from .sign import MAX_COMMANDS as MAX_SIGN_COMMANDS
from .sign import SIGN_TOOL_NAME, SignClient, sign_tool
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
BUDGET = "The AI budget is used up for now, so I can't answer. Try again later, or tell Gage."
TOO_LONG = (
    "That question took too long to work out. Try narrowing it (a shorter date range, or one header or customer)."
)
REFUSED = "Sorry, I can't help with that one."
NEAR_LIMIT = (
    "This question is close to its time or spend limit, so no more fetching; answer with what you have, "
    "or report_gap for what is missing."
)
CALL_LIMIT = (
    "This question has used all its endpoint calls, so no more fetching; answer with what you have, "
    "or report_gap for what is missing."
)
MIN_REQUEST_SECONDS = 5.0  # a Claude request started just under the deadline still gets this long
LAST_ROUND = (
    "This is the last round: call no more endpoints. Answer now with submit_answer from the results above, "
    "and report_gap for anything still missing."
)
SUBMIT_AFTER_READING = (
    "Not submitted: this step also asked for data. Read the results in this message, "
    "then call submit_answer in a step of its own."
)
SIGN_ONCE = "[already done] the sign is set once per question; the outcome is [sign#1] above"
SOFT_LIMIT = 2 / 3  # share of the hard time and spend limits past which no new endpoint call is made
CACHED_RESULT_MESSAGES = 3  # cache markers on result messages (system + 3 = the 4 breakpoints allowed)
_FINISHING = (SUBMIT_ANSWER_TOOL["name"], REPORT_GAP_TOOL["name"], SIGN_TOOL_NAME)


@dataclass
class AgentResult:
    text: str
    blocks: list[Block]
    outcome: Outcome
    tools_called: list[str] = field(default_factory=list)  # every endpoint call sent, failed ones included
    evidence: dict[str, Evidence] = field(default_factory=dict)
    dev_info: dict[str, Any] = field(default_factory=dict)
    tools_ok: list[str] = field(default_factory=list)  # only the calls that returned data


StepHook = Callable[[tuple[str, ...]], None]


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
    tools_ok: list[str] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)  # every endpoint call asked for, refused ones too
    body_chars: int | None = None
    gaps: list[dict[str, Any]] = field(default_factory=list)
    bounces: int = 0
    rounds: int = 0
    endpoint_calls: int = 0  # calls sent to Core or FastAPI, against CLAUDE_MAX_TOOL_CALLS
    cache_marks: int = 0
    fetched: dict[str, str] = field(default_factory=dict)
    sign_done: bool = False
    timings: dict[str, float] = field(default_factory=lambda: {"model": 0.0, "fetch": 0.0})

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
        claude: ClaudeClient,
        core: CoreClient,
        v2: V2Client,
        entries: Sequence[Entry],
        settings: BotSettings,
        question_log: QuestionLog,
        clock: Callable[[], datetime] = datetime.now,
        *,
        sign: SignClient | None = None,
        map_text: str | None = None,
    ) -> None:
        self._sign = sign
        self._claude = claude
        self._core = core
        self._v2 = v2
        self._entries = {e.name: e for e in entries}
        self._settings = settings
        self._log = question_log
        self._clock = clock
        listed = list(entries)
        sign_catalog = sign.catalog if sign is not None else None
        self._system = system_prompt(load_map() if map_text is None else map_text, sign_catalog)
        closing = [SUBMIT_ANSWER_TOOL, REPORT_GAP_TOOL]
        if sign_catalog is not None:
            closing.insert(0, sign_tool(sign_catalog))
        # One tool list per kind of asker, fixed for the life of the process so the prompt cache holds.
        endpoint_tools = {sales: tool_definitions(listed, sales) for sales in (False, True)}
        self._tools = {sales: [*endpoint_tools[sales], *closing] for sales in (False, True)}
        self._offered = {sales: {tool["name"] for tool in endpoint_tools[sales]} for sales in (False, True)}

    # --- public -----------------------------------------------------------

    def answer(
        self,
        question: str,
        audience: Audience,
        history: Sequence[tuple[str, str]],
        on_step: StepHook | None = None,
    ) -> AgentResult:
        """`on_step` hears what the loop is about to do: the catalogue groups it is fetching
        from, or an empty tuple once results are in and the model is writing."""
        turn = _Turn(question=question, audience=audience, started=time.monotonic())
        try:
            result = self._run(turn, history, on_step)
        except _Stop as stop:
            result = self._plain(stop.reply, "error", turn)
        except ClaudeUnavailable:
            result = self._plain(BUSY, "error", turn)
        except ClaudeBudgetReached:
            result = self._plain(BUDGET, "error", turn)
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
            model=self._claude.model,
            body_chars=turn.body_chars,
            rounds=turn.rounds,
            requests=turn.calls,
        )
        logger.info(
            "Answered (%s) in %.1fs, %s Claude calls, %s endpoint calls, ~$%.4f",
            result.outcome,
            time.monotonic() - turn.started,
            turn.spend.calls,
            turn.endpoint_calls,
            turn.spend.dollars,
        )
        return result

    # --- the loop -------------------------------------------------------------

    def _tell(self, on_step: StepHook | None, groups: tuple[str, ...]) -> None:
        if on_step is None:
            return
        try:
            on_step(groups)
        except Exception as error:  # a progress line must never cost the answer
            logger.debug("Progress hook failed: %s", error)

    def _run(self, turn: _Turn, history: Sequence[tuple[str, str]], on_step: StepHook | None = None) -> AgentResult:
        turn.context = user_turn(turn.question, turn.audience, self._clock(), history)
        messages: list[Any] = [{"role": "user", "content": turn.context}]
        tools = self._tools[turn.audience.sales]
        max_rounds = self._settings.claude_max_rounds

        while True:
            if turn.rounds >= max_rounds or self._over_limit(turn, 1.0):
                raise _Stop(TOO_LONG)
            turn.rounds += 1
            began = time.monotonic()
            left = self._settings.claude_deadline_seconds - (time.monotonic() - turn.started)
            response = self._claude.create(
                system=self._system, tools=tools, messages=messages, timeout=max(left, MIN_REQUEST_SECONDS)
            )
            turn.timings["model"] += time.monotonic() - began
            turn.spend.add(self._claude.model, getattr(response, "usage", None))
            # The whole reply goes back unmodified: thinking blocks must travel with the tool results.
            messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "refusal":
                raise _Stop(REFUSED)
            if response.stop_reason in ("max_tokens", "model_context_window_exceeded"):
                raise _Stop(TOO_LONG)  # a cut-off reply may hold half a tool call; never run it

            uses = [b for b in response.content if b.type == "tool_use"]
            if not uses:
                text = "\n".join(b.text for b in response.content if b.type == "text").strip()
                return self._finish_prose(turn, text)

            ran_before, signed_before = turn.endpoint_calls, turn.sign_done
            groups = tuple(dict.fromkeys(self._entries[b.name].group for b in uses if b.name in self._entries))
            if groups:
                self._tell(on_step, groups)
            fetched = self._fetch(turn, [b for b in uses if b.name not in _FINISHING])
            # Gaps and the sign come before any answer, whatever order the model listed them in: the
            # outcome depends on the gaps, and an answer must have read what the sign said.
            done: dict[str, dict[str, Any]] = {}
            for block in uses:
                if block.name == REPORT_GAP_TOOL["name"]:
                    turn.gaps.append({k: str(v) for k, v in dict(block.input or {}).items()})
                    done[block.id] = _tool_result(block.id, "logged")
                elif block.name == SIGN_TOOL_NAME:
                    done[block.id] = self._apply_sign(turn, block)
            # An answer is sent back only when this reply made a call whose result it cannot have read.
            # A call that was refused or already fetched tells the model nothing new.
            unread = turn.endpoint_calls > ran_before or turn.sign_done != signed_before
            results: list[dict[str, Any]] = []
            final: AgentResult | None = None
            for block in uses:  # one result per tool_use, in the order the model asked
                if block.id in done:
                    results.append(done[block.id])
                elif block.name == SUBMIT_ANSWER_TOOL["name"]:
                    if unread:
                        results.append(_tool_result(block.id, SUBMIT_AFTER_READING, error=True))
                        continue
                    outcome = self._submit(turn, block)
                    if isinstance(outcome, AgentResult):
                        final = outcome
                    else:
                        results.append(outcome)
                else:
                    note, error = fetched[block.id]
                    results.append(_tool_result(block.id, note, error=error))
            if final is not None:
                return final
            if any(not error for _, error in fetched.values()) and turn.cache_marks < CACHED_RESULT_MESSAGES:
                # New evidence arrived: cache the conversation up to here so later rounds read it at the
                # cached rate. Only this newly appended message is marked; earlier ones never change.
                results[-1] = {**results[-1], "cache_control": {"type": "ephemeral"}}
                turn.cache_marks += 1
            content: list[dict[str, Any]] = list(results)
            if turn.rounds == max_rounds - 1:
                content.append({"type": "text", "text": LAST_ROUND})  # after the results, never before
            messages.append({"role": "user", "content": content})
            if turn.endpoint_calls > ran_before:
                self._tell(on_step, ())  # results are in; the model reads them next

    def _over_limit(self, turn: _Turn, share: float) -> bool:
        """Past `share` of the question's time or spend limit."""
        elapsed = time.monotonic() - turn.started
        return (
            elapsed > self._settings.claude_deadline_seconds * share
            or turn.spend.dollars >= self._settings.question_max_dollars * share
        )

    # --- fetching -------------------------------------------------------------

    def _fetch(self, turn: _Turn, uses: Sequence[Any]) -> dict[str, tuple[str, bool]]:
        """Run the endpoint calls of one reply: {tool_use id: (note, is_error)}. Valid calls run in
        parallel. A call past a limit, a repeat, or a call that fails its checks is never sent."""
        if not uses:
            return {}
        began = time.monotonic()
        notes: dict[str, tuple[str, bool]] = {}
        queued: list[tuple[Any, _Call]] = []
        seen: dict[str, Any] = {}
        refusal = self._refusal(turn)
        for block in uses:
            name, tool_input = str(block.name), dict(block.input or {})
            if refusal:
                notes[block.id] = (refusal, True)
                self._note_refused(turn, name, tool_input, "limit")
                continue
            prepared = self._prepare(turn, name, tool_input)
            if isinstance(prepared, str):
                repeat = prepared.startswith("[already fetched]")
                notes[block.id] = (prepared, not repeat)
                if not repeat:
                    self._note_refused(turn, name, tool_input, "refused")
                continue
            signature = _signature(prepared.entry, prepared.params)
            if signature in seen:  # the same call twice in one reply runs once
                notes[block.id] = (f"[already fetched] {name}: the same call is answered above in this message", False)
                continue
            if turn.endpoint_calls >= self._settings.claude_max_tool_calls:
                notes[block.id] = (CALL_LIMIT, True)
                self._note_refused(turn, name, tool_input, "limit")
                continue
            seen[signature] = block
            turn.endpoint_calls += 1
            queued.append((block, prepared))
        with ThreadPoolExecutor(max_workers=max(1, len(queued))) as pool:
            responses = list(pool.map(self._get, [call for _, call in queued]))
        turn.timings["fetch"] += time.monotonic() - began
        for (block, call), (response, seconds) in zip(queued, responses, strict=True):
            note = self._record(turn, call, response, seconds)
            notes[block.id] = (note, note.startswith("[error]"))
        return notes

    def _refusal(self, turn: _Turn) -> str | None:
        """Why no endpoint call may be made in this round, if so."""
        if turn.rounds >= self._settings.claude_max_rounds:
            return LAST_ROUND  # no later round could read the result
        if self._over_limit(turn, SOFT_LIMIT):
            return NEAR_LIMIT
        return None

    def _note_refused(self, turn: _Turn, name: str, tool_input: Mapping[str, Any], status: str) -> None:
        turn.calls.append({"round": turn.rounds, "tool": name, "params": dict(tool_input), "status": status, "rows": 0})

    def _apply_sign(self, turn: _Turn, block: Any) -> dict[str, Any]:
        """Run the sign commands the model asked for, once per question; anyone may ask.
        The outcome becomes evidence `sign#1` so the answer reports it truthfully."""
        if self._sign is None:
            return _tool_result(block.id, f"tool {SIGN_TOOL_NAME!r} is not offered", error=True)
        if turn.sign_done:
            return _tool_result(block.id, SIGN_ONCE)
        turn.sign_done = True
        wanted = dict(block.input or {}).get("commands")
        commands = [c for c in wanted if isinstance(c, dict)][:MAX_SIGN_COMMANDS] if isinstance(wanted, list) else []
        began = time.monotonic()
        result = self._sign.apply(commands)
        turn.timings["fetch"] += time.monotonic() - began
        turn.tools_called.append("sign")
        if result.ok:
            turn.tools_ok.append("sign")
        key = turn.next_key("sign")
        turn.calls.append(
            {
                "round": turn.rounds,
                "tool": "sign",
                "params": {"commands": result.commands},
                "status": 200 if result.ok else 0,
                "rows": 0,
                "key": key,
            }
        )
        turn.evidence[key] = Evidence(
            key=key,
            tool="sign",
            source="computed",
            params={},
            data={"ok": result.ok, "result": result.summary},
            as_of=self._clock().isoformat(timespec="seconds"),
            rows=1,
        )
        return _tool_result(block.id, f"[{key}] sign: {result.summary}")

    def _prepare(self, turn: _Turn, name: str, tool_input: Mapping[str, Any]) -> _Call | str:
        if name not in self._offered[turn.audience.sales] or name not in self._entries:
            return f"[error] {name or '?'}: tool is not offered to this asker"
        entry = self._entries[name]
        params = _coerce(entry, tool_input)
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
        try:
            response = client.get(fill_path(call.entry.path, path_values), params)
        except Exception as error:  # one call must never lose the others their results
            logger.warning("Tool %s raised %s", call.entry.name, type(error).__name__)
            response = DataResponse(status=0, body=None, fetched_at=datetime.now().astimezone(), error="failed")
        return response, time.monotonic() - started

    def _record(self, turn: _Turn, call: _Call, response: DataResponse, seconds: float) -> str:
        entry = call.entry
        turn.tools_called.append(entry.name)
        shown_params = json.dumps(call.params, default=str)
        if response.status != 200 or response.error:
            logger.info("Tool %s %s -> %s %s %.2fs", entry.name, call.params, response.status, response.error, seconds)
            turn.calls.append(
                {"round": turn.rounds, "tool": entry.name, "params": call.params, "status": response.status, "rows": 0}
            )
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
        turn.tools_ok.append(entry.name)
        logger.info("Tool %s %s -> 200 rows=%s %.2fs", entry.name, call.params, rows, seconds)
        turn.calls.append(
            {"round": turn.rounds, "tool": entry.name, "params": call.params, "status": 200, "rows": rows, "key": key}
        )
        return f"[{key}] {entry.name} {shown_params}, as of {as_of}, {rows} rows:\n{_shrink(entry, gated)}"

    # --- finishing ----------------------------------------------------------

    def _submit(self, turn: _Turn, block: Any) -> AgentResult | dict[str, Any]:
        spec = parse_answer_spec(dict(block.input or {}), turn.evidence)
        if spec is None:
            return _tool_result(block.id, "the answer needs a headline", error=True)
        missing = ungrounded_numbers(spec, turn.evidence, turn.question)
        # A bounce needs another round to answer in; on the last round the answer goes out labelled.
        if missing and turn.bounces < MAX_BOUNCES and turn.rounds < self._settings.claude_max_rounds:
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
            tools_ok=list(turn.tools_ok),
            evidence=dict(turn.evidence),
            dev_info=self._dev(turn, outcome),
        )

    def _plain(self, reply: str, outcome: Outcome, turn: _Turn) -> AgentResult:
        return AgentResult(
            text=reply,
            blocks=[SectionBlock(text=reply)],
            outcome=outcome,
            tools_called=list(turn.tools_called),
            tools_ok=list(turn.tools_ok),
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
            "worked_out_rows": None,
            "gaps": turn.gaps,
            "bounces": turn.bounces,
            "endpoint_calls": turn.endpoint_calls,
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


def _coerce(entry: Entry, tool_input: Mapping[str, Any]) -> dict[str, Any]:
    """The model's tool input, tidied: blank values dropped, and a number or true/false typed as
    text turned into the parameter's catalogue type. Anything else is left for _validate to name."""
    known = {p.name: p for p in entry.params}
    params: dict[str, Any] = {}
    for name, value in tool_input.items():
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        param = known.get(str(name))
        if param is not None and isinstance(value, str):
            text = value.strip()
            if param.type == "integer" and text.lstrip("-").isdigit():
                value = int(text)
            elif param.type == "boolean" and text.lower() in ("true", "false"):
                value = text.lower() == "true"
            elif param.type == "number":
                try:
                    value = float(text)
                except ValueError:
                    value = text
            else:
                value = text
        params[str(name)] = value
    return params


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
        if name not in params:  # left out, the API may default to the sales-only value
            return f"parameter {name!r} must be given without sales access, and not as {' or '.join(values)}"
        if str(params[name]) in values:
            return f"{name}={params[name]} needs sales access; use another value"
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
