# Heading v2 Slice Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep every day of heading plan-versus-actual as history in `iwt_compute`, read from the Core API's planning endpoint, and serve it at FastAPI `/v2/heading` so the bot can answer a past day or week, one header over time, months, quarters and years against the year before, and best and worst headers.

**Architecture:** connectCompute gets a GET-only Core API client. Two jobs call `GET /api/v1/heading/planning?date=` and store what comes back, one row per day and one row per header per day: `heading_today` every 15 minutes in business hours (provisional), `heading_daily_final` at 00:20 (yesterday final, the trailing week re-read). No SQL is ported and nothing is added to `PORTS.toml`; a pinned response shape and two cross-checks replace the drift alarm. connectFastAPI reads the two tables and does all range arithmetic on read, so a total always equals the rows behind it.

**Tech Stack:** Python 3.13, stdlib `urllib` (no new dependency), mysql-connector, MariaDB 11.8 `iwt_compute`, FastAPI + pydantic, pytest, ruff, mypy.

**Spec:** `e:\connectBot\docs\superpowers\specs\2026-11-13-connectbot-v2-design.md` (Phase 4, and "Safeguards and accepted risks").

## What the research found (2026-11-13, read-only)

- `GET /api/v1/heading/planning?date=YYYY-MM-DD` answers compute's key with 200 and no cookie in about 0.06 s. All 668 days from 2025-01-18 to 2026-11-16 took 40 s in total.
- `plan_data` and `heading_rates` both start **2025-01-21**. There is no earlier heading history. Per-header plan rows (`plan_details`) start 2025-04-10; 55 earlier plans name no header.
- **120 days have production but no plan** (114 of them in 2025; 65 are weekend days). For those Core returns `plan: null` and `headers: []`; the studs are only in the `hourly` block. September 2025 has 6 planned days and 24 unplanned ones.
- **The figure entered at end of day is not always there.** 22 closed plans have none (19 of them in May 2026, where Core shows 0), and 18 plans in September to November 2026 were never closed. Where it exists it is within about 1 to 5 percent of the machines' own count for the day, usually lower.
- Every header row's `actualStuds`, `onlineMinutes` and `activeMinutes` equal the sums of its `hourly` rows on all 414 plan days, and every uptime percent matches a 510-minute clock (390 on a Friday) within 0.05 on all 4,644 rows.
- The only orphan is `SP-21-3`: planned on 101 days to 2025-10-17, never any machine data under that name.
- 77 closed plans have no `backlogEOS`; 7 have no `backlogSOS`.
- v1's `compute_heading_daily` starts 2026-01-05 and counts only 08:00 to 17:00, so it runs about 1 percent under Core's whole-day figure. v2 follows Core. The bot's heading totals will rise by that much when it moves.

## Decisions (the owner confirmed 1 and 3 on 2026-11-13; correct any other before the build)

1. **"Actual studs" is the machines' count for the whole calendar day**, summed from the header rows. It exists for every day; it is Core's own rule (`PlanningService`: "any stud made that day counts"); it is what Core shows while a day is open. The figure entered at end of day is stored and served beside it as `recorded`, null when nobody entered it.
2. **A day with production but no plan is stored** from the `hourly` block: studs and minutes per header, no plan, no uptime. Range totals include it. Every versus-plan figure covers only days that had a plan, in its own `plan` block, so like is compared with like.
3. **A header with planned volume and no machine data in the range is not ranked** (`notRankedReason: "noMachineData"`), nor is one with no plan (`"noPlan"`). **`SP-21-3` is the same machine as `SP21-3`** (owner, 2026-11-13): its rows are stored under `SP21-3`, so one header has one history, and its 2025 planned volume counts against it.
4. **Compute keeps one number of Core's**: the length of the shift clock (510 minutes, 390 on a Friday), needed for uptime over a range. Every read checks it against the percents Core sent, so a changed clock fails the job on the first day.
5. **A day becomes final at 00:20 the next morning**, and the nightly job re-reads the trailing 7 days, because a plan is often closed the next day or never.
6. **History is loaded by the overnight backfill queue** from 2025-01-21: one Core call per day, about a minute in all.
7. **Today's live projection stays with the Core API** (the bot reads it live in phase 5). `/v2/heading` serves stored days.
8. **Prior year** follows the sales slice: a day or week compares with the same weekdays 364 days earlier, anything longer with the same calendar dates, and a prior period that starts before 2025-01-21 has null figures.
9. **Core's version is read from its git checkout on this server** (as the drift check does) and stored with every day, so the Core API itself is not changed. The design suggested a new field on `/health`; this needs no edit to the live beta tree.
10. **History reaches back 22 months, not two years**: nothing older exists.

## Global Constraints

- Core API base URL `http://127.0.0.1:9090/api/v1`; the key is `CORE_API_KEY` in `e:\connectCompute\.env` (already there). **Never print, log or echo a key or any `.env` value.** Keys travel only over `127.0.0.1`.
- Compute's Core client issues **GET only**. No method parameter, no body, no redirect followed.
- No ported SQL, no `PORTS.toml` entry and no drift entry for this slice.
- Tables live in `iwt_compute` only, registered in `TABLES` in `v2/store.py`, `ENGINE=InnoDB`, no `compute_` prefix. Compute never writes to `iwt_db`.
- Tiers: intraday `TIMEOUT_SECONDS` at most 30; overnight `NIGHTLY_TIMES` inside 19:30 to 06:30. Backfill never runs in the business window.
- Jobs take the time from `ctx.now()`, hold no SQL and never touch `ctx.source`.
- FastAPI: all SQL in the reads mixin, `iwt_compute` only; every route has `known_query(...)` and `require_api_key`; no `%` in fixed SQL other than `%s`; v1 files are not edited or reformatted.
- Never restart Apache. Never touch `e:\xampp\htdocs`. Never stage, edit or revert the uncommitted files in `e:\laragon\www`; doc edits there stay uncommitted.
- Restart services only through `curl -X POST http://127.0.0.1:3000/ops/api/actions/python/{compute|fastapi}/restart`; never run `main.py` beside them.
- Work in worktrees on branch `v2-heading`: `E:\wt\compute-heading` (from `e:\connectCompute` `main`) and `E:\wt\fastapi-heading` (from `e:\connectFastAPI` `main`). Run both with the main checkouts' interpreters: `E:/connectCompute/venv/Scripts/python.exe`, `E:/connectFastAPI/venv/Scripts/python.exe`.
- Compute gates: `-m pytest -q`, `-m ruff check .`, `-m ruff format --check .`, `-m mypy`. FastAPI gates: `-m pytest -q`, and compute's ruff scoped to v2: `E:/connectCompute/venv/Scripts/python.exe -m ruff check --config E:/connectCompute/pyproject.toml --extend-ignore B008 src/connectfastapi/v2 tests/test_v2_heading.py tests/test_v2_sales.py tests/test_v2_equipment.py tests/test_v2_platform.py` (2 known findings in `v2/common.py` and `v2/routers/platform.py` stay) and `ruff format --config E:/connectCompute/pyproject.toml --check` on the same paths.
- Commits end with `Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>`. Nothing is pushed.
- Task 6 (deploy) needs the owner's go-ahead named in the handoff. Task 7 is a later session.

## Review Focus

1. **9090 is down, slow or restarting** (its Apache is not a service). `heading_today` skips with a warning and writes nothing; `heading_daily_final` fails loudly and the next run catches up from the last final day; a hung connection ends at the client's 10 s timeout, inside the intraday 30 s limit. Tests in Tasks 1 and 3.
2. **A day with production and no plan** (120 real days). Its studs are stored and counted in totals; no versus-plan figure includes it. Tests in Tasks 2 and 5.
3. **A closed plan with nothing recorded** (22 real days; Core shows 0). `recorded` is null, never 0, and percent of plan comes from the machine count. Tests in Tasks 2 and 5.
4. **A header planned with no machine data** (`SP-21-3`, 101 days, stored as `SP21-3`). Over a range with no machine data it is listed as not ranked, never as the worst header at 0 percent. Tests in Tasks 2 and 5.
5. **Core changes a field or the shift clock.** The job fails naming the field or rule, and the day's stored rows stay as they were. Tests in Tasks 2 and 3.
6. **A plan closed the next morning** (or its end-of-day backlog entered late). The trailing re-read picks it up. Test in Task 3.

---

### Task 1: The GET-only Core client

**Files:**
- Create: `src/connectcompute/v2/core.py`
- Modify: `src/connectcompute/config.py` (three settings), `src/connectcompute/v2/job.py` (`V2Context.core`), `main.py` (the `v2_factory` lambda)
- Modify: `tests/v2/conftest.py` (a `core_server` fixture)
- Test: `tests/v2/test_core.py`

**Interfaces:**
- Produces:
  ```python
  # v2/core.py
  class CoreError(RuntimeError): ...
  class CoreUnavailable(CoreError): ...    # no answer, timeout, or a 5xx: try again later
  class CoreContractError(CoreError): ...  # answered, but not as pinned: 3xx, 4xx, not JSON, a field missing or retyped
  class Nullable:                          # shape wrapper: the inner shape, or null
      def __init__(self, shape: Any) -> None
  def check_shape(value: Any, shape: Any, path: str = "$") -> None   # raises CoreContractError naming the path
  class CoreClient:
      def __init__(self, base_url: str, api_key: str, root: Path | None = None, timeout: float = 10.0) -> None
      def get(self, path: str, params: Mapping[str, str] | None = None) -> Any
      def commit(self) -> str | None
  # config.py: ComputeSettings.core_api_url (CORE_API_URL, default "http://127.0.0.1:9090/api/v1"),
  #            .core_api_key (CORE_API_KEY, default ""), .core_api_root (LARAGON_ROOT, default r"E:\laragon\www")
  # job.py:    V2Context.core: CoreClient | None = None
  #            V2Context.core_api() -> CoreClient      # RuntimeError("CORE_API_KEY is not set") when core is None
  ```
- `check_shape` rules: a `dict` shape requires each of its keys (extra keys in the value are allowed); a one-item `list` shape checks every element; a type or tuple of types must match exactly, except that an `int` is accepted where `float` is allowed and a `bool` is never accepted as a number; `Nullable(x)` also accepts `None`. Paths read like `$.headers[0].shiftStuds`.
- `CoreClient.__init__` raises `ValueError` for an empty key, a scheme other than `http`, or a host other than `127.0.0.1` or `localhost`.
- `get` sends `X-API-Key` and `Accept: application/json`, never follows a redirect, and maps: 200 with JSON to the parsed body; connection refused, timeout or 5xx to `CoreUnavailable`; anything else to `CoreContractError("GET <path> -> <status>")`. No exception text, `repr` or log line contains the key.
- `commit()` is the served tree's `git rev-parse --short HEAD`, with `*` appended when `git status --porcelain -- connectCoreAPI/src` is not empty; `None` when `root` is `None` or not a git checkout. Reuse `drift._git`.

- [ ] **Step 1: Add the `core_server` fixture to `tests/v2/conftest.py`**

A real `http.server.ThreadingHTTPServer` on `127.0.0.1:0` in a daemon thread. It yields an object with `url` (`http://127.0.0.1:<port>/api/v1`), `routes: dict[str, tuple[int, Any]]` keyed by path with query (a `dict` or `list` body is sent as JSON, `bytes` as is, a `str` as a `Location` header for a 3xx), `requests: list[tuple[str, str, dict[str, str]]]` (method, path with query, headers) and `delay: float` (seconds slept before answering). It answers every HTTP method the same way, so a wrong verb would be recorded, not refused.

- [ ] **Step 2: Write the failing tests in `tests/v2/test_core.py`**

```python
KEY = "k" * 64

def test_get_sends_one_get_with_the_key_and_returns_the_json(core_server):
    core_server.routes["/api/v1/heading/planning?date=2026-11-12"] = (200, {"date": "2026-11-12"})
    body = CoreClient(core_server.url, KEY).get("/heading/planning", {"date": "2026-11-12"})
    assert body == {"date": "2026-11-12"}
    [(method, path, headers)] = core_server.requests
    assert (method, path, headers["X-API-Key"]) == ("GET", "/api/v1/heading/planning?date=2026-11-12", KEY)

def test_the_client_has_one_verb():
    public = {n for n, _ in inspect.getmembers(CoreClient, inspect.isfunction) if not n.startswith("_")}
    assert public == {"get", "commit"}
    source = inspect.getsource(core)
    assert not any(verb in source for verb in ("POST", "PUT", "PATCH", "DELETE", "data="))

@pytest.mark.parametrize("url", ["http://192.168.1.6:9090/api/v1", "https://127.0.0.1:9090/api/v1", "http://example.com/api/v1"])
def test_a_key_only_travels_over_loopback_http(url):
    with pytest.raises(ValueError):
        CoreClient(url, KEY)

def test_an_empty_key_is_refused(): ...            # ValueError

def test_a_server_error_or_no_listener_is_unavailable(core_server): ...
    # 503 -> CoreUnavailable; CoreClient("http://127.0.0.1:1/api/v1", KEY).get("/x") -> CoreUnavailable

def test_a_hung_server_ends_at_the_timeout(core_server):
    core_server.delay = 1.0
    with pytest.raises(CoreUnavailable):
        CoreClient(core_server.url, KEY, timeout=0.2).get("/heading/planning")

@pytest.mark.parametrize("status", [400, 401, 403, 404, 422])
def test_a_refusal_is_a_contract_error_that_never_shows_the_key(core_server, status):
    core_server.routes["/api/v1/heading/planning"] = (status, {"type": "x"})
    with pytest.raises(CoreContractError) as err:
        CoreClient(core_server.url, KEY).get("/heading/planning")
    assert str(status) in str(err.value) and KEY not in str(err.value) and KEY not in repr(err.value)

def test_a_redirect_is_refused_and_not_followed(core_server):
    core_server.routes["/api/v1/a"] = (302, core_server.url + "/b")
    core_server.routes["/api/v1/b"] = (200, {})
    with pytest.raises(CoreContractError):
        CoreClient(core_server.url, KEY).get("/a")
    assert [path for _, path, _ in core_server.requests] == ["/api/v1/a"]

def test_a_body_that_is_not_json_is_a_contract_error(core_server): ...   # (200, b"<html>")

def test_check_shape_names_the_path():
    shape = {"plan": Nullable({"planId": int, "planStuds": Nullable((int, float))}), "headers": [{"name": str, "shiftStuds": int}]}
    ok = {"plan": {"planId": 1, "planStuds": 8, "extra": "allowed"}, "headers": [{"name": "SP11", "shiftStuds": 0}]}
    check_shape(ok, shape)
    check_shape({"plan": None, "headers": []}, shape)
    for bad, where in [
        ({"plan": None}, "$.headers"),
        ({"plan": {"planId": "1", "planStuds": None}, "headers": []}, "$.plan.planId"),
        ({"plan": None, "headers": [{"name": "SP11"}]}, "$.headers[0].shiftStuds"),
        ({"plan": None, "headers": [{"name": "SP11", "shiftStuds": True}]}, "$.headers[0].shiftStuds"),
        ({"plan": None, "headers": {}}, "$.headers"),
    ]:
        with pytest.raises(CoreContractError, match=re.escape(where)):
            check_shape(bad, shape)

def test_commit_reads_the_checkout_and_marks_uncommitted_core_code(tmp_path):
    # git init, commit connectCoreAPI/src/A.php -> a 7+ character hash with no "*";
    # edit that file -> the same hash + "*"; an edit outside connectCoreAPI/src adds no "*";
    # CoreClient(url, KEY).commit() is None; a root that is not a checkout is None.

def test_a_context_without_a_core_client_says_which_setting_is_missing():
    with pytest.raises(RuntimeError, match="CORE_API_KEY"):
        V2Context(source=..., store=...).core_api()

def test_settings_read_the_core_api_variables(monkeypatch): ...
    # CORE_API_URL / CORE_API_KEY / LARAGON_ROOT set -> the three fields; unset -> the defaults above
```

- [ ] **Step 3: Run them and see them fail**

Run: `cd /e/wt/compute-heading && E:/connectCompute/venv/Scripts/python.exe -m pytest tests/v2/test_core.py -q`
Expected: collection error, `No module named 'src.connectcompute.v2.core'`.

- [ ] **Step 4: Implement `v2/core.py`, the three settings, `V2Context.core` and `core_api()`**

Use `urllib.request.build_opener` with a redirect handler whose `redirect_request` returns `None`, and build the `Request` in one private method that passes neither a body nor a method. `main.py`'s factory becomes `V2Context(SourceDB(...), Store(...), core=<client or None>)`, with a client only when `settings.core_api_key` is set, built with `root=Path(settings.core_api_root)`.

- [ ] **Step 5: Run the file, then the whole suite and the gates**

Run: `E:/connectCompute/venv/Scripts/python.exe -m pytest tests/v2/test_core.py -q` then `-m pytest -q -o addopts=""`, `-m ruff check .`, `-m ruff format --check .`, `-m mypy`
Expected: all pass; the suite count is 464 plus this file's tests.

- [ ] **Step 6: Commit**

```bash
git add src/connectcompute/v2/core.py src/connectcompute/config.py src/connectcompute/v2/job.py main.py tests/v2/conftest.py tests/v2/test_core.py
git commit -m "feat(v2): a GET-only Core API client for compute"
```

---

### Task 2: Tables and the rules that turn a planning response into rows

**Files:**
- Modify: `sql/iwt_compute_schema.sql` (a "Heading (phase 4)" section), `src/connectcompute/v2/store.py` (`TABLES`)
- Create: `src/connectcompute/v2/jobs/heading_rules.py`, `tests/v2/heading_fakes.py`
- Test: `tests/v2/test_heading_rules.py`

**Interfaces:**
- Consumes: `check_shape`, `Nullable`, `CoreContractError` (Task 1).
- Produces:
  ```python
  # v2/jobs/heading_rules.py
  PLANNING_PATH = "/heading/planning"
  RECORDS_FROM = date(2025, 1, 21)          # the first day plan_data and heading_rates hold
  DAYS, HEADER_DAYS = "heading_days", "heading_header_days"
  UPTIME_TOLERANCE = 0.051
  HEADER_ALIASES = {"SP-21-3": "SP21-3"}   # one machine, two spellings (owner, 2026-11-13)
  PLANNING_SHAPE: dict[str, Any]
  def shift_minutes(day: date) -> int                      # 390 on a Friday, else 510
  def check_planning(body: Any, day: date) -> None         # raises CoreContractError
  def day_rows(body: dict[str, Any], day: date, *, is_final: int, captured_at: datetime,
               run_id: int, core_commit: str | None) -> tuple[dict[str, Any], list[dict[str, Any]]]
  # tests/v2/heading_fakes.py
  def header(name: str, *, studs: int = 0, active: int = 0, online: int | None = None, shift_active: int | None = None,
             shift_studs: int | None = None, planned_hours: float = 0.0, planned_rate: int = 0, planned_volume: int = 0) -> dict[str, Any]
  def plan(plan_id: int = 1, status: str = "COMPLETED", *, plan_studs: float | None = 100000.0, plan_rate: float | None = 40000.0,
           actual_studs: float | None = None, actual_rate: float | None = None, sos: int | None = None, eos: int | None = None) -> dict[str, Any]
  def planning(day: date, *, plan: dict | None = None, headers: Sequence[dict] = (), orphans: Sequence[dict] = (),
               extra_hourly: Mapping[str, Sequence[tuple[int, int, int, int]]] | None = None) -> dict[str, Any]
  ```
- `header()` defaults `online`, `shift_active` and `shift_studs` to `active`, `active` and `studs`; `shiftOnlineMinutes` always equals `online`. `planning()` returns a whole body as Core sends it: it fills each row's `actualRate`, `volumePercent`, `ratePercent`, `unplanned`, `orphan`, `status`, `lastHeartbeatAt`, and its two uptime percents from the clock of `day`; builds `hourly` with one entry at hour 9 per row that has online minutes; appends `extra_hourly` (`name -> [(hour, totalStuds, onlineMin, activeMin)]`); and includes a `metrics` block when there is a plan. Core's formulas are in `e:\laragon\www\connectCoreAPI\src\Heading\PlanningService.php::headerRow`.

**Tables** (declare columns in this order; follow the sales section's style):

| `heading_days`, key `day` | type |
|---|---|
| `day` | `DATE NOT NULL` |
| `has_plan` | `TINYINT(1) NOT NULL` |
| `plan_id` | `INT NULL` |
| `plan_status` | `VARCHAR(45) NULL` |
| `plan_studs`, `plan_rate`, `recorded_actual_studs`, `recorded_actual_rate` | `DECIMAL(14,2) NULL` |
| `backlog_sos`, `backlog_eos` | `INT NULL` |
| `shift_minutes` | `SMALLINT NOT NULL` |
| `core_commit` | `VARCHAR(16) NULL` |
| `is_final`, `captured_at`, `run_id` | as the other state tables |

| `heading_header_days`, key `(day, header)`, index `(header, day)` | type |
|---|---|
| `day` | `DATE NOT NULL` |
| `header` | `VARCHAR(50) NOT NULL` |
| `row_source` | `VARCHAR(10) NOT NULL` (`roster`, `orphan` or `hourly`) |
| `planned_hours` | `DECIMAL(5,1) NOT NULL` |
| `planned_rate`, `planned_volume`, `actual_studs`, `online_minutes`, `active_minutes` | `INT NOT NULL` |
| `shift_studs`, `shift_online_minutes`, `shift_active_minutes` | `INT NULL` |
| `actual_rate`, `volume_percent`, `rate_percent` | `INT NULL` |
| `planned_uptime_percent`, `actual_uptime_percent` | `DECIMAL(5,1) NULL` |
| `is_final`, `captured_at`, `run_id` | as the other state tables |

**The pinned shape** (only fields compute stores or checks; anything else in the response may change freely):

```python
NUM = (int, float)
_HEADER = {
    "name": str, "plannedHours": NUM, "plannedRate": int, "plannedVolume": int, "plannedUptimePercent": NUM,
    "actualStuds": int, "actualRate": int, "actualUptimePercent": NUM,
    "volumePercent": Nullable(int), "ratePercent": Nullable(int),
    "onlineMinutes": int, "activeMinutes": int, "shiftActiveMinutes": int, "shiftStuds": int, "shiftOnlineMinutes": int,
}
PLANNING_SHAPE = {
    "date": str,
    "plan": Nullable({
        "planId": int, "status": str, "planStuds": Nullable(NUM), "planRate": Nullable(NUM),
        "actualStuds": Nullable(NUM), "actualRate": Nullable(NUM), "backlogSOS": Nullable(int), "backlogEOS": Nullable(int),
    }),
    "headers": [_HEADER],
    "orphans": [_HEADER],
    "hourly": [{"name": str, "hours": [{"hour": int, "totalStuds": int, "onlineMin": int, "activeMin": int}]}],
}
```

**`check_planning(body, day)`**, in order, each failure a `CoreContractError` naming the day and what broke:
1. `check_shape(body, PLANNING_SHAPE)`.
2. `body["date"] == day.isoformat()`. The message contains the date the body carries.
3. With `plan` null, `headers` and `orphans` are empty.
4. No name appears twice across `headers` and `orphans`, or twice in `hourly`.
5. Each header and orphan row's `(actualStuds, onlineMinutes, activeMinutes)` equals the sums of its `hourly` hours (zeros when it has none). Message contains `hourly` and the header name.
6. With `shift = shift_minutes(day)`: `abs(shiftActiveMinutes / shift * 100 - actualUptimePercent) <= UPTIME_TOLERANCE`, and the same for `plannedHours * 60 / shift * 100` against `plannedUptimePercent`. Message contains `shift clock`.

**`day_rows`** does not call `check_planning` (the caller does). Mapping:
- Day row: `has_plan = int(plan is not None)`; `plan_id`, `plan_status`, `plan_studs`, `plan_rate`, `recorded_actual_studs` (`plan.actualStuds`), `recorded_actual_rate` (`plan.actualRate`), `backlog_sos`, `backlog_eos` from `plan`, all `None` without one; `shift_minutes`; `core_commit`; `is_final`, `captured_at`, `run_id`.
- One header row per `headers` entry (`row_source = "roster"`) and per `orphans` entry (`"orphan"`), each field from its camelCase twin (`actualUptimePercent` to `actual_uptime_percent`, and so on).
- One row per `hourly` name not already present whose online minutes sum above 0: `row_source = "hourly"`, `planned_hours` 0.0, `planned_rate` 0, `planned_volume` 0, `actual_studs` / `online_minutes` / `active_minutes` from the sums, and the three `shift_*` and five derived columns `None`.
- Then each `HEADER_ALIASES` pair (old, new): when a row named old exists, a row named new on the same day must be empty (`planned_hours` 0, `planned_volume` 0, `online_minutes` 0), else `CoreContractError` naming both and the day; the empty row is dropped and the old row is renamed to new, keeping its `row_source` and every figure as Core gave it.
- Every row carries exactly its table's key and columns.

- [ ] **Step 1: Write `tests/v2/heading_fakes.py`** (test utilities only; no production code imports it).

- [ ] **Step 2: Write the failing tests in `tests/v2/test_heading_rules.py`**

```python
THU, FRI, SAT = date(2026, 11, 12), date(2026, 11, 13), date(2026, 11, 14)
AT = datetime(2026, 11, 13, 0, 20)
NAT1 = dict(studs=36000, active=360, shift_active=340, shift_studs=34000, planned_hours=7.5, planned_rate=6000, planned_volume=45000)

def rows(body, day=THU):
    check_planning(body, day)
    return day_rows(body, day, is_final=1, captured_at=AT, run_id=7, core_commit="06ca17d")

def test_the_shift_clock():
    assert [shift_minutes(d) for d in (THU, FRI, SAT)] == [510, 390, 510]

def test_a_plan_day_becomes_one_day_row_and_a_row_per_header():
    body = planning(THU, plan=plan(412, "COMPLETED", plan_studs=100000.0, plan_rate=40000.0, actual_studs=60000.0,
                                   actual_rate=5400.0, sos=900000, eos=850000), headers=[header("NATIONAL_1", **NAT1)])
    day, headers = rows(body)
    assert day == {"day": THU, "has_plan": 1, "plan_id": 412, "plan_status": "COMPLETED", "plan_studs": 100000.0,
                   "plan_rate": 40000.0, "recorded_actual_studs": 60000.0, "recorded_actual_rate": 5400.0,
                   "backlog_sos": 900000, "backlog_eos": 850000, "shift_minutes": 510, "core_commit": "06ca17d",
                   "is_final": 1, "captured_at": AT, "run_id": 7}
    assert headers == [{"day": THU, "header": "NATIONAL_1", "row_source": "roster", "planned_hours": 7.5,
                        "planned_rate": 6000, "planned_volume": 45000, "actual_studs": 36000, "online_minutes": 360,
                        "active_minutes": 360, "shift_studs": 34000, "shift_online_minutes": 360, "shift_active_minutes": 340,
                        "actual_rate": 6000, "volume_percent": 80, "rate_percent": 100, "planned_uptime_percent": 88.2,
                        "actual_uptime_percent": 66.7, "is_final": 1, "captured_at": AT, "run_id": 7}]

def test_an_orphan_is_kept_under_the_name_core_gives_it(): ...
    # orphans=[header("RETIRED_1", planned_hours=5.0, planned_rate=5000, planned_volume=25000)] -> row_source "orphan", actual_studs 0

def test_the_old_spelling_of_sp21_3_is_stored_under_the_new_one():
    body = planning(THU, plan=plan(), headers=[header("SP21-3"), header("SP11", **NAT1)],
                    orphans=[header("SP-21-3", planned_hours=5.0, planned_rate=5000, planned_volume=25000)])
    _, headers = rows(body)
    assert sorted(h["header"] for h in headers) == ["SP11", "SP21-3"]
    [merged] = [h for h in headers if h["header"] == "SP21-3"]
    assert (merged["row_source"], merged["planned_hours"], merged["planned_volume"], merged["volume_percent"]) == ("orphan", 5.0, 25000, 0)

def test_the_old_spelling_alone_is_renamed(): ...      # no SP21-3 row in the body -> one row named SP21-3

def test_both_spellings_carrying_figures_fail_loudly():
    # headers=[header("SP21-3", studs=10, active=1)] plus the SP-21-3 orphan -> day_rows raises CoreContractError naming both

def test_a_day_with_no_plan_takes_its_headers_from_the_hourly_rows():
    body = planning(SAT, extra_hourly={"SP11": [(9, 2400, 30, 28), (10, 2600, 30, 30)]})
    day, [row] = rows(body, SAT)
    assert (day["has_plan"], day["plan_id"], day["plan_studs"], day["recorded_actual_studs"]) == (0, None, None, None)
    assert (row["row_source"], row["actual_studs"], row["online_minutes"], row["active_minutes"]) == ("hourly", 5000, 60, 58)
    assert (row["planned_volume"], row["shift_active_minutes"], row["actual_rate"], row["actual_uptime_percent"]) == (0, None, None, None)

def test_a_day_with_nothing_is_one_day_row_and_no_headers(): ...      # planning(SAT) -> ({"has_plan": 0, ...}, [])

def test_a_header_running_outside_the_roster_and_the_plan_is_kept_from_hourly(): ...
    # a plan day plus extra_hourly={"OLD_HEADER": [(9, 700, 20, 20)]} -> two rows, the second row_source "hourly"

def test_an_idle_hourly_name_with_no_online_minutes_adds_no_row(): ...

def test_an_open_plan_has_no_recorded_actual():
    day, _ = rows(planning(THU, plan=plan(413, "ACTIVE", actual_studs=None, actual_rate=None, eos=None), headers=[header("SP11", studs=10, active=1)]))
    assert (day["recorded_actual_studs"], day["recorded_actual_rate"], day["backlog_eos"]) == (None, None, None)

def test_rows_carry_exactly_the_registered_columns():
    day, headers = rows(planning(THU, plan=plan(), headers=[header("SP11", **NAT1)], extra_hourly={"X": [(9, 5, 1, 1)]}))
    assert set(day) == set(TABLES[DAYS].keys + TABLES[DAYS].columns)
    assert all(set(h) == set(TABLES[HEADER_DAYS].keys + TABLES[HEADER_DAYS].columns) for h in headers)
    assert TABLES[DAYS].keys == ("day",) and TABLES[HEADER_DAYS].keys == ("day", "header")

def test_the_schema_declares_every_registered_column():
    # in sql/iwt_compute_schema.sql, the CREATE TABLE IF NOT EXISTS block of each heading table names every key and column

@pytest.mark.parametrize("damage, message", [
    (lambda b: b["headers"][0].pop("shiftStuds"), "$.headers[0].shiftStuds"),
    (lambda b: b["plan"].update(planStuds="100000"), "$.plan.planStuds"),
    (lambda b: b.update(date="2026-11-11"), "2026-11-11"),
    (lambda b: b["headers"][0].update(actualStuds=36001), "hourly"),
    (lambda b: b["headers"].append(dict(b["headers"][0])), "NATIONAL_1"),
    (lambda b: b["headers"][0].update(actualUptimePercent=87.2), "shift clock"),
])
def test_a_changed_response_fails_loudly(damage, message):
    body = planning(THU, plan=plan(), headers=[header("NATIONAL_1", **NAT1)])
    damage(body)
    with pytest.raises(CoreContractError, match=re.escape(message)):
        check_planning(body, THU)

def test_a_friday_measured_against_the_weekday_clock_fails():
    body = planning(THU, plan=plan(), headers=[header("NATIONAL_1", **NAT1)])
    body["date"] = FRI.isoformat()
    with pytest.raises(CoreContractError, match="shift clock"):
        check_planning(body, FRI)

def test_fields_compute_does_not_store_may_change():
    body = planning(THU, plan=plan(), headers=[header("NATIONAL_1", **NAT1)])
    body["headers"][0].pop("lastHeartbeatAt"); body["metrics"] = None; body["new"] = 1
    check_planning(body, THU)
```

- [ ] **Step 3: Run and see them fail**

Run: `E:/connectCompute/venv/Scripts/python.exe -m pytest tests/v2/test_heading_rules.py -q`
Expected: `No module named 'src.connectcompute.v2.jobs.heading_rules'`.

- [ ] **Step 4: Add the schema section, the two `TableSpec`s and `heading_rules.py`**

The module docstring states the two things a reader must know: every figure is Core's except the shift clock, which is copied from `ShiftCalendar::clockMinutes` and checked on every read; and "actual" here is the machines' count for the whole calendar day, with the figure entered at end of day kept as `recorded_*`.

- [ ] **Step 5: Run the file, the suite and the gates**

Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add sql/iwt_compute_schema.sql src/connectcompute/v2/store.py src/connectcompute/v2/jobs/heading_rules.py tests/v2/heading_fakes.py tests/v2/test_heading_rules.py
git commit -m "feat(v2): heading tables and the planning response rules"
```

---

### Task 3: The jobs and the backfill loader

**Files:**
- Create: `src/connectcompute/v2/jobs/heading.py`
- Modify: `src/connectcompute/v2/jobs/__init__.py` (append both jobs to `V2_JOBS`, with a one-line comment each, as the others have)
- Test: `tests/v2/test_heading_jobs.py`

**Interfaces:**
- Consumes: `CoreClient.get`, `CoreClient.commit`, `CoreUnavailable`, `CoreContractError`, `V2Context.core_api()` (Task 1); `PLANNING_PATH`, `DAYS`, `HEADER_DAYS`, `check_planning`, `day_rows` (Task 2); `Store.replace_days`, `Store.max_of`.
- Produces:
  ```python
  RESTATE_DAYS = 7
  CATCH_UP_MAX_DAYS = 31
  def read_day(core: CoreClient, day: date) -> dict[str, Any]     # GET PLANNING_PATH {"date": iso}; check_planning; the body
  def load_day(ctx: V2Context, day: date, *, is_final: int, run_id: int) -> int
  class HeadingTodayJob(V2Job)        # JOB_NAME "heading_today", Tier.INTRADAY, INTERVAL_SECONDS 900, TIMEOUT_SECONDS 30
  class HeadingDailyFinalJob(V2Job)   # JOB_NAME "heading_daily_final", Tier.OVERNIGHT, NIGHTLY_TIMES ("00:20",), TIMEOUT_SECONDS 600, CATCH_UP_ON_STARTUP True
  @backfillable("heading", "days")
  def backfill_heading_day(ctx: V2Context, day: date) -> int
  ```
- `load_day` reads, builds rows with `captured_at = ctx.now().replace(microsecond=0)` and `core_commit = core.commit()`, and writes with one `ctx.store.replace_days("day", day, {HEADER_DAYS: header_rows, DAYS: [day_row]})` (the day row last: it marks the day as captured). It returns the rows written. Nothing is written when the read or the check raises.
- `HeadingTodayJob.run`: `load_day(ctx, today, is_final=0, run_id=run_id)`. On `CoreUnavailable` it logs a warning containing `skipped` and returns 0. `CoreContractError` is not caught.
- `HeadingDailyFinalJob.run`: `target = today - 1 day`; `last_final = store.max_of(DAYS, "day", {"is_final": 1})`; `first = target - (RESTATE_DAYS - 1)`, moved back to `last_final + 1 day` when that is earlier, and never before `target - CATCH_UP_MAX_DAYS`; then `load_day(..., is_final=1)` for every calendar day from `first` to `target`, oldest first. No exception is caught: a failed run keeps the days it finished and the next run starts from the last final day again.
- `backfill_heading_day`: returns 0 without a read when `day >= ctx.now().date()`; otherwise `load_day(ctx, day, is_final=1, run_id=0)`.

- [ ] **Step 1: Write the failing tests in `tests/v2/test_heading_jobs.py`**

Test doubles in the file: `FakeCore` with `bodies: dict[date, dict]` (a missing day answers `planning(day)`), `fail_on: dict[date, Exception]`, `calls: list[date]`, `get(path, params)` and `commit()` returning `"06ca17d"`; `Untouchable`, a `SourceDB` stand-in whose every attribute access raises; `make_ctx(now, core)` returning a `V2Context` over `MemStore`, `Untouchable` and a fixed clock.

```python
def test_today_writes_provisional_rows():
    core = FakeCore({THU: planning(THU, plan=plan(413, "ACTIVE"), headers=[header("SP11", **NAT1), header("SP21-1")])})
    ctx = make_ctx(datetime(2026, 11, 12, 10, 15, 30, 999), core)
    assert HeadingTodayJob().run(ctx, 7) == 3
    [day] = ctx.store.rows(DAYS)
    assert (day["is_final"], day["captured_at"], day["run_id"], day["core_commit"]) == (0, datetime(2026, 11, 12, 10, 15, 30), 7, "06ca17d")
    assert [r["header"] for r in ctx.store.rows(HEADER_DAYS)] == ["SP11", "SP21-1"]

def test_today_run_again_replaces_the_day(): ...
    # second body has one header -> one header row left, still one day row

def test_today_skips_when_the_core_api_is_down(caplog):
    ctx = make_ctx(datetime(2026, 11, 12, 10, 15), FakeCore(fail_on={THU: CoreUnavailable("refused")}))
    assert HeadingTodayJob().run(ctx, 7) == 0
    assert ctx.store.rows(DAYS) == [] and "skipped" in caplog.text

def test_today_fails_loudly_on_a_changed_response_and_keeps_the_stored_day():
    # first run stores THU; the second body lacks headers[0]["shiftStuds"] -> CoreContractError; the stored rows are the first run's

def test_final_makes_yesterday_final_and_restates_the_week():
    ctx = make_ctx(datetime(2026, 11, 13, 0, 20), core := FakeCore())
    ctx.store.upsert(DAYS, [stored_day(date(2026, 11, 11), is_final=1)])
    HeadingDailyFinalJob().run(ctx, 9)
    assert core.calls == [date(2026, 11, d) for d in range(6, 13)]
    assert all(r["is_final"] == 1 for r in ctx.store.rows(DAYS))

def test_final_catches_up_every_day_since_the_last_final(): ...
    # last final 2026-10-30, now 2026-11-13 00:20 -> calls 2026-10-31 .. 2026-11-12 (13 days)

def test_final_catch_up_is_capped(): ...
    # last final 2026-01-01 -> first call 2026-10-12, last 2026-11-12

def test_final_on_an_empty_slice_takes_the_last_week(): ...
    # no final stored -> 2026-11-06 .. 2026-11-12

def test_final_replaces_todays_provisional_rows_with_final_ones(): ...
    # THU stored is_final 0 at 18:45; run at FRI 00:20 -> THU is_final 1, captured_at 00:20

def test_final_picks_up_a_plan_closed_late():
    # 2026-11-10 stored final with plan_status "ACTIVE", backlog_eos None; Core now answers COMPLETED, eos 840000,
    # actual_studs 61000.0 -> after the run the stored day says COMPLETED / 840000 / 61000.0

def test_final_fails_when_the_core_api_is_down_and_the_next_run_finishes():
    # fail_on={2026-11-08: CoreUnavailable} -> raises; 11-06 and 11-07 are stored final; clear fail_on, run again ->
    # calls start at 2026-11-06 again (last final is 11-07, inside the restate week) and all seven days are final

def test_a_weekend_day_with_no_plan_is_stored(): ...
    # run at SUN 2026-11-15 00:20 with SAT answering extra_hourly SP11 -> a SAT day row has_plan 0 and one "hourly" header row

def test_backfill_loads_a_past_day_final_and_twice_is_the_same(): ...
    # backfill_heading_day(ctx, date(2025, 9, 6)) twice -> identical store.rows(...), is_final 1, run_id 0

def test_backfill_leaves_today_and_the_future_alone(): ...
    # day == today -> 0, no call

def test_the_jobs_and_the_loader_are_registered():
    assert HeadingTodayJob in V2_JOBS and HeadingDailyFinalJob in V2_JOBS
    assert REGISTRY[("heading", "days")] is backfill_heading_day

def test_no_core_client_is_a_clear_failure():
    with pytest.raises(RuntimeError, match="CORE_API_KEY"):
        HeadingTodayJob().run(make_ctx(datetime(2026, 11, 12, 10, 15), None), 1)
```

- [ ] **Step 2: Run and see them fail**

Run: `E:/connectCompute/venv/Scripts/python.exe -m pytest tests/v2/test_heading_jobs.py -q`
Expected: `No module named 'src.connectcompute.v2.jobs.heading'`.

- [ ] **Step 3: Implement `v2/jobs/heading.py` and register the jobs**

- [ ] **Step 4: Run the file, the suite (which includes `test_every_registered_v2_job_fits_its_tier` and `test_ports.py`) and the gates**

Expected: all pass; `test_ports.py` is unchanged and green (no `SourceDB` subclass was added).

- [ ] **Step 5: Commit**

```bash
git add src/connectcompute/v2/jobs/heading.py src/connectcompute/v2/jobs/__init__.py tests/v2/test_heading_jobs.py
git commit -m "feat(v2): heading_today, heading_daily_final and the heading backfill"
```

---

### Task 4: `tools/heading_check.py`, the slice's proof in place of parity

**Files:**
- Create: `tools/heading_check.py`
- Test: `tests/v2/test_heading_check.py`

**Interfaces:**
- Consumes: `read_day` (Task 3), `day_rows`, `check_planning`, `DAYS`, `HEADER_DAYS`, `RECORDS_FROM` (Task 2).
- Produces:
  ```python
  IGNORED = ("is_final", "captured_at", "run_id", "core_commit")
  def compare_day(stored_day: dict[str, Any] | None, stored_headers: list[dict[str, Any]],
                  fresh_day: dict[str, Any], fresh_headers: list[dict[str, Any]]) -> list[str]
  def main(argv: list[str] | None = None, ctx: Any = None, today: date | None = None) -> int
  ```
- CLI: `python -m tools.heading_check [--from D] [--to D] [--dry-run]`. `--to` defaults to yesterday and is never later than yesterday; `--from` defaults to 13 days before `--to`.
  - Default mode re-reads every day in the range from the Core API and compares it with the stored rows. It prints `heading_check: N days compared, M differences` and one line per difference; exit 1 when M is above 0.
  - `--dry-run` needs no store: it reads and checks every day and prints `heading_check: N days read, M contract errors`, one line per failed day; exit 1 when M is above 0. A `CoreUnavailable` ends the run with exit 2 and the day it stopped on.
- `compare_day` returns strings of the form `2026-11-12 SP11 actual_studs`, `2026-11-12 day plan_status`, `2026-11-12 day missing`, `2026-11-12 SP11 missing`, `2026-11-12 SP11 unexpected`. It never includes a value. Numbers compare by value (`Decimal("100000.00")` equals `100000.0`, `1` equals `True`); `IGNORED` columns are skipped. The tool is read-only.

- [ ] **Step 1: Write the failing tests**

```python
def test_equal_days_report_nothing(capsys):
    # store loaded through backfill_heading_day for 2026-11-10..12, plan_studs turned into Decimal as the driver returns it
    assert main(["--from", "2026-11-10", "--to", "2026-11-12"], ctx=ctx, today=date(2026, 11, 13)) == 0
    assert "heading_check: 3 days compared, 0 differences" in capsys.readouterr().out

def test_a_changed_figure_is_named_without_its_value(capsys):
    # Core now answers SP11 actualStuds 36500 for 2026-11-11 -> exit 1; output has "2026-11-11 SP11 actual_studs" and
    # neither "36500" nor "36000"

def test_a_day_missing_from_the_store_is_a_difference(): ...        # "2026-11-12 day missing"
def test_a_header_only_in_the_store_is_a_difference(): ...          # "... unexpected"
def test_today_is_never_compared(): ...                             # --to 2026-11-13 with today 2026-11-13 -> last call 2026-11-12
def test_dry_run_reads_and_checks_without_a_store(capsys):
    # ctx.store is an object whose every attribute raises; one day's body lacks a pinned field ->
    # exit 1, "heading_check: 3 days read, 1 contract errors"
def test_dry_run_stops_cleanly_when_the_core_api_is_down(): ...     # exit 2, the day named
```

- [ ] **Step 2: Run and see them fail** (`No module named 'tools.heading_check'`).

- [ ] **Step 3: Implement the tool**, building its real context as `tools/sales_check.py` and `tools/backfill.py` do, plus the Core client from `ComputeSettings`.

- [ ] **Step 4: Run the file, the suite and the gates.** Expected: all pass.

- [ ] **Step 5: Prove the rules against every real day (read-only, about a minute)**

Run: `cd /e/wt/compute-heading && E:/connectCompute/venv/Scripts/python.exe -m tools.heading_check --dry-run --from 2025-01-21`
Expected: `heading_check: N days read, 0 contract errors`, where N is the number of days from 2025-01-21 to yesterday (661 on 2026-11-13). A contract error here is a finding about a rule in Task 2: stop and rule on it before going on.

- [ ] **Step 6: Commit**

```bash
git add tools/heading_check.py tests/v2/test_heading_check.py
git commit -m "feat(tools): heading_check compares stored heading days with the Core API"
```

---

### Task 5: FastAPI `/v2/heading`

**Files (in `E:\wt\fastapi-heading`):**
- Modify: `src/connectfastapi/v2/periods.py` (gains the shared helpers), `src/connectfastapi/v2/sales_reads.py` (imports them instead of defining them), `src/connectfastapi/v2/database.py` (`class APIDBv2(SalesReads, HeadingReads)`, `_heading_cache`), `src/connectfastapi/v2/routers/__init__.py` (register the router)
- Create: `src/connectfastapi/v2/heading_reads.py`, `src/connectfastapi/v2/schemas/heading.py`, `src/connectfastapi/v2/routers/heading.py`
- Test: `tests/test_v2_heading.py`

**Interfaces:**
- Consumes: tables `heading_days` and `heading_header_days` as Task 2 declares them.
- Moved to `periods.py`, bodies unchanged: `PERIODS`, `SAME_WEEKDAYS`, `SAME_DATES`, `FieldError`, `pct_change`, `period_start`, `periods_in`, `year_before`, `prior_range`, `previous_business_day`. `sales_reads.py` keeps working names by importing them; `tests/test_v2_sales.py` is not edited and must stay green.
- Produces `HeadingReads` in `heading_reads.py` (same layout as `SalesReads`: `get_heading_*` validates with `FieldError`, caches in `_heading_cache` and shapes; `_query_heading_*` holds the SQL), with `HEADING_RECORDS_FROM = date(2025, 1, 21)`, `MAX_DAYS_AHEAD = 366`, `MAX_HEADING_PERIODS = 400`, and two pure functions the tests may call directly:
  ```python
  def fleet_figures(days: list[dict[str, Any]], rows: list[dict[str, Any]]) -> dict[str, Any]
  def header_figures(rows: list[dict[str, Any]], shift_by_day: dict[date, int]) -> dict[str, Any]
  ```
- SQL is two plain reads by date range (`_query_heading_days(first, last)`, `_query_heading_header_days(first, last, header)`) plus `MAX(captured_at)`. Every sum, period and comparison is done in Python over those rows (a full year is about 4,000 rows).

**Routes** (all `GET`, `require_api_key`, `known_query(...)` with exactly the parameters listed; ranges default to the 30 days ending today):

| Route | Parameters | Answers |
|---|---|---|
| `/v2/heading/summary` | `date` | `periods.day`, `wtd`, `mtd`, `qtd`, `ytd`, each a fleet period with `priorYear`; `dayChangePct` (actual studs against the previous business day) |
| `/v2/heading/totals` | `from`, `to`, `period` (default `total`), `compare` (`priorYear`) | one fleet period per period; periods with no stored day are still listed, with zeros |
| `/v2/heading/headers` | `from`, `to`, `period` (default `total`), `header`, `order` (`desc` default, `asc`) | one row per header per period, ranked by percent of plan |
| `/v2/heading/days` | `from`, `to` | the day list behind `/totals` |
| `/v2/heading/headers/daily` | `from`, `to`, `header` | the header-day rows behind `/headers`, with Core's own per-day figures |

`meta` on every collection: `total`, `from`, `to`, `period` where it applies, `recordsFrom` (`2025-01-21`), `capturedAt` (latest `captured_at`, with offset, as `loadedAt` is in sales).

Refused with 422 naming the field: `to` before `from` (`from`); `to` more than 366 days ahead (`to`); an unknown `period`, `compare` or `order`; a breakdown of more than 400 periods (`period`, message "ask for a longer period"). An unknown parameter is 400 (from `known_query`). An unknown `header` is an empty list, not an error.

**Wire shapes** (`schemas/heading.py`, all `CamelModel`; `from` / `to` use `Field(alias=...)` as the sales schemas do):

```python
class HeadingPlan(CamelModel):          # only days that had a plan
    days: int
    plan_studs: float
    actual_studs: int
    percent_of_plan: float | None
    planned_hours: float
    hours_run: float
    hours_percent: float | None
    planned_rate: int | None
    actual_rate: int | None
    rate_percent: float | None
    planned_uptime_percent: float | None
    uptime_percent: float | None

class HeadingRecorded(CamelModel):      # the figure entered at end of day
    days: int
    actual_studs: float | None          # null when no day in the period has one

class HeadingBacklog(CamelModel):
    start: int | None
    start_date: date | None
    end: int | None
    end_date: date | None

class HeadingPrior(CamelModel):
    start: date = Field(alias="from")
    end: date = Field(alias="to")
    basis: str                          # sameWeekdays | sameDates
    actual_studs: int | None            # null: the period starts before the records do
    headers_reporting: int | None
    percent_of_plan: float | None
    change_pct: float | None

class HeadingPeriod(CamelModel):
    start: date = Field(alias="from")
    end: date = Field(alias="to")
    actual_studs: int                   # every stud the machines counted, plan or no plan
    days_run: int
    headers_reporting: int
    actual_rate: int | None
    plan: HeadingPlan | None
    recorded: HeadingRecorded
    backlog: HeadingBacklog
    prior_year: HeadingPrior | None = None   # only with compare=priorYear, and always in /summary

class HeadingSummary(CamelModel):
    day: date = Field(alias="date")
    previous_business_day: date
    periods: dict[str, HeadingPeriod]
    day_change_pct: float | None
    records_from: date
    captured_at: LocalDateTime | None

class HeaderPlan(CamelModel):           # only the days this header had planned volume
    days: int
    planned_studs: int
    actual_studs: int
    percent_of_plan: float | None
    planned_hours: float
    hours_run: float
    hours_percent: float | None
    planned_rate: int | None
    actual_rate: int | None
    rate_percent: float | None
    uptime_percent: float | None

class HeaderPeriod(CamelModel):
    header: str
    start: date = Field(alias="from")
    end: date = Field(alias="to")
    actual_studs: int
    days_run: int
    actual_rate: int | None
    plan: HeaderPlan | None
    ranked: bool
    not_ranked_reason: str | None       # noPlan | noMachineData

class HeadingDay(CamelModel):
    day: date = Field(alias="date")
    has_plan: bool
    plan_status: str | None
    plan_studs: float | None
    plan_rate: float | None
    recorded_actual_studs: float | None
    recorded_actual_rate: float | None
    backlog_start: int | None
    backlog_end: int | None
    actual_studs: int
    percent_of_plan: float | None
    headers_running: int
    is_final: bool
    captured_at: LocalDateTime

class HeaderDay(CamelModel):
    day: date = Field(alias="date")
    header: str
    source: str                         # roster | orphan | hourly
    planned_hours: float
    planned_rate: int
    planned_volume: int
    actual_studs: int
    online_minutes: int
    active_minutes: int
    shift_studs: int | None
    shift_active_minutes: int | None
    actual_rate: int | None
    volume_percent: int | None
    rate_percent: int | None
    planned_uptime_percent: float | None
    actual_uptime_percent: float | None
    is_final: bool
```

**The arithmetic** (percents to one decimal, rates to a whole number, hours to one decimal; any ratio with a zero or missing denominator is null; a ratio is taken from unrounded sums):

Fleet period, over the stored days `D` and header rows `R` inside it:
- `actualStuds` = sum of `actual_studs` over `R`. `daysRun` = days whose rows sum above 0. `headersReporting` = distinct headers with `online_minutes > 0`. `actualRate` = `actualStuds` / (sum of `active_minutes` / 60).
- `P` = days with `has_plan` and `plan_studs > 0`. `plan` is null when `P` is empty. Otherwise, with `RP` = rows on `P` days:
  - `days` = count of `P`; `planStuds` = sum of `plan_studs`; `actualStuds` = sum of `actual_studs` over `RP`; `percentOfPlan` = actual / plan × 100.
  - `H` = rows of `RP` with `row_source = 'roster'` and `planned_hours > 0`. `plannedHours` = sum of `planned_hours` over `H`; `hoursRun` = sum of `shift_active_minutes` over `H` / 60; `hoursPercent` = `hoursRun` / `plannedHours` × 100; `plannedUptimePercent` = sum of `planned_hours × 60` over `H` / sum of the day's `shift_minutes` over `H` × 100; `uptimePercent` = sum of `shift_active_minutes` over `H` / the same denominator × 100.
  - `plannedRate` = `planStuds` / sum of `planned_hours` over rows of `RP` with `planned_rate > 0` (orphans included, as Core's `plannedHeaderRate` does); `actualRate` = `plan.actualStuds` / (sum of `active_minutes` over `RP` / 60); `ratePercent` = `actualRate` / `plannedRate` × 100.
- `recorded.days` = days with `recorded_actual_studs` not null; `recorded.actualStuds` = their sum, null when there are none.
- `backlog.start` / `startDate` = `backlog_sos` of the earliest day that has one; `backlog.end` / `endDate` = `backlog_eos` of the latest day that has one.
- `priorYear`: the range from `prior_range(first, last, weekdays=period in ("day", "week"))` (`/summary`: weekdays for `day` and `wtd`). `actualStuds`, `headersReporting` and `percentOfPlan` are that range's own figures, all null when its `from` is before `HEADING_RECORDS_FROM`; `changePct` = `pct_change(actualStuds, prior.actualStuds)`.

Header period, over one header's rows in the period:
- `actualStuds`, `daysRun` (rows with `actual_studs > 0`), `actualRate` as above over all its rows.
- `V` = rows with `planned_volume > 0`. `plan` is null when `V` is empty. Otherwise `days`, `plannedStuds` (sum of `planned_volume`), `actualStuds` (over `V`), `percentOfPlan`; `H` = rows with `row_source = 'roster'` and `planned_hours > 0` gives `plannedHours`, `hoursRun`, `hoursPercent`, `uptimePercent` as for the fleet; `plannedRate` = sum of `planned_volume` / sum of `planned_hours` over rows with `planned_rate > 0` and `planned_hours > 0`; `actualRate` over `V`; `ratePercent`.
- `ranked` = `plan` is not null and the header has `online_minutes > 0` somewhere in the period. `notRankedReason` = `noPlan` when `plan` is null, `noMachineData` when it has a plan and no online minutes, else null.
- Order within a period: ranked headers by `plan.percentOfPlan` (`desc` highest first, `asc` lowest first; ties by name), then the unranked ones by name.

Day row (`/days`): `actualStuds` and `headersRunning` (rows with `active_minutes > 0`) from that day's rows; `percentOfPlan` = `actualStuds` / `plan_studs` × 100, null without a plan or with `plan_studs` of 0; `backlogStart` / `backlogEnd` are `backlog_sos` / `backlog_eos`.

- [ ] **Step 1: Move the helpers to `periods.py`, run the existing suite**

Run: `cd /e/wt/fastapi-heading && E:/connectFastAPI/venv/Scripts/python.exe -m pytest -q -o addopts=""`
Expected: 223 passed, as before the move (a refactor under existing tests; no new test).

- [ ] **Step 2: Write the failing tests in `tests/test_v2_heading.py`**

Follow `tests/test_v2_sales.py`: a `HeadingDB(APIDBv2)` whose `_rows` answers from marker-keyed handlers (`"FROM heading_days"`, `"FROM heading_header_days"`, `"MAX(captured_at)"`), filtering canned rows by the date parameters the statement binds; builders `day_row(day, **over)` and `header_row(day, header, **over)` with every column defaulted; the real routes through `TestClient`.

The shared data set (every figure made up):

```python
THU, SAT = date(2026, 11, 12), date(2026, 11, 14)
DAYS = [
    day_row(THU, has_plan=1, plan_id=412, plan_status="COMPLETED", plan_studs=Decimal("100000.00"), plan_rate=Decimal("40000.00"),
            recorded_actual_studs=Decimal("60000.00"), backlog_sos=900000, backlog_eos=850000, shift_minutes=510),
    day_row(SAT, has_plan=0, shift_minutes=510),
]
ROWS = [
    header_row(THU, "NATIONAL_1", planned_hours=Decimal("7.5"), planned_rate=6000, planned_volume=45000, actual_studs=36000,
               online_minutes=360, active_minutes=360, shift_active_minutes=340, shift_studs=34000),
    header_row(THU, "SP11", planned_hours=Decimal("7.5"), planned_rate=4000, planned_volume=30000, actual_studs=27000,
               online_minutes=405, active_minutes=405, shift_active_minutes=400, shift_studs=27000),
    header_row(THU, "RETIRED_1", row_source="orphan", planned_hours=Decimal("5.0"), planned_rate=5000, planned_volume=25000),
    header_row(THU, "FENG_PEI_1", actual_studs=2000, online_minutes=30, active_minutes=30, shift_active_minutes=30, shift_studs=2000),
    header_row(SAT, "SP11", row_source="hourly", actual_studs=5000, online_minutes=60, active_minutes=60,
               shift_active_minutes=None, shift_studs=None),
]
```

```python
def test_totals_for_a_range_count_every_stud_and_compare_only_planned_days(client):
    [p] = client.get("/v2/heading/totals?from=2026-11-12&to=2026-11-14", headers=H).json()["data"]
    assert (p["actualStuds"], p["daysRun"], p["headersReporting"]) == (70000, 2, 3)
    assert p["actualRate"] == 4912                      # 70000 / (855 / 60)
    assert p["plan"] == {"days": 1, "planStuds": 100000.0, "actualStuds": 65000, "percentOfPlan": 65.0,
                         "plannedHours": 15.0, "hoursRun": 12.3, "hoursPercent": 82.2, "plannedRate": 5000,
                         "actualRate": 4906, "ratePercent": 98.1, "plannedUptimePercent": 88.2, "uptimePercent": 72.5}
    assert p["recorded"] == {"days": 1, "actualStuds": 60000.0}
    assert p["backlog"] == {"start": 900000, "startDate": "2026-11-12", "end": 850000, "endDate": "2026-11-12"}
    assert "priorYear" not in p

def test_a_range_with_no_planned_day_has_no_plan_block(client):
    [p] = client.get("/v2/heading/totals?from=2026-11-14&to=2026-11-14", headers=H).json()["data"]
    assert (p["actualStuds"], p["plan"], p["recorded"]) == (5000, None, {"days": 0, "actualStuds": None})

def test_a_closed_plan_with_nothing_recorded_is_null_not_zero(client, db):
    # THU's recorded_actual_studs None -> recorded == {"days": 0, "actualStuds": None}; plan.percentOfPlan still 65.0

def test_totals_by_day_lists_days_with_nothing_as_zeros(client):
    data = client.get("/v2/heading/totals?from=2026-11-12&to=2026-11-14&period=day", headers=H).json()["data"]
    assert [(p["from"], p["actualStuds"]) for p in data] == [("2026-11-12", 65000), ("2026-11-13", 0), ("2026-11-14", 5000)]

def test_prior_year_matches_weekdays_for_a_day_and_dates_for_a_month(client):
    [d] = client.get("/v2/heading/totals?from=2026-11-12&to=2026-11-12&period=day&compare=priorYear", headers=H).json()["data"]
    assert (d["priorYear"]["from"], d["priorYear"]["basis"]) == ("2025-11-13", "sameWeekdays")
    [m] = client.get("/v2/heading/totals?from=2026-11-01&to=2026-11-30&period=month&compare=priorYear", headers=H).json()["data"]
    assert (m["priorYear"]["from"], m["priorYear"]["to"], m["priorYear"]["basis"]) == ("2025-11-01", "2025-11-30", "sameDates")

def test_prior_year_before_the_records_start_is_null(client):
    [m] = client.get("/v2/heading/totals?from=2026-01-01&to=2026-01-31&period=month&compare=priorYear", headers=H).json()["data"]
    assert (m["priorYear"]["actualStuds"], m["priorYear"]["percentOfPlan"], m["priorYear"]["changePct"]) == (None, None, None)

def test_prior_year_change_is_against_the_prior_actual(client, db):
    # add 2025-11-13 rows summing 52000 -> the THU day's priorYear.actualStuds 52000, changePct 25.0

def test_headers_rank_by_percent_of_plan_and_list_the_rest_apart(client):
    data = client.get("/v2/heading/headers?from=2026-11-12&to=2026-11-14", headers=H).json()["data"]
    assert [(h["header"], h["ranked"], h["notRankedReason"]) for h in data] == [
        ("SP11", True, None), ("NATIONAL_1", True, None), ("FENG_PEI_1", False, "noPlan"), ("RETIRED_1", False, "noMachineData")]
    sp11 = data[0]
    assert (sp11["actualStuds"], sp11["daysRun"]) == (32000, 2)          # Saturday's 5000 counts as made
    assert (sp11["plan"]["plannedStuds"], sp11["plan"]["actualStuds"], sp11["plan"]["percentOfPlan"]) == (30000, 27000, 90.0)
    assert data[1]["plan"]["percentOfPlan"] == 80.0 and data[2]["plan"] is None
    assert (data[3]["plan"]["plannedStuds"], data[3]["plan"]["percentOfPlan"]) == (25000, 0.0)

def test_order_asc_puts_the_worst_ranked_header_first(client):
    data = client.get("/v2/heading/headers?from=2026-11-12&to=2026-11-14&order=asc", headers=H).json()["data"]
    assert [h["header"] for h in data] == ["NATIONAL_1", "SP11", "FENG_PEI_1", "RETIRED_1"]

def test_one_header_over_time(client):
    data = client.get("/v2/heading/headers?from=2026-11-01&to=2026-11-30&period=week&header=SP11", headers=H).json()["data"]
    # only SP11 rows, one per week that has a row for it; the week from 2026-11-09 has actualStuds 32000

def test_header_figures_on_planned_days(client):
    # NATIONAL_1: plannedHours 7.5, hoursRun 5.7, hoursPercent 75.6, plannedRate 6000, actualRate 6000, ratePercent 100.0, uptimePercent 66.7

def test_days_is_the_list_behind_the_totals(client):
    data = client.get("/v2/heading/days?from=2026-11-12&to=2026-11-14", headers=H).json()["data"]
    assert [(d["date"], d["hasPlan"], d["actualStuds"], d["percentOfPlan"], d["headersRunning"]) for d in data] == [
        ("2026-11-12", True, 65000, 65.0, 3), ("2026-11-14", False, 5000, None, 1)]
    assert (data[0]["planStatus"], data[0]["recordedActualStuds"], data[0]["backlogStart"], data[0]["backlogEnd"]) == ("COMPLETED", 60000.0, 900000, 850000)

def test_headers_daily_returns_core_s_own_day_figures(client): ...
    # /v2/heading/headers/daily?from=2026-11-12&to=2026-11-12&header=NATIONAL_1 -> one row, source "roster",
    # volumePercent / ratePercent / actualUptimePercent exactly as stored; an hourly row has them null

def test_summary_has_five_periods_each_with_its_prior_year(client):
    body = client.get("/v2/heading/summary?date=2026-11-12", headers=H).json()
    assert set(body["periods"]) == {"day", "wtd", "mtd", "qtd", "ytd"}
    assert body["periods"]["wtd"]["from"] == "2026-11-09" and body["periods"]["day"]["priorYear"]["basis"] == "sameWeekdays"
    assert body["periods"]["ytd"]["priorYear"]["actualStuds"] is None       # 2025-01-01 is before the records
    assert (body["previousBusinessDay"], body["recordsFrom"]) == ("2026-11-11", "2025-01-21")

def test_day_change_is_against_the_previous_business_day(client, db): ...   # 2026-11-11 rows summing 52000 -> dayChangePct 25.0

@pytest.mark.parametrize("query, field", [
    ("/totals?from=2026-11-14&to=2026-11-12", "from"), ("/totals?to=2099-01-01", "to"), ("/totals?period=fortnight", "period"),
    ("/totals?compare=lastWeek", "compare"), ("/headers?order=best", "order"),
    ("/totals?from=2025-01-21&to=2026-11-12&period=day", "period"),
])
def test_bad_parameters_are_422_naming_the_field(client, query, field):
    r = client.get("/v2/heading" + query, headers=H)
    assert r.status_code == 422 and field in r.json()["errors"]

def test_an_unknown_parameter_is_400_and_a_missing_key_is_refused(client): ...
def test_an_unknown_header_is_an_empty_list(client): ...
def test_meta_says_where_the_records_start_and_when_they_were_captured(client): ...
def test_a_second_identical_request_is_a_cache_hit(client): ...     # X-Cache: MISS then HIT
def test_no_statement_carries_a_bare_percent_sign(client, db): ...  # every sent SQL: sql.replace("%s", "") has no "%"
```

- [ ] **Step 3: Run and see them fail** (404 on every route).

- [ ] **Step 4: Implement `heading_reads.py`, `schemas/heading.py`, `routers/heading.py`; add the mixin, the cache and the router registration**

The router's module docstring says what a caller must know: actual studs are the machines' whole-day count; `plan` blocks cover only days that had a plan; `recorded` is the figure entered at end of day and is often missing; records start 2025-01-21 and before 2025-04-10 only some headers had sensors (`headersReporting` shows how many); today's rows are provisional (`isFinal: false`); `backlog.end` is missing for days nobody closed, and the next day's `backlog.start` stands in.

- [ ] **Step 5: Run the file, the whole suite, and the scoped lint and format checks from Global Constraints**

Expected: all pass; `git status` shows no v1 file changed.

- [ ] **Step 6: Commit**

```bash
git add src/connectfastapi/v2 tests/test_v2_heading.py
git commit -m "feat(v2): /v2/heading reads heading plan-versus-actual history"
```

---

### Task 6: Deploy and write it down (owner's go-ahead required)

**Files:** docs only, on `main` after the merges: compute `.claude/PROGRESS.md`, `.claude/IMPROVEMENTS.md`, `.claude/CLAUDE.md`, `.claude/skills/compute-v2-slice/SKILL.md`; FastAPI `.claude/PROGRESS.md`, `.claude/CLAUDE.md`, `.claude/skills/fastapi-endpoint/SKILL.md`; laragon `.claude/skills/core-api-consumers/SKILL.md` and `.claude/CLAUDE.md` (left uncommitted there); the memory file `project_connectbot_v2_roadmap.md`.

- [ ] **Step 1: Gates on a fresh checkout of each branch.** Compute: the four gates. FastAPI: pytest and the scoped ruff checks. Expected: clean.

- [ ] **Step 2: The pre-deploy proof.** Run Task 4 Step 5 again from the compute worktree. Expected: `0 contract errors`.

- [ ] **Step 3: Merge compute and apply the schema.**

```bash
cd /e/connectCompute && git merge --no-ff v2-heading -m "Merge v2-heading: the heading v2 slice"
/e/xampp/mysql/bin/mysql.exe -u root < sql/iwt_compute_schema.sql
```
Then confirm, read-only, that `SHOW COLUMNS` of both heading tables equals `TABLES`' keys plus columns. Expected: equal.

- [ ] **Step 4: Restart compute and watch the first runs.**

`curl -X POST http://127.0.0.1:3000/ops/api/actions/python/compute/restart`, then from `job_runs` and `job_schedule`:
- `job_schedule` lists 24 jobs, with `heading_today` (every 15 min) and `heading_daily_final` (00:20);
- the startup catch-up of `heading_daily_final` succeeded and `heading_days` holds the 7 days to yesterday, all `is_final = 1`;
- in business hours, a `heading_today` run succeeded and today's rows are `is_final = 0`.

- [ ] **Step 5: Queue the history.**

```bash
E:/connectCompute/venv/Scripts/python.exe -m tools.backfill heading days --from 2025-01-21 --note "phase 4 first load" --by claude
```
Expected: one `backfill_requests` row, `pending`, to yesterday. It runs after 19:30.

- [ ] **Step 6: Merge FastAPI, restart it, smoke the routes over HTTP.**

`git merge --no-ff v2-heading` in `e:\connectFastAPI`, restart through the ops API, then with the API key from its `.env` (never printed): the five routes answer 200; `/v2/heading/totals?period=fortnight` is 422; `?frm=x` is 400; no key is refused; and for yesterday, `/v2/heading/days` `actualStuds` equals the sum of `headers[].actualStuds` in the Core API's own answer for that date (print `equal` or `differs`). `/v1/metrics/heading*` still answer as before.

- [ ] **Step 7: The stored week equals Core.**

Run: `E:/connectCompute/venv/Scripts/python.exe -m tools.heading_check --from <7 days ago>`
Expected: `7 days compared, 0 differences`.

- [ ] **Step 8: Write the docs** (statements true now; prune as much as is added).
- Compute `PROGRESS.md`: the slice, the first slice that calls Core; what "actual" means; the three data facts from the research section. `IMPROVEMENTS.md`: a "0. v2 heading slice: what is left" section with the morning-after check, v1 `heading_daily` listed as ready to retire once the bot has moved (the owner's call), and any deferred minor. `CLAUDE.md`: the two tables, `v2/core.py`, the rule "a v2 job may GET the Core API through `ctx.core_api()`; it never writes there".
- `compute-v2-slice` skill: a section "Does the Core API have an endpoint for it?" before the porting steps: where it does, call it with `ctx.core_api()`, pin the fields stored in a shape, cross-check what can be cross-checked, and write SQL only where Core has no endpoint; the heading slice is the worked example.
- FastAPI docs: the five routes and the definitions from the router docstring.
- laragon `core-api-consumers` skill: compute now calls `GET /heading/planning` with its key; a changed field or shift clock there means updating `PLANNING_SHAPE` or `shift_minutes` in `e:\connectCompute\src\connectcompute\v2\jobs\heading_rules.py`, and `python -m tools.heading_check --dry-run` proves it. Laragon `.claude/CLAUDE.md`: one contract line saying the same.
- Memory: phase 4 deployed, what is open.

- [ ] **Step 9: Commit the docs** on `main` in compute and FastAPI (`docs: the heading v2 slice`), and this plan on connectBot `main`. Laragon's stay uncommitted.

---

### Task 7: The morning after (a later session)

- [ ] `backfill_requests`: the `heading.days` request is `done` with no error. `heading_days` runs from 2025-01-21 to yesterday with no gap (count equals the number of calendar days).
- [ ] `job_runs`: `heading_daily_final` succeeded at 00:20; `heading_today` ran every 15 minutes in business hours.
- [ ] `E:/connectCompute/venv/Scripts/python.exe -m tools.heading_check --from 2025-01-21` prints `0 differences`.
- [ ] One old month against the source: `/v2/heading/totals?from=2025-09-01&to=2025-09-30` `actualStuds` equals `SELECT SUM(studCount) FROM heading_rates` for September 2025 (print `equal` or `differs`). Its `plan.days` is 6.
- [ ] `/v2/heading/headers?from=2025-04-10&to=2025-10-17` lists `SP21-3` as not ranked, `noMachineData`, and no header named `SP-21-3`; `heading_header_days` holds no row under `SP-21-3`.
- [ ] With the owner's agreement: remove worktrees `E:\wt\compute-heading` and `E:\wt\fastapi-heading` and the `v2-heading` branches, delete this plan's ledger workspace, report.
