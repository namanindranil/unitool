import { Fragment, useCallback, useEffect, useState } from "react";
import { ago, api, duration, Me, money, Skill, tokens } from "../api";
import { Link } from "../router";
import { Knowledge } from "./Knowledge";

type AUser = { id: number; email: string; name: string; isAdmin: boolean; disabled: boolean; role: { id: number; name: string } | null; skills: string[]; extraSkills: string[]; lastSeenAt: string | null };
type ARole = { id: number; name: string; description: string; skills: string[]; userCount: number };
type AReq = { id: number; skillId: string; createdAt: string; user: { id: number; name: string; email: string; role: string | null; roleId: number | null } };
type Acc = { runs: number; failed: number; costUsd: number; inputTokens: number; outputTokens: number; cacheReadTokens: number; durationMs: number; toolCalls: number; guardBlocks: number };
type Usage = {
  days: number; total: Acc;
  byUser: (Acc & { user: { id: number; name: string; email: string; role: string | null }; lastRunAt: string | null; skills: (Acc & { skillId: string; name: string })[]; writes: { drafted: number; posted: number; discarded: number } })[];
  bySkill: (Acc & { skillId: string; name: string })[];
  byDay: (Acc & { day: string })[];
};
type AuditRow = { id: number; at: string; action: string; skillId: string; target: string; outcome: string; detail: Record<string, unknown>; user: { id: number; name: string } | null };

export function Admin({ path, skills }: { path: string; skills: Skill[]; me: Me }) {
  const tab = path.startsWith("/admin/usage") ? "usage" : path.startsWith("/admin/audit") ? "audit"
    : path.startsWith("/admin/knowledge") ? "knowledge" : "users";
  return (
    <main className="page page-wide">
      <nav aria-label="Admin" className="subnav">
        <Link to="/admin/users" className={"subnav-link" + (tab === "users" ? " active" : "")}>Users and access</Link>
        <Link to="/admin/usage" className={"subnav-link" + (tab === "usage" ? " active" : "")}>Usage and cost</Link>
        <Link to="/admin/knowledge" className={"subnav-link" + (tab === "knowledge" ? " active" : "")}>Knowledge</Link>
        <Link to="/admin/audit" className={"subnav-link" + (tab === "audit" ? " active" : "")}>Audit log</Link>
      </nav>
      {tab === "users" && <UsersTab skills={skills} />}
      {tab === "usage" && <UsageTab />}
      {tab === "audit" && <AuditTab skills={skills} />}
      {tab === "knowledge" && <Knowledge />}
    </main>
  );
}

function UsersTab({ skills }: { skills: Skill[] }) {
  const [users, setUsers] = useState<AUser[]>([]);
  const [roles, setRoles] = useState<ARole[]>([]);
  const [reqs, setReqs] = useState<AReq[]>([]);
  const [error, setError] = useState("");
  const [newUser, setNewUser] = useState({ email: "", name: "", roleId: "" });
  const [newRole, setNewRole] = useState("");
  const load = useCallback(async () => {
    const [u, r, q] = await Promise.all([api.get<AUser[]>("/api/admin/users"), api.get<ARole[]>("/api/admin/roles"), api.get<AReq[]>("/api/admin/requests")]);
    setUsers(u); setRoles(r); setReqs(q);
  }, []);
  useEffect(() => { load(); }, [load]);
  const run = async (fn: () => Promise<unknown>) => { setError(""); try { await fn(); await load(); } catch (e) { setError((e as Error).message); } };
  const skillName = (id: string) => skills.find((s) => s.id === id)?.name ?? id;

  return (
    <div className="stack-24">
      <div className="page-head">
        <h1 className="h1">Users and access</h1>
        <p className="lead">A role decides which skills a user sees. Admins see every skill and manage everything here.</p>
      </div>
      {error && <div className="note note-danger">{error}</div>}

      {reqs.map((r) => (
        <div key={r.id} className="note note-warning request" role="status">
          <span className="grow"><b>{r.user.name}</b> ({r.user.role ?? "no role"}) asked for <b>{skillName(r.skillId)}</b> · {ago(r.createdAt)}</span>
          <button className="btn btn-text btn-sm" onClick={() => run(() => api.post(`/api/admin/requests/${r.id}`, { decision: "decline" }))}>Decline</button>
          <button className="btn btn-secondary btn-sm" onClick={() => run(() => api.post(`/api/admin/requests/${r.id}`, { decision: "grant_user" }))}>Grant to {r.user.name.split(" ")[0]} only</button>
          {r.user.roleId && <button className="btn btn-primary btn-sm" onClick={() => run(() => api.post(`/api/admin/requests/${r.id}`, { decision: "grant_role" }))}>Add to {r.user.role} role</button>}
        </div>
      ))}

      <section className="stack-12">
        <div className="row-between"><h2 className="h2">Users</h2></div>
        <form className="inline-form" onSubmit={(e) => { e.preventDefault(); run(async () => { await api.post("/api/admin/users", { email: newUser.email, name: newUser.name, roleId: newUser.roleId ? Number(newUser.roleId) : null }); setNewUser({ email: "", name: "", roleId: "" }); }); }}>
          <label className="sr-only" htmlFor="nu-email">Email</label>
          <input id="nu-email" className="input" type="email" required placeholder="name@unicommerce.com" value={newUser.email} onChange={(e) => setNewUser({ ...newUser, email: e.target.value })} />
          <label className="sr-only" htmlFor="nu-name">Name</label>
          <input id="nu-name" className="input" placeholder="Name (optional)" value={newUser.name} onChange={(e) => setNewUser({ ...newUser, name: e.target.value })} />
          <label className="sr-only" htmlFor="nu-role">Role</label>
          <select id="nu-role" className="input" value={newUser.roleId} onChange={(e) => setNewUser({ ...newUser, roleId: e.target.value })}>
            <option value="">No role</option>{roles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
          </select>
          <button className="btn btn-primary" type="submit">Add user</button>
        </form>
        <div className="card table-wrap">
          <table className="table">
            <thead><tr><th>User</th><th>Role</th><th>Extra skills</th><th>Skills they see</th><th>Admin</th><th>Active</th><th>Last seen</th></tr></thead>
            <tbody>
              {users.map((u) => (
                <tr key={u.id} className={u.disabled ? "row-disabled" : ""}>
                  <td><div className="strong">{u.name}</div><div className="muted small">{u.email}</div></td>
                  <td>
                    <label className="sr-only" htmlFor={`role-${u.id}`}>Role for {u.name}</label>
                    <select id={`role-${u.id}`} className="input input-sm" value={u.role?.id ?? ""}
                            onChange={(e) => run(() => api.patch(`/api/admin/users/${u.id}`, e.target.value ? { roleId: Number(e.target.value) } : { clearRole: true }))}>
                      <option value="">No role</option>{roles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
                    </select>
                  </td>
                  <td>
                    <div className="checks">
                      {skills.map((s) => (
                        <label key={s.id} className="check">
                          <input type="checkbox" checked={u.extraSkills.includes(s.id)}
                                 onChange={(e) => run(() => api.patch(`/api/admin/users/${u.id}`, { extraSkills: e.target.checked ? [...u.extraSkills, s.id] : u.extraSkills.filter((x) => x !== s.id) }))} />
                          {s.name}
                        </label>
                      ))}
                    </div>
                  </td>
                  <td><div className="chips">{u.skills.length ? u.skills.map((s) => <span key={s} className="chip chip-purple">{skillName(s)}</span>) : <span className="muted small">None</span>}</div></td>
                  <td><input type="checkbox" aria-label={`Admin: ${u.name}`} checked={u.isAdmin} onChange={(e) => run(() => api.patch(`/api/admin/users/${u.id}`, { isAdmin: e.target.checked }))} /></td>
                  <td><input type="checkbox" aria-label={`Active: ${u.name}`} checked={!u.disabled} onChange={(e) => run(() => api.patch(`/api/admin/users/${u.id}`, { disabled: !e.target.checked }))} /></td>
                  <td className="muted">{ago(u.lastSeenAt)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="stack-12">
        <div className="row-between">
          <div><h2 className="h2">Roles and skills</h2><span className="muted small">Tick a box to give everyone in that role the skill. It applies from their next message.</span></div>
          <form className="inline-form" onSubmit={(e) => { e.preventDefault(); if (newRole.trim()) run(async () => { await api.post("/api/admin/roles", { name: newRole.trim(), skills: [] }); setNewRole(""); }); }}>
            <label className="sr-only" htmlFor="new-role">New role name</label>
            <input id="new-role" className="input" placeholder="New role, e.g. Support L2" value={newRole} onChange={(e) => setNewRole(e.target.value)} />
            <button className="btn btn-secondary" type="submit">Add role</button>
          </form>
        </div>
        <div className="card table-wrap">
          <table className="table matrix">
            <thead><tr><th>Role</th>{skills.map((s) => <th key={s.id} className="center">{s.name}</th>)}<th /></tr></thead>
            <tbody>
              <tr><th scope="row"><div>Admin</div><div className="muted small">Every skill</div></th>{skills.map((s) => <td key={s.id} className="center"><input type="checkbox" checked disabled aria-label={`Admin: ${s.name}`} /></td>)}<td /></tr>
              {roles.map((r) => (
                <tr key={r.id}>
                  <th scope="row"><div>{r.name}</div><div className="muted small">{r.userCount} {r.userCount === 1 ? "user" : "users"}</div></th>
                  {skills.map((s) => (
                    <td key={s.id} className="center">
                      <input type="checkbox" aria-label={`${r.name}: ${s.name}`} checked={r.skills.includes(s.id)}
                             onChange={(e) => run(() => api.put(`/api/admin/roles/${r.id}`, { name: r.name, description: r.description, skills: e.target.checked ? [...r.skills, s.id] : r.skills.filter((x) => x !== s.id) }))} />
                    </td>
                  ))}
                  <td><button className="btn btn-text btn-sm" onClick={() => { if (confirm(`Delete role ${r.name}? Its users keep their accounts but lose its skills.`)) run(() => api.del(`/api/admin/roles/${r.id}`)); }}>Delete</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

function UsageTab() {
  const [days, setDays] = useState(30);
  const [u, setU] = useState<Usage | null>(null);
  const [open, setOpen] = useState<number | null>(null);
  useEffect(() => { api.get<Usage>(`/api/admin/usage?days=${days}`).then(setU); }, [days]);
  if (!u) return <p className="muted">Loading…</p>;
  const maxDay = Math.max(0.01, ...u.byDay.map((d) => d.costUsd));
  const posted = u.byUser.reduce((n, x) => n + x.writes.posted, 0);
  return (
    <div className="stack-24">
      <div className="row-between">
        <div className="page-head"><h1 className="h1">Usage and cost</h1><p className="lead">Runs, cost and skills used by each person.</p></div>
        <div className="field">
          <label className="field-label" htmlFor="period">Period</label>
          <select id="period" className="input" value={days} onChange={(e) => setDays(Number(e.target.value))}>
            <option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={90}>Last 90 days</option>
          </select>
        </div>
      </div>
      <div className="tiles">
        <div className="tile"><span className="muted small">Cost</span><span className="tile-v">{money(u.total.costUsd)}</span><span className="muted small">{u.total.runs ? money(u.total.costUsd / u.total.runs) + " per run" : "No runs"}</span></div>
        <div className="tile"><span className="muted small">Runs</span><span className="tile-v">{u.total.runs}</span><span className="muted small">{u.total.failed} failed</span></div>
        <div className="tile"><span className="muted small">Tokens</span><span className="tile-v">{tokens(u.total.inputTokens + u.total.outputTokens)}</span><span className="muted small">{tokens(u.total.cacheReadTokens)} read from cache</span></div>
        <div className="tile"><span className="muted small">Comments posted</span><span className="tile-v">{posted}</span><span className="muted small">{u.total.guardBlocks} actions blocked by the guard</span></div>
      </div>

      {u.byDay.length > 0 && (
        <section className="card pad">
          <h2 className="h3">Cost per day</h2>
          <div className="bars" role="img" aria-label="Cost per day">
            {u.byDay.map((d) => (
              <div key={d.day} className="bar-col" title={`${d.day}: ${money(d.costUsd)} · ${d.runs} runs`}>
                <div className="bar" style={{ height: `${Math.max(2, (d.costUsd / maxDay) * 100)}%` }} />
                <span className="bar-label">{d.day.slice(5)}</span>
              </div>
            ))}
          </div>
        </section>
      )}

      <section className="stack-12">
        <h2 className="h2">By person</h2>
        <div className="card table-wrap">
          <table className="table">
            <thead><tr><th>Person</th><th className="num">Runs</th><th className="num">Cost</th><th className="num">Tokens</th><th>Skills used</th><th className="num">Comments posted</th><th>Last run</th></tr></thead>
            <tbody>
              {u.byUser.length === 0 && <tr><td colSpan={7} className="muted">No runs in this period.</td></tr>}
              {u.byUser.map((x) => (
                <Fragment key={x.user.id}>
                  <tr className="clickable" onClick={() => setOpen(open === x.user.id ? null : x.user.id)}>
                    <td><div className="strong">{x.user.name}</div><div className="muted small">{x.user.role ?? "No role"}</div></td>
                    <td className="num">{x.runs}{x.failed ? <span className="muted small"> ({x.failed} failed)</span> : null}</td>
                    <td className="num strong">{money(x.costUsd)}</td>
                    <td className="num">{tokens(x.inputTokens + x.outputTokens)}</td>
                    <td><div className="chips">{x.skills.map((s) => <span key={s.skillId} className="chip chip-purple">{s.name} · {s.runs}</span>)}</div></td>
                    <td className="num">{x.writes.posted}<span className="muted small"> of {x.writes.drafted}</span></td>
                    <td className="muted">{ago(x.lastRunAt)}</td>
                  </tr>
                  {open === x.user.id && (
                    <tr className="detail-row">
                      <td colSpan={7}>
                        <table className="table inner">
                          <thead><tr><th>Skill</th><th className="num">Runs</th><th className="num">Cost</th><th className="num">Time</th><th className="num">Tool calls</th><th className="num">Guard blocks</th></tr></thead>
                          <tbody>{x.skills.map((s) => (
                            <tr key={s.skillId}><td>{s.name}</td><td className="num">{s.runs}</td><td className="num">{money(s.costUsd)}</td><td className="num">{duration(s.durationMs)}</td><td className="num">{s.toolCalls}</td><td className="num">{s.guardBlocks}</td></tr>
                          ))}</tbody>
                        </table>
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="stack-12">
        <h2 className="h2">By skill</h2>
        <div className="card table-wrap">
          <table className="table">
            <thead><tr><th>Skill</th><th className="num">Runs</th><th className="num">Cost</th><th className="num">Avg cost</th><th className="num">Avg time</th><th className="num">Guard blocks</th></tr></thead>
            <tbody>{u.bySkill.map((s) => (
              <tr key={s.skillId}><td className="strong">{s.name}</td><td className="num">{s.runs}</td><td className="num">{money(s.costUsd)}</td><td className="num">{money(s.runs ? s.costUsd / s.runs : 0)}</td><td className="num">{duration(s.runs ? s.durationMs / s.runs : 0)}</td><td className="num">{s.guardBlocks}</td></tr>
            ))}</tbody>
          </table>
        </div>
        <p className="muted small">Pilot note: runs use the owner's Claude subscription, so cost is what the same usage would cost on the API.</p>
      </section>
    </div>
  );
}

const ACTIONS = ["", "kb_saved", "kb_rejected", "kb_lookup", "run_started", "run_finished", "proposal_drafted", "proposal_posted", "proposal_discarded", "guard_blocked", "sign_in", "access_requested", "access_decided", "user_changed", "role_changed", "jira_connected"];

function AuditTab({ skills }: { skills: Skill[] }) {
  const [rows, setRows] = useState<AuditRow[]>([]);
  const [action, setAction] = useState("");
  useEffect(() => { api.get<AuditRow[]>(`/api/admin/audit?limit=300${action ? "&action=" + action : ""}`).then(setRows); }, [action]);
  const tone = (o: string) => (o === "blocked" || o === "failed" || o === "denied" ? "chip-danger" : o === "pending" || o === "queued" ? "chip-info" : "chip-success");
  return (
    <div className="stack-24">
      <div className="row-between">
        <div className="page-head"><h1 className="h1">Audit log</h1><p className="lead">Every run, write, guard block and access change, with who did it.</p></div>
        <div className="field">
          <label className="field-label" htmlFor="action">Event</label>
          <select id="action" className="input" value={action} onChange={(e) => setAction(e.target.value)}>
            {ACTIONS.map((a) => <option key={a} value={a}>{a ? a.replace(/_/g, " ") : "All events"}</option>)}
          </select>
        </div>
      </div>
      <div className="card table-wrap">
        <table className="table">
          <thead><tr><th>When</th><th>Who</th><th>Event</th><th>Skill · target</th><th>Detail</th><th>Outcome</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td className="muted nowrap">{new Date(r.at).toLocaleString()}</td>
                <td>{r.user?.name ?? "—"}</td>
                <td>{r.action.replace(/_/g, " ")}</td>
                <td>{skills.find((s) => s.id === r.skillId)?.name ?? r.skillId}{r.target ? <div className="muted small">{r.target}</div> : null}</td>
                <td className="mono small muted detail-cell">{Object.entries(r.detail).filter(([k]) => k !== "run").map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`).join(" · ")}</td>
                <td><span className={"chip " + tone(r.outcome)}>{r.outcome || "—"}</span></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
