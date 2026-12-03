"""
The shop sign (WLED on an ESP32). The bot's ONLY write.

Everything else the bot touches is read-only (readonly_http.py). This module is the
one exception and is kept narrow on purpose:

- The model never produces a request. It picks commands from a closed list
  (`catalog/sign.toml`): power, brightness, preset, color, effect. `build_state`
  validates each one and turns it into WLED JSON; anything unknown is refused
  before any HTTP.
- `SignClient` has a fixed base URL, sends only `POST /json/state`, never follows a
  redirect, and exposes only `apply` and `close`.
- Anyone who can talk to the bot may use it (a deliberate choice, no approval step);
  the per-minute cap and the brightness cap are the only limits.
"""

from __future__ import annotations

import logging
import re
import threading
import time
import tomllib
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

SIGN_CATALOG = Path(__file__).resolve().parent / "catalog" / "sign.toml"
ACTIONS = ("power", "brightness", "preset", "color", "effect")
MAX_COMMANDS = 4
SIGN_TOOL_NAME = "set_sign"
_HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")
_RGB = re.compile(r"^\s*(\d{1,3})\s*[, ]\s*(\d{1,3})\s*[, ]\s*(\d{1,3})\s*$")


class SignError(Exception):
    """A command the sign will not accept; the message is safe to show the asker."""


@dataclass(frozen=True)
class SignCatalog:
    presets: dict[str, int]
    segments: dict[str, int]
    effects: dict[str, int]
    colors: dict[str, tuple[int, int, int]]

    def names(self, kind: str) -> list[str]:
        return list(getattr(self, kind))


def sign_tool(catalog: SignCatalog) -> dict[str, Any]:
    """The Claude tool for the sign. The schema carries the closed action list; names for presets,
    colors, effects and segments are listed in the description and checked again by build_state."""
    return {
        "name": SIGN_TOOL_NAME,
        "description": (
            "Change the shop sign's lights, only when the person's own message asks for it. Runs once per "
            f"question with up to {MAX_COMMANDS} commands. The result says 'done: ...' or 'not done: ...'.\n"
            f"Presets: {', '.join(catalog.presets)}.\n"
            f"Colors: {', '.join(catalog.colors)} (or #rrggbb).\n"
            f"Effects: {', '.join(catalog.effects)}.\n"
            f"Segments: {', '.join(catalog.segments)} (leave segment empty for the whole sign)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "commands": {
                    "type": "array",
                    "maxItems": MAX_COMMANDS,
                    "items": {
                        "type": "object",
                        "properties": {
                            "action": {"type": "string", "enum": list(ACTIONS)},
                            "value": {
                                "type": "string",
                                "description": "on/off, a brightness percent, or a preset, color or effect name.",
                            },
                            "segment": {
                                "type": "string",
                                "description": "A segment name for color or effect; empty for the whole sign.",
                            },
                        },
                        "required": ["action", "value", "segment"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["commands"],
            "additionalProperties": False,
        },
    }


def load_sign_catalog(path: Path | None = None) -> SignCatalog:
    with (path or SIGN_CATALOG).open("rb") as handle:
        raw = tomllib.load(handle)
    return SignCatalog(
        presets={str(k): int(v) for k, v in raw["presets"].items()},
        segments={str(k): int(v) for k, v in raw["segments"].items()},
        effects={str(k): int(v) for k, v in raw["effects"].items()},
        colors={str(k): (int(v[0]), int(v[1]), int(v[2])) for k, v in raw["colors"].items()},
    )


@dataclass(frozen=True)
class SignResult:
    ok: bool
    summary: str  # what was done, or why not; shown to the model as evidence
    commands: list[str]


def _lookup(table: Mapping[str, Any], wanted: str, what: str) -> Any:
    by_lower = {name.lower(): value for name, value in table.items()}
    key = wanted.strip().lower()
    if key not in by_lower:
        raise SignError(f"unknown {what} {wanted!r}; allowed: {', '.join(table)}")
    return by_lower[key]


def _canonical(table: Mapping[str, Any], wanted: str) -> str:
    return next(name for name in table if name.lower() == wanted.strip().lower())


def _color(value: str, catalog: SignCatalog) -> tuple[tuple[int, int, int], str]:
    text = value.strip()
    if text.lower() in {n.lower() for n in catalog.colors}:
        return _lookup(catalog.colors, text, "color"), _canonical(catalog.colors, text)
    match = _HEX.match(text)
    if match:
        raw = match.group(1)
        rgb = (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))
        return rgb, f"#{raw.lower()}"
    match = _RGB.match(text)
    if match:
        rgb = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
        if max(rgb) > 255:
            raise SignError(f"color {value!r}: each of r,g,b must be 0-255")
        return rgb, f"rgb({rgb[0]},{rgb[1]},{rgb[2]})"
    raise SignError(f"unknown color {value!r}; use a name ({', '.join(catalog.colors)}), #rrggbb or r,g,b")


def _segment_ids(segment: str, catalog: SignCatalog) -> tuple[list[int], str]:
    if not segment.strip() or segment.strip().lower() in {"all", "sign", "whole sign"}:
        return sorted(catalog.segments.values()), "whole sign"
    return [_lookup(catalog.segments, segment, "segment")], _canonical(catalog.segments, segment)


def _percent(value: str, max_percent: int) -> int:
    match = re.fullmatch(r"\s*(\d{1,3})\s*%?\s*", value)
    if not match:
        raise SignError(f"brightness {value!r}: give a percent from 1 to {max_percent}")
    percent = int(match.group(1))
    if not 1 <= percent <= max_percent:
        raise SignError(f"brightness must be 1 to {max_percent} percent")
    return percent


def build_state(
    commands: Sequence[Mapping[str, Any]], catalog: SignCatalog, max_brightness_percent: int = 100
) -> tuple[dict[str, Any], list[str]]:
    """Validate the commands the model asked for and return (WLED state, plain-words summary lines).
    Raises SignError for anything not in the closed list; no HTTP happens before this passes."""
    if not commands:
        raise SignError("no sign command given")
    if len(commands) > MAX_COMMANDS:
        raise SignError(f"at most {MAX_COMMANDS} sign commands at a time")
    state: dict[str, Any] = {}
    segments: dict[int, dict[str, Any]] = {}
    said: list[str] = []
    for command in commands:
        action = str(command.get("action", "")).strip().lower()
        value = str(command.get("value", "")).strip()
        segment = str(command.get("segment", "")).strip()
        if action not in ACTIONS:
            raise SignError(f"unknown sign action {action!r}; allowed: {', '.join(ACTIONS)}")
        if action == "power":
            if value.lower() not in {"on", "off"}:
                raise SignError("power must be 'on' or 'off'")
            state["on"] = value.lower() == "on"
            said.append(f"power {value.lower()}")
        elif action == "brightness":
            percent = _percent(value, max_brightness_percent)
            state["bri"] = max(1, round(percent * 255 / 100))
            said.append(f"brightness {percent}%")
        elif action == "preset":
            state["ps"] = _lookup(catalog.presets, value, "preset")
            state["on"] = True
            said.append(f"preset {_canonical(catalog.presets, value)}")
        elif action == "color":
            rgb, label = _color(value, catalog)
            ids, where = _segment_ids(segment, catalog)
            for seg_id in ids:
                # pal 0 = default palette, so the primary color is what shows
                segments.setdefault(seg_id, {"id": seg_id}).update({"col": [list(rgb)], "pal": 0})
            state["on"] = True
            said.append(f"color {label} on {where}")
        else:  # effect
            fx = _lookup(catalog.effects, value, "effect")
            ids, where = _segment_ids(segment, catalog)
            for seg_id in ids:
                segments.setdefault(seg_id, {"id": seg_id}).update({"fx": fx})
            state["on"] = True
            said.append(f"effect {_canonical(catalog.effects, value)} on {where}")
    if segments:
        state["seg"] = [segments[i] for i in sorted(segments)]
    return state, said


class SignClient:
    """POST /json/state to the one configured sign. Public methods: apply, close."""

    def __init__(
        self,
        base_url: str,
        catalog: SignCatalog | None = None,
        *,
        timeout_seconds: float = 5.0,
        max_per_minute: int = 10,
        max_brightness_percent: int = 100,
        transport: httpx.BaseTransport | None = None,
        clock: Any = time.monotonic,
    ) -> None:
        self._url = base_url.rstrip("/") + "/json/state"
        self.catalog = catalog or load_sign_catalog()
        self._max_per_minute = max_per_minute
        self._max_brightness = max(1, min(100, max_brightness_percent))
        self._http = httpx.Client(timeout=timeout_seconds, follow_redirects=False, transport=transport)
        self._clock = clock
        self._recent: deque[float] = deque()
        self._lock = threading.Lock()

    def apply(self, commands: Sequence[Mapping[str, Any]]) -> SignResult:
        try:
            state, said = build_state(commands, self.catalog, self._max_brightness)
        except SignError as problem:
            return SignResult(False, f"not done: {problem}", [])
        if not self._allow():
            return SignResult(False, "not done: too many sign changes this minute; try again shortly", said)
        # A preset carries its own brightness and segments and would overwrite anything sent
        # in the same request, so the preset goes first and the rest follows on its own.
        steps = (
            [{"ps": state["ps"], "on": True}, {k: v for k, v in state.items() if k not in ("ps", "on")}]
            if "ps" in state
            else [state]
        )
        for step in (s for s in steps if s):
            try:
                response = self._http.post(self._url, json={**step, "v": False})
            except httpx.TimeoutException:
                return SignResult(False, "not done: the sign did not answer (timeout)", said)
            except httpx.TransportError:
                return SignResult(False, "not done: the sign is offline or unreachable", said)
            if response.status_code != 200:
                return SignResult(False, f"not done: the sign refused it (HTTP {response.status_code})", said)
            if "ps" in step and len(steps) > 1 and steps[1]:
                time.sleep(0.4)  # let the preset finish loading before the follow-up
        logger.info("Sign set: %s", "; ".join(said))
        return SignResult(True, "done: " + "; ".join(said), said)

    def _allow(self) -> bool:
        now = self._clock()
        with self._lock:
            while self._recent and now - self._recent[0] > 60:
                self._recent.popleft()
            if len(self._recent) >= self._max_per_minute:
                return False
            self._recent.append(now)
            return True

    def close(self) -> None:
        self._http.close()
