"""The endpoint catalogue: loader validation, generated tools, and coverage of the
pinned Core route list and FastAPI /v2 openapi.

The first group runs on small fixture catalogues; the second on the real one in
src/connectbot/catalog, so a bad entry fails here.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from src.connectbot.catalog import (
    CatalogError,
    capability_summary,
    load_catalog,
    load_defaults,
    load_pins,
    resolve_gate_path,
    tool_definitions,
)

# --- fixture catalogue -------------------------------------------------------

_DEFAULTS = """
open_everywhere = ["meta.total"]
open_names = []
money_like_pattern = '(?i)(cost|price|amount|total)'
hidden_name_pattern = '(?i)(cost|margin)'

[groups]
Equipment = "stock, builds and repairs"
Sales = "sales dollars and units"
"""

_CORE = """
[[entry]]
name = "core_equipment_serial"
source = "core"
path = "/equipment/serials/{serial}"
group = "Equipment"
answers = "One serial number's record and history."
not_for = "Counts over time: use v2_equipment_activity."
rows = ""
params.serial = "The serial number, e.g. F260901."
"""

_V2 = """
[[entry]]
name = "v2_sales_items"
source = "v2"
path = "/v2/sales/items"
group = "Sales"
answers = "Units and dollars by item."
not_for = "Totals by period: use v2_sales_totals."
notes = "Booked by order date."
rows = "data"
restricted = ["data[].amount"]
params.from = "First day, YYYY-MM-DD."
params.limit = "Most rows to return."

[[entry]]
name = "v2_sales_summary"
source = "v2"
path = "/v2/sales/summary"
group = "Sales"
answers = "Today's sales."
not_for = "Ranges: use v2_sales_totals."
audience = "sales"
"""

_OPENAPI_PIN = {
    "/v2/sales/items": {
        "params": [
            {"name": "from", "in": "query", "required": False, "type": "string"},
            {"name": "limit", "in": "query", "required": False, "type": "integer"},
            {"name": "sort", "in": "query", "required": False, "type": "string", "enum": ["amount", "quantity"]},
        ]
    },
    "/v2/sales/summary": {"params": []},
}
_CORE_PIN = {"/equipment/serials/{serial}": {"permission": "@authenticated", "allowed": []}}
_SHAPES = {
    "v2_sales_items": {
        "data": "array",
        "data[].amount": "number",
        "data[].quantity": "number",
        "meta.total": "integer",
    },
    "v2_sales_summary": {"date": "string"},
    "core_equipment_serial": {"serial": "string", "history": "array"},
}


def _write_catalog(tmp: Path, core: str = _CORE, v2: str = _V2, excluded: str = "") -> Path:
    (tmp / "pins" / "shapes").mkdir(parents=True)
    (tmp / "defaults.toml").write_text(_DEFAULTS, encoding="utf-8")
    (tmp / "core.toml").write_text(core, encoding="utf-8")
    (tmp / "v2.toml").write_text(v2, encoding="utf-8")
    (tmp / "excluded.toml").write_text(excluded, encoding="utf-8")
    (tmp / "pins" / "v2_openapi.json").write_text(json.dumps(_OPENAPI_PIN), encoding="utf-8")
    (tmp / "pins" / "core_routes.json").write_text(json.dumps(_CORE_PIN), encoding="utf-8")
    for name, shape in _SHAPES.items():
        (tmp / "pins" / "shapes" / f"{name}.json").write_text(json.dumps(shape), encoding="utf-8")
    return tmp


def test_fixture_catalogue_loads(tmp_path: Path) -> None:
    entries, excluded = load_catalog(_write_catalog(tmp_path))
    by_name = {e.name: e for e in entries}
    serial = by_name["core_equipment_serial"]
    assert serial.source == "core" and serial.rows is None
    assert [(p.name, p.in_path, p.required) for p in serial.params] == [("serial", True, True)]
    items = by_name["v2_sales_items"]
    assert items.restricted == ("data[].amount",)
    assert {p.name: p.type for p in items.params} == {"from": "string", "limit": "integer"}
    assert excluded == []


def test_v2_param_types_come_from_the_openapi_pin(tmp_path: Path) -> None:
    v2 = _V2.replace('params.limit = "Most rows to return."', 'params.sort = "Order by."')
    entries, _ = load_catalog(_write_catalog(tmp_path, v2=v2))
    sort = next(p for e in entries if e.name == "v2_sales_items" for p in e.params if p.name == "sort")
    assert sort.enum == ("amount", "quantity")


@pytest.mark.parametrize(
    ("core", "message"),
    [
        (_CORE.replace('name = "core_equipment_serial"', 'name = "Bad Name"'), "name"),
        (_CORE.replace('params.serial = "The serial number, e.g. F260901."', ""), "path parameter"),
        (_CORE.replace('group = "Equipment"', 'group = "Nowhere"'), "group"),
        (_CORE.replace('source = "core"', 'source = "v1"'), "source"),
        (_CORE.replace('path = "/equipment/serials/{serial}"', 'path = "/v1/metrics/backlog"'), "/v1"),
        (_CORE + _CORE, "duplicate"),
        (_CORE.replace('not_for = "Counts over time: use v2_equipment_activity."', ""), "not_for"),
    ],
)
def test_invalid_entries_are_rejected(tmp_path: Path, core: str, message: str) -> None:
    with pytest.raises(CatalogError, match=message):
        load_catalog(_write_catalog(tmp_path, core=core))


def test_core_param_not_allowed_by_core_is_rejected(tmp_path: Path) -> None:
    core = _CORE + 'params.page = "Page number."\n'
    with pytest.raises(CatalogError, match="allowed"):
        load_catalog(_write_catalog(tmp_path, core=core))


def test_v2_param_missing_from_openapi_is_rejected(tmp_path: Path) -> None:
    v2 = _V2.replace('params.limit = "Most rows to return."', 'params.bogus = "x"')
    with pytest.raises(CatalogError, match="openapi"):
        load_catalog(_write_catalog(tmp_path, v2=v2))


def test_tool_definition_shape(tmp_path: Path) -> None:
    entries, _ = load_catalog(_write_catalog(tmp_path))
    tools = {t["name"]: t for t in tool_definitions(entries, audience_sales=False)}
    serial = tools["core_equipment_serial"]
    assert "allowed_callers" not in serial  # no code-execution caller since revision R1
    assert serial["input_schema"] == {
        "type": "object",
        "properties": {"serial": {"type": "string", "description": "The serial number, e.g. F260901."}},
        "required": ["serial"],
        "additionalProperties": False,
    }
    assert serial["description"].startswith("One serial number's record and history.\nNot for: Counts over time")
    assert "strict" not in serial
    assert "Notes: Booked by order date." in tools["v2_sales_items"]["description"]


def test_sales_entries_absent_for_open_audience(tmp_path: Path) -> None:
    entries, _ = load_catalog(_write_catalog(tmp_path))
    open_names = [t["name"] for t in tool_definitions(entries, audience_sales=False)]
    sales_names = [t["name"] for t in tool_definitions(entries, audience_sales=True)]
    assert "v2_sales_summary" not in open_names
    assert "v2_sales_summary" in sales_names
    assert open_names == sorted(open_names) and sales_names == sorted(sales_names)


def test_capability_summary_lists_offered_groups(tmp_path: Path) -> None:
    directory = _write_catalog(tmp_path)
    entries, _ = load_catalog(directory)
    text = capability_summary(entries, audience_sales=False, defaults=load_defaults(directory))
    assert "Equipment: stock, builds and repairs" in text
    assert "Sales: sales dollars and units" in text  # v2_sales_items is open


def test_resolve_gate_path() -> None:
    shape = {
        "data": "array",
        "data[].lines": "array",
        "data[].lines[].rates": "object",
        "data[].lines[].rates.x": "number",
    }
    assert resolve_gate_path("data[].lines[].rates", shape)
    assert not resolve_gate_path("data[].lines[].rate", shape)


# --- the real catalogue ------------------------------------------------------


@pytest.fixture(scope="module")
def real() -> tuple:
    entries, excluded = load_catalog()
    return entries, excluded, load_pins(), load_defaults()


def test_real_catalogue_loads(real: tuple) -> None:
    entries, _, _, _ = real
    assert len({e.name for e in entries}) == len(entries)


def test_no_v1_paths(real: tuple) -> None:
    entries, excluded, pins, _ = real
    paths = [e.path for e in entries] + [x.path for x in excluded] + list(pins.v2_openapi) + list(pins.core_routes)
    assert not [p for p in paths if p.startswith("/v1")]


def test_every_pinned_get_is_catalogued_or_excluded(real: tuple) -> None:
    entries, excluded, pins, _ = real
    covered = {(e.source, e.path) for e in entries}
    skipped = {(x.source, x.path) for x in excluded}
    assert not covered & skipped
    pinned = {("core", p) for p in pins.core_routes} | {("v2", p) for p in pins.v2_openapi}
    assert pinned - covered - skipped == set()
    assert (covered | skipped) - pinned == set()


def test_gate_paths_exist_in_shape_pins(real: tuple) -> None:
    entries, _, pins, _ = real
    missing = [
        (e.name, path)
        for e in entries
        for path in (*e.hidden, *e.restricted, *e.open)
        if not resolve_gate_path(path, pins.shapes.get(e.name, {}))
    ]
    assert missing == []


def test_every_catalogued_entry_has_a_shape_pin(real: tuple) -> None:
    entries, _, pins, _ = real
    assert [e.name for e in entries if e.name not in pins.shapes] == []


def test_every_money_like_field_is_classified(real: tuple) -> None:
    entries, _, pins, defaults = real
    money_like = re.compile(defaults.money_like_pattern)
    hidden_name = re.compile(defaults.hidden_name_pattern)
    unclassified = []
    for e in entries:
        gated = (*e.hidden, *e.restricted)
        for path in pins.shapes.get(e.name, {}):
            last = path.split(".")[-1].replace("[]", "")
            if not money_like.search(last) or hidden_name.search(last):
                continue
            if path in e.open or path in defaults.open_everywhere or last in defaults.open_names:
                continue
            if any(path == g or path.startswith(g + ".") or path.startswith(g + "[]") for g in gated):
                continue
            unclassified.append((e.name, path))
    assert unclassified == []


def test_tool_definitions_are_deterministic(real: tuple) -> None:
    entries, _, _, _ = real
    first = json.dumps(tool_definitions(entries, audience_sales=True))
    assert first == json.dumps(tool_definitions(list(reversed(entries)), audience_sales=True))


def test_real_defaults_are_read(real: tuple) -> None:
    _, _, _, defaults = real
    assert "cost" in defaults.money_like_pattern and "cost" in defaults.hidden_name_pattern
    assert all(isinstance(summary, str) for summary in defaults.groups.values())
    assert set(defaults.groups) == {"Heading", "Studhub", "Wire", "Equipment", "Orders", "Sales", "Search", "Platform"}


# --- /v2 text comes from the openapi pin ---------------------------------------

_PINNED_TEXT = {
    "/v2/sales/items": {
        "answers": "Items ranked by quantity or dollars.",
        "not_for": "Totals: use `/v2/sales/summary`. One serial: use `/api/v1/equipment/serials/{serial}`."
        " Wire: use `/v2/livewire/usage`.",
        "notes": "Booked by order date.",
        "params": [
            {"name": "from", "in": "query", "required": False, "type": "string", "description": "First day."},
            {"name": "limit", "in": "query", "required": False, "type": "integer"},
            {
                "name": "sort",
                "in": "query",
                "required": False,
                "type": "string",
                "enum": ["amount", "quantity"],
                "description": "amount or quantity; see `/v2/sales/summary`.",
            },
        ],
    },
    "/v2/sales/summary": {"params": []},
}
_V2_BARE = """
[[entry]]
name = "v2_sales_items"
source = "v2"
path = "/v2/sales/items"
group = "Sales"
rows = "data"
restricted = ["data[].amount"]

[[entry]]
name = "v2_sales_summary"
source = "v2"
path = "/v2/sales/summary"
group = "Sales"
answers = "Today's sales."
not_for = "Ranges: use v2_sales_items."
audience = "sales"
"""


def _write_pinned(tmp: Path, v2: str = _V2_BARE) -> Path:
    directory = _write_catalog(tmp, v2=v2)
    (directory / "pins" / "v2_openapi.json").write_text(json.dumps(_PINNED_TEXT), encoding="utf-8")
    return directory


def test_a_v2_entry_takes_its_text_from_the_pin_and_names_tools_not_routes(tmp_path: Path) -> None:
    entries, _ = load_catalog(_write_pinned(tmp_path))
    items = next(e for e in entries if e.name == "v2_sales_items")
    assert items.answers == "Items ranked by quantity or dollars."
    assert items.notes == "Booked by order date."
    # a route the catalogue has becomes its tool name; one it does not have stays a route
    assert items.not_for == (
        "Totals: use v2_sales_summary. One serial: use core_equipment_serial. Wire: use `/v2/livewire/usage`."
    )
    # parameters the pin describes are offered, in its order; an undescribed one is not
    assert [(p.name, p.description) for p in items.params] == [
        ("from", "First day."),
        ("sort", "amount or quantity; see v2_sales_summary."),
    ]


def test_an_entrys_own_text_wins_over_the_pin(tmp_path: Path) -> None:
    v2 = _V2_BARE.replace(
        'rows = "data"', 'rows = "data"\nanswers = "Dollars only in a DM."\nparams.from = "Start day."', 1
    )
    entries, _ = load_catalog(_write_pinned(tmp_path, v2=v2))
    items = next(e for e in entries if e.name == "v2_sales_items")
    assert items.answers == "Dollars only in a DM."
    assert items.not_for.startswith("Totals: use v2_sales_summary.")
    assert dict((p.name, p.description) for p in items.params)["from"] == "Start day."


def test_a_v2_entry_with_no_text_anywhere_does_not_load(tmp_path: Path) -> None:
    directory = _write_catalog(tmp_path, v2=_V2_BARE)  # the fixture pin carries no text
    with pytest.raises(CatalogError, match="answers"):
        load_catalog(directory)


def test_drift_pins_the_text_fastapi_publishes() -> None:
    from tools.catalog_drift import v2_routes

    openapi = {
        "paths": {
            "/v2/x": {
                "get": {
                    "summary": "s",
                    "x-answers": "A.",
                    "x-not-for": "N.",
                    "parameters": [
                        {"name": "from", "in": "query", "schema": {"type": "string"}, "description": "First day."}
                    ],
                }
            }
        }
    }
    assert v2_routes(openapi) == {
        "/v2/x": {
            "answers": "A.",
            "not_for": "N.",
            "params": [
                {"name": "from", "in": "query", "required": False, "type": "string", "description": "First day."}
            ],
        }
    }
