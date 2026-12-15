# connectBot progress log

Newest first. Add an entry whenever a change ships, with the date, what changed, and
why if it isn't obvious. Entries before 2026-10-07 were rebuilt from file
timestamps and the log, because the project had no git history. Their dates are
when the file was **last touched**, not necessarily when each feature landed.

## 2026-12-15: stud stock position
- New `core_studhub_stock_position` (`GET /studhub/stock-position?partId=&detail=`): per part on hand +
  in production - owed = projected, with a verdict (short / covered-by-lots / covered / no-demand). Sampled
  with `detail=1` so the lots[] and orders[] pins stay filled; the four figures, `onHandSource` and `verdict`
  pinned nullable by hand (null = source unreadable). `core_orders_items` now points here for "what to make".
  Eval row `core-stock-position` passed ($0.18).

## 2026-12-15: secondary step boards
- New `core_secondary_step_board` (`GET /secondary/steps/{step}`, step = threading | trimming | roll-sort |
  cleaning): lots in progress and waiting/paused at the step, oldest first, with part and age. Nullable part
  fields and `ageDays` pinned by hand. Eval row `core-step-board` passed ($0.17).

## 2026-12-15: heading performance by day
- New `core_heading_performance` (`GET /heading/performance?from=&to=`): Prior Performance's day list,
  up to 92 days, each day's plan, state and (when completed) actuals and hit goal, plus window totals.
  `totals` / `totals.averageRate` marked open (studs, not money); nullable `planId` / `plannedHeaderRate` /
  `planStuds` pinned by hand. Eval row `core-heading-performance` passed ($0.17).

## 2026-12-14: completed builds
- `core_equipment_builds` takes `status=open|completed`. Completed is the latest 150, newest first
  (`meta.capped`), the Completed Builds page's set; open is unchanged. `meta.status` / `meta.capped`
  pinned by hand. Eval row `core-builds-completed` passed ($0.17).

## 2026-12-14: ticket reads excluded
- Core added `GET /me/tickets` (your inbox or closed register) and `/me/tickets/{id}`. Both are
  scoped to the reader's resolver groups with no override, and the key is in no group, so they always
  read nothing here: excluded. Ticket history stays on the v2 ticket tools.

## 2026-12-14: sub-assemblies and machine BOMs
- Four new Core reads, all `@authenticated` and with no money: `core_equipment_subassemblies` (the
  register), `core_equipment_subassembly` (one sub: parts, children, the machines that list it),
  `core_equipment_product_boms` (every catalogue config with its BOM line counts) and
  `core_equipment_product_bom` (one config's tree, by `category`/`productName`/`spec` query, sampled on
  MACHINE/MODULAR/STD). No live sub has child sub-assemblies, so the `children[]` fields (and the
  sub's `machines[]`) are hand-written in the pins. Eval row `core-product-bom` passed ($0.18).

## 2026-12-14: the live plating board
- `core_secondary_plating` (`GET /secondary/plating`: lots at the plater, pounds out, lots ready to send) and
  `core_secondary_plating_shipments` (logged, not yet on a PO), both new Core reads with no money. The
  shipments pin's `data[]` fields are hand-written, since the list was empty. `GET /secondary/plating/pos`
  and `/{id}` are excluded: they need `secondary_plating_log` and carry the plater's rates.
  Eval row `core-plating-board` passed ($0.16).

## 2026-12-14: one repair in full
- `core_equipment_repair` (`GET /equipment/repairs/{ref}`, open or closed): equipment, intake, analysis,
  parts, dated notes (`noteLog`), history and pictures; a new Core read with no costs. Its shape pin also
  carries `noteLog[]` and `pictures.*[]`, added by hand because the sampled repair had none. Eval row
  `core-repair-detail` passed ($0.15).

## 2026-12-14: equipment parts purchase orders
- `core_equipment_part_orders` (`GET /equipment/parts/orders`, `status=open|closed`) and
  `core_equipment_part_order` (`/{id}`: lines, milestones, receipts, notes), both new Core reads.
  `items[].unitCost` is hidden. Eval row `core-part-orders-open` passed ($0.15).

## 2026-12-14: every history route catalogued
- 53 `/v2` routes moved from `excluded.toml` (or from no list) into `v2.toml`: daily stock snapshots, equipment
  parts, STUDHUB lot history and ESxD accuracy, plating, shipping, tickets, repair turnaround, header outages,
  wire receipts, wire demand and usage, the backlog reading. Text comes from FastAPI's descriptions through the
  pin. No response carries money; three count fields that match the money pattern are `open`.
- 13 Core routes the pin had not seen are excluded with reasons (shop-TV feeds, compute feeds, a form helper).
- The prompt went from 24,600 to 53,400 tokens (open asker), so a cold read is 13 cents. `QUESTION_MAX_DOLLARS`
  is 0.30 in `.env` (user, 2026-12-14); at 0.15 a cold question hit the limit before fetching.
- Group help text and `map.md` name the new areas. Ten eval rows (`hist-*`), all run and passed (two runs under the
  25-cent eval cap).

- The three cycling dots are gone. The placeholder starts as "Thinking…", becomes "Checking equipment…"
  (the catalogue group of each tool being called) and then "Writing the answer…", and is rewritten into the
  answer as before. `Agent.answer` takes an optional `on_step` hook; `handlers.step_text` words it, with
  `_STEP_NOUNS` for groups whose name does not read well. A new group needs no change.
- The hook runs on the answering thread, so the animation thread and its late-frame race are removed. Each
  step is one `chat.update`, at most two per round.
- Tried first and dropped the same day: Slack's native status (`assistant.threads.setStatus`; the app holds
  `assistant:write` and Slack accepts it). Slack draws it only inside the thread on the question, and the
  bot's DMs are flat, so it showed in a thread away from the answer. It would need answers posted in threads.
- User's note the same day: the 2026-12-03 setup is doing very well in daily use (recorded in `CLAUDE.md`).

## 2026-12-08: the rental fleet
- `core_equipment_rentals` reads Core's new `GET /equipment/rentals` (`@authenticated`, Connect `beta`
  3d09794): `units` lists each rental (READY = in at IWT, SHIPPED = out on rent), `levels` counts them by
  model. Rentals are owner `RENTAL` and never counted as stock, so `core_equipment_stock`'s `not_for` and
  the Equipment line in `map.md` point here. No money fields.
- Route and shape pinned by hand, not with `--update`: the drift check carries 158 unrelated differences
  (pallet line ids, an emptied `quotes[]` list, three new `/v2` routes) that `--update` would have written.
- Eval row `rental-fleet-out`; `ask` answered it with this one tool.

## 2026-12-07: equipment type, machine and spec
- `map.md` defines the three levels a unit has (type, machine in `name`, spec) and says a Quick Shot specced
  for Grizzly is still a Quick Shot, not a resale Grizzly. "How many Quick Shots" gives the machine total,
  then the split by spec: `v2_equipment_activity` groupBy name, then groupBy model.
- Sold stays Sage only (user's call): Sage records the machine, never the spec, so a sales figure has no
  split by spec. If asked, the bot says so and offers units shipped by spec, labelled shipped.
- `v2.toml`: `spec` and `groupBy` descriptions rewritten; content test and two eval rows (`spec-qs-*`).
- Core side, same day: QUICKSHOT `PinWelder`/`PINWELDER` split fixed in Connect's live catalogue file.
- Gotcha: `ask` and the eval report print only text, and `blocks_to_text` drops native table blocks, so a
  table answer looks like it has no table. Run with `SLACK_NATIVE_TABLES=false` to see it.

## 2026-12-03: one Sonnet loop with a map and real tools
- The Haiku planner and the Haiku/Sonnet explainer are gone. One `claude-sonnet-5-5` loop reads the rules
  and `catalog/map.md`, calls catalogued GET endpoints as real tools (parameter descriptions included),
  sees the gated results and answers with `submit_answer`. Why: the planner never saw data or parameter
  descriptions and nothing explained shop words ("welder", "owe", "the farm").
- Limits in code: 5 rounds, 10 endpoint calls, 30 s, 15 cents; the last round can only answer. A spend
  limit from the API gives a fixed "AI budget" reply.
- Core (branch `beta`, 397f62c): `GET /studhub/inventory` takes optional `partId` and `q`, so a stud size
  is 7 rows, not 1,500.
- Evals: a row whose expected call failed no longer passes (`tools_ok`); `--effort`; six rows from the
  question log; `tools\prompt_size.py` counts the prompt for free.
- Measured at effort `low` on ten rows: 10 of 10 pass, 2 rounds, 3 to 5 s, 1.3 to 2.5 cents warm, about
  8 cents cold. `medium` gave the same answers, so `low` is the default.
- Not done here: questions that need maths or a join across lists (IMPROVEMENTS #3).

## 2026-11-23: box shipments and open demand by part
- Three Core GETs catalogued (user's call, from the Connect session that built invoicing a shipment):
  `core_orders_shipments` (`/orders/ship-orders?order=`: shipments on one order, lots, UPS tracking, whether it is
  invoiced in Sage), `core_orders_shipment` (`/orders/ship-orders/{id}`, with its history) and `core_orders_items`
  (`/orders/items`: open orders added up by part, `itemId` filter). `/orders/ship-order-candidates` is excluded
  (shipping workflow helper).
- No dollars reach the bot's key on these: the invoice total and UPS's freight charge need `orders_view_prices`.
  Hidden: `enteredNote` and each history event's `detail` (free text from staff).
- Pins: only the four routes and the three new shapes were written. The drift check still lists 125 older
  differences on other entries (pallet, heading on-deck, quote shapes: lists that were empty in live data);
  they were left as they were.
- Checked: `python -m src.connectbot.ask "has order 200088 shipped, and what is the tracking number?"` answered
  from `core_orders_shipments`. Three eval rows added (`orders-shipments-*`, `orders-items-on-order`), not yet run.

## 2026-11-18: the bot can follow a trail (Build 2)
- Design: `docs/superpowers/specs/2026-11-18-connectbot-call-chaining-design.md`. A drift check showed every Core
  GET was already catalogued or excluded on purpose, so the gain came from chaining, not new endpoints.
- `fetch_more` now runs up to 3 times (`CLAUDE_MAX_FETCHES`), naming ids from earlier results. Per question:
  30 s and 10¢ hard limits (`CLAUDE_DEADLINE_SECONDS`, `QUESTION_MAX_DOLLARS`), with fetches refused past two-thirds
  of either. Rounds 4 → 6. Identical calls in one plan run once. The first two fetch results are cached.
  `questions.jsonl` has `fetches` and `trail`, the input for "plan the trail up front" later.
- New entry `core_studhub_lot_lead_time` (an estimate, never a promise), lifted from `excluded.toml`.
- Found on the live runs: the planner never sees parameter descriptions (only names, types, enums, notes). Lot
  `status` was free text, so the planner sent `open`, Core returned 0 rows, and the bot said "no open lots".
  `status`/`step` are enums now, and the notes say open = PENDING + PROCESSING. New explainer rules: a failed
  guessed id or an empty filtered list means fetch_more, and fetch_more comes before any gap report.
- Eval (`evals/runs/2026-11-18-chaining-4.md`): 8 rows (3 new trail rows), all pass, $0.157 total, 7.0 s average.
  "When will the lot on NATIONAL_3 be ready?" follows header list → lot 12139 → lead-time in 8.6 s for 2¢,
  with 48k tokens read from cache.

## 2026-11-18: shorter answers and native Slack tables
- Platform/Console review written to `.claude/PLATFORM_REVIEW.md`: what fits the bot and what doesn't, with doc links.
  The items worth doing later went to IMPROVEMENTS.
- Shorter answers: `submit_answer` `headline`/`body` now carry length rules (`answer_spec._HEADLINE_DESC`/`_BODY_DESC`;
  the body is usually empty and never repeats a KPI or table figure), and the explainer style lines are explicit.
  `questions.jsonl` logs `body_chars`. Eval on 8 rows, old vs new wording: answer text 1,841 → 983 chars (−47%),
  every check passing both times, $0.120 → $0.097, 5.3 → 4.8 s per question (`evals/runs/2026-11-18-short-answers.md`).
- Tables use Slack's `table` block (bold header, numbers right-aligned, cells `raw_text` so they aren't escaped).
  If a message's tables would pass Slack's 10,000-character limit, the remaining tables fall back to the old 44-char
  code block. `SLACK_NATIVE_TABLES=false` switches tables back to the code block everywhere. The owner checked the
  layout on a phone before the build.

## 2026-11-18: the bot can change the shop sign's lights
- New `sign.py` + `catalog/sign.toml`: closed list of power / brightness / preset / color / effect commands for the
  WLED ESP32 sign, planner emits them (`sign` field in the plan schema, only when `SIGN_URL` is set), code validates and
  POSTs `/json/state`. Open to everyone (no allowlist, by decision), 10/min cap, `SIGN_MAX_BRIGHTNESS_PERCENT`. Data clients stay GET-only.
- Live-tested against the real sign and restored it to Off (preset 4). Found by that test: a preset overwrites a
  brightness sent in the same request, so presets are sent first, on their own. `smartsign.local` failed to resolve
  from Python once in ~10 tries, so `.env` uses `http://192.168.1.175` (give the sign a DHCP reservation).
- Bot restarted with it live; `ask.py "make the sign light blue at 30 percent brightness"` changed the real sign
  correctly (then restored to Off). Not yet exercised from Slack, and no eval rows for the sign.

## 2026-11-17: orders pins follow the buckets-and-notes change
- Pins for `core_orders_open`, `core_orders_order` and `core_orders_customer` re-read from 9090: added the bucket,
  coverage, ship-to/via/terms and line `lineGuid`/`bin` keys; removed `reviewReason`, `meta.needsReview`,
  `meta.shippedNotClosed`, `totals.review` and `totals.complete`. Every Sage-open order is now `open`; the bucket is
  filed by hand, so the catalogue text says that instead of "needs review".
- Staff-typed free text (`notes`, `customerNote`, `bucketReason`, `bucketHistory`, `specialInstructions`,
  `shippingNote`) is `hidden` in `core.toml`, so the bot reads no notes (spec non-goal). `POST /orders/{number}/assign`
  is a write; the drift tool and catalogue only see GET routes, so it is never offered.

## 2026-11-13: the bot's brain is Claude, reading Core and FastAPI /v2
Plan: `docs/superpowers/plans/2026-11-13-bot-brain-on-claude.md`.
- **Three steps per question** (`agent_loop.py`): Haiku 5.5 picks the read calls from a
  one-line tool index, code fetches them in parallel, Sonnet 5.5 explains from the results.
  Simple questions (one figure, status or short list) are explained by Haiku instead:
  the planner marks each question `simple` or `full`, and any second round goes to Sonnet.
  One extra fetch round at most. The keyword router, tool router, intent parser, insights,
  the orchestrator and the OpenRouter and Ollama clients are gone.
- **Two sources through one catalogue** (`src/connectbot/catalog/`): 46 Core API GETs
  (live state) and 28 FastAPI `/v2` GETs (history). The bot no longer reads `/v1`. Adding
  an endpoint is one TOML entry plus pins; the tool index, help text and money rules are
  generated from it. `tools\catalog_drift.py` compares the pins with the live APIs.
- **Money gate** (`gate.py`): costs, margins, markups and internal rates are removed for
  everyone; sales dollars, quotes and sell prices reach only `SALES_ACCESS_USERS` in a DM;
  units sold are open. It runs before Claude, the logs and `[DEV]` traces.
- **GET only**: both data clients can only GET, and the Core key is refused on anything else.
- **Checked numbers and fixed labels**: a number in the prose that is not in the evidence is
  sent back once, then labelled. The bot adds "so far today", record start dates, the newer
  sales split and "no quota on record" itself.
- **Cost and time are logged per question** (`usage.py`, `logs\questions.jsonl`, `[DEV]`).
  Measured live: a Sonnet answer is about 2 cents and 7 to 8 seconds, a Haiku answer about
  0.1 cents and 3 to 4 seconds.
- `python -m src.connectbot.ask` asks one question without Slack; `--eval` runs
  `evals/questions.jsonl` (96 rows: answers, money, no-write) under a spend cap.
- After cutover (2026-11-13 to 16): the loading dots no longer overwrite or outlive an answer
  (and update at a rate Slack allows); times are Eastern; equipment filters use the stored
  codes (`QUICKSHOT`); a KPI naming a whole list is dropped instead of crashing the reply;
  Slack markup in record text is escaped; non-sales users can't sort sales by dollars; a
  `..` path value is refused. The Haiku-to-Sonnet handover was checked live.
- 247 tests.

## 2026-10-07: fix: `<tool_call>` markup posted to Slack
- Cause: when the model asked for more than 4 tools in one round, `run_tool_loop` ran 4
  and dropped the rest. Their call ids had no tool response, so OpenAI/Azure rejected the
  next request with 400 "No tool output found for function call …". The fallback
  glm-5.3-flash then wrote its tool calls as `<tool_call>…` text, which went out as the answer.
- Every call id now gets a response. The cap is 8 per round, and calls past it are
  answered "skipped, call again". `_strip_reasoning` drops `<tool_call>` markup, so a
  markup-only reply falls through to the next model.
- Checked live: 10 calls in one round → gpt-6-luna accepted the history, re-called the 2
  skipped tools, and answered.

## 2026-10-07: structured answers (answer spec + renderer + computed insights)
Design: `docs/superpowers/specs/2026-10-07-structured-answers-design.md`.
- Business answers are now a JSON **answer spec** (`answer_spec.py`) with layout
  `quick` (headline + KPI fields), `table` (monospace, phone width), `rundown` (one section
  per topic), or `prose`. The LLM names fields; `answer_renderer.py` reads the values from
  the evidence, so table and KPI numbers are never retyped by the model. Every answer gets a
  freshness footer ("backlog · as of Oct 7, 2:45 PM").
- **Computed insights** (`insights.py`): pace vs shift, projection, uptime, vs prior workday
  (heading); sales/quotes vs a 20-business-day average; backlog bottleneck/overdue and a
  breakdown's share of the total; parts below minimum; oldest open repair; wire shortages.
  The LLM may phrase up to 2 of them, cited by id; uncited ids are dropped. Warnings get ⚠.
- Applies to the single-endpoint path and the tool router. A non-JSON reply renders as
  prose, exactly as before. Kill switch: `ANSWER_SPEC_ENABLED=false`, which also skips the
  comparison fetches.
- Sales evidence now says that `*_trend_pct` for today compares a partial day with a full one.
  The bot had been reporting "sales down 88% vs yesterday" mid-afternoon.
- Fixed: the API client sent blank lot filters (`stud_size=`). gpt-6-luna fills every
  optional filter with "", so "backlog by stud size" returned no rows.
- Checked live in-process (gpt-6-luna, live FastAPI): heading, follow-up, breakdown table,
  rundown, sales, backlog, repairs. All returned valid specs with no prose fallback; wire
  demand is unchanged.
- 223 tests (was 188).

## 2026-10-07: OpenRouter model chain replaced
- `OPENROUTER_MODELS` = `openai/gpt-6-luna, z-ai/glm-5.3-flash, openai/gpt-oss-120b,
  nvidia/nemotron-3-super-120b-a12b:free` (`.env` and `.env.example`).
- Chosen by a one-off benchmark of 20 models, using the real router prompt and `TOOL_DEFS`
  (17 routing questions, 4 answer scenarios on synthetic data, 2 trials each):
  - gpt-6-luna scored 94% on routing and 100% on answers, with p90 latency of 1.9s.
  - gpt-oss-120b scored 84% on routing. It replied "no data" for "how did National 2 do
    yesterday" without calling a tool, and once leaked its `analysis…` reasoning channel.
- Removed four free models: `llama-3.3-70b-instruct:free` and `gpt-oss-20b:free` are gone
  from OpenRouter (404), and `gemma-4-31b/26b:free` were rate-limited on every call.
- `_strip_reasoning` now handles a leaked harmony `analysis` channel. It keeps the text
  after a glued final marker, or returns empty so the next model in the chain answers.
- Checked live in-process: rundown, National 2 yesterday plus a follow-up, and small talk.

## 2026-10-07: safety net + modernization
Baseline before this work: `cdfff30`.
- **Tests**: 148 pytest tests, no network, ~1s. They cover the routing table (seeded from
  real Slack questions), date parsing, classification, every orchestrator path (sales gate,
  tool router, fallbacks, retired topics, follow-ups), tool-router access control, the bridge
  (token auth, WooCommerce HMAC), config parsing, and a **GET-only guard** on the API client.
  Each suite was checked by deliberately breaking the code and watching it fail.
- **Tooling**: ruff (format + lint) and mypy, all clean; `requirements-dev.txt` (pinned);
  `pyproject.toml` (tool config only).
- **Split `orchestrator.py`** (1,640 → 937 lines) into `keyword_router.py` and `evidence.py`,
  with no behavior change (the test files were staged first and left untouched).
- **Stale replies fixed**: every "try asking about…" / clarify / retired / help reply is now
  built from `API_CATALOG` via `capability_summary()`. It previously left out equipment
  and the data pipeline. This is the one change Slack users will see.
- **Data sources decision**: FastAPI only. The Connect Core API (live data, but it has write routes) is
  not adopted; the preconditions are in IMPROVEMENTS.
- Removed Pi/systemd leftovers (`connectbot.service`, `setup.sh`) and the stale
  QUICK_REFERENCE/SLACK_SETUP docs. README rewritten; `.env.example` now includes the July settings.

## 2026-10-07: tracking set up
- Added `.claude/` (CLAUDE.md, PROGRESS.md, IMPROVEMENTS.md, connectbot skill).
- Snapshot of where things stand:
  - 18 business endpoints wired (see `TOOL_DEFS` / `API_CATALOG`); FastAPI
    exposes 10 more that the bot doesn't use yet (IMPROVEMENTS #1).
  - Primary LLM `openai/gpt-oss-120b` (paid) with `:free` model fallbacks.
  - Log since March: 85 business and 51 general classified queries; the tool router
    has handled multi-endpoint questions since July.

## 2026-07-22: runs under the Node backend
- connectBot became a managed child process of `iwt-connect/backend/server.js`
  (auto-restart), alongside connectCompute and connectFastAPI (iwt-connect b8f37dc).
- start/stop/restart actions added to htdocs `node/lib/node_ops_proxy.php`
  (htdocs b299eb3).

## ~2026-07-21: tool router and equipment data
- **Tool router** (`tool_router.py`): the LLM picks one or more FastAPI tools per
  question and writes a single answer. This enables "morning rundown"
  (heading_overall + sales + backlog) and multi-topic questions. On failure
  it falls back to legacy routing. Toggled by `USE_TOOL_ROUTER`.
- **Equipment domain**: sold units by model (week/month/YTD), finished stock,
  open builds, low-stock BOM parts, open repairs, repair history.
- **Backlog drill-down**: `backlog_breakdown` (group by size/length/material/
  customer/…) and `backlog_lots`.
- **Heading**: `heading_overall` (plan vs actual) is the default; per-head only when
  asked; `heading_summary` gives WTD/MTD/YTD.
- **Sales**: `sales` (daily + summary) and `sage_trend` (multi-day series).
- `compute_runs` for "is the data up to date?" questions.
- Date understanding: "yesterday", "N days ago", "last friday", "7/14".
- Short follow-ups reuse the previous endpoint ("and yesterday?").
- `_RETIRED_TOPICS`: honest replies for trimmers/mfgreq lots/ETA/etc. while
  their compute jobs are being rebuilt.
- `API_CATALOG` became the single source for help/capabilities text.
- Prompt tuning: conversational 1–2 sentence status answers, no reasoning
  leakage, Slack mrkdwn only.

## ~2026-07-16: OpenRouter, personality, access control
- `openrouter_client.py`: ordered model fallback, tool-calling support,
  reasoning stripped from replies, flattening for models without system prompts.
- Personality settings: `BOT_IDENTITY_NAME`, `BOT_SCOPE_NAME`, `BOT_VOICE_STYLE`,
  `BOT_PERSONALITY_NOTES`; deterministic social replies (`SOCIAL_DETERMINISTIC_MODE`).
- `SALES_ACCESS_USERS`: per-user gate on sales/quote dollar figures.
- Per-channel notify routing (`SLACK_NOTIFY_CHANNEL_*`, now including `secondary`).
- Handlers: animated loading message, `[DEV]` / `[DEV FULL]` trace mode.

## ~2026-04-06: local LLM option and agent mode
- `LLM_PROVIDER=ollama` (`ollama_client.py`, `LOCAL_ONLY_FAIL_CLOSED`) alongside OpenRouter.
- AI-first orchestrator (`USE_AGENT_MODE`): general chat vs grounded business answers,
  with rolling per-thread history.
- FastAPI client retries/backoff/timeouts; README + QUICK_REFERENCE written.
- 2026-04-16: `.github/agents/iwt-stack-bridge.agent.md` (cross-layer agent).

## ~2026-03-18: notification bridge
- `notification_bridge.py`: `POST /internal/slack/notify` (token-auth, webhook_key →
  channel) and the WooCommerce `order.created` webhook (HMAC-verified) → #marketplace.
- 2026-03-19: htdocs `slack/slack_queue_helper.php` began sending through the bridge
  (`X-ConnectBot-Token`, posting with the bot token) when it's configured (htdocs 26ee3e7).
- `.github/` copilot instructions plus the system-architect and cross-project-tracer agents.

## 2026-03-16: initial build
- Slack Bolt in Socket Mode, FastAPI client, LLM intent parser, Slack block
  formatter, handlers for mentions and DMs. Originally targeted a Raspberry Pi with systemd.
