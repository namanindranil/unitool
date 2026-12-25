import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { SimulationLinkDatum, SimulationNodeDatum } from "d3-force";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ago, api } from "../api";
import { Alert, Download, External } from "../components/Icons";
import { UnitoolLogo } from "../components/UnitoolLogo";
import { colorOf, DEFAULT_HIDDEN, Fact, GNode, Graph, GROUP_COLORS, GROUP_LABEL, groupOf, Hit, labelOf, Note, radius, toggled, visibleNodes } from "../lib/kb";
import { Galaxy, layoutGalaxies } from "../lib/layout";

type SimNode = GNode & SimulationNodeDatum & { deg: number; r: number; color: string; group: string };
type SimLink = SimulationLinkDatum<SimNode>;
type View = { x: number; y: number; k: number };

const MIN_K = 0.05, MAX_K = 4;
const LABEL_FONT = '12px "Roboto", "Helvetica Neue", Arial, sans-serif';
const HL = /\u0002(.*?)\u0003/g;

/** Full-screen knowledge graph: canvas rendering, zoom and pan, labels, search, read-only note panel. */
export function KnowledgeGraph() {
  const [g, setG] = useState<Graph | null>(null);
  const [err, setErr] = useState("");
  const [hidden, setHidden] = useState<Set<string>>(new Set(DEFAULT_HIDDEN));
  const [selected, setSelected] = useState<number | null>(() => Number(new URLSearchParams(location.search).get("node")) || null);
  const [note, setNote] = useState<Note | null>(null);
  const [showAll, setShowAll] = useState(false);
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<Hit[]>([]);
  const [searching, setSearching] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [zoomPct, setZoomPct] = useState(100);

  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const S = useRef({
    view: { x: 0, y: 0, k: 1 } as View, w: 800, h: 600, dpr: 1,
    nodes: [] as SimNode[], links: [] as SimLink[], byId: new Map<number, SimNode>(),
    galaxies: [] as Galaxy<SimNode>[], fitted: false,
    hover: null as number | null, selected: null as number | null, neighbours: new Set<number>(), hitIds: new Set<number>(),
    showAll: false, raf: 0, anim: 0, pendingFocus: null as number | null, labelW: new Map<number, [string, number]>(),
  });

  useEffect(() => { document.title = "Knowledge graph · Unitool"; }, []);
  useEffect(() => { api.get<Graph>("/api/admin/kb/graph").then(setG).catch((e) => setErr((e as Error).message)); }, []);

  // ---------- drawing ----------
  const draw = useCallback(() => {
    const s = S.current, c = canvasRef.current;
    if (!c) return;
    const ctx = c.getContext("2d")!;
    const { x, y, k } = s.view;
    ctx.setTransform(s.dpr, 0, 0, s.dpr, 0, 0);
    ctx.fillStyle = "#fafafa";
    ctx.fillRect(0, 0, s.w, s.h);
    const focus = s.selected != null;
    const searchOn = s.hitIds.size > 0;
    const pad = 40;
    const onScreen = (n: SimNode) => {
      const sx = (n.x ?? 0) * k + x, sy = (n.y ?? 0) * k + y;
      return sx > -pad && sx < s.w + pad && sy > -pad && sy < s.h + pad;
    };

    ctx.save();
    ctx.translate(x, y);
    ctx.scale(k, k);
    // edges
    ctx.lineWidth = 1 / k;
    // Fade edges as they multiply (the help-site hubs link to ~1,000 pages) so nodes stay readable.
    const edgeA = Math.min(0.55, Math.max(0.07, 260 / Math.max(1, s.links.length))) * (focus || searchOn ? 0.45 : 1);
    ctx.strokeStyle = `rgba(140,140,140,${edgeA.toFixed(3)})`;
    ctx.beginPath();
    const hot: SimLink[] = [];
    for (const l of s.links) {
      const a = l.source as SimNode, b = l.target as SimNode;
      if (focus && (a.id === s.selected || b.id === s.selected)) { hot.push(l); continue; }
      ctx.moveTo(a.x!, a.y!); ctx.lineTo(b.x!, b.y!);
    }
    ctx.stroke();
    if (hot.length) {
      ctx.strokeStyle = "#5d3c8c"; ctx.lineWidth = 1.8 / k; ctx.beginPath();
      for (const l of hot) { const a = l.source as SimNode, b = l.target as SimNode; ctx.moveTo(a.x!, a.y!); ctx.lineTo(b.x!, b.y!); }
      ctx.stroke();
    }
    // nodes
    for (const n of s.nodes) {
      if (!onScreen(n)) continue;
      const isSel = n.id === s.selected, isNb = s.neighbours.has(n.id), isHit = s.hitIds.has(n.id);
      const dim = (focus && !isSel && !isNb) || (!focus && searchOn && !isHit);
      ctx.globalAlpha = dim ? 0.16 : 1;
      ctx.beginPath(); ctx.arc(n.x!, n.y!, Math.max(n.r, 1.3 / k), 0, Math.PI * 2);     // still a visible dot when zoomed out
      ctx.fillStyle = n.color; ctx.fill();
      if (isSel) { ctx.lineWidth = 3 / k; ctx.strokeStyle = "#111111"; ctx.stroke(); }
      else if (isHit) { ctx.lineWidth = 3 / k; ctx.strokeStyle = "#f5a623"; ctx.stroke(); }
      else if (n.stale) { ctx.lineWidth = 2 / k; ctx.strokeStyle = "#b71c1c"; ctx.stroke(); }
      else if (n.id === s.hover) { ctx.lineWidth = 2 / k; ctx.strokeStyle = "#111111"; ctx.stroke(); }
      else if (n.r * k > 3) { ctx.lineWidth = 1 / k; ctx.strokeStyle = "#ffffff"; ctx.stroke(); }
    }
    ctx.globalAlpha = 1;
    ctx.restore();

    // labels, in screen space, greedily placed so they do not overlap
    ctx.font = LABEL_FONT;
    ctx.textBaseline = "middle";
    ctx.lineJoin = "round";
    const cell = 8, taken = new Set<number>();
    const cols = Math.ceil(s.w / cell) + 2;
    const fits = (x0: number, y0: number, w: number, h: number, mark: boolean) => {
      const c0 = Math.floor(x0 / cell), c1 = Math.floor((x0 + w) / cell), r0 = Math.floor(y0 / cell), r1 = Math.floor((y0 + h) / cell);
      if (!mark) for (let r = r0; r <= r1; r++) for (let cc = c0; cc <= c1; cc++) if (taken.has(r * cols + cc)) return false;
      for (let r = r0; r <= r1; r++) for (let cc = c0; cc <= c1; cc++) taken.add(r * cols + cc);
      return true;
    };
    if (s.galaxies.length > 1) {
      ctx.font = '500 16px "Roboto", "Helvetica Neue", Arial, sans-serif';
      ctx.textAlign = "center"; ctx.strokeStyle = "rgba(250,250,250,0.92)"; ctx.lineWidth = 5;
      for (const c of s.galaxies) {
        const t = `${c.label} · ${c.nodes.length.toLocaleString()}`, gx = c.x * k + x, gy = Math.max(16, (c.y - c.r) * k + y - 18);
        if (gx < 0 || gx > s.w || (c.y + c.r) * k + y < 0 || gy > s.h) continue;
        const w = ctx.measureText(t).width;
        ctx.globalAlpha = 1; ctx.strokeText(t, gx, gy); ctx.fillStyle = "#212121"; ctx.fillText(t, gx, gy);
        fits(gx - w / 2 - 4, gy - 11, w + 8, 22, true);
      }
      ctx.textAlign = "start"; ctx.font = LABEL_FONT;
    }
    const cand: [SimNode, number][] = [];
    const allZoom = k >= 1.6;
    for (const n of s.nodes) {
      if (!onScreen(n)) continue;
      const isSel = n.id === s.selected, isNb = s.neighbours.has(n.id), isHit = s.hitIds.has(n.id);
      let p = -1;
      if (isSel || n.id === s.hover) p = 0;
      else if (isNb || isHit) p = 1;
      else if (focus || searchOn) p = s.showAll ? 3 : -1;
      else if (n.type === "domain" || n.type === "oncall_module" || n.type === "oncall_root") p = 1.5;
      else if ((n.deg >= 8 || n.facts >= 3) && (n.group === "oncall" || !n.type.startsWith("oncall") || n.r * k >= 4)) p = 2;
      else if (s.showAll || allZoom || n.r * k >= 9) p = 3;
      if (p >= 0) cand.push([n, p]);
    }
    cand.sort((a, b) => a[1] - b[1] || b[0].deg - a[0].deg);
    for (const [n, p] of cand) {
      let lw = s.labelW.get(n.id);
      if (!lw) {
        const t = n.title.length > 42 ? n.title.slice(0, 41) + "…" : n.title;
        lw = [t, ctx.measureText(t).width];
        s.labelW.set(n.id, lw);
      }
      const sx = n.x! * k + x + n.r * k + 4, sy = n.y! * k + y;
      if (!fits(sx - 2, sy - 8, lw[1] + 4, 16, p <= 1)) continue;
      const dim = (focus || searchOn) && p > 1;
      ctx.globalAlpha = dim ? 0.35 : 1;
      ctx.strokeStyle = "rgba(250,250,250,0.92)"; ctx.lineWidth = 4;
      ctx.strokeText(lw[0], sx, sy);
      ctx.fillStyle = p === 0 ? "#000000" : "#212121";
      ctx.font = p === 0 ? '500 ' + LABEL_FONT : LABEL_FONT;
      ctx.fillText(lw[0], sx, sy);
      ctx.font = LABEL_FONT;
    }
    ctx.globalAlpha = 1;
  }, []);

  const schedule = useCallback(() => {
    const s = S.current;
    if (s.raf) return;
    s.raf = requestAnimationFrame(() => { s.raf = 0; draw(); });
  }, [draw]);

  const setView = useCallback((v: View) => {
    S.current.view = v;
    setZoomPct(Math.round(v.k * 100));
    schedule();
  }, [schedule]);

  const animateTo = useCallback((to: View, ms = 350) => {
    const s = S.current, from = { ...s.view }, t0 = performance.now();
    cancelAnimationFrame(s.anim);
    const step = (t: number) => {
      const p = Math.min(1, (t - t0) / ms), e = 1 - Math.pow(1 - p, 3);
      setView({ x: from.x + (to.x - from.x) * e, y: from.y + (to.y - from.y) * e, k: from.k + (to.k - from.k) * e });
      if (p < 1) s.anim = requestAnimationFrame(step);
    };
    s.anim = requestAnimationFrame(step);
  }, [setView]);

  const fitView = useCallback((animate = true) => {
    const s = S.current;
    if (!s.nodes.length) return;
    let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
    for (const n of s.nodes) { x0 = Math.min(x0, n.x!); x1 = Math.max(x1, n.x!); y0 = Math.min(y0, n.y!); y1 = Math.max(y1, n.y!); }
    // Room for labels: some in the graph's own units, some in pixels, which count for more the further out the view is.
    const many = s.galaxies.length > 1, pad = 60, bw = Math.max(80, x1 - x0) + pad * 2, bh = Math.max(80, y1 - y0) + pad * 2;
    const k = Math.min(MAX_K, Math.max(MIN_K, Math.min((s.w - (many ? 150 : 0)) / bw, (s.h - (many ? 80 : 0)) / bh)));
    const v = { k, x: s.w / 2 - ((x0 + x1) / 2) * k, y: s.h / 2 - ((y0 + y1) / 2) * k };
    if (animate) animateTo(v); else setView(v);
  }, [animateTo, setView]);

  const zoomAt = useCallback((factor: number, cx?: number, cy?: number) => {
    const s = S.current, v = s.view;
    const px = cx ?? s.w / 2, py = cy ?? s.h / 2;
    const k = Math.min(MAX_K, Math.max(MIN_K, v.k * factor));
    const wx = (px - v.x) / v.k, wy = (py - v.y) / v.k;
    setView({ k, x: px - wx * k, y: py - wy * k });
  }, [setView]);

  const centerOn = useCallback((id: number) => {
    const s = S.current, n = s.byId.get(id);
    if (!n) return false;
    const k = Math.max(s.view.k, 1.4);
    animateTo({ k, x: s.w / 2 - n.x! * k, y: s.h / 2 - n.y! * k });
    return true;
  }, [animateTo]);

  // ---------- layout ----------
  const shown = useMemo(() => (g ? visibleNodes(g, hidden) : new Set<number>()), [g, hidden]);

  useEffect(() => {
    if (!g) return;
    const s = S.current;
    const box = wrapRef.current?.getBoundingClientRect();
    if (box && box.width) { s.w = box.width; s.h = box.height; }
    const prev = new Map(s.nodes.map((n) => [n.id, n]));
    const deg = new Map<number, number>();
    const edges = g.edges.filter((e) => shown.has(e.source) && shown.has(e.target));
    for (const e of edges) { deg.set(e.source, (deg.get(e.source) ?? 0) + 1); deg.set(e.target, (deg.get(e.target) ?? 0) + 1); }
    const nodes: SimNode[] = g.nodes.filter((n) => shown.has(n.id)).map((n) => {
      const p = prev.get(n.id), d = deg.get(n.id) ?? 0;
      return { ...n, deg: d, r: radius(n, d), color: colorOf(n), group: groupOf(n), x: p?.x, y: p?.y };
    });
    s.galaxies.forEach((c) => c.sim?.stop());
    const placed = (c: Galaxy<SimNode>[]) => c.map((x) => `${x.key}:${Math.round(x.r / 200)}`).join();
    const was = placed(s.galaxies);
    s.galaxies = layoutGalaxies(g, nodes, edges, s.galaxies);
    s.galaxies.forEach((c) => c.sim?.on("tick", schedule));
    if (prev.size > 0 && placed(s.galaxies) !== was) s.fitted = false;      // clusters came, went or moved: re-fit
    s.nodes = nodes; s.byId = new Map(nodes.map((n) => [n.id, n]));
    s.links = edges.map((e) => ({ source: s.byId.get(e.source)!, target: s.byId.get(e.target)! }));
    s.labelW.clear();
    if (!s.fitted) { const first = prev.size === 0; s.fitted = true; fitView(!first); } else schedule();
    if (s.pendingFocus != null && s.byId.has(s.pendingFocus)) { centerOn(s.pendingFocus); s.pendingFocus = null; }
    return () => { s.galaxies.forEach((c) => c.sim?.stop()); };
  }, [g, shown, schedule, fitView, centerOn]);

  // A node linked from the URL whose type is hidden: switch its type on.
  useEffect(() => {
    if (!g || selected == null) return;
    const n = g.nodes.find((x) => x.id === selected);
    if (n && hidden.has(groupOf(n))) { setHidden((h) => (h.has(groupOf(n)) ? toggled(h, groupOf(n)) : h)); S.current.pendingFocus = selected; }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [g]);

  // ---------- selection, search highlight ----------
  useEffect(() => {
    const s = S.current;
    s.selected = selected;
    s.neighbours = new Set();
    if (selected != null && g) for (const e of g.edges) { if (e.source === selected) s.neighbours.add(e.target); if (e.target === selected) s.neighbours.add(e.source); }
    schedule();
    const url = selected != null ? `${location.pathname}?node=${selected}` : location.pathname;
    history.replaceState(history.state, "", url);
    if (selected == null) { setNote(null); return; }
    let live = true;
    api.get<Note>(`/api/admin/kb/notes/${selected}`).then((n) => { if (live) setNote(n); }).catch(() => { if (live) setNote(null); });
    return () => { live = false; };
  }, [selected, g, schedule]);

  useEffect(() => { S.current.showAll = showAll; schedule(); }, [showAll, schedule]);

  useEffect(() => {
    const q = query.trim();
    if (!q) { setHits([]); setSearching(false); return; }
    setSearching(true);
    const t = window.setTimeout(async () => {
      try { setHits(await api.get<Hit[]>(`/api/admin/kb/search?q=${encodeURIComponent(q)}&limit=25`)); setActive(0); }
      finally { setSearching(false); }
    }, 180);
    return () => window.clearTimeout(t);
  }, [query]);
  useEffect(() => { S.current.hitIds = new Set(hits.map((h) => h.id)); schedule(); }, [hits, schedule]);

  const focusNode = useCallback((id: number) => {
    const n = g?.nodes.find((x) => x.id === id);
    if (!n) return;
    setSelected(id);
    if (!shown.has(id)) {
      S.current.pendingFocus = id;
      setHidden((h) => (h.has(groupOf(n)) ? toggled(h, groupOf(n)) : h));
    } else centerOn(id);
  }, [g, shown, centerOn]);

  const pick = (h: Hit) => { setMenuOpen(false); focusNode(h.id); };

  // ---------- canvas sizing and input ----------
  useEffect(() => {
    const wrap = wrapRef.current, c = canvasRef.current;
    if (!wrap || !c) return;
    const resize = () => {
      const s = S.current, r = wrap.getBoundingClientRect();
      s.w = r.width; s.h = r.height; s.dpr = window.devicePixelRatio || 1;
      c.width = Math.round(r.width * s.dpr); c.height = Math.round(r.height * s.dpr);
      c.style.width = r.width + "px"; c.style.height = r.height + "px";
      draw();
    };
    const ro = new ResizeObserver(resize);
    ro.observe(wrap);
    resize();
    return () => ro.disconnect();
  }, [draw, g]);

  useEffect(() => {
    const c = canvasRef.current;
    if (!c) return;
    const s = S.current;
    const pos = (e: { clientX: number; clientY: number }) => { const r = c.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top] as const; };
    const nodeAt = (px: number, py: number) => {
      const v = s.view, wx = (px - v.x) / v.k, wy = (py - v.y) / v.k;
      let best: SimNode | null = null, by = 6 / v.k;
      for (const n of s.nodes) { const d = Math.hypot(n.x! - wx, n.y! - wy) - n.r; if (d <= by) { best = n; by = d; } }
      return best;
    };
    const simOf = (n: SimNode) => s.galaxies.find((c) => c.nodes.includes(n))?.sim;
    const pointers = new Map<number, [number, number]>();
    let mode: "none" | "pan" | "node" | "pinch" = "none";
    let start = { px: 0, py: 0, vx: 0, vy: 0 }, moved = false, dragNode: SimNode | null = null, pinch = { d: 0, k: 1 };

    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const [px, py] = pos(e);
      const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY;
      zoomAt(Math.exp(-dy * (e.ctrlKey ? 0.01 : 0.0018)), px, py);
    };
    const onDown = (e: PointerEvent) => {
      c.setPointerCapture(e.pointerId);
      const [px, py] = pos(e);
      pointers.set(e.pointerId, [px, py]);
      cancelAnimationFrame(s.anim);
      if (pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        mode = "pinch"; pinch = { d: Math.hypot(a[0] - b[0], a[1] - b[1]), k: s.view.k };
        return;
      }
      moved = false;
      start = { px, py, vx: s.view.x, vy: s.view.y };
      dragNode = nodeAt(px, py);
      mode = dragNode ? "node" : "pan";
      if (dragNode) { dragNode.fx = dragNode.x; dragNode.fy = dragNode.y; }
    };
    const onMove = (e: PointerEvent) => {
      const [px, py] = pos(e);
      if (pointers.has(e.pointerId)) pointers.set(e.pointerId, [px, py]);
      if (mode === "pinch" && pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        const d = Math.hypot(a[0] - b[0], a[1] - b[1]);
        zoomAt((pinch.k * (d / pinch.d)) / s.view.k, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2);
        return;
      }
      if (mode === "none") {
        const n = nodeAt(px, py), id = n?.id ?? null;
        if (id !== s.hover) { s.hover = id; c.style.cursor = id != null ? "pointer" : "grab"; schedule(); }
        return;
      }
      if (Math.hypot(px - start.px, py - start.py) > 4) moved = true;
      if (mode === "pan" && moved) { c.style.cursor = "grabbing"; setView({ ...s.view, x: start.vx + px - start.px, y: start.vy + py - start.py }); }
      if (mode === "node" && dragNode && moved) {
        dragNode.fx = (px - s.view.x) / s.view.k; dragNode.fy = (py - s.view.y) / s.view.k;
        const sim = simOf(dragNode);
        if (sim) sim.alphaTarget(0.15).restart(); else { dragNode.x = dragNode.fx; dragNode.y = dragNode.fy; schedule(); }
      }
    };
    const onUp = (e: PointerEvent) => {
      pointers.delete(e.pointerId);
      if (mode === "pinch") { if (pointers.size === 0) mode = "none"; return; }
      if (mode === "node" && dragNode) {
        if (!moved) { const id = dragNode.id; setSelected((cur) => (cur === id ? null : id)); }
        dragNode.fx = null; dragNode.fy = null;
        simOf(dragNode)?.alphaTarget(0);
      } else if (mode === "pan" && !moved) setSelected(null);
      mode = "none"; dragNode = null;
      c.style.cursor = s.hover != null ? "pointer" : "grab";
    };
    const onLeave = () => { if (s.hover != null) { s.hover = null; schedule(); } };
    c.addEventListener("wheel", onWheel, { passive: false });
    c.addEventListener("pointerdown", onDown);
    c.addEventListener("pointermove", onMove);
    c.addEventListener("pointerup", onUp);
    c.addEventListener("pointercancel", onUp);
    c.addEventListener("pointerleave", onLeave);
    return () => {
      c.removeEventListener("wheel", onWheel);
      c.removeEventListener("pointerdown", onDown);
      c.removeEventListener("pointermove", onMove);
      c.removeEventListener("pointerup", onUp);
      c.removeEventListener("pointercancel", onUp);
      c.removeEventListener("pointerleave", onLeave);
    };
  }, [g, zoomAt, setView, schedule]);

  const reset = useCallback(() => {
    setSelected(null); setQuery(""); setShowAll(false);
    const same = DEFAULT_HIDDEN.length === hidden.size && DEFAULT_HIDDEN.every((t) => hidden.has(t));
    if (!same) { S.current.fitted = false; setHidden(new Set(DEFAULT_HIDDEN)); } else fitView();
  }, [hidden, fitView]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const typing = (e.target as HTMLElement)?.closest("input, textarea, select");
      if (e.key === "Escape") { if (menuOpen) setMenuOpen(false); else if (!typing) setSelected(null); return; }
      if (typing || e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "/") { e.preventDefault(); searchRef.current?.focus(); }
      else if (e.key === "+" || e.key === "=") zoomAt(1.3);
      else if (e.key === "-" || e.key === "_") zoomAt(1 / 1.3);
      else if (e.key === "0") fitView();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [menuOpen, zoomAt, fitView]);

  // ---------- chrome ----------
  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    g?.nodes.forEach((n) => { const k = groupOf(n); c[k] = (c[k] ?? 0) + 1; });
    return Object.entries(c).sort((a, b) => b[1] - a[1]);
  }, [g]);

  if (err) return <div className="center-page"><div className="note note-danger">{err}</div></div>;
  if (!g) return <div className="center-page"><span className="muted">Loading the graph…</span></div>;

  const toggle = (t: string) => setHidden((h) => toggled(h, t));

  return (
    <div className="kbg">
      <header className="kbg-head">
        <a href="/admin/knowledge" className="kbg-logo" aria-label="Unitool, back to Knowledge"><UnitoolLogo height={24} alive={false} /></a>
        <h1 className="kbg-h1">Knowledge graph</h1>
        <div className="kbg-search" role="combobox" aria-expanded={menuOpen && query.trim() !== ""} aria-haspopup="listbox" aria-owns="kbg-results">
          <label htmlFor="kbg-q" className="sr-only">Search notes by title or content</label>
          <input id="kbg-q" ref={searchRef} className="input kbg-input" placeholder="Search notes by title or content  ( / )" autoComplete="off"
                 value={query} aria-controls="kbg-results" aria-activedescendant={hits[active] ? `kbg-hit-${hits[active].id}` : undefined}
                 onChange={(e) => { setQuery(e.target.value); setMenuOpen(true); }}
                 onFocus={() => setMenuOpen(true)}
                 onBlur={() => window.setTimeout(() => setMenuOpen(false), 150)}
                 onKeyDown={(e) => {
                   if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(hits.length - 1, a + 1)); setMenuOpen(true); }
                   else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(0, a - 1)); }
                   else if (e.key === "Enter" && hits[active]) { e.preventDefault(); pick(hits[active]); }
                   else if (e.key === "Escape") { if (!query) (e.target as HTMLInputElement).blur(); setQuery(""); }
                 }} />
          {menuOpen && query.trim() !== "" && (
            <ul id="kbg-results" className="kbg-results" role="listbox" aria-label="Matching notes">
              {searching && hits.length === 0 && <li className="kbg-empty muted small">Searching…</li>}
              {!searching && hits.length === 0 && <li className="kbg-empty muted small">No notes match.</li>}
              {hits.map((h, i) => (
                <li key={h.id} id={`kbg-hit-${h.id}`} role="option" aria-selected={i === active}
                    className={"kbg-hit" + (i === active ? " active" : "")}
                    onMouseDown={(e) => { e.preventDefault(); pick(h); }} onMouseEnter={() => setActive(i)}>
                  <div className="kbg-hit-top">
                    <span className="kb-dot" style={{ background: colorOf(h) }} aria-hidden="true" />
                    <span className="kbg-hit-title">{h.title}</span>
                    <span className="muted small nowrap">{labelOf(h)}{hidden.has(groupOf(h)) ? " · hidden" : ""}</span>
                  </div>
                  {h.snippet && <div className="kbg-snip small muted"><Snippet text={h.snippet} /></div>}
                </li>
              ))}
            </ul>
          )}
        </div>
        <span className="muted small kbg-count">{shown.size.toLocaleString()} of {g.nodes.length.toLocaleString()} notes shown</span>
        <span className="grow" />
        <a href="/admin/knowledge" className="btn btn-tertiary btn-sm">Back to Knowledge</a>
      </header>

      <div className="kbg-legend" role="group" aria-label="Show or hide note types">
        {counts.map(([t, n]) => (
          <button key={t} className={"kb-type" + (hidden.has(t) ? " off" : "")} aria-pressed={!hidden.has(t)} onClick={() => toggle(t)}>
            <span className="kb-dot" style={{ background: GROUP_COLORS[t] ?? "#8d8d8d" }} aria-hidden="true" />{GROUP_LABEL[t] ?? t} · {n.toLocaleString()}
          </button>
        ))}
      </div>

      <div className="kbg-main">
        <div className="kbg-stage" ref={wrapRef}>
          <canvas ref={canvasRef} className="kbg-canvas" role="img"
                  aria-label={`Knowledge graph showing ${shown.size} notes. Use the search box to find and open a note.`} />
          <div className="kbg-controls" role="toolbar" aria-label="Zoom">
            <button className="kbg-ctl" onClick={() => zoomAt(1.3)} aria-label="Zoom in" title="Zoom in (+)">+</button>
            <span className="kbg-zoom small" aria-live="polite">{zoomPct}%</span>
            <button className="kbg-ctl" onClick={() => zoomAt(1 / 1.3)} aria-label="Zoom out" title="Zoom out (−)">−</button>
            <button className="kbg-ctl wide" onClick={() => fitView()} title="Fit the graph to the screen (0)">Fit</button>
            <button className="kbg-ctl wide" onClick={reset} title="Clear selection, search and filters">Reset</button>
            <label className="kbg-check small"><input type="checkbox" checked={showAll} onChange={(e) => setShowAll(e.target.checked)} /> All labels</label>
          </div>
          <p className="kbg-hint small muted">Scroll or pinch to zoom · drag to pan · drag a node to move it · click a node for details · <kbd>/</kbd> search · <kbd>0</kbd> fit</p>
        </div>

        {selected != null && (
          <aside className="kbg-panel" aria-label="Note details">
            {note && note.id === selected
              ? <NoteView note={note} onOpen={focusNode} onCenter={() => focusNode(note.id)} onClose={() => setSelected(null)} />
              : <p className="muted">Loading…</p>}
          </aside>
        )}
      </div>
    </div>
  );
}

function Snippet({ text }: { text: string }) {
  const parts: React.ReactNode[] = [];
  let last = 0, m: RegExpExecArray | null;
  HL.lastIndex = 0;
  while ((m = HL.exec(text))) {
    parts.push(text.slice(last, m.index), <mark key={m.index}>{m[1]}</mark>);
    last = m.index + m[0].length;
  }
  parts.push(text.slice(last).replace(/[\u0002\u0003]/g, ""));
  return <>{parts}</>;
}

function SourceLink({ f }: { f: Fact }) {
  const key = f.sourceRef.match(/\b([A-Z][A-Z0-9]{1,9}-\d+)/)?.[1];
  if (f.sourceType === "jira" && key) return <a href={`https://unicommerce.atlassian.net/browse/${key}`} target="_blank" rel="noreferrer">{f.sourceRef} <External size={11} /></a>;
  if (f.sourceType === "web" && /^https?:\/\//.test(f.sourceRef)) return <a href={f.sourceRef} target="_blank" rel="noreferrer">{f.sourceRef.replace(/^https?:\/\//, "")} <External size={11} /></a>;
  if (f.sourceType === "code") return <span className="mono">{f.sourceRef}{f.commit ? ` @${f.commit.slice(0, 8)}` : ""}</span>;
  return <span>{f.sourceRef}</span>;
}

function NoteView({ note, onOpen, onCenter, onClose }: { note: Note; onOpen: (id: number) => void; onCenter: () => void; onClose: () => void }) {
  const [fullBody, setFullBody] = useState(false);
  const [allLinks, setAllLinks] = useState(false);
  useEffect(() => { setFullBody(false); setAllLinks(false); }, [note.id]);
  const live = note.facts.filter((f) => f.status === "active" || f.status === "stale");
  const old = note.facts.filter((f) => f.status !== "active" && f.status !== "stale");
  const source = note.facts.find((f) => f.sourceType === "web" && /^https?:\/\//.test(f.sourceRef))?.sourceRef;
  const factList = source ? live.filter((f) => f.sourceRef !== source) : live;
  const LINKS = 30;
  const links = allLinks ? note.links : note.links.slice(0, LINKS);
  const body = note.body && !fullBody && note.body.length > 1500 ? note.body.slice(0, 1500) + "…" : note.body;
  return (
    <div className="stack-12">
      <div className="row-between">
        <div className="row-8"><span className="kb-dot" style={{ background: colorOf(note) }} aria-hidden="true" /><span className="muted small">{labelOf(note)} · updated {ago(note.updatedAt)}</span></div>
        <button className="btn btn-text btn-sm" onClick={onClose} aria-label="Close note details">Close</button>
      </div>
      <h2 className="h2 kb-title">{note.title}</h2>
      <div className="row-8 wrap">
        <a className="btn btn-secondary btn-sm" href={`/api/admin/kb/notes/${note.id}/export`} download><Download size={14} /> Export this note</a>
        <button className="btn btn-tertiary btn-sm" onClick={onCenter}>Center in graph</button>
        {source && <a className="btn btn-tertiary btn-sm" href={source} target="_blank" rel="noreferrer">Source page <External size={12} /></a>}
      </div>
      {note.summary && !(note.type === "doc" && note.body) && <p className="kbg-summary">{note.summary}</p>}
      {note.body && (
        <section className="stack-8">
          <h3 className="side-h">Document</h3>
          <div className="kbg-doc md"><ReactMarkdown remarkPlugins={[remarkGfm]}>{body}</ReactMarkdown></div>
          {note.body.length > 1500 && <div><button className="btn btn-text btn-sm" onClick={() => setFullBody(!fullBody)}>{fullBody ? "Show less" : "Show the whole document"}</button></div>}
        </section>
      )}
      <section className="stack-8">
        <h3 className="side-h">Facts ({factList.length})</h3>
        {factList.length === 0 && <p className="muted small">No facts on this note.</p>}
        {factList.map((f) => (
          <div key={f.id} className={"kb-fact" + (f.status === "stale" ? " stale" : "")}>
            <div className="kb-fact-text">{f.text}</div>
            <div className="kb-fact-meta">
              <span className={"chip " + (f.status === "stale" ? "chip-danger" : f.kind === "code" ? "chip-purple" : f.kind === "seed" ? "chip-grey" : "chip-success")}>
                {f.status === "stale" ? "Stale" : f.kind === "tenant_server" ? "Tenant" : f.kind[0].toUpperCase() + f.kind.slice(1)}
              </span>
              <span className="small muted min0"><SourceLink f={f} /></span>
              {f.createdAt && <span className="small muted">· {ago(f.createdAt)}</span>}
            </div>
            {f.status === "stale" && <div className="small kb-stale"><Alert size={12} color="#b71c1c" /> The cited code changed since this was saved.</div>}
          </div>
        ))}
        {old.length > 0 && <details><summary className="small muted">{old.length} older or archived facts</summary>{old.map((f) => <div key={f.id} className="kb-fact old"><div className="kb-fact-text">{f.text}</div><div className="small muted">{f.status} · <SourceLink f={f} /></div></div>)}</details>}
      </section>
      {note.links.length > 0 && (
        <section className="stack-8">
          <h3 className="side-h">Linked notes ({note.links.length.toLocaleString()})</h3>
          <div className="chips">
            {links.map((l) => (
              <button key={l.id} className="kb-link" onClick={() => onOpen(l.id)} title={labelOf(l)}>
                <span className="kb-dot" style={{ background: colorOf(l) }} aria-hidden="true" />{l.title}
              </button>
            ))}
          </div>
          {note.links.length > LINKS && <div><button className="btn btn-text btn-sm" onClick={() => setAllLinks(!allLinks)}>{allLinks ? "Show fewer" : `Show all ${note.links.length.toLocaleString()}`}</button></div>}
        </section>
      )}
    </div>
  );
}
