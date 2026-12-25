"""PreToolUse hook: plain code that decides what an agent may do outside its plain read tools.
Usage: python -I guard.py bash|mysql_connect|mysql_query|unitrail_query   (tool call JSON on stdin)
Env: PLATFORM_PY, PLATFORM_CONVERT, PLATFORM_ATTACHMENTS (1/0)."""
from __future__ import annotations

import json
import os
import re
import sys

SAFE_NAME = r"[A-Za-z0-9._ ()+-]+"
READ_SQL = re.compile(r"^\s*(\(\s*)*(select|with|explain|show|describe|desc)\b", re.IGNORECASE)
LOGQL_STRING = re.compile(r'"(?:[^"\\]|\\.)*"|`[^`]*`')
WRITE_WORDS = re.compile(r"\b(insert|update|delete|replace|merge|create|alter|drop|truncate|rename|grant|revoke|"
                         r"call|load|lock|unlock|set|handler|do|into\s+outfile|into\s+dumpfile)\b", re.IGNORECASE)


def deny(reason: str) -> None:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                             "permissionDecisionReason": f"platform guard: {reason}"}}))
    sys.exit(0)


def check_bash(command: str) -> None:
    if os.environ.get("PLATFORM_ATTACHMENTS") != "1":
        deny("shell commands are not available for this skill")
    py, conv = re.escape(os.environ["PLATFORM_PY"]), re.escape(os.environ["PLATFORM_CONVERT"])
    download = (rf"curl --location '(https://api\.media\.atlassian\.com/file/[A-Za-z0-9-]+/binary\?[^'\s]+)'"
                rf" --output '\./input/attachments/({SAFE_NAME})'")
    convert = rf"{py} -I {conv} '\./input/attachments/({SAFE_NAME})'"
    for pattern in (download, convert):
        m = re.fullmatch(pattern, command.strip())
        if m and ".." not in m.group(m.lastindex or 0):
            return
    deny("only the attachment download command returned by downloadJiraIssueAttachment and the converter "
         "command from input/context.md may run")


def strip_sql_literals(sql: str) -> str:
    sql = re.sub(r"'(?:[^'\\]|\\.)*'", "''", sql)
    sql = re.sub(r'"(?:[^"\\]|\\.)*"', '""', sql)
    sql = re.sub(r"`[^`]*`", "``", sql)
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    return re.sub(r"(--|#)[^\n]*", " ", sql)


def check_mysql_query(ti: dict) -> None:
    sql = str(ti.get("sql") or ti.get("query") or "")
    bare = strip_sql_literals(sql)
    statements = [x for x in bare.split(";") if x.strip()]
    if len(statements) != 1:
        deny("run exactly one statement per call")
    if not READ_SQL.match(statements[0]) or WRITE_WORDS.search(statements[0]):
        deny("replicas are read-only: only SELECT, WITH, EXPLAIN, SHOW or DESCRIBE")


def check_mysql_connect(ti: dict) -> None:
    opts = ti.get("options") or {}
    if opts.get("readOnly") is False or str(opts.get("readOnly")).lower() == "false":
        deny("connections must stay read-only")
    if ti.get("ssh") or ti.get("mysql") or ti.get("catalogPath"):
        deny("connect by serverName from the catalog only; custom hosts, credentials and catalogs are not allowed")
    if not ti.get("serverName"):
        deny("serverName is required (the Server from intake)")


def names_tenant(query: str, tenant: str) -> bool:
    """Whether a LogQL query reads one log stream selector, and that selector is pinned to this tenant's log file."""
    strings: list[str] = []

    def keep(m: re.Match[str]) -> str:
        strings.append(m.group(0)[1:-1])
        return f"<{len(strings) - 1}>"
    if "<" in re.sub(LOGQL_STRING, "", query).replace("<=", "").replace("< ", ""):
        return False                                       # would be confused with the placeholders below
    bare = re.sub(LOGQL_STRING, keep, query)
    if re.search(r"[\"`#]", bare) or bare.count("{") != 1:   # unclosed text, a comment, or a second selector
        return False
    selector = re.search(r"\{([^{}]*)\}", bare)
    pins = [re.fullmatch(r"\s*filename\s*=\s*<(\d+)>\s*", x) for x in selector.group(1).split(",")] if selector else []
    return any(m and strings[int(m.group(1))] == f"{tenant}.log" for m in pins)


def check_unitrail_query(ti: dict) -> None:
    tenant = str(ti.get("tenant") or "").strip().removesuffix(".log")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{2,60}", tenant):
        deny("name one tenant code in `tenant` before searching logs; ask the user if you do not know it")
    if ti.get("filename") and ti["filename"] != f"{tenant}.log":
        deny(f"filename must be {tenant}.log, the log of the tenant you named")
    for key in ("pod_name", "server"):
        if ti.get(key) and not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", str(ti[key])):
            deny(f"{key} must be a plain name")
    if "`" in str(ti.get("search") or ""):
        deny("search is plain text and cannot contain a backtick")
    if ti.get("query") and not names_tenant(str(ti["query"]), tenant):
        deny(f'a LogQL query must have one selector, with filename="{tenant}.log" in it')


def main() -> None:
    mode = sys.argv[1]
    ti = (json.load(sys.stdin).get("tool_input") or {})
    {"bash": lambda: check_bash(str(ti.get("command", ""))),
     "mysql_query": lambda: check_mysql_query(ti),
     "mysql_connect": lambda: check_mysql_connect(ti),
     "unitrail_query": lambda: check_unitrail_query(ti)}.get(mode, lambda: deny(f"unknown mode {mode}"))()


if __name__ == "__main__":
    main()
