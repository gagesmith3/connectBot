# Ship the Equipment v2 Slice — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Get the equipment v2 slice, built on 2026-10-14 and never committed, into `main` of connectCompute and connectFastAPI, matching the Core API as it is today, deployed, and backfilled from 2025-01-24.

**Architecture:** The slice ports Core's equipment rules into compute (`v2/sources/equipment.py`, `v2/jobs/equipment_rules.py`), stores daily state and event history in `iwt_compute`, and FastAPI serves it at `/v2/equipment/*`. It ships as built, with one re-port: Core changed `BuildDemand::shipping` after the port (four ship types, STOCK builds left out, `toBuild` over customer builds only). Nothing reads `/v2/equipment` yet, so the deploy changes no existing answer.

**Tech Stack:** Python 3 (compute and FastAPI, each with its own venv), MariaDB `iwt_compute`, pytest, ruff, mypy; PHP 8.3 only through `bin/compute-parity.php` in the laragon tree.

**Spec:** `e:\connectBot\docs\superpowers\specs\2026-11-13-connectbot-v2-design.md`, "Phase 2".

## Where things stand (checked 2026-11-13)

- `E:\wt\compute-equipment` and `E:\wt\fastapi-equipment` are on branch `v2-equipment`, each at its repo's `main` commit (`5e82246`, `4801141`) with the whole slice uncommitted (24 and 8 paths). Both main trees are clean, so each merge is a fast-forward.
- compute: 387 tests pass, 1 fails (`tests/v2/test_ports.py::test_no_drift_against_the_laragon_tree`); ruff and mypy clean. FastAPI: 155 pass.
- `tools.drift` reports two findings, both `BuildDemand.php` (`forOpenBuilds`, `shipping`), port `equipment.build_lines`. The change is laragon commit `1bc7f93`.
- Live `iwt_compute` already has the equipment tables (schema applied 2026-10-14). They hold one test day of state (2026-10-14) written under the old to-ship rule, 4,616 `equipment_events` and 1,453 `equipment_repair_events` loaded that day, and no activity rows. `job_schedule` has no equipment v2 job; `backfill_requests` and `definition_changes` are empty.

## Global Constraints

- Run compute's tools as `E:\connectCompute\venv\Scripts\python.exe` with the working directory `E:\wt\compute-equipment`; FastAPI's as `E:\connectFastAPI\venv\Scripts\python.exe` from `E:\wt\fastapi-equipment`. Neither worktree has its own venv.
- Nothing in `e:\connectCompute` or `e:\connectFastAPI` (the served trees) changes before Task 5. Both services are managed children of the Node backend: restart only through `curl -X POST http://127.0.0.1:3000/ops/api/actions/python/{compute|fastapi}/restart`. Never run `main.py` by hand.
- The merges, the restarts, deleting the test day and the backfill are the deploy. The owner approved them in advance on 2026-11-13 **on one condition**: parity shows zero differences and the review leaves no Critical or Important finding unfixed. Otherwise stop and ask.
- Owner decisions, 2026-11-13: store the four ship types separately (no folded "guns" figure); leave the 8080 API console out; restart during business hours today is acceptable.
- PHP semantics (trim, upper, string conversion, sort) go through `v2/phpcompat.py`, never Python built-ins. The port matches the PHP in meaning, quirks included.
- Never rename or retype an existing `iwt_compute` column. This plan needs no DDL.
- `tools.backfill --now` is refused Mon-Fri 07:00-19:00. Queue the backfill; `backfill_runner` drains it overnight.
- Never print a `.env` value or an API key. Read a key inside the command that uses it.
- `e:\laragon\www` is read-only in this plan, except the doc edit in Task 6 (left uncommitted there). Never touch `e:\xampp\htdocs`.
- Commits go on `v2-equipment` in each repo, in that repo's style (`v2: ...`), ending with `Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>`.
- Gates before any commit after Task 1: compute `pytest`, `ruff check .`, `ruff format --check .`, `mypy`; FastAPI `pytest`, plus for its v2 files `ruff check --config E:\connectCompute\pyproject.toml --ignore B008` and `ruff format --config E:\connectCompute\pyproject.toml --check`.

## Review Focus

1. A build whose customer is `" Stock "`: it is a STOCK build (upper-cased, trimmed) and none of its lines are owed. Pinned in Task 2.
2. A day with no open customer build: `toShip` still has all four types, each zero, so `equipment_to_ship_daily` gets four rows, not none. Pinned in Task 2.
3. A line of a type outside the four (a fixture): it is not owed, does not make its build one the shipments are asked for, and its need is not counted in any `toBuild`. Pinned in Task 2.
4. Shelf stock and a STOCK build listed first: the shelf unit goes to the customer build, so `toBuild` is 0, not 1. Pinned in Task 2.
5. `/v2/equipment/to-ship/daily` row order with four types: MACHINE, GUN, WELD HEAD, FEEDER BOWL, as Core's `toShip` lists them. Pinned in Task 3.

---

### Task 1: Commit both worktrees as they are

**Files:** everything `git status` lists in `E:\wt\compute-equipment` and `E:\wt\fastapi-equipment`.

- [ ] **Step 1: Confirm nothing secret or stray is about to be committed**

Run in each worktree: `git status --short` and `git check-ignore -q .env && echo ignored`
Expected: the 24 and 8 paths listed under "Where things stand"; `ignored` in both. `tests/snapshots/v2_sql/` holds SQL text only.

- [ ] **Step 2: Commit compute**

```bash
cd /e/wt/compute-equipment && git add -A && git commit -m "v2: equipment slice as built 2026-10-14 (state, events, activity rollup, parity readers)"
```
The message body says one test is red on purpose: Core's `BuildDemand` changed after the port, and Task 2 re-ports it.

- [ ] **Step 3: Commit FastAPI**

```bash
cd /e/wt/fastapi-equipment && git add -A && git commit -m "v2: /v2/equipment over connectCompute's equipment slice"
```

- [ ] **Step 4: Verify**

Run: `git status --short | wc -l` in each → `0`. compute `pytest` → `1 failed, 387 passed` (the drift test). FastAPI `pytest` → `155 passed`.

### Task 2: Re-port the to-ship rule (compute)

Core's rule now (`connectCoreAPI/src/Equipment/BuildDemand.php` at `1bc7f93`): `shipping()` counts MACHINE, GUN, WELD HEAD and FEEDER BOWL lines, each under its own type; it drops builds whose customer is STOCK before anything else; and `toBuild` is `needed()` over the remaining builds against the raw shelf stock. The overview card's folded buckets (`CARD_BUCKETS`) belong to the web page, not the endpoint, and are not ported.

**Files:**
- Modify: `src/connectcompute/v2/jobs/equipment_rules.py`, `src/connectcompute/v2/jobs/equipment.py` (`capture()`, docstring line on `equipment_owed_daily`), `src/connectcompute/v2/PORTS.toml`, `sql/iwt_compute_schema.sql` (the comment `-- MACHINE | GUN` only)
- Test: `tests/v2/test_equipment_rules.py`, `tests/v2/test_equipment_jobs.py`

**Interfaces:**
- Produces: `rules.SHIP_BUCKETS: dict[str, str]` (keys in order MACHINE, GUN, WELD HEAD, FEEDER BOWL, each mapped to itself); `rules.customer_builds(builds) -> list[dict]`; `rules.shipping(builds, lines, stock, packed, today, owed=None)` where `stock` is `EquipmentSource.stock_levels()`'s list, replacing the old `needed_items` argument. `refs_with_serials`, `owed_lines` and `shipping` each apply `customer_builds` themselves. `SHIP_TYPES` is removed.

- [ ] **Step 1: Replace `test_shipping_counts_owed_lines_less_packed_ones` and add the empty-day test**

```python
def test_shipping_counts_four_types_over_customer_builds_only() -> None:
    builds = [
        build("EREQ-4", "2026-10-01", customer=" Stock "),  # a STOCK build, listed first: left out entirely
        build("EREQ-1", "2026-10-13", customer=" cox "),  # overdue
        build("EREQ-2", "2026-10-28", customer="COX"),  # today + 14: due soon
        build("EREQ-3", "2026-10-29", customer=None),  # past the window
        build("EREQ-5", None, customer="ACME"),
    ]
    lines = {
        "EREQ-4": [line("TITAN", serial="M7"), line("C2", type_="GUN")],
        "EREQ-1": [line("TITAN", serial="M1"), line("TITAN", serial="M2"), line("WH", type_="WELD HEAD")],
        "EREQ-2": [line("C2", type_="GUN")],
        "EREQ-3": [line("C2", type_="GUN", serial="G9")],
        "EREQ-5": [
            line("FB", type_="FEEDER BOWL", serial="F1"),
            line("FB", type_="FEEDER BOWL", serial="F2"),
            line("JIG", type_="FIXTURE"),
        ],
    }
    assert [b["ref"] for b in rules.customer_builds(builds)] == ["EREQ-1", "EREQ-2", "EREQ-3", "EREQ-5"]
    assert rules.refs_with_serials(builds, lines) == ["EREQ-1", "EREQ-3", "EREQ-5"]

    packed = {"EREQ-1": ["TITAN-M1"], "EREQ-3": [], "EREQ-5": ["FB-F1"]}
    stock = [{"type": "GUN", "name": "C2", "spec": "STD", "units": 1}]  # goes to EREQ-2, not the STOCK build
    got = rules.shipping(builds, lines, stock, packed, TODAY)
    assert got == {
        "MACHINE": {"builds": 1, "customers": 1, "toShip": 1, "toBuild": 0, "dueSoon": 0, "overdue": 1},
        "GUN": {"builds": 2, "customers": 2, "toShip": 2, "toBuild": 0, "dueSoon": 1, "overdue": 0},
        "WELD HEAD": {"builds": 1, "customers": 1, "toShip": 1, "toBuild": 1, "dueSoon": 0, "overdue": 1},
        "FEEDER BOWL": {"builds": 1, "customers": 1, "toShip": 1, "toBuild": 0, "dueSoon": 0, "overdue": 0},
    }
    assert list(got) == list(rules.SHIP_BUCKETS) == ["MACHINE", "GUN", "WELD HEAD", "FEEDER BOWL"]
    assert list(got["GUN"]) == ["builds", "customers", "toShip", "toBuild", "dueSoon", "overdue"]

    owed = rules.owed_lines(builds, lines, packed, TODAY)
    assert [(o["ref"], o["lineNo"], o["type"], o["name"], o["serial"], o["due"]) for o in owed] == [
        ("EREQ-1", 1, "MACHINE", "TITAN", "M2", "overdue"),
        ("EREQ-1", 2, "WELD HEAD", "WH", None, "overdue"),
        ("EREQ-2", 0, "GUN", "C2", None, "dueSoon"),
        ("EREQ-3", 0, "GUN", "C2", "G9", None),
        ("EREQ-5", 1, "FEEDER BOWL", "FB", "F2", None),
    ]
    assert rules.shipping(builds, lines, stock, packed, TODAY, owed) == got


def test_shipping_has_every_type_at_zero_when_no_customer_build_is_open() -> None:
    zero = {"builds": 0, "customers": 0, "toShip": 0, "toBuild": 0, "dueSoon": 0, "overdue": 0}
    got = rules.shipping([build("EREQ-9", customer="STOCK")], {"EREQ-9": [line("TITAN")]}, [], {}, TODAY)
    assert got == {t: zero for t in ("MACHINE", "GUN", "WELD HEAD", "FEEDER BOWL")}
```

- [ ] **Step 2: Run them to see them fail**

Run: `pytest tests/v2/test_equipment_rules.py -k shipping`
Expected: 2 failed (`AttributeError: ... has no attribute 'customer_builds'`).

- [ ] **Step 3: Implement in `equipment_rules.py`**

`SHIP_BUCKETS` replaces `SHIP_TYPES`. `customer_builds` keeps a build unless `php.upper(php.trim(php.to_str(build.get("customer")))) == "STOCK"`. `refs_with_serials` and `owed_lines` iterate `customer_builds(builds)` and test `line["type"] in SHIP_BUCKETS`. `shipping` seeds one entry per `SHIP_BUCKETS` value in order, counts the owed lines as now, then adds `qty` from `needed(customer_builds(builds), lines, stock)` for items whose type is a bucket key. Update the three docstrings to say what the PHP docblock now says.

- [ ] **Step 4: Update `capture()` in `equipment.py`**

`to_ship = rules.shipping(builds, lines, stock, packed, today, owed)`. `needed` for the build-needs table is unchanged: it is still over every open build.

- [ ] **Step 5: Update the two job-level assertions that name the type list**

In `tests/v2/test_equipment_jobs.py`: the `to_ship ==` comparison in `test_owed_lists_each_line_to_ship_counts` iterates `rules.SHIP_BUCKETS`, and the `eq.to_ship_now(ctx)` type list becomes `["MACHINE", "GUN", "WELD HEAD", "FEEDER BOWL"]`.

- [ ] **Step 6: Bump the port**

In `PORTS.toml`, port `equipment.build_lines`: `commit = "1bc7f93"`. Confirm with `git -C E:\laragon\www log -1 --format=%h -- connectCoreAPI/src/Equipment/BuildDemand.php`. Change the header comment's "Ported at laragon db8aec5" to say `build_lines` is at `1bc7f93`.

- [ ] **Step 7: Gates**

Run: `pytest` → `389 passed`; `ruff check .`; `ruff format --check .`; `mypy` → clean; `python -m tools.drift` → no findings.

- [ ] **Step 8: Commit**

```bash
git add -A && git commit -m "v2: re-port BuildDemand::shipping at laragon 1bc7f93 (four ship types, STOCK builds left out)"
```

### Task 3: FastAPI follows the four ship types

**Files:**
- Modify: `src/connectfastapi/v2/database.py` (the `to-ship` entry's ORDER BY), `src/connectfastapi/v2/routers/equipment.py` (the `/owed/daily` description), `src/connectfastapi/v2/schemas/equipment.py` (the `OwedDay` docstring)
- Test: `tests/test_v2_equipment.py`

- [ ] **Step 1: Write the failing test**

Using the file's recording fake, request `/v2/equipment/to-ship/daily` and assert the recorded SQL contains `FIELD(type, 'MACHINE', 'GUN', 'WELD HEAD', 'FEEDER BOWL')`. Name it `test_to_ship_orders_types_as_build_demand_lists_them`.

- [ ] **Step 2: Run it to see it fail**

Run: `pytest tests/test_v2_equipment.py -k to_ship_orders`
Expected: 1 failed (the SQL still has `FIELD(type, 'MACHINE', 'GUN')`).

- [ ] **Step 3: Change the ORDER BY and the two descriptions**

The comment beside it becomes `# BuildDemand::SHIP_BUCKETS order`. Both descriptions say "MACHINE, GUN, WELD HEAD or FEEDER BOWL line an open customer build still owes".

- [ ] **Step 4: Gates and commit**

Run: `pytest` → `156 passed`; the two ruff commands from Global Constraints → clean.

```bash
git add -A && git commit -m "v2: to-ship and owed cover weld heads and feeder bowls, as Core's toShip does"
```

### Task 4: Prove parity before the merge (read-only)

- [ ] **Step 1: Parity against the live Core API**

Run from `E:\wt\compute-equipment`: `python -m tools.parity --all`
Expected: exit 0, zero differences on `equipment.{stock,units,builds,build-needs,build-needs.toShip,repairs}`. The readers compute from live source data in memory and store nothing. On a mismatch run it a second time before debugging (the two reads are seconds apart).

- [ ] **Step 2: Whole-branch review**

One fresh reviewer over both `v2-equipment` branches (`main..v2-equipment` in each repo), with this plan's Review Focus. Fix Critical and Important findings test-first on the branch; re-run Task 4 Step 1 after any fix in compute.

### Task 5: Deploy (OWNER steps are pre-approved only if Task 4 was clean; see Global Constraints)

- [ ] **Step 1: OWNER — merge both repos**

```bash
cd /e/connectCompute && git merge --ff-only v2-equipment
cd /e/connectFastAPI && git merge --ff-only v2-equipment
```
Expected: both fast-forward. Nothing changes for running services until the restart.

- [ ] **Step 2: OWNER — restart compute, then FastAPI**

```bash
curl -s -X POST http://127.0.0.1:3000/ops/api/actions/python/compute/restart
curl -s -X POST http://127.0.0.1:3000/ops/api/actions/python/fastapi/restart
```
Expected: both report success; `http://127.0.0.1:8100/health` → 200; a `/v1` route the bot uses (`/v1/metrics/equipment/stock`, with the key) → 200 as before.

- [ ] **Step 3: Verify the jobs registered and ran**

`job_schedule` lists `equipment_today`, `equipment_daily_final`, `equipment_events_load`. Within 15 minutes in business hours `equipment_today` has a successful row in `job_runs` and every `equipment_*_daily` table has rows for today; `equipment_to_ship_daily` has four. Compute's log shows no traceback.

- [ ] **Step 4: Smoke test `/v2/equipment`**

With the FastAPI key read inside the command: each of `overview, units, stock, builds, build-needs, to-ship, repairs, owed` at `/v2/equipment/{name}/daily` → 200 with today's `snapshotDate`; `/events`, `/repair-events`, `/activity?period=day&groupBy=total`, `/activity/units` → 200. `to-ship` lists MACHINE, GUN, WELD HEAD, FEEDER BOWL in that order. Then `python -m tools.parity --all` from `e:\connectCompute` → zero differences.

- [ ] **Step 5: Delete the 2026-10-14 test day (owner's decision, 2026-11-13) — run this BEFORE Step 2's restart**

Final review, 2026-11-13: `equipment_daily_final` runs at startup, and with the test day still present it would catch up every business day since it. Since commit `2315c65` it files no late capture before the first final exists, so with the test day gone the startup run writes nothing.

Daily history starts clean on the deploy day, so no definition change is recorded: every stored day is under the current rule. Print the row count per table first, then delete `WHERE snapshot_date = '2026-10-14'` from the eight state tables (`equipment_{overview,units,stock,builds,build_needs,to_ship,repairs,owed}_daily`), in one transaction. `equipment_events` and `equipment_repair_events` are kept: the backfill reloads them from 2025-01-24 anyway.
Expected: the counts found on 2026-11-13 (1, 1570, 14, 5, 2, 2, 6, 19) deleted; afterwards each table's earliest `snapshot_date` is the deploy day.

- [ ] **Step 6: OWNER — queue the backfill**

```bash
cd /e/connectCompute
venv/Scripts/python.exe -m tools.backfill equipment events --from 2025-01-24 --note "first load"
venv/Scripts/python.exe -m tools.backfill equipment activity --from 2025-01-24 --note "first load"
```
Expected: two `queued request` lines. They run overnight in that order.

### Task 6: Docs, in the same session as the deploy

- [ ] compute `.claude/PROGRESS.md` and `.claude/IMPROVEMENTS.md`: the slice is deployed; item 0 keeps only what is still open (bot to `/v2`, v1 retirement, parts reorder list, the rename gap). Log the re-port: the rule, laragon `1bc7f93`, forward-only from the deploy date. Commit on `main`.
- [ ] FastAPI `.claude/PROGRESS.md` / `IMPROVEMENTS.md`: `/v2/equipment` is deployed; 3b (the htdocs console catalog) stays open. Commit on `main`.
- [ ] `e:\laragon\www\.claude\skills\core-api-consumers\SKILL.md`: replace the paragraph about the uncommitted worktrees with what is now true (`PORTS.toml` on `main` lists the equipment ports; run compute's tools from `e:\connectCompute`; parity can be proven live). Left uncommitted there.
- [ ] Memory: the roadmap, connectCompute and connectFastAPI tracking files say phase 2 is deployed and what waits on the overnight backfill.

### Task 7: The morning after (a later session)

- [ ] `backfill_requests`: both requests done, no error. `equipment_events` starts 2025-01-24; `equipment_activity_daily` and `equipment_activity_units` have rows.
- [ ] `/v2/equipment/activity?from=2025-01-01&to=2025-12-31&period=total&groupBy=name&name=QUICKSHOT` → built `86`.
- [ ] `job_runs`: `equipment_daily_final` and `equipment_events_load` ran last night; the deploy day's rows are `is_final = 1`; `core_api_drift` reports no drift.
- [ ] Remove the two worktrees and the `v2-equipment` branches once the owner agrees, then stop and report: phase 2 is done, and phase 3 (sales) starts with the owner's sales questions.

---

## Not in this plan

- Moving connectBot to `/v2/equipment` (phase 5).
- The `/v2` routes in htdocs `apiconsole/index.php` (FastAPI IMPROVEMENTS 3b): that file is in the production 8080 tree.
- The parts reorder list, retiring the v1 equipment jobs, and activity for serials renamed before the event log recorded renames: all listed in compute's IMPROVEMENTS and unchanged here.
- Calling Core over HTTP from compute. This slice keeps its ported SQL by decision; phase 4 introduces the Core client.

## Rollback

Before the backfill, rollback is `git reset --hard 5e82246` in `e:\connectCompute` and `git reset --hard 4801141` in `e:\connectFastAPI` plus the two restarts, on the owner's word. The equipment tables stay; nothing reads them. The backfill only adds rows to those tables.
