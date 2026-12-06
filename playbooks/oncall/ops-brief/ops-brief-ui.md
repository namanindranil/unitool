# Ops brief — dual output (chat + Cursor UI)

After every successful `ops-brief`, show the **same ticket data** in two places:

1. **Chat** — markdown table (`## Output`)
2. **Cursor UI** — Canvas beside chat + optional HTML picker

## Step 4 — Chat output (mandatory)

Always render the full brief in chat before opening any UI:

```
## Executed
## Output — table (ticket | priority | status | title)
## Analysis — priority breakdown
### Step summary
```

## Step 5 — Persist brief payload (mandatory)

Write the enriched ticket list to:

`ops-brief/.ops-brief-latest.json`

Schema:

```json
{
  "queue": "Tech - OMS",
  "folder": "OMS",
  "fetchedAt": "2026-08-05T10:30:00Z",
  "total": 15,
  "summary": { "high": 13, "medium": 2, "low": 0, "unknown": 0 },
  "tickets": [
    { "ticketId": "UC1027261", "title": "…", "priority": "HIGH", "status": "Pending", "assigned": "" }
  ]
}
```

Use the **exact same data** as the chat table (same sort: HIGH → MEDIUM → LOW).

## Step 6 — Cursor Canvas UI (mandatory)

1. Read [ops-brief-canvas.template.tsx](ops-brief-canvas.template.tsx)
2. Write `/Users/namanindranil/.cursor/projects/Users-namanindranil-unicom-projects-Uniware/canvases/ops-brief-picker.canvas.tsx` (adjust workspace path if different)
3. Embed `BRIEF` constant from `.ops-brief-latest.json` (inline — no fetch in canvas)
4. In chat, link the canvas:

   `[Open ops-brief picker](/Users/namanindranil/.cursor/projects/Users-namanindranil-unicom-projects-Uniware/canvases/ops-brief-picker.canvas.tsx)`

Tell user: *Open the canvas beside chat to multi-select tickets. Copy the launch command from the canvas footer into this chat.*

## Step 7 — HTML picker (optional fallback)

If Canvas fails or user prefers browser UI:

```bash
python3 uniware-skills/on-call-debug-agent/skills/ops-brief/ops_brief_picker.py --serve
```

Open: `http://127.0.0.1:8766/?folder=OMS`

HTML loads `/cached` first (`.ops-brief-latest.json` from Step 5), then falls back to live Kapture fetch.

## Step 8 — Ticket selection → launch

User selects tickets in **Canvas or HTML**, copies launch command:

```
ops-brief launch OMS UC1027261 UC1027176
```

On next chat message matching `ops-brief launch <folder> UC…`, parse ticket ids and launch parallel `Task` subagents per [ops-brief-launch.md](ops-brief-launch.md).

**AskQuestion** multi-select is fallback only when Canvas/HTML unavailable and ticket count ≤ 8.

## Launch command parsing

Regex: `(?i)ops-brief\s+launch\s+(\S+)\s+((?:UC\d+\s*)+)`

- Group 1 → folder token (WMS, OMS)
- Group 2 → ticket ids (uppercase)
