# Ops brief — Kapture queue listing (for `/ops-brief`)

Rules for folder resolution, priority enrichment, and chat output. Apply to `user-kapture` MCP responses.

## Folder token parsing

Extract token from user message after trigger word:

- Triggers: `ops-brief`, `/ops-brief`, `opsBrief`, `ops brief` (case-insensitive)
- Regex: `(?i)(?:ops[- ]?brief|opsBrief)\s+(.+)$` → capture group 1, trim

If no token → `AskQuestion` once: "Which queue folder? (e.g. WMS, OMS, Tech - WMS)"

### Known aliases (primary queues only)

| Token (case-insensitive) | Resolved queue name |
|--------------------------|---------------------|
| `WMS` | `Tech - WMS` |
| `OMS` | `Tech - OMS` |

Do **not** expand `WMS` to secondary folders (`Tech - WMS Outbound`, `WMS Query`, etc.).

### Exact queue name

If token matches a known Kapture queue name literally (e.g. `Tech - WMS`), use as-is.

### Custom token (regex fallback)

When token is not a known alias and not an exact queue name:

1. Call `kapture_list_queues({ refresh: false })`
2. Build case-insensitive regex from token: escape special chars, then `(?i)<token>`
3. Filter `queues[]` where `queueName` matches regex
4. Selection:
   - **0 matches** → error: "No queue matching `<token>`"
   - **1 match** → use that `queueName`
   - **2+ matches** → `AskQuestion` with matched queue names; user picks one

## List API response fields

From `kapture_list_queue_tickets`:

| Field | Use |
|-------|-----|
| `ticketId` | Display id (e.g. `UC1027467`) |
| `title` | Ticket title |
| `status` | Status code (e.g. `P`) |
| `substatus` | Sub-status code (e.g. `PS`) |
| `assigned` | Assignee name or empty |

**Priority is NOT in list response** — must call `kapture_get_ticket` per ticket.

## Priority enrichment

From `kapture_get_ticket` response, extract priority from `ticket` object. Check in order:

- `priorityName`, `priority_name`, `priorityLabel`
- `priority` — if numeric string, map below
- Custom fields whose key contains `priority` (case-insensitive)

### Numeric priority mapping

| Value | Label |
|-------|-------|
| `0`, `1` | HIGH |
| `2` | MEDIUM |
| `3`, `4` | LOW |

### Label normalization

Ported from UniTicketResolver `kapture_data_dump.py`:

```
CRITICAL → HIGH
NORMAL   → MEDIUM
HIGH, MEDIUM, LOW → as-is
unknown  → —
```

### Sort order

Sort key (lower = listed first): HIGH=0, MEDIUM=1, LOW=2, unknown=50.
Within same priority, preserve list API order (by `lastConversationTime` desc if available).

## Status display

| Code | Display |
|------|---------|
| `P` | Pending |
| `PS` (substatus) | Pending |
| Other | Show code + look up `statusName` from detail if fetched |

Default list filter: `status: "P"` (pending only).

## Pagination and caps

- `page_size`: 200 (max)
- Increment `page_no` until response is empty or total ≥ 200
- If truncated at 200, note in output: "Showing first 200 pending tickets"

## Output format

```
### Ops brief — <queue name> (Pending)
Fetched at: <ISO timestamp> | Total: N tickets

| # | Ticket | Priority | Status | Title |
|---|--------|----------|--------|-------|
| 1 | UC1027467 | HIGH | Pending | unable to approve shelf in CC - brandstudio |
| 2 | UC1027500 | MEDIUM | Pending | picklist stuck for tenant X |

### Summary
High: X | Medium: Y | Low: Z | Unknown: W
```

Truncate title to 80 chars with `…` if longer.

## Performance

- N list tickets → N `kapture_get_ticket` calls for priority
- If N > 50, note in `## Executed` that enrichment used N detail calls
- Per-ticket detail failure → priority `—`, do not abort brief

## Post-brief ticket picker and debug launch

After the brief table, follow [ops-brief-launch.md](ops-brief-launch.md):

1. `AskQuestion` multi-select — one option per ticket
2. Parallel `Task` subagent per selected ticket → `/debugOncall` workflow
3. Manual fallback: `/debugOncall <id>` lines for new Composer tabs
