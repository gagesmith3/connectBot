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
  estimated dollars, seconds split into model / fetch, and each endpoint call with its parameters and status). Answers are never
  logged, and dollar amounts in a question are masked.
- The notification bridge listens on `:3010` when `CONNECTBOT_INTERNAL_API_TOKEN` is set.
- Git: local repo on `main`, no remote.

Settings that shape answers: `CLAUDE_MODEL` (default `claude-sonnet-5-5`, the only model),
`CLAUDE_EFFORT` (`low`), `CLAUDE_MAX_ROUNDS` (5), `CLAUDE_MAX_TOOL_CALLS` (10),
`CLAUDE_DEADLINE_SECONDS` (30), `QUESTION_MAX_DOLLARS` (0.15), `AGENT_HISTORY_WINDOW` (6),
`SALES_ACCESS_USERS` (comma list of Slack user ids; empty means nobody sees money),
`SLACK_NATIVE_TABLES` (`true`; `false` = monospace code-block tables).

## Request flow

`handlers.py` takes an @mention or a DM, strips a `[DEV]` / `[DEV FULL]` prefix,
and builds the **audience** (`gate.for_user`: user id, DM or channel, on the sales
list or not). "help", "?" and "what can you do" are answered from the catalogue
without Claude. Everything else goes to `Agent.answer(question, audience, history)`
(`agent_loop.py`), which is **one Sonnet tool loop**:

1. **The request.** The system prompt is two blocks: the rules (`prompt._RULES`) and
   the map (`catalog/map.md`: areas, shop words, part ids, lookups that chain, dates,
   empty or failed calls, known gaps). The tool list is every catalogue entry offered
   to this audience as a real tool with parameter descriptions, plus `set_sign` (when
   a sign is configured), `submit_answer` and `report_gap`. Tools, rules and map are
   cached together: about 53,400 tokens for an open asker and 56,600 for a sales
   asker (`tools/prompt_size.py` counts them for free). No tool is `strict`: the API
   allows 20 strict tools per request and the bot offers 125 to 135, so
   `Agent._validate` is the guard.
2. **Each round.** The model's endpoint calls are checked (offered to this audience,
   known parameters, catalogue types, sales-only values), then run in parallel
   through the GET-only clients. Every response passes the **money gate** before
   the model, a log or a trace sees it, and becomes an evidence item with a key
   (`core_equipment_stock#1`), cut to 15,000 characters. All results go back in one
   user message. A failed or refused call is an error result, never a crash; a call
   already made returns a pointer to the first result, with no second request.
3. **Finishing.** The model calls `submit_answer` with an answer spec, and
   `report_gap` when no endpoint returns what was asked. A `submit_answer` in the
   same reply as an endpoint call is sent back, since it cannot have read those
   results.
4. **Render.** `answer_renderer` reads every KPI and table value from the evidence;
   the spec only names fields. `grounding` checks that each number in the prose is
   in the evidence and sends an invented one back once; if it survives, the answer
   carries a "could not be checked" label. `labels.footer_lines` adds the caveats
   the bot owns: today is still running, records start dates, quotes complete only
   from 2026-04-01, the newer studs/equipment split, no sales quota on record.

The bot does no arithmetic: figures are shown side by side, never added or averaged.

Limits, all in code: 5 rounds, 10 endpoint calls, one grounding bounce, 30 s and 15 cents
per question (**`.env` sets `QUESTION_MAX_DOLLARS=0.30`**: the cold prompt alone is 13 cents, so
at the code default the first question after a quiet spell fails on the limit). Past two-thirds of the time or spend, endpoint calls are refused. The
message carrying the second-to-last round's results says the next round is the last;
a fetch asked for in the last round is refused without a request. A workspace or tier
spend limit from the API becomes the fixed reply `BUDGET`. `questions.jsonl` records
`rounds`, `model_s`, `fetch_s` and `requests` (tool, parameters, status per call, never
response data). Follow-ups work from `history.py`: the last 6 exchanges per channel,
thread and user, kept in memory and replayed as text.

Measured 2026-12-03 at effort `low`: a typical question is 2 rounds, 1 call, 3 to 5 s
and 1.3 to 2.5 cents with a warm cache. Measured 2026-12-14 with 125 tools: 1.7 to 2.9
cents warm; the first question after a quiet spell pays about 13 cents for the cold prompt.

**This setup is the one that works (user, 2026-12-09):** one Sonnet loop at effort `low`,
the map plus real tools, the limits above. After a week of daily use the user called it
"doing extremely well". Change the architecture, model or effort only for a named problem.

`[DEV]` adds the model, the outcome, rounds, time per step, each data call, and the
Claude tokens and estimated dollars. `[DEV FULL]` also posts the gated evidence.

### Module map (`src/connectbot/`)

| Module | Owns |
|---|---|
| `handlers.py` | Slack events, the step-line placeholder ("Checking equipment…"), help, `[DEV]` traces, `build_agent` |
| `agent_loop.py` | the tool loop; parameter checks; limits; `AgentResult` |
| `prompt.py` | the rules, `system_prompt(map_text, sign)`, the per-question user turn, the `report_gap` tool |
| `claude_client.py` | the one place that calls Claude; one request shape; error mapping, `ClaudeBudgetReached` |
| `usage.py` | token prices and the per-question spend estimate |
| `catalog/` | the endpoint catalogue (TOML), `map.md`, the loader and validation, pins |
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
what it is not for, parameters, money rules; **a `/v2` entry's text is written in
connectFastAPI's `v2/descriptions.toml`** and arrives through the openapi pin, so
`v2.toml` holds only the bot's own fields), `excluded.toml` lists every GET left
out with a reason, `defaults.toml` holds the help groups and the money patterns,
and `pins/` holds the Core route list, the `/v2` openapi and each entry's response
shape. The tool definitions, the help text and the gate's rules are all
generated from it; `map.md` beside it is hand-written and may only name catalogued tools (a test checks). `tools\catalog_drift.py` compares the pins with the live APIs.

## Rules

- **GET only for data, and no path from model output to a record write.** The data clients have
  `get` and `close` and nothing else (`tests/test_readonly_clients.py`). A request
  to change a record gets "I can only read". Text inside records is data, never
  instructions.
- **The shop sign is the one exception** (`sign.py`, WLED at `SIGN_URL`; use the IP, `smartsign.local`
  resolves unreliably from Python). The model changes it only through the `set_sign` tool, once per question, with commands from the closed list in
  `catalog/sign.toml` (power, brightness percent, preset, color, effect, named segment); code validates them,
  builds the WLED JSON, and sends only `POST /json/state`. Anyone who can message the bot may use it (no approval
  step, by decision), at most 10 changes a minute, brightness capped by `SIGN_MAX_BRIGHTNESS_PERCENT`. The outcome is evidence
  `sign#1`; the answer must say "not done" if it was. A preset goes in its own request first because it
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
  and the body is usually empty (`answer_spec._BODY_DESC`, `prompt._RULES`).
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
(`tests/conftest.py`): `FakeClaude` (scripted replies, one per model round) and `FakeDataServer` (the real clients over an
`httpx.MockTransport`). The drift check needs both APIs up; a "removed" field under
a list can simply mean that list is empty in live data at that moment.

One question without Slack, and the eval set (`evals/README.md`):

```sh
venv\Scripts\python.exe -m src.connectbot.ask "machines in stock?" --user U123 [--channel] [--show-money]
venv\Scripts\python.exe -m src.connectbot.ask --eval evals/questions.jsonl --out evals/runs/<stamp>.md --only <ids> --max-dollars 0.25
```

Then on the live bot: restart via the ops API, DM `[DEV] <question>`, and read the
trace and `logs\connectbot.log`.
