# Workflow: b2b-cancellation

**Parent:** [production-server-debug](../../SKILL.md) | **Class:** `stuck-state-machine` | **SQL:** [state-machine-queries.sql](state-machine-queries.sql)

**Doc:** [docs/cancel-b2b-sale-order.md](../../../../../docs/cancel-b2b-sale-order.md) (flow + error codes). SOI **limit** issues → [sale-order-item-creation-limits-b2b-b2c.md](../../../../../UniwareServices/docs/sale-order-item-creation-limits-b2b-b2c.md) — not this playbook.

## When this applies

B2B cancel API/job fails, partial cancel, `INVALID_REQUEST` / cancellable qty 0, or cancel blocked mid-fulfillment.

## Prerequisites from intake

- `sale_order_code` (required); `sale_order_item_code`(s) if partial
- Cancel request payload or error text (`cancelQtyByState`, quantity)
- Tenant + server ([mysql-scoping.md](../../shared/mysql-scoping.md))

## Steps

### Step A — Collect request context

Note API: `POST /data/oms/b2b/sale-order/cancel`. Entry: `SaleOrderServiceImpl#cancelSaleOrderB2B`.

### Step summary

- **Result:** codes + error message captured
- **Analysis:** full vs partial vs cancel-all path
- **Next suggested action:** run state snapshot SQL

### Step B — State snapshot

Run [state-machine-queries.sql](state-machine-queries.sql) blocks 1–3. Present entity → status table.

### Step summary

- **Result:** SO / SOI / SP / ITIA statuses
- **Analysis:** which filter blocks cancel (SP PACKED, non-cancellable SOI, ITIA qty mismatch)
- **Next suggested action:** map to doc § Cancellable-qty resolution

### Step C — State diagram (reply format)

| Entity | Code | Status | Blocks because |
|--------|------|--------|----------------|
| SO | ... | ... | reconciliation flags |
| SOI | ... | ... | SP status / `isCancellableForB2BOrder` |
| SP | ... | ... | PACKED / READY_TO_SHIP |
| ITIA | ... | ... | stage vs requested `cancelQtyByState` |

Priority order for consumption: least-progressed SOI first (see doc § Cancellable-qty resolution).

### Step summary

- **Result:** blocking row identified
- **Analysis:** proven vs config (source disallow cancel)
- **Next suggested action:** code trace OR inventory playbook if alloc-related

### Step D — Code pointers (after DB clear)

Grep/read:

- `SaleOrderServiceImpl.cancelSaleOrderB2B`, `cancelSaleOrderItemB2B`
- `splitSaleOrderItem`, `cancelAndUpdateAllItiasForSoi`, `splitItemTypeInventoryAllocations`
- `UniwareServicesEndPoint.cancelSaleOrderB2B` / SOAP `CancelSaleOrderRequestB2B`
- `CancelSaleOrderB2BImportJobHandler` (bulk import path)

**Re-route:** If block is inventory/alloc, activate `inventory-mismatch` playbook next (sequential activation).

## Common root causes

SP in non-cancellable status; child SOI code in request; ITIA sum ≠ SOI qty (silent failure); source `saleOrderCancellationAllowed` false; already-cancelled SOI re-request.

## Evidence to attach for Jira

State table, SQL output, cancel payload, log lines from `cancelSaleOrderB2B`.

## Out of scope

`forceCancel` execution; channel script side effects; empty `soiCancellationData` cancel-all (documented NPE-prone in doc).
