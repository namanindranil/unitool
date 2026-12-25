"""Platform knowledge graph: notes, facts with sources, links. Admins see it; skill runs read and add to it.

Save rules (enforced here, not by the model):
- code facts: cite repo:path:line plus an anchor (identifier) that exists near that line in the shared clone -> saved,
  replacing the earlier fact for the same file and anchor.
- business facts: cite a Jira key (CR-5840, optionally #comment-id) or Kapture ticket (UC958633) that this chat
  actually read -> saved, so a stakeholder can always see it on the ticket.
- tenant facts: only the tenant -> server mapping, with a server from the replica catalog and a ticket the chat read.
- anything that looks like personal data, credentials or money figures is rejected.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from platform_api.db import KbFact, KbLink, KbNote, RunEvent, User, now

NOTE_TYPES = {"code_component", "table", "setting", "flow", "lesson", "ticket", "incident_pattern", "tenant", "domain",
              "server", "runbook", "topic", "doc"}
CODE_NOTE_TYPES = {"code_component", "table", "setting", "flow", "lesson"}
BUSINESS_NOTE_TYPES = {"ticket", "incident_pattern", "lesson", "flow", "setting", "code_component", "runbook", "domain"}
JIRA_KEY = re.compile(r"\b([A-Z][A-Z0-9]{1,9}-\d{1,7})\b")
KAPTURE_ID = re.compile(r"\b(UC\d{4,9})\b")
SENSITIVE = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "an email address"),
    (re.compile(r"(?<!\d)[6-9]\d{9}(?!\d)"), "a phone number"),
    (re.compile(r"(₹|\bINR\b|\bRs\.?\s?\d|\$\s?\d|\bMRR\b|\blakhs?\b|\blacs?\b|\bcrores?\b|per month|/month)", re.I),
     "a money figure"),
    (re.compile(r"\b(password|passwd|secret|api[_ -]?key|bearer|token\s*[:=])", re.I), "a credential"),
]
MAX_FACT = 600
IN_MAIN_GRAPH = KbNote.slug.not_like("oncall/%")       # the uniware-oncall graph stays apart: see oncall_graph.py


class KbReject(ValueError):
    pass


def _iso(dt) -> str | None:
    """Stored in UTC; SQLite drops the zone on read, so label it."""
    from datetime import timezone
    if dt is None:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).isoformat()


@dataclass
class RunCtx:
    run_id: str
    user_id: int
    conversation_id: str
    skill_id: str
    repos: dict = field(default_factory=dict)          # name -> Repo (path)
    catalog: set = field(default_factory=set)          # replica server names


def slugify(note_type: str, title: str) -> str:
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", title.strip()).strip("-")[:150] or "untitled"
    return f"{note_type}/{base}"


def get_note(db: Session, title_or_slug: str) -> KbNote | None:
    t = title_or_slug.strip()
    return db.scalar(select(KbNote).where(or_(KbNote.slug == t, KbNote.title.ilike(t)), IN_MAIN_GRAPH, KbNote.archived == False))  # noqa: E712


def upsert_note(db: Session, note_type: str, title: str, summary: str = "", body: str = "") -> KbNote:
    if note_type not in NOTE_TYPES:
        raise KbReject(f"unknown note type {note_type!r}; use one of {sorted(NOTE_TYPES)}")
    slug = slugify(note_type, title)
    note = db.scalar(select(KbNote).where(KbNote.slug == slug))
    if note is None:
        note = KbNote(slug=slug, title=title.strip()[:200], type=note_type, summary=summary.strip(), body=body)
        db.add(note)
        db.flush()
    else:
        note.archived = False
        if summary and not note.summary:
            note.summary = summary.strip()
        if body:
            note.body = body
        note.updated_at = now()
    return note


def link(db: Session, a: KbNote, b: KbNote, rel: str = "related") -> None:
    if a.id == b.id:
        return
    lo, hi = sorted([a.id, b.id])
    if db.get(KbLink, (lo, hi)) is None:
        db.add(KbLink(from_id=lo, to_id=hi, rel=rel))


def ticket_note(db: Session, key: str) -> KbNote:
    return upsert_note(db, "ticket", key)


def check_sensitive(value: str) -> None:
    for rx, what in SENSITIVE:
        if rx.search(value):
            raise KbReject(f"looks like it contains {what}; the knowledge base keeps structural facts only")


def conversation_refs(db: Session, conversation_id: str) -> set[str]:
    """Jira keys and Kapture ids this chat actually read (from the recorded tool steps)."""
    refs: set[str] = set()
    for (payload,) in db.execute(select(RunEvent.payload).where(RunEvent.conversation_id == conversation_id,
                                                                RunEvent.kind == "step")):
        refs.update((payload or {}).get("refs") or [])
    return refs


def _resolve_code_source(source: str, ctx: RunCtx) -> tuple[str, Path, str, int]:
    parts = source.strip().split(":")
    if len(parts) == 3:
        repo, path, line = parts
    elif len(parts) == 2:
        repo, (path, line) = (next(iter(ctx.repos), ""), parts)
    else:
        raise KbReject("code source must look like uniware:UniwareServices/src/.../X.java:120")
    if repo not in ctx.repos:
        raise KbReject(f"unknown repo {repo!r}; this skill can cite {sorted(ctx.repos)}")
    if ".." in path or path.startswith("/"):
        raise KbReject("use a path relative to the repo root")
    root = Path(ctx.repos[repo].path)
    file = root / path
    if not file.is_file():
        raise KbReject(f"{path} does not exist in {repo}")
    try:
        lineno = int(line)
    except ValueError as exc:
        raise KbReject("line must be a number") from exc
    return repo, file, path, lineno


def anchor_ok(file: Path, lineno: int, anchor: str, window: int = 40) -> bool:
    try:
        lines = file.read_text(errors="ignore").splitlines()
    except OSError:
        return False
    lo, hi = max(0, lineno - 1 - window), min(len(lines), lineno + window)
    return any(anchor in ln for ln in lines[lo:hi])


def _git_head(root: Path) -> str:
    head = root / ".git" / "HEAD"
    try:
        ref = head.read_text().strip()
        if ref.startswith("ref:"):
            return (root / ".git" / ref[5:].strip()).read_text().strip()[:12]
        return ref[:12]
    except OSError:
        return ""


USER_SOURCES = {"user", "chat", "the user"}


def stated_by_user(source: str) -> bool:
    return source.strip().lower() in USER_SOURCES


def propose(db: Session, ctx: RunCtx, *, note_type: str, note_title: str, fact: str = "", source: str = "",
            anchor: str = "", links: list[str] | None = None, tenant: str = "", server: str = "",
            confirmed_by: User | None = None) -> dict:
    """Apply the save rules. Returns {"status": "saved"|"updated", "note": slug, "message": ...} or raises KbReject.
    confirmed_by: the person who confirmed a fact they stated in the chat (source "user"); it is then saved as stated
    by them instead of needing a ticket."""
    note_type, note_title, source = note_type.strip(), note_title.strip(), source.strip()
    by_user = confirmed_by is not None and stated_by_user(source)
    if confirmed_by is not None and by_user:
        source = f"stated by {confirmed_by.email} in chat {ctx.conversation_id}"
    if not note_title:
        raise KbReject("note_title is required")

    # --- tenant facts: only the server mapping
    if note_type == "tenant":
        tenant = (tenant or note_title).strip().lower()
        if not re.fullmatch(r"[a-z0-9_]{2,60}", tenant):
            raise KbReject("tenant must be the lowercase tenant code")
        if not server or (ctx.catalog and server not in ctx.catalog):
            raise KbReject("server must be a serverName from the replica catalog")
        ref = "" if by_user else _ticket_ref(source)
        if not by_user and ref not in conversation_refs(db, ctx.conversation_id):
            raise KbReject(f"{source or 'the source'} was not read in this chat; cite the ticket that states the server")
        note = upsert_note(db, "tenant", tenant, summary=f"Tenant {tenant}")
        for old in db.scalars(select(KbFact).where(KbFact.note_id == note.id, KbFact.kind == "tenant_server",
                                                   KbFact.status == "active")):
            if old.text == f"Server: {server}":
                old.verified_at = now()
                db.flush()
                return {"status": "unchanged", "note": note.slug, "message": f"{tenant} is already mapped to {server}"}
            old.status = "superseded"
        db.add(KbFact(note_id=note.id, kind="tenant_server", text=f"Server: {server}",
                      source_type="user" if by_user else _ticket_type(ref), source_ref=source[:300], status="active",
                      run_id=ctx.run_id, user_id=ctx.user_id, skill_id=ctx.skill_id, verified_at=now()))
        srv = upsert_note(db, "server", server)
        link(db, note, srv, "runs_on")
        if ref:
            link(db, note, ticket_note(db, ref), "source")
        note.updated_at = now()
        db.flush()
        return {"status": "saved", "note": note.slug, "message": f"saved: {tenant} runs on {server}"}

    fact = fact.strip()
    if not (10 <= len(fact) <= MAX_FACT):
        raise KbReject(f"fact must be 10 to {MAX_FACT} characters")
    check_sensitive(fact + " " + note_title)

    # --- code facts
    if re.search(r"\.\w{1,6}:\d+$", source) or source.count(":") == 2:
        if note_type not in CODE_NOTE_TYPES:
            raise KbReject(f"code facts go on notes of type {sorted(CODE_NOTE_TYPES)}")
        repo, file, path, lineno = _resolve_code_source(source, ctx)
        anchor = anchor.strip()
        if len(anchor) < 3:
            raise KbReject("anchor is required: an identifier (method, class, column) on or near the cited line")
        if not anchor_ok(file, lineno, anchor):
            raise KbReject(f"anchor {anchor!r} is not within 40 lines of {path}:{lineno}")
        note = upsert_note(db, note_type, note_title)
        status = "saved"
        for old in db.scalars(select(KbFact).where(KbFact.note_id == note.id, KbFact.kind == "code",
                                                   KbFact.status.in_(["active", "stale"]), KbFact.repo == repo,
                                                   KbFact.anchor == anchor)):
            if old.source_ref.rsplit(":", 1)[0].endswith(path):
                old.status, status = "superseded", "updated"
        db.add(KbFact(note_id=note.id, kind="code", text=fact, source_type="code", source_ref=f"{repo}:{path}:{lineno}",
                      repo=repo, commit_sha=_git_head(Path(ctx.repos[repo].path)), anchor=anchor, status="active",
                      run_id=ctx.run_id, user_id=ctx.user_id, skill_id=ctx.skill_id, verified_at=now()))

    # --- business facts: must be on a ticket this chat read
    else:
        ref = "" if by_user else _ticket_ref(source)
        if not ref and not by_user:
            raise KbReject("business facts must cite a Jira key (CR-5840) or Kapture ticket (UC958633); "
                           "code facts cite repo:path:line; facts the user told you cite source 'user'")
        if ref and ref not in conversation_refs(db, ctx.conversation_id):
            raise KbReject(f"{ref} was not read in this chat; read it first so the fact is checked against the ticket")
        if note_type not in BUSINESS_NOTE_TYPES:
            raise KbReject(f"business facts go on notes of type {sorted(BUSINESS_NOTE_TYPES)}")
        note = upsert_note(db, note_type, note_title)
        status = "saved"
        if any(f.text == fact for f in db.scalars(select(KbFact).where(KbFact.note_id == note.id,
                                                                         KbFact.status == "active"))):
            return {"status": "unchanged", "note": note.slug, "message": "already known"}
        db.add(KbFact(note_id=note.id, kind="business", text=fact, source_type="user" if by_user else _ticket_type(ref),
                      source_ref=source[:300], status="active", run_id=ctx.run_id, user_id=ctx.user_id,
                      skill_id=ctx.skill_id, verified_at=now()))
        if ref and note.type != "ticket":
            link(db, note, ticket_note(db, ref), "source")

    for t in (links or [])[:8]:
        other = get_note(db, t)
        if other is None and (JIRA_KEY.fullmatch(t.strip()) or KAPTURE_ID.fullmatch(t.strip())):
            other = ticket_note(db, t.strip())
        if other is not None:
            link(db, note, other)
    note.updated_at = now()
    db.flush()
    index_note(db, note)
    return {"status": status, "note": note.slug, "message": f"{status} on {note.title}"}


def _ticket_ref(source: str) -> str:
    m = KAPTURE_ID.search(source or "") or JIRA_KEY.search(source or "")
    return m.group(1) if m else ""


def _ticket_type(ref: str) -> str:
    return "kapture" if ref.startswith("UC") else "jira"


# ---------- search: SQLite FTS5 (pilot, tests) or Postgres full-text (kb_search, from migration 0002) ----------

def _is_sqlite(db: Session) -> bool:
    return db.get_bind().dialect.name == "sqlite"


def ensure_index(db: Session) -> None:
    """Create the SQLite FTS table if needed, and rebuild the index when it is empty but notes exist (for example
    right after copying a database to Postgres)."""
    if _is_sqlite(db):
        db.execute(text("CREATE VIRTUAL TABLE IF NOT EXISTS kb_fts USING fts5(slug UNINDEXED, title, content, "
                        "tokenize='unicode61 tokenchars ''_-''')"))
        db.commit()
    count_sql = "SELECT count(*) FROM kb_fts" if _is_sqlite(db) else "SELECT count(*) FROM kb_search"
    indexed = db.execute(text(count_sql)).scalar() or 0
    if not indexed and db.scalar(select(func.count()).select_from(KbNote)):
        reindex_all(db)


def reindex_all(db: Session) -> int:
    notes = db.scalars(select(KbNote)).all()
    for n in notes:
        index_note(db, n)
    db.commit()
    return len(notes)


def index_note(db: Session, note: KbNote) -> None:
    if note.type.startswith("oncall_") and note.type != "oncall_issue":
        return                                          # found through their issue
    facts = " ".join(f.text + " " + f.source_ref + " " + f.anchor for f in db.scalars(
        select(KbFact).where(KbFact.note_id == note.id, KbFact.status.in_(["active", "stale"]))))
    params = {"s": note.slug, "t": note.title,
              "c": f"{note.summary} {note.body[:40000 if note.type == 'doc' else 4000]} {facts}"}
    if note.type == "oncall_issue":
        from platform_api import oncall_graph
        params["c"] = oncall_graph.index_text(db, note)
    if _is_sqlite(db):
        db.execute(text("DELETE FROM kb_fts WHERE slug = :s"), {"s": note.slug})
        db.execute(text("INSERT INTO kb_fts(slug, title, content) VALUES (:s, :t, :c)"), params)
    else:
        db.execute(text("INSERT INTO kb_search (slug, title, content) VALUES (:s, :t, :c) "
                        "ON CONFLICT (slug) DO UPDATE SET title = EXCLUDED.title, content = EXCLUDED.content"), params)


# Postgres queries are fixed text with bound parameters only. Rank weights are for D, C, B, A: the title (A) counts
# five times the body (B), as bm25(0, 5, 1) does on SQLite.
# Any word matches: websearch_to_tsquery reads "a or b or c" and never fails on odd input.
_PG_SEARCH = ("SELECT slug FROM kb_search, websearch_to_tsquery('simple', :q) AS q WHERE tsv @@ q "
              "AND slug NOT LIKE 'oncall/%' "
              "ORDER BY ts_rank('{0.1, 0.2, 0.2, 1.0}'::float4[], tsv, q) DESC LIMIT :n")
# Every word as a prefix, all required, with a highlighted snippet.
_PG_ADMIN_SEARCH = ("SELECT slug, ts_headline('simple', content, q, :opts) FROM kb_search, "
                    "to_tsquery('simple', :p) AS q WHERE tsv @@ q "
                    "ORDER BY ts_rank('{0.1, 0.2, 0.2, 1.0}'::float4[], tsv, q) DESC LIMIT :n")


def search(db: Session, query: str, limit: int = 5, types: list[str] | None = None) -> list[KbNote]:
    words = [w for w in re.findall(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", query) if len(w) > 1][:12]
    if not words:
        return []
    if _is_sqlite(db):
        match = " OR ".join('"' + w.replace('"', "") + '"' for w in words)
        rows = db.execute(text("SELECT slug FROM kb_fts WHERE kb_fts MATCH :m AND slug NOT LIKE 'oncall/%' "
                               "ORDER BY bm25(kb_fts, 0, 5.0, 1.0) LIMIT :n"), {"m": match, "n": limit * 3}).all()
        slugs = [r[0] for r in rows]
        notes = {n.slug: n for n in db.scalars(select(KbNote).where(KbNote.slug.in_(slugs), KbNote.archived == False))}  # noqa: E712
        out = [notes[s] for s in slugs if s in notes]
    else:
        rows = db.execute(text(_PG_SEARCH), {"q": " or ".join(words), "n": limit * 3}).all()
        slugs = [r[0] for r in rows]
        notes = {n.slug: n for n in db.scalars(select(KbNote).where(KbNote.slug.in_(slugs), KbNote.archived == False))}  # noqa: E712
        out = [notes[s] for s in slugs if s in notes]
    if types:
        out = [n for n in out if n.type in types]
    return out[:limit]


def neighbours(db: Session, note: KbNote) -> list[KbNote]:
    ids = [r.to_id if r.from_id == note.id else r.from_id for r in db.scalars(
        select(KbLink).where(or_(KbLink.from_id == note.id, KbLink.to_id == note.id)))]
    return list(db.scalars(select(KbNote).where(KbNote.id.in_(ids), KbNote.archived == False))) if ids else []  # noqa: E712


def render(db: Session, note: KbNote, max_facts: int = 8, body_chars: int = 600) -> str:
    facts = db.scalars(select(KbFact).where(KbFact.note_id == note.id, KbFact.status.in_(["active", "stale"]))
                       .order_by(KbFact.created_at.desc()).limit(max_facts)).all()
    lines = [f"### {note.title} ({note.type})"]
    if note.summary:
        lines.append(note.summary)
    if note.body and body_chars:
        lines.append(note.body[:body_chars] + ("…" if len(note.body) > body_chars else ""))
    for f in facts:
        flag = " [STALE: cited code changed, re-check]" if f.status == "stale" else ""
        sha = f"@{f.commit_sha[:8]}" if f.commit_sha else ""
        lines.append(f"- {f.text} (source: {f.source_ref}{sha}){flag}")
    links = neighbours(db, note)
    if links:
        lines.append("Links: " + ", ".join(f"[[{n.title}]]" for n in links[:12]))
    return "\n".join(lines)


def prefetch(db: Session, text_: str, max_chars: int = 5000) -> str:
    """Notes for the tickets, tenants and code names a turn mentions, for the run's 'Known context'."""
    keys = set(JIRA_KEY.findall(text_)) | set(KAPTURE_ID.findall(text_))
    words = set(re.findall(r"\b[a-z][a-z0-9_]{2,40}\b", text_.lower())) | set(re.findall(r"\b[A-Z][A-Za-z0-9]{5,60}\b", text_))
    found: list[KbNote] = []
    for k in keys:
        n = get_note(db, k)
        if n:
            found.append(n)
    if words:
        found += list(db.scalars(select(KbNote).where(KbNote.archived == False,  # noqa: E712
                                                      KbNote.type.in_(["tenant", "code_component", "table"]),
                                                      KbNote.title.in_(list(words)))))
    seen, chunks, size = set(), [], 0
    for n in found + [nb for f in found for nb in neighbours(db, f)]:
        if n.id in seen:
            continue
        seen.add(n.id)
        block = render(db, n, max_facts=6, body_chars=300)
        if size + len(block) > max_chars:
            break
        chunks.append(block)
        size += len(block)
    return "\n\n".join(chunks)


# ---------- maintenance ----------

def recheck_code_facts(db: Session, repos: dict) -> dict:
    counts = {"checked": 0, "active": 0, "stale": 0}
    for f in db.scalars(select(KbFact).where(KbFact.kind == "code", KbFact.status.in_(["active", "stale"]))):
        repo = repos.get(f.repo)
        try:
            _, path, line = f.source_ref.split(":")
            ok = repo is not None and anchor_ok(Path(repo.path) / path, int(line), f.anchor)
        except ValueError:
            ok = False
        f.status = "active" if ok else "stale"
        f.verified_at = now()
        counts["checked"] += 1
        counts[f.status] += 1
    db.commit()
    return counts


def graph(db: Session) -> dict:
    notes = db.scalars(select(KbNote).where(KbNote.archived == False)).all()  # noqa: E712
    counts: dict[int, dict] = {}
    for f in db.scalars(select(KbFact).where(KbFact.status.in_(["active", "stale"]))):
        c = counts.setdefault(f.note_id, {"facts": 0, "stale": 0})
        c["facts"] += 1
        c["stale"] += f.status == "stale"
    ids = {n.id for n in notes}
    edges = [{"source": lk.from_id, "target": lk.to_id, "rel": lk.rel} for lk in db.scalars(select(KbLink))
             if lk.from_id in ids and lk.to_id in ids]
    return {"nodes": [{"id": n.id, "slug": n.slug, "title": n.title, "type": n.type, **counts.get(n.id, {"facts": 0, "stale": 0}),
                       "updatedAt": _iso(n.updated_at)} for n in notes],
            "edges": edges}


def note_detail(db: Session, note: KbNote) -> dict:
    facts = db.scalars(select(KbFact).where(KbFact.note_id == note.id).order_by(KbFact.created_at.desc())).all()
    return {"id": note.id, "slug": note.slug, "title": note.title, "type": note.type, "summary": note.summary,
            "body": note.body, "updatedAt": _iso(note.updated_at),
            "links": [{"id": n.id, "slug": n.slug, "title": n.title, "type": n.type} for n in neighbours(db, note)],
            "facts": [{"id": f.id, "kind": f.kind, "text": f.text, "sourceType": f.source_type, "sourceRef": f.source_ref,
                       "commit": f.commit_sha, "anchor": f.anchor, "status": f.status, "runId": f.run_id,
                       "userId": f.user_id, "skillId": f.skill_id,
                       "createdAt": _iso(f.created_at)} for f in facts]}


# ---------- export ----------

def _md_name(note: KbNote) -> str:
    return re.sub(r"[\\/:*?\"<>|]", "_", note.title) + ".md"


def note_markdown(db: Session, n: KbNote) -> str:
    """One note as an Obsidian-style markdown file (frontmatter, summary, body, live facts, links)."""
    facts = db.scalars(select(KbFact).where(KbFact.note_id == n.id, KbFact.status.in_(["active", "stale"]))).all()
    md = ["---", f"type: {n.type}", f"slug: {n.slug}", f"updated: {n.updated_at.isoformat() if n.updated_at else ''}",
          f"tags: [{n.type}]", "---", "", f"# {n.title}", ""]
    if n.summary:
        md += [n.summary, ""]
    if n.body:
        md += [n.body, ""]
    if facts:
        md += ["## Facts", ""]
        for f in facts:
            sha = f" @{f.commit_sha[:8]}" if f.commit_sha else ""
            md.append(f"- {f.text} — *{f.source_type}: {f.source_ref}{sha}*" + (" **(stale)**" if f.status == "stale" else ""))
        md.append("")
    links = neighbours(db, n)
    if links:
        md += ["## Links", "", *[f"- [[{x.title}]]" for x in links], ""]
    return "\n".join(md)


def export_vault(db: Session) -> bytes:
    """The main graph only: a vault names files by title, and on-call titles repeat (every module has an "Other")."""
    notes = db.scalars(select(KbNote).where(IN_MAIN_GRAPH, KbNote.archived == False)).all()  # noqa: E712
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        index = ["# Unitool knowledge", ""]
        for n in sorted(notes, key=lambda x: (x.type, x.title.lower())):
            z.writestr(f"{n.type}/{_md_name(n)}", note_markdown(db, n))
            index.append(f"- [[{n.title}]] ({n.type})")
        z.writestr("index.md", "\n".join(index) + "\n")
    return buf.getvalue()


HL_START, HL_END = "\u0002", "\u0003"     # snippet highlight markers; the UI turns them into <mark>


def admin_search(db: Session, query: str, limit: int = 20) -> list[dict]:
    """Admin graph search: title matches first, then full-text matches on summary, body and facts (with a snippet)."""
    q = query.strip()
    if not q:
        return []
    hits: list[dict] = []
    seen: set[int] = set()

    def add(n: KbNote, where: str, snippet: str = "") -> None:
        if n.id not in seen and len(hits) < limit:
            seen.add(n.id)
            hits.append({"id": n.id, "slug": n.slug, "title": n.title, "type": n.type, "match": where, "snippet": snippet})

    like = "%" + q.replace("\\", "").replace("%", "").replace("_", "\\_") + "%"
    titled = db.scalars(select(KbNote).where(KbNote.archived == False, KbNote.title.ilike(like, escape="\\"))  # noqa: E712
                        .limit(limit * 3)).all()
    for n in sorted(titled, key=lambda n: (not n.title.lower().startswith(q.lower()), len(n.title))):
        add(n, "title")
    words = [w for w in re.findall(r"[A-Za-z0-9_]+", q) if w][:8]
    if len(hits) < limit and words:
        try:
            if _is_sqlite(db):
                match = " AND ".join('"' + w + '"*' for w in words)
                rows = db.execute(text("SELECT slug, snippet(kb_fts, 2, :a, :b, '…', 14) FROM kb_fts "
                                       "WHERE kb_fts MATCH :m ORDER BY bm25(kb_fts, 0, 5.0, 1.0) LIMIT :n"),
                                  {"a": HL_START, "b": HL_END, "m": match, "n": limit * 3}).all()
            else:
                # Every word as a prefix, all required. Words are [A-Za-z0-9_]+ only, so to_tsquery cannot choke.
                prefix = " & ".join(w.lower() + ":*" for w in words)
                opts = f"StartSel={HL_START}, StopSel={HL_END}, MaxWords=14, MinWords=4, MaxFragments=1"
                rows = db.execute(text(_PG_ADMIN_SEARCH), {"opts": opts, "p": prefix, "n": limit * 3}).all()
        except Exception:  # noqa: BLE001 - an odd query the index cannot parse: title matches are enough
            db.rollback()
            rows = []
        notes = {n.slug: n for n in db.scalars(select(KbNote).where(KbNote.slug.in_([r[0] for r in rows]),
                                                                    KbNote.archived == False))}  # noqa: E712
        for slug, snip in rows:
            if slug in notes:
                add(notes[slug], "content", " ".join(snip.split())[:300])
    return hits


def export_graphml(db: Session) -> str:
    g = graph(db)
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
           '<key id="title" for="node" attr.name="title" attr.type="string"/>',
           '<key id="type" for="node" attr.name="type" attr.type="string"/>',
           '<key id="facts" for="node" attr.name="facts" attr.type="int"/>',
           '<key id="rel" for="edge" attr.name="rel" attr.type="string"/>',
           '<graph edgedefault="undirected">']
    for n in g["nodes"]:
        out.append(f'<node id="n{n["id"]}"><data key="title">{escape(n["title"])}</data>'
                   f'<data key="type">{n["type"]}</data><data key="facts">{n["facts"]}</data></node>')
    for i, e in enumerate(g["edges"]):
        out.append(f'<edge id="e{i}" source="n{e["source"]}" target="n{e["target"]}"><data key="rel">{e["rel"]}</data></edge>')
    out += ["</graph>", "</graphml>"]
    return "\n".join(out)


# ---------- seed import ----------

def import_seed(db: Session, sonic_skill: Path | None, oncall_dir: Path | None) -> dict:
    counts = {"notes": 0, "facts": 0}

    def add_fact(note: KbNote, text_: str, ref: str) -> None:
        if not db.scalar(select(KbFact).where(KbFact.note_id == note.id, KbFact.text == text_)):
            db.add(KbFact(note_id=note.id, kind="seed", text=text_, source_type="seed", source_ref=ref, status="active",
                          verified_at=now()))
            counts["facts"] += 1

    before = db.scalar(text("SELECT count(*) FROM kb_notes")) or 0

    # 1) sonic lessons log -> facts on each CR's ticket note (or the hub note)
    if sonic_skill and sonic_skill.is_file():
        hub = upsert_note(db, "lesson", "Sonic lessons log", summary="Lessons learned while solutioning CRs with sonic.")
        txt = sonic_skill.read_text()
        section = txt.split("## Lessons log", 1)[1] if "## Lessons log" in txt else ""
        for line in section.splitlines():
            line = line.strip()
            if not line.startswith("- "):
                continue
            body = line[2:]
            keys = JIRA_KEY.findall(body)
            target = hub
            if keys:
                target = ticket_note(db, keys[0])
                link(db, hub, target, "lesson")
            add_fact(target, body, "seed: sonic/SKILL.md lessons log")

    if oncall_dir and oncall_dir.is_dir():
        psd = oncall_dir / "production-server-debug"
        # 2) domain map -> module notes linked to services and tables
        dm = psd / "shared" / "domain-map.md"
        if dm.is_file():
            for row in dm.read_text().splitlines():
                cells = [c.strip() for c in row.strip().strip("|").split("|")]
                if len(cells) != 5 or cells[0] in ("Module", "") or set(cells[0]) <= set("-"):
                    continue
                module, apis, services, tables, failures = cells
                n = upsert_note(db, "domain", module, summary=f"Entry points: {apis}. Common failure modes: {failures}.")
                add_fact(n, f"Key services: {services}", "seed: on-call shared/domain-map.md")
                add_fact(n, f"Key tables: {tables}", "seed: on-call shared/domain-map.md")
                for svc in re.findall(r"`([A-Za-z][A-Za-z0-9_]{3,})`", services):
                    link(db, n, upsert_note(db, "code_component", svc), "uses")
                for tbl in re.findall(r"`([a-z][a-z0-9_]{2,})`", tables):
                    link(db, n, upsert_note(db, "table", tbl), "uses")
        # 3) RCA docs -> incident notes linked to tenant, server and Kapture ticket
        for rca in sorted((psd / "rca").glob("*.md")) if (psd / "rca").is_dir() else []:
            doc = rca.read_text()
            heading = re.search(r"^#\s+(.+)$", doc, re.M)
            title = (heading.group(1) if heading else rca.stem).replace("RCA —", "").replace("RCA:", "").strip()
            summary_part = re.split(r"\n## 2", doc, maxsplit=1)[0]
            n = upsert_note(db, "incident_pattern", title[:180], body=summary_part[:6000])
            add_fact(n, f"Full RCA: {rca.name}", "seed: on-call rca/" + rca.name)
            for uc in set(KAPTURE_ID.findall(doc[:3000])):
                link(db, n, ticket_note(db, uc), "source")
            where = re.search(r"`([a-z0-9_]+)`\s+on\s+(E?Cloud\d+|[A-Z][A-Za-z0-9]+)", doc[:3000])
            if where:
                t, srv = where.group(1), where.group(2)
                tn = upsert_note(db, "tenant", t, summary=f"Tenant {t}")
                if not db.scalar(select(KbFact).where(KbFact.note_id == tn.id, KbFact.kind == "tenant_server",
                                                      KbFact.status == "active")):
                    db.add(KbFact(note_id=tn.id, kind="tenant_server", text=f"Server: {srv}", source_type="seed",
                                  source_ref="seed: on-call rca/" + rca.name, status="active", verified_at=now()))
                    counts["facts"] += 1
                link(db, tn, upsert_note(db, "server", srv), "runs_on")
                link(db, n, tn, "tenant")
            elif re.search(r"urbanclap", title, re.I):
                link(db, n, upsert_note(db, "tenant", "urbanclap", summary="Tenant urbanclap"), "tenant")
    db.flush()
    for note in db.scalars(select(KbNote)):
        index_note(db, note)
    db.commit()
    counts["notes"] = (db.scalar(text("SELECT count(*) FROM kb_notes")) or 0) - before
    return counts


def as_json(db: Session) -> str:
    g = graph(db)
    g["notes"] = [note_detail(db, n) for n in db.scalars(select(KbNote).where(KbNote.archived == False))]  # noqa: E712
    return json.dumps(g, indent=1)
