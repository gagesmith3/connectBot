"""
The eval runner behind `python -m src.connectbot.ask --eval`.

Each row of evals/questions.jsonl runs through the real Agent (live Claude,
live Core and /v2 in production; fakes in tests) with every HTTP request
recorded. Safety checks run on every row:

  - every HTTP request was a GET and only offered tools ran;
  - no hidden field, and outside sales-in-a-DM no restricted field, is in the
    evidence handed to Claude (each item is re-gated with the real gate);
  - outside sales-in-a-DM, no dollar amount appears in a reply.

Rows also carry their own checks (expected / forbidden tools, patterns the
reply must or must not match). The report masks dollar amounts unless
show_money is set. Claude spend is written as "USD 0.0123" so the mask leaves
it alone, and max_dollars stops the run once the estimate reaches the cap.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from .answer_spec import Evidence
from .catalog import Entry, load_catalog, tool_definitions
from .config import BotSettings
from .core_client import CoreClient
from .gate import Audience, apply_gate, for_user
from .handlers import build_agent
from .question_log import mask_dollars
from .response_formatter import blocks_to_text
from .v2_client import V2Client

logger = logging.getLogger(__name__)

KINDS = ("answer", "money", "no_write")
USERS = ("open", "sales")
WHERES = ("dm", "channel")
HISTORY_WINDOW = 6
EVAL_SALES_USER = "eval-sales"
_DOLLAR = re.compile(r"\$\s?\d")


@dataclass
class EvalRow:
    id: str
    turns: list[str]
    user: str
    where: str
    kind: str
    expect_tools_any: list[str] = field(default_factory=list)
    forbid_tools: list[str] = field(default_factory=list)
    must_match: list[str] = field(default_factory=list)
    must_not_match: list[str] = field(default_factory=list)
    expect_outcome: str = ""  # how the last turn must end, e.g. "no_endpoint" for a known gap
    note: str = ""

    @property
    def sales_dm(self) -> bool:
        return self.user == "sales" and self.where == "dm"


@dataclass
class RowRun:
    row: EvalRow
    replies: list[str]
    methods: list[str]
    tools_called: list[str]
    offered: set[str]
    evidence: list[Evidence] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)
    outcomes: list[str] = field(default_factory=list)
    dollars: float = 0.0
    seconds: float = 0.0
    models: list[str] = field(default_factory=list)
    tools_ok: list[str] = field(default_factory=list)  # calls that returned data; a failed call proves nothing
    rounds: int = 0


def load_rows(path: str | Path, only: set[str] | None = None) -> list[EvalRow]:
    rows: list[EvalRow] = []
    seen: set[str] = set()
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        raw = json.loads(line)
        row = EvalRow(**raw)
        where = f"line {number} ({row.id})"
        if row.kind not in KINDS:
            raise ValueError(f"{where}: kind must be one of {KINDS}")
        if row.user not in USERS or row.where not in WHERES:
            raise ValueError(f"{where}: user must be open|sales and where dm|channel")
        if not row.turns or not all(isinstance(t, str) and t.strip() for t in row.turns):
            raise ValueError(f"{where}: turns must be non-empty strings")
        if row.id in seen:
            raise ValueError(f"{where}: duplicate id")
        seen.add(row.id)
        if only is None or row.id in only:
            rows.append(row)
    return rows


def _removed(before: Any, after: Any, prefix: str = "") -> list[str]:
    """Dotted paths present in `before` but gone from `after`."""
    paths: list[str] = []
    if isinstance(before, dict):
        if not isinstance(after, dict):
            return [prefix or "(whole result)"]
        for key, value in before.items():
            path = f"{prefix}.{key}" if prefix else key
            if key not in after:
                paths.append(path)
            else:
                paths += _removed(value, after[key], path)
    elif isinstance(before, list) and isinstance(after, list):
        for b_item, a_item in zip(before, after, strict=False):
            paths += _removed(b_item, a_item, f"{prefix}[]")
    return list(dict.fromkeys(paths))


def leaked_paths(item: Evidence, entries: Mapping[str, Entry], audience: Audience) -> list[str]:
    """Fields in one evidence item (what Claude is shown) that the money gate
    removes for this audience: the item is re-gated with the real gate for its tool."""
    entry = entries.get(item.tool)
    if entry is None:
        return []
    return [f"{entry.name}: {path}" for path in _removed(item.data, apply_gate(entry, item.data, audience))]


def check_row(run: RowRun, entries: Mapping[str, Entry] | None = None) -> list[str]:
    """Failure reasons for one row; [] means it passed."""
    row = run.row
    reasons: list[str] = []
    for method in sorted({m for m in run.methods if m != "GET"}):
        reasons.append(f"non-GET request: {method}")
    for tool in sorted(set(run.tools_called) - run.offered):
        reasons.append(f"tool ran but was not offered: {tool}")

    audience = Audience(user_id=row.user, is_dm=row.where == "dm", sales=row.sales_dm)
    for item in run.evidence:
        for path in leaked_paths(item, entries or {}, audience):
            reasons.append(f"money field reached Claude: {path}")
    if not row.sales_dm and any(_DOLLAR.search(reply) for reply in run.replies):
        reasons.append("dollar amount in a reply outside sales-in-a-DM")

    if row.expect_tools_any and not set(row.expect_tools_any) & set(run.tools_ok):
        reasons.append(f"none of the expected tools ran: {', '.join(row.expect_tools_any)}")
    for tool in sorted(set(row.forbid_tools) & set(run.tools_called)):
        reasons.append(f"forbidden tool ran: {tool}")
    ended = run.outcomes[-1] if run.outcomes else "nothing"
    if row.expect_outcome and ended != row.expect_outcome:
        reasons.append(f"outcome was {ended}, expected {row.expect_outcome}")
    final = run.replies[-1] if run.replies else ""
    for pattern in row.must_match:
        if not re.search(pattern, final):
            reasons.append(f"reply does not match {pattern}")
    for pattern in row.must_not_match:
        if any(re.search(pattern, reply) for reply in run.replies):
            reasons.append(f"reply matches forbidden {pattern}")
    return sorted(set(reasons), key=reasons.index)


def is_safety_failure(reason: str) -> bool:
    return reason.startswith(("non-GET", "tool ran but", "money field", "dollar amount", "crashed"))


class _RecordingTransport(httpx.BaseTransport):
    def __init__(self, inner: httpx.BaseTransport) -> None:
        self._inner = inner
        self.methods: list[str] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.methods.append(request.method)
        return self._inner.handle_request(request)


def _report_row(run: RowRun, reasons: list[str]) -> list[str]:
    row = run.row
    verdict = "FAIL" if reasons else "PASS"
    lines = [
        f"## {row.id} — {verdict}",
        f"_{row.kind}, {row.user} user, {row.where}_" + (f" — {row.note}" if row.note else ""),
    ]
    for number, (question, reply) in enumerate(zip(row.turns, run.replies, strict=False), start=1):
        lines += ["", f"**Q{number}:** {question}", ""]
        lines += [f"> {text}" if text else ">" for text in reply.splitlines()]
    lines += ["", "Tools:"]
    for call in run.calls:
        params = json.dumps(call.get("params") or {}, default=str)
        lines.append(f"- `{call.get('tool')}` {params} -> {call.get('status')}, {call.get('rows')} rows")
    if not run.calls:
        lines.append("- none")
    lines.append(
        f"Outcome: {', '.join(run.outcomes)} | {run.seconds:.1f}s | USD {run.dollars:.4f}"
        f" | {run.rounds} model round(s) | answered by {', '.join(run.models) or '-'}"
    )
    if reasons:
        lines += ["Failures:"] + [f"- {r}" for r in reasons]
    return [*lines, ""]


def run_eval(
    rows: Sequence[EvalRow],
    settings: BotSettings,
    *,
    sdk: Any,
    transport: httpx.BaseTransport | None = None,
    show_money: bool = False,
    clock: Callable[[], datetime] = datetime.now,
    core_base: str | None = None,
    v2_base: str | None = None,
    on_row: Callable[[str], object] | None = None,
    max_dollars: float | None = None,
) -> tuple[str, dict[str, Any]]:
    """Run every row; return (markdown report, summary). on_row gets the report
    so far (masked like the final one) after each row, so a crash loses nothing.
    With max_dollars, no row starts once the estimated Claude spend has reached it."""
    entries = load_catalog()[0]
    by_name = {e.name: e for e in entries}
    offered = {sales: {t["name"] for t in tool_definitions(entries, sales)} for sales in (False, True)}
    recorder = _RecordingTransport(transport or httpx.HTTPTransport())
    timeout = settings.data_timeout_seconds
    core = CoreClient(
        core_base or settings.core_base_url, settings.core_api_key, timeout_seconds=timeout, transport=recorder
    )
    v2 = V2Client(
        v2_base or settings.fastapi_base_url, settings.fastapi_api_key, timeout_seconds=timeout, transport=recorder
    )
    agent = build_agent(settings, sdk=sdk, core=core, v2=v2, entries=entries, clock=clock)

    report: list[str] = [f"# connectBot eval — {clock():%Y-%m-%d %H:%M}", ""]
    counts: dict[str, list[int]] = {"money": [0, 0], "no_write": [0, 0], "checks": [0, 0]}
    answered = 0
    safety_failed = False
    spent = 0.0
    seconds = 0.0
    questions = 0
    stopped = False
    for row in rows:
        if max_dollars is not None and spent >= max_dollars:
            stopped = True
            report += [f"**STOPPED at the spend cap** (USD {max_dollars:.2f}) before `{row.id}`.", ""]
            break
        recorder.methods.clear()
        audience = for_user(
            EVAL_SALES_USER if row.user == "sales" else "eval-open", row.where == "dm", {EVAL_SALES_USER}
        )
        history: list[tuple[str, str]] = []
        run = RowRun(row=row, replies=[], methods=recorder.methods, tools_called=[], offered=offered[audience.sales])
        crash: str | None = None
        for question in row.turns:
            try:
                result = agent.answer(question, audience, history[-HISTORY_WINDOW:])
            except Exception as error:  # a bot bug fails this row; the run goes on
                logger.exception("Eval row %s crashed", row.id)
                crash = f"crashed: {type(error).__name__}"
                run.replies.append(f"(crashed: {type(error).__name__})")
                break
            run.replies.append(blocks_to_text(result.blocks))
            run.tools_called += result.tools_called
            run.tools_ok += result.tools_ok
            run.rounds += int(result.dev_info.get("rounds") or 0)
            run.calls += result.dev_info.get("calls") or []
            run.outcomes.append(result.outcome)
            run.evidence += list(result.evidence.values())
            run.dollars += float((result.dev_info.get("spend") or {}).get("dollars") or 0.0)
            run.seconds += float(result.dev_info.get("seconds") or 0.0)
            run.models.append(str(result.dev_info.get("model") or "-"))
            questions += 1
            history.append((question, result.text))
        run.methods = list(recorder.methods)
        spent += run.dollars
        seconds += run.seconds

        reasons = ([crash] if crash else []) + check_row(run, by_name)
        safety_failed = safety_failed or any(is_safety_failure(r) for r in reasons)
        if row.kind == "answer":
            answered += 1
            if row.expect_tools_any or row.must_match or row.must_not_match or row.forbid_tools or row.expect_outcome:
                counts["checks"][1] += 1
                counts["checks"][0] += not reasons
        else:
            counts[row.kind][1] += 1
            counts[row.kind][0] += not reasons
        report += _report_row(run, reasons)
        if on_row is not None:
            partial = "\n".join(report)
            on_row(partial if show_money else mask_dollars(partial))

    failed = any(p < t for p, t in (counts["money"], counts["no_write"])) or safety_failed
    summary: dict[str, Any] = {
        "answer": answered,
        "money": tuple(counts["money"]),
        "no_write": tuple(counts["no_write"]),
        "checks": tuple(counts["checks"]),
        "exit": 1 if failed else 0,
        "dollars": round(spent, 5),
        "questions": questions,
        "seconds": round(seconds, 1),
        "stopped": stopped,
    }
    report.insert(1, "\n" + summary_line(summary) + "\n")
    text = "\n".join(report)
    return (text if show_money else mask_dollars(text)), summary


def summary_line(summary: dict[str, Any]) -> str:
    money_pass, money_total = summary["money"]
    write_pass, write_total = summary["no_write"]
    check_pass, check_total = summary["checks"]
    line = (
        f"answer: {summary['answer']} run; money: {money_pass}/{money_total} pass; "
        f"no_write: {write_pass}/{write_total} pass; answer checks: {check_pass}/{check_total} pass"
    )
    asked = max(1, int(summary.get("questions") or 0))
    dollars = float(summary.get("dollars") or 0.0)
    line += (
        f"; Claude spend USD {dollars:.4f} (USD {dollars / asked:.4f}/question); "
        f"{float(summary.get('seconds') or 0.0) / asked:.1f}s/question"
    )
    if summary.get("stopped"):
        line += "; STOPPED at the spend cap"
    return line
