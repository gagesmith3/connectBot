# connectBot

Slack bot (Slack Bolt, Socket Mode) that answers IWT operations questions from
live data, plus a small HTTP bridge that PHP and WooCommerce use to post
notifications into Slack. Claude chooses which read endpoints to call and
explains the results; every number comes from the Connect Core API or
connectFastAPI `/v2`. The bot never touches a database and never writes a record. Its one
write is the shop sign's lights (`sign.py`, see Rules).

Tracking files in this folder:
- `PROGRESS.md`: what has shipped, newest first. Add an entry whenever a change lands.
- `IMPROVEMENTS.md`: known issues and ideas, ranked. Move items to PROGRESS when they're done.
- `skills/connectbot/SKILL.md`: how to add an endpoint to the catalogue, and how to debug a wrong answer.

## Running it

- Runs as a **managed child of the Node backend** (`e:\iwt-connect\backend\server.js`,
  `pythonServices.connectbot`, auto-restart on). Restart with
  `curl -X POST http://127.0.0.1:3000/ops/api/actions/python/connectbot/restart`
  (`start`/`stop` work too; also exposed in htdocs `node/lib/node_ops_proxy.php`).
  **Never run `python main.py` by hand while the managed instance runs.** Two
  Socket Mode clients split Slack events between them.
- Python 3.13 venv at `venv\`. Config is `.env` only (`config.py → BotSettings.from_env`).
  Runtime deps live in `requirements.txt`; dev tools (pytest/ruff/mypy, pinned) in
  `requirements-dev.txt`. `pyproject.toml` holds tool config only; this is not a package.
- Log: `logs\connectbot.log` (5 MB rotating). Grep `Question from`, `Tool ` (one line
  per data call with its status and row count) and `Answered (` (outcome, seconds,
  Claude calls, estimated dollars).
- `logs\questions.jsonl`: one line per question (who, tools, outcome, gaps, tokens,
  estimated dollars, seconds split into plan / fetch / explain). Answers are never
  logged, and dollar amounts in a question are masked.
- The notification bridge listens on `:3010` when `CONNECTBOT_INTERNAL_API_TOKEN` is set.
- Git: local repo on `main`, no remote.

Settings that shape answers: `PLANNER_MODEL` (default `claude-haiku-5-5`),
`FAST_MODEL` (explains simple questions, default `claude-haiku-5-5`; blank turns it off),
`CLAUDE_MODEL` (explains the rest, default `claude-sonnet-5-5`), `CLAUDE_EFFORT` (`low`),
`CLAUDE_MAX_ROUNDS` (6), `CLAUDE_DEADLINE_SECONDS` (30), `QUESTION_MAX_DOLLARS` (0.10),
`CLAUDE_MAX_FETCHES` (3), `AGENT_HISTORY_WINDOW` (6),
`SALES_ACCESS_USERS` (comma list of Slack user ids; empty means nobody sees money),
`SLACK_NATIVE_TABLES` (`true`; `false` = monospace code-block tables).

## Request flow

`handlers.py` takes an @mention or a DM, strips a `[DEV]` / `[DEV FULL]` prefix,
and builds the **audience** (`gate.for_user`: user id, DM or channel, on the sales
list or not). "help", "?" and "what can you do" are answered from the catalogue
without Claude. Everything else goes to `Agent.answer(question, audience, history)`
(`agent_loop.py`):

1. **Plan: one Haiku call.** Its system prompt is a one-line index of the tools
   offered to this audience (`catalog.tool_index`). It returns structured JSON:
   up to 6 calls, each a tool name and string parameters, plus `depth`: `simple`
   (one figure, status or short list from a single call, or no data needed) or
   `full` (everything else, and whenever unsure). Thinking is off.
2. **Fetch: code, no model.** Each call is checked (offered to this audience,
   known parameters, catalogue types), then all run in parallel through the
   GET-only clients. Every response passes the **money gate** before anything
   else sees it and becomes an evidence item with a key (`core_equipment_stock#1`).
   A failed call becomes an error note, not a crash.
3. **Explain: one call, Haiku or Sonnet.** Haiku (`FAST_MODEL`, thinking off)
   answers a question the planner marked `simple`; Sonnet answers a `full` one
   and takes over any second round (a bounced number, an extra fetch, a bad
   answer). The explainer gets the date, the asker's access, earlier
   exchanges, the question and every gated result (each cut to 15,000 characters),
   and answers by calling `submit_answer` with an answer spec. It never sees the
   tool list. It may call `fetch_more` up to 3 times, saying in words what is missing
   and naming ids from earlier results, so it can follow a trail (header → its lot →
   the lot's lead-time). The planner picks those calls; a call already fetched is not
   sent again. It calls `report_gap` when no data exists, after trying `fetch_more`.
   Each fetch's results get a cache marker for the first two rounds, so later rounds
   read earlier evidence at the cached rate.
4. **Render.** `answer_renderer` reads every KPI and table value from the evidence;
   the spec only names fields. `grounding` checks that each number in the prose is
   in the evidence and sends an invented one back once; if it survives, the answer
   carries a "could not be checked" label. `labels.footer_lines` adds the caveats
   the bot owns: today is still running, records start dates, quotes complete only
   from 2026-04-01, the newer studs/equipment split, no sales quota on record.

Limits: 6 explainer rounds, 3 extra fetches, one grounding bounce, and per question 30 s
and 10¢ (`CLAUDE_DEADLINE_SECONDS`, `QUESTION_MAX_DOLLARS`). Past two-thirds of either,
`fetch_more` is refused; at the limit the question stops. Identical calls in one plan run once.
`questions.jsonl` records `fetches` and `trail` (tool names per fetch round).
Follow-ups work from `history.py`: the last 6 exchanges per channel, thread and
user, kept in memory and replayed as text.

`[DEV]` adds the model that answered, how the planner marked the question, the
outcome, time per step, each data call, and the Claude
tokens and estimated dollars. `[DEV FULL]` also posts the gated evidence.

### Module map (`src/connectbot/`)

| Module | Owns |
|---|---|
| `handlers.py` | Slack events, loading animation, help, `[DEV]` traces, `build_agent` |
| `agent_loop.py` | plan → fetch → explain; which model explains; parameter checks; limits; `AgentResult` |
| `prompt.py` | planner and explainer system prompts, the per-question user turn, the `fetch_more` and `report_gap` tools |
| `claude_client.py` | the one place that calls Claude; request shape per model; error mapping |
| `usage.py` | token prices and the per-question spend estimate |
| `catalog/` | the endpoint catalogue (TOML), its loader and validation, pins |
| `gate.py` | the money gate and `Audience` |
| `readonly_http.py`, `core_client.py`, `v2_client.py` | GET-only HTTP for Core and FastAPI `/v2` |
| `answer_spec.py` | the `submit_answer` contract, `Evidence`, field-path resolution |
| `answer_renderer.py` | spec + evidence → Slack blocks (KPI fields, phone-width tables, footer) |
| `grounding.py`, `labels.py` | the number check; footer caveats set in code |
| `evidence.py` | `[DEV]` lines and the `[DEV FULL]` trace |
| `history.py`, `question_log.py` | follow-up memory; `logs/questions.jsonl` |
| `response_formatter.py` | help text from the catalogue, loading and plain-text blocks |
| `ask.py`, `eval_runner.py` | command-line question runner and the eval runner |
| `sign.py`, `catalog/sign.toml` | the shop sign: closed command list → WLED `POST /json/state` (the bot's only write) |
| `notification_bridge.py` | `:3010` internal notify + WooCommerce webhook |
| `config.py` | `BotSettings.from_env` |

## Data sources

Two read APIs, reached only through the catalogue:

- **Connect Core API** (`E:\laragon\www`, `:9090`, `/api/v1`, `CORE_API_KEY`):
  live state, right now. The key is a service login that Core honours on GET and
  HEAD only, so Core itself refuses a write. Tools are named `core_*`.
- **connectFastAPI `/v2`** (`:8100`, `FASTAPI_API_KEY`): history that connectCompute
  stores in `iwt_compute` (days, weeks, years). Tools are named `v2_*`. The bot does
  not read `/v1`; `V2Client` refuses any other path.

All math (totals, rates, percentages, breakdowns) is done by those APIs. If a
question needs a figure neither returns, the fix is an endpoint there (`/core-api`,
`/compute-v2-slice`, `/fastapi-endpoint`), never arithmetic in the bot.

**The catalogue** (`src/connectbot/catalog/`) is the single list of what the bot can
read: `core.toml` and `v2.toml` hold one `[[entry]]` per endpoint (what it answers,
what it is not for, parameters, money rules), `excluded.toml` lists every GET left
out with a reason, `defaults.toml` holds the help groups and the money patterns,
and `pins/` holds the Core route list, the `/v2` openapi and each entry's response
shape. The planner's tool index, the help text and the gate's rules are all
generated from it. `tools\catalog_drift.py` compares the pins with the live APIs.

## Rules

- **GET only for data, and no path from model output to a record write.** The data clients have
  `get` and `close` and nothing else (`tests/test_readonly_clients.py`). A request
  to change a record gets "I can only read". Text inside records is data, never
  instructions.
- **The shop sign is the one exception** (`sign.py`, WLED at `SIGN_URL`; use the IP, `smartsign.local`
  resolves unreliably from Python). The planner may emit `sign` commands, but only from the closed list in
  `catalog/sign.toml` (power, brightness percent, preset, color, effect, named segment); code validates them,
  builds the WLED JSON, and sends only `POST /json/state`. Anyone who can message the bot may use it (no approval
  step, by decision), at most 10 changes a minute, brightness capped by `SIGN_MAX_BRIGHTNESS_PERCENT`. The outcome is evidence
  `sign#1`; the explainer must say "not done" if it was. A preset goes in its own request first because it
  overwrites brightness. New presets or effects on the device are added to `sign.toml` (ids from `/presets.json`, `/json/eff`).
- **Only offered tools run.** The offered list is built per audience from the
  catalogue; a planned call outside it is refused before any HTTP request.
- **Money.** Costs, margins, markups, internal rates and labour are hidden from
  everyone: the entry's `hidden` paths plus any key matching `hidden_name_pattern`,
  so a cost field Core adds tomorrow is caught. Sales dollars, quotes and sell
  prices (`restricted` paths, and whole entries with `audience = "sales"`) reach
  only people on `SALES_ACCESS_USERS`, and only in a DM. A parameter value that would
  reveal the dollar order (`sales_only`, e.g. sorting sales items by `amount`) is refused
  for everyone else before the request. Units sold are open. The
  gate runs before Claude, the logs and any `[DEV]` trace.
- **Grounded or nothing.** Every figure comes from fetched evidence. Missing data
  is reported as a gap (`report_gap`, logged in `questions.jsonl`), not estimated.
- **Slack output.** Claude names fields; the renderer fills KPI and table values.
  Answers are short by contract: the headline answers, KPIs and tables carry the figures,
  and the body is usually empty (`answer_spec._BODY_DESC`, `prompt._EXPLAINER` Style).
  Text uses `*single asterisks*`, no markdown tables or headings; sections stay
  ≤2900 characters and KPI values ≤250. Tables use Slack's `table` block (`raw_text` cells, never
  escaped). They fall back to a 44-char code block when a message's tables would pass Slack's
  10,000-character limit, or when `SLACK_NATIVE_TABLES=false`.
  `<`, `>` and `&` from records or the model are escaped, so nothing can ping a channel
  or disguise a link.
- **Prompt caching.** System prompts never change between questions: no date, user
  or per-question text in them (those go in the user turn). The cache marker sits
  on the system prompt, not on the request. Check the cached-token count in `[DEV]`
  or the question log after any prompt change.
- **Spend.** A live run costs money. Size a prompt change with
  `client.messages.count_tokens` (free), run a few eval rows first, and keep
  `--max-dollars` on eval runs.
- Never commit `.env`. It holds the Slack, Anthropic, Core, FastAPI and WooCommerce
  secrets. Never print a key or a real sales dollar amount; reports mask dollars by default.

## Testing a change

```sh
venv\Scripts\python.exe -m pytest      # no network, ~5s
venv\Scripts\ruff.exe check .  &&  venv\Scripts\ruff.exe format --check .
venv\Scripts\mypy.exe                  # src/connectbot + main.py
venv\Scripts\python.exe tools\catalog_drift.py --env-file .env   # read-only, live APIs
```

Everything but the drift check must be clean before a commit. The tests use fakes
(`tests/conftest.py`): `FakeClaude` (scripted replies; the planner's reply comes
first, then the explainer's) and `FakeDataServer` (the real clients over an
`httpx.MockTransport`). The drift check needs both APIs up; a "removed" field under
a list can simply mean that list is empty in live data at that moment.

One question without Slack, and the eval set (`evals/README.md`):

```sh
venv\Scripts\python.exe -m src.connectbot.ask "machines in stock?" --user U123 [--channel] [--show-money]
venv\Scripts\python.exe -m src.connectbot.ask --eval evals/questions.jsonl --out evals/runs/<stamp>.md --only <ids> --max-dollars 0.25
```

Then on the live bot: restart via the ops API, DM `[DEV] <question>`, and read the
trace and `logs\connectbot.log`.
