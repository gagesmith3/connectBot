# connectBot call chaining (Build 2), design

Approved 2026-11-18.

## Why
The owner wants the bot to answer complex questions by using the read-only Core API more freely.
The 2026-11-18 drift check shows every Core GET is already catalogued (46) or excluded on purpose
(27: admin, per-user, file bytes, edit/packing helpers, internal rates). So the gain comes from
**following a trail**: read one result, then fetch what it points to. Lot lead-time is the one
exclusion lifted.

## Decisions (owner)
- Approach A now: more follow-up rounds. Approach B (planner writes the whole trail up front,
  code fills it in) comes later, built for the trails the logs show are common.
- Per question: 10¢ and 30 s hard limits.
- Add `/studhub/lots/{lot}/lead-time` to the catalogue as an estimate.

## Design
- `fetch_more` can run up to `CLAUDE_MAX_FETCHES` times (default 3). The explainer names the
  ids and values from earlier results it needs next, and the Haiku planner picks the calls, as now.
  `CLAUDE_MAX_ROUNDS` default goes from 4 to 6.
- Soft limit: past 20 s or 6¢ (two-thirds of the hard limits), `fetch_more` is refused with
  "answer with what you have, or report the gap".
- Hard limit: at the start of a round, `CLAUDE_DEADLINE_SECONDS` (default 30) or
  `QUESTION_MAX_DOLLARS` (default 0.10) stops the question with the existing "too long" reply.
- Identical calls within one plan run once.
- Caching: the tool-result message appended in rounds 2 and 3 gets a `cache_control` marker
  (system + 2 = 3 breakpoints). Markers go only on newly appended messages, never on earlier ones.
- `questions.jsonl` adds `fetches` (follow-ups run) and `trail` (tool names per round), the input for B.
- Lead-time: catalogue entry `core_studhub_lot_lead_time` with a note that the figure is an
  estimate, removed from `excluded.toml`, pinned, and given eval rows.

## Approaches considered
- A, more follow-up rounds (chosen): small change, extra cost and time only on trail questions.
- B, chain planned up front: fastest, but more code, and Haiku must guess the trail before seeing data.
- C, explainer holds every tool: the 2026-11-13 design. Slow and ran to $40 of evals; ruled out.

## Left to the builder
Exact refusal wording, test layout, which real questions make the eval rows.
