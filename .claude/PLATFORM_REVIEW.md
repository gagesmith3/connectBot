# Claude Platform / Console review for connectBot (2026-11-18)

What the Claude Platform and Console offer, checked against how connectBot works
(Haiku plans → code fetches → Haiku or Sonnet explains → code renders). Read from
the live docs on 2026-11-18. Measured baseline over 30 logged questions: Haiku
explains 12 at 0.1¢ / 3.4 s each, Sonnet 18 at 2.3¢ avg (7¢ max) / 6.9 s. The costly
ones come from long unfiltered API lists, not the choice of model.

## Use

| Feature | Why it fits | Status |
|---|---|---|
| Slack `table` block | Real table, numbers right-aligned, 100 rows × 20 cols, 10,000 chars across all tables in one message. [docs](https://docs.slack.dev/reference/block-kit/blocks/table-block) | Build 1 |
| Tighter answer spec | `body` had no length rule; the cause of wordy answers. | Build 1 |
| Effort sweep | Docs suggest `low` for high-volume Haiku work. Sonnet 5.5 `thinking: {"type": "between_tools"}` skips up-front thinking (only at effort ≤ high). Measure on the eval set. [effort](https://platform.claude.com/docs/en/build-with-claude/effort.md), [thinking](https://platform.claude.com/docs/en/build-with-claude/thinking.md) | IMPROVEMENTS |
| Message Batches | 50% off input and output; cache discounts stack; most finish within an hour. For scheduled rundowns or alerts, not live questions. Batches reject `fallbacks`, `stream`. [batches](https://platform.claude.com/docs/en/build-with-claude/batch-processing.md) | IMPROVEMENTS |
| 1-hour cache TTL | `cache_control: {"type": "ephemeral", "ttl": "1h"}`; write costs 2× base (5-minute is 1.25×). Pays only when the same prompt recurs after gaps over 5 minutes, i.e. scheduled jobs. [caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching.md) | with batches |
| Haiku refusal retry | Haiku 5.5 has no server-side fallback; a refusal is `stop_reason: "refusal"` with HTTP 200. [refusals](https://platform.claude.com/docs/en/build-with-claude/refusals-and-fallback.md) | IMPROVEMENTS |
| Spend-limit handling | A workspace spend limit returns **HTTP 400** `invalid_request_error`, not 429. The bot should say "AI budget reached". [rate limits](https://platform.claude.com/docs/en/api/rate-limits.md) | IMPROVEMENTS |

## Skip

- **Advisor tool:** Haiku can consult Sonnet mid-answer, but each consult re-reads the whole conversation at Sonnet's rate. That costs more than calling Sonnet directly.
- **Fast mode, Priority Tier:** not offered on Haiku 5.5 or Sonnet 5.5.
- **Message threads, per-message effort:** these help long multi-turn conversations, and every bot call is single-shot.
- **Citations / search-result blocks:** cost more input tokens. The grounding check already ties figures to evidence.
- **Usage & Cost API:** needs an Admin key (`sk-ant-admin01-`, full org access). The Console Usage and Cost pages show the same data without a key. Keep admin keys away from the bot.
- **Token counting per request:** free, but adds a round trip. Use it offline to size prompt changes, as now.
- **Files API, Agent Skills, code execution, Managed Agents:** ruled out on 2026-11-13. They are slower and costlier for a seconds-fast Q&A bot.

## Facts worth keeping

- The minimum cacheable prefix is 512 tokens on Haiku 5.5 and Sonnet 5.5. Shorter prefixes are silently not cached.
- Changing `thinking`, `output_config` (including `format`) or the set of beta headers breaks the cache. Keep each model's request shape byte-stable.
- Haiku 5.5 accepts `thinking: disabled` at effort `high` or below. The planner config is valid.
- Default effort is `medium` on Haiku 5.5 and `high` on Sonnet 5.5. The bot sets `low` explicitly.
- Base rate limits are 4,000 RPM / 2M ITPM on the Start tier (cache reads don't count toward ITPM). A sudden spike can hit a 429 `ramp_limit_exceeded`, so spread scheduled jobs out.
- Slack allows 50 blocks per message, and a `markdown` block allows 12,000 characters per payload.
- Not confirmed from the live docs: Console request logs, Workbench, and the Evaluate tab. The bot's own eval set stays the gate.
