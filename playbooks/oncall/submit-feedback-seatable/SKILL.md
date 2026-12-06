---
name: submit-feedback-seatable
description: >-
  Submit Kapture on-call debug feedback to SeaTable Tickets-Data via MCP.
  Use when the user invokes submitFeedbackToSeaTable, /submitFeedbackToSeaTable,
  submitFeedback, /submitFeedback, submit feedback to seatable, or Phase 5 feedback
  after a debug session.
disable-model-invocation: true
---

# `submitFeedbackToSeaTable` — SeaTable feedback (Tickets-Data)

Append one feedback row for the **current Kapture ticket** to SeaTable dtable **Kapture - AI**, table **Tickets-Data**.

**Invocation examples:**

```
submitFeedbackToSeaTable
/submitFeedbackToSeaTable
submitFeedback
/submitFeedback
submit feedback to seatable
```

---

## Workflow (single turn or two turns)

### Step 1 — Resolve ticket id from context

**Do not ask** if the id is already known from this chat session.

Resolve in order:

1. Explicit id in the user message (`UC` + digits, e.g. `UC958633`)
2. Session context: incident header (`Kapture UC…`), `/debugOncall` intake, Phase summaries, or prior mentions of the ticket under investigation
3. Regex: `\bUC\d{4,}\b` (case-insensitive → normalize to uppercase)

If **no** ticket id after scanning the thread, call **`AskQuestion` once** with only:

- **prompt:** "Kapture ticket id for SeaTable feedback"
- **options:** none beyond requiring user to pick **Other** and type the id, or add two placeholder options plus Other — prefer asking conversationally: *"Which Kapture ticket id? (e.g. UC958633)"* if AskQuestion cannot capture free-form id cleanly.

Stop until ticket id is known.

### Step 2 — Feedback form (`AskQuestion`)

Before calling MCP, show **exactly one** `AskQuestion` panel:

**title:** `Submit feedback to SeaTable — <ticket_id>`

**questions** (both in the same panel):

| id | prompt | options | allow_multiple |
|----|--------|---------|----------------|
| `feedback` | Quality of analysis | `Satisfied`, `Needs Improvement` | `false` |
| `comments` | Feedback comment (optional) | `No additional comment` | `false` |

**Comment text box:** Cursor adds an **Other** option on each question. Instruct the user in the message above the panel: *"For comments, select **Other** on the comment question and type in the text box."* If they chose `No additional comment`, send `comments` as empty string `""`.

**Do not** call `submit_kapture_feedback` until the user submits this panel.

### Step 3 — Map answers → MCP

**Before `CallMcpTool`:** read `mcps/user-kapture-feedback/tools/submit_kapture_feedback.json`.

Call **`submit_kapture_feedback`** on server **`user-kapture-feedback`**:

| Field | Value |
|-------|--------|
| `ticket_id` | resolved id |
| `feedback` | `Satisfied` or `Needs Improvement` (MCP normalizes to SeaTable `Improvement Needed`) |
| `comments` | Other text if provided; else `""` |
| `tokens` | `NA` |
| `time_taken` | `NA` |
| `user` | **omit** or `""` — SeaTable **User** column uses **`git config user.name`** on the MCP host |

**Do not** fabricate user identity.

### Step 4 — Confirm to user

On success, reply briefly:

- Ticket id, feedback rating, whether comments were included
- SeaTable table: **Tickets-Data**
- Do **not** echo credentials or raw auth tokens

On failure, show the MCP error (no password echo). Offer CLI fallback:

`python3 skills-under-poc/production-server-debug/kapture_feedback_seatable.py --ticket-id "<id>" --feedback "Satisfied" --comments "…"`

---

## Rules

- **One** `AskQuestion` for the feedback form (rating + comment question together).
- User declines or dismisses panel → do not call MCP; close politely.
- This skill does not re-run debugging phases; it only records feedback.

---

## MCP reference

| Tool | Server |
|------|--------|
| `submit_kapture_feedback` | `user-kapture-feedback` |

SeaTable columns: `Ticket Id`, `User`, `Feedback`, `Comments`, `Tokens Used`, `Time Taken`.
