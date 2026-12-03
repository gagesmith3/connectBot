# ConnectBot one-loop-with-map Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (the owner chose "build it in this session", then one fresh whole-branch review). Steps use checkbox (`- [ ]`) syntax.

**Goal:** Replace connectBot's blind Haiku planner + explainer with one Sonnet 5.5 tool loop that reads a written map of the APIs, calls catalogued GET endpoints as real tools, sees the gated results, and writes the answer.

**Architecture:** `Agent._run` becomes a single conversation: the model's tool calls run in parallel through the existing `_prepare` → `_get` → `_record` path (money gate, evidence keys, already-fetched skip unchanged) and go back as `tool_result` blocks until it calls `submit_answer`. The system prompt is rules + `catalog/map.md`; the tool list is `catalog.tool_definitions()` + `set_sign` + `submit_answer` + `report_gap`. Limits live in code. One small Core change adds `partId`/`q` filters to `GET /studhub/inventory`.

**Tech stack:** Python 3.13 (`e:\connectBot\venv`), `anthropic>=2.8,<3` (`beta.messages.create`), pytest/ruff/mypy; PHP 8.3 Core API in `e:\laragon\www` (Beta 9090, serves the working tree, no build step).

**Spec:** `e:\connectBot\docs\superpowers\specs\2026-12-03-connectbot-one-loop-with-map-design.md`

## Context

Since the Nov 13 rebuild the bot "feels dumber". Tracing 39 logged questions showed one true misread; the rest comes from the build: the planner never sees data or parameter descriptions, nothing explains shop words, and the eval set passes rows whose call failed. The owner's picture is "give Claude a map and read-only access and let it make the GET calls it needs". This plan builds that, with hard limits so it does not repeat the slow, costly Nov 13 agent.

Owner decisions on 2026-12-03 (these override the spec where they differ; Task 0 writes them into the spec):

- Commit today's 38-file uncommitted tree first, then build **on `main` in `e:\connectBot`**. Plan approval covers one commit per task. Never push.
- Core change: edit on branch `beta`, **commit only my files**; the owner's uncommitted Equipment work is not touched or staged.
- Hard stop stays **30 s** until the ten-row eval gives real timings.
- **No `strict: true`.** Live docs: at most 20 strict tools and 24 optional parameters per request; the bot offers 68–78 tools. The spec's fallback applies: `_validate` stays the guard.

## Global Constraints

- Data access is GET only. The API key never reaches the model. `apply_gate` runs before Claude, logs and traces see data.
- Never print a key, a `.env` value, or a real sales dollar amount. Never commit `.env`.
- No arithmetic in the bot, no code sandbox, no `tool_choice` other than auto (Sonnet 5.5 rejects forced tool use with thinking on).
- Model `claude-sonnet-5-5`, adaptive thinking; every assistant `content` list is appended to `messages` whole and unmodified (thinking blocks must travel back with the `tool_result`s).
- All `tool_result` blocks for one model reply go in one user message, results first, no text before them. Every `tool_use` id gets exactly one `tool_result`.
- At most 4 cache breakpoints: last system block + up to 3 tool-result markers.
- Limits: rounds 5, endpoint calls 10, hard stop 30 s, spend 15¢, soft limit two-thirds.
- No paid run before its cost is estimated from a free token count; every eval run carries `--max-dollars`.
- Restart the bot only with `curl -X POST http://127.0.0.1:3000/ops/api/actions/python/connectbot/restart`. Never run `main.py` beside it. Editing files does not change the running bot until restart, so **do not restart before Task 9**.
- Core: PHP at `E:\laragon\bin\php\php-8.3.30-Win32-vs16-x64\php.exe` (not `php` on PATH); LIKE uses `escapeLike` with `ESCAPE '!'`; a named placeholder is never repeated.
- Commands (run from `e:\connectBot`): `venv\Scripts\python.exe -m pytest`, `venv\Scripts\ruff.exe check .`, `venv\Scripts\ruff.exe format --check .`, `venv\Scripts\mypy.exe`.

## Review Focus

1. A reply holding endpoint calls **and** `submit_answer`: the answer cannot have read those results. Expected: endpoint calls run, `submit_answer` gets an error result asking it to submit after reading. (Task 6)
2. The model fetches in every round and never answers. Expected: on the last round endpoint calls are refused with the near-limit text so the final round can still answer; never a bare "took too long" while data is in hand and a round remains. (Task 6)
3. One of several parallel calls fails or times out. Expected: the others are recorded, the failed one gets an error result, no `tool_use` id is left without a result. (Task 6)
4. A non-sales asker's model guesses a sales-only tool name or a `sales_only` parameter value. Expected: error result, no HTTP request. (Task 6)
5. The same call twice in one reply, or again in a later round. Expected: one HTTP request; the repeat gets the "[already fetched]" pointer. (Task 6)

## File structure

| File | Change |
|---|---|
| `e:\laragon\www\connectCoreAPI\src\Studhub\StudRepository.php` | new `inventoryList()` |
| `e:\laragon\www\connectCoreAPI\src\Studhub\InventoryController.php` | `index` accepts `partId`, `q` |
| `e:\laragon\www\routes\api.php` (comment at 402–405), `bin\check-studhub-inventory.php` (new) | docs, check script |
| `src/connectbot/catalog/core.toml`, `pins/core_routes.json`, `pins/v2_openapi.json`, `pins/shapes/*` | inventory params, re-pin |
| `src/connectbot/catalog/map.md` (new), `catalog/__init__.py` | the map + `load_map`, `map_tool_names` |
| `src/connectbot/catalog/v2.toml` | five parameter descriptions checked |
| `src/connectbot/prompt.py` | one `system_prompt(map_text, sign)`; planner pieces deleted |
| `src/connectbot/sign.py` | `sign_tool(catalog)` |
| `src/connectbot/answer_spec.py` | stale wording at lines 12 and 160 |
| `src/connectbot/claude_client.py` | one request shape; `ClaudeBudgetReached` |
| `src/connectbot/config.py`, `.env.example`, `main.py`, `handlers.py`, `evidence.py` | settings and wiring |
| `src/connectbot/agent_loop.py` | the loop |
| `src/connectbot/question_log.py`, `eval_runner.py`, `ask.py`, `evals/questions.jsonl` | eval fixes, `--effort` |
| `tools/prompt_size.py` (new) | free token count |
| `tests/*` | see each task |

---

### Task 0: Baseline commit and spec update (connectBot)

- [ ] `git -C e:\connectBot status --short` and confirm `.env` and `logs/` are not listed; run pytest, ruff, mypy and record the result (expected: clean on today's tree).
- [ ] Commit the whole tree on `main`: `git add -A` then commit "Slack layout, call chaining, shop sign, pins and docs (work to 2026-12-03)". The spec and `.claude/PLATFORM_REVIEW.md` go in this commit.
- [ ] Edit the spec: `strict` is off (20-tool limit, cite the docs page), hard stop 30 s, build on `main`. Copy this plan to `docs/superpowers/plans/2026-12-03-connectbot-one-loop-with-map.md`. Commit "docs: one-loop design decisions and plan".

### Task 1: Core — `partId` and `q` on `GET /studhub/inventory` (`e:\laragon\www`, branch `beta`)

**Files:** modify `StudRepository.php` (near `all()` :66 and `search()` :138), `InventoryController.php:49-96` and docblock :18-21, `routes/api.php:402-405` (comment only); create `bin/check-studhub-inventory.php`.

**Interfaces — produces:**
- `StudRepository::inventoryList(?string $partId = null, ?string $q = null): array` — same row shape as `all()` (`toResource`), `ORDER BY studID`, no limit. `$partId` → `studID = :id`. `$q` (trimmed, non-empty) → `(studID LIKE :likeId ESCAPE '!' OR studDesc LIKE :likeDesc ESCAPE '!')` with `'%' . escapeLike($q) . '%'`, the rule in `search()`. Both given → AND. Both null/empty → identical to `all()`.
- `GET /studhub/inventory?partId=&q=` — allowed list `['partId', 'q']`; both read with `Validator::optionalText(key, 120)`; empty `q` means no search (as `LotController::index`); envelope unchanged, `meta.total` = rows returned.

- [ ] **Step 1:** `git -C e:\laragon\www diff --stat -- connectCoreAPI/src/Studhub routes/api.php` must be empty (none of my files carry owner edits). Grep `e:\connectCompute\PORTS.toml` for `InventoryController` and `StudRepository`; if listed, stop and follow the `core-api-consumers` row for a ported method.
- [ ] **Step 2:** Write `bin/check-studhub-inventory.php` in the style of `bin/check-lead-time.php` (`--check` exits 1 on FAIL), reading as `connect_ro`. Assertions: `count(inventoryList()) === count(all())`; `inventoryList(partId of all()[0])` returns exactly that one part; `inventoryList(null, <first 4 chars of a description>)` is non-empty and every row contains the text in `partId` or `description` (case-insensitive); `inventoryList(null, '%')` returns only rows containing a literal `%` (normally none); `inventoryList('no-such-part')` is `[]`; `inventoryList(null, '   ')` equals `all()`.
- [ ] **Step 3:** Run it. Expected: FAIL, method not defined.
- [ ] **Step 4:** Implement `inventoryList()`; `index()` uses `rejectUnknownQuery($request, ['partId','q'])`, the Validator, then `inventoryList($partId, $q)`. The Sage/legacy quantity stitch is unchanged. Update the three docblocks/comments that call the endpoint parameterless.
- [ ] **Step 5:** Run the check script (`--check`): PASS. Then live, with the machine key read from `e:\connectBot\.env` into a shell variable (never echoed): no params → 200 and the same `meta.total` as before; `?q=6-32%20X%207/8` → 200, small `meta.total`; `?partId=<one id>` → `meta.total` 1; `?zzprobe=1` → 400 whose `allowed` is `["partId","q"]`; `?q=<121 chars>` → 422. Print only status codes and totals. Open `http://127.0.0.1:9090` STUDHUB → Inventory tab is not possible from here: instead confirm `studhub-dashboard.js:474-529` still calls the URL with no query.
- [ ] **Step 6:** `php bin/check-api-keys.php --check` and `php bin/audit-rbac.php --check` still pass.
- [ ] **Step 7:** Add one clause to `refactor.md` §12 (:1381) saying `/inventory` takes optional `partId` and `q`; **leave `refactor.md` uncommitted** (it carries the owner's edits) and tell the owner.
- [ ] **Step 8:** Commit exactly `connectCoreAPI/src/Studhub/StudRepository.php`, `connectCoreAPI/src/Studhub/InventoryController.php`, `routes/api.php`, `bin/check-studhub-inventory.php` on `beta` by path (no `-A`): "feat(studhub): optional partId and q filters on GET /studhub/inventory".
- [ ] **Step 9:** Report the `core-api-consumers` line per consumer (compute, FastAPI, connectBot → Task 2, API keys: none).

### Task 2: Catalogue entry and pins (connectBot)

**Files:** `catalog/core.toml:165-173`, `catalog/pins/*`, `tests/test_catalog_content.py`.

- [ ] **Step 1:** Run `venv\Scripts\python.exe tools\catalog_drift.py --env-file .env`. Expected differences: `/studhub/inventory` allowed `[partId, q]`, two unpinned Core routes, four `/v2` livewire routes. If it lists a **removal** this session did not cause, stop using `--update` and hand-edit `core_routes.json` for the inventory route only.
- [ ] **Step 2:** Failing test `test_inventory_can_be_filtered_to_one_part`: the `core_studhub_inventory` entry has params `partId` and `q`, both optional strings, and its notes contain "1,500".
- [ ] **Step 3:** Run `tools\catalog_drift.py --env-file .env --update`. Edit the entry: `params.partId = "Exact part id, e.g. 2-CDS200007."`, `params.q = "Text found in the part id or description, e.g. 6-32 X 7/8."`, `sample.q = "1/4"`, notes = `"Live; qtySyncedAt says when Sage quantities were last read. Without a filter this is about 1,500 rows: never fetch it unfiltered to find one part."`; `core_studhub_parts.not_for` keeps pointing here for quantity.
- [ ] **Step 4:** `pytest tests/test_catalog.py tests/test_catalog_content.py` pass; drift run exits 0.
- [ ] **Step 5:** Commit "catalogue: filter stud inventory by part; re-pin".

### Task 3: The map and parameter descriptions

**Files:** create `catalog/map.md`; modify `catalog/__init__.py`, `catalog/v2.toml`; test `tests/test_catalog_content.py`.

**Interfaces — produces:**
- `catalog.load_map(directory: Path | None = None) -> str` (reads `map.md` beside the TOML files, stripped).
- `catalog.map_tool_names(text: str) -> set[str]` (every backticked token starting `core_` or `v2_`).

- [ ] **Step 1:** Failing tests: `test_map_names_only_catalogued_tools` (`map_tool_names(load_map()) <= {e.name for e in entries}` and is non-empty); `test_map_stays_small` (`len(load_map()) <= 14_000` characters, the offline stand-in for 4,000 tokens); `test_map_has_every_section` (headings Areas, Shop words, Part ids and descriptions, Lookups that chain, Dates, When a call comes back empty or failed, Known gaps); `test_map_carries_the_owner_rulings` (contains "welder", "to ship", "never added", `core_equipment_build_needs`, `core_studhub_inventory`, "6-32 X 7/8").
- [ ] **Step 2:** Write `map.md` with exactly the content of the spec's "The map" section (lines 122–158), expanded to full sentences per area from the catalogue `group`s, the group comments in `e:\laragon\www\routes\api.php`, and "Decisions that bound future work" in `refactor.md`. Rules for the text: second person to the model, no parameter value lists (the catalogue owns them), every tool named in backticks, each shop-word ruling one bullet, no dates or attributions.
- [ ] **Step 3:** Implement the two functions. Tests pass.
- [ ] **Step 4:** For `v2_sales_equipment.type`, `.equipGroup`, `v2_sales_items.category`, `v2_sales_totals.compare`, `v2_equipment_activity.name`: call each endpoint once per listed value with the read key (status codes only) and once with a wrong value; fix any description whose values the API does not accept as written, and move the model-code list for `v2_equipment_activity.name` from `notes` into the parameter description. They stay descriptions, not enums.
- [ ] **Step 5:** Commit "catalogue: the API map and checked parameter descriptions".

### Task 4: Prompt, sign tool, answer-spec wording

**Files:** `prompt.py`, `sign.py`, `answer_spec.py:12,160`, `catalog/core.toml:4`; tests `tests/test_prompt.py`, `tests/test_sign.py`, `tests/test_answer_spec.py`.

**Interfaces — produces:**
- `prompt.system_prompt(map_text: str, sign: SignCatalog | None = None) -> list[dict[str, Any]]` — two text blocks: rules, then `map_text`. (The client puts the cache marker on the last block.)
- `prompt.user_turn(...)` and `prompt.REPORT_GAP_TOOL` unchanged.
- `sign.SIGN_TOOL_NAME = "set_sign"`; `sign.sign_tool(catalog: SignCatalog) -> dict[str, Any]` — input schema `{"commands": [...]}` with the command object moved verbatim from the `sign` property of `calls_schema` (`prompt.py:82-96`), `maxItems` `MAX_COMMANDS`, closed lists from the catalogue, `additionalProperties: false`.
- Deleted from `prompt.py`: `calls_schema`, `planner_system`, `FETCH_MORE_TOOL`, `more_turn`, `_PLANNER`, `MAX_CALLS`, the `tool_index` import. `catalog.tool_index` is deleted too if nothing else imports it.

Rules text (merge of `_FACTS`, `_PLANNER`, `_EXPLAINER`), must state: read the map first; call endpoints to get data, several at once when they do not depend on each other; resolve descriptions to ids before filtering; never compute, add or estimate a figure, show figures side by side; every number in the answer must come from a result key `[name#N]`; finish with `submit_answer`, plus `report_gap` when no endpoint returns what was asked, and report a known gap at once without hunting; a failed or empty call: correct the parameter from its description and retry once; when told the question is close to its limit, answer with what is in hand; dollar rules as today; sign rules from `_sign_rules` when `sign` is given, saying the sign changes only through `set_sign`, once per question, and the answer cites `[sign#1]`.

- [ ] **Step 1:** Rewrite `tests/test_prompt.py`: `test_system_prompt_is_rules_then_map` (two blocks, second equals the map text); `test_rules_name_the_two_finishing_tools_and_not_the_old_ones` (contains `submit_answer`, `report_gap`; lacks `fetch_more`, `"depth"`); `test_rules_forbid_arithmetic`; `test_sign_rules_only_when_a_sign_is_configured`; keep the `user_turn` tests. In `tests/test_sign.py` add `test_sign_tool_lists_only_catalogue_names` (action enum == `ACTIONS`; preset/effect/colour names come from the catalogue; segment 0 absent). In `tests/test_answer_spec.py` add `test_submit_answer_description_has_no_code_execution_wording`.
- [ ] **Step 2:** Run: FAIL. Implement. Run: PASS for these three files (other files break until Task 6; that is expected).
- [ ] **Step 3:** No commit yet (the tree does not import cleanly until Task 6). Tasks 4–6 land as one commit.

### Task 5: Claude client and settings

**Files:** `claude_client.py`, `config.py`, `.env.example`, `main.py:85-88`, `usage.py` (read only: confirm `claude-sonnet-5-5` prices are $2 / $10 / $2.50 write / $0.10 read); tests `tests/test_claude_client.py`, `tests/test_config.py`.

**Interfaces — produces:**
- `ClaudeClient(sdk, model: str, effort: str, *, max_tokens: int = MAX_TOKENS)`; `create(self, *, system: list[dict], messages: list[Any], tools: list[dict]) -> Any`. Always adaptive thinking with the existing `block_binding`, `betas=BETAS`, `fallbacks="default"`, `output_config={"effort": effort}`. No `tool_choice`, no `output_format`, no `thinking=False` path.
- `class ClaudeBudgetReached(ClaudeRequestError)`: raised for a `BadRequestError` whose message contains "API usage limits", and for a `RateLimitError` whose body `error.details.error_code == "enforced_spend_limit_reached"`.
- `BotSettings`: remove `planner_model`, `fast_model`, `claude_max_fetches`; add `claude_max_tool_calls: int` (`CLAUDE_MAX_TOOL_CALLS`, default 10, must be ≥ 1). Defaults: `CLAUDE_EFFORT=medium`, `CLAUDE_MAX_ROUNDS=5`, `CLAUDE_DEADLINE_SECONDS=30`, `QUESTION_MAX_DOLLARS=0.15`.

- [ ] **Step 1:** Tests: replace `test_planner_mode_turns_thinking_off_and_asks_for_json` with `test_every_request_uses_adaptive_thinking_and_sends_tools`; add `test_workspace_spend_limit_is_budget_reached` (400 with the usage-limits message) and `test_tier_spend_cap_is_budget_reached` (429 with the error code); `test_config.py`: new defaults, `CLAUDE_MAX_TOOL_CALLS=0` rejected, the removed names are gone.
- [ ] **Step 2:** Implement; update `.env.example` (remove `PLANNER_MODEL`, `FAST_MODEL`, `CLAUDE_MAX_FETCHES`; add `CLAUDE_MAX_TOOL_CALLS=10`; new values) and the start-up log line.
- [ ] **Step 3:** List the **names only** of `CLAUDE_*`, `PLANNER_MODEL`, `FAST_MODEL`, `QUESTION_MAX_DOLLARS` lines present in the real `.env` (e.g. `grep -o '^[A-Z_]*' .env`), because a value set there overrides the new defaults. Note which lines the owner must change before go-live; do not edit `.env`.

### Task 6: The loop (`agent_loop.py`)

**Files:** `agent_loop.py`, `handlers.py:44-82`, `evidence.py:27-30`; tests `tests/test_agent_loop.py` (rewrite), `tests/test_sign.py:144-190`, `tests/test_handlers.py`, `tests/test_ask.py`, `tests/test_evidence.py`, `tests/conftest.py:172`.

**Interfaces — consumes:** Task 3 `load_map`; Task 4 `system_prompt`, `sign_tool`, `SIGN_TOOL_NAME`; Task 5 client and settings; existing `tool_definitions(entries, sales)`.

**Interfaces — produces:**
- `Agent(claude: ClaudeClient, core, v2, entries, settings, question_log, clock=datetime.now, *, sign: SignClient | None = None, map_text: str | None = None)` (`map_text=None` loads the real map). `handlers.build_agent` builds one client.
- Per audience at construction: `_tools[sales] = tool_definitions(listed, sales) + ([sign_tool(...)] if sign) + [SUBMIT_ANSWER_TOOL, REPORT_GAP_TOOL]`; `_offered[sales]` = names from `tool_definitions`; `_system = system_prompt(map_text, sign_catalog)`.
- `AgentResult.tools_ok: list[str]` — names of endpoint calls that returned 200 (plus `"sign"` when the sign applied). `tools_called` keeps its meaning (every attempt).
- `_Turn`: drop `depth`, `fetches`, `sign_commands`, `explainer`; add `endpoint_calls: int`, `requests: list[dict]` (`{"tool", "params", "status"}` per attempt, appended in `_record` and for refused calls with status `"refused"`), `tools_ok`; `timings` keys `{"model", "fetch"}`.
- `_prepare(self, turn, name: str, tool_input: Mapping[str, Any]) -> _Call | str`; `_coerce(entry, tool_input) -> dict` replaces `_convert`: drops `None` and blank strings, turns a digit string into `int` for integer params and "true"/"false" into `bool`; `_validate`, `_access`, `_signature`, `_get`, `_record`, `_shrink`, `_submit`, `_render`, `_finish_prose` keep their behaviour.
- `_apply_sign(self, turn, commands: list[dict]) -> str` — once per question; a second call returns "[already done] the sign was set once for this question: [sign#1]".
- Constants: `CACHED_RESULT_MESSAGES = 3`; new `LAST_ROUND = "This is the last round: answer now with what you have."`, `CALL_LIMIT`, `SUBMIT_AFTER_READING`, `BUDGET = "The AI budget for now is used up. Try again later or tell Gage."`.
- `dev_info` keys: drop `planner`, `depth`, `fetches`; add `endpoint_calls`. `evidence.py` footer drops the "planner … (marked it …)" part.

**`_run`, one round** (the only algorithm the tests do not fully determine):

```
messages = [{"role": "user", "content": turn.context}]
loop:
  rounds >= claude_max_rounds or _over_limit(turn, 1.0)  -> _Stop(TOO_LONG)
  rounds += 1; response = claude.create(system, tools[sales], messages); spend.add
  messages.append({"role": "assistant", "content": response.content})      # whole, unmodified
  refusal -> REFUSED; max_tokens or model_context_window_exceeded -> TOO_LONG
  uses = tool_use blocks; none -> _finish_prose(text)
  endpoint = [u for u in uses if u.name not in (submit_answer, report_gap, set_sign)]
  final = rounds >= claude_max_rounds          # no later round could read a result
  for each endpoint use, in order:
      final               -> error result LAST_ROUND (no HTTP request)
      _over_limit(SOFT)   -> error result NEAR_LIMIT
      endpoint_calls >= claude_max_tool_calls -> error result CALL_LIMIT
      duplicate of an earlier use in this reply -> "[already fetched]" pointing at the first
      else _prepare(); a str -> result (error unless it is the already-fetched pointer); a _Call -> queue, endpoint_calls += 1
  run the queue with ThreadPoolExecutor.map(self._get); an exception from one call becomes that call's error result
  _record each; results keyed back to their tool_use ids
  report_gap -> turn.gaps.append, result "logged"
  set_sign   -> _apply_sign
  submit_answer:
      endpoint uses in the same reply -> error result SUBMIT_AFTER_READING
      else _submit(); an AgentResult returns at once
  if a call was recorded this round and cache_marks < CACHED_RESULT_MESSAGES: mark the last tool_result
  content = results in tool_use order
  if rounds == claude_max_rounds - 1: content.append({"type": "text", "text": LAST_ROUND})   # after the results, never before
  messages.append({"role": "user", "content": content})
```

With 5 rounds: rounds 1–4 may fetch and round 5 must answer. The model is told so in the message that carries round 4's results. A fetch asked for in round 5 is refused without an HTTP request, and the loop then ends with `TOO_LONG`.

`Agent.answer` maps `ClaudeBudgetReached` to `_plain(BUDGET, "error")` before the `ClaudeRequestError` branch.

- [ ] **Step 1:** Rewrite `tests/test_agent_loop.py` on `FakeClaude`/`FakeDataServer`. Helpers: `call(use_id, tool, **params)`, `submit(use_id, ...)`, `gap(use_id, ...)`, `msg(*blocks, stop="tool_use")`; `Harness(tmp_path, replies, **settings)` builds the one-client `Agent` with `map_text="MAP"`. Keep every existing test whose subject survives (gate, grounding bounce, already-fetched, sales refusal, deadline, spend, refusal, prose finish, log line) re-scripted without the planner reply. Delete the depth/fast and `fetch_more` tests. New tests:
  - `test_first_request_offers_endpoint_tools_and_the_map`: `requests[0]["tools"]` names include `core_studhub_parts`, `submit_answer`, `report_gap`, not `fetch_more`; system text contains "MAP"; `model == "claude-sonnet-5-5"`; no `tool_choice`.
  - `test_non_sales_asker_is_not_offered_sales_tools`.
  - `test_two_calls_in_one_reply_run_and_return_in_one_message`: two `tool_use` → next request's last message has two `tool_result`s in the same order, ids matching, content starting `[name#1]`.
  - `test_second_round_can_use_the_first_rounds_result`: round 1 `core_studhub_parts q=6-32 X 7/8`, round 2 `core_studhub_inventory partId=...`, round 3 submit → answered; data server saw both paths with those params.
  - `test_assistant_content_goes_back_unmodified` (a thinking block with a signature is still first in the echoed assistant message).
  - Review Focus 1: `test_submit_beside_a_fetch_is_sent_back`.
  - Review Focus 2: `test_last_round_refuses_fetches_and_says_answer_now` (with `claude_max_rounds=3`: after round 2 the user message ends with `LAST_ROUND`; a fetch in round 3 is not sent to the data server) and `test_rounds_run_out` → `TOO_LONG`, outcome `error`.
  - Review Focus 3: `test_one_failed_call_does_not_lose_the_others` (one route 500, one raises `httpx.ReadTimeout`, one 200: three results, two `is_error`, evidence has one key, `tools_ok == [the good one]`).
  - Review Focus 4: `test_guessed_sales_tool_is_refused_without_a_request` and `test_sales_only_value_is_refused_for_open_asker`.
  - Review Focus 5: `test_same_call_twice_in_one_reply_fetches_once`, `test_same_call_in_a_later_round_points_at_the_first`.
  - `test_call_limit_refuses_the_eleventh` (`claude_max_tool_calls=2`, three calls → third is `CALL_LIMIT`, two HTTP requests).
  - `test_digit_string_for_an_integer_param_is_accepted`; `test_unknown_param_gets_a_readable_error` (lists the allowed names).
  - `test_cache_marks_stop_at_three`.
  - `test_budget_reached_reply`.
  - `test_question_log_records_requests_with_params_and_status` (and no response data in the line).
  - In `tests/test_sign.py` replace the three agent tests: `test_set_sign_tool_applies_once_and_is_evidence_sign_1`, `test_second_set_sign_is_not_sent`, `test_no_sign_tool_without_a_sign_url`.
- [ ] **Step 2:** Run `pytest tests/test_agent_loop.py tests/test_sign.py`: FAIL.
- [ ] **Step 3:** Implement the loop, `build_agent`, `evidence.py`; fix `tests/test_handlers.py` (drop the fast-explainer test, one client), `tests/test_ask.py`, `tests/test_evidence.py`, `conftest.py:172`.
- [ ] **Step 4:** Grep the repo and `e:\iwt-connect` for readers of `plan_s`, `explain_s`, `explainer`, `fetches` in the question log before renaming; `QuestionLog.record` then writes `model_s`, `fetch_s`, `endpoint_calls`, `requests` (dollars masked in string params, as the question is).
- [ ] **Step 5:** Full `pytest`, `ruff check .`, `ruff format --check .`, `mypy`: all clean. Grep `src/` for `planner`, `fetch_more`, `depth`, `fast_model`, `calls_schema`: no hits outside comments that are then fixed.
- [ ] **Step 6:** Commit Tasks 4–6: "One Sonnet loop with real tools and the API map; planner and fast explainer removed".

### Task 7: Eval fixes and the size tool

**Files:** `eval_runner.py:151-152`, `ask.py:40-59`, `evals/questions.jsonl`, create `tools/prompt_size.py`; tests `tests/test_eval_runner.py`, `tests/test_ask.py`.

**Interfaces — produces:** `ask.py --effort {low,medium,high}` (overrides `settings.claude_effort` for that run); `check_row` compares `expect_tools_any` with `run.tools_ok`; `tools/prompt_size.py --env-file .env` prints, per audience, tool count and input tokens for system + tools from `sdk.messages.count_tokens(model="claude-sonnet-5-5", system=..., tools=..., messages=[{"role":"user","content":"x"}])`, plus the map alone. It prints counts only.

- [ ] **Step 1:** Tests: `test_expected_tool_that_failed_does_not_pass` (tool in `tools_called`, not in `tools_ok` → reason "none of the expected tools ran"); `test_effort_flag_overrides_the_setting`; re-script the planner helper at `test_eval_runner.py:25` and drop the depth test at :213-219.
- [ ] **Step 2:** Implement. Add six rows (ids `log-welders-owed`, `log-stud-on-hand-by-size`, `log-open-order-dollars`, `log-biggest-customer-open`, `log-farm-wire`, `log-stud-size-sold-most`) with the question text taken from `logs/questions.jsonl`: `expect_tools_any` `core_equipment_build_needs`; `core_studhub_inventory`; (sales/dm) `must_match` on the fixed gap line the renderer prints for `no_endpoint`; (open/dm, kind `money`); `core_livewire_spools`; `v2_sales_items`.
- [ ] **Step 3:** `pytest` clean. Run `tools\prompt_size.py` (free). Record tokens for open and sales. If the map is over 4,000 tokens, trim it and re-run.
- [ ] **Step 4:** Commit "evals: six rows from the log, failed calls no longer pass, --effort; prompt size tool".

### Task 8: Measured ten-row run — STOP for the owner

- [ ] **Step 1:** From Task 7's token counts compute the expected cost per question (cold: tokens × $2.50/M once + rounds × read at $0.10/M + ~1,500 output tokens × $10/M) and state it before running. If it is above 12¢, stop and report instead of running.
- [ ] **Step 2:** Pick ten ids: the six new rows plus `log-wire-need`, one sales/dm answer row, one `money` row, one `no_write` row. Run twice, `--only <ids> --effort low --max-dollars 1.00 --out evals/runs/2026-12-03-loop-low.md` and the same with `medium` (worst case $2.00 in total).
- [ ] **Step 3:** Report to the owner, dollars masked: pass count, seconds and cents per row at each effort, rounds and endpoint calls per row, any result cut at 15,000 characters, any first call with a bad parameter. Recommend the effort and whether the 30 s stop can tighten. **Do not continue without the owner's go-ahead.**

### Task 9: Full eval, go-live, docs (after approval)

- [ ] Full run `--eval evals/questions.jsonl --max-dollars <measured per-row cost × 108 × 1.3>` at the chosen effort; save under `evals/runs/`; triage failures (fix map/descriptions, re-run only failed ids).
- [ ] Owner updates the `.env` lines named in Task 5 Step 3. Restart through the ops API; check the start-up log line shows the model, effort and limits; ask three `[DEV]` questions in Slack DM (welders owed, 6-32 X 7/8 on hand, one sales question as a sales user) and read `logs/questions.jsonl` for rounds, seconds, dollars.
- [ ] Update `.claude/CLAUDE.md` (flow, module map, settings), `.claude/skills/connectbot/SKILL.md` (how to add to the map; no planner), `.claude/PLATFORM_REVIEW.md` (strict limit, what was adopted), `PROGRESS.md`, `IMPROVEMENTS.md` (programmatic tool calling spike, 20-strict limit, open-order dollars gap). Statements true now, no changelog entries. Commit. Run `/docs-sync` if something durable turned up; update the memory `project_connectbot_platform_builds.md`.
- [ ] One fresh reviewer over the whole branch diff (`superpowers:requesting-code-review`) before calling it done.

## Verification (end to end)

1. Core: `bin/check-studhub-inventory.php --check` passes; the five curl checks in Task 1 Step 5 return the stated codes.
2. Bot offline: `pytest`, `ruff`, `mypy` clean; `catalog_drift.py` exits 0; `prompt_size.py` prints the token counts.
3. Bot measured: the ten-row report (Task 8), then the full eval run file under `evals/runs/`.
4. Live: three `[DEV]` questions in Slack answer correctly within the limits, and their `questions.jsonl` lines show `requests` with parameters and no response data.

## Rollback

`git revert` the Task 4–6 commit (and Task 7 if needed) on connectBot `main`, restore the old `.env` lines, restart through the ops API. The Core filter is additive and can stay.
