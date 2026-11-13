"""
Check that every number Claude wrote into the headline, body or section text
appears in the evidence. A number that doesn't is sent back to Claude
(agent_loop), so a figure nobody fetched never reaches Slack unlabelled.

Matching allows for how people write numbers: thousands separators, K/M scale,
the precision shown ("1.2M" grounds 1,234,567), percent written from a fraction
(15.3% grounds 0.153), and sign ("down 12.4%" grounds -12.4).
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from .answer_spec import AnswerSpec, Evidence

_NUMBER = re.compile(r"\$?\d[\d,]*(?:\.\d+)?(?:\s?[KkMm](?![A-Za-z])|%)?")
_MONTH = re.compile(
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s*$",
    re.IGNORECASE,
)
_IDENTIFIER_NEIGHBOURS = set("/-_:#") | set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")


def ungrounded_numbers(spec: AnswerSpec, evidence: Mapping[str, Evidence], question: str) -> list[str]:
    values = list(_evidence_numbers(item.data for item in evidence.values()))
    asked = {_plain(m.group()) for m in _NUMBER.finditer(question)}
    missing: list[str] = []
    for text in _texts(spec):
        for match in _NUMBER.finditer(text):
            token = match.group().strip()
            if _exempt(text, match, token, asked):
                continue
            if not _grounded(token, values):
                missing.append(token)
    return missing


def _texts(spec: AnswerSpec) -> Iterator[str]:
    yield spec.headline
    yield spec.body
    for section in spec.sections:
        yield section.title
        yield section.headline
        yield section.body


def _evidence_numbers(items: Iterator[Any]) -> Iterator[Decimal]:
    for data in items:
        yield from (value for value in _walk(data) if value.is_finite())


def _walk(node: Any) -> Iterator[Decimal]:
    if isinstance(node, bool):
        return
    if isinstance(node, int | float):
        yield Decimal(str(node))
    elif isinstance(node, str):
        try:
            yield Decimal(node.replace(",", ""))
        except InvalidOperation:
            return
    elif isinstance(node, dict):
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def _plain(token: str) -> str:
    return token.replace("$", "").replace(",", "").replace("%", "").strip().rstrip("KkMm").strip()


def _exempt(text: str, match: re.Match[str], token: str, asked: set[str]) -> bool:
    before = text[match.start() - 1] if match.start() > 0 else " "
    after = text[match.end()] if match.end() < len(text) else " "
    if before in _IDENTIFIER_NEIGHBOURS or after in _IDENTIFIER_NEIGHBOURS or after.isdigit():
        return True  # part of an identifier: SP21-3, 1/4-20, 1010-MS, 2:05, Q3, 1st
    if before == "." and match.start() > 1 and text[match.start() - 2].isdigit():
        return True
    plain = _plain(token)
    if plain in asked:
        return True
    if _MONTH.search(text[: match.start()]):
        return True  # a day of the month: Nov 13
    if "," not in token and "." not in token and token.isdigit():
        number = int(token)
        if number <= 12 or 1990 <= number <= 2100:
            return True
    return False


def _grounded(token: str, values: list[Decimal]) -> bool:
    percent = token.endswith("%")
    scale = Decimal(1)
    body = token.replace("$", "").replace(",", "").rstrip("%").strip()
    if body[-1:] in "Kk":
        scale, body = Decimal(1000), body[:-1].strip()
    elif body[-1:] in "Mm":
        scale, body = Decimal(1_000_000), body[:-1].strip()
    try:
        shown = Decimal(body)
    except InvalidOperation:
        return True
    places = Decimal(1).scaleb(shown.as_tuple().exponent)  # type: ignore[arg-type]
    for value in values:
        candidates = [abs(value) / scale]
        if percent:
            candidates.append(abs(value) * 100)
        for candidate in candidates:
            try:
                if candidate.quantize(places, rounding=ROUND_HALF_UP) == shown:
                    return True
            except InvalidOperation:
                continue  # too many digits to round at this precision (a barcode, a 1e40): not a match
    return False
