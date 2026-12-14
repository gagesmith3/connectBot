---
name: connectbot
description: Use when adding, modifying, or debugging connectBot (e:\connectBot), the Slack bot where Claude picks read endpoints on the Connect Core API and connectFastAPI /v2 and explains the results. Covers adding an endpoint to the catalogue, the money gate, pins and the drift check, a wrong or slow or costly answer, the eval set, the Slack notification bridge, and logging progress. Triggers on "connectbot", "slack bot", "bot doesn't understand", "teach the bot", "add to the bot", "catalogue entry", "catalog_drift", "money gate", "bot cost", "notification bridge", "woocommerce webhook".
---

# Working with connectBot

**Read `e:\connectBot\.claude\CLAUDE.md` first** (request flow plus rules). When
you finish, log the change in `.claude/PROGRESS.md` and remove anything it
resolved from `.claude/IMPROVEMENTS.md`.

If neither API returns the figure, stop. That work belongs upstream: a Core
endpoint (`/core-api` in `e:\laragon\www`) for live state, or a `/v2` endpoint
(`/compute-v2-slice`, `/fastapi-endpoint`) for history. The bot never estimates
and never does the arithmetic itself.

## Add an endpoint to the catalogue

The endpoint must already exist and be a GET. Tool names are `core_<context>_<thing>`
or `v2_<context>_<thing>`.

- [ ] **Entry.** Add an `[[entry]]` to `src/connectbot/catalog/core.toml` or `v2.toml`:
      `name`, `source`, `path`, `group` (one from `defaults.toml [groups]`), `answers`
      (what a person would ask), `not_for` (name the neighbouring tool), optional `notes`
      (freshness, record start dates, caveats), `rows` (the key holding the row list),
      and `params.<name> = "description"`. Core parameters must be ones Core lists as
      allowed; `/v2` parameter types come from the openapi pin. A path parameter needs
      `sample.<name>` or `sample_from` so the drift tool can fetch a sample.
      **A `/v2` entry's text is not written here.** `answers`, `not_for`, `notes` and
      the parameter descriptions live in connectFastAPI's
      `src/connectfastapi/v2/descriptions.toml` and arrive through the openapi pin; the
      loader turns a route that text names into its tool name. A `v2.toml` entry is
      `name`, `source`, `path`, `group`, `rows` and the money fields. It states one of
      the text fields only to say something different to the bot's users, such as who
      may see dollars (`v2_sales_items`). To fix a `/v2` tool's wording, edit
      descriptions.toml, restart FastAPI and re-pin.
- [ ] **Pins.** `venv\Scripts\python.exe tools\catalog_drift.py --env-file .env --update`
      rewrites `pins/` (Core routes, `/v2` openapi, the entry's response shape). It is
      read-only against the APIs and prints paths and field names, never values.
- [ ] **Money.** `pytest tests/test_catalog.py` lists every pinned field that looks like
      money and is not classified. Put each in the entry's `hidden` (costs, margins,
      markups, rates, labour: nobody sees them), `restricted` (sales dollars, sell
      prices: sales list in a DM), or `open` (a count that only looks like money). An
      endpoint that is money throughout gets `audience = "sales"`. When unsure, hide it.
      **A parameter value can leak money too:** sorting an open list by dollars reveals
      the dollar order after the gate strips the amounts. List such values in
      `sales_only = { sort = ["amount"] }`; the bot refuses them for non-sales askers.
- [ ] **Left out on purpose?** A GET the bot should not read goes in `excluded.toml`
      with a reason; the coverage test fails on any pinned GET that is in neither file.
- [ ] **Content test.** When the entry carries a rule that matters (a hidden cost, a
      record start date, a "so far" note), pin it in `tests/test_catalog_content.py`.
- [ ] **Eval row.** Add a row to `evals/questions.jsonl` with the question as a person
      would ask it and `expect_tools_any`; a money endpoint gets a `money` row for each
      of sales-in-a-DM, sales-in-a-channel and not-on-the-list.
- [ ] **Core permission.** A Core route behind a named permission answers
      `403 key-permission` until the `connectbot` key is granted it: the
      `core-api-consumers` skill in `e:\laragon\www` re-issues the key (the user's call).
- [ ] `pytest`, `ruff check`, `ruff format --check`, `mypy`: all clean.

No prompt, router or formatter change is needed: the tool definition and the help
text are generated from the entry. If the endpoint opens a new area, a new shop word or a
lookup that chains through another call, add one line to `catalog/map.md` (tools in
backticks, no parameter value lists, under 14,000 characters), then run
`tools\prompt_size.py` to see the new prompt size.

**Every entry adds about 500 tokens to every asker's prompt**, map line or not. After adding
several, run `tools\prompt_size.py`: the cold prompt alone must stay well under
`QUESTION_MAX_DOLLARS`, or the first question after a quiet spell fails on the limit before
it fetches anything. Raising that limit is the user's call.

## Verify

1. `venv\Scripts\python.exe -m src.connectbot.ask "<question>" --user <id>` answers
   it without Slack (add `--channel` for the channel audience). Dollars are masked
   unless `--show-money`. **It prints text only and drops Slack's native table
   blocks**, so a table answer looks like it has none: prefix the command with
   `SLACK_NATIVE_TABLES=false`. The eval report has the same blind spot.
2. Run the new eval rows: `--eval evals/questions.jsonl --out evals/runs/<stamp>.md
   --only <ids> --max-dollars 0.25`. The summary line gives cost and seconds per question.
3. Restart: `curl -X POST http://127.0.0.1:3000/ops/api/actions/python/connectbot/restart`
   (never `python main.py` alongside the managed instance).
4. DM the bot `[DEV] <question>`. Check which tools ran with which parameters, the
   outcome, the time per step and the dollars. Try 3 or more phrasings, a follow-up
   ("and yesterday?"), and a nearby question that should use a different tool.

## The shop sign (`sign.py`, `catalog/sign.toml`)

The one write the bot has; rules are in `.claude/CLAUDE.md` (Rules). Open to every asker by decision.

- **New preset, effect, color or segment on the device:** add it to `catalog/sign.toml` (ids from
  `GET <SIGN_URL>/presets.json` and `/json/eff`; `/json/state` lists segments), then restart. The `set_sign` tool's
  schema and the sign rules are built from that file, so nothing else changes. Leave the device's Off preset out: "off" is `power`.
- **Try it without Slack:** `python -m src.connectbot.ask "make the sign red" --user U1`, then read the state with
  `GET <SIGN_URL>/json/state` and **put the sign back** (`POST /json/state {"ps":4,"bri":255}`) when done.
- **`SIGN_URL` blank turns the whole feature off** (no `sign` field in the plan schema).
- Tests: `tests/test_sign.py` (fake transport, never the real sign).

## Notification bridge (`notification_bridge.py`, :3010)

- `POST /internal/slack/notify` with header `X-ConnectBot-Token` and body
  `{webhook_key, payload:{text, blocks?, attachments?}}`. `webhook_key` maps to
  `SLACK_NOTIFY_CHANNEL_<KEY>` and falls back to `default`. A new key needs both
  `config.py` (`slack_notification_channels`) and `.env`.
- PHP callers go through htdocs `slack/slack_queue_helper.php`. For user-action
  triggers use `notify_andon_group()` (`/user-system` skill), not raw bridge calls.
- `POST /webhooks/woocommerce`: only `order.created`, HMAC-SHA256 against
  `WOOCOMMERCE_WEBHOOK_SECRET`, posts to `marketplace`.

## Debugging "the bot answered wrong"

Start with `[DEV FULL] <same question>`: it shows the planned calls, each result
after the money gate, and the spend.

| What you see | Cause and fix |
|---|---|
| Wrong tool, or no tool | The model chose from the map and the tool descriptions. Fix the entry's `answers` / `not_for` / `notes` so the right tool is the obvious one; a shop word or a chained lookup goes in `catalog/map.md`; a rule every question needs goes in `_RULES` in `prompt.py`. |
| Right tool, wrong parameters | The model reads each parameter's description. List the exact stored values there and say what an empty result means ("SHED, FARM, HEAD or EMTY, nothing else. No rows means none is there"); check them against the live API first, since a guessed value returns 0 rows, not an error. A Core 400 lists the allowed parameters in the trace; a filter Core doesn't validate returns 0 rows instead (lot `status` did). |
| Right call, wrong numbers | Call the API directly (key from `.env`, never printed) before blaming Claude; then it is a Core or compute bug. |
| "I can't answer that" with a gap | Read the gap in `logs\questions.jsonl`: it names the missing data. That is an endpoint to build upstream. |
| A figure labelled "could not be checked" | Claude wrote a number that is not in the evidence. Usually arithmetic the API should return ready-made. |
| A dollar figure missing | Check the audience: sales list and a DM. Then the entry's `restricted` / `hidden` paths. |
| Slow or costly | `[DEV]` shows rounds, seconds split into model / fetch, and tokens. More than 2 rounds on a simple question usually means the model did not trust an empty result or guessed a parameter value: fix the description. Large results are the usual cause: give the endpoint a filter or a summary upstream rather than sending long lists. A cached-token count of 0 on the second question in five minutes means a system prompt changed between questions. |
| Bad wording or layout | The rules in `prompt.py` (`_RULES`), or the renderer. |
