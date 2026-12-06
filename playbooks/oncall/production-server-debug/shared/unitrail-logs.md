# Unitrail logs (production-server-debug)

Parent policy: main [SKILL.md](../SKILL.md) § Log analysis, § Observability.

## Tenant gate (mandatory before any Unitrail MCP call)

**Do not** call `unitrail_query_logs` until **tenant** is identified in the active session.

| Field | Required for Unitrail |
|-------|----------------------|
| **Tenant** | Yes — scopes datasource and `filename` (`<tenant>.log`) |
| **Server** | No — optional hint (e.g. `ecloud1`, `cloud7`) to narrow ECloud/Cloud pods |

**Missing tenant:**

1. **Do not** query logs via MCP.
2. Call **`AskQuestion` once** (can be the turn’s only panel) notifying the user that **tenant** is required for log fetching. Example options (`allow_multiple: true`):
   - `I will provide **tenant** in chat`
   - `Skip log fetch for now — continue without Unitrail`
3. After the user supplies tenant, restate it in the **Environment** table, then show the **Logs fetch details** panel.

Treat as **unidentified**: `MISSING`, `(not set)`, empty, `—`, `TBD`, or absent from intake.

**Server** is shown in the panel when known; if missing, display `Server: (not set)` — Unitrail can still auto-detect datasource from tenant.

---

## Trigger — when to show the intake panel

Show the **Logs fetch details** `AskQuestion` panel when **any** of:

- User selects **Check logs** (or equivalent) in a phase next-step panel.
- User asks to **fetch**, **pull**, or **check** production logs in chat.
- A workflow playbook step says to pull logs (e.g. by `thread_id`).

**Evidence-first gate exception:** The intake panel is the **only** `AskQuestion` for that turn and is **exempt** from the Executed → Output gate (no logs to show yet). After the user submits, the **next** turn must run Unitrail MCP and follow the normal Executed → Output → Analysis → Step summary → one `AskQuestion` order.

---

## Pre-flight (before every Unitrail MCP call)

1. **Read** `mcps/user-unitrail/tools/*.json` (at minimum `unitrail_query_logs.json`, `unitrail_status.json`) for current arguments.
2. **Tenant** present (gate above).
3. **Server** from incident context when available.
4. Unitrail logs in with `UNITRAIL_USERNAME` / `UNITRAIL_PASSWORD` already in the MCP env. **Never** call `mcp_auth` and **never** ask the user to sign in ([credentialed-mcp.md](credentialed-mcp.md)). On connectivity failure → **`unitrail_status`**, retry **`unitrail_query_logs` once**; if still failing, report the error and offer pasted logs — do **not** fall back to grafana-assistant skill.

**MCP server id in chat:** `user-unitrail`.

---

## “Logs fetch details” AskQuestion panel

**One panel per turn.** Use `title`: **Logs fetch details**.

**Prompt / header** — always show context from the active ticket:

```
Tenant: <tenant> | Server: <server or (not set)>
```

Pull values from the incident **Environment** table / incident header.

### Question 1 — Time range (`id`: `time_range`)

| Option | Maps to |
|--------|---------|
| Last 1h | `hours: 1` |
| Last 6h | `hours: 6` |
| Last 24h | `hours: 24` |
| Last 7d (max) | `hours: 168` |
| **Other** | User types ISO `from` / `to` or a date-time range in the Other text box → parse to `from` + `to` (ISO 8601). `hours` is ignored when both are set. |

Default if user picks nothing: **Last 1h**.

### Question 2 — Filter (`id`: `log_filter`)

| Option | Behavior |
|--------|----------|
| I'll type a search term/regex | User enters term in **Other** free-text. Literal → `search`. If it looks like regex (e.g. contains `.*`, `|`, `^`, `$`, character classes) → build full LogQL `query` with `\|~ \`regex\``. |
| Auto-pick log line from code for &lt;entity/workflow&gt; | Agent greps the confirmed code path (Controller → Handler → Service → DAO) for `log.` / `LOG.` / exception messages relevant to the incident; picks a **stable substring** for `search` or a **regex** for `query`. State chosen line + file in **Output**. |
| No filter (recent lines only) | Omit `search` / extra `query` filter; rely on tenant + time window only. |

**`allow_multiple`:** `false` for both questions (single choice each).

If the user’s chat message already contains a clear filter (e.g. sale order code, `thread_id`), pre-fill or suggest it in the Filter question’s **Other** hint when opening the panel.

---

## Arg mapping → `unitrail_query_logs`

| Panel / context | MCP argument |
|-----------------|--------------|
| Tenant | `tenant` (required) |
| Server | `server` (optional) |
| Time preset | `hours` (1 / 6 / 24 / 168) |
| Other time range | `from`, `to` (ISO strings) |
| Literal filter | `search` (appended as `\|= \`term\``) |
| Regex filter | `query` — e.g. `{filename="<tenant>.log"} \|~ \`SO-12345\``; add `pod_name` / server labels when server is known |
| Default log file | `filename`: `<tenant>.log` |
| Result size | `limit`: default **200**; increase up to **5000** only when user needs deeper history |

**Datasource:** omit `datasource` unless auto-detect fails — then retry with explicit `dedicated` | `eclouds` | `clouds` per tool description.

**Full LogQL example** (when building `query` manually):

```
{pod_name="ecloud5-uniware-api-0", filename="mosaicwellnesspvtlmt.log"} |= `TOTE38`
```

---

## Auto-pick log line (code-assisted filter)

When the user selects **Auto-pick log line from code** or describes a workflow in chat (e.g. “check logs for this sale order in cancel workflow”):

1. Use the **confirmed API/workflow** from Phase 2 and entity IDs from intake.
2. Grep/read along **Controller → Handler → Service → DAO** for log statements on that path.
3. Prefer lines that include:
   - Entity identifiers (`saleOrderCode`, `shipmentCode`, request id)
   - Method entry/exit on the failing step
   - Exception or validation failure messages from the ticket
4. Extract a **short stable token** (class name + key phrase, or a quoted format string fragment) for `search`.
5. In **Output**, show: **Chosen log line** (file:line), **filter used**, and **rationale**.

If multiple candidates exist, prefer the one closest to the reported failure point.

---

## Auth / connectivity retry

1. Call **`unitrail_query_logs`** with mapped args. The server logs in with the saved Unitrail password. Do **not** call `mcp_auth`.
2. On failure → **`unitrail_status`** → retry **`unitrail_query_logs` once**.
3. Still failing → **Executed** documents both attempts; **Output** shows error text; **Analysis** suggests pasted logs. Do not claim logs were fetched and do not ask the user to authenticate.

---

## Output structuring (after fetch)

Present results for debugging in the parent skill’s **Output** section **in the assistant message**. The Unitrail tool payload is not the user answer — copy the query summary and the chronological table (or error excerpt) into chat before `AskQuestion`.

### 1. Query summary

One line: tenant, server, time window, filter (`search` / `query`), line count returned vs `limit`.

### 2. Chronological table

| Time | Level | Thread | Logger | Message |
|------|-------|--------|--------|---------|

Sort ascending by time. Truncate long messages; link full text only for error lines.

### 3. Grouping (when useful)

- By **request / correlation id** or **thread_id**
- By **entity id** (sale order, shipment, SKU) extracted from messages
- **Exception blocks**: cause chain, first failure line highlighted

### 4. IDs for follow-on work

Extract business IDs into a small table for SQL / code trace next steps.

### 5. Volume

- Quote **minimal** lines in chat; summarize bulk (count by logger, error vs info).
- If `limit` hit, note truncation and offer narrower filter or shorter window.

---

## Workflow-specific hints

- **`thread_id` from SQL** (e.g. inventory snapshot): use as `search` or in `query` with the same time window as the DB row.
- **API path failures:** combine tenant log file + path fragment or controller class name from code trace.
- **Stuck state-machine:** search for state transition log lines from the confirmed service method.

---

## When not to use Unitrail

- No tenant identified and user declines to provide one.
- User only pasted logs already — analyze those first; offer Unitrail only if more history is needed.
- Purely local/dev environment with no Loki datasource for the tenant.
