"""Read-only Jira and Confluence tools for isolated runs, using the signed-in user's own Jira API token.

Runs inside the run container, started by Claude Code as an MCP server. Tool names match the claude.ai Atlassian
connector's read tools, so skills work unchanged. Every call is an HTTP GET: this server cannot write, comment,
transition or delete anything, whatever the model asks.

Environment (set per run by the platform, never baked into the image):
  ATLASSIAN_EMAIL, ATLASSIAN_TOKEN   the user's Jira login (from Unitool's Connections page)
  ATLASSIAN_SITE                     https://<site>.atlassian.net
  ATLASSIAN_JIRA_BASE                base that worked when the token was verified (site URL or api.atlassian.com)
  ATLASSIAN_CLOUD_ID                 for scoped tokens, which only work through api.atlassian.com
"""
from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

MAX_CHARS = 60_000
TIMEOUT_S = 30
ATTACHMENT_DIR = Path("input/attachments")
SAFE_NAME = re.compile(r"[A-Za-z0-9._ ()+-]{1,180}")
ISSUE_KEY = re.compile(r"[A-Z][A-Z0-9]{1,9}-\d{1,7}|\d{1,12}")
MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024


class AtlassianError(RuntimeError):
    pass


def _auth_header() -> str:
    email, token = os.environ.get("ATLASSIAN_EMAIL", ""), os.environ.get("ATLASSIAN_TOKEN", "")
    if not email or not token:
        raise AtlassianError("Jira is not connected for this user. Connect it on Unitool's Connections page.")
    return "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode()


def _jira_base() -> str:
    return (os.environ.get("ATLASSIAN_JIRA_BASE") or os.environ.get("ATLASSIAN_SITE", "")).rstrip("/")


def _confluence_base() -> str:
    jira = _jira_base()
    cloud = os.environ.get("ATLASSIAN_CLOUD_ID", "")
    if "api.atlassian.com" in jira and cloud:
        return f"https://api.atlassian.com/ex/confluence/{cloud}"
    return os.environ.get("ATLASSIAN_SITE", "").rstrip("/") + "/wiki"


def _get(url: str, params: dict[str, Any] | None = None, raw: bool = False) -> Any:
    if not url.startswith("https://"):
        raise AtlassianError("refusing a non-https Atlassian URL")
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    req = urllib.request.Request(url, method="GET", headers={"Authorization": _auth_header(),  # noqa: S310
                                                             "Accept": "*/*" if raw else "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:  # noqa: S310  # nosec B310 - https checked above
            if raw:
                return r.read(MAX_ATTACHMENT_BYTES + 1)
            return json.loads(r.read().decode("utf-8", "replace") or "null")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        if exc.code in (401, 403):
            raise AtlassianError(f"Jira refused this user's token ({exc.code}). Reconnect Jira on Unitool's "
                                 "Connections page, or ask for access to that project.") from exc
        if exc.code == 404:
            raise AtlassianError("Not found, or this user cannot see it.") from exc
        raise AtlassianError(f"Atlassian returned {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise AtlassianError(f"Could not reach Atlassian: {exc.reason}") from exc


def _clip(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=1)
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS] + f"\n… (cut at {MAX_CHARS} characters)"


def adf_to_text(node: Any) -> str:
    """Atlassian Document Format (Jira descriptions and comments) to plain text."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(adf_to_text(n) for n in node)
    kind = node.get("type")
    if kind == "text":
        return str(node.get("text", ""))
    if kind == "hardBreak":
        return "\n"
    if kind in ("mention", "emoji"):
        return str((node.get("attrs") or {}).get("text", ""))
    inner = adf_to_text(node.get("content"))
    if kind in ("paragraph", "heading", "blockquote", "codeBlock", "rule"):
        return inner + "\n\n"
    if kind == "listItem":
        return "- " + inner.strip() + "\n"
    if kind in ("tableRow",):
        return "| " + inner + "\n"
    if kind in ("tableCell", "tableHeader"):
        return inner.strip() + " | "
    return inner


class _TextFromHtml(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in ("p", "br", "li", "tr", "h1", "h2", "h3", "h4", "div"):
            self.parts.append("\n")


def html_to_text(html: str) -> str:
    p = _TextFromHtml()
    p.feed(html or "")
    return re.sub(r"\n{3,}", "\n\n", "".join(p.parts)).strip()


def _issue_summary(issue: dict[str, Any]) -> dict[str, Any]:
    f = issue.get("fields") or {}

    def name(v: Any) -> Any:
        return v.get("displayName") or v.get("name") if isinstance(v, dict) else v

    out: dict[str, Any] = {"key": issue.get("key"), "summary": f.get("summary"), "status": name(f.get("status")),
                           "type": name(f.get("issuetype")), "priority": name(f.get("priority")),
                           "reporter": name(f.get("reporter")), "assignee": name(f.get("assignee")),
                           "created": f.get("created"), "updated": f.get("updated"),
                           "labels": f.get("labels"), "components": [name(c) for c in f.get("components") or []]}
    if f.get("description") is not None:
        out["description"] = adf_to_text(f.get("description")).strip()
    if f.get("attachment"):
        out["attachments"] = [{"id": a.get("id"), "filename": a.get("filename"), "size": a.get("size"),
                               "mimeType": a.get("mimeType")} for a in f["attachment"]]
    if f.get("issuelinks"):
        out["links"] = [{"type": (lk.get("type") or {}).get("name"),
                         "key": (lk.get("outwardIssue") or lk.get("inwardIssue") or {}).get("key")}
                        for lk in f["issuelinks"]]
    for k, v in f.items():
        if k.startswith("customfield_") and v not in (None, [], ""):
            out[k] = adf_to_text(v).strip() if isinstance(v, dict) and v.get("type") == "doc" else name(v)
    return {k: v for k, v in out.items() if v not in (None, [], "")}


# ---------- tools (plain functions, registered with the MCP server in main()) ----------

def getJiraIssue(issueIdOrKey: str, fields: str = "") -> str:  # noqa: N802 - name matches the claude.ai connector
    """Read one Jira issue: summary, status, people, dates, description, attachments, links. `fields` is an
    optional comma-separated list to limit what is returned (for example "summary,status,description")."""
    if not ISSUE_KEY.fullmatch(issueIdOrKey.strip()):
        return "Give an issue key such as CR-5840."
    issue = _get(f"{_jira_base()}/rest/api/3/issue/{issueIdOrKey.strip()}", {"fields": fields or "*navigable,attachment,description"})
    return _clip(_issue_summary(issue))


def listJiraIssueComments(issueIdOrKey: str, maxResults: int = 50) -> str:  # noqa: N802, N803
    """Comments on a Jira issue, oldest first, as plain text."""
    if not ISSUE_KEY.fullmatch(issueIdOrKey.strip()):
        return "Give an issue key such as CR-5840."
    data = _get(f"{_jira_base()}/rest/api/3/issue/{issueIdOrKey.strip()}/comment",
                {"maxResults": max(1, min(int(maxResults), 100)), "orderBy": "created"})
    comments = [{"author": (c.get("author") or {}).get("displayName"), "created": c.get("created"),
                 "body": adf_to_text(c.get("body")).strip()} for c in (data or {}).get("comments", [])]
    return _clip(comments or "No comments.")


def searchJiraIssuesUsingJql(jql: str, maxResults: int = 20, fields: str = "summary,status,issuetype,updated") -> str:  # noqa: N802, N803, E501
    """Search Jira with JQL. Returns key and the requested fields for each match (default: summary, status,
    type, updated)."""
    data = _get(f"{_jira_base()}/rest/api/3/search/jql",
                {"jql": jql[:2000], "maxResults": max(1, min(int(maxResults), 50)), "fields": fields})
    issues = [_issue_summary(i) for i in (data or {}).get("issues", [])]
    return _clip(issues or "No issues match.")


def searchConfluence(cql: str, limit: int = 10) -> str:  # noqa: N802
    """Search Confluence with CQL (for example: text ~ "picklist" and type = page). Returns titles, ids, spaces
    and excerpts."""
    data = _get(f"{_confluence_base()}/rest/api/search", {"cql": cql[:2000], "limit": max(1, min(int(limit), 25))})
    rows = [{"title": (r.get("content") or {}).get("title") or r.get("title"), "id": (r.get("content") or {}).get("id"),
             "space": (r.get("resultGlobalContainer") or {}).get("title"),
             "excerpt": html_to_text(r.get("excerpt") or "")[:400], "url": r.get("url")}
            for r in (data or {}).get("results", [])]
    return _clip(rows or "Nothing found.")


def getConfluenceContent(pageId: str) -> str:  # noqa: N802, N803
    """Read one Confluence page by id, as plain text."""
    if not re.fullmatch(r"\d{1,20}", pageId.strip()):
        return "Give a numeric Confluence page id (from searchConfluence)."
    page = _get(f"{_confluence_base()}/api/v2/pages/{pageId.strip()}", {"body-format": "storage"})
    body = ((page or {}).get("body") or {}).get("storage", {}).get("value", "")
    return _clip(f"# {page.get('title', '')}\n\n{html_to_text(body)}")


def downloadJiraIssueAttachment(attachmentId: str, outputPath: str) -> str:  # noqa: N802, N803
    """Save a Jira attachment into ./input/attachments/ (outputPath like "./input/attachments/<id>-<file>"). The
    file is saved directly; no further command is needed."""
    if not re.fullmatch(r"\d{1,15}", attachmentId.strip()):
        return "attachmentId must be the numeric id from getJiraIssue's attachments list."
    rel = os.path.normpath(outputPath.strip())
    target = Path(rel)
    if target.is_absolute() or target.parent != ATTACHMENT_DIR or not SAFE_NAME.fullmatch(target.name) \
            or ".." in target.name:
        return "outputPath must be ./input/attachments/<name> using letters, digits, . - _ space ( ) +."
    data = _get(f"{_jira_base()}/rest/api/3/attachment/content/{attachmentId.strip()}", raw=True)
    if len(data) > MAX_ATTACHMENT_BYTES:
        return f"Attachment is larger than {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB; not saved."
    ATTACHMENT_DIR.mkdir(parents=True, exist_ok=True)
    (ATTACHMENT_DIR / target.name).write_bytes(data)
    return f"Saved {len(data)} bytes to ./input/attachments/{target.name}."


TOOLS = (getJiraIssue, listJiraIssueComments, searchJiraIssuesUsingJql, searchConfluence, getConfluenceContent,
         downloadJiraIssueAttachment)
READ_TOOL_NAMES = [t.__name__ for t in TOOLS]


def _safe(fn: Any) -> Any:
    def wrapper(*args: Any, **kwargs: Any) -> str:
        try:
            return str(fn(*args, **kwargs))
        except AtlassianError as exc:
            return f"Error: {exc}"
    wrapper.__name__, wrapper.__doc__ = fn.__name__, fn.__doc__
    wrapper.__annotations__ = fn.__annotations__
    import inspect
    wrapper.__signature__ = inspect.signature(fn)  # type: ignore[attr-defined]
    return wrapper


def main() -> None:
    from mcp.server.mcpserver import MCPServer  # mcp 2.x (FastMCP in 1.x)
    server = MCPServer("atlassian")
    for fn in TOOLS:
        server.tool()(_safe(fn))
    server.run()


if __name__ == "__main__":
    main()
