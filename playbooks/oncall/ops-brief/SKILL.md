---
name: ops-brief
description: >-
  Ops brief: list pending Kapture tickets in a queue folder (WMS, OMS, or custom
  folder pattern). Use when the user invokes /ops-brief, ops-brief, opsBrief,
  or ops brief followed by a folder name.
disable-model-invocation: true
---

# `/ops-brief` — Kapture queue pending ticket brief

Read-only ops snapshot of pending tickets in a Kapture queue. After the brief, opens a **multi-select ticket picker**; each selected ticket launches an **isolated background debug session** via `/debugOncall` → production-server-debug.

**Invocation examples:**

```
/ops-brief WMS
ops-brief OMS
ops-brief Tech - WMS
```

Parse folder token per [ops-brief.md](ops-brief.md). If absent, one `AskQuestion` for it.

---

## Workflow (single turn)

### Step 1 — Read brief rules

`Read` [ops-brief.md](ops-brief.md) for folder aliases, regex fallback, priority mapping, status labels, pagination, and output format.

Also read [ops-brief-ui.md](ops-brief-ui.md) for dual output (chat table + Cursor Canvas picker).

### Step 2 — Resolve folder token

From user message, extract token after `ops-brief`, `/ops-brief`, or `opsBrief`:

| Token (case-insensitive) | Resolved queue |
|--------------------------|----------------|
| `WMS` | `Tech - WMS` |
| `OMS` | `Tech - OMS` |
| Exact queue name | Use as-is (e.g. `Tech - WMS`) |
| Other | `kapture_list_queues` → regex filter → single best match; if ambiguous, `AskQuestion` once |

### Step 3 — Kapture MCP

**Before `CallMcpTool`:** read schemas in `mcps/user-kapture/tools/*.json` (at minimum `kapture_status.json`, `kapture_list_queue_tickets.json`, `kapture_get_ticket.json`).

1. Call **`kapture_status`**. Kapture logs in with `KAPTURE_USERNAME` / `KAPTURE_PASSWORD` already in the MCP env. **Never** call `mcp_auth` and **never** ask the user to authenticate ([credentialed-mcp.md](../production-server-debug/shared/credentialed-mcp.md)). On failure, retry once, then stop with the error.
2. Call **`kapture_list_queue_tickets`** with:
   - `queue` = resolved name (e.g. `Tech - WMS`)
   - `status` = `"P"` (pending)
   - `page_size` = `200`, `page_no` = `0`
3. Paginate (`page_no++`) until empty or **200 ticket cap** reached.
4. For each ticket, call **`kapture_get_ticket`** to enrich **priority** (list API does not return it). On per-ticket failure, show priority as `—` and continue.
5. Sort by priority (HIGH → MEDIUM → LOW) per `ops-brief.md`.

**Step 3b — MCP failure fallback**

Tell the user:

- Kapture MCP fetch failed (include error).
- Verify `user-kapture` MCP is configured with valid credentials.
- Do not render an empty table as success.

### Step 4 — Render chat output (mandatory)

User-facing reply order:

1. One-line opener (e.g. "Ops brief for **Tech - OMS** (Pending) — fetched N tickets.")
2. `## Executed` — MCP calls (list + per-ticket detail count)
3. `## Output` — table per [ops-brief.md § Output format](ops-brief.md#output-format)
4. `## Analysis` — priority breakdown, notable patterns
5. `### Step summary` — Result / Next: open picker UI beside chat

**Strict gate:** sections 1–5 must be complete before Step 5–6.

### Step 5 — Persist + Cursor UI (mandatory when N ≥ 1)

Follow [ops-brief-ui.md](ops-brief-ui.md):

1. **Write** [`.ops-brief-latest.json`](.ops-brief-latest.json) with the same enriched ticket list as the chat table.
2. **Write** `canvases/ops-brief-picker.canvas.tsx` in the workspace (copy [ops-brief-canvas.template.tsx](ops-brief-canvas.template.tsx), embed `BRIEF` from the JSON).
3. **Link in chat** the canvas path so user opens it beside chat.
4. Note: *HTML picker* optional at `http://127.0.0.1:8766/?folder=<token>` via `python3 ops_brief_picker.py --serve` (reads same `.ops-brief-latest.json`).

Do **not** skip the chat table or the canvas when tickets exist.

### Step 6 — Ticket selection → launch

User selects tickets in the **Canvas** (or HTML picker), copies:

```
ops-brief launch OMS UC1027261 UC1027176
```

into chat. On that message, parse ids and launch parallel `Task` subagents per [ops-brief-launch.md](ops-brief-launch.md).

**AskQuestion** multi-select is fallback only (Canvas/HTML unavailable, ≤ 8 tickets).

### Step 7 — What ops-brief chat does not do after launch

- Deep debug, MySQL, Jira (those run in each ticket's isolated session)
- Re-fetch Kapture unless user asks to refresh brief

---

## MCP reference

| Tool | When |
|------|------|
| `kapture_status` | Auth preflight |
| `kapture_list_queues` | Resolve custom folder tokens via regex |
| `kapture_list_queue_tickets` | Pending ticket list (title, status, ticketId) |
| `kapture_get_ticket` | Per-ticket priority enrichment |

Server: `user-kapture`.

---

## What this skill does not do

- Run deep debug in the ops-brief chat after tickets are launched (each ticket gets its own session)
- Fetch ticket notes in the brief step (subagents call `kapture_get_notes` via debug-oncall)
- Include resolved/closed tickets (pending only, status `P`)
- Aggregate secondary WMS/OMS folders (e.g. WMS Outbound) — primary queues only for `WMS`/`OMS` aliases
