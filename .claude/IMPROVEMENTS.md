# connectBot improvements and known issues

Ranked by value for the effort. When one ships, delete it here and log it in
PROGRESS.md. Each item says when it was observed.

## 1. Questions the APIs cannot answer yet
The bot reports these as gaps instead of estimating. Each needs an endpoint upstream,
then a catalogue entry (`skills/connectbot/SKILL.md`). New ones show up as `gaps` in
`logs\questions.jsonl`; read that file before deciding what to build next.
- **"Which parts are below minimum?"** Core has the minimum only behind a web report
  (`PartMasterRepository::stockByVendor()`); `/api/v1/equipment/parts` returns name,
  number and on-hand. Planned as `GET /api/v1/equipment/parts/low`, catalogue entry
  `core_equipment_parts_low`. Until then the bot answers from `core_equipment_build_needs`
  shortages, which is a narrower question. (2026-11-13)
- **"How much 302 do we have in stock?"** `/studhub/inventory` returns every part
  (about 1,500 rows) with no material filter and no total by material, so the bot sees
  only the first rows and says it cannot total it. Needs a filter or a per-material
  summary in Core. (2026-11-13)
- **Seen live 2026-11-13/14** (each answered as a gap, 7 to 9 cents, because the only
  source was a long unranked list):
  - "What size stud do we make the most?" needs production totals by stud size (a
    `/v2` heading or lot summary grouped by size).
  - "Who is our biggest customer?" needs a ranked customer summary (units or orders) over
    a period; `core_orders_customers` is a directory, not a ranking.
  - "Which open sales orders don't we have enough stock for?" needs open-order demand
    against stock in Core (149 open orders and ~1,500 inventory rows are too long to
    match in the model, and the bot must not do that math).

## 2. Long lists are the slow, costly, weakly answered questions
Each result is cut to 15,000 characters before Claude sees it. An endpoint that returns
hundreds of rows with no filter costs the most (4 cents against a typical 1 to 2) and
answers worst, because the row that matters may be past the cut. The fix is upstream:
a filter parameter or a summary endpoint, then say so in the entry's `notes`. Find
candidates by sorting `questions.jsonl` on `input_tokens`. (2026-11-13)

## 3. Questions that need maths or a join across lists (next plan, owner's goal 2026-12-03)
The loop answers lookups; it may not compute, a result is cut at 15,000 characters, and a
question gets 10 endpoint calls. The owner wants analysis questions:
- **"What studs should we make for stock?"** Top 10 to 20 studs by quantity over the last 12
  months, a minimum judged from that pattern, stock on hand, open lots for the same part,
  then a list of studs to raise requests for. Creating the requests is a later write step.
- The same for equipment parts and for equipment ("how many mods sold last year, so how
  many to keep on hand").
- Top customers and top studs.

Design agreed in outline: programmatic tool calling (the `code_execution_20260120` tool with
`allowed_callers` on the endpoint tools). Claude writes a script that calls the same GET tools
through the bot, so the money gate and logs stay in our code; rows the script fetches are not
billed as tokens; only its output returns. Stable on Sonnet 5.5, no beta. Constraints from the
docs: a reply to a programmatic call may hold only `tool_result` blocks (the "last round" text
cannot ride along), no `strict` tools, a pending call times out after about 4 minutes, and
container data is kept up to 30 days (owner accepted this). The rule becomes "compute only in
a script, from fetched figures", with the script logged. Analysis questions need their own
time and spend limits, set after measuring, and eval rows that check the steps taken.

## 3a. Smaller items
- **Prompt size:** 53,400 to 56,600 tokens since every history route was catalogued
  (2026-12-14), so a cold question costs about 13 cents before it fetches anything; the
  limit was raised to 30 cents in `.env` to fit. Tool search (`defer_loading`) or a 1-hour
  cache TTL would cut this; measure first.
- **Open-order dollars:** "how much money is attached to open orders" has no endpoint; the
  bot reports the gap. Needs a total upstream.
- **Core wire-demand line** (`/livewire/demand/line`) is excluded, not catalogued.
- **Batches + 1-hour cache** for the scheduled morning rundown once it exists: 50% off, and
  batches reject `fallbacks`.
- **Empty model reply:** seen once in 3 runs of "how many equipment have we sold this week?"
  before the loop; not re-tested. Retry the round once if it recurs.
- `tools\catalog_drift.py` never exits 0: "removed" shape lines for lists that are empty in
  live data are kept on merge. Judge it by route-level drift.

## 4. Nothing runs the catalogue drift check on a schedule
A Core or `/v2` change (a route, a parameter, a response field) reaches the bot only
when someone runs `tools\catalog_drift.py`. A new cost field is still hidden by the
name pattern, but a renamed field silently drops out of answers. Option: a nightly job
beside compute's `core_api_drift` that runs it and posts differences through the bridge.

## 5. Conversation memory is lost on every restart
`history.py` keeps follow-up context in a process dict, so every restart wipes it.
Option: persist the last few exchanges per conversation (SQLite or a JSON file under
`logs/`) with a TTL.

## 6. Slack connectivity noise
~7k `getaddrinfo failed` / "failed to check the current session" errors
(DNS/network outages; observed 2026-10-07). Socket Mode reconnects on its own, but
nothing alerts when the bot is offline for long. Consider exposing a "last Slack
event / connected" field on `/internal/health` for the Node ops dashboard.

## 7. Small waste in the agent
- A grounding bounce re-sends the conversation; it is rare.
- Catalogue parameter descriptions are now what the model reads. Each should list the exact
  stored values and say what an empty result means; only some have been checked against the
  live API (sales equipment type, spool location, lot status and step).

## Review leftovers (final review, 2026-11-16; all minor)
- From the loop's final review (2026-12-03), all minor:
  - A round holding only repeat calls uses one of the three cache marks.
  - `connectbot.log` prints call parameters unmasked; `questions.jsonl` masks dollar strings in them.
  - The text of an upstream 4xx/5xx problem body (`title`, `detail`, `allowed`, `errors`) reaches the model ungated.
  - `QuestionLog.record` writes no `endpoint_calls` field; count `requests` instead.
  - The rules say `report_gap` and `submit_answer` go "in the same step" and also that `submit_answer` goes "in a step of its own".
  - `_coerce` turns a `number` "5" into 5.0 and lets "nan" / "inf" through.
  - A reply with no text and no tool call becomes "I don't have an answer for that." with outcome `answered`.
  - Two `submit_answer` blocks in one reply: the last wins.
  - A duplicate call in one reply is told "answered above" even when the first copy failed.
  - A round served by a fallback model is priced as the configured model.
  - Eval row `trail-header-lot-ready` fails whenever NATIONAL_3 is idle; it needs a header that is running.
- A sales-dollar field added upstream to an open entry reaches everyone until
  `catalog_drift.py` runs: unlike costs, there is no name pattern catching it.
- `submit_answer` listed before `report_gap` in one reply: the outcome says "answered"
  instead of "no_endpoint".
- The deadline (30 s) is checked between rounds and before each batch of calls; a hung
  data call (15 s, retried) inside a fetch can still push a question past it.
- A question asked in a thread is answered at the channel root (`thread_ts` is not
  passed); unchanged from before the Claude bot.
- If Slack's `message.channels` event is subscribed, a channel @mention may be
  answered twice; not checked.
