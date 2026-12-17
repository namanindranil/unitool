"""Import Unicommerce's public help sites into the knowledge graph as `doc` notes.

- support.unicommerce.com: WordPress (Heroic KB). Articles come from the REST API (/index.php/wp-json/wp/v2/ht-kb),
  with their categories.
- documentation.unicommerce.com: Gatsby. Pages are discovered from /docs/ links and read from their page-data JSON.

Polite: identifies itself, waits between requests, honours robots.txt disallow rules, re-runs update in place.
Run from the CLI:  python -m platform_api.docsites   (uses DATA_DIR / DATABASE_URL from the environment)
"""
from __future__ import annotations

import html
import re
import time
import urllib.robotparser
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import html2text
import requests
from sqlalchemy import select
from sqlalchemy.orm import Session

from platform_api.db import KbFact, KbNote, now
from platform_api.knowledge import index_note, link, upsert_note

UA = "Unitool-docs-importer/1.0 (internal Unicommerce knowledge base)"
SUPPORT = "https://support.unicommerce.com"
DOCS = "https://documentation.unicommerce.com"
DOCS_START = DOCS + "/docs/using-the-document.html"
MAX_BODY = 40000
PAUSE_S = 0.35


@dataclass
class Progress:
    state: str = "idle"          # idle | running | done | failed
    site: str = ""
    done: int = 0
    total: int = 0
    created: int = 0
    updated: int = 0
    errors: list[str] = field(default_factory=list)
    started_at: str | None = None
    finished_at: str | None = None

    def as_dict(self) -> dict:
        return {**self.__dict__, "errors": self.errors[-10:]}


PROGRESS = Progress()


def _md(html_text: str) -> str:
    h = html2text.HTML2Text()
    h.body_width = 0
    h.ignore_images = True
    h.ignore_emphasis = False
    h.protect_links = True
    h.unicode_snob = True
    text = h.handle(html_text or "")
    text = re.sub(r"\[\s*\]\(#[^)]*\)", "", text)           # empty anchor links from heading permalinks
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:MAX_BODY]


def _summary(md: str, n: int = 280) -> str:
    for line in md.splitlines():
        line = line.strip().lstrip("#").strip()
        if len(line) > 40 and not line.startswith(("|", "```", "[")):
            return (line[:n] + "…") if len(line) > n else line
    return ""


def _slug_for(url: str, site: str) -> str:
    path = urlparse(url).path.strip("/").replace("index.php/", "").replace("knowledge-base/", "")
    path = re.sub(r"\.html$", "", path)
    return f"doc/{site}/" + re.sub(r"[^A-Za-z0-9._-]+", "-", path)[:150]


def _get(session: requests.Session, url: str, **kw) -> requests.Response:
    time.sleep(PAUSE_S)
    r = session.get(url, timeout=40, **kw)
    r.raise_for_status()
    return r


def _store(db: Session, *, slug: str, title: str, url: str, body_md: str, site_label: str, categories: list[str]) -> bool:
    """Create or update one doc note. Returns True when created."""
    note = db.scalar(select(KbNote).where(KbNote.slug == slug))
    created = False
    if note is None:
        created = True
        note = KbNote(slug=slug, title=title[:200], type="doc")
        db.add(note)
        db.flush()
    note.title, note.body, note.archived = title[:200], body_md, False
    note.summary = f"{site_label}: {_summary(body_md)}"
    note.updated_at = now()
    if not db.scalar(select(KbFact).where(KbFact.note_id == note.id, KbFact.source_ref == url)):
        db.add(KbFact(note_id=note.id, kind="seed", text=f"Source page: {url}", source_type="web", source_ref=url,
                      status="active", verified_at=now()))
    else:
        for f in db.scalars(select(KbFact).where(KbFact.note_id == note.id, KbFact.source_ref == url)):
            f.verified_at = now()
    hub = upsert_note(db, "topic", site_label, summary=f"Pages imported from {site_label}.")
    link(db, note, hub, "part_of")
    for cat in categories[:4]:
        link(db, note, upsert_note(db, "topic", f"{site_label} · {cat}"), "category")
    db.flush()
    index_note(db, note)
    return created


def import_support(db: Session, session: requests.Session, limit: int | None = None) -> None:
    PROGRESS.site = "support.unicommerce.com"
    api = SUPPORT + "/index.php/wp-json/wp/v2"
    cats = {}
    page = 1
    while True:
        r = _get(session, f"{api}/ht-kb-category", params={"per_page": 100, "page": page, "_fields": "id,name"})
        cats.update({c["id"]: html.unescape(c["name"]) for c in r.json()})
        if page >= int(r.headers.get("X-WP-TotalPages", 1)):
            break
        page += 1
    page = 1
    while True:
        r = _get(session, f"{api}/ht-kb", params={"per_page": 100, "page": page,
                                                  "_fields": "id,link,title,content,modified,ht-kb-category"})
        PROGRESS.total = int(r.headers.get("X-WP-Total", PROGRESS.total))
        for a in r.json():
            try:
                title = html.unescape(re.sub(r"<[^>]+>", "", a["title"]["rendered"])).strip() or "Untitled"
                body = _md((a.get("content") or {}).get("rendered", ""))
                if len(body) < 40:
                    body = (body + f"\n\n(Short article; see {a['link']})").strip()
                names = [cats[c] for c in a.get("ht-kb-category") or [] if c in cats]
                if _store(db, slug=_slug_for(a["link"], "support"), title=title, url=a["link"], body_md=body,
                          site_label="Unicommerce Support Portal", categories=names):
                    PROGRESS.created += 1
                else:
                    PROGRESS.updated += 1
            except Exception as exc:  # noqa: BLE001 - one bad article must not stop the import
                PROGRESS.errors.append(f"{a.get('link')}: {str(exc)[:120]}")
            PROGRESS.done += 1
            if limit and PROGRESS.done >= limit:
                db.commit()
                return
        db.commit()
        if page >= int(r.headers.get("X-WP-TotalPages", 1)):
            break
        page += 1


def sidebar_sections(page_html: str) -> dict[str, tuple[str, str]]:
    """href -> (section label, link text), from the docs sidebar."""
    out: dict[str, tuple[str, str]] = {}
    for sec_id, label in re.findall(r'aria-controls="(section_\d+)"[^>]*>\s*<div[^>]*>([^<]+)<', page_html):
        m = re.search(rf'<ul id="{sec_id}"[^>]*>(.*?)</ul>', page_html, re.S)
        if not m:
            continue
        for href, inner in re.findall(r'href="(/docs/[^"#?]+\.html)"[^>]*>(.*?)</a>', m.group(1), re.S):
            text = html.unescape(" ".join(re.findall(r"<span[^>]*>([^<]*)</span>", inner)[-1:]) or "").strip()
            out[urljoin(DOCS, href)] = (html.unescape(label).strip(), text)
    return out


def import_docs(db: Session, session: requests.Session, limit: int | None = None) -> None:
    PROGRESS.site = "documentation.unicommerce.com"
    robots = urllib.robotparser.RobotFileParser()
    try:   # fetch with our own client: urllib's default agent can be refused, which would read as "disallow all"
        robots.parse(_get(session, DOCS + "/robots.txt").text.splitlines())
    except Exception:  # noqa: BLE001 - no robots.txt: fall back to the rule we know about
        robots.parse(["User-agent: *", "Disallow: /version/"])
    seen: set[str] = set()
    start_html = _get(session, DOCS_START).text
    sections = sidebar_sections(start_html)
    text_counts: dict[str, int] = {}
    for _, (_, t) in sections.items():
        text_counts[t] = text_counts.get(t, 0) + 1
    queue = [DOCS_START] + [u for u in sections if u != DOCS_START]
    for href in re.findall(r'href="(/docs/[^"#?]+\.html)"', start_html):
        if urljoin(DOCS, href) not in queue:
            queue.append(urljoin(DOCS, href))
    start_done = PROGRESS.done
    while queue:
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        if not robots.can_fetch(UA, url):
            continue
        path = urlparse(url).path
        try:
            r = _get(session, f"{DOCS}/page-data{path}/page-data.json")
            md = (r.json().get("result", {}).get("data", {}) or {}).get("markdownRemark") or {}
            raw_html = md.get("html") or ""
            fm = md.get("frontmatter") or {}
            title = (fm.get("title") or path.rsplit("/", 1)[-1].replace(".html", "").replace("-", " ").title()).strip()
            for href in re.findall(r'href="(/docs/[^"#?]+\.html)"', raw_html):
                full = urljoin(DOCS, href)
                if full not in seen:
                    queue.append(full)
            PROGRESS.total = start_done + len(seen) + len(queue)
            group, link_text = sections.get(url, ("API reference", title))
            if text_counts.get(link_text, 0) > 1 or text_counts.get(title, 0) > 1:
                title = f"{group} › {title}"
            if _store(db, slug=_slug_for(url, "apidocs"), title=title, url=url, body_md=_md(raw_html),
                      site_label="Unicommerce API Documentation", categories=[str(group)]):
                PROGRESS.created += 1
            else:
                PROGRESS.updated += 1
        except Exception as exc:  # noqa: BLE001
            PROGRESS.errors.append(f"{url}: {str(exc)[:120]}")
        PROGRESS.done += 1
        if PROGRESS.done % 25 == 0:
            db.commit()
        if limit and PROGRESS.done - start_done >= limit:
            break
    db.commit()


def run_import(session_factory, limit: int | None = None) -> dict:
    """Import both sites. `session_factory` returns a new DB session."""
    global PROGRESS
    PROGRESS = Progress(state="running", started_at=now().isoformat())
    db = session_factory()
    http = requests.Session()
    http.headers["User-Agent"] = UA
    try:
        import_support(db, http, limit)
        import_docs(db, http, limit)
        PROGRESS.state = "done"
    except Exception as exc:  # noqa: BLE001
        PROGRESS.state = "failed"
        PROGRESS.errors.append(str(exc)[:300])
        db.rollback()
    finally:
        PROGRESS.finished_at = now().isoformat()
        db.close()
    return PROGRESS.as_dict()


if __name__ == "__main__":
    import json
    import sys

    from platform_api.config import get_settings
    from platform_api.db import SessionLocal, init_db
    from platform_api.knowledge import ensure_index
    init_db(get_settings().database_url)
    _db = SessionLocal()
    ensure_index(_db)
    _db.close()
    lim = int(sys.argv[1]) if len(sys.argv) > 1 else None
    print(json.dumps(run_import(SessionLocal, lim), indent=1))
