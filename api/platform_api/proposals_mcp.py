"""The only way an agent can 'write': a draft that the user approves in the chat.
The platform reads the tool call from the run's event stream and shows an Approve card."""
from __future__ import annotations

import fnmatch
import json
import os
import re
import time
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


def _internal(path: str, payload: dict, refused: str = "Not saved") -> str:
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
            return f"{refused}: " + json.loads(exc.read().decode()).get("detail", str(exc))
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


# ---------- read-only code search (Claude Code no longer has separate Grep and Glob tools) ----------
# Plain Python, no shell: it can only read files under the folders the run lists in PLATFORM_READ_ROOTS (the tool's
# code repositories, its own files and the chat folder), never writes, and stops at fixed limits.

SKIP_DIRS = {".git", "node_modules", "target", "build", "dist", "out-tsc", "__pycache__", ".idea", ".gradle"}
MAX_FILE_BYTES = 2_000_000
MAX_OUTPUT_CHARS = 60_000
TIME_BUDGET_S = 25.0


def _roots() -> list[str]:
    return [os.path.realpath(r) for r in os.environ.get("PLATFORM_READ_ROOTS", "").split(os.pathsep) if r]


def _inside(real: str, roots: list[str]) -> bool:
    return any(real == r or real.startswith(r.rstrip(os.sep) + os.sep) for r in roots)


def _start(path: str) -> list[str] | str:
    """The folders or file to look in: all roots, or one path inside them. A str is the reason it is refused."""
    roots = _roots()
    if not roots:
        return "Code search is not available for this tool."
    if not path:
        return roots
    real = os.path.realpath(path if os.path.isabs(path) else os.path.join(os.getcwd(), path))
    if not _inside(real, roots):
        return f"{path} is outside the folders this tool may read: {', '.join(roots)}"
    if not os.path.exists(real):
        return f"{path} does not exist."
    return [real]


def _files(starts: list[str], glob: str, roots: list[str]):
    for start in starts:
        if os.path.isfile(start):
            yield start
            continue
        for folder, dirs, names in os.walk(start):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
            for name in sorted(names):
                full = os.path.join(folder, name)
                if glob and not (fnmatch.fnmatch(name, glob) or fnmatch.fnmatch(full, "*/" + glob.lstrip("/"))):
                    continue
                real = os.path.realpath(full)
                if _inside(real, roots) and os.path.isfile(real):        # a link may not lead outside
                    yield full


@mcp.tool()
def search_code(pattern: str, path: str = "", glob: str = "", ignore_case: bool = False, fixed_string: bool = False,
                context: int = 0, max_results: int = 100) -> str:
    """Search file contents in the tool's code repositories, its own files and this chat's folder (read-only).
    pattern: a regular expression (or plain text with fixed_string=true). path: a folder or file to search in
    (default: all of them). glob: a file name filter such as '*.java' or 'src/**/*Report*.java'. context: lines
    around each match (0-3). Returns 'path:line: text' lines; narrow path or glob when results are cut off."""
    starts = _start(path)
    if isinstance(starts, str):
        return starts
    try:
        rx = re.compile(re.escape(pattern) if fixed_string else pattern, re.IGNORECASE if ignore_case else 0)
    except re.error as exc:
        return f"Not a valid regular expression ({exc}). Pass fixed_string=true to search for plain text."
    roots, limit, context = _roots(), max(1, min(max_results, 300)), max(0, min(context, 3))
    out: list[str] = []
    size = matches = files = 0
    deadline = time.monotonic() + TIME_BUDGET_S
    for f in _files(starts, glob, roots):
        if time.monotonic() > deadline:
            out.append(f"[stopped after {TIME_BUDGET_S:.0f} s: narrow path or glob]")
            break
        files += 1
        try:
            if os.path.getsize(f) > MAX_FILE_BYTES:
                continue
            with open(f, "rb") as fh:
                data = fh.read()
        except OSError:
            continue
        if b"\0" in data[:8192]:
            continue                                                     # binary
        lines = data.decode("utf-8", "replace").splitlines()
        for i, line in enumerate(lines):
            if not rx.search(line):
                continue
            matches += 1
            lo, hi = max(0, i - context), min(len(lines), i + context + 1)
            block = [f"{f}:{j + 1}{':' if j == i else '-'} {lines[j][:300]}" for j in range(lo, hi)]
            if context:
                block.append("--")
            size += sum(len(b) + 1 for b in block)
            out.extend(block)
            if matches >= limit or size > MAX_OUTPUT_CHARS:
                out.append(f"[cut off at {matches} matches: narrow path or glob, or raise max_results]")
                return "\n".join(out)
    if not matches:
        return f"No matches in {files} files."
    return "\n".join(out)


@mcp.tool()
def list_files(path: str = "", glob: str = "", max_results: int = 200) -> str:
    """List files in the tool's code repositories, its own files and this chat's folder (read-only). path: a folder
    to list (default: all of them). glob: a file name filter such as '*.java' or '**/*Report*.java'."""
    starts = _start(path)
    if isinstance(starts, str):
        return starts
    limit = max(1, min(max_results, 1000))
    found = []
    deadline = time.monotonic() + TIME_BUDGET_S
    for f in _files(starts, glob, _roots()):
        found.append(f)
        if len(found) >= limit or time.monotonic() > deadline:
            found.append(f"[cut off at {len(found)} files: narrow path or glob]")
            break
    return "\n".join(found) if found else "No files match."


# ---------- git, for tools allowed to change code (Unitool runs the commands; pushes need the user's approval) ----------

def _git(op: str, **payload) -> str:
    return _internal(f"/internal/git/{op}", payload, refused="Git refused")


@mcp.tool()
def git_start_branch(repo: str, branch: str, base: str = "") -> str:
    """Start a branch for code changes in this chat's own working copy of repo (./code/<repo>), from the latest base
    (the repo's usual branch by default). branch must be cr/<CR key>-<short-name>, e.g. cr/CR-5968-ageing-buckets.
    Then edit files under ./code/<repo> with Edit and Write."""
    return _git("start", repo=repo, branch=branch, base=base)


@mcp.tool()
def git_switch_branch(repo: str, branch: str) -> str:
    """Switch this chat's working copy of repo to another cr/ branch it created. Commit changes first."""
    return _git("switch", repo=repo, branch=branch)


@mcp.tool()
def git_status(repo: str) -> str:
    """The working copy's branch, its commits beyond the base, and uncommitted changes."""
    return _git("status", repo=repo)


@mcp.tool()
def git_diff(repo: str, committed: bool = False) -> str:
    """Uncommitted changes in the working copy, or (committed=true) everything on the branch since its base."""
    return _git("diff", repo=repo, committed=committed)


@mcp.tool()
def git_commit(repo: str, message: str, files: list[str] | None = None) -> str:
    """Commit changes in the working copy (all of them, or only files, paths relative to ./code/<repo>), authored as
    the user. Write a clear message: what changed and why, with the CR key."""
    return _git("commit", repo=repo, message=message, files=files or [])


@mcp.tool()
def git_request_push(repo: str) -> str:
    """Ask the user to approve pushing the working copy's branch to GitHub. They see the commits and files and push
    with one click. Nothing is pushed until they approve; call it once, after the last commit."""
    return _git("request-push", repo=repo)


# ---------- the uniware-oncall graph (allowed only for tools with oncall_graph) ----------

@mcp.tool()
def oncall_search(query: str, module: str = "", sub_module: str = "", tenant: str = "", limit: int = 5,
                  include_unconfirmed: bool = False) -> str:
    """Find similar issues from past Kapture tickets, with their causes, fixes and the tickets behind them. query: the
    symptom and any exact error text. tenant: ranks issues seen at that tenant higher; others still show. Issues with no
    known fix rank lower. Results are as of the last sync: read a ticket in Kapture before relying on it."""
    return _internal("/internal/oncall/search", {"query": query[:2000], "module": module, "sub_module": sub_module,
                                                 "tenant": tenant, "limit": max(1, min(limit, 10)),
                                                 "include_unconfirmed": include_unconfirmed})


@mcp.tool()
def oncall_get(issue_id: str) -> str:
    """Open one past issue in full, with every fix and ticket. issue_id: OCI-<n>, or a solution's OCS-<n>."""
    return _internal("/internal/oncall/get", {"issue_id": issue_id})


@mcp.tool()
def oncall_save(ticket_id: str, module: str, sub_module: str, issue: str, steps: str, symptoms: str = "",
                cause: str = "", who: str = "", tenant: str = "", ticket_date: str = "", ticket_status: str = "",
                issue_id: str = "", solution_id: str = "", force_new: bool = False) -> str:
    """Ask the user to save how a Kapture ticket was fixed, so similar tickets can find it. Read the ticket in this chat
    first. issue: a short general title, with no tenant or person. issue_id: add to an issue oncall_search returned;
    with solution_id too, add this ticket to that fix. If similar issues come back, call again with one of their ids, or
    with force_new=true when none is the same problem. ticket_status: exactly as Kapture shows it; until it is Complete
    the fix stays out of normal searches. Leave out names, contact details, amounts and credentials."""
    return _internal("/internal/oncall/save", {
        "ticket_id": ticket_id.strip(), "module": module, "sub_module": sub_module, "issue": issue, "steps": steps,
        "symptoms": symptoms, "cause": cause, "who": who, "tenant": tenant, "ticket_date": ticket_date,
        "ticket_status": ticket_status, "issue_id": issue_id, "solution_id": solution_id, "force_new": force_new})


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
