// Shared knowledge-graph types, colours and grouping for the Knowledge page and the full graph view.
export type GNode = { id: number; slug: string; title: string; type: string; facts: number; stale: number; updatedAt: string | null };
export type GEdge = { source: number; target: number; rel: string };
export type Stats = { notes: number; links: number; facts: number; stale: number; lookups7d: number; saved7d: number; rejected7d: number };
export type Graph = { nodes: GNode[]; edges: GEdge[]; stats: Stats };
export type Fact = { id: number; kind: string; text: string; sourceType: string; sourceRef: string; commit: string; anchor: string; status: string; skillId: string; createdAt: string | null };
export type Note = { id: number; slug: string; title: string; type: string; summary: string; body: string; updatedAt: string | null; links: { id: number; slug: string; title: string; type: string }[]; facts: Fact[] };
export type Hit = { id: number; slug: string; title: string; type: string; match: "title" | "content"; snippet: string };

// Categorical colours, distinct in lightness as well as hue.
export const GROUP_COLORS: Record<string, string> = {
  code_component: "#5d3c8c", table: "#1f87c2", setting: "#946500", flow: "#8a5fa8", lesson: "#c89211",
  ticket: "#336918", incident_pattern: "#b71c1c", tenant: "#0b6e6e", server: "#424242", domain: "#4a2674",
  runbook: "#84a436", topic: "#8d8d8d", doc_support: "#1f6fc5", doc_api: "#c2185b", doc: "#1f6fc5",
  oncall: "#7a3b00", oncall_issue: "#d2601a", oncall_solution: "#2e7d6b",
};
export const GROUP_LABEL: Record<string, string> = {
  code_component: "Code", table: "Table", setting: "Setting", flow: "Flow", lesson: "Lesson", ticket: "Ticket",
  incident_pattern: "Incident", tenant: "Tenant", server: "Server", domain: "Module", runbook: "Runbook", topic: "Topic",
  doc_support: "Support articles", doc_api: "API docs", doc: "Doc",
  oncall: "On-call modules", oncall_issue: "On-call issues", oncall_solution: "On-call fixes",
};
/** Help-site pages (~1,100) and the uniware-oncall graph (thousands of issues) are hidden until switched on. */
export const DEFAULT_HIDDEN = ["doc_support", "doc_api", "oncall", "oncall_issue", "oncall_solution"];

/** Display group: splits "doc" notes into support-portal articles and API pages; joins the on-call root and modules. */
export function groupOf(n: { type: string; slug: string }): string {
  if (["oncall_root", "oncall_module", "oncall_submodule"].includes(n.type)) return "oncall";
  if (n.type !== "doc") return n.type;
  return n.slug.startsWith("doc/apidocs/") ? "doc_api" : "doc_support";
}
export const colorOf = (n: { type: string; slug: string }) => GROUP_COLORS[groupOf(n)] ?? "#8d8d8d";
export const labelOf = (n: { type: string; slug: string }) => {
  const g = groupOf(n);
  return g === "doc_support" ? "Support article" : g === "doc_api" ? "API doc" : GROUP_LABEL[g] ?? n.type;
};
export function radius(n: GNode, degree = 0) { return 5 + Math.min(10, Math.sqrt(n.facts) * 3 + Math.sqrt(degree) * 0.6); }

/**
 * Nodes left after the type filter. A topic hub whose every link goes to a hidden type
 * (the help-site category hubs while docs are off) is dropped too, so it does not float alone.
 */
export function visibleNodes(g: Graph, hidden: Set<string>): Set<number> {
  const shown = new Set(g.nodes.filter((n) => !hidden.has(groupOf(n))).map((n) => n.id));
  const deg = new Map<number, number>(), visDeg = new Map<number, number>();
  for (const e of g.edges) {
    for (const [a, b] of [[e.source, e.target], [e.target, e.source]]) {
      deg.set(a, (deg.get(a) ?? 0) + 1);
      if (shown.has(b)) visDeg.set(a, (visDeg.get(a) ?? 0) + 1);
    }
  }
  for (const n of g.nodes) if (n.type === "topic" && shown.has(n.id) && (deg.get(n.id) ?? 0) > 0 && !visDeg.get(n.id)) shown.delete(n.id);
  return shown;
}

/** Shows or hides a group. On-call notes come with the levels above them, so they are never drawn without their links. */
export function toggled(hidden: Set<string>, group: string): Set<string> {
  const next = new Set(hidden), levels = ["oncall", "oncall_issue", "oncall_solution"], at = levels.indexOf(group);
  const show = hidden.has(group);
  for (const x of at < 0 ? [group] : show ? levels.slice(0, at + 1) : levels.slice(at)) if (show) next.delete(x); else next.add(x);
  return next;
}
