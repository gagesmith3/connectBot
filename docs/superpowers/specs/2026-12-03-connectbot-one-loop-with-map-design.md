# ConnectBot: one Claude loop with a map of the APIs

Date: 2026-12-03. Status: approved by the owner on 2026-12-03; plan in
`docs/superpowers/plans/2026-12-03-connectbot-one-loop-with-map.md`.

## Why

Since the Nov 13 rebuild (668d6ed, a45db9b) the bot feels dumber. The log
(`logs/questions.jsonl`, 39 non-sign questions, each traced through
`logs/connectbot.log`) shows why:

| Cause | Count |
|---|---|
| Wrong tool chosen | 1 |
| Missing data (no endpoint returns it) | 9 |
| First call had a bad parameter value, recovered in the same question | 9 |
| Suspected bad write-up | 1 |
| Fine | 28 |

Four things in today's build produce this:

1. The planner (Haiku, thinking off) never sees data. It plans once, blind.
   When the explainer needs more, it describes the need in words and the
   planner guesses again (`fetch_more`).
2. The planner never sees parameter descriptions, only names, types and enums
   (`catalog.tool_index`). Six of the nine bad values were spelled out in a
   description it is not shown.
3. Nothing explains the business. No document says what "welder", "request",
   "owe" or "6-32 X 7/8" mean, or which lookups chain together.
4. Long lists are cut to 15,000 characters before the model reads them.

The owner's picture of the bot is: give Claude a map of the APIs and a
read-only way to call them, and let it make whatever GET calls a question
needs. That is what this design builds, with hard limits so it does not repeat
the slow, costly Nov 13 agent (Opus, 74 tools, 12 rounds, 240 s, code sandbox).

## Goals

- One model reads the question, calls endpoints, reads the results, calls again
  if needed, and writes the answer.
- The model has a written map: areas, shop vocabulary, id formats, valid
  parameter values, and which lookups chain.
- A hard question answers in about 10 s; no question runs past the hard stop (30 s
  until the ten-row eval gives real timings).
- Every change is measured on eval rows before it goes live.

## Non-goals

- New Core or `/v2` endpoints, with one exception: a filter on Core's stud
  inventory list (below). Open-order dollars and customer ranking by units stay
  gaps until they are built upstream.
- Rebuilding the eval set or runner (two small fixes below are the exception).
- Follow-up memory that survives a restart.

## Anti-goals

- A loop with no limits, or limits that live only in the prompt.
- The model holding the API key, or seeing data before the money gate.
- Arithmetic in the bot, or a code sandbox.
- A live or eval run whose cost was not measured first.

## Approaches considered

1. **Keep plan → fetch → explain; give the planner a doc and move it to
   Sonnet.** Smallest change. The planner still never sees data, so two-step
   questions still go through `fetch_more` in words.
2. **One Sonnet loop with real tools and the map (chosen).** The model sees
   results and picks the next call itself. The owner chose this on 2026-12-03:
   it matches how they expected the platform to be used, and monthly credit is
   higher now so cost is less of a constraint.
3. **Hosted agent (Managed Agents or the MCP connector).** Anthropic's servers
   cannot reach Core on the LAN without a tunnel, and the money gate has to sit
   between the API and the model. Rejected.

## Design

### The loop (`agent_loop.py`)

One conversation per question, on `claude-sonnet-5-5` with adaptive thinking:

1. User message: date, DM or channel, dollar access, earlier exchanges, the
   question (`prompt.user_turn`, unchanged).
2. The model replies with tool calls. Endpoint calls in one reply run in
   parallel through the existing `_prepare` → `_get` → `_record` path, so the
   offered-tool check, parameter checks, `sales_only` check, money gate,
   evidence keys and the already-fetched skip all stay. All results go back in
   one user message as `tool_result` blocks.
3. The model calls more endpoints, or finishes with `submit_answer` (plus
   `report_gap` when data is missing). Grounding, the renderer and the footer
   labels are unchanged.

Removed: the planner call, `calls_schema`, `depth`, the Haiku explainer,
`fetch_more`, `more_turn`, and the `PLANNER_MODEL` and `FAST_MODEL` settings.

Limits, enforced in code:

| Limit | Value | Setting |
|---|---|---|
| Model rounds | 5 | `CLAUDE_MAX_ROUNDS` |
| Endpoint calls per question | 10 | new `CLAUDE_MAX_TOOL_CALLS` |
| Hard stop | 30 s (owner, 2026-12-03; tighten after measuring) | `CLAUDE_DEADLINE_SECONDS` |
| Spend | 15¢ | `QUESTION_MAX_DOLLARS` |

Past two-thirds of the time or spend limit, an endpoint call gets the existing
"close to its limit, answer with what you have" error result.

### Tools

- **Endpoints.** `catalog.tool_definitions(entries, sales)` already builds a
  full tool definition per entry (answers, not-for, notes, parameter
  descriptions, enums). It becomes the model's tool list, one list for sales
  askers and one for everyone else, as today.
- **No `strict: true`.** The platform allows at most 20 strict tools and 24
  optional parameters per request (structured-outputs docs, "Schema complexity
  limits", read 2026-12-03); the bot offers 68 to 78 tools. `_validate` already
  returns a readable error the model can act on, and stays the guard.
- **`submit_answer`, `report_gap`**: unchanged, minus the stale "code-execution
  JSON line" wording in `answer_spec.py`.
- **`set_sign`**: the shop sign becomes a tool with the same closed lists from
  `catalog/sign.toml`, offered only when `SIGN_URL` is set. `sign.py` validates
  and sends exactly as now; the result is still evidence `sign#1`.
- `tool_choice` stays `auto`. Sonnet 5.5 rejects forced tool use.

### The map (`src/connectbot/catalog/map.md`)

A plain document, loaded at start-up into the system prompt after the rules.
Written by hand from the catalogue, the group comments in
`e:\laragon\www\routes\api.php`, the "Decisions that bound future work" lists in
`e:\laragon\www\refactor.md`, and the owner's rulings. Sections:

- **Areas.** Heading, Studhub, Wire, Equipment, Orders, Sales, Platform: what
  each is, in two or three lines, and whether its data is live (Core) or
  history (`/v2`).
- **Shop words.**
  - "welder" = any stud welding machine: the machines IWT builds plus resale
    welders. Guns are separate. (Owner, 2026-12-02.)
  - "owe / owed to customers / backorder" for equipment = builds to ship
    (`core_equipment_build_needs`). (Owner, 2026-12-02.)
  - "How many welders do we owe" = the MACHINE "to ship" figure, with "to
    build" beside it as a separate number, never added. Resale welders on open
    orders are not counted, and the answer says so. (Owner, 2026-12-03.)
  - "How many welders did we sell" = `v2_sales_equipment` with type MACHINE.
    Checked against the API on 2026-12-03: that type already holds resale
    welders (Grizzly, Hybroco) beside IWT-built machines, and "WELDER" is not
    a stored type, so one figure answers it and nothing is added in the bot.
  - "request" = a lot; "equipment request" or "ereq" = a build.
  - "the farm", "shed" = wire locations; "fastener" = stud; "wpt" = weight per
    thousand.
- **Part ids and descriptions.** A part id looks like `2-CDS200007`. Text such
  as "6-32 X 7/8" or "1/4-20 X 1 CDFLSS" is a description (size X length):
  resolve it with `core_studhub_parts q=...`, then use the id.
- **Lookups that chain.** Description → part id → `core_studhub_inventory`
  filtered to that part (on hand) or `core_orders_items` (on order). Lot →
  header → lead time. Order → its parts → their lots.
- **Dates.** "This year", "today so far", and that a range ends today unless
  the person says otherwise.
- **When a call comes back empty or failed.** Retry without the filter or with
  the listed value before saying there is none.
- **Known gaps.** What no endpoint returns today, so the model reports a gap at
  once and does not hunt: open-order dollars, customer ranking by units, weight
  per thousand.

### Companion change in Core (`e:\laragon\www`, Beta 9090)

The owner asked for this on 2026-12-03 so "how many 6-32 X 7/8 do we have" can
be answered. `GET /studhub/inventory` gains two optional filters: `partId`
(exact) and `q` (matches part id or description, the same rule as
`StudRepository::search`). With neither, it answers as today. It follows the
`core-api` rules in that repo (`rejectUnknownQuery`, read-only account), and
the `core-api-consumers` skill there covers telling compute and the bot. In
the bot: add the two parameters to the `core_studhub_inventory` entry, say in
its notes that the unfiltered list is about 1,500 rows and should not be
fetched to find one part, and re-pin with `tools\catalog_drift.py --update`
(which also picks up the two Core routes and four `/v2` routes the pins are
missing).

Valid parameter values belong in the catalogue, not in the map, so one place
owns them. The model now reads every parameter description, which is where
those values already sit, so the bad first calls in the log
(`v2_sales_equipment.type` and `equipGroup`, `v2_sales_items.category`,
`v2_sales_totals.compare`, `v2_equipment_activity.name`) need no loader change
and nothing in connectFastAPI. The builder checks each of those five
descriptions lists its values exactly as the API accepts them. They stay
descriptions, not enums: a closed enum on equipment model names would refuse a
new model until someone edited the catalogue. (My call.)

A test fails when the map names a tool that is not in the catalogue, and when
the map passes a size budget (start: 4,000 tokens, counted offline).

### The Claude request (`claude_client.py`)

- Same client and error mapping. One shape now: adaptive thinking, the
  history-editing check on `error`, `fallbacks: "default"`.
- Effort: start at `medium` (the guidance for multi-step tool use on Sonnet
  5.5), compare with `low` on the eval rows, keep the cheaper one if answers
  match.
- Caching: the breakpoint stays on the last system block, which now covers the
  tools, the rules and the map. Each round's last `tool_result` gets a marker
  (up to 3), so later rounds re-read earlier rounds at the cached rate. At
  about 2.5 questions a day the cache is usually cold between questions; the
  1-hour cache is not worth its double write price at that volume.
- A workspace spend-limit error (HTTP 400) gets its own "AI budget reached"
  reply.

### Platform features checked

| Feature | Decision |
|---|---|
| Native tool use, parallel calls | Adopt |
| Strict tools | Skip: 20-tool limit per request |
| Adaptive thinking, effort setting | Adopt, sweep `low` vs `medium` |
| Prompt caching on system + tool results | Adopt |
| Free token counting (`messages.count_tokens`) | Adopt, in `tools/prompt_size.py` |
| Refusal fallback | Keep |
| Tool search | Skip: 80 tools fit; revisit past about 200 |
| Programmatic tool calling | Not now. It could filter a 1,500-row list without a new endpoint, but it needs the code sandbox and puts filtering in the bot. Worth a separate measured spike if Core filters do not arrive |
| Managed Agents, MCP connector | Skip: LAN reach and the money gate |
| Batches, 1-hour cache | Later, for scheduled rundowns |
| Files, Skills, advisor, message threads | Skip: no fit for single-shot Q&A |

### Estimated cost and time (to be measured, not promises)

Tools plus map plus rules come to roughly 16,000 tokens. On Sonnet 5.5:

| Question | Model calls | Cold cache | Warm cache | Time |
|---|---|---|---|---|
| One lookup | 2 | about 6¢ | about 2.5¢ | 4–6 s |
| Two-step | 3 | about 8¢ | about 4¢ | 8–12 s |

Cold is the normal case at today's volume, so expect about 6–8¢ a question,
around $5–6 a month.

### Small eval fixes (my call, not an eval rebuild)

- Six new rows in `evals/questions.jsonl` from the log: welders owed, "6-32 X
  7/8" on hand, open-order dollars (expects a gap), biggest customer for a
  non-sales asker, wire at the farm, stud size sold most.
- `expect_tools_any` counts only calls that returned 200.
- `questions.jsonl` records each call's parameters (never answers, as now).

## Order of work

1. Commit the current uncommitted tree first, as its own commit, so this
   change can be reverted cleanly. Then build on `main` (owner, 2026-12-03).
2. The Core inventory filter on Beta 9090, with its own tests, then the
   catalogue entry and pins in the bot.
   Map, parameter descriptions, tool definitions,
   `tools/prompt_size.py`. Count tokens (free) and report the size.
3. The loop, the sign tool, tests on the existing fakes (`FakeClaude`,
   `FakeDataServer`). `pytest`, `ruff`, `mypy` clean.
4. Ten eval rows under `--max-dollars 1.00`: the six new ones plus four that
   pass today. Report pass rate, seconds and cents per question, at `low` and
   `medium` effort. **Stop for the owner here.**
5. With approval: full eval run (about 108 rows, estimated $5–8, capped),
   restart through the ops API, `[DEV]` checks in Slack.
6. Update `.claude/CLAUDE.md`, the skill, `PROGRESS.md`, `IMPROVEMENTS.md`.

## Left to the builder

- Exact wording of the system rules (merge `_PLANNER` and `_EXPLAINER`).
- Whether results stay cut at 15,000 characters or rise; measure both on the
  long-list rows.
- How the sign tool's result is worded.
