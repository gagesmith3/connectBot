"""What the catalogue entries must say and gate, and that nothing the old bot
answered is left without a tool.

`CATALOG_TEST_DIR` (env) points these tests at another catalogue directory, so
they can be shown to fail on a broken copy.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from src.connectbot.catalog import Entry, load_catalog, load_map, map_tool_names

PARITY = {
    "backlog": ["core_studhub_lot_backlog", "core_studhub_trim_backlog", "v2_heading_summary"],
    "backlog_breakdown": ["core_studhub_lots"],
    "backlog_lots": ["core_studhub_lots"],
    "heading": ["core_heading_planning", "core_heading_headers", "v2_heading_headers"],
    "heading_overall": ["core_heading_planning", "v2_heading_summary"],
    "heading_summary": ["v2_heading_summary", "v2_heading_totals"],
    "sales": ["v2_sales_summary"],
    "sage_trend": ["v2_sales_totals"],
    "equipment_sold": ["v2_sales_equipment"],
    "equipment_stock": ["core_equipment_stock"],
    "equipment_builds": ["core_equipment_builds"],
    "equipment_repairs": ["core_equipment_repairs"],
    "equipment_repairs_history": ["v2_equipment_repair_events", "v2_equipment_repairs_daily"],
    "equipment_parts": ["core_equipment_build_needs"],  # partial until Core has parts/low (O1)
    "livewire_inventory": ["core_livewire_spools"],
    "livewire_usage": ["core_livewire_usage"],
    "livewire_demand": ["core_livewire_demand"],
    "compute_runs": ["v2_platform_compute_runs"],
}

QUOTE_COSTS = (
    "costTotal",
    "materialCost",
    "laborCost",
    "toolingCost",
    "trimmingCost",
    "finishingCost",
    "marginPercent",
)

EXCLUDED = {
    "/ready",
    "/me/drawer",
    "/me/tickets/count",
    "/platform/users",
    "/platform/users/{login}",
    "/platform/users/{login}/roles",
    "/platform/users/{login}/permissions",
    "/platform/roles",
    "/platform/roles/{roleName}/permissions",
    "/platform/permissions",
    "/platform/groups",
    "/platform/groups/{type}/{group}/members",
    "/livewire/certs/{id}/documents/file",
    "/livewire/cert-uploads/file",
    "/livewire/cert-uploads",
    "/livewire/cert-uploads/target",
    "/equipment/builds/{ref}/lines/{lineId}/candidates",
    "/equipment/builds/{ref}/lines/{lineId}/next-serial",
    "/equipment/builds/{ref}/shipments",
    "/equipment/serials/next",
    "/equipment/config",
    "/equipment/repairs/{ref}/pictures",
    "/orders/quotes/rates",
    "/orders/pallets/{id}/candidates",
    "/orders/pallets/lot-check",
    "/orders/ship-order-candidates",
    "/heading/tv",
    "/livewire/demand/line",
    "/studhub/parts/attachments",
    "/studhub/parts/derive",
    "/v2/livewire/demand",
    "/v2/livewire/demand/history",
    "/v2/livewire/demand/lines",
    "/v2/livewire/demand/lots",
    "/v2/heading/backlog",
    "/v2/livewire/usage",
    "/v2/platform/compute/jobs",
    "/v2/equipment/parts/daily",
    "/v2/equipment/parts/moves",
    "/v2/equipment/parts/orders",
    "/v2/equipment/parts/reorder",
    "/v2/equipment/parts/usage",
    "/v2/equipment/parts/vendors",
    "/v2/orders/open/ageing",
    "/v2/orders/shipping/events",
    "/v2/orders/shipping/lines",
    "/v2/orders/shipping/parts",
    "/v2/orders/shipping/ship-orders",
    "/v2/orders/shipping/summary",
    "/v2/orders/shipping/totals",
    "/v2/orders/shipping/ups",
    "/v2/platform/tickets",
    "/v2/platform/tickets/active/daily",
    "/v2/platform/tickets/groups",
    "/v2/platform/tickets/summary",
    "/v2/platform/tickets/totals",
    "/v2/equipment/repairs/repeats",
    "/v2/equipment/repairs/trips",
    "/v2/equipment/repairs/turnaround",
    "/v2/heading/outages",
    "/v2/heading/outages/summary",
    "/v2/livewire/receipts",
    "/v2/livewire/receipts/spools",
    "/v2/secondary/plating/daily",
    "/v2/secondary/plating/events",
    "/v2/secondary/plating/summary",
    "/v2/secondary/plating/totals",
    "/v2/secondary/plating/trips",
    "/v2/secondary/plating/turnaround",
    "/v2/studhub/cycle-time",
    "/v2/studhub/lot-events",
    "/v2/studhub/lot-steps",
    "/v2/studhub/lots",
    "/v2/studhub/lots/totals",
    "/v2/studhub/packing",
    "/v2/studhub/steps",
    "/v2/studhub/wpt",
    "/v2/studhub/stock/daily",
    "/v2/orders/open/daily",
    "/v2/orders/open/lines/daily",
    "/v2/livewire/spools/daily",
}


@pytest.fixture(scope="module")
def catalog() -> tuple[dict[str, Entry], list]:
    directory = os.environ.get("CATALOG_TEST_DIR")
    entries, excluded = load_catalog(Path(directory) if directory else None)
    return {e.name: e for e in entries}, excluded


def test_heading_entries_carry_the_provisional_note(catalog: tuple) -> None:
    entries, _ = catalog
    heading = [e for name, e in entries.items() if name.startswith("v2_heading_")]
    assert len(heading) == 5
    for e in heading:
        assert "so far" in e.notes and "not recorded" in e.notes and "2025-01-21" in e.notes, e.name


def test_core_heading_entries_say_so_far(catalog: tuple) -> None:
    entries, _ = catalog
    assert "so far" in entries["core_heading_planning"].notes
    assert "2025-01-21" in entries["core_heading_planning"].notes


def test_sales_entries_carry_definition_and_quota_note(catalog: tuple) -> None:
    entries, _ = catalog
    for name, e in entries.items():
        if name.startswith("v2_sales_"):
            assert "no sales target or quota" in e.notes, name
    for name in ("v2_sales_summary", "v2_sales_totals", "v2_sales_items", "v2_sales_equipment"):
        assert "newer definition" in entries[name].notes, name
    for name in ("v2_sales_quotes", "v2_sales_quote_totals", "v2_sales_totals"):
        assert "2026-04-01" in entries[name].notes, name


def test_equipment_name_filters_list_the_stored_codes(catalog: tuple) -> None:
    entries, _ = catalog
    for name in ("v2_equipment_activity", "v2_sales_equipment"):
        notes = entries[name].notes
        assert "QUICKSHOT (Quick Shot)" in notes and "TITAN GFX" in notes, name
        assert "if unsure" in notes.lower(), name


def test_equipment_entries_carry_start_date(catalog: tuple) -> None:
    entries, _ = catalog
    for name, e in entries.items():
        if name.startswith("v2_equipment_"):
            assert "Equipment activity starts 2025-01-24" in e.notes, name


def test_quote_cost_fields_hidden_for_everyone(catalog: tuple) -> None:
    entries, _ = catalog
    lists = {"core_orders_quotes": "data[].lines[].", "core_orders_quote": "lines[]."}
    for name, prefix in lists.items():
        hidden = set(entries[name].hidden)
        for field in QUOTE_COSTS:
            assert prefix + field in hidden, (name, field)
        assert prefix + "rates" in hidden and prefix + "inputs.overrides" in hidden
        assert set(entries[name].restricted) == {prefix + "sellTotal", prefix + "unitPrice"}
    pricing = entries["core_orders_quote_pricing"]
    for subtree in ("pricing.costTotal", "pricing.labor", "pricing.material", "pricing.rates", "pricing.marginAmount"):
        assert subtree in pricing.hidden
    assert all(
        entries[n].audience == "sales" for n in ("core_orders_quotes", "core_orders_quote", "core_orders_quote_pricing")
    )


def test_quote_pricing_offers_no_rate_overrides(catalog: tuple) -> None:
    entries, _ = catalog
    offered = {p.name for p in entries["core_orders_quote_pricing"].params}
    assert offered == {"part", "quantity", "plate", "pass", "clean", "trim", "tariff"}


def test_units_open_dollars_restricted(catalog: tuple) -> None:
    entries, _ = catalog
    assert entries["v2_sales_equipment"].audience == "all"
    assert set(entries["v2_sales_equipment"].restricted) == {
        "data[].amount",
        "meta.totals.mainEquipment",
        "meta.totals.accessories",
        "meta.totals.automation",
    }
    assert entries["v2_sales_items"].audience == "all"
    assert set(entries["v2_sales_items"].restricted) == {"data[].amount", "meta.rangeAmount"}
    for name in (
        "v2_sales_summary",
        "v2_sales_totals",
        "v2_sales_customers",
        "v2_sales_orders",
        "v2_sales_lines",
        "v2_sales_quotes",
        "v2_sales_quote_totals",
    ):
        assert entries[name].audience == "sales", name


def test_customer_quotes_restricted(catalog: tuple) -> None:
    entries, _ = catalog
    assert "quotes" in entries["core_orders_customer"].restricted


def test_parity_tools_exist(catalog: tuple) -> None:
    entries, _ = catalog
    missing = {old: [t for t in tools if t not in entries] for old, tools in PARITY.items()}
    assert {old: m for old, m in missing.items() if m} == {}


def test_exclusions_match_the_table(catalog: tuple) -> None:
    _, excluded = catalog
    assert {x.path for x in excluded} == EXCLUDED
    assert len(excluded) == len(EXCLUDED)


def test_lot_lead_time_is_called_an_estimate(catalog: tuple) -> None:
    entries, _ = catalog
    entry = entries["core_studhub_lot_lead_time"]
    assert "estimate" in entry.notes and "never a promise" in entry.notes
    assert "Needed date is typed" in entry.not_for


def test_inventory_can_be_filtered_to_one_part(catalog: tuple) -> None:
    entries, _ = catalog
    entry = entries["core_studhub_inventory"]
    params = {p.name: p for p in entry.params}
    assert set(params) == {"partId", "q"}
    assert all(p.type == "string" and not p.required for p in params.values())
    assert "1,500" in entry.notes


MAP_SECTIONS = (
    "## Areas",
    "## Shop words",
    "## Part ids and descriptions",
    "## Lookups that chain",
    "## Dates",
    "## When a call comes back empty or failed",
    "## Known gaps",
)


def test_map_names_only_catalogued_tools(catalog: tuple) -> None:
    entries, _ = catalog
    named = map_tool_names(load_map())
    assert named, "the map names no tools"
    assert named <= set(entries), sorted(named - set(entries))


def test_map_stays_small() -> None:
    assert len(load_map()) <= 14_000  # about 4,000 tokens; tools/prompt_size.py counts the real figure


def test_map_has_every_section() -> None:
    text = load_map()
    positions = [text.find(heading) for heading in MAP_SECTIONS]
    assert -1 not in positions, [h for h, p in zip(MAP_SECTIONS, positions, strict=True) if p == -1]
    assert positions == sorted(positions)


def test_map_carries_the_owner_rulings() -> None:
    text = load_map()
    for phrase in (
        "welder",
        "to ship",
        "never added",
        "`core_equipment_build_needs`",
        "`core_studhub_inventory`",
        "6-32 X 7/8",
        "Type, machine, spec",
        "never the spec",
    ):
        assert phrase in text, phrase


def test_map_tool_names_reads_backticked_names_only() -> None:
    assert map_tool_names("use `core_a_b` then `v2_c`, not core_plain or `other`") == {"core_a_b", "v2_c"}
