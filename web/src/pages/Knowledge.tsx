import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { forceCenter, forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY, SimulationLinkDatum, SimulationNodeDatum } from "d3-force";
import { ago, api } from "../api";
import { Alert, Download, External } from "../components/Icons";
import { colorOf, DEFAULT_HIDDEN, Fact, GNode, Graph, GROUP_COLORS, GROUP_LABEL, groupOf, labelOf, Note, visibleNodes } from "../lib/kb";

type SimNode = GNode & SimulationNodeDatum;
type SimLink = SimulationLinkDatum<SimNode> & { rel: string };

const W = 1000, H = 640;

export function Knowledge() {
  const [g, setG] = useState<Graph | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [note, setNote] = useState<Note | null>(null);
  const [hidden, setHidden] = useState<Set<string>>(new Set(DEFAULT_HIDDEN));     // ~1,100 help pages: off by default
  const [sites, setSites] = useState<{ state: string; site: string; done: number; total: number; created: number; updated: number; errors: string[] } | null>(null);
  const [query, setQuery] = useState("");
  const [staleOnly, setStaleOnly] = useState(false);
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState("");
  const [view, setView] = useState({ x: 0, y: 0, k: 1 });
  const drag = useRef<{ x: number; y: number; vx: number; vy: number } | null>(null);

  const load = useCallback(async () => setG(await api.get<Graph>("/api/admin/kb/graph")), []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    let timer: number | undefined;
    const poll = async () => {
      const p = await api.get<NonNullable<typeof sites>>("/api/admin/kb/import-sites");
      setSites(p);
      if (p.state === "running") timer = window.setTimeout(poll, 2000); else if (p.state === "done") load();
    };
    poll();
    return () => window.clearTimeout(timer);
  }, [load]);
  useEffect(() => { if (selected != null) api.get<Note>(`/api/admin/kb/notes/${selected}`).then(setNote); else setNote(null); }, [selected]);

  const shown = useMemo(() => (g ? visibleNodes(g, hidden) : new Set<number>()), [g, hidden]);
  const laid = useMemo(() => {
    if (!g) return null;
    const nodes: SimNode[] = g.nodes.filter((n) => shown.has(n.id)).map((n) => ({ ...n }));
    const ids = new Set(nodes.map((n) => n.id));
    const links: SimLink[] = g.edges.filter((e) => ids.has(e.source) && ids.has(e.target))
      .map((e) => ({ source: e.source, target: e.target, rel: e.rel }));
    const sim = forceSimulation(nodes)
      .force("link", forceLink<SimNode, SimLink>(links).id((d) => d.id).distance(60).strength(0.6))
      .force("charge", forceManyBody().strength(-160))
      .force("center", forceCenter(W / 2, H / 2))
      .force("collide", forceCollide<SimNode>().radius((d) => radius(d) + 6))
      .force("x", forceX(W / 2).strength(0.07))      // keeps separate clusters on screen
      .force("y", forceY(H / 2).strength(0.07))
      .stop();
    sim.tick(320);
    // Fit the view to the laid-out graph (with room for labels).
    const xs = nodes.length ? nodes.map((n) => n.x ?? 0) : [W / 2], ys = nodes.length ? nodes.map((n) => n.y ?? 0) : [H / 2];
    const pad = 60;
    const minX = Math.min(...xs) - pad, maxX = Math.max(...xs) + pad * 2.5, minY = Math.min(...ys) - pad, maxY = Math.max(...ys) + pad;
    const box = { x: minX, y: minY, w: Math.max(200, maxX - minX), h: Math.max(160, maxY - minY) };
    return { nodes, links, box };
  }, [g, shown]);

  const q = query.trim().toLowerCase();
  const visible = (n: GNode) => shown.has(n.id) && (!staleOnly || n.stale > 0);
  const matches = (n: GNode) => !q || n.title.toLowerCase().includes(q) || n.slug.toLowerCase().includes(q);
  const neighbourIds = useMemo(() => {
    const s = new Set<number>();
    if (selected == null || !g) return s;
    g.edges.forEach((e) => { if (e.source === selected) s.add(e.target); if (e.target === selected) s.add(e.source); });
    return s;
  }, [selected, g]);
  const types = useMemo(() => {
    const c: Record<string, number> = {};
    g?.nodes.forEach((n) => { const k = groupOf(n); c[k] = (c[k] ?? 0) + 1; });
    return Object.entries(c).sort((a, b) => b[1] - a[1]);
  }, [g]);

  async function act(label: string, fn: () => Promise<string>) {
    setBusy(label); setMsg("");
    try { setMsg(await fn()); await load(); if (selected != null) setNote(await api.get<Note>(`/api/admin/kb/notes/${selected}`)); }
    catch (e) { setMsg((e as Error).message); }
    finally { setBusy(""); }
  }

  if (!g || !laid) return <p className="muted">Loading…</p>;
  const empty = g.nodes.length === 0;

  return (
    <div className="stack-24">
      <div className="row-between">
        <div className="page-head">
          <h1 className="h1">Knowledge</h1>
          <p className="lead">What tools have learned across all chats. Runs look things up here before exploring, and save verified facts back.</p>
        </div>
        <div className="inline-form">
          <button className="btn btn-secondary btn-sm" disabled={!!busy} onClick={() => act("import", async () => {
            const r = await api.post<{ notes: number; facts: number }>("/api/admin/kb/import-seed");
            return `Imported ${r.notes} new notes and ${r.facts} facts from the lessons log, RCA docs and domain map.`;
          })}>{busy === "import" ? "Importing…" : "Import seed docs"}</button>
          <button className="btn btn-secondary btn-sm" disabled={!!busy || sites?.state === "running"} onClick={async () => {
            const p = await api.post<NonNullable<typeof sites>>("/api/admin/kb/import-sites"); setSites(p);
            const poll = async () => { const q = await api.get<NonNullable<typeof sites>>("/api/admin/kb/import-sites"); setSites(q); if (q.state === "running") window.setTimeout(poll, 2000); else load(); };
            window.setTimeout(poll, 2000);
          }}>{sites?.state === "running" ? "Importing help sites…" : "Import help sites"}</button>
          <button className="btn btn-secondary btn-sm" disabled={!!busy} onClick={() => act("recheck", async () => {
            const r = await api.post<{ checked: number; active: number; stale: number }>("/api/admin/kb/recheck");
            return `Checked ${r.checked} code facts against the latest code: ${r.active} still hold, ${r.stale} stale.`;
          })}>{busy === "recheck" ? "Checking…" : "Re-check code facts"}</button>
          <a className="btn btn-primary btn-sm" href="/api/admin/kb/export?fmt=obsidian"><Download size={14} /> Obsidian vault</a>
          <a className="btn btn-tertiary btn-sm" href="/api/admin/kb/export?fmt=graphml">GraphML</a>
          <a className="btn btn-tertiary btn-sm" href="/api/admin/kb/export?fmt=json">JSON</a>
        </div>
      </div>
      {msg && <div className="note note-info" role="status">{msg}</div>}
      {sites && sites.state !== "idle" && (
        <div className={"note " + (sites.state === "failed" ? "note-danger" : "note-info")} role="status">
          {sites.state === "running" ? `Importing ${sites.site}: ${sites.done} of ${sites.total || "?"} pages` : sites.state === "done" ? "Help sites imported" : "Help-site import failed"}
          {` · ${sites.created} new, ${sites.updated} updated`}{sites.errors.length ? ` · ${sites.errors.length} errors` : ""}
          <span className="muted small">Support portal articles and API documentation pages become "Doc" notes that Info Lookup searches.</span>
        </div>
      )}

      <div className="tiles">
        <div className="tile"><span className="muted small">Notes</span><span className="tile-v">{g.stats.notes}</span><span className="muted small">{g.stats.links} links</span></div>
        <div className="tile"><span className="muted small">Facts</span><span className="tile-v">{g.stats.facts}</span><span className="muted small">{g.stats.stale} stale</span></div>
        <div className="tile"><span className="muted small">Lookups, 7 days</span><span className="tile-v">{g.stats.lookups7d}</span><span className="muted small">searches and note opens by runs</span></div>
        <div className="tile"><span className="muted small">Saved, 7 days</span><span className="tile-v">{g.stats.saved7d}</span><span className="muted small">{g.stats.rejected7d} rejected by the save rules</span></div>
      </div>

      {empty ? (
        <div className="card pad">
          <h2 className="h3">Nothing stored yet</h2>
          <p className="lead">Import the seed docs to start, or let tool runs add verified facts as they work.</p>
        </div>
      ) : (
        <div className="kb-layout">
          <section className="card kb-graph-card" aria-label="Knowledge graph">
            <div className="kb-toolbar">
              <label className="sr-only" htmlFor="kb-q">Find a note</label>
              <input id="kb-q" className="input input-sm" placeholder="Find a note" value={query} onChange={(e) => setQuery(e.target.value)} />
              <label className="check"><input type="checkbox" checked={staleOnly} onChange={(e) => setStaleOnly(e.target.checked)} /> Stale only</label>
              <span className="grow" />
              <button className="btn btn-text btn-sm" onClick={() => setView({ x: 0, y: 0, k: 1 })}>Reset view</button>
              <a className="btn btn-secondary btn-sm" href={selected != null ? `/admin/knowledge/graph?node=${selected}` : "/admin/knowledge/graph"}
                 target="_blank" rel="noopener">Open full view <External size={12} /></a>
            </div>
            <div className="kb-legend">
              {types.map(([t, n]) => (
                <button key={t} className={"kb-type" + (hidden.has(t) ? " off" : "")} aria-pressed={!hidden.has(t)}
                        onClick={() => setHidden((h) => { const x = new Set(h); if (x.has(t)) x.delete(t); else x.add(t); return x; })}>
                  <span className="kb-dot" style={{ background: GROUP_COLORS[t] ?? "#8d8d8d" }} aria-hidden="true" />{GROUP_LABEL[t] ?? t} · {n}
                </button>
              ))}
            </div>
            <svg className="kb-svg" viewBox={`${laid.box.x} ${laid.box.y} ${laid.box.w} ${laid.box.h}`} role="img" aria-label={`Knowledge graph with ${g.nodes.length} notes`}
                 onWheel={(e) => { const k = Math.min(4, Math.max(0.3, view.k * (e.deltaY < 0 ? 1.1 : 0.9))); setView({ ...view, k }); }}
                 onMouseDown={(e) => { drag.current = { x: e.clientX, y: e.clientY, vx: view.x, vy: view.y }; }}
                 onMouseMove={(e) => { if (drag.current) setView({ ...view, x: drag.current.vx + (e.clientX - drag.current.x) / view.k, y: drag.current.vy + (e.clientY - drag.current.y) / view.k }); }}
                 onMouseUp={() => { drag.current = null; }} onMouseLeave={() => { drag.current = null; }}>
              <g transform={`translate(${laid.box.x + laid.box.w / 2} ${laid.box.y + laid.box.h / 2}) scale(${view.k}) translate(${-(laid.box.x + laid.box.w / 2) + view.x} ${-(laid.box.y + laid.box.h / 2) + view.y})`}>
                {laid.links.map((l, i) => {
                  const s = l.source as SimNode, t = l.target as SimNode;
                  if (!visible(s) || !visible(t)) return null;
                  const hot = selected != null && (s.id === selected || t.id === selected);
                  return <line key={i} x1={s.x} y1={s.y} x2={t.x} y2={t.y} stroke={hot ? "#5d3c8c" : "#cccccc"} strokeWidth={hot ? 1.6 : 0.8} />;
                })}
                {laid.nodes.filter(visible).map((n) => {
                  const dim = (q && !matches(n)) || (selected != null && n.id !== selected && !neighbourIds.has(n.id));
                  const showLabel = n.id === selected || neighbourIds.has(n.id) || (q && matches(n)) || n.facts >= 3 || view.k > 1.6;
                  return (
                    <g key={n.id} transform={`translate(${n.x} ${n.y})`} style={{ cursor: "pointer", opacity: dim ? 0.25 : 1 }}
                       onClick={(e) => { e.stopPropagation(); setSelected(n.id === selected ? null : n.id); }}>
                      <circle r={radius(n)} fill={colorOf(n)} stroke={n.id === selected ? "#212121" : n.stale ? "#b71c1c" : "#ffffff"} strokeWidth={n.id === selected || n.stale ? 2 : 1} />
                      <title>{`${n.title} (${labelOf(n)}) · ${n.facts} facts`}</title>
                      {showLabel && <text x={radius(n) + 4} y={4} fontSize={11} fill="#212121" style={{ pointerEvents: "none" }}>{n.title.length > 34 ? n.title.slice(0, 33) + "…" : n.title}</text>}
                    </g>
                  );
                })}
              </g>
            </svg>
            <p className="muted small kb-hint">Scroll to zoom, drag to pan, click a note to see its facts. Bigger nodes hold more facts; a red ring means a cited line of code changed.</p>
          </section>

          <aside className="card kb-panel" aria-label="Note details">
            {!note ? (
              <div className="stack-8">
                <h2 className="h3">Pick a note</h2>
                <p className="muted small">Click a node in the graph, or search above.</p>
                {q && (
                  <ul className="kb-results">
                    {g.nodes.filter(matches).slice(0, 20).map((n) => (
                      <li key={n.id}><button className="link-btn" onClick={() => setSelected(n.id)}>{n.title}</button> <span className="muted small">{labelOf(n)}</span></li>
                    ))}
                  </ul>
                )}
              </div>
            ) : (
              <NotePanel note={note} onOpen={setSelected} onAct={act} busy={!!busy} />
            )}
          </aside>
        </div>
      )}
    </div>
  );
}

function radius(n: GNode) { return 5 + Math.min(10, Math.sqrt(n.facts) * 3); }

function SourceLink({ f }: { f: Fact }) {
  const key = f.sourceRef.match(/\b([A-Z][A-Z0-9]{1,9}-\d+)/)?.[1];
  if (f.sourceType === "jira" && key) return <a href={`https://unicommerce.atlassian.net/browse/${key}`} target="_blank" rel="noreferrer">{f.sourceRef} <External size={11} /></a>;
  if (f.sourceType === "code") return <span className="mono">{f.sourceRef}{f.commit ? ` @${f.commit.slice(0, 8)}` : ""}</span>;
  return <span>{f.sourceRef}</span>;
}

function NotePanel({ note, onOpen, onAct, busy }: { note: Note; onOpen: (id: number) => void; onAct: (l: string, fn: () => Promise<string>) => void; busy: boolean }) {
  const [summary, setSummary] = useState(note.summary);
  const [showBody, setShowBody] = useState(false);
  useEffect(() => { setSummary(note.summary); setShowBody(false); }, [note.id, note.summary]);
  const live = note.facts.filter((f) => f.status === "active" || f.status === "stale");
  const old = note.facts.filter((f) => f.status !== "active" && f.status !== "stale");
  return (
    <div className="stack-12">
      <div>
        <div className="row-8"><span className="kb-dot" style={{ background: colorOf(note) }} aria-hidden="true" /><span className="muted small">{labelOf(note)} · updated {ago(note.updatedAt)}</span></div>
        <h2 className="h2 kb-title">{note.title}</h2>
      </div>
      <div className="field">
        <label className="field-label" htmlFor="kb-summary">Summary</label>
        <textarea id="kb-summary" className="input kb-textarea" rows={3} value={summary} onChange={(e) => setSummary(e.target.value)} />
        {summary !== note.summary && <div><button className="btn btn-primary btn-sm" disabled={busy} onClick={() => onAct("summary", async () => { await api.patch(`/api/admin/kb/notes/${note.id}`, { summary }); return "Summary saved."; })}>Save summary</button></div>}
      </div>
      {note.body && (
        <div>
          <button className="btn btn-text btn-sm" onClick={() => setShowBody(!showBody)}>{showBody ? "Hide document" : "Show document"}</button>
          {showBody && <pre className="kb-body">{note.body}</pre>}
        </div>
      )}
      <section className="stack-8">
        <h3 className="side-h">Facts ({live.length})</h3>
        {live.length === 0 && <p className="muted small">No facts yet.</p>}
        {live.map((f) => (
          <div key={f.id} className={"kb-fact" + (f.status === "stale" ? " stale" : "")}>
            <div className="kb-fact-text">{f.text}</div>
            <div className="kb-fact-meta">
              <span className={"chip " + (f.status === "stale" ? "chip-danger" : f.kind === "code" ? "chip-purple" : f.kind === "seed" ? "chip-grey" : "chip-success")}>
                {f.status === "stale" ? "Stale" : f.kind === "tenant_server" ? "Tenant" : f.kind[0].toUpperCase() + f.kind.slice(1)}
              </span>
              <span className="small muted"><SourceLink f={f} /></span>
              <span className="grow" />
              <button className="btn btn-text btn-sm" disabled={busy} onClick={() => onAct("fact", async () => { await api.patch(`/api/admin/kb/facts/${f.id}`, { status: "archived" }); return "Fact archived. Runs will no longer see it."; })}>Archive</button>
            </div>
            {f.status === "stale" && <div className="small kb-stale"><Alert size={12} color="#b71c1c" /> The cited code changed. The next run that uses it should re-check and save the corrected fact.</div>}
          </div>
        ))}
        {old.length > 0 && <details><summary className="small muted">{old.length} older or archived facts</summary>{old.map((f) => <div key={f.id} className="kb-fact old"><div className="kb-fact-text">{f.text}</div><div className="small muted">{f.status} · <SourceLink f={f} /></div></div>)}</details>}
      </section>
      {note.links.length > 0 && (
        <section className="stack-8">
          <h3 className="side-h">Linked notes ({note.links.length})</h3>
          <div className="chips">{note.links.map((l) => <button key={l.id} className="kb-link" onClick={() => onOpen(l.id)}><span className="kb-dot" style={{ background: colorOf(l) }} aria-hidden="true" />{l.title}</button>)}</div>
        </section>
      )}
      <div><button className="btn btn-text btn-sm" disabled={busy} onClick={() => { if (confirm(`Archive the note ${note.title}? Runs will no longer see it.`)) onAct("archive", async () => { await api.patch(`/api/admin/kb/notes/${note.id}`, { archived: true }); return "Note archived."; }); }}>Archive note</button></div>
    </div>
  );
}
