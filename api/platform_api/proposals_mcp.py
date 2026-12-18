"""The only way an agent can 'write': a draft that the user approves in the chat.
The platform reads the tool call from the run's event stream and shows an Approve card."""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

from mcp.server.mcpserver import MCPServer  # mcp 2.x (FastMCP in 1.x)

mcp = MCPServer("platform")
KEY = re.compile(r"^[A-Z][A-Z0-9]{1,9}-\d{1,7}$")


@mcp.tool()
def propose_jira_comment(issue_key: str, body: str) -> str:
    """Draft a Jira comment for the user to approve. Nothing is posted until the user clicks Approve in the chat;
    it then posts under the user's own Jira account. body is markdown (tables, **bold**, lists, headings).
    Make one call per comment and pass the exact final text."""
    if not KEY.match(issue_key.strip()):
        return "Rejected: issue_key must look like CR-5840."
    if not body.strip():
        return "Rejected: body is empty."
    if len(body) > 30000:
        return f"Rejected: body is {len(body)} characters; keep it under 30,000 (put the rest in an ./out file)."
    return (f"Draft saved for {issue_key.strip()}. The user now sees it with Approve, Edit and Discard. "
            "Do not call this again for the same comment; tell the user it is waiting for their approval.")


def _internal(path: str, payload: dict) -> str:
    """Call the platform's internal knowledge API with this run's token (set by the runner)."""
    url = os.environ.get("PLATFORM_INTERNAL_URL", "http://127.0.0.1:8000") + path
    if not url.startswith(("http://", "https://")):
        return "Knowledge base unavailable: bad internal URL."
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",  # noqa: S310 - scheme checked above
                                 headers={"Content-Type": "application/json",
                                          "X-Run-Token": os.environ.get("PLATFORM_RUN_TOKEN", "")})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310  # nosec B310 - scheme checked above
            return json.loads(r.read().decode()).get("text", "")
    except urllib.error.HTTPError as exc:
        try:
            return "Not saved: " + json.loads(exc.read().decode()).get("detail", str(exc))
        except Exception:  # noqa: BLE001
            return f"Knowledge base error: {exc}"
    except Exception as exc:  # noqa: BLE001
        return f"Knowledge base unavailable: {exc}"


@mcp.tool()
def kb_search(query: str, limit: int = 5) -> str:
    """Search the platform knowledge base (shared across all chats) for notes about tickets, tenants, code components,
    tables, settings, flows, incidents and lessons. Use names: ticket keys, tenant codes, class or table names."""
    return _internal("/internal/kb/search", {"query": query, "limit": max(1, min(limit, 8))})


@mcp.tool()
def kb_get(title: str) -> str:
    """Open one knowledge base note by its title (as shown in search results or [[links]]), with facts and links."""
    return _internal("/internal/kb/get", {"title": title})


@mcp.tool()
def kb_propose(note_type: str, note_title: str, fact: str = "", source: str = "", anchor: str = "",
               links: list[str] | None = None, tenant: str = "", server: str = "") -> str:
    """Save one verified, durable fact to the shared knowledge base. note_type: code_component, table, setting, flow,
    lesson, ticket, incident_pattern, runbook, domain, or tenant. Code facts: source 'uniware:<path>:<line>' and anchor
    (identifier near that line). Business facts: source is a Jira key or Kapture id read in this chat. Tenant: only
    note_type 'tenant' with tenant and server. links: titles of related notes or ticket keys."""
    return _internal("/internal/kb/propose", {"note_type": note_type, "note_title": note_title, "fact": fact,
                                              "source": source, "anchor": anchor, "links": links or [],
                                              "tenant": tenant, "server": server})


# ---------- the tool builder's draft tools (allowed only in builder chats) ----------

@mcp.tool()
def draft_get() -> str:
    """Read the draft being built: its settings, files, the connectors approved for the team, and what still stops
    it from being published. Call this first in every turn."""
    return _internal("/internal/builder/get", {})


@mcp.tool()
def draft_write_file(path: str, content: str) -> str:
    """Create or replace one .md or .txt file in the draft, for example '<tool-id>/SKILL.md'. Every folder with a
    SKILL.md is one skill. Pass the whole file."""
    return _internal("/internal/builder/write", {"path": path, "content": content})


@mcp.tool()
def draft_delete_file(path: str) -> str:
    """Delete one file from the draft."""
    return _internal("/internal/builder/delete", {"path": path})


@mcp.tool()
def draft_update(description: str | None = None, starter_prompts: list[str] | None = None,
                 connectors: list[str] | None = None, knowledge: str | None = None, effort: str | None = None,
                 name: str | None = None) -> str:
    """Change the draft's settings. Only pass what changes. connectors: ids approved for the team (from draft_get).
    knowledge: none, read or readwrite. effort: low, medium or high."""
    changes = {k: v for k, v in {"description": description, "starterPrompts": starter_prompts,
                                 "connectors": connectors, "knowledge": knowledge, "effort": effort,
                                 "name": name}.items() if v is not None}
    return _internal("/internal/builder/update", changes)


if __name__ == "__main__":
    mcp.run()
