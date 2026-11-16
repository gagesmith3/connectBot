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

## 3. The simple / full split has only been spot-checked
The planner (Haiku) marks each question `simple` or `full`; Haiku explains the simple
ones (3 to 4 s, about 0.1 cents), Sonnet the rest (7 to 8 s, about 2 cents). Measured
2026-11-13 on 6 live questions only. Two things to watch in `logs\questions.jsonl`
(`explainer`, `outcome`, `gaps`) and in `[DEV]` traces:
- a question marked `simple` that Haiku answers badly (misses a row in a list, reports a
  gap that Sonnet would not). Fix by tightening the `depth` rule in `prompt._PLANNER`.
- a Haiku answer whose wording disagrees with a label the bot adds (seen once: "the
  day's run finished" above the bot's "today is still running" footer).
To compare, run the eval set with `FAST_MODEL=` (blank, all Sonnet) and with the default,
and read the reports row by row.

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
- Identical calls inside one plan all run; only a repeat in the extra fetch round is
  skipped.
- A second explainer round re-sends the evidence at the full input rate. It is rare
  (a number bounced, or an extra fetch); caching the evidence would cost more on the
  one-round questions than it saves.

## Ideas (not yet scoped)
- Charts for time-series questions (sales trend, heading WTD): matplotlib PNG rendered in-process
  and uploaded with `files_upload_v2`. Needs the `files:write` scope and an app reinstall.
- Follow-up buttons under answers ("by customer", "yesterday"). Needs Slack interactivity
  enabled and an `app.action` handler that re-runs the query in the thread.
- Clarifying-choice UI (buttons or a menu) when a question is ambiguous, instead of guessing.
- Swap the monospace table for Slack's native `table` block once it's confirmed for bot messages.
- Scheduled morning rundown posted to a channel (a fixed question through the agent, run by cron in the Node backend).
- Proactive alerts: wire shortage or failing compute job → post via the bridge.
- Slash command (`/connect backlog`) for quick lookups without Claude.
- CI (GitHub Actions running the four checks) once the repo has a remote.

## Review leftovers (final review, 2026-11-16; all minor)
- A sales-dollar field added upstream to an open entry reaches everyone until
  `catalog_drift.py` runs: unlike costs, there is no name pattern catching it.
- `submit_answer` listed before `report_gap` (or `fetch_more`) in one reply: the outcome
  says "answered" instead of "no_endpoint", and a trailing `fetch_more` still fetches.
- The 60-second deadline is checked only between explainer rounds; a hung data call
  (15 s, retried) can push a question well past it.
- A data-call error other than a timeout or transport error (e.g. a bad content
  encoding) crashes the question instead of becoming an error note.
- Two identical calls in one plan are both fetched.
- A question asked in a thread is answered at the channel root (`thread_ts` is not
  passed); unchanged from before the Claude bot.
- If Slack's `message.channels` event is subscribed, a channel @mention may be
  answered twice; not checked.
