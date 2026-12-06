# Workflow: inventory-mismatch

**Parent:** [production-server-debug](../../SKILL.md) | **Class:** `data-inconsistency` | **SQL:** [queries.sql](queries.sql)

**Reference:** `itemSanityProcedure` in latest `build_*.sql` at repo root (`Glob build_*.sql` → highest N). **Never Read** that file into context (~1 MB); use [queries.sql](queries.sql) probes only.

## When this applies

Available qty / blocked qty / NOT_FOUND counts disagree with physical items or open SOIs; sanity or `inventory_shelf_mismatch` style symptoms.

## Prerequisites from intake

- `facility_id` (or facility code → resolve)
- `item_type_id` or `sku`
- Tenant + server confirmed ([mysql-scoping.md](../../shared/mysql-scoping.md))

## Steps (Phase 3)

### Step A — Confirm scope

Resolve SKU → `item_type_id` if needed. Confirm facility and single-SKU focus before broad scans.

### Step summary

- **Result:** IDs confirmed
- **Analysis:** investigation scoped
- **Next suggested action:** run ITI snapshot query (block 2 in queries.sql)

### Step B — Run SQL chain

Execute [queries.sql](queries.sql) blocks **2–7** in order with `@FACILITY_ID`, `@ITEM_TYPE_ID`. Share markdown tables per parent evidence-first rules.

### Step summary

- **Result:** per-shelf current vs expected components
- **Analysis:** which column diverges first
- **Next suggested action:** compute diff table (Step C)

### Step C — Compute diff (per shelf / ageing)

For each `(item_type_id, facility_id, shelf_id, ageing_start_date)` row, build:

| Field | Formula |
|-------|---------|
| `expected_blocked` | `expected_alloc + good_blocked + picked_blocked` (use 0 for picked_blocked if not queried) |
| `expected_good_net` | `expected_good - good_blocked` (when `expected_good - good_blocked > 0`) |
| `diff_qty` | `new_quantity - current_good` where `new_quantity ≈ expected_good - good_blocked + picked_nf - new_quantity_not_found + not_found_item_codes` (sanity-aligned; document assumptions in Analysis) |
| `blocked_mismatch` | `expected_blocked != current_blocked` |

Mismatch if: `(expected_good_net > 0 AND expected_good_net != current_good)` OR `(expected_good_net <= 0 AND current_good != 0)` OR blocked / NF components diverge.

### Step summary

- **Result:** diff table with worst shelf
- **Analysis:** data fix vs code bug vs operational unblock
- **Next suggested action:** confirm datetime window for snapshot audit (Step D)

### Step D — Snapshot transaction audit

**When:** Step C shows a mismatch **or** user suspects a recent inventory mutation for this SKU×facility.

**Chain:** `facility_id` + `item_type_id` → `item_type_inventory_snapshot` (itis) → `snapshot_transaction` via `itis_id`. Rows capture `thread_id` (Loki) and `activity` (from SQL triggers on itis updates; build_24+).

#### D1 — Propose datetime window (no SQL yet)

Derive a default window from intake (log timestamps, Kapture narrative, “since …”). State explicitly with timezone, e.g. `2026-05-19 14:00 → 2026-05-20 10:00 IST (from log line …)`.

#### D2 — AskQuestion: confirm window (mandatory before SQL)

Use **single-select `AskQuestion`** before any snapshot SQL (pre-evidence confirmation is allowed here):

| Option | Action |
|--------|--------|
| Confirm proposed window | Use stated start/end as-is |
| Widen ±24h | Expand both bounds by 24 hours |
| Narrow to incident moment | Tighten around one log timestamp |
| I will paste a custom range | Ask user for `start_datetime` / `end_datetime` + timezone in next message |

**Do not** run blocks 8–9 until the window is confirmed.

#### D3 — Resolve itis + query snapshot_transaction

1. Run [queries.sql](queries.sql) block **8** → `@ITIS_ID`.
2. Run block **9** with confirmed `@START_DT`, `@END_DT`.
3. Present table: `itis_updated`, `activity`, `thread_id`, `old_inventory` → `inventory`, `old_inventory_blocked` → `inventory_blocked`, `shelf_id` (if present).
4. Highlight rows where `old_*` differs from new values.

On schema drift or zero rows, follow comments in block 9 ([mysql-scoping.md](../../shared/mysql-scoping.md)).

#### D4 — Log follow-up (optional)

For distinct `thread_id` values, offer **Check logs** via parent § Unitrail MCP + [shared/unitrail-logs.md](../../shared/unitrail-logs.md) — use `thread_id` as the filter in the **Logs fetch details** panel, same time window as the SQL row.

### Step summary

- **Result:** N snapshot rows; M distinct `thread_id`s; top `activity` values
- **Analysis:** which mutation likely caused the diff (putaway trigger, allocation, etc.)
- **Next suggested action:** Unitrail log pull for top `thread_id` OR Step E branch checklist

### Step E — Branch checklist

| Finding | Likely cause | Unblock hint (Phase 4) |
|---------|--------------|------------------------|
| `expected_alloc` high, SP stuck | Open SP / picklist | Reassess SP; picklist putback |
| `good_blocked` high | Cancelled SOI still blocking | SOI/ITIA state trace |
| `not_found_item_codes` | Physical NOT_FOUND items | Putaway / reconciliation |
| ITIA vs SOI qty | Allocation bug | Trace allocation service |
| Snapshot shows inventory jump | Trigger-driven itis update | Trace `activity` + logs via `thread_id` |

## Common root causes

Double allocation; cancel without release; picklist putback pending; shelf NULL on NOT_FOUND items; async inventory release lag; trigger-driven snapshot drift; unacknowledged itis updates.

## Evidence to attach for Jira

Diff table, queries 2–7 outputs, facility + SKU + item_type_id; snapshot_transaction table (confirmed datetime window, `thread_id`s, `activity`).

## Out of scope

Running `itemSanityProcedure` updates (`RUN_UPDATES=true`); DML without approval.
