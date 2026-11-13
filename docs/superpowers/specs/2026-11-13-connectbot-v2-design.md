# connectBot V2: design and phase plan

## Context

connectBot answers ops questions in Slack. Today it runs on OpenRouter models and reads only
connectFastAPI `/v1`, which serves snapshots that connectCompute writes. Two things hold it back:

- **It can't answer much.** The log (about 216 questions since March) shows repeated misses:
  "how many quick shots did we sell last year", "how many machines have we made this year",
  "break that down by qtr", a part-number lookup. Adding one endpoint to the bot is a 13-step checklist.
- **Its data is second-hand.** Live state exists in the Connect Core API (`e:\laragon\www`, `:9090`),
  but the bot was kept off it because that API has 108 write routes behind a PIN-grade session.

Goal, in the owner's words: connectBot should answer all business-related questions to the best
of its ability, from the most current and accurate source.

Outcome: a bot whose brain is Claude, that reads live state from the Core API and history from
compute/FastAPI **v2**, reaches every read endpoint either one has, says plainly when it worked a
number out itself, and records what it could not answer. The bot leaves v1 entirely.

## Where things stand (checked 2026-11-13)

- **v1**: all 14 compute jobs ran successfully this morning. Besides the bot, 8080 reports, the daily
  roundup email, the TVs and Core's wire usage/demand endpoints read it. The three equipment jobs
  (`equipment_status`, `equipment_units`, `equipment_repairs`) have no reader found other than the bot.
- **v2**: only housekeeping is live (backfill runner, nightly Core drift check, database backup). No
  data tables are served.
- **Equipment v2 slice**: built 2026-10-14, never committed or deployed. FastAPI side: 19 tests pass.
  Compute side: one failing test, the drift check, because Core's build-needs code changed after the port.
- **Core API**: 73 read routes, 108 write routes, no key auth, no date-range parameters, no sales dollars.

## Decisions

Made by the owner in this session:

1. **Hybrid sources.** Core API and compute/FastAPI both stay; compute keeps improving.
2. **A read-only Core API key is built**, and the server enforces read-only.
3. **All four question types matter**: equipment over time, lookups, live current state, sales over time.
4. **No official total → work it out, labelled.** The bot counts from records and says so.
5. **Access: anyone who can message the bot**, as today, guests included. No audience check.
6. **Money**: `SALES_ACCESS_USERS` sees sales and sell prices (including quote sell totals). Part
   costs, margins and internal labour/overhead rates are stripped for everyone, the allowed list included.
7. **The bot abandons Fast v1. The v2 slices are built first**, and the bot launches on Core and v2
   only, with nothing it answers today lost.
8. **Compute and Core share one set of business logic.** New v2 slices call Core's endpoints with a
   read-only key and store what comes back, instead of re-writing Core's SQL. The equipment slice
   ships as built, since it is already proven to match Core.
9. **Large overnight computes are acceptable** to load about two years of history where it can be recovered.

My calls (correct any of these):

- **Reach by catalogue.** One catalogue lists every read endpoint on Core and v2; Claude's tools are
  generated from it. Not hand-written per-tool code, and not a free "GET any URL" tool.
- **Claude runs inside the existing Python bot** through the Anthropic SDK, with an API key from the
  Claude Console. Not a Console-hosted agent: the tools must run on this server to reach LAN-only APIs.
- **Model `claude-opus-5-5`**, effort `medium`, both overridable in `.env`. At about one question a
  day cost is negligible, and the standing preference is correctness over cost.
- **OpenRouter, Ollama and the four routing layers are removed**, not kept as fallbacks.
- **Sales is the one figure compute owns.** Core has no sales logic, so the definition lives in
  compute (taken from v1's sales job, which matches the 8080 roundup), and 9090 pages read it from
  Fast, as they already do for wire usage. Rule: each figure has one owner; the other side reads it.
- **Compute gets its own Core key**, separate from the bot's, so either can be revoked alone.
- **Purchase-order amounts count as costs**, so they are stripped for everyone.
- **Dollar figures are answered only in direct messages.** In a channel the bot asks the user to DM it.
- **Conversation history is per user**, so a follow-up from someone outside the allowed list never
  inherits an allowed user's earlier turns in a shared thread.
- **Order of work**: Core key → ship equipment slice → sales slice → heading slice → bot. Stop for
  review after each.
- **Switching v1 off is not part of this project.** 8080 reports, the roundup email and the TVs
  still read it. After cutover, the v1 jobs only the bot read can stop; that is the owner's call.

## Approaches considered

| Approach | Trade-off | Verdict |
|---|---|---|
| Hand-written tool per question type | Most controlled; every new question type needs code | Rejected: can't meet "answer everything" |
| Generic "GET any endpoint" tool | Widest reach at once; no allowlist, no money gating, model totals rows in its head | Rejected: dollars leak, numbers unreliable |
| **Catalogue-driven tools** | Reach of the generic tool, control of the hand-written ones; one catalogue entry per endpoint | **Chosen** |
| Console-hosted Managed Agent | Prompt editable without a deploy; beta, more moving parts, tools still run locally | Rejected for now |
| Core API only | Simplest; no date ranges and no sales dollars in Core | Rejected: fails two of the four question types |
| Keep v1 as a stopgap for the bot | Bot ships sooner; bot keeps a dependency on frozen v1 | Rejected by the owner: v2 slices first |
| Compute re-writes Core's SQL per slice | Independent of 9090 uptime; large port per slice, drift upkeep (already tripped once) | Kept only for the finished equipment slice |
| **Compute calls Core and stores results** | One implementation, no drift; snapshots depend on 9090 being up | **Chosen** for new slices |

### What history can be recovered

- **Heading**: Core's planning endpoint takes any date, so past days load by calling it per day. How
  far back plan data goes is checked at the start of phase 4.
- **Equipment activity**: from the equipment event log, which starts 2025-01-24 (about 22 months).
- **Sales**: from the Sage tables in PostgreSQL; the available range is checked at the start of phase 3.
- **Past-day state** (for example stock on a date last year) cannot be rebuilt. It accumulates from
  the day each snapshot job starts.

## Design

### Which source owns what

One owner per concept, so a figure never has two competing answers.

| Question | Owner | Why |
|---|---|---|
| Lookups: serial, part, lot, spool, heat, cert, order, customer, pallet, `/search` | Core | One record as it is now |
| Live state: headers, plan vs actual today, on-deck, lot/trim backlog totals, stock, open builds, build needs, open repairs, open orders, wire inventory | Core | Core is the definition; no snapshot lag |
| Wire usage and demand forecast | Core's `/livewire/usage`, `/livewire/demand` | The bot calls Core; what Core reads underneath is Core's concern |
| Equipment over time: built / shipped / repaired per period and model | Fast `/v2/equipment` (phase 2) | Official history |
| Sales dollars and equipment sold: daily, summary, trend, by window | Fast `/v2` sales slice (phase 3) | Core holds no sales dollars |
| Heading on past days: plan vs actual per header and fleet | Fast `/v2` heading slice (phase 4) | Core has no date ranges |
| Anything with records but no total (for example backlog broken down by stud size) | Core, worked out and labelled | Until a slice or endpoint exists |

Every reply's footer names each source used and its as-of time (Core: live; v2: snapshot time).
A reply that combines live and snapshot data says so.

### Phase 1: read-only key on the Core API (`e:\laragon\www`)

Follows the header-Pi device-token pattern already in the tree.

**How it reaches 9090.** Apache serves the `e:\laragon\www` working tree directly (branch `beta`),
so an edit there is live on save, and the tree has 16 uncommitted files of unrelated work. Build in a
git worktree; the check script dispatches the router in-process, so no second port is needed. Merge
to `beta` only when the owner says, without touching the uncommitted files, then run one smoke test
against the served instance.

- **Table** `api_keys` in `iwt_db`: name, SHA-256 key hash, list of extra permission keys granted,
  issued-at, revoked-at. Created by `bin/apply-api-keys.php` (pattern: `bin/apply-header-devices.php`).
- **Minting** `bin/issue-api-key.php <name> [--grant=...] [--revoke]` prints the key once and stores
  only the hash (pattern: `bin/issue-header-token.php`, `HeaderDeviceRepository`).
- **Enforcement in `src/Http/Router.php` `guard()`** (line 176). A request carrying `X-API-Key`
  takes the key path and never falls back to a session:
  - unknown or revoked key → 401;
  - any method other than GET/HEAD → 403 `read-only-key`, before a controller is constructed;
  - `@public` and `@authenticated` routes pass; a named permission passes only if granted to that key.
- **`src/Support/CurrentUser.php`**: when a key is active, `login()` returns a fixed service login and
  `can()` answers from the key's grants, without starting a session. No cookie and no CSRF token are
  ever issued to the bot.
- **Write handle refused.** Wherever the `connect_rw` connection is opened, refuse when a key is
  active, so a GET handler that writes by mistake still cannot.
- **Audit** every GET-routed handler for side effects; anything that writes is fixed or left out of the catalogue.
- **Bot key grants**: only what catalogue endpoints need (`equipment_repair_edit` for the parts list,
  `orders_quote_manage` for quotes). Never `manage_roles` or `manage_groups`. Granting these is safe
  only because the key is GET-only. The key sees cost fields; the bot strips them (phase 5).
- **Check script** `bin/check-api-keys.php` (pattern: `bin/check-header-telemetry.php`): no key → 401;
  valid key GET → 200; valid key on **every write route in `routes/api.php`** → 403; revoked → 401;
  ungranted permission → 403; no `Set-Cookie` on key requests; session behaviour unchanged.
- Docs: laragon `.claude/CLAUDE.md` auth section and `views/pages/myIWT/api/core.php`.
- Two keys are minted: `connectcompute` (used from phase 4) and `connectbot` (phase 5).

Creating the table is a change to the live database shared with 8080; confirm with the owner before applying.

### Phase 2: ship the equipment v2 slice (`E:\wt\compute-equipment`, `E:\wt\fastapi-equipment`)

- **First, commit both worktrees as they are** on `v2-equipment`; the work has sat uncommitted since 2026-10-14.
- Run the `core-api-sync` skill for the drift findings, re-run parity against Core.
- Merge, deploy through the ops API, queue the overnight backfill
  (`equipment events` from 2025-01-24, then `equipment activity`).
- Done when `/v2/equipment/activity` is live and the 2025 QUICKSHOT built count reads 86, as the
  slice's own notes expect.

### Phase 3: sales v2 slice (connectCompute + connectFastAPI)

Covers what v1 `sage_daily` and `equipment_sold` serve: daily sales, summary, trend over a window,
equipment sold by window and model. Uses the `compute-v2-slice` and `fastapi-endpoint` skills.

- Compute owns this definition (see "My calls"). It is taken from v1 `sage_daily` and
  `equipment_sold`, and settled days must match the 8080 roundup page.
- At phase start, collect the sales questions the bot must answer (week to date, year to date,
  versus quota, versus last year, by quarter) before the tables are fixed.
- Backfill about two years overnight through the existing backfill queue, as far as the Sage data goes.

### Phase 4: heading v2 slice, the first "call Core" slice (connectCompute + connectFastAPI)

Daily plan vs actual per header and fleet-wide, kept as history.

- **New in compute**: a GET-only Core client (`X-API-Key`, the `connectcompute` key) with the same
  GET-only guard test the bot's clients have. No ported SQL, no `PORTS.toml` entry, no drift check
  for this slice: it stores what `/heading/planning?date=` returns.
- Jobs follow the existing v2 tiers: an intraday job stores today's provisional rows; an overnight
  job stores the final rows, with startup catch-up.
- **Backfill**: one Core call per past day, overnight only, through the backfill queue, back about
  two years or to the first day with plan data.
- If 9090 is down a snapshot is skipped and logged; the overnight final catches up. Laragon's Apache
  is not a Windows service today, which is worth fixing but is outside this project.
- Update the `compute-v2-slice` skill: where Core has an endpoint, call it; write SQL only where it has none.
- Collect the heading-history questions first (yesterday, week to date, a named header over time).

### Phase 5: the bot brain (`e:\connectBot`)

Built in a worktree on a `v2` branch; the running bot is untouched until cutover. Can be developed
alongside phases 3 and 4; cutover waits for them.

**New**
- `claude_client.py`: Anthropic SDK (`anthropic` added to `requirements.txt`). Adaptive thinking,
  prompt caching on system prompt and tools, server-side refusal fallback on by default, typed error handling.
- `catalog/` + `catalog.py`: one entry per read endpoint: name, source (`core` | `v2`), path,
  parameters, what it answers and when not to use it, money level per field, field notes. Tool
  definitions and the "what can you do" text are generated from it. No `/v1` entry is allowed.
- `core_client.py`: GET-only, `X-API-Key`, base `http://127.0.0.1:9090/api/v1`. Core's 400
  "unknown parameter, allowed are…" goes back to Claude so it can correct itself.
- `agent_loop.py`: one Claude tool loop per question, replacing the classifier, keyword router,
  tool router and intent parser. Direct tool calls for lookups and official totals; programmatic
  tool calling (Claude writes a short script in the code-execution tool that pages and counts) when
  it has to work a number out. Only offered tools ever run.
- **Labelled worked-out answers**: if code execution ran in the turn, the reply carries
  "Worked out from N records, not an official total". Set by the bot, not left to the model.
- **Question log** `logs/questions.jsonl`: question, Slack user id, tools called, and outcome
  (`answered` | `worked_out` | `no_data` | `no_endpoint` | `error`). Claude reports a missing
  endpoint through a `report_gap` tool. This list drives what gets built next in Core and compute.
- `python -m connectbot.ask "question"`: runs the whole path without Slack, for testing while the
  old bot is still live and for the eval set.
- `evals/questions.jsonl`: built from the real business questions in `logs\connectbot.log` and the
  routing rows in `tests/test_keyword_routing.py`: expected source and tools, tools that must not be
  called. **Cutover gate**: the money-gate and no-write rows pass 100%; for the rest, the owner reads
  the answers and decides.

**Kept**
- `handlers.py` (Slack events, loading animation, `[DEV]` traces), `notification_bridge.py` (untouched).
- `answer_spec.py` / `answer_renderer.py`: Claude still names fields and the renderer fills in KPI
  and table values. Extended with a `computed` value type accepted only in worked-out turns. Each
  tool result returns its evidence key, fixing the `heading#2` gap.
- `api_client.py` stays GET-only and becomes the v2 client: catalogue-driven `get(path, params)`
  against `/v2`; its 20 `/v1` methods are deleted.
- Money gate, three levels per field or endpoint, applied in the client before Claude or its scripts
  see the data:
  - **hidden from everyone**: costs, margins, internal rates, PO amounts (for example part `unitCost`,
    the quote cost build-up from `QuotePricer`);
  - **allowed list only, DM only**: sales endpoints and sell prices (for example `sellTotal`). Quote
    endpoints are offered only to the allowed list;
  - **open**: everything else.
- Conversation history key gains the Slack user id (today it is `channel:thread`).

**Removed**
- `openrouter_client.py`, `ollama_client.py`, `intent_parser.py`, the routing rules and
  `_RETIRED_TOPICS` in `keyword_router.py`, `TOOL_DEFS`, the `USE_AGENT_MODE=false` dead code in
  `handlers.py`, the OpenRouter/Ollama settings, and every `/v1` call.
- `insights.py` facts keyed to v1 endpoints; a comparison the bot still needs comes from a v2
  endpoint or is worked out and labelled.

**Tests**
- Fakes move to the Anthropic message shape; add a fake Core server.
- The GET-only test covers both clients; a test fails if any catalogue path starts with `/v1`.
- Money-gate tests: hidden fields never reach Claude for any user; allowed-list fields never reach a
  non-allowed user or a channel reply.
- Catalogue tests: every entry valid; every GET in a pinned copy of Core's route list and FastAPI's
  `/v2` `openapi.json` is either catalogued or listed as excluded with a reason.
  `tools/catalog_drift.py` compares against the live APIs.

**Cutover**: evals pass through the CLI → merge → add keys to `.env` → restart through the ops API →
`[DEV]` checks in Slack. Rollback is the previous commit plus a restart; OpenRouter settings stay in
`.env` for the first week.

### After this build

- The question log decides the next Core endpoints (tickets, purchasing, KPIs) and v2 slices
  (backlog history, wire, plating).
- Owner's call: stop the v1 jobs nothing else reads.

## Safeguards and accepted risks

**Built into the plan**
- **Response-shape pins.** Every Core endpoint that compute stores or the bot catalogues has a pinned
  copy of its response shape. A compute job fails loudly, and the catalogue drift tool reports, when
  a field is renamed, removed or retyped. This replaces the drift alarm for "call Core" slices.
- **Core version on every snapshot.** Core reports its git commit (on `/health` or the response
  `meta`), and compute records it with each run, so a rule change can be traced to a date.
- **Contract note in laragon `.claude/CLAUDE.md`**: the catalogued GETs are read by compute and the
  bot; a shape change means updating the pins and the catalogue in the same change.
- **A consumer-sync skill in laragon `.claude/skills/`** (owner request, 2026-11-13), invoked by
  that tree's `docs-sync` skill whenever a session changed a route, a response shape, a permission
  or a business rule in the Core API. It names who reads what (compute's ported SQL and stored Core
  responses, FastAPI `/v2`, the bot's catalogue) and the check to run for each. A first version
  ships with phase 1's docs and states only what is true then; phases 2, 4 and 5 each extend it as
  part of being done (the equipment ports, the response-shape pins, the bot catalogue).
- **Keys travel only over `127.0.0.1`**; compute and the bot run on the same server as Core.
- **Text inside records cannot cause a write or reveal a hidden field**: the key is GET-only at the
  server, and the money gate runs in code before Claude sees the data.
- **Every phase ends deployed**, not just built. The equipment slice is committed at the start of phase 2.

**Accepted by the owner, not addressed here**
- 9090 is a beta tree edited live, and its Apache is not a Windows service. A bad save or a reboot
  stops the bot's live answers and compute's Core snapshots until it is back.
- Database backups stay on the same disk as the databases during the two-year backfills.
- The whole roadmap is approved at once; each phase still stops for review.

**Still on v1 after this build**
- Wire usage and demand reach the bot through Core, but Core reads them from v1. The
  `livewire_usage` and `livewire_material_shortage` jobs cannot stop until a wire v2 slice exists.

## Goals, non-goals, anti-goals

**Goals**: every read endpoint on Core and v2 reachable; exact numbers; honest labels; a record of
misses; no bot dependency on v1.

**Non-goals**
- Any write from the bot.
- Moving 8080 pages, the roundup email or the TVs off v1, or switching v1 off.
- Linking Slack users to Connect roles.
- New Core endpoints for tickets, purchasing or KPIs.
- Persisting conversation memory, charts, buttons, scheduled rundowns, the thread-reply fix.

**Anti-goals**
- A confident number that was worked out but not labelled.
- Any path where model output can cause a write.
- A sales figure or sell price reaching a user outside the allowed list, or a cost, margin or
  internal rate reaching anyone.
- A question the bot answers today that it can no longer answer after cutover.

## Critical files

- `e:\laragon\www\src\Http\Router.php` (guard), `src\Support\CurrentUser.php`, `routes\api.php`,
  `connectCoreAPI\src\Heading\HeaderDeviceRepository.php`, `bin\issue-header-token.php` (patterns)
- `E:\wt\compute-equipment\src\connectcompute\v2\` (`PORTS.toml`, `jobs\equipment.py`,
  `sources\equipment.py`), `E:\wt\fastapi-equipment\src\connectfastapi\v2\routers\equipment.py`
- `e:\connectCompute\.claude\skills\compute-v2-slice\SKILL.md`, `core-api-sync\SKILL.md`;
  v1 `sage_daily` and `heading_daily` jobs as the reference for phases 3 and 4
- `e:\connectBot\src\connectbot\`: `orchestrator.py`, `tool_router.py`, `handlers.py`,
  `api_client.py`, `answer_spec.py`, `answer_renderer.py`, `config.py`; `tests\conftest.py`
- `e:\connectBot\.claude\CLAUDE.md`, `IMPROVEMENTS.md` (#3, #4, #7, #8), `skills\connectbot\SKILL.md`

## Verification

- **Phase 1**: `bin/check-api-keys.php` passes; `curl -H "X-API-Key: …" http://127.0.0.1:9090/api/v1/equipment/stock`
  returns 200; the same key on a POST returns 403; a browser session still works as before.
- **Phase 2**: compute and FastAPI suites clean, parity zero differences, `job_schedule` lists the
  three equipment jobs, `/v2/equipment/activity` returns the expected 2025 count after backfill.
- **Phases 3 and 4**: suites clean; settled days match the reference (the roundup page for sales,
  Core's planning endpoint for heading); the backfill covers the agreed range; compute's Core client
  passes the GET-only test.
- **Phase 5**: `pytest`, `ruff check`, `ruff format --check`, `mypy` clean; the eval set through
  `python -m connectbot.ask`; then live `[DEV]` questions, one per question type, including one as a
  user outside the sales list and one that must produce the worked-out label. Every question type
  the old bot answered still gets an answer.

## Needed from the owner

- An Anthropic API key from the Claude Console, with billing and a monthly spend limit set (needed by phase 5).
- Approval to add the `api_keys` table to live `iwt_db`.
- The sales and heading-history questions the bot must answer, at the start of phases 3 and 4.
- Awareness that questions and the records Claude reads are sent to Anthropic. Today they go to
  OpenRouter and its providers, including free-tier models.

## How execution starts

1. Save this design to `e:\connectBot\docs\superpowers\specs\2026-11-13-connectbot-v2-design.md`.
2. Each phase begins with a task-level plan (`superpowers:writing-plans`), is built test-first, and
   ends with a stop for review.
3. At the end, `/docs-sync`: the connectBot rules and skill, the compute notes, and the Core API
   section of `e:\xampp\htdocs\CLAUDE.md`, which still describes the old 2-route copy with no auth.

## Left to the builder

- Catalogue file format, and exactly which Core GETs are excluded (admin, file bytes, `/me/*`).
- Round and time caps for the tool loop; whether the answer spec moves to structured outputs.
- How the write-handle refusal is wired in laragon's database layer.
- Table shapes for the sales and heading slices, after the owner's questions are collected.
- Whether the equipment slice's snapshot jobs later move to calling Core too.
