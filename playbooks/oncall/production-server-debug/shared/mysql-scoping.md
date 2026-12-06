# MySQL scoping (production-server-debug)

Parent policy: main [SKILL.md](../SKILL.md) § MySQL MCP (read-only).

## Tenant + server gate (mandatory before any MySQL MCP call)

**Do not** call `connect_mysql`, `execute_query`, or any other MySQL MCP tool until **both** are identified in the active session:

| Field | Required for MySQL |
|-------|-------------------|
| **Tenant** | Yes — scopes predicates and validates you are on the right client DB |
| **Server** | Yes — resolves `serverName` / catalog for `connect_mysql` |

**Missing tenant and/or server:**

1. **Do not** run SQL or connect via MCP.
2. Call **`AskQuestion` once** (can be the turn’s only panel) notifying the user which field(s) are missing and that they are **required for MySQL querying**. Example options (adapt to what is missing; `allow_multiple: true`):
   - `I will provide **tenant** in chat`
   - `I will provide **server** (catalog / environment name) in chat`
   - `Skip MySQL for now — continue without DB`
3. After the user supplies values, restate tenant + server in the **Environment** table, then proceed.

Treat as **unidentified**: `MISSING`, `(not set)`, empty, `—`, `TBD`, or absent from intake.

## Tenant ↔ catalog gate (after both are known)

Before **any** SQL:

1. Restate **tenant** and **serverName** from intake; ask user to confirm they match when scope is ambiguous.
2. After `connect_mysql`, verify connected catalog matches stated server (from MCP/catalog metadata).
3. If mismatch, **stop** — do not query until reconciled.

## Read-only replica — query type gate (mandatory)

MySQL MCP connects to a **read-only replica**. **Never** execute DDL or DML via MCP — even if the user asks, approves, or says it is urgent.

### Allowed (may execute via MCP)

- `SELECT` …
- `EXPLAIN SELECT` …
- `WITH` … `SELECT` … (CTE that ends in read-only `SELECT`)

### Not allowed (block execution)

**DDL:** `CREATE`, `ALTER`, `DROP`, `TRUNCATE`, `RENAME`, etc.

**DML:** `INSERT`, `UPDATE`, `DELETE`, `REPLACE`, `MERGE`, `CALL` / `EXECUTE` (procedures that may write), etc.

**Other non-SELECT:** e.g. `SHOW`, `DESCRIBE`, `SET`, `GRANT` — treat as not allowed via MCP unless the user only needs a `SELECT` alternative; share manually if needed.

### When user requests or approves DDL/DML

1. **Do not** call `execute_query` (or any MySQL MCP write path).
2. Reply with a clear block:

   **Not allowed** — this session uses a **read-only replica**; DDL/DML cannot be executed here.

3. **Share the full query** (formatted) for the user’s **review and manual execution** on an approved write-capable connection.
4. Optionally note **implications** (backup, tenant scope, idempotency) — do not imply the query was run.

Classify intent from natural language too (“run this update”, “delete these rows”, “alter table”) — same block applies.

## Query discipline (SELECT only)

- Filter by tenant keys and business IDs from intake; always `LIMIT` on probes.
- Prefer narrow columns; avoid `SELECT *` on wide tables.

## Share results in chat (mandatory)

After `execute_query`, copy into the parent skill `## Output` in the **assistant message**: the SQL (or a one-line summary) and the markdown table the tool returned. The user does not see MCP tool chrome as the answer. Do not call `AskQuestion` until that table is in the message.

## PII minimization

Do **not** dump into chat, Jira drafts, or SeaTable:

- Customer name, phone, email, full address
- Payment / bank details

If a query might return PII, select IDs and status columns only. Mask or omit if accidentally returned.

## Schema drift tolerance

Client DBs differ by build/version. If a column is missing:

1. Note `column-not-found` and the build context if known.
2. Fall back to a smaller column set or an alternate table documented in the workflow.
3. Never assume every column from the latest `build_*.sql` exists in prod (resolve latest build via `Glob build_*.sql` at repo root — **pattern reference only, never Read the file into context**).

## SSH tunnel

The bastion password is already in `config/ssh-tunnel.json`. Call `connect_mysql` with `serverName` only — do **not** pass `ssh` or `ssh.password`, and do **not** call `mcp_auth` or ask the user for a password ([credentialed-mcp.md](credentialed-mcp.md)). On tunnel failure, follow parent § SSH tunnel missing — retry.
