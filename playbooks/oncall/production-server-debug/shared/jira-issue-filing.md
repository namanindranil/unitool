# Jira issue filing (production-server-debug)

Parent policy: main [SKILL.md](../SKILL.md) § Phase 4. **Draft** bugs in chat, then **create** in **Jira project Uniware** (`UN`) via **Atlassian MCP** only after explicit user approval. Do **not** file Linear issues.

## Kapture queue → Jira area (label)

Extract the ticket's **current queue/folder** from `kapture_get_notes` (`ticket` object). First non-empty among:

- `queueName`, `folderName`, `taskFolder`, `queue_name`, `folder_name`
- Nested: `ticket.folder.name`, `ticket.queue.name`, `ticket.assignedQueue`
- Custom fields in `customer_additional_fields` whose key contains `queue` or `folder`

If none found → **MISSING** (ask user for queue name before filing).

### Mapping (substring, case-insensitive)

| Queue name contains | Jira area (label on create) |
|---------------------|-----------------------------|
| `WMS` | `WMS` |
| `OMS` | `OMS` |
| Neither / ambiguous | **Ask user** — do not guess |

Same logic as `team_name_from_queue` in `kapture_tickets_pipeline.py` (WMS/OMS only for on-call filing).

**Fallback when queue missing:** use playbook `jira_area` from [manifest.yaml](../workflows/manifest.yaml) if a specialized playbook is active; otherwise ask user.

**Incident context:** carry **Kapture queue** and **Jira area (derived)** in the Environment table and incident header from Phase 1 onward.

## Atlassian MCP (`plugin-atlassian-atlassian`)

**Mandatory:** before `CallDynamicTool`, inspect the tool schema (`GetDynamicTools` with namespace `plugin-atlassian-atlassian` and the tool name). If **this Atlassian** namespace is `needsAuth`, authenticate via that MCP's auth flow, then retry. Do **not** apply that flow to `user-kapture`, `user-mysql-agent`, or `user-unitrail` — those use saved passwords ([credentialed-mcp.md](credentialed-mcp.md)).

| Tool | When |
|------|------|
| `getAccessibleAtlassianResources` | Once per session — resolve `cloudId` |
| `getVisibleJiraProjects` | Confirm project named **Uniware** (key **`UN`**) |
| `searchJiraIssuesUsingJql` | Phase 2–3: similar recent Bugs |
| `getJiraIssue` | Follow-up on a specific key |
| `getJiraIssueTypeMetaWithFields` | Before create — confirm **Bug** exists and required fields |
| `createJiraIssue` | Phase 4: create **after** per-field user approval |
| `getContentFormatGuide` | If create fails on description format (markdown vs ADF) |

### Similar issues search (recent)

Use **`searchJiraIssuesUsingJql`** on project **UN**:

```text
project = UN AND type = Bug AND created >= -12w AND text ~ "<intake keywords>" ORDER BY created DESC
```

Adjust window to `-8w` if needed. Show compact table: **Key**, **Summary**, **Status**, **Created**. Call out likely duplicates, same root area, or already-fixed issues.

If Atlassian MCP is unavailable: note the gap, paste ready-to-run JQL, continue debugging.

### Create issue (Phase 4)

**Do not** call `createJiraIssue` until the user has approved **each** field (summary → description → area/labels → priority) **and** explicitly chooses to create.

Then:

1. Resolve `cloudId` (`getAccessibleAtlassianResources`) if not already cached this session.
2. Confirm project: name **Uniware**, key **`UN`** (`getVisibleJiraProjects`). If the key differs on this site, use the project whose name is Uniware and tell the user the key you used.
3. Confirm issue type **Bug** (`getJiraIssueTypeMetaWithFields` / project issue-type metadata). If Bug is missing, ask the user before using another type.
4. Create:

```text
createJiraIssue:
  cloudId: <from getAccessibleAtlassianResources>
  projectKey: UN
  issueTypeName: Bug
  summary: <approved title>
  description: <approved markdown — sections below>
  additional_fields:
    priority: { name: Highest | High | Medium | Low | Lowest }   # if user approved a priority
    labels: ["cursor-created", "WMS" | "OMS", …]                 # merge extra approved labels
    Content Confidence: High | Medium | Low                      # customfield_10649 — same value as the description section
```

Pass argument names **exactly** as the live tool schema (e.g. `issueType` vs `issueTypeName`). Include `cursor-created` on every MCP create. Description: full approved markdown (**draft ↔ Jira parity** — do not omit SQL/log sections).

If area is **TBD**, resolve via `AskQuestion` before create.

On success, reply with the new **key** (e.g. `UN-1234`) and browse URL if returned.

### Description template (mandatory sections)

- **Kapture ticket id** (or "none")
- **Logs** — relevant excerpt (timestamps, logger, errors, entity ids)
- **Executed queries and output** — SQL from Phase 3 + key rows / tables
- **RCA** and **workaround**
- **Environment** — tenant, server, facility, channel
- **Debugging confidence level** — exactly one of `Low`, `Medium`, or `High`; the same value also goes in the **Content Confidence** field

### Debugging confidence level (mandatory before create)

One value, written in **two places** on the same Bug. They must always match.

| Target | How |
|--------|-----|
| Description section | `## Debugging confidence level` followed by the value |
| Jira field **Content Confidence** | `customfield_10649` — set in `additional_fields` at create time |

Every on-call Jira draft and every `createJiraIssue` description must include a section:

```text
## Debugging confidence level
High
```

Allowed values only: **Low**, **Medium**, **High**.

- **High** — DB rows plus code path agree, and the failing step is identified.
- **Medium** — strong evidence, one material gap (logs missing, event not visible on the replica, one inferred branch).
- **Low** — hypothesis with partial evidence.

**Ask the user for this value before `createJiraIssue`.** Do not default it and do not create until they pick Low, Medium, or High. The block stands even when every other field is approved and even when the request is urgent — no answer means no create.

#### Setting the Content Confidence field

Optional single-select on **Bug** in `UN`. Pass it by name and let the MCP resolve the option:

```text
additional_fields:
  Content Confidence: High
```

If the name is rejected, use the raw id with an explicit option shape. The option ids are fixed:

| Value | Option id |
|-------|-----------|
| High | `11100` |
| Medium | `11101` |
| Low | `11102` |

```text
additional_fields:
  customfield_10649: { value: High }      # or { id: "11100" }
```

Never set the field to a level the user did not approve, and never set it without writing the matching description section.

#### Fallback: High (non-interactive creates only)

When a Bug is created on a path where nobody can be asked — a scripted or unattended run, or a create that proceeds with the question unanswered — write **High** to both the field and the description, and state in the reply that the level was defaulted and needs confirming.

This covers creates that would otherwise leave the field empty. It is **not** a way around the ask above: in a normal chat session the hard block applies, and an unanswered question means the Bug is not created.

PII: follow [mysql-scoping.md](mysql-scoping.md) — no customer contact/payment data in Jira drafts.

## Human review loop (required)

Walk through separately before create:

1. **Summary** (title)
2. **Description** (all sections above; redact on request)
3. **Debugging confidence level** (`Low` / `Medium` / `High`) — ask every time; required before create. The approved value goes to **both** the description section and the **Content Confidence** field (`customfield_10649`)
4. **Project** (`UN` / Uniware) and **type** (`Bug`)
5. **Area** (`WMS` / `OMS` as label)
6. **Priority / extra labels** (only fields included in handoff)

Only after sign-off, including an explicit confidence level, → `createJiraIssue` with `Content Confidence` in `additional_fields` (or prompt the user to create manually if MCP is unavailable — and to set **Content Confidence** on the ticket by hand).

Skip filing when resolved by config, duplicate Jira Bug, or no code fix needed.
