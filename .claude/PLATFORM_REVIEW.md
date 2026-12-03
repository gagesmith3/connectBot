# Claude Platform / Console review for connectBot

What the Claude Platform and Console offer, checked against how connectBot works
(one Sonnet 5.5 tool loop: map + real tools, code fetches and gates, code renders).
Read from the live docs on 2026-11-18 and 2026-12-03. Measured 2026-12-03 at effort
`low`: 2 rounds, 3 to 5 s, 1.3 to 2.5 cents per question warm; about 8 cents cold.

## Use

| Feature | Why it fits | Status |
|---|---|---|
| Slack `table` block | Real table, numbers right-aligned, 100 rows × 20 cols, 10,000 chars across all tables in one message. [docs](https://docs.slack.dev/reference/block-kit/blocks/table-block) | Build 1 |
| Tighter answer spec | `body` had no length rule; the cause of wordy answers. | Build 1 |
| Real tools + a written map | The model reads parameter descriptions and the results, and chains calls itself. | Live in the loop |
| Spend-limit handling | A workspace limit is HTTP 400 "API usage limits"; a tier cap is 429 with `enforced_spend_limit_reached`. Both give the "AI budget" reply. | Live in the loop |
| Programmatic tool calling | Claude scripts the endpoint calls and the maths in the code execution container; the calls still run through the bot. Stable on Sonnet 5.5. [docs](https://platform.claude.com/docs/en/agents-and-tools/tool-use/programmatic-tool-calling.md) | Next plan (IMPROVEMENTS #3) |
| Message Batches | 50% off input and output; cache discounts stack; most finish within an hour. For scheduled rundowns or alerts, not live questions. Batches reject `fallbacks`, `stream`. [batches](https://platform.claude.com/docs/en/build-with-claude/batch-processing.md) | IMPROVEMENTS |
| 1-hour cache TTL | `cache_control: {"type": "ephemeral", "ttl": "1h"}`; write costs 2× base (5-minute is 1.25×). Pays only when the same prompt recurs after gaps over 5 minutes, i.e. scheduled jobs. [caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching.md) | with batches |

## Skip

- **Advisor tool:** each consult re-reads the whole conversation at the advisor's rate; not worth it for short questions.
- **Fast mode, Priority Tier:** not offered on Sonnet 5.5.
- **Message threads, per-message effort:** these help long multi-turn conversations; a bot question is 2 to 5 rounds.
- **Citations / search-result blocks:** cost more input tokens. The grounding check already ties figures to evidence.
- **Usage & Cost API:** needs an Admin key (`sk-ant-admin01-`, full org access). The Console Usage and Cost pages show the same data without a key. Keep admin keys away from the bot.
- **Token counting per request:** free, but adds a round trip. Use it offline to size prompt changes, as now.
- **Files API, Agent Skills, Managed Agents:** ruled out on 2026-11-13 as slower and costlier for a seconds-fast Q&A bot. Code execution is back in scope for analysis questions only (see Use).
- **`strict: true` on tools:** at most 20 strict tools and 24 optional parameters per request; the bot offers 70 to 80 tools, so `Agent._validate` is the guard.

## Facts worth keeping

- The minimum cacheable prefix is 512 tokens on Sonnet 5.5. Shorter prefixes are silently not cached.
- Changing `thinking`, `output_config` (including `format`) or the set of beta headers breaks the cache. Keep the request shape byte-stable; changing the tool list or effort re-writes the whole 23,500 to 26,700 token prefix.
- Sonnet 5.5 rejects forced `tool_choice` and `thinking: disabled`; the loop uses adaptive thinking and `tool_choice` auto.
- Default effort is `high` on Sonnet 5.5. The bot sets `low` explicitly; `medium` gave the same answers on ten measured rows.
- Base rate limits are 4,000 RPM / 2M ITPM on the Start tier (cache reads don't count toward ITPM). A sudden spike can hit a 429 `ramp_limit_exceeded`, so spread scheduled jobs out.
- Slack allows 50 blocks per message, and a `markdown` block allows 12,000 characters per payload.
- Not confirmed from the live docs: Console request logs, Workbench, and the Evaluate tab. The bot's own eval set stays the gate.
