# Sales v2 Slice Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Sales history from 2015 in `iwt_compute`, served at FastAPI `/v2/sales`, so the bot can answer sales questions by any date range, period, customer, item and equipment group, and nothing it answers from `/v1` sales today is lost.

**Architecture:** connectCompute copies Sage's booked orders, order lines, quotes and customers from PostgreSQL (`iwt_post`) into four `iwt_compute` tables, stamping each line with its category and equipment group at load. connectFastAPI sums those rows on read; there is no rollup table, so a total always equals the list behind it. Compute owns this definition: the Core API has no sales logic, so there is no PHP origin, no parity check and no drift check.

**Tech Stack:** Python 3 (compute venv `E:\connectCompute\venv`, FastAPI venv `E:\connectFastAPI\venv`), psycopg2 (read-only), mysql-connector, MariaDB `iwt_compute`, FastAPI + pydantic, pytest, ruff, mypy.

**Spec:** `e:\connectBot\docs\superpowers\specs\2026-11-13-connectbot-v2-design.md` (Phase 3)

## Global Constraints

- **Worktrees.** Compute: `E:\wt\compute-sales`, branch `v2-sales` from `main` (`d623a82`). FastAPI: `E:\wt\fastapi-sales`, branch `v2-sales` from `main` (`cc3aef9`). Copy each repo's `.env` into its worktree; never print a value from it.
- **Gates, compute** (from the worktree): `E:\connectCompute\venv\Scripts\python.exe -m pytest -q` (baseline 392 passed), `-m ruff check .`, `-m ruff format --check .`, `-m mypy`. **Gates, FastAPI:** `E:\connectFastAPI\venv\Scripts\python.exe -m pytest -q` (baseline 156 passed), `-m ruff check .` (2 findings predate this work, in `v2/common.py` and `v2/routers/platform.py`; leave them), `-m ruff format --check .`.
- **"Sold" means booked:** `orders.sage_sales_orders.order_date`, `is_quote = FALSE`. Not shipped, not invoiced (the invoice tables stop at 2025-10-30).
- **History starts 2015-01-01** (`HISTORY_START`). Quotes are complete from **2026-04-01** (`QUOTES_COMPLETE_FROM`); a quote figure for a period starting earlier is `null`, never a partial sum.
- **There is no sales target or quota** anywhere. No field, table or endpoint may imply one.
- **Category** of a line, first match wins (the owner's definition, 2026-11-13; it differs from the roundup report on purpose):
  1. its item is in the catalogue → `EQUIPMENT`;
  2. the roundup's rule (`ComputeDB._SALES_CLASSIFICATION_CASE`, `src/connectcompute/database.py:1296`, copied verbatim into the source SQL as `roundup_class`) says `OTHER` → `OTHER`;
  3. the roundup's rule says `EQUIPMENT` → `EQUIPMENT`;
  4. the normalized item code is a **part code**, `^(?:[89]-|[0-9]-AC)` (gun parts, machine parts, arc-shield and leg accessories; about 3,500 lines the roundup counts as studs) → `EQUIPMENT`;
  5. otherwise `STUD`.
- **Equipment group** of an `EQUIPMENT` line: `MAIN` (catalogue type `MACHINE` or `GUN`), `AUTOMATION` (`WELD HEAD` or `FEEDER BOWL`), else `ACCESSORY` (not a catalogued model). The three always sum to the equipment category.
- **Catalogue** = the equipment catalogue plus six resale welders.
  - Equipment catalogue: `load_equipment_sage_map(os.getenv("EQUIPMENT_CONFIG_PATH", DEFAULT_EQUIPMENT_CONFIG_PATH))` from `src/connectcompute/equipment_config.py`, unchanged: the 8080 file v1's unit counts use. (Laragon's copy lacks `FUSION_OLD`, which history needs.) It already maps `5-DAVARCGRIZZLY600` / `1000` to `FUSION 600` / `FUSION 1000`.
  - `sales_rules.RESALE_WELDERS`, all type `MACHINE`: `5-HYB500054PIN` → `HYBROCO PIN`, `5-HYB500054STUD` → `HYBROCO STUD`, `5-HYB500054XL` → `HYBROCO XL`, `5-DAVGRIZZLY` → `GRIZZLY`, `5-DAVGRIZZLYPRO` → `GRIZZLY PRO`, `5-DAVGRIZZLYMAX` → `GRIZZLY MAX`. The equipment catalogue wins if it ever lists one of these codes. (There are no Cox machine codes; "COX PART#" appears only in stud descriptions.)
- **Versus last year:** a day or a week compares with the same weekdays 364 days earlier (`basis: "sameWeekdays"`); a month, quarter, year or `total` range compares with the same calendar dates a year earlier, 29 Feb → 28 Feb (`basis: "sameDates"`).
- **Money** is `DECIMAL` end to end in compute (never `float`); the API returns numbers rounded to 2 places. Tests use made-up figures. Never log or print real dollar values; live checks print `equal` / `differs` and counts only.
- **v1 is untouched:** jobs `sage_daily` and `equipment_sold`, their tables and FastAPI `/v1` keep running unchanged.
- **Read-only at the source:** `SourceDB._pg()` already opens `iwt_post` read-only. No write to PostgreSQL or `iwt_db`.
- Never run `main.py` beside the managed services; restart only through `curl -X POST http://127.0.0.1:3000/ops/api/actions/python/{compute|fastapi}/restart`.
- **Task 7's gate (owner, 2026-11-13):** creating four tables in live `iwt_compute`, merging to `main` in both repos and restarting are approved **if** the final review has no open Critical or Important finding **and** `tools.sales_check` reports 0 differences. A business-hours restart is acceptable. Otherwise stop and ask.
- Commits end with `Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>`.

**Owner decisions (2026-11-13):** breakdowns by customer, by item, and quotes by customer; open-order value is out; history from 2015; no targets; equipment dollars split into main equipment, accessories and automation; Hybroco and Grizzly welders are main equipment under their own model names; every 8-, 9- and AC code is an accessory, so stud and equipment figures differ from the roundup email while day totals stay equal; history follows Sage (no record of old totals); versus last year matches weekdays for a day and a week; built natively with one final review.

## Review Focus

1. **An order re-dated in Sage during the day** moves to its new day; it is never counted on both. Test in Task 4.
2. **A credit line** (negative amount or quantity) subtracts from dollars and units. Tests in Tasks 2 and 5.
3. **An order with no lines** (620 exist since 2015) counts as one order worth 0. Tests in Tasks 4 and 5.
4. **An item code with stray spaces or lower case** (`"1-EQ500009CI - T"`) matches its catalogue entry. Test in Task 2.
5. **A period with no sales** is a row of zeros, and a prior-year base of zero gives a `null` change, not an error or a made-up 100%. Tests in Task 6.

---

### Task 1: Framework for a compute-owned PostgreSQL slice (compute)

**Files:**
- Modify: `src/connectcompute/v2/drift.py`, `src/connectcompute/v2/PORTS.toml` (header comment only), `src/connectcompute/v2/store.py`
- Modify: `tests/v2/conftest.py`, `tests/v2/memstore.py`, `tests/v2/test_ports.py`, `tests/v2/test_source_sql.py`, `tests/v2/test_store.py`

**Interfaces:**
- Produces: `drift.Owned(v2: str, reference: str, tables: tuple[str, ...], endpoints: tuple[str, ...])`, `drift.load_owned(path: Path = PORTS_PATH) -> list[Owned]` (reads `[[owned]]` entries; `load_ports` still reads only `[[port]]`).
- Produces: `Store.replace_range(day_column: str, first: date, last: date, tables: dict[str, list[dict[str, Any]]]) -> int` and the same method on `MemStore`.
- Produces: `tests.v2.conftest.IWT_POST` (`DBConfig(host="pg.test", port=5432, user="u", password="p", database="iwt_post")`); the `server` fixture also patches `psycopg2.connect` to return `srv.conn(kwargs["dbname"])`.
- Produces: `test_source_sql.Case.pg_results: list[list[dict[str, Any]]]`; cases are built as `case.cls(IWT_DB, IWT_POST)`; `_render` adds `[iwt_post]` statements after the `[iwt_db]` ones.

- [ ] **Step 1: Write the failing tests**

`tests/v2/test_ports.py`: replace the body of `test_every_source_method_has_a_port_entry_and_vice_versa` and add one test.

```python
def test_every_source_method_is_ported_or_owned_and_vice_versa() -> None:
    ported = {p.v2 for p in drift.load_ports()}
    owned = {o.v2 for o in drift.load_owned()}
    assert not ported & owned, f"both ported and owned: {sorted(ported & owned)}"
    methods = _source_methods()
    assert methods == ported | owned, (
        f"no PORTS entry: {sorted(methods - ported - owned)}; stale: {sorted((ported | owned) - methods)}"
    )


def test_owned_entries_say_what_they_follow(tmp_path: Path) -> None:
    path = tmp_path / "PORTS.toml"
    path.write_text(
        '[[owned]]\nv2 = "sales.orders"\nreference = "pull_roundup.php"\ntables = ["sales_orders"]\n'
        'endpoints = ["/v2/sales/totals"]\n',
        encoding="utf-8",
    )
    assert drift.load_owned(path) == [
        drift.Owned(v2="sales.orders", reference="pull_roundup.php", tables=("sales_orders",), endpoints=("/v2/sales/totals",))
    ]
    assert drift.load_ports(path) == []
    for entry in drift.load_owned():
        assert entry.reference and entry.tables, entry.v2
```

`tests/v2/test_store.py`: add, using the file's existing `probe_table` fixture (read how `test_replace_day_is_one_transaction` builds rows and reads `server.statements("iwt_compute")`, and follow it).

```python
def test_replace_range_deletes_the_range_then_upserts_in_one_transaction(store, server, probe_table) -> None:
    # rows for two days inside [first, last]; day_column is a registered, non-key column of the probe
    # asserts, in order: one DELETE "... WHERE <day_column> >= %s AND <day_column> <= %s" with (first, last);
    # one executemany whose SQL contains "ON DUPLICATE KEY UPDATE"; both inside a single transaction
    # (same begin/commit evidence test_replace_day_is_one_transaction checks).


def test_replace_range_rejects_a_row_outside_the_range_and_an_unknown_column(store, probe_table) -> None:
    # a row dated last + 1 day -> ValueError naming the table; day_column "nope" -> ValueError
```

If the probe table has no date column that is not a key, register a second probe in the fixture with `keys=("id",)`, `columns=("day", "v")`.

`tests/v2/test_source_sql.py`: add a guard test that existing snapshots do not change.

```python
def test_render_shows_postgres_statements_after_mysql_ones(server: FakeServer) -> None:
    server.conn("iwt_db").log.append(("execute", "SELECT 1", None))
    server.conn("iwt_post").log.append(("set_session", {"readonly": True}, None))
    server.conn("iwt_post").log.append(("execute", "SELECT 2", (1,)))
    text = _render(server, [])
    assert text.index("[iwt_db] execute\nSELECT 1") < text.index("[iwt_post] execute\nSELECT 2")
    assert "set_session" not in text
```

- [ ] **Step 2: Run them to see them fail**

Run: `E:\connectCompute\venv\Scripts\python.exe -m pytest tests/v2/test_ports.py tests/v2/test_store.py tests/v2/test_source_sql.py -q`
Expected: FAIL: `module 'drift' has no attribute 'load_owned'`, `Store has no attribute 'replace_range'`, and the render test missing `[iwt_post]`.

- [ ] **Step 3: Implement**

- `drift.py`: `Owned` (frozen dataclass) and `load_owned`, reading `data.get("owned", [])`.
- `PORTS.toml` header: add a paragraph. `[[owned]]` is a source method compute owns outright (no Core API origin): `v2`, `reference` (the page or job its figures must agree with), `tables`, `endpoints`. Drift does not check it.
- `Store.replace_range`: `day_column` must be in `spec.keys + spec.columns` for every table; every row's `day_column` value must satisfy `first <= value <= last`; rows must carry every registered column (same `missing` check as `replace_days`). In one `self.db.transaction()`: per table `DELETE FROM {table} WHERE {day_column} >= %s AND {day_column} <= %s`, then, if rows, the **upsert-form** insert `upsert()` builds (`ON DUPLICATE KEY UPDATE`), because a row moved into the range still exists under its key outside it. Returns rows written.
- `MemStore.replace_range`: drop rows whose `day_column` is in the range, then `upsert`.
- `conftest.server`: `monkeypatch.setattr(psycopg2, "connect", ...)` recording `kwargs` in `srv.connects`.
- `test_source_sql`: `Case.pg_results` default empty; set `server.conn("iwt_post").results`; build with `(IWT_DB, IWT_POST)`; `_render` loops `("iwt_db", "iwt_post")` over `execute` / `executemany` entries only.

- [ ] **Step 4: Run the gates**

Run: `E:\connectCompute\venv\Scripts\python.exe -m pytest -q`
Expected: all pass (392 + the new tests); no file under `tests/snapshots/v2_sql/` changed (`git status --short tests/snapshots` prints nothing).
Run: `-m ruff check .`, `-m ruff format --check .`, `-m mypy`. Expected: clean.

- [ ] **Step 5: Commit**

```bash
git add src/connectcompute/v2/drift.py src/connectcompute/v2/PORTS.toml src/connectcompute/v2/store.py tests/v2
git commit -m "v2: compute-owned sources, a PostgreSQL fake, Store.replace_range"
```

---

### Task 2: Sales tables and line rules (compute)

**Files:**
- Modify: `sql/iwt_compute_schema.sql` (new section after Equipment), `src/connectcompute/v2/store.py` (`TABLES`)
- Create: `src/connectcompute/v2/jobs/sales_rules.py`
- Test: `tests/v2/test_sales_rules.py`

**Interfaces:**
- Produces, in `sales_rules`:
  - `HISTORY_START = date(2015, 1, 1)`, `QUOTES_COMPLETE_FROM = date(2026, 4, 1)`
  - `Catalogue = dict[str, tuple[str, str]]` (normalized Sage code → `(equip_type, model)`)
  - `RESALE_WELDERS: Catalogue` (the six codes in the Global Constraints), `PART_CODE = re.compile(r"^(?:[89]-|[0-9]-AC)")`
  - `load_equipment_catalogue() -> Catalogue` (the equipment catalogue file only; what v1 counts units for)
  - `load_catalogue() -> Catalogue` (`{**RESALE_WELDERS, **load_equipment_catalogue()}`)
  - `normalize_item(raw: str | None) -> str` (upper case, all whitespace removed; `None` → `""`)
  - `LineClass(category: str, equip_group: str | None, equip_type: str | None, model: str | None)` (frozen dataclass)
  - `classify(item_id: str, roundup_class: str, catalogue: Catalogue) -> LineClass` (`item_id` already normalized)
  - `line_row(line: dict[str, Any], catalogue: Catalogue, loaded_at: datetime, run_id: int) -> dict[str, Any]`
  - `order_row(order: dict[str, Any], lines: list[dict[str, Any]], loaded_at: datetime, run_id: int) -> dict[str, Any]` (`lines` are that order's `line_row` results)
  - `quote_row(quote: dict[str, Any], loaded_at: datetime, run_id: int) -> dict[str, Any]`
  - `customer_row(customer: dict[str, Any], loaded_at: datetime, run_id: int) -> dict[str, Any]`
- Source row shapes these consume are fixed in Task 3's Interfaces.

**Schema** (append to `sql/iwt_compute_schema.sql`; `TABLES` gets the same keys and columns, in this order):

```sql
-- =============================================================================
-- Sales (phase 3). Compute owns this definition: the Core API has no sales
-- logic. Booked orders, lines, quotes and customers copied from the Sage feed
-- in PostgreSQL (iwt_post); see [[owned]] in v2/PORTS.toml. "Sold" = booked by
-- order_date. Rows follow Sage: sales_reconcile reloads everything from
-- 2015-01-01 each night, so an order edited or deleted in Sage changes or
-- leaves here too. category / equip_group are stamped at load
-- (v2/jobs/sales_rules.py). FastAPI sums these rows; there is no rollup table.
-- Quotes are complete from 2026-04-01 only.
-- =============================================================================
CREATE TABLE IF NOT EXISTS sales_orders (
    order_number    VARCHAR(20)   NOT NULL,
    order_date      DATE          NOT NULL,
    customer_id     VARCHAR(40)   NOT NULL,
    customer_name   VARCHAR(100)  NOT NULL,
    customer_po     VARCHAR(60)   NULL,
    is_closed       TINYINT(1)    NOT NULL,
    line_count      INT           NOT NULL,
    amount          DECIMAL(14,2) NOT NULL,   -- sum of its lines; 0 with none
    source_saved_at DATETIME      NULL,       -- Sage last_saved_at
    loaded_at       DATETIME      NOT NULL,
    run_id          BIGINT        NOT NULL,
    PRIMARY KEY (order_number),
    KEY idx_sales_orders_date (order_date),
    KEY idx_sales_orders_customer (customer_id, order_date)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS sales_order_lines (
    line_id      VARCHAR(40)   NOT NULL,      -- Sage sales_order_line_id
    order_number VARCHAR(20)   NOT NULL,
    order_date   DATE          NOT NULL,
    customer_id  VARCHAR(40)   NOT NULL,
    item_id      VARCHAR(40)   NOT NULL,      -- upper case, whitespace removed
    description  VARCHAR(255)  NULL,
    quantity     DECIMAL(14,4) NOT NULL,      -- quantity_ordered; credits are negative
    unit_price   DECIMAL(14,4) NULL,
    amount       DECIMAL(14,2) NOT NULL,
    category     VARCHAR(10)   NOT NULL,      -- STUD | EQUIPMENT | OTHER
    equip_group  VARCHAR(12)   NULL,          -- MAIN | ACCESSORY | AUTOMATION (EQUIPMENT lines only)
    equip_type   VARCHAR(20)   NULL,          -- catalogue type, catalogued lines only
    model        VARCHAR(45)   NULL,
    loaded_at    DATETIME      NOT NULL,
    run_id       BIGINT        NOT NULL,
    PRIMARY KEY (line_id),
    KEY idx_sales_lines_date (order_date, category),
    KEY idx_sales_lines_order (order_number),
    KEY idx_sales_lines_item (item_id, order_date),
    KEY idx_sales_lines_customer (customer_id, order_date)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS sales_quotes (
    quote_number    VARCHAR(20)   NOT NULL,
    quote_date      DATE          NOT NULL,
    customer_id     VARCHAR(40)   NOT NULL,
    customer_name   VARCHAR(100)  NOT NULL,
    customer_po     VARCHAR(60)   NULL,
    amount          DECIMAL(14,2) NOT NULL,
    source_saved_at DATETIME      NULL,
    loaded_at       DATETIME      NOT NULL,
    run_id          BIGINT        NOT NULL,
    PRIMARY KEY (quote_number),
    KEY idx_sales_quotes_date (quote_date),
    KEY idx_sales_quotes_customer (customer_id, quote_date)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS sales_customers (
    customer_id VARCHAR(40)  NOT NULL,
    name        VARCHAR(100) NOT NULL,        -- the customer's current Sage name
    loaded_at   DATETIME     NOT NULL,
    run_id      BIGINT       NOT NULL,
    PRIMARY KEY (customer_id)
) ENGINE=InnoDB;
```

- [ ] **Step 1: Write the failing tests** (`tests/v2/test_sales_rules.py`)

```python
from datetime import date, datetime
from decimal import Decimal

import pytest

from src.connectcompute.v2.jobs import sales_rules as rules

CAT = {
    "1-IWT500054Q4": ("MACHINE", "QUICKSHOT"),
    "1-EQ500009CI-T": ("GUN", "CI"),
    "1-EQ500049": ("WELD HEAD", "WH1"),
    "1-EQ500050": ("FEEDER BOWL", "FB1"),
    "5-DAVARCGRIZZLY600": ("MACHINE", "FUSION 600"),
}
AT = datetime(2026, 11, 13, 10, 18)


@pytest.mark.parametrize(
    ("item", "roundup", "want"),
    [
        ("1-IWT500054Q4", "EQUIPMENT", ("EQUIPMENT", "MAIN", "MACHINE", "QUICKSHOT")),
        ("1-EQ500009CI-T", "EQUIPMENT", ("EQUIPMENT", "MAIN", "GUN", "CI")),
        ("1-EQ500049", "EQUIPMENT", ("EQUIPMENT", "AUTOMATION", "WELD HEAD", "WH1")),
        ("1-EQ500050", "EQUIPMENT", ("EQUIPMENT", "AUTOMATION", "FEEDER BOWL", "FB1")),
        ("1-CH100200", "EQUIPMENT", ("EQUIPMENT", "ACCESSORY", None, None)),  # a chuck: equipment category, no model
        ("5-DAVARCGRIZZLY600", "STUD", ("EQUIPMENT", "MAIN", "MACHINE", "FUSION 600")),  # catalogue beats the prefix rule
        ("9-LYNX4.CTRL", "STUD", ("EQUIPMENT", "ACCESSORY", None, None)),  # a machine part the roundup calls a stud
        ("8-36455G", "STUD", ("EQUIPMENT", "ACCESSORY", None, None)),  # a gun part
        ("1-AC000287", "STUD", ("EQUIPMENT", "ACCESSORY", None, None)),  # an arc shield grip
        ("1-ACCH050", "STUD", ("EQUIPMENT", "ACCESSORY", None, None)),
        ("1-CDA004105", "STUD", ("STUD", None, None, None)),  # "CDA", not "AC"
        ("2-CD1420", "STUD", ("STUD", None, None, None)),
        ("5-WIRETIE-BLK", "STUD", ("STUD", None, None, None)),
        ("TRACKING", "OTHER", ("OTHER", None, None, None)),
        ("9-FREIGHTSHIPPING", "OTHER", ("OTHER", None, None, None)),  # OTHER beats the part-code rule
    ],
)
def test_classify(item: str, roundup: str, want: tuple) -> None:
    c = rules.classify(item, roundup, CAT)
    assert (c.category, c.equip_group, c.equip_type, c.model) == want


def test_resale_welders_are_main_equipment_under_their_own_model_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rules, "load_equipment_catalogue", lambda: {"5-DAVGRIZZLY": ("MACHINE", "FROM THE FILE")})
    cat = rules.load_catalogue()
    assert cat["5-HYB500054PIN"] == ("MACHINE", "HYBROCO PIN")
    assert cat["5-HYB500054STUD"] == ("MACHINE", "HYBROCO STUD")
    assert cat["5-HYB500054XL"] == ("MACHINE", "HYBROCO XL")
    assert cat["5-DAVGRIZZLYPRO"] == ("MACHINE", "GRIZZLY PRO")
    assert cat["5-DAVGRIZZLYMAX"] == ("MACHINE", "GRIZZLY MAX")
    assert cat["5-DAVGRIZZLY"] == ("MACHINE", "FROM THE FILE")  # the equipment catalogue wins
    assert len(rules.RESALE_WELDERS) == 6
    c = rules.classify("5-HYB500054PIN", "EQUIPMENT", cat)
    assert (c.category, c.equip_group, c.model) == ("EQUIPMENT", "MAIN", "HYBROCO PIN")


def test_normalize_item_strips_every_space_and_upper_cases() -> None:
    assert rules.normalize_item("1-EQ500009Ci - T ") == "1-EQ500009CI-T"
    assert rules.normalize_item(None) == ""


def test_line_row_classifies_the_normalized_item_and_keeps_money_exact() -> None:
    row = rules.line_row(
        {
            "line_id": "L-1", "order_number": "123456", "order_date": date(2026, 11, 12), "customer_id": "ACME",
            "item_id": "1-EQ500009Ci - T", "description": None, "quantity_ordered": Decimal("-1.0000"),
            "unit_price": Decimal("1500.0000"), "amount": Decimal("-1500.00"), "roundup_class": "EQUIPMENT",
        },
        CAT, AT, 7,
    )
    assert row == {
        "line_id": "L-1", "order_number": "123456", "order_date": date(2026, 11, 12), "customer_id": "ACME",
        "item_id": "1-EQ500009CI-T", "description": None, "quantity": Decimal("-1.0000"),
        "unit_price": Decimal("1500.0000"), "amount": Decimal("-1500.00"), "category": "EQUIPMENT",
        "equip_group": "MAIN", "equip_type": "GUN", "model": "CI", "loaded_at": AT, "run_id": 7,
    }
    assert isinstance(row["amount"], Decimal)


def test_order_row_sums_its_lines_and_an_order_without_lines_is_zero() -> None:
    order = {
        "order_number": "123456", "order_date": date(2026, 11, 12), "customer_id": "ACME", "customer_name": "Acme Co",
        "customer_po": None, "is_closed": False, "last_saved_at": datetime(2026, 11, 12, 9, 5),
    }
    lines = [{"amount": Decimal("100.10")}, {"amount": Decimal("-0.10")}]
    row = rules.order_row(order, lines, AT, 7)
    assert (row["amount"], row["line_count"], row["is_closed"]) == (Decimal("100.00"), 2, 0)
    assert row["source_saved_at"] == datetime(2026, 11, 12, 9, 5)
    assert rules.order_row(order, [], AT, 7)["amount"] == Decimal("0.00")
    assert rules.order_row(order, [], AT, 7)["line_count"] == 0


def test_quote_row_treats_a_missing_total_as_zero_and_customer_row_trims() -> None:
    q = rules.quote_row(
        {"quote_number": "Q1", "quote_date": date(2026, 11, 12), "customer_id": "ACME", "customer_name": "Acme Co",
         "customer_po": None, "total_amount": None, "last_saved_at": None},
        AT, 7,
    )
    assert q["amount"] == Decimal("0.00") and q["source_saved_at"] is None
    assert rules.customer_row({"customer_id": "ACME ", "name": " Acme Co "}, AT, 7) == {
        "customer_id": "ACME", "name": "Acme Co", "loaded_at": AT, "run_id": 7,
    }
```

- [ ] **Step 2: Run to see them fail**

Run: `-m pytest tests/v2/test_sales_rules.py -q`
Expected: FAIL at import: `cannot import name 'sales_rules'`.

- [ ] **Step 3: Implement `sales_rules.py`, add the schema section and the four `TABLES` entries**

Every string from the source is passed through `.strip()` only where the test shows it (`customer_row`); `customer_id` on orders, lines and quotes is stored as given (it is never blank at the source). `None` customer fields become `""` (the columns are NOT NULL). `order_row` sets `is_closed` to `int(bool(...))`. `load_equipment_catalogue` calls `load_equipment_sage_map` with the env path, as the Global Constraints say; `load_catalogue` calls it through the module (`load_equipment_catalogue()`), so a test can replace it.

- [ ] **Step 4: Run the gates**

Run: `-m pytest -q` (includes `test_every_registered_table_is_in_the_schema_file`). Expected: all pass. `ruff`, `ruff format --check`, `mypy`: clean.

- [ ] **Step 5: Commit**

```bash
git add sql/iwt_compute_schema.sql src/connectcompute/v2/store.py src/connectcompute/v2/jobs/sales_rules.py tests/v2/test_sales_rules.py
git commit -m "v2 sales: tables and line rules (category, equipment group)"
```

---

### Task 3: `SalesSource` (compute)

**Files:**
- Create: `src/connectcompute/v2/sources/sales.py`
- Modify: `src/connectcompute/v2/PORTS.toml` (six `[[owned]]` entries), `tests/v2/test_source_sql.py` (six cases)
- Create (generated): `tests/snapshots/v2_sql/sales.*.txt`

**Interfaces:**
- Produces `class SalesSource(SourceDB)`, every method through `self.pg_query()`:
  - `orders(date_from: date, date_to: date) -> list[dict[str, Any]]`: keys `order_number, order_date, customer_id, customer_name, customer_po, is_closed, last_saved_at`
  - `order_lines(date_from: date, date_to: date) -> list[dict[str, Any]]`: keys `line_id, order_number, order_date, customer_id, item_id, description, quantity_ordered, unit_price, amount, roundup_class`
  - `changed_order_days(since: datetime, not_before: date) -> list[date]`
  - `quotes(date_from: date, date_to: date) -> list[dict[str, Any]]`: keys `quote_number, quote_date, customer_id, customer_name, customer_po, total_amount, last_saved_at`
  - `changed_quote_days(since: datetime, not_before: date) -> list[date]`
  - `customers() -> list[dict[str, Any]]`: keys `customer_id, name`

**SQL** (this is the definition; paste as written):

```sql
-- orders
SELECT o.order_number, o.order_date, o.customer_id, o.customer_name, o.customer_po, o.is_closed, o.last_saved_at
FROM orders.sage_sales_orders o
WHERE o.is_quote = FALSE AND o.order_date >= %s AND o.order_date <= %s
ORDER BY o.order_number

-- order_lines  (the CASE is ComputeDB._SALES_CLASSIFICATION_CASE, verbatim)
SELECT sol.sales_order_line_id AS line_id, sso.order_number, sso.order_date, sso.customer_id,
       sol.item_id, sol.description, sol.quantity_ordered, sol.unit_price, sol.amount,
       CASE
           WHEN sol.item_id !~ '^[0-9]-'
                OR sol.item_id IN ('TRACKING', '1-IWT100001', 'FLAT RATE SHIPPING')
                OR sol.item_id ~* 'shipping' THEN 'OTHER'
           WHEN sol.item_id ~* '^[0-9]-(IWT|EQ|CH|HYB|IW|EP)' THEN 'EQUIPMENT'
           ELSE 'STUD'
       END AS roundup_class
FROM orders.sage_order_lines sol
INNER JOIN orders.sage_sales_orders sso ON sso.id = sol.sales_order_id
WHERE sso.is_quote = FALSE AND sso.order_date >= %s AND sso.order_date <= %s
ORDER BY sol.sales_order_line_id

-- changed_order_days
SELECT DISTINCT o.order_date
FROM orders.sage_sales_orders o
WHERE o.is_quote = FALSE AND o.last_saved_at >= %s AND o.order_date >= %s
ORDER BY o.order_date

-- quotes
SELECT q.quote_number, q.quote_date, q.customer_id, q.customer_name, q.customer_po, q.total_amount, q.last_saved_at
FROM quotes.sage_quotes q
WHERE q.quote_date >= %s AND q.quote_date <= %s
ORDER BY q.quote_number

-- changed_quote_days
SELECT DISTINCT q.quote_date FROM quotes.sage_quotes q
WHERE q.last_saved_at >= %s AND q.quote_date >= %s
ORDER BY q.quote_date

-- customers
SELECT c.customer_id, c.name FROM customers.sage_customers c ORDER BY c.customer_id
```

- [ ] **Step 1: Add the six cases to `CASES`** in `tests/v2/test_source_sql.py` (`"sales.orders"`, `"sales.order_lines"`, `"sales.changed_order_days"`, `"sales.quotes"`, `"sales.changed_quote_days"`, `"sales.customers"`), each with `args` and one `pg_results` row set using made-up values: for `order_lines` one catalogued line, one line with `description=None` and one credit; for the two `changed_*` cases rows shaped `{"order_date": date(...)}` / `{"quote_date": date(...)}` so the returned list of dates is pinned.

- [ ] **Step 2: Run to see them fail**

Run: `-m pytest tests/v2/test_source_sql.py tests/v2/test_ports.py -q`
Expected: FAIL: `cannot import name 'SalesSource'`.

- [ ] **Step 3: Implement `sources/sales.py`** (each docstring names what the method must agree with) and add the six `[[owned]]` entries:

```toml
[[owned]]
v2 = "sales.order_lines"
reference = "e:/xampp/htdocs/REPORTS/roundup/pull_roundup.php (sales total and order counts; roundup_class is its STUD/EQUIPMENT/OTHER rule, which sales_rules widens on purpose); v1 jobs sage_daily and equipment_sold (units by catalogued item)"
tables = ["sales_order_lines", "sales_orders"]
endpoints = ["/v2/sales/summary", "/v2/sales/totals", "/v2/sales/customers", "/v2/sales/items", "/v2/sales/equipment", "/v2/sales/lines"]
```

`sales.orders` (tables `sales_orders`; adds `/v2/sales/orders`), `sales.changed_order_days` (same tables as `order_lines`), `sales.quotes` and `sales.changed_quote_days` (reference: `pull_roundup.php` quotes total; table `sales_quotes`; endpoints `/v2/sales/quotes`, `/v2/sales/quotes/totals`, `/v2/sales/summary`, `/v2/sales/totals`), `sales.customers` (reference: Sage customer list; table `sales_customers`; endpoint `/v2/sales/customers`).

- [ ] **Step 4: Generate the snapshots and review them like code**

Run (PowerShell): `$env:UPDATE_SNAPSHOTS = '1'; E:\connectCompute\venv\Scripts\python.exe -m pytest tests/v2/test_source_sql.py -q; Remove-Item Env:UPDATE_SNAPSHOTS`
Then: `git status --short tests/snapshots/v2_sql`
Expected: exactly six new `sales.*.txt` files, no modified equipment snapshot. Read each: the SQL equals the block above and every statement is tagged `[iwt_post]`.

- [ ] **Step 5: Run the gates.** `-m pytest -q`, ruff, format, mypy. Expected: all clean.

- [ ] **Step 6: Commit**

```bash
git add src/connectcompute/v2/sources/sales.py src/connectcompute/v2/PORTS.toml tests/v2/test_source_sql.py tests/snapshots/v2_sql
git commit -m "v2 sales: SalesSource over the Sage feed, owned by compute"
```

---

### Task 4: Jobs `sales_today` and `sales_reconcile` (compute)

**Files:**
- Create: `src/connectcompute/v2/jobs/sales.py`
- Modify: `src/connectcompute/v2/jobs/__init__.py` (append both to `V2_JOBS`, with comments in the file's style)
- Test: `tests/v2/test_sales_jobs.py`

**Interfaces:**
- Consumes: `SalesSource` (Task 3), `sales_rules` (Task 2), `Store.replace_range`, `Store.upsert`, `Store.select`, `Store.max_of`, `Store.delete_keys`, `tiers.in_batch_window`.
- Produces:
  - `MAX_INTRADAY_DAYS = 31`, `SAVED_MARGIN = timedelta(minutes=15)`
  - `load_orders(store: Store, src: SalesSource, first: date, last: date, catalogue: Catalogue, loaded_at: datetime, run_id: int) -> int`: one `replace_range("order_date", first, last, {"sales_orders": ..., "sales_order_lines": ...})`
  - `load_quotes(store: Store, src: SalesSource, first: date, last: date, loaded_at: datetime, run_id: int) -> int`: `replace_range("quote_date", ...)` on `sales_quotes`
  - `load_customers(store: Store, src: SalesSource, loaded_at: datetime, run_id: int) -> int`: upsert all, then `delete_keys` for stored ids the source no longer has
  - `class SalesTodayJob(V2Job)`: `JOB_NAME = "sales_today"`, `TIER = Tier.INTRADAY`, `INTERVAL_SECONDS = 3600`, `HOURLY_MINUTE = 18` (after Node's Sage syncs at :05 and :10 and v1's jobs at :14 and :16), `TIMEOUT_SECONDS = 30`
  - `class SalesReconcileJob(V2Job)`: `JOB_NAME = "sales_reconcile"`, `TIER = Tier.OVERNIGHT`, `NIGHTLY_TIMES = ("19:44",)`, `TIMEOUT_SECONDS = 900`, `CATCH_UP_ON_STARTUP = True`

**Behaviour:**
- `load_orders` reads `src.orders` and `src.order_lines` for the range, builds `line_row`s, groups them by `order_number`, builds one `order_row` per order (orders with no lines included). A line whose order is not in the orders read is dropped (it cannot happen with one consistent source; the two reads are separate statements, so guard it).
- `SalesTodayJob.run`: `today = ctx.now().date()`. Days to reload = `{today}` plus, when `store.max_of("sales_orders", "source_saved_at")` is not `None`, `src.changed_order_days(mark - SAVED_MARGIN, HISTORY_START)`, keeping days `<= today`. If more than `MAX_INTRADAY_DAYS` days, keep the newest `MAX_INTRADAY_DAYS`, always including today, and `logger.warning` how many were left to the nightly reload. `load_orders(day, day)` per day. The same for quotes with `sales_quotes.source_saved_at` and `changed_quote_days`. No customer load. Returns rows written.
- `SalesReconcileJob.run`: if `not in_batch_window(ctx.now())` (a startup catch-up in business hours) and `store.max_of("sales_orders", "order_date") is not None`, log and return 0: the slice is loaded and the nightly run will reconcile it. Otherwise `load_orders(HISTORY_START, today)`, `load_quotes(HISTORY_START, today)`, `load_customers`. Returns rows written.
- No backfill loader is registered: the nightly reload from `HISTORY_START` is the backfill.

- [ ] **Step 1: Write the failing tests** (`tests/v2/test_sales_jobs.py`)

Build a `FakeSalesSource(SalesSource)` whose `__init__` takes lists `orders`, `lines`, `quotes`, `customers` and overrides the six methods: range methods filter the lists by date; `changed_*_days` return the distinct dates of rows whose `last_saved_at >= since` and date `>= not_before`, and append `(since, not_before)` to `self.calls`. Use `MemStore`, `V2Context(source=fake, store=mem, now=lambda: NOW)`, and monkeypatch `sales_rules.load_catalogue` to return a small catalogue (the jobs must call it through the module, `sales_rules.load_catalogue()`, so the patch takes). `NOW = datetime(2026, 11, 13, 10, 18)` (a Friday in business hours); `NIGHT = datetime(2026, 11, 13, 19, 44)`.

```python
def test_reconcile_loads_orders_lines_quotes_and_customers(...):
    # 3 orders (one with no lines, one with a catalogued machine + a chuck, one stud order with a credit line),
    # 2 quotes, 2 customers
    # sales_orders: 3 rows; the no-line order has amount Decimal("0.00"), line_count 0
    # every order's amount == sum of its sales_order_lines amounts
    # the machine line: category EQUIPMENT, equip_group MAIN; the chuck: ACCESSORY; the credit keeps its sign
    # sales_quotes 2 rows, sales_customers 2 rows; return value == total rows written

def test_reconcile_twice_gives_the_same_rows(...):                      # mem.rows(t) equal for all four tables
def test_reconcile_drops_an_order_deleted_at_the_source(...):           # the order and its lines are gone
def test_reconcile_drops_a_customer_removed_at_the_source(...):

def test_redated_order_moves_instead_of_counting_twice(...):
    # night 1: order 111 dated 2026-11-10 with one line. Source then re-dates it to 2026-11-13 (last_saved_at 10:01).
    # SalesTodayJob at NOW: exactly one sales_orders row for 111, dated 2026-11-13; its line dated 2026-11-13

def test_today_reloads_today_and_the_days_changed_since_the_mark(...):
    # stored mark 2026-11-13 09:05; an order dated 2026-11-03 edited at 09:30 (amount 50 -> 75)
    # after the run that order's amount is 75; fake.calls[0] == (datetime(2026, 11, 13, 8, 50), date(2015, 1, 1))

def test_today_on_an_empty_store_loads_only_today(...):                 # no changed_*_days call at all
def test_today_never_loads_more_than_31_days(...):
    # 40 distinct changed days -> rows for the newest 30 changed days plus today only; a WARNING naming 10 days left (caplog)

def test_today_ignores_a_changed_day_in_the_future(...):                # an order dated tomorrow is not loaded

def test_startup_catch_up_fills_an_empty_slice_in_business_hours(...):  # empty store at NOW -> full load
def test_startup_catch_up_leaves_a_loaded_slice_alone_in_business_hours(...):
    # store already has an order; source has a second, older one; at NOW returns 0 and writes nothing;
    # at NIGHT the same job loads it
```

- [ ] **Step 2: Run to see them fail.** `-m pytest tests/v2/test_sales_jobs.py -q`. Expected: FAIL: `cannot import name 'sales'`.

- [ ] **Step 3: Implement `jobs/sales.py` and register both jobs.** Jobs hold no SQL and take time only from `ctx.now()`; the source is `ctx.source_as(SalesSource)`.

- [ ] **Step 4: Run the gates.** `-m pytest -q` (covers `test_every_registered_v2_job_fits_its_tier` and the published-schedule test), ruff, format, mypy. Expected: all clean.

- [ ] **Step 5: Commit**

```bash
git add src/connectcompute/v2/jobs/sales.py src/connectcompute/v2/jobs/__init__.py tests/v2/test_sales_jobs.py
git commit -m "v2 sales: hourly sales_today and nightly sales_reconcile from 2015"
```

---

### Task 5: `tools/sales_check.py`, the match against v1 (compute)

**Files:**
- Create: `tools/sales_check.py`
- Test: `tests/v2/test_sales_check.py`

**Interfaces:**
- Consumes: `SalesSource`, `sales_rules`.
- Produces:
  - `day_figures(orders, lines, quotes) -> dict[date, dict[str, Any]]` where `lines` are **source** lines (they carry `roundup_class`); per day: `sales_total`, `sales_orders`, `stud_value`, `stud_orders`, `equip_value`, `equip_orders`, `other_value`, `quotes_total` (the `compute_sage_daily` column names; the split uses `roundup_class`, v1's own rule, so it must equal v1 with no exception; `*_orders` = distinct orders having a line of that class; `sales_orders` = every order that day).
  - `unit_figures(lines, equipment_catalogue) -> dict[tuple[date, str], Decimal]`: units per `(order_date, normalized item)` over source lines whose item is in the **equipment** catalogue (v1's scope; the six resale welders are not in v1).
  - `reclassified(lines, catalogue) -> dict[str, int]`: how many source lines v2 files differently from the roundup, by reason: `catalogue` (catalogued, roundup class not `EQUIPMENT`) and `part_code` (roundup `STUD`, v2 `EQUIPMENT`). Any other difference between `classify(...).category` and `roundup_class` is counted under `unexplained`.
  - `compare(v2_days, v1_days, v2_units, v1_units) -> list[str]`: one line per differing day and field, **naming the day and field only, never an amount**. No day is exempt.
  - `main(argv=None, ctx=None) -> int`: `--from` (default Jan 1 of this year), `--to` (default yesterday). Reads the source for the range (no store, no write), reads v1's `iwt_db.compute_sage_daily` and `compute_equipment_sold_daily` through `ctx.source.db.query`, prints `sales_check: N days compared, M differences`, the difference lines, then `reclassified on purpose: catalogue=<n> part_code=<n> unexplained=<n>` (counts only). Returns 1 if there is any difference or any `unexplained` line. Units are compared only from `max(--from, Jan 1 of last year)`, the range v1 holds.

- [ ] **Step 1: Write the failing tests** (`tests/v2/test_sales_check.py`)

```python
def test_day_figures_match_the_v1_column_meanings():
    # one day: order A (stud line 100 + other line 5), order B (machine line 900), order C (no lines), one quote 40
    # -> sales_total 1005, sales_orders 3, stud_value 100, stud_orders 1, equip_value 900, equip_orders 1,
    #    other_value 5, quotes_total 40

def test_day_figures_split_by_the_roundup_class_not_the_v2_category():
    # a "9-LYNX4.CTRL" line of 60 with roundup_class "STUD" counts in stud_value here (v1's rule),
    # although v2 files it under equipment

def test_compare_names_the_day_and_field_but_never_the_amount():
    # v1 sales_total 1005 vs v2 1006 on 2026-03-02 -> ["2026-03-02 sales_total differs"]; "1005" and "1006" absent

def test_compare_reports_a_day_missing_on_either_side():
def test_compare_reports_a_unit_difference_by_day_and_item():
def test_unit_figures_leave_out_the_resale_welders_and_subtract_credits():
def test_reclassified_counts_catalogue_overrides_and_part_codes():
    # lines: 5-DAVARCGRIZZLY600 (STUD), 9-LYNX4.CTRL (STUD), 1-AC000287 (STUD), 2-CD1420 (STUD), 1-CH100200 (EQUIPMENT)
    # -> {"catalogue": 1, "part_code": 2, "unexplained": 0}

def test_main_returns_1_on_a_difference_and_0_when_equal(capsys):   # fake ctx: FakeSalesSource + canned v1 rows
def test_main_prints_no_amount(capsys):                              # none of the canned amounts appears in the output
```

- [ ] **Step 2: Run to see them fail.** Expected: FAIL: `No module named 'tools.sales_check'`.
- [ ] **Step 3: Implement.** Build the real context the way `tools/parity.py`'s `_context()` does. Compare amounts as `Decimal` quantized to 2 places, whatever type the v1 column comes back as.
- [ ] **Step 4: Run the gates.** All clean.
- [ ] **Step 5: Run it against the live source** (read-only; from the worktree, with `.env` copied in):

Run: `E:\connectCompute\venv\Scripts\python.exe -m tools.sales_check`
Expected: `sales_check: <N> days compared, 0 differences`, `unexplained=0`, exit 0. Run it between :20 and :59 so v1's hourly jobs have settled. A reported difference is a finding: use superpowers:systematic-debugging; do not add an exemption to make it pass.

- [ ] **Step 6: Commit**

```bash
git add tools/sales_check.py tests/v2/test_sales_check.py
git commit -m "v2 sales: tools.sales_check proves settled days equal v1's sales tables"
```

---

### Task 6: FastAPI `/v2/sales` (connectFastAPI)

**Files:**
- Modify: `src/connectfastapi/v2/database.py` (a Sales section; `self._sales_cache = TTLCache(cache_ttl_seconds)`), `src/connectfastapi/v2/routers/__init__.py` (register the router)
- Create: `src/connectfastapi/v2/schemas/sales.py`, `src/connectfastapi/v2/routers/sales.py`
- Test: `tests/test_v2_sales.py` (the pattern of `tests/test_v2_equipment.py`: the real `APIDBv2` over a recording fake `_rows` keyed by SQL substring)

**Interfaces:**
- Consumes: tables of Task 2. Nothing from compute's code.
- Produces: router `APIRouter(prefix="/v2/sales", tags=["v2 sales"])`; constants `SALES_RECORDS_FROM = date(2015, 1, 1)`, `QUOTES_COMPLETE_FROM = date(2026, 4, 1)`, `MAX_SALES_RANGE_DAYS = 4400`, `MAX_SALES_DAY_PERIODS = 400`.

**Rules for every route:**
- `known_query(...)` with exactly the listed parameters; `require_api_key`; `set_cache_header(response, db, "_sales_cache")`.
- `from` / `to` via `_event_range(date_from, date_to, bounded=True, max_days=MAX_SALES_RANGE_DAYS)` (default: the 30 days to today). `from` before `SALES_RECORDS_FROM` → 422 on `from`.
- `period` ∈ `day | week | month | quarter | year | total`; a week starts Monday. SQL period-start expressions come from a whitelist dict on `order_date` / `quote_date`: `day` the column; `week` `DATE_SUB(col, INTERVAL WEEKDAY(col) DAY)`; `month` `DATE_FORMAT(col, '%Y-%m-01')`; `quarter` `MAKEDATE(YEAR(col), 1) + INTERVAL (QUARTER(col) - 1) QUARTER`; `year` `MAKEDATE(YEAR(col), 1)`; `total` the range start. Period ends are computed in Python and clipped to the range (extend `_period_bounds` for `week` and `quarter`; its equipment behaviour must not change).
- `category` ∈ `STUD | EQUIPMENT | OTHER`, `equipGroup` ∈ `MAIN | ACCESSORY | AUTOMATION` (input upper-cased; anything else → 422 on that field).
- Money and quantities are returned as `float`, money rounded to 2 places. Dollars = `SUM(amount)`; an order count = `COUNT(DISTINCT order_number)`.
- Change percent: `round((now - base) / base * 100, 1)` when `base > 0`, else `null`.
- **Prior year** of a period (one helper, used by `/summary` and `/totals`): for a day or a week (`day`, `wtd`, `period=day|week`) both ends move back 364 days, so weekdays line up, `basis = "sameWeekdays"`; for everything else (`mtd`, `qtd`, `ytd`, `period=month|quarter|year|total`) each end is the same month and day a year earlier, 29 Feb → 28 Feb, `basis = "sameDates"`.
- Every collection's `meta` carries `from`, `to`, `total`, `recordsFrom` (`"2015-01-01"`) and `loadedAt` (`MAX(loaded_at)` of `sales_orders`); quote figures add `quotesCompleteFrom`.

**Routes:**

| Route | Parameters | Returns |
|---|---|---|
| `GET /summary` | `date` (default today) | One object: `date`, `previousBusinessDay` (Mon→Fri, Sun→Fri, else −1 day), `periods` = `{day, wtd, mtd, qtd, ytd}`, `dayChangePct` = `{sales, quotes}` versus the previous business day, `recordsFrom`, `quotesCompleteFrom`, `loadedAt`. Each period: `from`, `to`, `sales`, `orders`, `avgOrderValue`, `studs`, `equipment`, `other`, `mainEquipment`, `accessories`, `automation`, `quotes`, `quoteCount`, and `priorYear` = `{from, to, basis, sales, orders, changePct}` (see **Prior year** above). `quotes` / `quoteCount` are `null` when the period starts before `QUOTES_COMPLETE_FROM`. |
| `GET /totals` | `from`, `to`, `period` (default `day`), `compare` (`priorYear` or absent) | One row per period in the range, **zero-filled**: `periodStart`, `periodEnd`, `sales`, `orders`, `avgOrderValue`, `studs`, `studOrders`, `equipment`, `equipmentOrders`, `other`, `mainEquipment`, `accessories`, `automation`, `quotes`, `quoteCount`; with `compare=priorYear` also `priorYearFrom`, `priorYearTo`, `priorYearSales`, `priorYearOrders`, `changePct` (each period's own prior year, see above; `meta.priorYearBasis`). More than `MAX_SALES_DAY_PERIODS` rows → 422 on `period` ("use a longer period"). |
| `GET /customers` | `from`, `to`, `search`, `category`, `equipGroup`, `limit` (1–500, default 50) | Customers ranked by `sales` desc then `customerId`: `customerId`, `customerName` (current name from `sales_customers`, else the latest order's), `sales`, `orders`, `lastOrderDate`, `sharePct` (of the filtered range total, 1 place). With `search` (case-insensitive, matches id or name, `LIKE` with `%` and `_` escaped), matching customers with no sales in the range are listed too, with zeros. `meta.rangeSales`, `meta.customers` (count before `limit`). |
| `GET /items` | `from`, `to`, `category`, `equipGroup`, `customerId`, `search`, `sort` (`amount` default, or `quantity`), `limit` (1–500, default 50) | `itemId`, `description` (the most recent line's), `category`, `equipGroup`, `equipType`, `model`, `quantity`, `amount`, `orders`, `lastOrderDate`; ranked by `sort` desc then `itemId`. `search` matches item id or description. |
| `GET /equipment` | `from`, `to`, `period` (default `total`), `groupBy` (`group` default, `type`, `model`, `item`), `equipGroup`, `type`, `model` | Rows over `category = 'EQUIPMENT'` lines per period and group: `periodStart`, `periodEnd`, `equipGroup`, and by `groupBy` `equipType`, `model`, `itemId`; `units`, `amount`, `lines`, `orders`. `units` is `SUM(quantity)` for catalogued lines and `null` for `ACCESSORY` rows (a count of parts is not a count of equipment). `groupBy=type|model` covers catalogued lines only. Periods with nothing are omitted here; `meta.totals` = `{mainEquipment, accessories, automation, units}` for the whole range. |
| `GET /orders` | `from`, `to`, `customerId`, `limit` (1–2000, default 200) | Orders newest first (`orderDate` desc, `orderNumber` desc): `orderNumber`, `orderDate`, `customerId`, `customerName`, `customerPo`, `isClosed`, `lineCount`, `amount`. `meta.rangeSales`, `meta.orders` (count before `limit`). |
| `GET /lines` | `from`, `to`, `orderNumber`, `customerId`, `item`, `category`, `equipGroup`, `model`, `limit` (1–5000, default 500) | The lines behind any figure, newest first: `lineId`, `orderNumber`, `orderDate`, `customerId`, `customerName`, `itemId`, `description`, `quantity`, `unitPrice`, `amount`, `category`, `equipGroup`, `equipType`, `model`. With `orderNumber` the range is not required or defaulted (`bounded=False`). `meta.rangeAmount`, `meta.lines` (before `limit`). |
| `GET /quotes` | `from`, `to`, `customerId`, `limit` (1–2000, default 200) | Quotes newest first: `quoteNumber`, `quoteDate`, `customerId`, `customerName`, `customerPo`, `amount`. `from` before `QUOTES_COMPLETE_FROM` → 422 on `from` ("quote history starts 2026-04-01"). |
| `GET /quotes/totals` | `from`, `to`, `period` (default `total`), `groupBy` (`total` default, or `customer`), `limit` (1–500, default 50, per period when grouped) | `periodStart`, `periodEnd`, `customerId`, `customerName` (grouped only), `quotes`, `quoteCount`; grouped rows ranked by `quotes` desc. Same 422 before `QUOTES_COMPLETE_FROM`. |

`APIDBv2` gets one `get_sales_*` method per route (validation, cache key, shaping) and `_query_sales_*` helpers holding the SQL, as the equipment section does. Interpolated SQL fragments come only from whitelist dicts; every value is a parameter.

- [ ] **Step 1: Write the failing tests** (`tests/test_v2_sales.py`). Fix `TODAY = date(2026, 11, 13)` by monkeypatching the module's `date.today` the way the equipment tests pin dates (or pass explicit dates on every call). These pin the definitions; write them in full:

```python
def test_totals_zero_fills_periods_with_no_sales(client):
    # canned order rows for 2026-11-02 and 2026-11-04 only; GET /v2/sales/totals?from=2026-11-02&to=2026-11-04
    # -> 3 rows; the middle row has sales 0, orders 0, avgOrderValue 0, studs 0, quotes 0
    # meta.total == 3, meta.recordsFrom == "2015-01-01"

def test_totals_by_quarter_clips_the_first_and_last_period_to_the_range(client):
    # from=2026-02-15&to=2026-08-10&period=quarter -> periodStart/End:
    # (2026-02-15, 2026-03-31), (2026-04-01, 2026-06-30), (2026-07-01, 2026-08-10)

def test_totals_week_starts_on_monday(client):
    # from=2026-11-04 (Wed)&to=2026-11-13&period=week -> (2026-11-04, 2026-11-08), (2026-11-09, 2026-11-13)

def test_totals_compare_prior_year_uses_each_periods_own_dates_a_year_earlier(client):
    # period=month for 2026-10: priorYearSales from the 2025-10-01..2025-10-31 canned row; changePct rounded to 1 place;
    # priorYearFrom "2025-10-01", priorYearTo "2025-10-31"; meta.priorYearBasis "sameDates"

def test_totals_by_week_compares_with_the_same_weekdays_364_days_earlier(client):
    # from=2026-11-09&to=2026-11-13&period=week&compare=priorYear -> priorYearFrom "2025-11-10" (a Monday),
    # priorYearTo "2025-11-14"; meta.priorYearBasis "sameWeekdays"

def test_change_pct_is_null_when_the_prior_year_had_no_sales(client):      # base 0 -> changePct is None, no error
def test_a_credit_line_reduces_sales_and_units(client):                    # canned SUMs include a negative; passed through
def test_an_order_with_no_lines_counts_as_an_order(client):                # orders 3 while only 2 have lines; avgOrderValue = sales / 3
def test_quote_figures_are_null_for_a_period_starting_before_april_2026(client):
    # /totals?from=2026-01-01&to=2026-12-31&period=quarter -> Q1 quotes None, quoteCount None; Q2 a number
def test_summary_periods_and_prior_year_ranges(client):
    # date=2026-11-13 (Friday): wtd 2026-11-09..13, mtd 2026-11-01..13, qtd 2026-10-01..11-13, ytd 2026-01-01..11-13;
    # day.priorYear from/to "2025-11-14" (also a Friday), basis "sameWeekdays"; wtd.priorYear 2025-11-10..2025-11-14;
    # mtd.priorYear 2025-11-01..2025-11-13, basis "sameDates"; ytd.priorYear 2025-01-01..2025-11-13;
    # previousBusinessDay "2026-11-12"
def test_summary_for_a_monday_compares_with_friday(client):                # date=2026-11-09 -> previousBusinessDay 2026-11-06
def test_a_year_before_feb_29_is_feb_28(client):                           # date=2028-02-29 -> mtd.priorYear.to == "2027-02-28"; day.priorYear.from == "2027-03-02" (a Tuesday, as 2028-02-29 is)
def test_equipment_groups_sum_to_the_equipment_total(client):
    # /equipment?groupBy=group -> three rows; meta.totals main + accessories + automation == the EQUIPMENT sum;
    # the ACCESSORY row has units None
def test_customers_search_lists_a_matching_customer_with_no_sales(client): # zeros, not absent
def test_search_escapes_like_wildcards(client):                            # search="50%_" -> the bound parameter is "%50\\%\\_%"
def test_quotes_before_the_complete_from_date_are_refused(client):         # 422, errors has "from"
def test_from_before_2015_is_refused(client)                               # 422, errors has "from"
def test_day_period_over_400_days_is_refused(client)                       # 422, errors has "period"
def test_unknown_query_parameter_is_a_400_on_every_sales_route(client)     # parametrized over the 9 paths
def test_every_sales_route_needs_the_api_key(client)                       # parametrized; 401/403 as the equipment tests expect
def test_lines_by_order_number_need_no_range(client)                       # the SQL has no order_date bound
def test_limits_are_enforced(client)                                       # limit=0 and one over each maximum -> 422 on "limit"
```

- [ ] **Step 2: Run to see them fail.** `E:\connectFastAPI\venv\Scripts\python.exe -m pytest tests/test_v2_sales.py -q`. Expected: FAIL (404 on every `/v2/sales` path).

- [ ] **Step 3: Implement schemas, database section, router; register the router.**

- [ ] **Step 4: Run the gates.** `-m pytest -q`: all pass (156 + new). `-m ruff check .`: only the 2 known findings. `-m ruff format --check .`: clean.

- [ ] **Step 5: Check the generated API description.** With the test client: `GET /openapi.json` lists the nine `/v2/sales` paths, each with a one-line `summary` that says what question it answers (the bot's catalogue is generated from these in phase 5).

- [ ] **Step 6: Commit**

```bash
git add src/connectfastapi/v2 tests/test_v2_sales.py
git commit -m "v2: /v2/sales - totals, customers, items, equipment groups, orders, lines, quotes"
```

---

### Task 7: Deploy (owner-gated) and document

The owner's go-ahead for this plan is conditional (Global Constraints): no open Critical or Important review finding, and `tools.sales_check` at 0 differences. If either fails, stop and ask.

- [ ] **Step 1: Fresh-checkout test of both branches** (as phase 2 did): `git worktree add` a temporary checkout of each `v2-sales`, copy `.env`, run the full suite, remove it. Expected: both suites pass.
- [ ] **Step 2: Create the tables.** From `E:\wt\compute-sales`: `e:\xampp\mysql\bin\mysql -u root < sql/iwt_compute_schema.sql` (idempotent; every statement is `IF NOT EXISTS`). If that client path is gone since the MariaDB 11.8 move, find the live server's own `mysql` client; do not guess a second server. Expected: `SHOW TABLES FROM iwt_compute LIKE 'sales%'` lists four tables, and each one's columns match `TABLES` (reuse the scratch `schema_check.py` approach from phase 2).
- [ ] **Step 3: Re-run `python -m tools.sales_check`** (Task 5 Step 5). Expected: 0 differences.
- [ ] **Step 4: Merge and restart.** Fast-forward `main` in both repos to `v2-sales`; restart compute, then FastAPI, through the ops API. Expected: both restart calls succeed; neither log has an error or traceback after the restart line.
- [ ] **Step 5: First load.** `sales_reconcile` runs once at startup because the slice is empty. Expected in `iwt_compute.job_runs`: `sales_reconcile` success, then `sales_today` success at the next :18. Record the reconcile's duration and row count in the ledger. Expected counts: `sales_orders` about 43,000, `sales_order_lines` about 91,600, `sales_quotes` about 3,400, `sales_customers` about 3,900; `MIN(order_date)` in 2015. `job_schedule` lists `sales_today` and `sales_reconcile` (22 jobs).
- [ ] **Step 6: Smoke the API against v1** (print `equal` / `differs` only): for today, `/v2/sales/summary` `periods.wtd|mtd|ytd` `sales` and `orders` equal `/v1/metrics/sage/summary` `sales_{wtd,mtd,ytd}_value` and `_orders`; `/v2/sales/equipment?from=<Jan 1>&to=<today>&groupBy=model` units equal `/v1/metrics/equipment/sold?window=ytd&group_by=model` for every model v1 lists (v2 also lists the six resale welders). `studs` and `equipment` are **not** compared with v1: they differ on purpose. All nine routes answer 200; `/v1/metrics/sage/summary` still answers 200.
- [ ] **Step 7: Docs, in the same session.**
  - compute `.claude/PROGRESS.md` (new entry), `.claude/IMPROVEMENTS.md` (the catalogue is still the 8080 file and laragon's copy lacks `FUSION_OLD`; the six resale welders live in `sales_rules.RESALE_WELDERS` until a catalogue lists them; the part-code rule is by prefix, and the owner may want the full list of code families reviewed; v1 `sage_daily` / `equipment_sold` are ready to retire once the bot and every page have moved, the owner's call; quotes history starts 2026-04), `.claude/CLAUDE.md` v2 section and `.claude/skills/compute-v2-slice/SKILL.md` (a compute-owned context: `[[owned]]`, `pg_query`, `replace_range`, a check tool in place of parity).
  - FastAPI `.claude/PROGRESS.md`, and the `fastapi-endpoint` skill if it lists the `/v2` contexts.
  - Commit the docs in each repo. Update the memory files `project_connectbot_v2_roadmap.md` and `project_connectcompute_tracking.md`.

---

### Task 8: The morning after (a later session)

- [ ] `job_runs`: `sales_reconcile` succeeded at 19:44 inside its 900 s limit; `sales_today` succeeded each business hour.
- [ ] `python -m tools.sales_check --from <Jan 1 of last year>`: 0 differences.
- [ ] One old month (for example 2019-03) summed straight from PostgreSQL equals `/v2/sales/totals?from=2019-03-01&to=2019-03-31&period=total` (`equal` / `differs`).
- [ ] With the owner's agreement, remove the two `v2-sales` worktrees and branches; delete this plan's ledger workspace; report.
