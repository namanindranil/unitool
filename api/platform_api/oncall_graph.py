"""The uniware-oncall graph: past Kapture tickets, as module > sub-module > issue > solution.

It lives in the knowledge tables but apart from the main graph: every note's slug starts with "oncall/", its links stay
inside, and the main graph's search, lookups and links skip it. Only tools whose manifest sets `oncall_graph` (read or
readwrite) can use it.

- Tickets are not notes. Each is a fact, on the solution that fixed it or, when it has no fix, on the issue as a
  reference. The fact's source_ref is the ticket, anchor the tenant and verified_at the ticket's date.
- A fact is "active" once its ticket is Complete and "unconfirmed" before that; search leaves unconfirmed ones out.
- Issues and solutions are cited as OCI-<id> and OCS-<id>, which never change when a title does.

Load a formatted file (one JSON issue per line):  python -m platform_api.oncall_graph <graph.jsonl> [--check]
"""
from __future__ import annotations

import json
import math
import re
import uuid
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, false, select, text, update
from sqlalchemy.orm import Session

from platform_api import knowledge as kb
from platform_api.db import KbFact, KbLink, KbNote, now
from platform_api.knowledge import KbReject

ROOT_TITLE = "uniware-oncall"
OTHER = "Other"
MODULES: dict[str, list[str]] = {
    "Orders": ["Channel order sync", "B2B PO sync (email)", "B2B PO sync (event-based)", "Failed and unverified orders",
               "Allocation and unfulfillable", "Status and cancellation", "Payment type and order value"],
    "Channels": ["Connector setup and login", "Inventory sync", "Catalog and listing sync", "Channel settings",
                 "Status and cancellation push"],
    "Inventory": ["Stock mismatch and sanity", "Blocked stock", "Cycle count", "Batch and expiry", "Shelf"],
    "Inbound": ["Purchase orders", "GRN", "GRN putaway", "Shelf change in putaway"],
    "Outbound": ["Picklist", "Packing and scanning", "Handheld picking", "Manifest and handover", "Quick dispatch",
                 "Force dispatch"],
    "Shipping": ["Labels", "AWB and courier allocation", "Shipping rules", "Pickup address and facility alias",
                 "Tracking"],
    "Invoicing & Tax": ["Invoice creation", "Sequence and prefix", "GST and tax address", "E-invoice", "E-way bill",
                        "Template"],
    "Returns": ["RTO and customer returns", "Return manifest", "Return putaway", "Return tracking", "Credit note"],
    "Stock Transfer": ["Gatepass items", "Gatepass completion", "Transfer between facilities"],
    "Catalog": ["Item master", "Bundles and kits", "Batch attributes", "Item import"],
    "ERP & API": ["Notifications", "Connector settings", "Uniware APIs"],
    "Reports & Dashboards": ["Exports", "Subscribed reports", "Dashboard counts", "Imports"],
    "Users & Access": ["Login", "OTP and reset emails", "User creation and email change", "Roles"],
    "Reconciliation": ["Payment matching", "Fees and rate cards", "Settlement import"],
    "Platform & Billing": ["Slowness", "Tenant not opening", "Background jobs and restarts", "Recharge and licence"],
    OTHER: [],
}
KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
TICKET = re.compile(r"UC\d{4,9}")
# Unlike the main graph's check, talking about passwords or keys is fine here (many tickets do); a value is not.
SENSITIVE = [
    (re.compile(r"[\w.+-]+@[\w-]+\.\w+"), "an email address"),
    (re.compile(r"(?<!\d)(?:\+?91[ -]?)?[6-9]\d{4}[ -]?\d{5}(?!\d)"), "a phone number"),
    (re.compile(r"(?:₹|\$|\b(?:INR|Rs)\b\.?)\s?\d|\d\s?(?:lakhs?|lacs?|crores?)\b", re.I), "a money figure"),
    # no \b in front: the word also ends names such as refresh_token and soapPassword
    (re.compile(r"(?:password|passwd|pwd|secret|api[_ -]?key|token)[\"']?\s*[:=>]\s*(?!null\b)[^\s<]{4,}"
                r"|\b(?:password|passwd|pwd|secret|api[_ -]?key|token)\s+is\s+(?=\S*\d)\S{4,}"
                r"|\bbearer\s+(?=\S*\d)\S{12,}|://[^\s/:@]+:[^\s/@]+@", re.I), "a credential"),
]
STOP = set(["a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "cannot", "did", "do", "does", "for", "from", "get", "getting", "had", "has", "have", "how", "i", "in", "is", "it", "its", "me", "my", "no", "not", "of", "on", "or", "our", "so", "that", "the", "their", "them", "there", "they", "this", "to", "us", "was", "we", "were", "what", "when", "where", "which", "why", "will", "with", "you", "your"])
NO_FIX_WEIGHT, SAME_TENANT_WEIGHT = 0.5, 1.5
MANY_TICKETS = 0.05                 # added per doubling of an issue's tickets; from 0.08 up, one-ticket issues were found less often
SAME_ISSUE = 0.5                    # share of title words two issues must have in common to be offered as the same


def check_text(value: str) -> None:
    for rx, what in SENSITIVE:
        if rx.search(value):
            raise KbReject(f"looks like it contains {what}; take it out")


def place(module: str, sub_module: str) -> tuple[str, str]:
    """The listed spelling of a module and sub-module. The list is fixed: nothing else is accepted."""
    mod = next((m for m in MODULES if m.lower() == module.strip().lower()), None)
    if mod is None:
        raise KbReject(f"unknown module {module!r}; use one of: {', '.join(MODULES)}")
    subs = [*MODULES[mod], OTHER]
    sub = next((x for x in subs if x.lower() == sub_module.strip().lower()), None)
    if sub is None:
        raise KbReject(f"unknown sub-module {sub_module!r}; in {mod} use one of: {', '.join(subs)}")
    return mod, sub


# ---------- notes and evidence ----------

def _note(db: Session, slug: str, note_type: str, title: str, summary: str = "", body: str = "") -> tuple[KbNote, bool]:
    note = db.scalar(select(KbNote).where(KbNote.slug == slug))
    created = note is None
    if note is None:
        note = KbNote(slug=slug, type=note_type, title=title[:200])
        db.add(note)
    note.title, note.summary, note.body, note.archived, note.updated_at = title[:200], summary, body, False, now()
    db.flush()
    return note, created


def _sub_module_note(db: Session, mod: str, sub: str) -> KbNote:
    root, _ = _note(db, "oncall/root", "oncall_root", ROOT_TITLE, "Issues and fixes from past Kapture tickets.")
    m, _ = _note(db, f"oncall/module/{mod}", "oncall_module", mod)
    x, _ = _note(db, f"oncall/sub/{mod}/{sub}", "oncall_submodule", sub, f"{mod} > {sub}")
    kb.link(db, root, m, "contains")
    kb.link(db, m, x, "contains")
    return x


def _related(db: Session, note: KbNote, note_type: str) -> list[KbNote]:
    return sorted((n for n in kb.neighbours(db, note) if n.type == note_type), key=lambda n: n.id)


def _place_issue(db: Session, issue: KbNote, mod: str, sub: str) -> None:
    parent = _sub_module_note(db, mod, sub)
    for old in _related(db, issue, "oncall_submodule"):
        if old.id != parent.id:
            lo, hi = sorted([old.id, issue.id])
            db.execute(delete(KbLink).where(KbLink.from_id == lo, KbLink.to_id == hi))
    kb.link(db, parent, issue, "contains")


def _date(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value.strip()[:10]).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _attach(db: Session, note: KbNote, kind: str, ticket: str, tenant: str, date: str, cause: str = "",
            complete: bool = True, ctx: kb.RunCtx | None = None) -> None:
    """Record a ticket on a note once. A later Complete confirms it; nothing un-confirms it."""
    if not TICKET.fullmatch(ticket):
        raise KbReject(f"{ticket!r} is not a Kapture ticket id like UC958633")
    f = db.scalar(select(KbFact).where(KbFact.note_id == note.id, KbFact.source_ref == ticket))
    if f is None:
        f = KbFact(note_id=note.id, source_type="kapture", source_ref=ticket, status="unconfirmed", text="", kind=kind)
        if ctx:
            f.run_id, f.user_id, f.skill_id = ctx.run_id, ctx.user_id, ctx.skill_id
        db.add(f)
    tenant = tenant.strip().lower()
    f.kind, f.text = kind, cause or ("Fixed this way" if kind == "oncall_fix" else "No fix recorded")
    f.anchor = tenant if re.fullmatch(r"[a-z0-9_.-]{2,60}", tenant) else f.anchor or ""
    f.verified_at = _date(date) or f.verified_at
    if complete:
        f.status = "active"
    db.flush()


def _solution_body(steps: str, confirmed: str, who: str) -> str:
    return f"{steps.strip()}\n\nConfirmed: {confirmed or 'not stated'}\n\nWho can do it: {who or 'not stated'}"


# ---------- loading the formatted tickets ----------

def _texts(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _texts(v)
    elif isinstance(value, list):
        for v in value:
            yield from _texts(v)


def _import_one(db: Session, d: dict[str, Any]) -> bool:
    if not KEY.fullmatch(str(d.get("key", ""))):
        raise KbReject("key must be 1 to 80 letters, digits, dots, dashes or underscores")
    if not str(d.get("title", "")).strip():
        raise KbReject("title is required")
    mod, sub = place(str(d.get("module", "")), str(d.get("sub_module", "")))
    check_text("\n".join(_texts(d)))
    solutions, references = d.get("solutions") or [], d.get("references") or []
    if not solutions and not references:
        raise KbReject("no ticket backs this issue")
    body = "\n\n".join(f"{label}: {', '.join(d[k])}" for label, k in (("Errors", "errors"), ("Keywords", "keywords"))
                       if d.get(k))
    issue, created = _note(db, f"oncall/issue/{d['key']}", "oncall_issue", d["title"].strip(), d.get("symptoms", ""), body)
    _place_issue(db, issue, mod, sub)
    for x in solutions:
        if not KEY.fullmatch(str(x.get("key", ""))) or not x.get("steps") or not x.get("evidence"):
            raise KbReject("each solution needs a key, steps and at least one ticket")
        sol, _ = _note(db, f"oncall/solution/{d['key']}/{x['key']}", "oncall_solution", "Fix: " + x["steps"].strip()[:150],
                       x.get("cause", ""), _solution_body(x["steps"], x.get("confirmed", ""), x.get("who", "")))
        kb.link(db, issue, sol, "solved_by")
        for e in x["evidence"]:
            _attach(db, sol, "oncall_fix", e["ticket"], e.get("tenant") or "", e.get("date") or "")
    for e in references:
        kind = "oncall_cause_only" if e.get("kind") == "cause_only" else "oncall_no_fix"
        _attach(db, issue, kind, e["ticket"], e.get("tenant") or "", e.get("date") or "", e.get("cause") or "")
    kb.index_note(db, issue)
    return created


def import_issues(db: Session, lines: Iterable[str], check_only: bool = False) -> dict[str, Any]:
    """Load issues, one JSON object per line. Running it again updates them in place. A bad one is held back with the
    reason, and the rest still load."""
    out: dict[str, Any] = {"created": 0, "updated": 0, "held_back": []}
    # SQLite opens a transaction only at the first write; without one, the savepoints below would commit on release.
    db.execute(update(KbNote).where(false()).values(archived=False))
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        key = f"line {n}"
        try:
            with db.begin_nested():
                d = json.loads(line)
                key = str(d.get("key") or key)
                created = _import_one(db, d)
            out["created" if created else "updated"] += 1
        except (KbReject, ValueError, KeyError, TypeError, AttributeError) as exc:
            out["held_back"].append({"key": key, "reason": str(exc)[:300]})
    if check_only:
        db.rollback()
    else:
        db.commit()
    return out


# ---------- reading ----------

def _tickets(db: Session, note: KbNote, unconfirmed: bool) -> list[dict[str, Any]]:
    states = ["active", "unconfirmed"] if unconfirmed else ["active"]
    facts = db.scalars(select(KbFact).where(KbFact.note_id == note.id, KbFact.status.in_(states))
                       .order_by(KbFact.verified_at.desc(), KbFact.id.desc()))
    return [{"ticket": f.source_ref, "tenant": f.anchor, "date": f.verified_at.date().isoformat() if f.verified_at else "",
             "confirmed": f.status == "active", "kind": f.kind.removeprefix("oncall_"), "text": f.text} for f in facts]


def describe(db: Session, issue: KbNote, unconfirmed: bool = False) -> dict[str, Any]:
    sub = next(iter(_related(db, issue, "oncall_submodule")), None)
    solutions = []
    for s in _related(db, issue, "oncall_solution"):
        ev = _tickets(db, s, unconfirmed)
        if ev:
            solutions.append({"id": f"OCS-{s.id}", "cause": s.summary, "steps": s.body, "evidence": ev})
    solutions.sort(key=lambda s: -len(s["evidence"]))
    module = sub.summary.split(" > ")[0] if sub else ""
    return {"id": f"OCI-{issue.id}", "title": issue.title, "module": module, "subModule": sub.title if sub else "",
            "symptoms": issue.summary, "details": issue.body, "solutions": solutions,
            "references": _tickets(db, issue, unconfirmed)}


def _by_id(db: Session, ref: str, prefix: str, note_type: str) -> KbNote:
    m = re.fullmatch(rf"{prefix}-(\d{{1,12}})", ref.strip().upper())
    note = db.get(KbNote, int(m.group(1))) if m else None
    if note is None or note.type != note_type or note.archived:
        raise KbReject(f"no such {'issue' if prefix == 'OCI' else 'solution'}: {ref}")
    return note


def get(db: Session, ref: str) -> dict[str, Any]:
    """One issue in full, by its own id or one of its solutions' ids, with unconfirmed tickets marked."""
    if ref.strip().upper().startswith("OCS-"):
        issue = _related(db, _by_id(db, ref, "OCS", "oncall_solution"), "oncall_issue")[0]
    else:
        issue = _by_id(db, ref, "OCI", "oncall_issue")
    return describe(db, issue, unconfirmed=True)


def _words(value: str) -> list[str]:
    words = [w.strip(".-") for w in re.findall(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", value)]
    return list(dict.fromkeys(w for w in words if len(w) > 1 and w.lower() not in STOP))


def _matches(db: Session, words: list[str], limit: int) -> list[tuple[str, float]]:
    """(slug, score), best first; a higher score is better on both databases."""
    if db.get_bind().dialect.name == "sqlite":
        sql = ("SELECT slug, -bm25(kb_fts, 0, 5.0, 1.0) AS score FROM kb_fts WHERE kb_fts MATCH :q "
               "AND slug LIKE 'oncall/issue/%' ORDER BY score DESC LIMIT :n")
        q = " OR ".join(f'"{w}"' for w in words)
    else:
        sql = ("SELECT slug, ts_rank('{0.1, 0.2, 0.2, 1.0}'::float4[], tsv, q) AS score FROM kb_search, "
               "websearch_to_tsquery('simple', :q) AS q WHERE tsv @@ q AND slug LIKE 'oncall/issue/%' "
               "ORDER BY score DESC LIMIT :n")
        q = " or ".join(words)
    return [(r[0], float(r[1])) for r in db.execute(text(sql), {"q": q, "n": limit})]


def search(db: Session, query: str, module: str = "", sub_module: str = "", tenant: str = "", limit: int = 5,
           include_unconfirmed: bool = False) -> list[dict[str, Any]]:
    """Issues like this one, with their fixes. An issue nobody has solved ranks well below a similar solved one, and one
    seen at the same tenant or in many tickets ranks higher; nothing is hidden."""
    words = _words(query)[:25]
    if not words:
        return []
    mod, sub, tenant = module.strip().lower(), sub_module.strip().lower(), tenant.strip().lower()
    scores = dict(_matches(db, words, 1000 if mod or sub else 60))
    notes = db.scalars(select(KbNote).where(KbNote.slug.in_(list(scores)), KbNote.archived == False)).all()  # noqa: E712
    if mod or sub:
        notes = [n for n in notes if _in_place(db, n, mod, sub)]
    ranked = []
    for n in notes:
        d = describe(db, n, include_unconfirmed)
        tickets = [e for s in d["solutions"] for e in s["evidence"]] + d["references"]
        d["sameTenant"] = bool(tenant) and any(e["tenant"] == tenant for e in tickets)
        have = json.dumps(d, ensure_ascii=False).lower()     # Postgres does not weigh rare words, so count those found
        found = sum(w.lower() in have for w in words) / len(words)
        score = scores[n.slug] * found * (1 + MANY_TICKETS * math.log2(1 + len({e["ticket"] for e in tickets})))
        score *= (1 if d["solutions"] else NO_FIX_WEIGHT) * (SAME_TENANT_WEIGHT if d["sameTenant"] else 1)
        ranked.append((score, d))
    ranked.sort(key=lambda x: -x[0])
    return [d for _, d in ranked[:max(1, min(limit, 10))]]


def _in_place(db: Session, issue: KbNote, mod: str, sub: str) -> bool:
    parent = next(iter(_related(db, issue, "oncall_submodule")), None)
    if parent is None:
        return False
    m, s = parent.summary.lower().split(" > ", 1)
    return (not mod or m == mod) and (not sub or s == sub)


def render(d: dict[str, Any], max_tickets: int = 5) -> str:
    def tickets(rows: list[dict[str, Any]]) -> str:
        shown = [f"{e['ticket']} ({', '.join(x for x in (e['tenant'], e['date']) if x) or 'tenant not stated'}"
                 f"{'' if e['confirmed'] else ', not confirmed: ticket still open'})" for e in rows[:max_tickets]]
        return ", ".join(shown) + (f" and {len(rows) - max_tickets} more" if len(rows) > max_tickets else "")
    lines = [f"### {d['id']}: {d['title']}", f"{d['module']} > {d['subModule']}"
             + (" (seen at this tenant)" if d.get("sameTenant") else "")]
    lines += [x for x in (d["symptoms"], d["details"]) if x]
    for s in d["solutions"]:
        lines.append(f"\n**{s['id']}** Cause: {s['cause'] or 'not stated'}\nFix: {s['steps']}\n"
                     f"Tickets ({len(s['evidence'])}): {tickets(s['evidence'])}")
    if not d["solutions"]:
        lines.append("\nNo known fix.")
    for kind, label in (("cause_only", "Cause found, no fix"), ("no_fix", "No fix recorded")):
        rows = [e for e in d["references"] if e["kind"] == kind]
        if rows:
            causes = list(dict.fromkeys(e["text"] for e in rows if kind == "cause_only"))[:3]
            lines.append(f"{label}: {tickets(rows)}" + (f". {' / '.join(causes)}" if causes else ""))
    return "\n".join(lines)


# ---------- saving from a chat ----------

def close_matches(db: Session, title: str, mod: str, sub: str) -> list[dict[str, Any]]:
    want = {w.lower() for w in _words(title)}
    out = []
    for d in search(db, title, mod, sub, limit=10, include_unconfirmed=True):
        have = {w.lower() for w in _words(d["title"])}
        if want and have and len(want & have) / len(want | have) >= SAME_ISSUE:
            out.append(d)
    return out


def check_save(db: Session, ctx: kb.RunCtx, *, ticket_id: str, module: str, sub_module: str, issue: str, steps: str,
               symptoms: str = "", cause: str = "", who: str = "", tenant: str = "", ticket_date: str = "",
               ticket_status: str = "", issue_id: str = "", solution_id: str = "", force_new: bool = False,
               ) -> list[dict[str, Any]]:
    """Refuse anything the rules do not allow. Returns similar issues when the caller should pick one of them instead of
    starting a new one."""
    if not TICKET.fullmatch(ticket_id):
        raise KbReject("ticket_id must look like UC958633")
    if ticket_id not in kb.conversation_refs(db, ctx.conversation_id):
        raise KbReject(f"{ticket_id} was not read in this chat; read it first so the fix is checked against the ticket")
    mod, sub = place(module, sub_module)
    if len(issue.strip()) < 5 or len(steps.strip()) < 10:
        raise KbReject("give the issue a short title and the steps that fixed it")
    check_text("\n".join([issue, symptoms, cause, steps, who]))
    if solution_id and not issue_id:
        raise KbReject("solution_id needs its issue_id")
    if issue_id:
        note = _by_id(db, issue_id, "OCI", "oncall_issue")
        if solution_id and _by_id(db, solution_id, "OCS", "oncall_solution").id not in {
                s.id for s in _related(db, note, "oncall_solution")}:
            raise KbReject(f"{solution_id} is not a solution of {issue_id}")
        return []
    return [] if force_new else close_matches(db, issue, mod, sub)


def save(db: Session, ctx: kb.RunCtx, **f: Any) -> dict[str, Any]:
    """Save a ticket's fix: on the given solution, as a new solution of the given issue, or as a new issue."""
    if check_save(db, ctx, **f):
        raise KbReject("a similar issue exists; pass its issue_id")
    tag = uuid.uuid4().hex[:12]
    if f.get("issue_id"):
        issue = _by_id(db, f["issue_id"], "OCI", "oncall_issue")
    else:
        issue, _ = _note(db, f"oncall/issue/chat-{tag}", "oncall_issue", f["issue"].strip(), f.get("symptoms", "").strip())
        _place_issue(db, issue, *place(f["module"], f["sub_module"]))
    if f.get("solution_id"):
        sol = _by_id(db, f["solution_id"], "OCS", "oncall_solution")
    else:
        sol, _ = _note(db, f"oncall/solution/chat-{tag}", "oncall_solution", "Fix: " + f["steps"].strip()[:150],
                       f.get("cause", "").strip(), _solution_body(f["steps"], "", f.get("who", "")))
        kb.link(db, issue, sol, "solved_by")
    _attach(db, sol, "oncall_fix", f["ticket_id"], f.get("tenant", ""), f.get("ticket_date", ""),
            complete=f.get("ticket_status", "").strip().lower() == "complete", ctx=ctx)
    kb.index_note(db, issue)
    return {"issue": f"OCI-{issue.id}", "solution": f"OCS-{sol.id}", "title": issue.title}


def index_text(db: Session, issue: KbNote) -> str:
    """What search sees for an issue: its own text, its place, and every fix and ticket under it."""
    d = describe(db, issue, unconfirmed=True)
    parts = [d["module"], d["subModule"], d["symptoms"], d["details"]]
    for s in d["solutions"]:
        parts += [s["cause"], s["steps"], *(e["ticket"] for e in s["evidence"])]
    parts += [f"{e['ticket']} {e['text']}" for e in d["references"]]
    return " ".join(parts)


if __name__ == "__main__":
    import sys
    from pathlib import Path

    from platform_api.config import get_settings
    from platform_api.db import SessionLocal, init_db
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    init_db(get_settings().database_url)
    with SessionLocal() as _db:
        kb.ensure_index(_db)
        with Path(sys.argv[1]).open(encoding="utf-8") as fh:
            print(json.dumps(import_issues(_db, fh, check_only="--check" in sys.argv), indent=1))
