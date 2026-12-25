import { forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY, Simulation, SimulationNodeDatum } from "d3-force";
import { Graph, groupOf } from "./kb";

/** A node to place. `r` is its drawn radius. */
export type LNode = SimulationNodeDatum & { id: number; slug: string; type: string; r: number };
type LLink = { source: number; target: number };
/** One disconnected graph, drawn as its own cluster. `sim` is null where positions are computed, not simulated. */
export type Galaxy<N extends LNode> = { key: string; label: string; x: number; y: number; r: number; nodes: N[]; sim: Simulation<N, undefined> | null };
type Disc = SimulationNodeDatum & { r: number };

const LABELS: Record<string, string> = { main: "Unitool knowledge", doc_support: "Support articles", doc_api: "API docs", oncall: "uniware-oncall" };
const GOLDEN = Math.PI * (3 - Math.sqrt(5));

/** Which separate graph each note belongs to. A help-site hub ("topic") goes with the pages it links to. */
export function galaxyKeys(g: Graph): Map<number, string> {
  const keys = new Map<number, string>();
  for (const n of g.nodes) {
    const grp = groupOf(n);
    keys.set(n.id, grp.startsWith("oncall") ? "oncall" : grp.startsWith("doc_") ? grp : "main");
  }
  const topics = new Set(g.nodes.filter((n) => n.type === "topic").map((n) => n.id));
  const votes = new Map<number, Record<string, number>>();
  for (const e of g.edges) for (const [a, b] of [[e.source, e.target], [e.target, e.source]]) {
    const k = keys.get(b);
    if (topics.has(a) && !topics.has(b) && k) { const v = votes.get(a) ?? {}; v[k] = (v[k] ?? 0) + 1; votes.set(a, v); }
  }
  votes.forEach((v, id) => keys.set(id, Object.entries(v).sort((a, b) => b[1] - a[1])[0][0]));
  return keys;
}

/** Packs discs around the first one, which stays in the middle. Returns the radius of the whole. */
function pack(discs: Disc[], gap: number): number {
  const [hub, ...rest] = discs;
  hub.fx = hub.x = 0; hub.fy = hub.y = 0;
  let area = hub.r * hub.r;
  rest.sort((a, b) => b.r - a.r).forEach((d, i) => {
    area += (d.r + gap) ** 2;
    d.x = Math.sqrt(area) * Math.cos(i * GOLDEN); d.y = Math.sqrt(area) * Math.sin(i * GOLDEN);
  });
  forceSimulation(discs).force("collide", forceCollide<Disc>((d) => d.r + gap / 2).iterations(4))
    .force("x", forceX(0).strength(0.08)).force("y", forceY(0).strength(0.08)).stop().tick(200);
  return Math.max(...discs.map((d) => Math.hypot(d.x!, d.y!) + d.r));
}

/**
 * The on-call graph is a tree of thousands of notes, which a force simulation takes many seconds to lay out. So its places
 * are computed: fixes ring their issue, issues spiral round their sub-module, sub-modules sit round their module.
 * Parents come from the whole graph, so an issue stays with its sub-module even while sub-modules are hidden.
 */
function placeOncall<N extends LNode>(nodes: N[], g: Graph, keys: Map<number, string>) {
  const LEVEL: Record<string, number> = { oncall_root: 0, oncall_module: 1, oncall_submodule: 2, oncall_issue: 3, oncall_solution: 4 };
  const all = new Map(g.nodes.filter((n) => keys.get(n.id) === "oncall").map((n) => [n.id, n]));
  const drawn = new Map(nodes.map((n) => [n.id, n]));
  const children = new Map<number, number[]>(), hasParent = new Set<number>();
  for (const e of g.edges) {
    const a = all.get(e.source), b = all.get(e.target);
    if (!a || !b) continue;
    const [up, down] = LEVEL[a.type] < LEVEL[b.type] ? [a, b] : [b, a];
    if (LEVEL[down.type] - LEVEL[up.type] !== 1 || hasParent.has(down.id)) continue;
    hasParent.add(down.id);
    if (!children.has(up.id)) children.set(up.id, []);
    children.get(up.id)!.push(down.id);
  }
  const kids = (id: number) => children.get(id) ?? [];
  const at = new Map<number, [number, number]>();                       // offset from the parent
  const rOf = (id: number) => drawn.get(id)?.r ?? 0;

  const size = (id: number): number => {
    const type = all.get(id)!.type, below = kids(id);
    if (type === "oncall_solution") return rOf(id);
    if (type === "oncall_issue") {
      const seen = below.filter((k) => drawn.has(k));
      if (!seen.length) return rOf(id);
      const rs = Math.max(...seen.map(rOf)), ring = Math.max(rOf(id) + rs + 5, ((rs + 2) * seen.length) / Math.PI);
      seen.forEach((k, i) => { const t = (2 * Math.PI * i) / seen.length + id; at.set(k, [ring * Math.cos(t), ring * Math.sin(t)]); });
      return ring + rs;
    }
    if (type === "oncall_submodule") {
      const cells = below.map((k) => ({ k, r: size(k) })).filter((c) => c.r > 0).sort((a, b) => b.r - a.r);
      let area = (Math.max(rOf(id), 8) + (cells[0]?.r ?? 0) + 6) ** 2, far = rOf(id);
      cells.forEach((c, i) => {
        const d = Math.sqrt(area);
        at.set(c.k, [d * Math.cos(i * GOLDEN), d * Math.sin(i * GOLDEN)]);
        area += 1.35 * (c.r + 3) ** 2;
        far = Math.max(far, d + c.r);
      });
      return far;
    }
    const discs: (Disc & { id?: number })[] = [{ r: Math.max(rOf(id), 12) }, ...below.map((k) => ({ id: k, r: Math.max(size(k), 6) }))];
    const r = pack(discs, type === "oncall_module" ? 45 : 170);
    discs.forEach((d) => { if (d.id != null) at.set(d.id, [d.x!, d.y!]); });
    return r;
  };
  const put = (id: number, x: number, y: number) => {
    const n = drawn.get(id);
    if (n) { n.x = x; n.y = y; }
    for (const k of kids(id)) { const [dx, dy] = at.get(k) ?? [0, 0]; put(k, x + dx, y + dy); }
  };
  const tops = [...all.keys()].filter((id) => !hasParent.has(id));      // the root, and anything left without a parent
  const discs = tops.map((id) => ({ id, r: size(id) })).filter((d) => d.r > 0).sort((a, b) => b.r - a.r) as (Disc & { id: number })[];
  if (discs.length) pack(discs, 60);
  discs.forEach((d) => put(d.id, d.x!, d.y!));
}

/**
 * Lays out every separate graph on its own, then sets them apart with empty space between, like galaxies.
 * Writes x and y on the nodes. Nodes that already have a place (from `before`) keep it as their starting point.
 */
export function layoutGalaxies<N extends LNode>(g: Graph, nodes: N[], links: LLink[], before: Galaxy<N>[] = []): Galaxy<N>[] {
  const keys = galaxyKeys(g), byKey = new Map<string, N[]>();
  for (const n of nodes) { const k = keys.get(n.id)!; if (!byKey.has(k)) byKey.set(k, []); byKey.get(k)!.push(n); }
  const old = new Map(before.map((b) => [b.key, b]));

  const out: Galaxy<N>[] = [...byKey].map(([key, own]) => {
    let sim: Simulation<N, undefined> | null = null;
    if (key === "oncall" && own.some((n) => n.type === "oncall_issue" || n.type === "oncall_solution")) placeOncall(own, g, keys);
    else {
      const o = old.get(key), fresh = own.filter((n) => n.x == null).length;
      for (const n of own) if (n.x != null && o) { n.x -= o.x; n.y! -= o.y; }
      const ids = new Set(own.map((n) => n.id)), big = own.length > 600, warm = !!o?.sim && fresh < own.length * 0.3;
      sim = forceSimulation(own)
        .force("link", forceLink<N, { source: number | N; target: number | N }>(links.filter((l) => ids.has(l.source) && ids.has(l.target)).map((l) => ({ ...l })))
          .id((d) => d.id).distance(big ? 34 : 55).strength(0.5))
        .force("charge", forceManyBody<N>().strength(big ? -70 : -150).distanceMax(900).theta(0.95))
        .force("collide", forceCollide<N>().radius((d) => d.r + 3))
        .force("x", forceX<N>(0).strength(0.06)).force("y", forceY<N>(0).strength(0.06))
        .stop().alpha(warm ? 0.3 : 1);
      sim.tick(warm ? 80 : big ? 220 : 300);
    }
    // centre the cluster on its own middle
    let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
    for (const n of own) { x0 = Math.min(x0, n.x!); x1 = Math.max(x1, n.x!); y0 = Math.min(y0, n.y!); y1 = Math.max(y1, n.y!); }
    const mx = (x0 + x1) / 2, my = (y0 + y1) / 2;
    let r = 0;
    for (const n of own) { n.x! -= mx; n.y! -= my; r = Math.max(r, Math.hypot(n.x!, n.y!) + n.r); }
    return { key, label: LABELS[key], x: 0, y: 0, r, nodes: own, sim };
  }).sort((a, b) => b.r - a.r);

  // Biggest first, then each next one as close to the middle as it fits, preferring the sides (screens are wide).
  const gap = Math.max(160, (out[0]?.r ?? 0) * 0.3);
  out.forEach((c, i) => {
    if (i === 0) return;
    let best = Infinity;
    for (let a = 0; a < 72; a++) for (const p of out.slice(0, i)) {
      const t = (a * Math.PI) / 36, d = p.r + c.r + gap, x = p.x + d * Math.cos(t), y = p.y + d * Math.sin(t);
      const cost = Math.hypot(x, y * 1.6);
      if (cost < best - 1e-6 && out.slice(0, i).every((q) => Math.hypot(q.x - x, q.y - y) >= q.r + c.r + gap - 1e-6)) { best = cost; c.x = x; c.y = y; }
    }
  });
  for (const c of out) {
    for (const n of c.nodes) { n.x! += c.x; n.y! += c.y; }
    c.sim?.force("x", forceX<N>(c.x).strength(0.06)).force("y", forceY<N>(c.y).strength(0.06));
  }
  return out;
}
