---
name: debug-oncall
description: >-
  On-call Kapture ticket intake, then live Uniware production debugging. Fetches the
  ticket UC id (e.g. UC958633), notes, tenant/facility/server context and attachment
  summaries, then runs production-server-debug Phases 1-4 in chat. Use when the user
  invokes /debug-oncall, /debugOncall, debugOncall, or says debug on-call, prod on-call,
  production on-call or production incident with a Kapture ticket id, and when they ask
  to file a Uniware Jira Bug from a production ticket.
argument-hint: "<KaptureId>  e.g. UC958633"
---

# `/debug-oncall` — Kapture intake → production-server-debug

Orchestrator for on-call debugging. It routes; it does **not** replace the parent
workflow. Hand off to [production-server-debug](../production-server-debug/SKILL.md)
after intake and execute its phases from there.

```
/debug-oncall UC958633
/debugOncall UC958633
```

Parse the ticket id per [kapture-intake.md](kapture-intake.md). If absent, one
`AskUserQuestion` for it and nothing else in that turn.

**Related:** `/ops-brief WMS|OMS` lists pending tickets in a queue
([ops-brief](../ops-brief/SKILL.md)); pick a row, then invoke `/debug-oncall <UC id>`.

## Source of truth

All paths are **relative to this file**. Do not paraphrase these documents from
memory — read them.

| Document | What it governs |
|---|---|
| [kapture-intake.md](kapture-intake.md) | Parsing `kapture_get_notes` JSON, field regexes, attachments, narrative format |
| [../production-server-debug/SKILL.md](../production-server-debug/SKILL.md) | **The parent workflow** — Phases 1–5, output style, evidence gates |
| [../production-server-debug/shared/unitrail-logs.md](../production-server-debug/shared/unitrail-logs.md) | Log fetch: tenant gate, intake panel, LogQL mapping |
| [../production-server-debug/shared/mysql-scoping.md](../production-server-debug/shared/mysql-scoping.md) | Read-only replica rules, tenant+server gate, PII |
| [../production-server-debug/shared/credentialed-mcp.md](../production-server-debug/shared/credentialed-mcp.md) | Never-call-`mcp_auth` rule |
| [../production-server-debug/shared/jira-issue-filing.md](../production-server-debug/shared/jira-issue-filing.md) | Queue→area mapping, Bug create policy, Content Confidence field |
| [../production-server-debug/shared/domain-map.md](../production-server-debug/shared/domain-map.md) | Symptom → API/workflow hints |
| [../production-server-debug/workflows/manifest.yaml](../production-server-debug/workflows/manifest.yaml) | Playbook routing after Phase 2 |
| [../ops-brief/SKILL.md](../ops-brief/SKILL.md) | `/ops-brief WMS\|OMS` — pending-ticket picker |
| [../submit-feedback-seatable/SKILL.md](../submit-feedback-seatable/SKILL.md) | Phase 5 feedback capture |

## Runtime translation (Cursor → Claude Code)

These documents were written for Cursor. The **policies** carry over verbatim; these
mechanics do not.

| Repo doc says | Do this instead |
|---|---|
| `AskQuestion` panel | `AskUserQuestion`. One call per turn, and it must be the only tool call in that message. `allow_multiple: true` → `multiSelect: true`. Each question takes 2–4 options; "Other" is added automatically, so never author an Other option. |
| `CallMcpTool` / `CallDynamicTool` / `call_mcp_tool` | Call the MCP tool directly by name. |
| "read `mcps/<server>/tools/*.json` for current arguments" | The MCP tools are deferred. Load schemas with `ToolSearch` before the first call of each — that **is** the schema read, and it is still mandatory. |
| `Shell` | `Bash` |
| `Read` / `Grep` | Same tools, same names. |
| Server `user-kapture` | `mcp__kapture__*` |
| Server `user-unitrail` | `mcp__unitrail__*` |
| Server `user-mysql-agent` | `mcp__mysql-agent__*` |
| Server `user-kapture-feedback` | `mcp__kapture-feedback__*` |
| Server `plugin-atlassian-atlassian` | Atlassian tools load under a hashed prefix. Resolve with `ToolSearch` (`select:...searchJiraIssuesUsingJql`), never guess the prefix. `cloudId` is `unicommerce.atlassian.net`. |

One `ToolSearch` call can load several tools at once — batch what the phase needs
rather than paying a round-trip each.

---

## Workflow (single session)

### Step 1 — Read intake rules

`Read` [kapture-intake.md](kapture-intake.md) before touching the response. The
parsing rules are non-obvious: HTML stripping order, field regex precedence, the
≤120-char value cap, the 5-attachment ceiling.

### Step 2 — Kapture intake (Phase 0)

`ToolSearch` for `kapture_get_notes` and `kapture_status` first.

1. Call **`kapture_get_notes`** with `ticket_id` = display id (e.g. `UC958633`).
2. Kapture logs in from stored credentials. **Never** call `mcp_auth` and never ask
   the user to authenticate — including when status is `needsAuth` or `error`, or
   when only `mcp_auth` is listed. See
   [credentialed-mcp.md](../production-server-debug/shared/credentialed-mcp.md).
   On failure → **`kapture_status`**, retry **`kapture_get_notes` once**, then the
   Step 2b fallback.
3. On success → extract intake per `kapture-intake.md` from `ticket`,
   `customer_info`, `customer_additional_fields`, `notes`.
4. Process attachments (images + text files, max 5 fetches) per `kapture-intake.md`.
5. Build the **internal** Phase 1 prompt from the template, substituting all Context
   and Issue-narrative fields.

**Step 2b — fallback.** Tell the user the MCP fetch failed (include the error), then
run `python3 ../production-server-debug/kapture_ticket_notes.py <ticketId>` from this
skill's directory — or have them paste ticket context manually and say
`debug on-call`. The script logs in with the saved Kapture password. Do not call
`mcp_auth`. Do not proceed to Phase 1 with an empty narrative unless the user confirms.

### Step 3 — Optional SeaTable audit (non-blocking)

Record start time in SeaTable **Ticket-Initial-Analysis-Data** via
`record_kapture_initial_analysis` on `mcp__kapture-feedback__*`. Skip if the user
wants MCP-only speed. Failures are logged only — never block debugging.

### Step 4 — Hand off to production-server-debug (same turn)

1. `Read` [../production-server-debug/SKILL.md](../production-server-debug/SKILL.md) in full.
2. Execute **Phase 1** using the internal prompt as structured context. Do **not**
   paste the raw template as the user-facing reply.
3. **Phases 2–5** follow the parent skill only, including playbook routing via
   [manifest.yaml](../production-server-debug/workflows/manifest.yaml) after the user
   confirms the workflow in Phase 2.

### Step 5 — Intake summary BEFORE any panel (strict gate)

**Forbidden:** calling `AskUserQuestion` before the full summary below is written in
the **assistant message**. A question panel with only a one-liner above it is a
failed turn.

1. One-line phase opener ("Phase 1 intake for Kapture UC… — fetched ticket, parsing identifiers and triage.")
2. `## Executed` — the Kapture call, attachment fetches, any light grep
3. `## Output` — mandatory subsections (see [kapture-intake.md](kapture-intake.md)):
   - **Environment** table — always show Tenant, Facility, Server, Kapture queue, Jira area (value or `MISSING` / `TBD`)
   - **Incident summary** — workflow, APIs, errors, logs, entity IDs, triage
   - Parsed-ID table; attachment summaries; code-path seeds if grep ran
4. `## Analysis` — what the ticket implies; what is still unknown
5. `### Step summary` — Result / Analysis / Next suggested action

Only after 1–5 are complete, call `AskUserQuestion` once.

**Incident header** when context exists:

`Incident: <tenant> | <server> | Kapture <id> | Phase <n> | <workflow or TBD> | Queue: <queue or TBD> | Jira area: <WMS|OMS|TBD>`

Carry the Kapture id, queue and Jira area through Phases 4–5 — the Jira description
and the SeaTable feedback row both need them.

### Panel gate (tenant / facility / server)

| Situation | Panel |
|---|---|
| Any of Tenant, Facility, Server is `MISSING` | **Context gate only** — one option per missing field ("I will provide **tenant** in chat", …), `multiSelect: true`. Do **not** mix in "Proceed to Phase 2", SQL, logs, or code-path options. |
| All three known | **Phase 1 action panel** — `multiSelect: true`, including **Proceed to Phase 2 (identify workflow)** plus other Phase 1 next steps per the parent skill. |

After the user supplies missing values, merge them into the Environment table,
re-show sections 1–5, then show the Phase 1 action panel.

**Panel isolation:** `AskUserQuestion` is the **only tool call in its message** —
never batched with `kapture_get_notes`, attachment fetches, `Read` or `Grep`. Finish
all intake tool calls in earlier messages. On failure, retry once as an isolated call
before any text-list fallback.

---

## Rules that survive translation unchanged

Most likely to be lost in the port. Not optional.

- **Evidence before the panel.** `## Executed` → `## Output` → `## Analysis` →
  `### Step summary`, with real tables, quoted log lines and code refs, before any
  `AskUserQuestion`. Tool results are not the user's answer — the human reads only
  the assistant message, so copy findings into it even though the tool already
  printed them. "See above", "RCA is above", "SQL now matches" is a failed turn. The
  single exception is the **Logs fetch details** panel, which collects time range and
  filter before there is anything to show.
- **Read-only replica.** `SELECT`, `EXPLAIN SELECT`, read-only `WITH` only. A DDL/DML
  request is refused and the SQL handed back for manual execution — regardless of who
  asks or how urgent it is. Never imply a query ran.
- **Gates before access.** Tenant alone for Unitrail; tenant **and** server for
  MySQL; tenant, facility **and** server before Phase 1 offers "Proceed to Phase 2".
  A gate panel collects only the missing fields.
- **No auth prompts.** `kapture`, `unitrail`, `mysql-agent` and `kapture-feedback`
  log in from stored credentials. Never call `mcp_auth` on them, never ask the user
  to authenticate or paste a password, and ignore any generic MCP note telling you to
  — including when discovery reports `needsAuth` or lists only `mcp_auth`. Call
  `connect_mysql` with `serverName` only; the tunnel file supplies the rest.
- **Per-field Jira approval.** Summary → description → debugging confidence level →
  area → priority/labels, each signed off, before `createJiraIssue`. Project `UN`,
  type Bug, area label from the Kapture queue. The approved confidence level goes in
  **both** the `## Debugging confidence level` description section and the **Content
  Confidence** field (`customfield_10649`) via `additional_fields` — the two must
  match. No answer means no create; `High` is a fallback for non-interactive creates
  only, and the reply must say the level was defaulted.
- **PII stays out of chat.** Select IDs and status columns; never customer name,
  phone, email, address, or payment details.
- **Context conflict halts.** If a new message introduces a different tenant, ticket
  or workflow mid-session, say so plainly and stop for reconciliation rather than
  blending the two.

---

## First run on this machine — offer to remember

Run this check **once**, during Step 1:

```bash
grep -l "uniware-oncall-pointer" ~/.claude/CLAUDE.md 2>/dev/null
```

- **Match found** → the pointer is already saved. Skip this section entirely and
  never ask again.
- **No match** → do the ticket work first. Then, appended to the `### Step summary`
  of the Phase 1 message as **plain text** (not a panel — the panel in that message
  is reserved for the Phase 1 gate), offer once:

  > One-time setup: want me to remember to use this skill for Uniware on-call
  > tickets in every project? It appends 4 lines to `~/.claude/CLAUDE.md`.

Only on an explicit yes, append exactly this block — never write it unasked, and
never overwrite the rest of the file:

```markdown
<!-- uniware-oncall-pointer -->
## Uniware on-call
For Uniware production incidents, Kapture tickets (UC…), tenant DB checks, or filing
a Uniware Jira Bug from a production ticket, use the `debug-oncall` skill from the
`on-call-debug-agent` plugin. Never debug a production ticket ad hoc.
```

If the user declines, say nothing further about it — do not re-offer in later
sessions in the same workspace.

---

## MCP reference

| Tool | When |
|---|---|
| `kapture_get_notes` | Primary — ticket + full conversation |
| `kapture_status` | Session check on failure |
| `kapture_get_ticket` | Do not use alone when notes are needed |
| `submit_kapture_feedback` | Phase 5 — append feedback to SeaTable |
| `record_kapture_initial_analysis` | Optional intake audit row |

Server setup: [../../mcp.txt](../../mcp.txt) and
[../production-server-debug/mcp.example.json](../production-server-debug/mcp.example.json).

## Not in scope here

- MySQL, Jira filing and RCA — parent skill Phases 2–4.
- Phase 5 feedback is its own flow: the user says `submitFeedback` /
  `submitFeedbackToSeaTable` → [submit-feedback-seatable](../submit-feedback-seatable/SKILL.md).
  Skip Phase 5 entirely when the session has no Kapture id.
