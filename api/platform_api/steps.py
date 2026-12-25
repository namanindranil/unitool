"""Turn agent tool calls into short human-readable steps for the live activity panel."""
from __future__ import annotations

from pathlib import PurePath

ATL = "mcp__claude_ai_Atlassian_MCP__"            # the claude.ai connector (older runs)
ATL_PREFIXES = (ATL, "mcp__atlassian__")           # and Unitool's own read-only Atlassian server (every run now)


def _atl_op(name: str) -> str | None:
    for prefix in ATL_PREFIXES:
        if name.startswith(prefix):
            return name[len(prefix):]
    return None
CATEGORIES = ("knowledge", "jira", "attachments", "history", "code", "data", "logs", "tickets", "drafting", "files", "subcheck", "other")


def _short(text: str, n: int = 90) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def describe(name: str, ti: dict, repo_paths: dict[str, str]) -> tuple[str, str] | None:
    """Return (category, text) for a tool call, or None for tool calls not worth showing."""
    op = _atl_op(name)
    if op is not None:
        key = ti.get("issueIdOrKey", "")
        if op == "getJiraIssue":
            return "jira", f"Read {key}"
        if op == "listJiraIssueComments":
            return "jira", f"Read comments on {key}"
        if op == "searchJiraIssuesUsingJql":
            return "history", "Searched Jira: " + _short(ti.get("jql", ""), 80)
        if op == "downloadJiraIssueAttachment":
            return "attachments", "Fetched attachment " + str(ti.get("attachmentId", ""))
        if op in ("searchConfluence", "getConfluenceContent", "search"):
            return "history", "Searched Confluence" if op != "getConfluenceContent" else "Read a Confluence page"
        if op == "executeRead":
            sub = ti.get("name", "")
            inputs = ti.get("inputs") or {}
            if sub == "downloadJiraIssueAttachment":
                return "attachments", "Fetched attachment " + str(inputs.get("attachmentId", ""))
            if sub == "listJiraIssueChangelogs":
                return "jira", f"Read history of {inputs.get('issueIdOrKey', '')}"
            return "jira", f"Jira: {sub}"
        if op in ("atlassianUserInfo", "getAccessibleAtlassianResources", "discover"):
            return None
        return "jira", f"Jira: {op}"
    if name == "mcp__platform__search_code":
        return "code", "Searched code: " + _short(ti.get("pattern", ""), 60)
    if name == "mcp__platform__list_files":
        return "code", "Listed files: " + _short(ti.get("glob") or ti.get("path") or "all", 60)
    if name == "mcp__platform__kb_search":
        return "knowledge", "Looked up the knowledge base: " + _short(ti.get("query", ""), 60)
    if name == "mcp__platform__kb_get":
        return "knowledge", "Opened note " + _short(ti.get("title", ""), 60)
    if name == "mcp__platform__kb_propose":
        return "knowledge", "Saved to the knowledge base: " + _short(ti.get("note_title", ""), 60)
    if name == "mcp__platform__oncall_search":
        return "knowledge", "Looked for similar past tickets: " + _short(ti.get("query", ""), 60)
    if name == "mcp__platform__oncall_get":
        return "knowledge", "Opened past issue " + _short(ti.get("issue_id", ""), 60)
    if name == "mcp__platform__oncall_save":
        return "knowledge", f"Asked to save the fix from {ti.get('ticket_id', '')}"
    if name == "mcp__platform__propose_jira_comment":
        return "drafting", f"Drafted a comment on {ti.get('issue_key', '')} for your approval"
    if name.startswith("mcp__mysql-agent__"):
        op = name.split("__")[-1]
        if op == "execute_query":
            return "data", "Queried replica: " + _short(ti.get("sql") or ti.get("query") or "", 80)
        if op == "connect_mysql":
            return "data", f"Connected to replica {ti.get('serverName', '')}"
        return None
    if name.startswith("mcp__unitrail__"):
        return "logs", "Fetched logs" + (": " + _short(ti.get("query", ""), 70) if ti.get("query") else "")
    if name.startswith("mcp__kapture__"):
        op = name.split("__")[-1]
        return "tickets", {"kapture_get_notes": "Read Kapture ticket notes", "kapture_get_ticket": "Read Kapture ticket",
                           "kapture_list_queue_tickets": "Listed queue tickets"}.get(op, f"Kapture: {op}")
    if name == "Bash":
        cmd = str(ti.get("command", ""))
        return "attachments", "Converted an attachment" if "convert.py" in cmd else "Downloaded an attachment"
    if name in ("Read", "Grep", "Glob"):
        path = str(ti.get("file_path") or ti.get("path") or "")
        for repo, root in repo_paths.items():
            if path.startswith(root):
                rel = path[len(root):].lstrip("/") or repo
                if name == "Grep":
                    return "code", f"Searched {repo} for " + _short(ti.get("pattern", ""), 50)
                if name == "Glob":
                    return "code", f"Listed {repo} files " + _short(ti.get("pattern", ""), 50)
                return "code", f"Read {PurePath(rel).name}"
        if "/input/attachments/" in path:
            return "attachments", "Read " + PurePath(path).name
        return None
    if name in ("Write", "Edit"):
        path = str(ti.get("file_path", ""))
        if "/out/" in path:
            return "files", "Wrote " + PurePath(path).name
        return None
    if name in ("Agent", "Task"):
        return "subcheck", "Sub-check: " + _short(ti.get("description", ""), 60)
    return None


def refs(name: str, ti: dict) -> list[str]:
    """Jira keys and Kapture ticket ids a tool call reads, so saved business facts can prove their source was read."""
    import re
    out: set[str] = set()
    if _atl_op(name) is not None:
        for v in (ti.get("issueIdOrKey"), (ti.get("inputs") or {}).get("issueIdOrKey")):
            if isinstance(v, str):
                out.update(re.findall(r"\b[A-Z][A-Z0-9]{1,9}-\d{1,7}\b", v))
    elif name.startswith("mcp__kapture__"):
        for k, v in ti.items():
            if isinstance(v, str):
                out.update(re.findall(r"\bUC\d{4,9}\b", v))
                if re.fullmatch(r"\d{5,9}", v) and ("ticket" in k.lower() or k.lower() in ("id", "ticketid")):
                    out.add("UC" + v)
            elif isinstance(v, int) and ("ticket" in k.lower() or k.lower() == "id"):
                out.add(f"UC{v}")
    return sorted(out)
