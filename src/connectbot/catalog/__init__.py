"""
The endpoint catalogue: one entry per read endpoint on the Core API and FastAPI /v2.

Claude's tools, the "what can you do" text and the money gate's rules are all
generated from these TOML files, so adding an endpoint is one entry (plus its
pins). The loader validates every entry against the pinned Core route list and
the pinned FastAPI openapi, so a parameter Core does not accept, or a /v2
parameter that does not exist, fails at load time rather than in Slack.

A /v2 entry's text (answers, not_for, notes, parameter descriptions) is written
once, in connectFastAPI's descriptions.toml, and reaches here through the
openapi pin. A v2.toml entry states one of them only to say something different
to the bot's users, such as who may see dollars. The pinned text names other
endpoints by route; the loader turns a route the catalogue has into its tool name.

Files in this directory:
  defaults.toml   groups (with their help-text summary) and the money patterns
  core.toml       [[entry]] for Core API GETs
  v2.toml         [[entry]] for FastAPI /v2 GETs
  excluded.toml   [[excluded]] GETs deliberately left out, each with a reason
  pins/           core_routes.json, v2_openapi.json, shapes/<tool>.json
                  (written by tools/catalog_drift.py --update)
"""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

Source = Literal["core", "v2"]
CATALOG_DIR = Path(__file__).resolve().parent
_NAME = re.compile(r"^[a-z][a-z0-9_]{2,63}$")
_PATH_PARAM = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_TYPES = {"string", "integer", "number", "boolean"}
_ROUTE_IN_TEXT = re.compile(r"`(/(?:v2|api/v1)/[^`\s]+)`")
_TEXT_FIELDS = ("answers", "not_for", "notes")


class CatalogError(ValueError):
    pass


@dataclass(frozen=True)
class Param:
    name: str
    type: str
    description: str
    required: bool
    enum: tuple[str, ...] | None
    in_path: bool


@dataclass(frozen=True)
class Entry:
    name: str
    source: Source
    path: str
    group: str
    answers: str
    not_for: str
    notes: str
    params: tuple[Param, ...]
    rows: str | None
    audience: Literal["all", "sales"]
    hidden: tuple[str, ...]
    restricted: tuple[str, ...]
    open: tuple[str, ...]
    sample: tuple[tuple[str, str], ...] = ()
    sample_from: tuple[tuple[str, str], ...] = ()
    # parameter -> values only a sales audience may send (sorting by dollars reveals the dollar order)
    sales_only: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass(frozen=True)
class Excluded:
    source: Source
    path: str
    reason: str


@dataclass(frozen=True)
class Defaults:
    groups: dict[str, str]
    open_everywhere: tuple[str, ...]
    open_names: tuple[str, ...]
    money_like_pattern: str
    hidden_name_pattern: str


@dataclass(frozen=True)
class Pins:
    core_routes: dict[str, dict[str, Any]]
    v2_openapi: dict[str, dict[str, Any]]
    shapes: dict[str, dict[str, str]]


def _read_toml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("rb") as handle:
        return tomllib.load(handle)


def _read_json(path: Path) -> Any:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def load_defaults(directory: Path | None = None) -> Defaults:
    raw = _read_toml((directory or CATALOG_DIR) / "defaults.toml")
    return Defaults(
        groups=dict(raw.get("groups", {})),
        open_everywhere=tuple(raw.get("open_everywhere", ())),
        open_names=tuple(raw.get("open_names", ())),
        money_like_pattern=raw.get("money_like_pattern", r"(?!)"),
        hidden_name_pattern=raw.get("hidden_name_pattern", r"(?!)"),
    )


def load_pins(directory: Path | None = None) -> Pins:
    pins = (directory or CATALOG_DIR) / "pins"
    shapes: dict[str, dict[str, str]] = {}
    shape_dir = pins / "shapes"
    if shape_dir.exists():
        for file in sorted(shape_dir.glob("*.json")):
            shapes[file.stem] = _read_json(file)
    return Pins(
        core_routes=_read_json(pins / "core_routes.json"),
        v2_openapi=_read_json(pins / "v2_openapi.json"),
        shapes=shapes,
    )


def load_catalog(directory: Path | None = None) -> tuple[list[Entry], list[Excluded]]:
    directory = directory or CATALOG_DIR
    defaults = load_defaults(directory)
    pins = load_pins(directory)
    entries: list[Entry] = []
    seen: set[str] = set()
    raw_entries = [
        (raw, source)
        for file, source in (("core.toml", "core"), ("v2.toml", "v2"))
        for raw in _read_toml(directory / file).get("entry", [])
    ]
    tool_names = {
        ("/api/v1" if source == "core" else "") + str(raw.get("path", "")): str(raw.get("name", ""))
        for raw, source in raw_entries
    }
    for raw, source in raw_entries:
        entry = _build_entry(raw, source, defaults, pins, tool_names)
        if entry.name in seen:
            raise CatalogError(f"duplicate entry name {entry.name}")
        seen.add(entry.name)
        entries.append(entry)
    excluded = [
        Excluded(source=x["source"], path=x["path"], reason=x["reason"])
        for x in _read_toml(directory / "excluded.toml").get("excluded", [])
    ]
    for x in excluded:
        if not x.reason.strip():
            raise CatalogError(f"excluded {x.path} has no reason")
    return entries, excluded


def _tool_names_for_routes(text: str, tool_names: Mapping[str, str]) -> str:
    """`/v2/sales/totals` -> v2_sales_totals, for a route the catalogue has; any other route stays as written."""
    return _ROUTE_IN_TEXT.sub(lambda m: tool_names.get(m.group(1)) or m.group(0), text)


def _build_entry(
    raw: Mapping[str, Any],
    expected_source: str,
    defaults: Defaults,
    pins: Pins,
    tool_names: Mapping[str, str] | None = None,
) -> Entry:
    tool_names = tool_names or {}
    name = str(raw.get("name", ""))
    where = name or "<unnamed>"
    if not _NAME.match(name):
        raise CatalogError(f"bad tool name {name!r}")
    source = raw.get("source")
    if source not in ("core", "v2") or source != expected_source:
        raise CatalogError(f"{where}: source must be {expected_source!r}")
    if not name.startswith(f"{source}_"):
        raise CatalogError(f"{where}: name must start with {source}_")
    path = str(raw.get("path", ""))
    if path.startswith("/v1") or "/v1/" in path:
        raise CatalogError(f"{where}: /v1 paths are not allowed")
    if source == "v2" and not path.startswith("/v2/"):
        raise CatalogError(f"{where}: a v2 path starts with /v2/")
    group = raw.get("group", "")
    if group not in defaults.groups:
        raise CatalogError(f"{where}: group {group!r} is not in defaults.toml [groups]")
    pinned_text = pins.v2_openapi.get(path, {}) if source == "v2" else {}
    text = {
        field: str(raw.get(field) or _tool_names_for_routes(str(pinned_text.get(field, "")), tool_names)).strip()
        for field in _TEXT_FIELDS
    }
    for field in ("answers", "not_for"):
        if not text[field]:
            raise CatalogError(f"{where}: {field} is required")
    audience = raw.get("audience", "all")
    if audience not in ("all", "sales"):
        raise CatalogError(f"{where}: audience must be all or sales")

    params = _build_params(where, source, path, raw.get("params", {}), pins, tool_names)
    rows = raw.get("rows", "")
    sample = raw.get("sample", {})
    sample_from = raw.get("sample_from", {})
    return Entry(
        name=name,
        source=source,
        path=path,
        group=group,
        answers=text["answers"],
        not_for=text["not_for"],
        notes=text["notes"],
        params=params,
        rows=rows or None,
        audience=audience,
        hidden=tuple(raw.get("hidden", ())),
        restricted=tuple(raw.get("restricted", ())),
        open=tuple(raw.get("open", ())),
        sample=tuple((str(k), str(v)) for k, v in sample.items()),
        sample_from=tuple((str(k), str(v)) for k, v in sample_from.items()),
        sales_only=_sales_only(where, raw.get("sales_only", {}), params),
    )


def _sales_only(where: str, raw: Any, params: tuple[Param, ...]) -> tuple[tuple[str, tuple[str, ...]], ...]:
    if not isinstance(raw, Mapping):
        raise CatalogError(f"{where}: sales_only is a table of parameter = [values]")
    names = {p.name for p in params}
    for name in raw:
        if name not in names:
            raise CatalogError(f"{where}: sales_only names unknown parameter {name!r}")
    return tuple((str(k), tuple(str(v) for v in values)) for k, values in raw.items())


def _build_params(
    where: str,
    source: str,
    path: str,
    raw_params: Mapping[str, Any],
    pins: Pins,
    tool_names: Mapping[str, str],
) -> tuple[Param, ...]:
    path_names = _PATH_PARAM.findall(path)
    for needed in path_names:
        if needed not in raw_params:
            raise CatalogError(f"{where}: path parameter {needed!r} needs a description")

    if source == "core":
        route = pins.core_routes.get(path)
        if route is None:
            raise CatalogError(f"{where}: {path} is not a pinned Core GET (run tools/catalog_drift.py --update)")
        allowed = route.get("allowed")
    else:
        route = pins.v2_openapi.get(path)
        if route is None:
            raise CatalogError(f"{where}: {path} is not in the pinned /v2 openapi")
        openapi_params = {p["name"]: p for p in route.get("params", [])}
        # A parameter the pin describes is offered without an entry of its own, in the pin's order.
        described = {
            name: _tool_names_for_routes(str(p["description"]), tool_names)
            for name, p in openapi_params.items()
            if p.get("description")
        }
        for unknown in raw_params:
            if unknown not in openapi_params:
                raise CatalogError(f"{where}: {unknown!r} is not a parameter of {path} in the openapi pin")
        merged = {name: raw_params.get(name, described.get(name)) for name in openapi_params}
        raw_params = {name: spec for name, spec in merged.items() if spec is not None}

    params: list[Param] = []
    for pname, spec in raw_params.items():
        spec = {"description": spec} if isinstance(spec, str) else dict(spec)
        description = str(spec.get("description", "")).strip()
        if not description:
            raise CatalogError(f"{where}: parameter {pname!r} needs a description")
        in_path = pname in path_names
        if source == "core":
            if not in_path and (allowed is None or pname not in allowed):
                raise CatalogError(f"{where}: Core does not list {pname!r} as allowed for {path}")
            ptype = spec.get("type", "string")
            required = True if in_path else bool(spec.get("required", False))
            enum = tuple(spec["enum"]) if spec.get("enum") else None
        else:
            pinned = openapi_params.get(pname)
            if pinned is None:
                raise CatalogError(f"{where}: {pname!r} is not a parameter of {path} in the openapi pin")
            ptype = pinned.get("type", "string")
            required = bool(pinned.get("required", False)) or in_path
            enum = tuple(pinned["enum"]) if pinned.get("enum") else None
        if ptype not in _TYPES:
            raise CatalogError(f"{where}: parameter {pname!r} has unsupported type {ptype!r}")
        params.append(Param(pname, ptype, description, required, enum, in_path))
    return tuple(params)


def resolve_gate_path(path: str, shape: Mapping[str, str]) -> bool:
    """True when a gate path names a field (or a subtree) present in a shape pin."""
    if path in shape:
        return True
    return any(key.startswith(path + ".") or key.startswith(path + "[]") for key in shape)


_MAP_TOOL = re.compile(r"`((?:core|v2)_[a-z0-9_]+)`")


def load_map(directory: Path | None = None) -> str:
    """The hand-written map of the APIs that goes in the system prompt (map.md beside the catalogue)."""
    return ((directory or CATALOG_DIR) / "map.md").read_text(encoding="utf-8").strip()


def map_tool_names(text: str) -> set[str]:
    """Every tool the map names (backticked, starting core_ or v2_); a test holds them to the catalogue."""
    return set(_MAP_TOOL.findall(text))


def _offered(entries: Sequence[Entry], audience_sales: bool) -> list[Entry]:
    return sorted((e for e in entries if audience_sales or e.audience != "sales"), key=lambda e: e.name)


def tool_definitions(entries: Sequence[Entry], audience_sales: bool) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    for entry in _offered(entries, audience_sales):
        properties: dict[str, Any] = {}
        for p in entry.params:
            prop: dict[str, Any] = {"type": p.type, "description": p.description}
            if p.enum:
                prop["enum"] = list(p.enum)
            properties[p.name] = prop
        description = f"{entry.answers}\nNot for: {entry.not_for}"
        if entry.notes:
            description += f"\nNotes: {entry.notes}"
        tools.append(
            {
                "name": entry.name,
                "description": description,
                "input_schema": {
                    "type": "object",
                    "properties": properties,
                    "required": [p.name for p in entry.params if p.required],
                    "additionalProperties": False,
                },
            }
        )
    return tools


def capability_summary(entries: Sequence[Entry], audience_sales: bool, defaults: Defaults | None = None) -> str:
    """One line per capability group that has an offered tool, in defaults.toml order."""
    groups = (defaults or load_defaults()).groups
    offered = {e.group for e in _offered(entries, audience_sales)}
    return "\n".join(f"- {group}: {summary}" for group, summary in groups.items() if group in offered)


__all__ = [
    "CATALOG_DIR",
    "CatalogError",
    "Defaults",
    "Entry",
    "Excluded",
    "Param",
    "Pins",
    "capability_summary",
    "load_catalog",
    "load_defaults",
    "load_map",
    "load_pins",
    "map_tool_names",
    "resolve_gate_path",
    "tool_definitions",
]
