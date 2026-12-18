import { useState } from "react";
import { api, Me } from "../api";
import { Link } from "../router";
import { UnitoolLogo } from "./UnitoolLogo";

const ic = { width: 20, height: 20, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.6,
  strokeLinecap: "round" as const, strokeLinejoin: "round" as const, "aria-hidden": true };
const Icons = {
  chat: <svg {...ic}><path d="M4 5h16v11H9l-5 4z" /></svg>,
  plug: <svg {...ic}><path d="M9 3v5M15 3v5M7 8h10v3a5 5 0 0 1-10 0zM12 16v5" /></svg>,
  users: <svg {...ic}><circle cx="9" cy="8" r="3" /><path d="M3 20c0-3.3 2.7-6 6-6s6 2.7 6 6M16 4a3 3 0 0 1 0 6M21 20c0-2.6-1.6-4.8-4-5.6" /></svg>,
  usage: <svg {...ic}><path d="M4 20V10M10 20V4M16 20v-7M22 20H2" /></svg>,
  graph: <svg {...ic}><circle cx="6" cy="6" r="2.5" /><circle cx="18" cy="7" r="2.5" /><circle cx="12" cy="18" r="2.5" /><path d="M8.3 7l7.2.2M7.2 8.2l3.7 7.6M16.9 9.3l-3.8 6.5" /></svg>,
  audit: <svg {...ic}><path d="M8 4h11v16H8zM5 7v13h11M11 9h5M11 13h5" /></svg>,
  team: <svg {...ic}><rect x="3" y="4" width="18" height="16" rx="2" /><circle cx="9" cy="11" r="2" /><circle cx="15" cy="11" r="2" /><path d="M6 17c.6-1.6 1.8-2.5 3-2.5s2.4.9 3 2.5M12 17c.6-1.6 1.8-2.5 3-2.5s2.4.9 3 2.5" /></svg>,
  link: <svg {...ic}><path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1" /></svg>,
  tools: <svg {...ic}><path d="M14.5 6.5a4 4 0 0 0-5.3 5.2L4 17l3 3 5.3-5.2a4 4 0 0 0 5.2-5.3l-2.4 2.4-2.6-.6-.6-2.6z" /></svg>,
};

export function Header({ me }: { me: Me }) {
  const initials = me.name.split(/[\s.]+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
  return (
    <header className="ut-header">
      <Link to="/" className="ut-brand"><UnitoolLogo height={30} /></Link>
      <span className="ut-scope" title="Pilot: runs on the owner's Claude subscription and Mac. Production moves to the org API key.">Pilot</span>
      <div className="grow" />
      <div className="me">
        <span className="avatar" aria-hidden="true">{initials}</span>
        <div className="me-text">
          <span className="me-name">{me.name}</span>
          <span className="me-role">{me.isAdmin ? "Super admin" : me.team && !me.team.system ? `${me.team.name}${me.isTeamAdmin ? " · admin" : ""}` : "No team yet"}</span>
        </div>
        <button className="btn btn-secondary btn-sm" onClick={async () => { await api.post("/auth/logout"); location.href = "/"; }}>Sign out</button>
      </div>
    </header>
  );
}

export function InfoBar() {
  const key = "ut-infobar-dismissed";
  const [hidden, setHidden] = useState(() => { try { return localStorage.getItem(key) === "1"; } catch { return false; } });
  if (hidden) return null;
  return (
    <div className="ut-info" role="status">
      <span className="ut-info-tag">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M12 11v6M12 7.5v.5" /></svg>
        Information
      </span>
      <span className="ut-info-text">Ask a tool about any CR or Kapture ticket. Every Jira write waits for your approval.</span>
      <button className="ut-info-close" aria-label="Dismiss" onClick={() => { setHidden(true); try { localStorage.setItem(key, "1"); } catch { /* private window */ } }}>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" /></svg>
      </button>
    </div>
  );
}

export function Rail({ me, path }: { me: Me; path: string }) {
  const items = [
    { to: "/", label: "Chat", icon: Icons.chat, active: path === "/" || path.startsWith("/c/") },
    { to: "/connections", label: "Connections", icon: Icons.plug, active: path.startsWith("/connections") },
  ];
  const admin = me.isAdmin ? [
    { to: "/admin/users", label: "Users and access", icon: Icons.users, active: path.startsWith("/admin/users") || path === "/admin" },
    { to: "/admin/teams", label: "Teams", icon: Icons.team, active: path.startsWith("/admin/teams") },
    { to: "/admin/tools", label: "Tools", icon: Icons.tools, active: path.startsWith("/admin/tools") },
    { to: "/admin/connectors", label: "Connectors", icon: Icons.link, active: path.startsWith("/admin/connectors") },
    { to: "/admin/usage", label: "Usage and cost", icon: Icons.usage, active: path.startsWith("/admin/usage") },
    { to: "/admin/knowledge", label: "Knowledge", icon: Icons.graph, active: path.startsWith("/admin/knowledge") },
    { to: "/admin/audit", label: "Audit log", icon: Icons.audit, active: path.startsWith("/admin/audit") },
  ] : me.isTeamAdmin ? [
    { to: "/admin/team", label: "My team", icon: Icons.team, active: path.startsWith("/admin/team") && !path.startsWith("/admin/team-usage") || path === "/admin" },
    { to: "/admin/team-usage", label: "Team usage", icon: Icons.usage, active: path.startsWith("/admin/team-usage") },
    { to: "/admin/tools", label: "Our tools", icon: Icons.tools, active: path.startsWith("/admin/tools") || path.startsWith("/admin/shares") },
    { to: "/admin/connectors", label: "Connectors", icon: Icons.link, active: path.startsWith("/admin/connectors") },
  ] : [];
  const row = (i: typeof items[number]) => (
    <Link key={i.to} to={i.to} className={"ut-rail-item" + (i.active ? " active" : "")} aria-current={i.active ? "page" : undefined}>
      {i.icon}<span className="ut-rail-tip">{i.label}</span><span className="sr-only">{i.label}</span>
    </Link>
  );
  return (
    <nav className="ut-rail" aria-label="Main">
      {items.map(row)}
      {admin.length > 0 && <span className="ut-rail-sep" aria-hidden="true" />}
      {admin.map(row)}
    </nav>
  );
}
