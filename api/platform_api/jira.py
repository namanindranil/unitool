"""Posting an approved comment under the user's own Jira account, and markdown → Jira wiki markup."""
from __future__ import annotations

import re

import requests

TIMEOUT = 30


def api_bases(site: str, cloud_id: str) -> list[str]:
    """Classic API tokens work against the site URL; tokens with scopes only through api.atlassian.com."""
    return [site, f"https://api.atlassian.com/ex/jira/{cloud_id}"]


def verify(site: str, email: str, token: str, cloud_id: str = "") -> dict:
    """Check the login and return which base URL it works with."""
    for base in api_bases(site, cloud_id) if cloud_id else [site]:
        r = requests.get(f"{base}/rest/api/2/myself", auth=(email, token), timeout=TIMEOUT,
                         headers={"Accept": "application/json"})
        if r.status_code in (401, 403, 404):
            continue
        r.raise_for_status()
        me = r.json()
        return {"accountId": me.get("accountId", ""), "displayName": me.get("displayName", ""), "base": base}
    raise ValueError("Jira rejected that email and API token" + (" (checked both a classic and a scoped token)" if cloud_id else "")
                     + ". Use your Atlassian account email and a token from id.atlassian.com; a scoped token needs at"
                     " least read:jira-user and write:jira-work.")


def post_comment(site: str, email: str, token: str, key: str, wiki_body: str, base: str = "") -> dict:
    r = requests.post(f"{base or site}/rest/api/2/issue/{key}/comment", auth=(email, token), timeout=TIMEOUT,
                      json={"body": wiki_body}, headers={"Accept": "application/json"})
    if r.status_code >= 400:
        raise RuntimeError(f"Jira returned {r.status_code}: {r.text[:300]}")
    data = r.json()
    return {"commentId": data.get("id"), "url": f"{site}/browse/{key}?focusedCommentId={data.get('id')}"}


_INLINE = [
    (re.compile(r"`([^`]+)`"), r"{{\1}}"),
    (re.compile(r"\*\*(.+?)\*\*"), r"*\1*"),
    (re.compile(r"(?<![\w*])_(.+?)_(?![\w*])"), r"_\1_"),
    (re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)"), r"[\1|\2]"),
]


def _inline(text: str) -> str:
    # Protect code spans first so their content is not reformatted.
    parts = re.split(r"(`[^`]+`)", text)
    out = []
    for p in parts:
        if p.startswith("`") and p.endswith("`") and len(p) > 1:
            out.append("{{" + p[1:-1] + "}}")
            continue
        for rx, rep in _INLINE[1:]:
            p = rx.sub(rep, p)
        out.append(p)
    return "".join(out)


def _cells(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in re.split(r"(?<!\\)\|", line)]


def md_to_wiki(md: str) -> str:
    """Convert the markdown skills write (headings, bold, lists, tables, code, links, rules) to Jira wiki markup."""
    lines = md.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    i = 0
    in_code = False
    while i < len(lines):
        line = lines[i]
        fence = re.match(r"^\s*```(\w*)\s*$", line)
        if fence:
            if not in_code:
                lang = fence.group(1)
                out.append("{code:" + lang + "}" if lang else "{code}")
            else:
                out.append("{code}")
            in_code = not in_code
            i += 1
            continue
        if in_code:
            out.append(line)
            i += 1
            continue
        # Table: header row followed by a separator row.
        if line.strip().startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|?\s*:?-{2,}", lines[i + 1]):
            out.append("||" + "||".join(_inline(c) for c in _cells(line)) + "||")
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                out.append("|" + "|".join(_inline(c) or " " for c in _cells(lines[i])) + "|")
                i += 1
            continue
        h = re.match(r"^(#{1,6})\s+(.*)$", line)
        if h:
            out.append(f"h{len(h.group(1))}. {_inline(h.group(2))}")
        elif re.match(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$", line):
            out.append("----")
        elif re.match(r"^(\s*)[-*+]\s+", line):
            m = re.match(r"^(\s*)[-*+]\s+(.*)$", line)
            assert m is not None
            depth = len(m.group(1).replace("\t", "  ")) // 2 + 1
            out.append("*" * depth + " " + _inline(m.group(2)))
        elif re.match(r"^(\s*)\d+[.)]\s+", line):
            m = re.match(r"^(\s*)\d+[.)]\s+(.*)$", line)
            assert m is not None
            depth = len(m.group(1).replace("\t", "  ")) // 2 + 1
            out.append("#" * depth + " " + _inline(m.group(2)))
        elif line.startswith(">"):
            out.append("bq. " + _inline(line.lstrip("> ")))
        else:
            out.append(_inline(line))
        i += 1
    if in_code:
        out.append("{code}")
    return "\n".join(out)
