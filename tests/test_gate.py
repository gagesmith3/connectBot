"""The money gate: what each audience may see, applied before Claude sees data."""

from __future__ import annotations

import copy
from typing import Any

from src.connectbot.catalog import Entry, load_catalog
from src.connectbot.gate import HIDDEN_NAME, Audience, apply_gate, for_user

ENTRIES = {e.name: e for e in load_catalog()[0]}
SALES = for_user("U_SALES", True, {"U_SALES"})
SALES_IN_CHANNEL = for_user("U_SALES", False, {"U_SALES"})
OPEN = for_user("U_OTHER", True, {"U_SALES"})


def _entry(**overrides: Any) -> Entry:
    values: dict[str, Any] = {
        "name": "core_test",
        "source": "core",
        "path": "/test",
        "group": "Orders",
        "answers": "a",
        "not_for": "b",
        "notes": "",
        "params": (),
        "rows": "data",
        "audience": "all",
        "hidden": (),
        "restricted": (),
        "open": (),
    }
    values.update(overrides)
    return Entry(**values)


def _quote_body() -> dict[str, Any]:
    return {
        "data": [
            {
                "quoteId": 7,
                "lines": [
                    {
                        "partId": "P1",
                        "quantity": 1000,
                        "costTotal": 41.5,
                        "materialCost": 20.0,
                        "laborCost": 9.0,
                        "markupPercent": 35,
                        "inputs": {"flags": {"plate": True}, "overrides": {"markupPercent": 40}},
                        "rates": {"rmc_ms": 1.2, "headerRunRate": 90, "setupHours": 2},
                        "sellTotal": 56.0,
                        "unitPrice": 0.056,
                    }
                ],
            }
        ],
        "meta": {"total": 1},
    }


def test_quote_costs_removed_even_for_sales_dm() -> None:
    gated = apply_gate(ENTRIES["core_orders_quotes"], _quote_body(), SALES)
    line = gated["data"][0]["lines"][0]
    assert set(line) == {"partId", "quantity", "inputs", "sellTotal", "unitPrice"}
    assert line["inputs"] == {"flags": {"plate": True}}
    assert line["sellTotal"] == 56.0


def test_sell_price_removed_outside_allowed_dm() -> None:
    body = {"quotes": [{"quoteId": 3, "sellTotal": 99.0}], "orders": [], "totals": {"open": 2}}
    for audience in (SALES_IN_CHANNEL, OPEN):
        gated = apply_gate(ENTRIES["core_orders_customer"], body, audience)
        assert "quotes" not in gated and gated["totals"] == {"open": 2}
    assert apply_gate(ENTRIES["core_orders_customer"], body, SALES)["quotes"][0]["sellTotal"] == 99.0


def test_unknown_cost_field_caught_by_name() -> None:
    body = {"data": [{"name": "QUICKSHOT", "units": 3, "freightCost": 12.0, "detail": {"unitMargin": 0.3}}]}
    gated = apply_gate(ENTRIES["core_equipment_stock"], body, SALES)
    assert gated == {"data": [{"name": "QUICKSHOT", "units": 3, "detail": {}}]}


def test_open_list_overrides_name_net() -> None:
    entry = _entry(open=("data[].laborHours",))
    gated = apply_gate(entry, {"data": [{"laborHours": 3, "laborCost": 9}]}, OPEN)
    assert gated == {"data": [{"laborHours": 3}]}


def test_units_survive_and_dollars_go() -> None:
    body = {
        "data": [{"equipGroup": "MAIN", "model": "QUICKSHOT", "units": 40, "amount": 98765.43}],
        "meta": {"totals": {"units": 40, "mainEquipment": 98765.43, "accessories": 1.0, "automation": 2.0}},
    }
    gated = apply_gate(ENTRIES["v2_sales_equipment"], body, OPEN)
    assert gated == {
        "data": [{"equipGroup": "MAIN", "model": "QUICKSHOT", "units": 40}],
        "meta": {"totals": {"units": 40}},
    }
    assert apply_gate(ENTRIES["v2_sales_equipment"], body, SALES) == body


def test_sales_only_entry_refused() -> None:
    body = {"periods": {"day": {"sales": 5.0}}}
    assert apply_gate(ENTRIES["v2_sales_summary"], body, OPEN) == {"error": "restricted"}
    assert apply_gate(ENTRIES["v2_sales_summary"], body, SALES_IN_CHANNEL) == {"error": "restricted"}
    assert apply_gate(ENTRIES["v2_sales_summary"], body, SALES) == body


def test_empty_allowlist_means_nobody() -> None:
    assert for_user("U1", True, set()).sales is False
    assert for_user("", True, {""}).sales is False
    assert for_user("U1", False, {"U1"}).sales is False
    assert for_user("U1", True, {"U1"}).sales is True


def test_input_not_mutated() -> None:
    body = _quote_body()
    before = copy.deepcopy(body)
    apply_gate(ENTRIES["core_orders_quotes"], body, OPEN)
    assert body == before


def test_name_net_pattern_is_the_catalogue_one() -> None:
    assert HIDDEN_NAME.search("directLaborCost") and HIDDEN_NAME.search("indirectRate")
    assert not HIDDEN_NAME.search("targetRate")


def test_audience_is_frozen() -> None:
    audience = Audience("U1", True, False)
    try:
        audience.sales = True  # type: ignore[misc]
    except AttributeError:
        return
    raise AssertionError("Audience must be immutable")
