# Build 3: Core live endpoints for connectBot (design)

Date: 2026-11-19. Status: awaiting owner approval.

## Why
The bot reports gaps on stock and shortage questions ("how much 302 do we have?", "which open
orders can't we fill?", "which parts are below minimum?") because Core only returns long
unfiltered lists, and the bot must not do the math itself. Core already loads the data; these
endpoints return the answer ready-made. Live state belongs in Core (e:\laragon\www,
connectCoreAPI); history stays in connectFastAPI /v2 (Build 4).

## Goals / non-goals
- Goals: four read-only GETs in Core, then bot catalogue entries, pins, money classification, evals.
- Non-goals: allocating stock across orders, counting lots as supply, stud weights, the lots
  `status` 422 fix (later), Connect pages or alerts, other consumers (bot only for now).
- Anti-goal: any cost field (unitCost etc.) reaching the bot.

## Approaches considered
- Purpose-built summary endpoints in Core (picked): the math lives where the data rules live.
- Generic `groupBy` on existing list endpoints: Core has no query builder by design; rejected.
- Let the bot total the lists: violates "the bot never does the arithmetic"; rejected.

## Endpoints (owner decisions)

### 1. `GET /livewire/stock` — wire stock in lbs
- Non-empty spools only. Groups: material → diameter → location → owner; spools and lbs per group,
  biggest first.
- Totals split by owner: IWT (ours) vs CONSIGNMENT. "How much do we have" means ours.
- "302" said plainly means raw wire (302-SS spools).
- Blank / junk material codes go in an "Unknown" group, counted and flagged.
- Filters: `material`, `owner`.

### 2. `GET /studhub/inventory/summary` — stud stock in pieces
- Sage on-hand pieces from the rows `InventoryController` already stitches.
- Grouping by material code, size, type, flange, length (size + length = both); filters on the same
  fields; sizes trimmed of stray spaces.
- Negative on-hand counts as 0; each group shows how many parts were negative.
- Each group shows parts in stock and parts at zero separately.
- Typical answer: total pieces plus a breakdown by the next useful grouping (e.g. type), biggest first.

### 3. `GET /orders/shortfall` — open lines we can't fill
- Open demand = exactly what the Orders board treats as open (`SageOrderRepository::open`), its
  remaining quantity. No new rule.
- Short = the existing per-line CanShip rule (each line against total on hand).
- A short line stays short; open lots for the part are shown beside it (lot, qty, step) via
  `LotRepository::activeForParts()`, or "no request open". Lots are never counted as stock.
  The bot can chain to `core_studhub_lot_lead_time` for "when".

### 4. `GET /equipment/parts/low` — parts at or below minimum
- From `PartMasterRepository::stockByVendor()`: on hand, minimum, on order, still-need after on-order.
- Only parts with a minimum above 0. All at/below minimum are shown, on-order marked.
- No cost field, ever (unitCost dropped in the repository's column map, not just hidden by the bot).

## Constraints
- Core conventions: URL names the concept, only the repository knows tables, hand-written SQL,
  `Validator` for parameters, `rejectUnknownQuery`, problem+json errors, `bin/check-*.php` checks.
- Each route uses a read permission the connectbot key already has (no key re-issue).
- Read-only (connect_ro).

## Bot side
- Catalogue entries in `core.toml` with allowed values as `enum` (the planner never sees parameter
  descriptions), `not_for` pointing at the old list endpoints, pins via `catalog_drift.py --update`
  (backup pins first), money classification (quantities only), content tests, eval rows for the
  questions that failed before.

## Left to the builder
Response field names, row caps, and exact route placement inside Core's controllers.
