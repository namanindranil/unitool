# production-server-debug

On-call production debugging workflow for Uniware incidents.

## Sub-skill architecture

The **parent skill** ([SKILL.md](SKILL.md)) owns phases, guardrails, MCP policy, and output format. **Sub-skills** (also called *playbooks* or *workflows*) are domain-specific step guides under `workflows/<id>/`. The agent loads **one** playbook at a time after Phase 2 confirmation — never the full `workflows/` tree.

```mermaid
flowchart TB
  subgraph entry["Entry"]
    DebugOncall["/debugOncall UC…<br/>skills/debug-oncall"]
    OpsBrief["/ops-brief WMS|OMS<br/>ops-brief"]
    UI["on-call-workflow.html<br/>Phase 1 fallback · Phase 5 feedback"]
    Chat["Cursor chat<br/>debug on-call"]
  end

  subgraph parent["Parent skill — SKILL.md"]
    P1["Phase 1 — Intake"]
    P2["Phase 2 — Identify API / workflow + failure-class"]
    Route["Workflow routing<br/>Read manifest.yaml once"]
    P3["Phase 3 — Debug flow"]
    P4["Phase 4 — RCA · workaround · Jira Bug"]
    P5["Phase 5 — Kapture feedback → SeaTable"]
  end

  subgraph registry["Registry"]
    Manifest["workflows/manifest.yaml<br/>id · class · triggers · attach_phases"]
    Eval["workflows/eval/cases.yaml<br/>routing smoke tests"]
  end

  subgraph subs["Sub-skills — one Read per activation"]
    Generic["workflows/_generic/<br/>default methodology"]
    Specialized["workflows/&lt;id&gt;/WORKFLOW.md<br/>e.g. inventory-mismatch, b2b-cancellation"]
    SQL["workflows/&lt;id&gt;/*.sql<br/>spill heavy queries"]
  end

  subgraph shared["Shared references"]
    Domain["shared/domain-map.md"]
    MySQL["shared/mysql-scoping.md"]
    JiraRef["shared/jira-issue-filing.md"]
  end

  subgraph tooling["Tooling"]
    Validate["scripts/validate_workflows.py"]
    Kapture["kapture_*.py"]
  end

  DebugOncall --> P1
  OpsBrief -.->|"read-only queue snapshot"| DebugOncall
  UI --> P1
  Chat --> P1
  P1 --> P2
  P2 --> Route
  Manifest --> Route
  Route -->|"score ≥ 3 or user picks"| Specialized
  Route -->|"no confident match"| Generic
  Specialized --> P3
  Generic --> P3
  SQL -.->|"referenced from WORKFLOW.md"| Specialized
  Domain -.-> P2
  Domain -.-> Specialized
  MySQL -.-> P3
  MySQL -.-> Specialized
  JiraRef -.-> P4
  JiraRef -.-> Specialized
  P3 --> P4
  P4 --> P5
  P5 --> Kapture
  Manifest --> Validate
  Eval --> Validate
  Specialized --> Validate
```

**Routing (after Phase 2):** the agent reads [manifest.yaml](workflows/manifest.yaml), scores candidates (+2 keyword, +3 confirmed API, +1 entity IDs, +2 failure-class alignment), and `Read`s the winning `WORKFLOW.md`. Ties or low confidence → `AskQuestion` (specialized vs `_generic`). Evidence can shift domain mid-session → activate a **second** playbook sequentially (re-read manifest only on scope switch).

**Token budget:** parent `SKILL.md` ≤ ~350 lines; each `WORKFLOW.md` ≤ 200 lines; large SQL lives in sibling `*.sql` files, not in the parent skill.

## What is included

| Path | Role |
|------|------|
| [SKILL.md](SKILL.md) | **Parent skill** — Phases 1–5, routing, guardrails (~350 line cap) |
| [workflows/manifest.yaml](workflows/manifest.yaml) | Sub-skill registry (triggers, class, owner, `attach_phases`) |
| [workflows/_template/](workflows/_template/) | Scaffold for new sub-skills |
| [workflows/_generic/](workflows/_generic/) | Default sub-skill when no specialized match |
| `workflows/<id>/WORKFLOW.md` | **Sub-skill body** — loaded on demand, one at a time |
| `workflows/<id>/*.sql` | Optional query spill (referenced from `WORKFLOW.md`) |
| [shared/domain-map.md](shared/domain-map.md) | Module → API → tables → failure modes |
| [shared/mysql-scoping.md](shared/mysql-scoping.md) | Tenant gate, PII, schema drift |
| [shared/jira-issue-filing.md](shared/jira-issue-filing.md) | Kapture queue → WMS/OMS label, Uniware (`UN`) Bug search/create via Atlassian MCP |
| [workflows/eval/cases.yaml](workflows/eval/cases.yaml) | Symptom → expected `id` for routing checks |
| [scripts/validate_workflows.py](scripts/validate_workflows.py) | CI-friendly manifest + playbook structure checks |
| [on-call-workflow.html](on-call-workflow.html) | Phase 1 intake + Phase 5 feedback |
| `kapture_*.py` | Kapture notes + SeaTable bridges |
| [../ops-brief/SKILL.md](../ops-brief/SKILL.md) | **`/ops-brief`** — pending queue snapshot + multi-select debug launch |
| [../ops-brief/ops-brief-launch.md](../ops-brief/ops-brief-launch.md) | Ticket picker (AskQuestion) + parallel `/debugOncall` sessions |

**Authoritative workflow:** `SKILL.md` wins if HTML phase text drifts. Sub-skills never override parent phase gates, `Executed → Output → Analysis` order, MySQL read-only policy, or Jira approval rules.

## Prerequisites

- Cursor with MCP: `user-mysql-agent`, Atlassian (`plugin-atlassian-atlassian` — Jira Bug filing on Uniware/`UN`), `user-unitrail` (production logs via Loki)
- Python 3.10+
- SeaTable feedback: `SEATABLE_USERNAME`, `SEATABLE_PASSWORD` in env

## Quick start

1. Queue snapshot: **`/ops-brief WMS`** or **`/ops-brief OMS`** — pending tickets table, then **multi-select picker** to launch one debug session per ticket
2. Phase 1: **`/debugOncall UC958633`** in Cursor (Kapture MCP intake → production-server-debug Phase 1 in chat)
2. Fallback Phase 1: [on-call-workflow.html](on-call-workflow.html) + local notes bridge, or `debug on-call` with pasted context
3. Phase 2: confirm API/workflow + failure-class
4. Phase 3: agent routes via `workflows/manifest.yaml` → reads **one** `WORKFLOW.md`
5. Phase 4–5: RCA, Jira Bug draft (create after approval), SeaTable feedback

## Adding a sub-skill

Use this when a recurring incident pattern deserves a dedicated playbook (e.g. inventory mismatch, B2B cancel stuck state).

### 1. Scaffold the folder

```bash
cd skills-under-poc/production-server-debug
cp -r workflows/_template workflows/<new-id>
```

Use a **kebab-case** `id` (same as the folder name). Keep `_generic` and `_template` as-is.

### 2. Write `WORKFLOW.md`

Edit `workflows/<new-id>/WORKFLOW.md` from the template. Required sections (enforced by the validator):

| Section | Purpose |
|---------|---------|
| `## When this applies` | Symptom patterns, APIs, failure-class fit |
| `## Prerequisites from intake` | IDs and context the agent must have before Step 1 |
| `## Steps` | Numbered steps for Phase 3 (or phases in `attach_phases`) |
| `## Common root causes` | Short list for RCA acceleration |
| `## Evidence to attach for Jira` | What to paste into the Jira Bug description |
| `## Out of scope` | What this sub-skill must not do |

**Step format** — each step is a `### Step N — <name>` block followed by **Action** / **SQL / logs / code**, then a **Step summary** with `Result`, `Analysis`, `Next suggested action` (matches parent output style):

```markdown
### Step 1 — Confirm entity scope

**Action:** Resolve `sale_order_code` → `sale_order_id` for the tenant.

**SQL / logs / code:** See [queries.sql](queries.sql) block 1.

### Step summary

- **Result:** …
- **Analysis:** …
- **Next suggested action:** …
```

**Rules:**

- Stay under **200 lines** in `WORKFLOW.md`; move long SQL to `workflows/<new-id>/queries.sql` (or `*-queries.sql`) and link from the step.
- Link the parent at the top: `**Parent:** [production-server-debug](../../SKILL.md)`.
- Do **not** duplicate parent policy (MySQL read-only, `AskQuestion` limits, Jira approval) — reference the parent instead.
- For repo-root `build_*.sql` references: document `Glob build_*.sql` → latest N only; **never** instruct loading the full file into context.

### 3. Register in `manifest.yaml`

Add a row under `workflows:` (copy an existing entry as a model):

```yaml
  - id: <new-id>
    title: Human-readable title
    class: data-inconsistency          # failure-class taxonomy
    attach_phases: [3]                 # when this sub-skill may attach: [2], [3], or [2,3,4]
    priority: 10                       # higher wins ties (optional; default 0)
    owner: team-oncall
    last_reviewed: "YYYY-MM-DD"
    jira_area: [WMS]
    triggers:
      keywords:
        - symptom phrase
        - table_or_flag_name
      apis:
        - /data/oms/...
        - ServiceClass.methodName
      entities: [entity_id_field, code_field]
    path: workflows/<new-id>/WORKFLOW.md
```

| Field | Notes |
|-------|-------|
| `id` | Unique; matches folder name |
| `class` | `data-inconsistency`, `stuck-state-machine`, `performance/timeout`, etc. |
| `attach_phases` | `[2]` = can inform workflow ID; `[3]` = debug steps; `[2,3]` = both |
| `triggers.keywords` / `apis` / `entities` | **Seeds** for semantic routing — not substring-only |
| `owner`, `last_reviewed` | Ownership and review date for on-call hygiene |
| `jira_area` | WMS/OMS label hint for Jira Bug filing when queue is missing |

Specialized entries need at least one `keywords` or `apis` trigger (not required for `_generic`).

### 4. Add an eval case (recommended)

In [workflows/eval/cases.yaml](workflows/eval/cases.yaml), add a realistic intake symptom and `expected_id: <new-id>` so routing regressions surface in CI.

### 5. Validate

```bash
python3 scripts/validate_workflows.py        # structure + manifest paths
python3 scripts/validate_workflows.py --eval # + keyword overlap hints
```

Fix any `ERROR:` lines before merging. `WARN eval:` means keywords may not substring-match the symptom — semantic routing can still work, but consider richer triggers.

---

## Editing a sub-skill

### When to edit

- New root cause or query chain discovered on-call
- Trigger phrases/APIs missing → ticket routed to `_generic` repeatedly
- SQL moved or table renamed (update `*.sql` + step references)
- Phase 5 **Improvement Needed** feedback naming a gap in a specific playbook

### What to change (by file)

| Change | File(s) |
|--------|---------|
| Debug steps, formulas, RCA hints | `workflows/<id>/WORKFLOW.md` |
| Query text | `workflows/<id>/*.sql` + step links in `WORKFLOW.md` |
| Routing keywords, APIs, failure-class, owner | `workflows/manifest.yaml` |
| Cross-domain API/table map | [shared/domain-map.md](shared/domain-map.md) |
| Tenant / PII / MCP scoping | [shared/mysql-scoping.md](shared/mysql-scoping.md) |
| Parent phase behavior, global policy | [SKILL.md](SKILL.md) only if the change applies to **all** incidents |

**Do not** put sub-skill step bodies into `SKILL.md` — that defeats on-demand loading.

### Edit checklist

1. Update steps in `WORKFLOW.md`; keep each step’s **Step summary** block intact.
2. If SQL grew, extract to `*.sql` rather than inflating `WORKFLOW.md`.
3. If symptoms/APIs changed, update `manifest.yaml` `triggers` and bump `last_reviewed`.
4. Add or adjust an eval case if routing behavior changed.
5. Run `python3 scripts/validate_workflows.py --eval`.
6. Smoke-test in chat: intake text similar to the eval case → agent should `Read` your playbook after Phase 2 confirmation.

### Performance rules (parent + sub-skills)

- Parent `SKILL.md` ≤ **350 lines**; sub-skill `WORKFLOW.md` ≤ **200 lines**
- Agent `Read`s **one** sub-skill per activation; re-read manifest only on re-route
- `build_*.sql` at repo root: pattern reference via `Glob` only — never load into context

## Validation (CI)

```bash
python3 scripts/validate_workflows.py        # manifest + playbook structure
python3 scripts/validate_workflows.py --eval # + routing eval hints
```

Eval cases: [workflows/eval/cases.yaml](workflows/eval/cases.yaml).

## Sub-skill candidates

Review Phase 5 SeaTable **Improvement Needed** comments and incidents that stayed on `_generic` — then follow [Adding a sub-skill](#adding-a-sub-skill) to create `workflows/<id>/`.

## Security

- DB: read-only by default ([mysql-scoping.md](shared/mysql-scoping.md))
- No secrets in commits; `.gitignore` covers cookies and `__pycache__`
- SeaTable credentials: env only (`kapture_feedback_seatable.py`)

## MCP (agentic chat)

### Unitrail (`user-unitrail`) — production logs

| Tool | Purpose |
|------|---------|
| `unitrail_query_logs` | Fetch Loki logs by tenant, optional server, time window, and search/LogQL filter |
| `unitrail_status` | Health/auth check; retry once on query failure |

Procedure: [shared/unitrail-logs.md](shared/unitrail-logs.md) — **Logs fetch details** intake panel, arg mapping, structured output.

### Kapture feedback (`user-kapture-feedback`)

SeaTable feedback from Cursor chat via **`kapture-feedback`** MCP server ([kapture_feedback_mcp_server.py](kapture_feedback_mcp_server.py)):

| Tool | Purpose |
|------|---------|
| `submit_kapture_feedback` | Phase 5 — append row to **Tickets-Data** (chat: `submitFeedback` / `submitFeedbackToSeaTable` → [submit-feedback-seatable skill](../submit-feedback-seatable/SKILL.md)) |
| `record_kapture_initial_analysis` | Optional intake audit (**Ticket-Initial-Analysis-Data**) |

**Setup:**

```bash
pip3 install -r requirements-mcp.txt
```

Add to `~/.cursor/mcp.json` (see [mcp.example.json](mcp.example.json)). Reload MCP in Cursor. Server id in chat: **`user-kapture-feedback`**.

Set `SEATABLE_USERNAME` and `SEATABLE_PASSWORD` in MCP `env` (or rely on script defaults).

### Atlassian (`plugin-atlassian-atlassian`) — Jira Bug filing

| Tool | Purpose |
|------|---------|
| `searchJiraIssuesUsingJql` | Phase 2–3: similar recent Bugs in Uniware (`UN`) |
| `getAccessibleAtlassianResources` | Resolve `cloudId` before writes |
| `getVisibleJiraProjects` | Confirm project Uniware / `UN` |
| `createJiraIssue` | Phase 4: create Bug after per-field user approval |

Procedure: [shared/jira-issue-filing.md](shared/jira-issue-filing.md).

## Optional bridges

```bash
python3 kapture_ticket_notes.py --serve   # :8765 notes + feedback
python3 kapture_feedback_seatable.py --serve  # :8767 feedback only
```

Set `SEATABLE_USERNAME` and `SEATABLE_PASSWORD` before serving.
