# Workflow: _generic

**Parent:** [production-server-debug](../../SKILL.md) — default when no specialized playbook scores high enough.

## When this applies

Any on-call ticket without a confident specialized match. Pair with the parent's **failure-class** (Phase 2) and [shared/domain-map.md](../../shared/domain-map.md).

## Prerequisites from intake

- Tenant + server confirmed; entity IDs; symptom; expected vs actual; time window

## Steps

### Step 1 — Classify and pick layer

Map symptom → failure-class (`data-inconsistency`, `stuck-state-machine`, `performance/timeout`, `integration/3rd-party`, `auth/permission`, `async-job-not-running`, `config/deploy`, `financial/GST`). Name the **first layer** to test: request → validation → service → persistence → async (ActiveMQ) → cache (Hazelcast) → external.

### Step summary

- **Result:** failure-class + first hypothesis layer
- **Analysis:** why this layer is most likely
- **Next suggested action:** one targeted check on that layer

### Step 2 — Evidence on the layer

- **API/sync:** grep controller path → trace Handler → Service → DAO; align one log slice.
- **DB:** one scoped `SELECT` (see [shared/mysql-scoping.md](../../shared/mysql-scoping.md)).
- **Logs:** Unitrail MCP when user has not pasted logs — **Check logs** → [shared/unitrail-logs.md](../../shared/unitrail-logs.md) intake panel → `unitrail_query_logs` on `user-unitrail`.
- **Async:** consumer health, queue depth, last job run (see parent § Observability).
- **Cache:** suspect stale Hazelcast map only after DB/logs contradict app view.

### Step summary

- **Result:** what the check showed
- **Analysis:** confirm or eliminate layer
- **Next suggested action:** adjacent layer or deeper on same layer

### Step 3 — Narrow or re-route

If evidence points to another domain (e.g. cancel blocked by inventory), tell the user and **re-route** to a specialized playbook from [manifest.yaml](../manifest.yaml) — one `Read` at a time.

### Step summary

- **Result:** updated hypothesis
- **Analysis:** proven vs likely
- **Next suggested action:** specialized playbook step or Phase 4

## Compute / interpretation

Use parent ordering: `Executed` → `Output` → `Analysis` → `Step summary` → **one** `AskQuestion` (never two panels per turn).

## Common root causes

Mis-scoped tenant; wrong facility; stale cache; job not consumed; validation/config flag; partial DB commit.

## Evidence to attach for Jira

Confirmed API, minimal logs, one representative query + rows, failure-class.

## Out of scope

Full playbook SQL; DML without approval.
