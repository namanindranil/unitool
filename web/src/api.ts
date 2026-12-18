/** A tool = MCP servers + one or more skills. (Named Skill in code for history.) */
export type Skill = {
  id: string; name: string; mark: string; description: string; skills: string[]; repos: string[]; connections: string[];
  starterPrompts: string[]; available: boolean; granted: boolean; requested: boolean; model: string; effort: string;
  recommendedModel: string; everyone: boolean; ownerTeam: string; claudeMode: ClaudeMode; models: string[];
  version: number; claudeBlocked: string | null; budget: Budget | null;
};
export type ClaudeMode = "org_key" | "user_login";
export type Budget = {
  userCap: number; userSpent: number; toolCap: number; toolSpent: number; left: number; warning: boolean;
  resetsAt: string | null; toolLeftOut: boolean;
};
export type ClaudeLogin = {
  connected: boolean; last4: string; connectedAt: string | null; error: string; expiresAt: string | null;
  expiresSoon: boolean; expired: boolean;
};
export function day(iso: string | null): string {
  return iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" }) : "";
}
export type Role = "member" | "team_admin" | "super_admin";
export type TeamRef = { id: number; name: string; system: boolean };
export type Me = {
  id: number; email: string; name: string; picture: string; role: Role; isAdmin: boolean; isTeamAdmin: boolean;
  locked: boolean; team: TeamRef | null;
  skills: string[]; extraSkills: string[]; jira: { connected: boolean; displayName: string; email: string };
  kapture: { connected: boolean; username: string; displayName: string };
  claude: ClaudeLogin;
  breakGlassLastUse?: { username: string; at: string } | null;
};
export const ROLE_LABEL: Record<Role, string> = { member: "Member", team_admin: "Team admin", super_admin: "Super admin" };
export type RunEventT = { id?: number; kind: string; text?: string; category?: string; name?: string; size?: number; tool?: string; runId?: string };
export type RunT = {
  id: string; status: string; error: string; durationMs: number; costUsd: number; toolCalls: number; guardBlocks: number;
  codeShas: Record<string, string>; events: RunEventT[]; startedAt: string | null;
};
export type Proposal = {
  id: string; runId: string; kind: string; target: string; body: string; status: string;
  result: { commentId?: string; url?: string; error?: string }; createdAt: string;
};
export type MessageT = { id: number; role: "user" | "assistant"; content: string; runId: string | null; at: string };
export type Conversation = {
  id: string; skillId: string; title: string; busy: boolean; lastEventId: number; model: string;
  mode: "chat" | "test" | "build"; targetToolId: string | null;
  messages: MessageT[]; runs: RunT[]; proposals: Proposal[];
};
export type ConversationSummary = { id: string; skillId: string; title: string; updatedAt: string; mode: "chat" | "test" | "build" };

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

/** The server's CSRF token, from the readable us_csrf cookie. Sent back on every state-changing request. */
function csrfToken(): string {
  const m = document.cookie.match(/(?:^|;\s*)us_csrf=([^;]+)/);
  return m ? decodeURIComponent(m[1]) : "";
}

async function req<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET") headers["X-CSRF-Token"] = csrfToken();
  const r = await fetch(path, {
    method, credentials: "same-origin", headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) {
    let msg = r.statusText;
    try {
      const j = await r.json();
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
      if (j.requestId) msg += ` (reference ${j.requestId})`;
    } catch { /* not json */ }
    throw new ApiError(r.status, msg);
  }
  return r.json() as Promise<T>;
}

export const api = {
  get: <T,>(p: string) => req<T>("GET", p),
  post: <T,>(p: string, b: unknown = {}) => req<T>("POST", p, b),
  put: <T,>(p: string, b: unknown) => req<T>("PUT", p, b),
  patch: <T,>(p: string, b: unknown) => req<T>("PATCH", p, b),
  del: <T,>(p: string) => req<T>("DELETE", p),
};

export const MODEL_LABEL: Record<string, string> = {
  "claude-haiku-5-5": "Haiku 5.5", "claude-sonnet-5-5": "Sonnet 5.5", "claude-opus-5-5": "Opus 5.5",
};
export function modelLabel(id: string): string {
  return MODEL_LABEL[id] ?? id.replace("claude-", "");
}
export function money(n: number): string {
  return "$" + (n < 10 ? n.toFixed(2) : n.toFixed(0));
}
export function duration(ms: number): string {
  if (!ms) return "0 s";
  const s = Math.round(ms / 1000);
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60 ? (s % 60) + " s" : ""}`.trim();
}
export function tokens(n: number): string {
  return n >= 1_000_000 ? (n / 1_000_000).toFixed(1) + "M" : n >= 1000 ? Math.round(n / 1000) + "k" : String(n);
}
export function ago(iso: string | null): string {
  if (!iso) return "never";
  const d = (Date.now() - new Date(iso).getTime()) / 1000;
  if (d < 60) return "just now";
  if (d < 3600) return `${Math.floor(d / 60)} min ago`;
  if (d < 86400) return `${Math.floor(d / 3600)} h ago`;
  return `${Math.floor(d / 86400)} d ago`;
}
