# Ops brief → debug launch (post-selection)

After the ops brief table is shown, the agent opens a **multi-select ticket picker** and launches **one isolated debug session per selected ticket**.

## Ticket picker (Cursor UI — primary)

After the chat brief table, the agent **must** open the picker UI with the **same data**:

1. Write `.ops-brief-latest.json`
2. Write `ops-brief-picker.canvas.tsx` (see [ops-brief-ui.md](ops-brief-ui.md))
3. User multi-selects in Canvas → copies `ops-brief launch <folder> UC…` into chat

## Launch command (preferred over AskQuestion)

```
ops-brief launch OMS UC1027261 UC1027176
```

Parse with `(?i)ops-brief\s+launch\s+(\S+)\s+((?:UC\d+\s*)+)`.

## Ticket picker (AskQuestion — fallback only)

**Gate:** Do not call `AskQuestion` until the brief table (Executed → Output → Analysis → Step summary) is complete.

Call **exactly one** `AskQuestion` panel:

| Field | Value |
|-------|--------|
| `title` | `Select tickets to debug — <queue name>` |
| `questions[0].id` | `tickets_to_debug` |
| `questions[0].prompt` | `Select one or more tickets. Each selected ticket opens in a **separate agent session** running /debugOncall → production-server-debug.` |
| `questions[0].allow_multiple` | `true` |

### Option construction

One option per enriched ticket (sorted HIGH → MEDIUM → LOW):

| Field | Format |
|-------|--------|
| `id` | Ticket id exactly, e.g. `UC1027467` |
| `label` | `{ticketId} \| {priority} \| {truncatedTitle}` |

- Truncate title to **60 chars** + `…` in label
- Max **50 options** in one panel; if more tickets, add option `__page_2__` → "Show next page of tickets" and re-prompt (rare)

### Additional options (append after ticket rows)

| id | label |
|----|-------|
| `__refresh__` | Refresh ops brief |
| `__done__` | Done (no debug) |

If user selects only `__done__` or dismisses panel → close politely; do not launch.

If user selects `__refresh__` (with or without tickets) → re-run ops-brief for same folder.

## Parse selection (next turn)

From AskQuestion answer for `tickets_to_debug`:

1. Keep ids matching `\bUC\d+\b` (uppercase)
2. Drop `__refresh__`, `__done__`, `__page_*__`
3. If empty after filter → ask once more or close

## Launch debug sessions (one per ticket)

For **each** distinct selected ticket id, launch a **background Task** subagent **in parallel** (single assistant turn, multiple `Task` tool calls):

```
subagent_type: generalPurpose
run_in_background: true
description: Debug <ticket_id>
```

### Subagent prompt template

Substitute `{TICKET_ID}` and `{QUEUE_NAME}`:

```
Isolated on-call debug for Kapture ticket {TICKET_ID} (queue: {QUEUE_NAME}).

Execute the full debug-oncall intake and production-server-debug workflow for THIS ticket only:

1. Read uniware-skills/on-call-debug-agent/skills/debug-oncall/SKILL.md
2. Read uniware-skills/on-call-debug-agent/skills/debug-oncall/kapture-intake.md
3. kapture_get_notes for ticket_id={TICKET_ID} (user-kapture MCP)
4. Read uniware-skills/on-call-debug-agent/skills/production-server-debug/SKILL.md
5. Execute Phase 1 intake summary (Environment table, incident summary) before any AskQuestion
6. Continue Phases 2–4 per parent skill when user engages in THAT session

Rules:
- This session is scoped to {TICKET_ID} only — ignore other tickets
- Do not re-run ops-brief
- Follow debug-oncall AskQuestion gates (tenant/facility/server before Phase 2)
```

### Parent turn after launch

Reply briefly in the **ops-brief chat**:

1. List launched sessions: `{ticket_id}` → background agent started
2. Tell user each session appears as a **separate agent run** in Cursor (Multitask / agent list)
3. Provide manual fallback — one line per ticket the user can paste into a **new Composer chat**:

```
/debugOncall {TICKET_ID}
```

Do **not** run debug-oncall in the ops-brief chat for selected tickets (keep ops-brief read-only after launch).

## Manual fallback (Task unavailable or user prefers new Composer tab)

If `Task` tool fails or user asks for Composer tabs instead:

Output a **Launch commands** block:

```
/debugOncall UC1027467
/debugOncall UC1027222
```

Instruct: open a **new Composer chat** per line (Cmd+L / New Chat), paste one command, send.
