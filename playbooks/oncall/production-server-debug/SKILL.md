---
name: production-server-debug
description: >-
  On-call production debugging for real client production issues: intake (tenant,
  server, narrative), identify and confirm API/workflow before deep dive (including
  similar Uniware Jira Bugs in the last ~2–3 months),
  read-only MySQL via MCP with shared results for user validation, then RCA plus client
  unblocking (including optional DB update references and implications), workaround,
  and a Jira Bug draft (project Uniware / UN; WMS/OMS label from Kapture queue; Kapture, logs, queries +
  output in description; per-field human approval before createJiraIssue). After
  a Kapture ticket is analyzed completely, collect **quality of analysis** feedback
  (Satisfied or Improvement Needed + comments) and append to the SeaTable **Kapture -
  AI** table using [kapture_feedback_seatable.py](kapture_feedback_seatable.py) (shared
  SeaTable login via env `SEATABLE_USERNAME` / `SEATABLE_PASSWORD`; workspace/dtable via env). Workflow playbooks under `workflows/` load on-demand via [manifest.yaml](workflows/manifest.yaml). Keep
  debugging phases 2–4 in chat with explicit continue/deeper choices; primary intake
  via /debugOncall (see skills/debug-oncall); on-call-workflow.html as optional
  fallback for Phase 1 and Phase 5 feedback. Concise,
  data-driven outputs by default. Use for debug on-call, on-call debug, prod on-call, production incidents,
  tenant DB checks, log-driven RCA; halt if the user introduces conflicting context
  mid-session.
---

# Production server debugging (code + logs + flow + MySQL MCP)

## Invocation

**Primary intake:** `/debugOncall <ticketId>` (e.g. `/debugOncall UC958633`) — loads [skills/debug-oncall/SKILL.md](../debug-oncall/SKILL.md), fetches Kapture via MCP, and runs Phase 1 in this chat without manual copy/paste.

**Ops brief (read-only snapshot + debug launch):** `/ops-brief <folder>` (e.g. `/ops-brief WMS`, `/ops-brief OMS`) — loads [ops-brief/SKILL.md](../ops-brief/SKILL.md), lists pending tickets, then opens a **multi-select picker**; each selected ticket launches an isolated `/debugOncall` session (see [ops-brief-launch.md](../ops-brief/ops-brief-launch.md)).

The user can also **force** this workflow by saying **debug on-call**, **on-call debug**, **prod on-call**, **production on-call**, or similar. Apply when those phrases appear (with or without pre-fetched Kapture context).

**Password login, no auth prompt:** `user-kapture`, `user-mysql-agent`, and `user-unitrail` already log in with saved passwords. **Never** call `mcp_auth` on them and **never** ask the user to authenticate, even if status is `needsAuth` or `error`. Details: [shared/credentialed-mcp.md](shared/credentialed-mcp.md).

**Companion UI (optional fallback):** Structured intake + final feedback when MCP or attachments fail — open locally: [on-call-workflow.html](on-call-workflow.html) (double-click or serve the folder; works offline except optional web fonts).

**HTML workflow:**
- **Only Phase 1 and Phase 5 are visible in HTML.**
- Phase 1 is a **fallback** to generate the first debug prompt and paste it into Cursor chat when `/debugOncall` is not used.
- Phases 2–4 run **entirely inside chat** (no phase-wise copy/paste back into HTML, no phase JSON handoff).
- Phase 5 remains the end-of-debugging feedback capture for SeaTable.

For every in-chat phase loop (1–4), keep this interaction pattern:
1. Start with **one line**: what this phase is doing now.
2. Do the analysis / evidence gathering (tools if needed).
3. Write **Executed → Output → Analysis → Step summary** in chat (substantive, not placeholders).
4. End with **one** `AskQuestion` multi-select for next steps.

**Tool results are not the user answer.** MCP/SQL/log/Jira payloads appear only in the agent tool chrome. The human reads **only** the assistant message. Copy every finding into `## Output` in that message — query text + markdown tables, log excerpts, code refs, RCA. A panel, a one-liner, or “RCA is above” / “SQL now matches” / “see tool output” is a failed turn.

When offering next actions in chat, present selectable paths (checkbox-style selection via Cursor UI):
- Execute SQL checks
- Check logs (triggers **Logs fetch details** intake panel — see [shared/unitrail-logs.md](shared/unitrail-logs.md))
- Find/analyze code path
- Reference similar Jira Bugs (Uniware / UN)
- Give more logs and details for deeper analysis
- Finish debugging (only when evidence suggests the investigation can be closed and moved to Phase 5 feedback)
- Escalation / handoff (blocked on access, deploy, or another team — templated summary for human handoff)

Use Cursor `AskQuestion` for option-selection — **at most one `AskQuestion` call per assistant turn** (multiple panels = bug).  
- Use `allow_multiple: true` (checkbox-style) for next-step options.  
- **Every** request for user input during ticket analysis (next steps, workflow confirmation, missing environment fields, logs intake, Jira field approval, Phase 5 feedback) goes through the selector panel — never a plain text list of choices.
- **Isolation rule:** `AskQuestion` must be the **only tool call in its message**. Never put it in the same parallel tool batch as `Read` / `Grep` / `CallMcpTool` / `Shell` — batched panels fail to render and silently degrade to text.
- If the call fails, **retry once in the next turn as an isolated call**. Only after that retry fails, use a numbered list and state in one line that the selector was unavailable.

---

## Output style

- Default: **short, precise, and data-driven** — bullets, small tables, minimal log/code quotes, one-line summary when useful. **No** padding, duplicate summaries, or the same table twice unless the user asked.
- **Redundant** material: omit (do not re-explain the whole incident every reply). **Concise ≠ omit evidence.** Token-efficiency never drops `## Output` tables, log lines, or RCA. Re-copy tool results into the assistant message even if the tool already printed them.
- If the user asks for **more detail, narrative, or teaching**, expand; otherwise stay tight.
- **Mandatory order every turn (text first, then one AskQuestion):**
  1. `## Executed` — what was run / checked (searches, SQL, Jira reads, code reads).
  2. `## Output` — real evidence **pasted in this message**: parsed-ID table, SQL text + result rows, similar-issues table, code paths with file refs, log excerpts. **No placeholders.** Tool chrome does not count.
  3. `## Analysis` — what broke, in plain language (proven vs likely).
  4. `### Step summary` — **Result** / **Analysis** / **Next suggested action** (one line each).
  5. **One** `AskQuestion` (`allow_multiple: true`) for next steps — last action in the turn only.
- **Evidence-first gate (strict):** never call `AskQuestion` until sections 1–4 are written in **this assistant message** with substantive content. Forbidden as the only user-visible text (or as the `AskQuestion` prompt standing in for Output): “Presenting findings…”, “See below”, “RCA is above”, “SQL now matches”, “see tool output”, “logs confirm”. **Exception:** the **Logs fetch details** intake panel ([unitrail-logs.md](shared/unitrail-logs.md)) — one `AskQuestion` only, no prior evidence block (collects time range + filter before Unitrail MCP).
- **Pre-AskQuestion checklist (all must be true in this message):**
  - [ ] `## Executed` names the tools/SQL/logs actually run
  - [ ] `## Output` has at least one real table, quoted log, or code ref (not a pointer)
  - [ ] `## Analysis` states what broke
  - [ ] `### Step summary` has Result / Analysis / Next
  - If any box is empty → **do not** call `AskQuestion`. Write the sections.
- **One panel rule:** never call `AskQuestion` twice in one turn. Merge all choices (SQL, logs, code, similar Jira Bugs, finish, continue deeper, move to next phase) into **one** multi-select question.
- Include **Finish debugging** and phase-navigation options (“Continue in Phase N”, “Move to Phase N+1”) inside that single question when relevant.
- **Tool-call order:** finish all Read/Grep/SQL/Jira/log tools first. The **next** assistant message must be the full Executed → Output → Analysis → Step summary writeup, then `AskQuestion` once. That writeup is the user answer. Do not interleave `AskQuestion` between tool calls, and do not batch it in parallel with any other tool call. A follow-up message that is only a panel (or a one-liner + panel) is invalid even if the previous turn ran tools.
- **Selector panel:** `AskQuestion` collapse/resize is a Cursor limitation; sections 1–4 must appear in chat **above** the panel so they stay scrollable.

---

## Goals

- This work is **live client production** — after debugging, prioritize **unblocking the client** (not only understanding the bug). In RCA/workaround, include **actionable** paths: safe operational steps, retries, feature toggles, support/SOP steps, and when relevant **specific DB fields/tables/values** that could be updated **out of band** to let the business flow continue — always paired with **implications** (data integrity, downstream effects, when it is a band-aid vs a proper fix, re-idempotency, who must approve).
- Behave as a **senior developer**: narrow scope before burning time on deep traces.
- Prefer **evidence**: code refs, log lines, query result tables; avoid repeated prose that restates the same finding.
- Treat production data and connectivity as **sensitive** (read-only SQL by default, narrow filters, `LIMIT`).
- **Clarifying questions:** Ask whenever missing facts would wrong-foot the investigation (IDs, time window, expected vs actual behavior, prior attempts). If you are **blocked** (ambiguous logs, no repro, access limits), say so briefly and **invite the user’s own theory** (“what you’ve ruled out / what you suspect next”) to align faster.
- **Token-efficient replies by default** (see [Output style](#output-style)) — the user can ask for a longer narrative when they want it.

### Context alignment (any phase)

While debugging, keep a mental model of the **active incident context** (tenant/server, ticket or entity ids, confirmed workflow, error theme, time window). If the user’s **new** message or pasted phase prompt clearly introduces **different** context — **say so plainly**, **stop**, and wait for reconciliation or explicit scope switch.

### Incident state header (carry across turns)

Start substantive replies with a one-line header when context exists: `Incident: <tenant> | <server> | <entity ids> | Phase <n> | <confirmed workflow or TBD> | Queue: <kapture queue or TBD> | Jira area: <WMS|OMS|TBD>`.

---

## On-call workflow (phases — follow in order)

### Phase 1 — Intake

User typically invokes **`/debugOncall <KaptureId>`** (notes and context pre-fetched via Kapture MCP) or says **debug on-call** and provides:

- **Kapture ticket id** (when known — required for Phase 5 feedback)
- **Tenant** (and facility/channel if relevant)
- **Server** (environment nickname / catalog name)
- **Long text**: logs, screenshots-as-text, steps, errors, IDs (from Kapture notes and/or attachments when using debug-oncall)

**Actions:** Parse identifiers (order/shipment/facility/user/request id, API path fragments, timestamps). Ask only for missing **minimum** facts needed to search code or connect MCP.

**Triage (capture early):** severity — client fully blocked? money/orders at risk? blast radius (# orders/SKUs). Drives depth vs speed.

**Before any AskQuestion at Phase 1 end**, the message must include: **Environment** table (Tenant, Facility, Server, Kapture queue, Jira area — always shown), **incident summary** (workflow, APIs, errors, logs, entity IDs), parsed-ID table, and triage. Light code grep is OK to seed Phase 2 — if done, put hits under `Output` (controller/service paths), not only in `AskQuestion` labels.

**`/debugOncall` intake gate:** Tenant, Facility, and Server must all be known before the Phase 1 action panel. If any is missing after Kapture fetch, the first `AskQuestion` is **only** to collect missing environment fields (see [debug-oncall SKILL](../debug-oncall/SKILL.md)); do **not** offer “Proceed to Phase 2” until all three are set.

**Phase 1 AskQuestion options** (when environment is complete) must include “Proceed to Phase 2 (identify workflow)” — do **not** skip to Phase 3 from intake alone.

Do **not** run broad SQL yet if the entry API/workflow is unknown.

---

### Phase 2 — Identify API / workflow (chat-only gate)

**Phase start line (required):** one concise line saying this phase is identifying and confirming the likely API/workflow before deep debugging.

**Actions (order matters for dedup and context):**

1. From the narrative + codebase search, propose the **most likely** HTTP API(s), **job**, or **internal flow** (name the controller/resource path or job trigger). Use [shared/domain-map.md](shared/domain-map.md) when unsure.
2. **Failure-class** (pick one): `data-inconsistency` | `stuck-state-machine` | `performance/timeout` | `integration/3rd-party` | `auth/permission` | `async-job-not-running` | `config/deploy` | `financial/GST`.
3. Give a **short rationale** (log line, stack class, URL fragment, feature name).
4. **Similar logged issues (last ~2–3 months)** — before asking for confirmation, check whether this symptom or area was already filed or fixed recently:
   - **Jira / Atlassian MCP** (`plugin-atlassian-atlassian` → `searchJiraIssuesUsingJql`) on project **Uniware** (`UN`), type **Bug**, `created >= -12w` (or `-8w`). Inspect the tool schema first. Details: [shared/jira-issue-filing.md](shared/jira-issue-filing.md).
   - **Show the user** a compact table: **Key**, **Summary**, **Status**, **Created**. Call out likely duplicates, same root area, or already-fixed issues.
5. **Stop and ask the user to confirm or correct** the identified API/workflow (and, if relevant, whether an existing Jira Bug covers or supersedes this incident) before starting deep debugging.
6. Offer checkbox-style next-step choices (SQL / logs / code / similar Jira Bugs / Give more logs and details for deeper analysis) so user can choose one or more.

If multiple workflow hypotheses remain, list them ranked; still get **explicit confirmation** on which path to pursue first.

**Until the user confirms**, do not treat Phase 3 as started (light grep/read to support identification is fine).

**Phase end (required):** full Executed → Output (workflow hypothesis + similar-issues table + code refs) → Analysis → Step summary → **one** AskQuestion (confirm workflow, refine, or correct scope).

---

## Workflow routing (sub-skills)

After Phase 2 confirmation, before deep Phase 3:

1. `Read` [workflows/manifest.yaml](workflows/manifest.yaml) once per session (paths win over any inline summary).
2. **Semantic match** (LLM judgment; `keywords`/`apis`/`entities` are seeds, not substring-only): score +2 keyword fit, +3 confirmed API, +1 entity IDs present, +2 `class` aligns with failure-class.
3. **Activate:** highest score ≥ 3 → `Read` that playbook’s `WORKFLOW.md` (**one at a time**). Tie or low confidence → `AskQuestion` (playbook vs `_generic`). No match → [workflows/_generic/WORKFLOW.md](workflows/_generic/WORKFLOW.md).
4. **Sequential / re-route:** if evidence shifts domain (e.g. cancel blocked by inventory), activate a second playbook after the first; re-read manifest only on scope switch.
5. Interleave playbook steps with generic Phase 3 (code, logs); playbooks add SQL/commands only — never override phase gates, `Step summary`, or Jira filing / Phase 5 rules.

---

### Phase 3 — Debug the flow (SQL + validation, chat-only)

**Phase start line (required):** one concise line saying this phase is validating runtime/data state for the confirmed workflow.

After confirmation:

1. Trace code: **Controller → Handler → Service → DAO** (and jobs/consumers as applicable).
2. Align **logs** to steps on that path.
3. Run **relevant read-only SQL** (`SELECT` / `EXPLAIN SELECT` only) via MySQL MCP to load **current DB context** for the confirmed flow (scoped by tenant keys and IDs from logs). Enforce [pre-flight gates](#pre-flight-gates-check-before-every-mysql-mcp-call) (tenant + server present; block DDL/DML). See [MySQL MCP](#mysql-mcp-read-only).
4. **Share with the user in `## Output` (copy, do not point):** SQL text, the MCP markdown table (or equivalent rows), and **analysis**. Explicitly invite them to **validate** (“does this match what you see in prod?”). The `execute_query` tool result is not visible as the answer.
5. Offer checkbox-style next-step choices (more SQL / more logs / deeper code trace / related Jira Bug checks / need more user details).

**Critical sequencing for Phase 3:** after running SQL/log/code checks, the next user-visible message is executed query/check + output tables + explanation. Do not present the checkbox question until that evidence is in the assistant message.

Iterate hypotheses with additional targeted queries; avoid fishing expeditions.

**Phase end (required):** Executed → Output → Analysis → Step summary → **one** AskQuestion (more checks in Phase 3 / move to Phase 4 / finish).

---

### Phase 4 — RCA, workaround, Jira Bug (chat-only)

**Phase start line (required):** one concise line saying this phase is converging RCA and unblocking action plan.

When root cause is sufficiently clear:

1. **RCA** — write it in `## Analysis` in this message (proven vs likely, with the Output tables/logs it rests on). Do not defer RCA to a later panel or to tool chrome.
2. **Client unblocking & workaround** — frame this as how the **client** can move forward, not only what broke:
   - Non-DB options first where appropriate (config, retry, re-queue, SOP, duplicate handling).
   - If a **DB-side continuation** is relevant, spell out **which rows/columns/flags** (conceptually or with example predicates), **what changes** would let the next step in the app succeed, and **implications** (side effects, audit, when the proper fix is still a code/Jira follow-up, risk of double-processing). **Do not execute** `UPDATE`/`DELETE`/DDL via MCP — share draft SQL for **manual execution** on a write-capable connection ([mysql-scoping.md](shared/mysql-scoping.md) § read-only replica).
3. **Jira Bug (only if an issue should be filed)** — full policy in [shared/jira-issue-filing.md](shared/jira-issue-filing.md):
   - **Project / type:** Uniware (`UN`) / **Bug**.
   - **Area label:** `WMS` or `OMS` from Kapture queue (ask user if ambiguous).
   - **Description:** Kapture id, logs, executed SQL + output, RCA, workaround, environment, and **Debugging confidence level** (`Low` / `Medium` / `High`). Ask the user for that level every time; do not create until they choose it. See [shared/jira-issue-filing.md](shared/jira-issue-filing.md).
   - **Confidence field:** the same approved level also goes in the Jira field **Content Confidence** (`customfield_10649`) via `additional_fields` at create time — description section and field must match. `High` is a fallback only for non-interactive creates, never a substitute for asking.
   - **Human review before create:** per-field approval (summary → description → debugging confidence level → area → priority/labels). Only **after** sign-off, call **`createJiraIssue`** on Atlassian MCP (`plugin-atlassian-atlassian`).
   - If no issue is needed (resolved by config, duplicate Jira Bug), say so and skip the draft.
4. Offer checkbox-style next-step choices (refine RCA / refine workaround / deepen SQL evidence / deepen code evidence / finalize Jira draft / create Jira Bug after approval / ask for more logs).

**Phase end (required):** Executed → Output → Analysis → Step summary → **one** AskQuestion (refine RCA/Jira / more evidence / finish → Phase 5).

---

### Phase 5 — Kapture: quality of analysis (after analysis is complete)

**When this applies:** The intake or workflow references a **Kapture ticket** and the investigation for that ticket is **complete** (RCA / workaround / Jira draft or explicit conclusion delivered; same scope as the main on-call, not a mid-Phase partial reply). **If there is no Kapture id for this session**, skip Phase 5.

**What to do:**

**Preferred (agentic chat):** User invokes **`submitFeedbackToSeaTable`**, **`submitFeedback`**, or slash variants (`/submitFeedbackToSeaTable`, `/submitFeedback`) → follow [submit-feedback-seatable/SKILL.md](../submit-feedback-seatable/SKILL.md): resolve ticket id from context, **`AskQuestion`** panel (Satisfied / Needs Improvement + optional comment via Other text box), then MCP **`submit_kapture_feedback`** on **`user-kapture-feedback`**. **User** column = **`git config user.name`** on MCP host; **Tokens Used** = **`NA`**.

**Fallback (browser):** **[on-call-workflow.html](on-call-workflow.html)** Phase 5 (or the **Complete Debugging** floating control): choose Satisfied / Improvement needed, enter comments, run `python3 kapture_feedback_seatable.py --serve` locally, then **Submit feedback to SeaTable** (browser POST → localhost bridge → SeaTable).

1. **Ask for feedback in chat** when the HTML flow is not used—compact prompt, for example:
   - *How was the quality of this analysis for Kapture ticket `<id>`?*
   - **Feedback (choose one):** `Satisfied` or `Improvement needed`
   - **Comments (optional / encouraged):** free text for what helped or what to improve

2. **“User” column:** The script defaults to **`git config user.name`**, then legacy fallbacks (`SEATABLE_USER_EMAIL`, `git config user.email`). Override with `--user` only when necessary. Do **not** fabricate identity.

3. **Record to SeaTable (append row in table `Kapture - AI`):** Prefer MCP **`submit_kapture_feedback`** (`user-kapture-feedback`). CLI/HTTP fallbacks: [kapture_feedback_seatable.py](kapture_feedback_seatable.py) — **not** a raw `curl` with a password in the command line (shell history and logs risk).

   - MCP: `submit_kapture_feedback` with `ticket_id`, `feedback`, optional `comments`, `tokens`, `time_taken`, `user`. Server entry: [mcp.example.json](mcp.example.json).
   - Script: [kapture_feedback_seatable.py](kapture_feedback_seatable.py) — CLI append **or** **`--serve`** (default `127.0.0.1:8767`) so the HTML form can POST JSON to `/feedback`.  
   - **Required env:** `SEATABLE_USERNAME`, `SEATABLE_PASSWORD`. Optional: `SEATABLE_WORKSPACE_ID` (default `104628`), `SEATABLE_DTABLE_NAME` (default `Kapture - AI`).  
   - **Optional env:** `SEATABLE_API_HOST` (default `https://cloud.seatable.io`), `SEATABLE_KAPTURE_TABLE` (default `Kapture - AI` for the table name inside the base), `SEATABLE_TOTP` if 2FA is on, `SEATABLE_USER_EMAIL` to set the `User` column, `SEATABLE_API_GATEWAY` if a non-default gateway is required.  
   - **CLI example:**  
     `python3 kapture_feedback_seatable.py --ticket-id "<KaptureId>" --feedback "Satisfied" --comments "…"` (tokens default to **NA** if omitted)  
   - **Bridge for the HTML page:** Use the same local server as Kapture **Fetch notes**:  
     `python3 kapture_ticket_notes.py --serve` (listens on `127.0.0.1:8765`; exposes `GET /notes` and **`POST /feedback`** for Phase 5). Alternatively `python3 kapture_feedback_seatable.py --serve` on port 8767 if you only need feedback.  
   - `Feedback` must be exactly one of: **`Satisfied`** or **`Improvement Needed`** (the script enforces the two allowed values; use `Improvement Needed` if the user said “improvement needed” with different casing — normalize to this exact label).  
   - If SeaTable request fails, show the user the error (no password echo). They can fix env / base name / column names to match the base. Column names expected in the table: `Ticket Id`, `User`, `Feedback`, `Comments`, `Tokens Used`, `Time Taken` (per SeaTable’s “column names in API” rule; rename columns in the base to match or adjust the script in a follow-up if your base differs).

4. If the user declines to give feedback, **do not** run the script; close politely.

**Auth flow note:** Account token → base access token → append row. **Do not** echo credentials in chat.

---

## Code lookup

- Search for **REST path**, **exception message**, **feature name** from logs.
- Follow Uniware layering: **Controller → Handler → Service → DAO service → DAO**.
- Note **transaction boundaries** if partial commits explain the symptom.

---

## Log analysis

- **Timestamp order**, **thread**, **logger**, **exception cause chain**.
- Extract **business IDs** early for SQL filters.
- Quote **minimal** log lines in replies; summarize bulk.
- **Pulling production logs:** when the user selects **Check logs**, asks to fetch logs, or pasted logs are insufficient — follow [shared/unitrail-logs.md](shared/unitrail-logs.md): show the **Logs fetch details** `AskQuestion` panel (tenant + server from ticket context, time-range presets, filter term/regex or auto-picked log line from code), then call **Unitrail MCP** (`user-unitrail` → `unitrail_query_logs`) and structure results per that doc.

---

## Flow debugging

- API: request → context → validation → services → persistence → response.
- Batch/async: trigger → payload → consumer → idempotency → side effects.
- Name **where failure first appears**.

---

## MySQL MCP (read-only)

**Mandatory:** Before `call_mcp_tool` for MySQL, **read** `mcps/user-mysql-agent/tools/<tool>.json` for current arguments. Full scoping, gates, PII, schema drift: [shared/mysql-scoping.md](shared/mysql-scoping.md).

### Pre-flight gates (check before every MySQL MCP call)

1. **Tenant + server identified?** If **either** is missing → **`AskQuestion`** notifying the user both are required for MySQL querying (see [mysql-scoping.md § tenant + server gate](shared/mysql-scoping.md)); **do not** connect or execute until both are set (or user chooses to skip MySQL).
2. **Query type allowed?** Only **`SELECT`** / **`EXPLAIN SELECT`** (and read-only `WITH` … `SELECT`). If the user asks to run **DDL or DML** (or paste such SQL) → respond **`Not allowed`** (read-only replica), **share the query** for manual review/execution — **never** call `execute_query`.

### Execution

- Resolve **serverName** via `list_catalog_servers` / catalog; use `connect_mysql` with SSH; prefer **`options.readOnly: true`**.
- Scope by tenant; **`LIMIT`**; show MCP markdown tables.

### SSH tunnel missing — retry (user-mysql-agent)

If MCP output says there is **no live query** because the tunnel is missing:

1. **Do not** call `mcp_auth` and **do not** ask the user for an SSH or MySQL password. The bastion password is already in `config/ssh-tunnel.json` (see [credentialed-mcp.md](shared/credentialed-mcp.md)).
2. Call **`connect_mysql`** again with the same **`serverName`** only. **Do not** pass an `ssh` object — when the tunnel file exists, the server loads `host`, `user`, and `password` from that file and ignores inline `ssh`.
3. After a successful connection, **re-run the same read-only SQL** and continue with real **markdown tables**.

If the MySQL MCP process itself is down, share **ready-to-run SQL**. Do not imply queries already ran.

---

## Unitrail MCP (production logs)

**Mandatory:** Before `call_mcp_tool` for Unitrail, **read** `mcps/user-unitrail/tools/<tool>.json` for current arguments. Full intake panel, arg mapping, auth retry, output structuring: [shared/unitrail-logs.md](shared/unitrail-logs.md).

### Pre-flight gates (check before every Unitrail MCP call)

1. **Tenant identified?** If missing → **`AskQuestion`** gate per [unitrail-logs.md § tenant gate](shared/unitrail-logs.md); **do not** query until tenant is set (or user skips log fetch).
2. **Intake submitted?** After user selects **Check logs** or asks to fetch logs, show the **Logs fetch details** panel (time range + filter) — exempt from evidence-first gate; then call MCP on the **next** turn.

### Execution

- Server id: **`user-unitrail`**. Tools: **`unitrail_query_logs`** (primary), **`unitrail_status`** (health/auth on failure).
- Pass `tenant` (required), optional `server`, time via `hours` or `from`/`to`, filter via `search` or full LogQL `query`.
- Structure returned lines for debugging per [unitrail-logs.md § output structuring](shared/unitrail-logs.md).

### Auth / connectivity retry

Unitrail logs in with `UNITRAIL_USERNAME` / `UNITRAIL_PASSWORD` already in the MCP env. **Do not** call `mcp_auth` and **do not** ask the user to sign in ([credentialed-mcp.md](shared/credentialed-mcp.md)).

On failure: **`unitrail_status`** → retry **`unitrail_query_logs` once**. If still failing, report the error; do not claim logs were fetched.

---

## Observability (beyond pasted logs)

- **Production logs (Loki):** Unitrail MCP — see [Unitrail MCP](#unitrail-mcp-production-logs) and [shared/unitrail-logs.md](shared/unitrail-logs.md).
- **Async (ActiveMQ):** queue depth, consumer health, last job run for stuck-message / job-not-run symptoms.
- **Cache (Hazelcast):** consider stale maps only after DB + logs contradict the app view.

---

## When not to use DB access

- No data hypothesis; **missing tenant or server** (use `AskQuestion` gate — [mysql-scoping.md](shared/mysql-scoping.md)); purely deploy/config without DB angle.
- User requested **DDL/DML** — share SQL only; do not use MCP to execute.

---

## Atlassian MCP (Jira Bug filing)

**Mandatory:** Before `CallDynamicTool` for Jira, inspect `plugin-atlassian-atlassian` tool schemas. Full queue→area mapping, search, and create: [shared/jira-issue-filing.md](shared/jira-issue-filing.md).

- **Search (recent):** `searchJiraIssuesUsingJql` on project **UN**, type **Bug**.
- **Create:** `createJiraIssue` — project Uniware (`UN`), type **Bug** — **after** per-field user approval only. Set **Content Confidence** (`customfield_10649`) in `additional_fields` to the approved level.

---

## Playbook lifecycle

- Add playbooks: copy `workflows/_template`, edit `WORKFLOW.md`, register in [manifest.yaml](workflows/manifest.yaml), run `python3 scripts/validate_workflows.py`.
- Mine Phase 5 SeaTable **Improvement Needed** + repeated `_generic` paths for new playbook candidates.
