# Kapture intake extraction (for `/debugOncall`)

Parsing rules ported from [on-call-workflow.html](../production-server-debug/on-call-workflow.html). Apply to `kapture_get_notes` MCP JSON.

## MCP response shape

`kapture_get_notes` returns (top-level keys):

- `display_ticket_id`, `task_id`
- `ticket` — ticket object (title, status, custom fields)
- `customer_info`, `customer_additional_fields`, `contact_info`
- `notes` — array of `{ id, date, creatorName, detail }` where `detail` is HTML

## HTML to plain text

Strip note `detail` HTML before filtering or regex:

1. `\r\n` → `\n`
2. `<br>` / `<br/>` → newline
3. `</p>`, `</div>`, `</tr>`, `</h1-6>`, `</li>` → newline
4. Remove remaining tags
5. `&nbsp;` → space; `&amp;` `&lt;` `&gt;` → entities
6. `&#NNN;` → char when code ≥ 32
7. Collapse 3+ newlines to 2; trim

**Non-empty note:** plain text length > 0 after strip.

## Format notes narrative

```
Kapture notes (N with text, M objects in API response)

Note 1 · id <id> · by <creatorName> · <date>

<plain text body>

— — —

Note 2 · …
```

If no notes with body: `(empty — no non-empty note bodies in Kapture thread)`.

Append **Attachment summaries** section below notes when any attachments were processed (see below).

## Context field extraction

Build a single **search blob**: plain text from all non-empty notes + `ticket.taskTitle` / `ticket.detail` (if present) + stringified `customer_additional_fields` + `customer_info`.

Extract **first match** per field (value length ≤ 120). Use regex in order listed; stop at first hit.

### Tenant

```
/\btenant\s*(?:code|id)?\s*[:=\-–—]\s*([A-Za-z0-9_.][A-Za-z0-9_.\-]*)\b/i
/\btenantcode\b\s*[:=\-–—]\s*([A-Za-z0-9_.][A-Za-z0-9_.\-]*)/i
```

Also check `customer_additional_fields` / `ticket` for keys containing `tenant` (case-insensitive); use string value if present.

### Facility

```
/\bfacility\s*(?:code|id)?\s*[:=\-–—]\s*([A-Za-z0-9_.][A-Za-z0-9_.\-]*)\b/i
/\bfacilitycode\b\s*[:=\-–—]\s*([A-Za-z0-9_.][A-Za-z0-9_.\-]*)/i
/(?:^|[\s,;|])\bfc\s*[:=\-–—]\s*([A-Za-z0-9_.][A-Za-z0-9_.\-]*)\b/i
```

### Channel

```
/\bchannel\s*(?:code|id)?\s*[:=\-–—]\s*([A-Za-z0-9_.][A-Za-z0-9_.\-]*)\b/i
/\bchannelcode\b\s*[:=\-–—]\s*([A-Za-z0-9_.][A-Za-z0-9_.\-]*)/i
/(?:^|[\s,;|])\bch\s*[:=\-–—]\s*([A-Za-z0-9_.][A-Za-z0-9_.\-]*)/i
```

### Server / environment

On search blob:

```
/\bserver\s*(?:name|/environment)?\s*[:=\-–—]\s*([A-Za-z0-9_.][A-Za-z0-9_.\-]*)\b/i
/\benvironment\s*[:=\-–—]\s*([A-Za-z0-9_.][A-Za-z0-9_.\-]*)\b/i
/\bcatalog\s*(?:name|server)?\s*[:=\-–—]\s*([A-Za-z0-9_.][A-Za-z0-9_.\-]*)\b/i
/\bcluster\s*[:=\-–—]\s*([A-Za-z0-9_.][A-Za-z0-9_.\-]*)\b/i
```

### Time window

```
/\btime\s*window\s*[:=\-–—]\s*(.{5,80})/i
/\b(\d{4}-\d{2}-\d{2}\s+\d{1,2}:\d{2}[^\n]{0,40}(?:IST|UTC)?)/i
```

Omit time window line in Context when not found.

Missing values → `(not set)` in the internal Phase 1 prompt; show as **`MISSING`** in the user-facing Environment table.

### Kapture queue (for Jira area routing)

From the `ticket` object (and `customer_additional_fields` if needed), extract the **current queue/folder name**. Check, in order, the first non-empty string among:

- `queueName`, `folderName`, `taskFolder`, `queue_name`, `folder_name`
- Nested: `folder.name`, `queue.name`, `assignedQueue`
- Custom fields whose key contains `queue` or `folder` (case-insensitive)

**Jira area (derived):** substring match on queue name (case-insensitive):

| Queue contains | Jira area (label) |
|----------------|-------------------|
| `WMS` | `WMS` |
| `OMS` | `OMS` |
| Neither / both | **TBD** — ask user before Phase 4 create |

Full policy: [jira-issue-filing.md](../production-server-debug/shared/jira-issue-filing.md).

Missing queue → **MISSING** in Environment table; Jira area → **TBD**.

## Intake summary (mandatory before AskQuestion)

After Kapture fetch, write this structure under `## Output` **in the assistant message** before any `AskQuestion`. Populate from notes, attachments, ticket title, and light code grep. Use `—` or `none noted` when a subsection has no data — do not omit the subsection header.

### Environment (always show)

| Field | Value |
|-------|-------|
| Kapture ticket | `<display_ticket_id>` |
| Kapture queue | `<queue name>` or **MISSING** |
| Jira area (from queue) | `WMS` / `OMS` / **TBD** |
| Tenant | `<value>` or **MISSING** |
| Facility | `<value>` or **MISSING** |
| Server / environment | `<value>` or **MISSING** |
| Channel | `<value>` or — |
| Time window | `<value>` or — |

### Incident summary (always show)

| Topic | Content |
|-------|---------|
| **Symptom** | One-line what the client reports |
| **Likely workflow** | e.g. Auto GRN import, B2B cancel, inventory sync — best guess from notes/title |
| **APIs / jobs** | REST paths (`/data/...`), job names, feature/module names mentioned |
| **Errors** | Exception messages, validation errors, HTTP status — quote minimal lines |
| **Logs** | Trace-log URLs, log excerpts from notes/attachments, logger names |
| **Entity IDs** | Order/shipment/SKU/facility/user/request ids, file names, build/version refs |
| **Triage** | Severity (blocked / degraded), blast radius (# orders, SKUs, tenants) |

### Parsed identifiers

Table of ids extracted from the narrative (type | value | source note/attachment).

### Attachment summaries

Bullet list when any attachments were scanned or fetched (see below).

### Code seeds (optional)

Controller/service paths from light grep — only if run this turn.

## Attachments and images

Scan each note `detail` HTML (raw, before strip):

1. `<img[^>]+src=["']([^"']+)["']` — image URLs
2. `<a[^>]+href=["']([^"']+)["']` — file links

Deduplicate URLs. **Cap at 5 fetches** per ticket.

| Type | Action |
|------|--------|
| `.png`, `.jpg`, `.jpeg`, `.gif`, `.webp` or img src | Fetch (WebFetch or download + Read image); summarize errors, IDs, UI state, stack traces visible |
| `.log`, `.txt`, `.csv` | Fetch text; include key excerpts in narrative |
| `.pdf`, `.xlsx`, other binary | List URL + filename; note `not fetched (binary)` |

If fetch fails (auth, 403, timeout): list URL in Output with `manual open required (Kapture session cookie may be needed)`.

Format attachment block:

```
### Attachment summaries
- [filename or url] — <one-line summary or fetch status>
```

## Phase 1 internal prompt template

Substitute parsed values; use as **internal context** — do not dump raw template to user as the final reply.

```markdown
debug on-call

## Phase 1 — Intake (from /debugOncall)
Follow the **production-server-debug** skill in the new chat-driven flow.

### Context
- Kapture ticket: <display_ticket_id>
- Kapture queue: <queue or (not set)>
- Jira area (from queue): <WMS|OMS|TBD>
- Tenant code: <tenant or (not set)>
- Facility code: <facility or (not set)>
- Channel code: <channel or (not set)>
- Server / environment: <server or (not set)>
- Time window: <window>   <!-- omit line if not found -->

### Issue narrative
<formatted notes + attachment summaries>

### What to do
1. Start with one line explaining what this phase is doing.
2. Under ## Output, write the full **Intake summary** (Environment table with Tenant/Facility/Server/queue/Jira area always shown, Incident summary with workflow/APIs/errors/logs, parsed IDs, attachments).
3. Light code grep OK to seed Phase 2 — put hits under ## Output, not only in AskQuestion labels.
4. Write ## Executed → ## Output → ## Analysis → ### Step summary in chat BEFORE any AskQuestion.
5. **Context gate:** if Tenant, Facility, or Server is MISSING, AskQuestion only to collect missing values — no Phase 2 options yet.
6. When Tenant + Facility + Server are all known, one AskQuestion (allow_multiple: true) including 'Proceed to Phase 2 (identify workflow)'.
7. Forbidden: AskQuestion before the full Output summary is in the message; forbidden: 'Presenting findings…' without content above the panel.

Important: phases 2–4 should now run fully in chat. Do not output on-call-workflow phase JSON.
```

## Ticket id parsing from user input

Accept:

- `UC` + digits: `UC958633`
- Bare token after `/debugOncall` or `/debug-oncall`
- Regex: `\b(UC\d+)\b` case-insensitive → normalize to uppercase

If missing, `AskQuestion` once for ticket id.
