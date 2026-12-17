import { Fragment, useCallback, useEffect, useState } from "react";
import { ago, api, duration, Me, money, Role, ROLE_LABEL, Skill, TeamRef, tokens } from "../api";
import { Link, navigate } from "../router";
import { Knowledge } from "./Knowledge";

type AUser = { id: number; email: string; name: string; role: Role; isAdmin: boolean; locked: boolean; disabled: boolean; team: TeamRef | null; skills: string[]; extraSkills: string[]; lastSeenAt: string | null };
type ATeam = { id: number; name: string; description: string; system: boolean; tools: string[]; memberCount: number };
type Member = { id: number; name: string; email: string; role: Role; disabled: boolean; lastSeenAt: string | null };
type TeamDetailT = ATeam & { members: Member[]; candidates: Member[]; pendingRequests: { id: number; skillId: string; createdAt: string; user: Member }[] };
type AReq = { id: number; skillId: string; createdAt: string; user: { id: number; name: string; email: string; team: string | null; teamId: number } };
type Acc = { runs: number; failed: number; costUsd: number; inputTokens: number; outputTokens: number; cacheReadTokens: number; durationMs: number; toolCalls: number; guardBlocks: number };
type UserRef = { id: number; name: string; email: string; role: Role; team: string | null };
type Usage = {
  days: number; total: Acc; teamId: number | null;
  byUser: (Acc & { user: UserRef; lastRunAt: string | null; skills: (Acc & { skillId: string; name: string })[]; writes: { drafted: number; posted: number; discarded: number } })[];
  bySkill: (Acc & { skillId: string; name: string })[];
  byDay: (Acc & { day: string })[];
  byChat: (Acc & { chatId: string; user: UserRef | null; skillId: string; tool: string; lastRunAt: string | null })[];
};
type AuditRow = { id: number; at: string; action: string; skillId: string; target: string; outcome: string; detail: Record<string, unknown>; user: { id: number; name: string } | null };

export function Admin({ path, skills, me }: { path: string; skills: Skill[]; me: Me }) {
  if (!me.isAdmin) return <TeamAdminArea path={path} me={me} skills={skills} />;
  const tab = path.startsWith("/admin/usage") ? "usage" : path.startsWith("/admin/audit") ? "audit"
    : path.startsWith("/admin/knowledge") ? "knowledge" : path.startsWith("/admin/tools") ? "tools"
      : path.startsWith("/admin/teams") ? "teams" : "users";
  const teamId = Number(path.match(/^\/admin\/teams\/(\d+)/)?.[1] ?? 0);
  return (
    <main className="page page-wide">
      <nav aria-label="Admin" className="subnav">
        <Link to="/admin/users" className={"subnav-link" + (tab === "users" ? " active" : "")}>Users and access</Link>
        <Link to="/admin/teams" className={"subnav-link" + (tab === "teams" ? " active" : "")}>Teams</Link>
        <Link to="/admin/tools" className={"subnav-link" + (tab === "tools" ? " active" : "")}>Tools and models</Link>
        <Link to="/admin/usage" className={"subnav-link" + (tab === "usage" ? " active" : "")}>Usage and cost</Link>
        <Link to="/admin/knowledge" className={"subnav-link" + (tab === "knowledge" ? " active" : "")}>Knowledge</Link>
        <Link to="/admin/audit" className={"subnav-link" + (tab === "audit" ? " active" : "")}>Audit log</Link>
      </nav>
      {me.breakGlassLastUse && (
        <div className="note note-danger" role="alert">
          The break-glass account <b>{me.breakGlassLastUse.username}</b> signed in {ago(me.breakGlassLastUse.at)}. Check
          the audit log, and rotate its password on the server if that was not planned.
        </div>
      )}
      {tab === "users" && <UsersTab skills={skills} me={me} />}
      {tab === "teams" && (teamId ? <TeamDetail teamId={teamId} me={me} skills={skills} /> : <TeamsTab skills={skills} />)}
      {tab === "usage" && <UsageView endpoint="/api/admin/usage" title="Usage and cost" lead="Runs, cost and tools used by each person, across every team." />}
      {tab === "audit" && <AuditTab skills={skills} />}
      {tab === "knowledge" && <Knowledge />}
      {tab === "tools" && <ToolsTab />}
    </main>
  );
}

function TeamAdminArea({ path, me, skills }: { path: string; me: Me; skills: Skill[] }) {
  const tab = path.startsWith("/admin/team-usage") ? "usage" : "team";
  if (!me.team) return null;
  return (
    <main className="page page-wide">
      <nav aria-label="Team admin" className="subnav">
        <Link to="/admin/team" className={"subnav-link" + (tab === "team" ? " active" : "")}>My team</Link>
        <Link to="/admin/team-usage" className={"subnav-link" + (tab === "usage" ? " active" : "")}>Team usage</Link>
      </nav>
      {tab === "team" && <TeamDetail teamId={me.team.id} me={me} skills={skills} />}
      {tab === "usage" && <UsageView endpoint={`/api/admin/teams/${me.team.id}/usage`} title={`${me.team.name}: usage`}
                                     lead="Runs and cost for the people in your team." />}
    </main>
  );
}

const roleOptions: Role[] = ["member", "team_admin", "super_admin"];

function UsersTab({ skills, me }: { skills: Skill[]; me: Me }) {
  const [users, setUsers] = useState<AUser[]>([]);
  const [teams, setTeams] = useState<ATeam[]>([]);
  const [reqs, setReqs] = useState<AReq[]>([]);
  const [error, setError] = useState("");
  const [newUser, setNewUser] = useState({ email: "", name: "", teamId: "", role: "member" as Role });
  const load = useCallback(async () => {
    const [u, t, q] = await Promise.all([api.get<AUser[]>("/api/admin/users"), api.get<ATeam[]>("/api/admin/teams"), api.get<AReq[]>("/api/admin/requests")]);
    setUsers(u); setTeams(t); setReqs(q);
  }, []);
  useEffect(() => { load(); }, [load]);
  const run = async (fn: () => Promise<unknown>) => { setError(""); try { await fn(); await load(); } catch (e) { setError((e as Error).message); } };
  const skillName = (id: string) => skills.find((s) => s.id === id)?.name ?? id;
  const unassigned = teams.find((t) => t.system);

  return (
    <div className="stack-24">
      <div className="page-head">
        <h1 className="h1">Users and access</h1>
        <p className="lead">Everyone is in one team and sees that team's tools, plus anything granted to them. Super admins see every tool and manage everything. New people start in Unassigned.</p>
      </div>
      {error && <div className="note note-danger" role="alert">{error}</div>}

      {reqs.map((r) => (
        <div key={r.id} className="note note-warning request" role="status">
          <span className="grow"><b>{r.user.name}</b> ({r.user.team ?? "no team"}) asked for <b>{skillName(r.skillId)}</b> · {ago(r.createdAt)}</span>
          <button className="btn btn-text btn-sm" onClick={() => run(() => api.post(`/api/admin/requests/${r.id}`, { decision: "decline" }))}>Decline</button>
          <button className="btn btn-secondary btn-sm" onClick={() => run(() => api.post(`/api/admin/requests/${r.id}`, { decision: "grant_user" }))}>Grant to {r.user.name.split(" ")[0]} only</button>
          {r.user.teamId !== unassigned?.id && <button className="btn btn-primary btn-sm" onClick={() => run(() => api.post(`/api/admin/requests/${r.id}`, { decision: "grant_team" }))}>Give {r.user.team} the tool</button>}
        </div>
      ))}

      <section className="stack-12">
        <div className="row-between"><h2 className="h2">Users</h2></div>
        <form className="inline-form" onSubmit={(e) => { e.preventDefault(); run(async () => { await api.post("/api/admin/users", { email: newUser.email, name: newUser.name, teamId: newUser.teamId ? Number(newUser.teamId) : null, role: newUser.role }); setNewUser({ email: "", name: "", teamId: "", role: "member" }); }); }}>
          <label className="sr-only" htmlFor="nu-email">Email</label>
          <input id="nu-email" className="input" type="email" required placeholder="name@unicommerce.com" value={newUser.email} onChange={(e) => setNewUser({ ...newUser, email: e.target.value })} />
          <label className="sr-only" htmlFor="nu-name">Name</label>
          <input id="nu-name" className="input" placeholder="Name (optional)" value={newUser.name} onChange={(e) => setNewUser({ ...newUser, name: e.target.value })} />
          <label className="sr-only" htmlFor="nu-team">Team</label>
          <select id="nu-team" className="input" value={newUser.teamId} onChange={(e) => setNewUser({ ...newUser, teamId: e.target.value })}>
            <option value="">Unassigned</option>{teams.filter((t) => !t.system).map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
          </select>
          <label className="sr-only" htmlFor="nu-role">Role</label>
          <select id="nu-role" className="input" value={newUser.role} onChange={(e) => setNewUser({ ...newUser, role: e.target.value as Role })}>
            {roleOptions.map((r) => <option key={r} value={r}>{ROLE_LABEL[r]}</option>)}
          </select>
          <button className="btn btn-primary" type="submit">Add user</button>
        </form>
        <div className="card table-wrap">
          <table className="table">
            <thead><tr><th>User</th><th>Team</th><th>Role</th><th>Extra tools</th><th>Tools they see</th><th>Active</th><th>Last seen</th></tr></thead>
            <tbody>
              {users.map((u) => {
                const self = u.id === me.id;
                return (
                  <tr key={u.id} className={u.disabled ? "row-disabled" : ""}>
                    <td><div className="strong">{u.name}{u.locked && <span className="chip chip-grey lock-chip" title="Set in the server configuration (SUPER_ADMIN_EMAILS). Cannot be changed here.">Pinned</span>}</div><div className="muted small">{u.email}</div></td>
                    <td>
                      <label className="sr-only" htmlFor={`team-${u.id}`}>Team for {u.name}</label>
                      <select id={`team-${u.id}`} className="input input-sm" value={u.team?.id ?? ""}
                              onChange={(e) => run(() => api.patch(`/api/admin/users/${u.id}`, { teamId: Number(e.target.value) }))}>
                        {teams.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
                      </select>
                    </td>
                    <td>
                      <label className="sr-only" htmlFor={`role-${u.id}`}>Role for {u.name}</label>
                      <select id={`role-${u.id}`} className="input input-sm" value={u.role} disabled={self || u.locked}
                              title={self ? "You cannot change your own role" : u.locked ? "Set in the server configuration" : undefined}
                              onChange={(e) => run(() => api.patch(`/api/admin/users/${u.id}`, { role: e.target.value }))}>
                        {roleOptions.map((r) => <option key={r} value={r} disabled={r === "team_admin" && !!u.team?.system}>{ROLE_LABEL[r]}</option>)}
                      </select>
                    </td>
                    <td>
                      <div className="checks">
                        {skills.filter((s) => !s.everyone).map((s) => (
                          <label key={s.id} className="check">
                            <input type="checkbox" checked={u.extraSkills.includes(s.id)}
                                   onChange={(e) => run(() => api.patch(`/api/admin/users/${u.id}`, { extraSkills: e.target.checked ? [...u.extraSkills, s.id] : u.extraSkills.filter((x) => x !== s.id) }))} />
                            {s.name}
                          </label>
                        ))}
                      </div>
                    </td>
                    <td><div className="chips">{u.skills.length ? u.skills.map((s) => <span key={s} className="chip chip-purple">{skillName(s)}</span>) : <span className="muted small">None</span>}</div></td>
                    <td><input type="checkbox" aria-label={`Active: ${u.name}`} checked={!u.disabled} disabled={self || u.locked} onChange={(e) => run(() => api.patch(`/api/admin/users/${u.id}`, { disabled: !e.target.checked }))} /></td>
                    <td className="muted">{ago(u.lastSeenAt)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

function TeamsTab({ skills }: { skills: Skill[] }) {
  const [teams, setTeams] = useState<ATeam[]>([]);
  const [error, setError] = useState("");
  const [name, setName] = useState("");
  const load = useCallback(async () => setTeams(await api.get<ATeam[]>("/api/admin/teams")), []);
  useEffect(() => { load(); }, [load]);
  const run = async (fn: () => Promise<unknown>) => { setError(""); try { await fn(); await load(); } catch (e) { setError((e as Error).message); } };
  return (
    <div className="stack-24">
      <div className="row-between">
        <div className="page-head"><h1 className="h1">Teams</h1><p className="lead">Tick a box to give everyone in a team the tool; it applies from their next message. Open a team to see its people and its admins.</p></div>
        <form className="inline-form" onSubmit={(e) => { e.preventDefault(); if (name.trim()) run(async () => { await api.post("/api/admin/teams", { name: name.trim(), tools: [] }); setName(""); }); }}>
          <label className="sr-only" htmlFor="new-team">New team name</label>
          <input id="new-team" className="input" placeholder="New team, e.g. Support L2" value={name} onChange={(e) => setName(e.target.value)} />
          <button className="btn btn-primary" type="submit">Add team</button>
        </form>
      </div>
      {error && <div className="note note-danger" role="alert">{error}</div>}
      <div className="card table-wrap">
        <table className="table matrix">
          <thead><tr><th>Team</th>{skills.map((s) => <th key={s.id} className="center">{s.name}{s.everyone ? <div className="muted small">Everyone</div> : null}</th>)}<th /></tr></thead>
          <tbody>
            {teams.map((t) => (
              <tr key={t.id}>
                <th scope="row">
                  <a href={`/admin/teams/${t.id}`} onClick={(e) => { e.preventDefault(); navigate(`/admin/teams/${t.id}`); }} className="strong">{t.name}</a>
                  <div className="muted small">{t.memberCount} {t.memberCount === 1 ? "person" : "people"}{t.system ? " · open tools only" : ""}</div>
                </th>
                {skills.map((s) => (s.everyone || t.system) ? (
                  <td key={s.id} className="center"><input type="checkbox" checked={s.everyone} disabled aria-label={`${t.name}: ${s.name}`} title={s.everyone ? "Open to everyone" : "Unassigned gets only the tools open to everyone"} /></td>
                ) : (
                  <td key={s.id} className="center">
                    <input type="checkbox" aria-label={`${t.name}: ${s.name}`} checked={t.tools.includes(s.id)}
                           onChange={(e) => run(() => api.patch(`/api/admin/teams/${t.id}`, { tools: e.target.checked ? [...t.tools, s.id] : t.tools.filter((x) => x !== s.id) }))} />
                  </td>
                ))}
                <td className="nowrap">
                  {!t.system && <>
                    <button className="btn btn-text btn-sm" onClick={() => { const n = prompt("New name for the team", t.name); if (n && n.trim() !== t.name) run(() => api.patch(`/api/admin/teams/${t.id}`, { name: n.trim() })); }}>Rename</button>
                    <button className="btn btn-text btn-sm" onClick={() => { if (confirm(`Delete ${t.name}? Its ${t.memberCount} people move to Unassigned and its admins become members.`)) run(() => api.del(`/api/admin/teams/${t.id}`)); }}>Delete</button>
                  </>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function TeamDetail({ teamId, me, skills }: { teamId: number; me: Me; skills: Skill[] }) {
  const [t, setT] = useState<TeamDetailT | null>(null);
  const [pick, setPick] = useState("");
  const [error, setError] = useState("");
  const load = useCallback(async () => setT(await api.get<TeamDetailT>(`/api/admin/teams/${teamId}`)), [teamId]);
  useEffect(() => { load(); }, [load]);
  const run = async (fn: () => Promise<unknown>) => { setError(""); try { await fn(); await load(); } catch (e) { setError((e as Error).message); } };
  if (!t) return <p className="muted">Loading…</p>;
  const skillName = (id: string) => skills.find((s) => s.id === id)?.name ?? id;
  const open = skills.filter((s) => s.everyone).map((s) => s.id);
  return (
    <div className="stack-24">
      <div className="page-head">
        {me.isAdmin && <Link to="/admin/teams" className="muted small">← All teams</Link>}
        <h1 className="h1">{t.name}</h1>
        <p className="lead">{t.description || (t.system ? "People not yet in a team." : "")}</p>
        <div className="chips">{[...new Set([...t.tools, ...open])].map((id) => <span key={id} className="chip chip-purple">{skillName(id)}</span>)}</div>
        {!me.isAdmin && <p className="muted small">A super admin decides which tools your team has.</p>}
      </div>
      {error && <div className="note note-danger" role="alert">{error}</div>}

      {t.pendingRequests.length > 0 && (
        <section className="stack-12">
          <h2 className="h2">Waiting for access</h2>
          {t.pendingRequests.map((r) => (
            <div key={r.id} className="note note-warning" role="status">
              <b>{r.user.name}</b> asked for <b>{skillName(r.skillId)}</b> · {ago(r.createdAt)}
              {!me.isAdmin && <span className="muted"> · a super admin decides</span>}
            </div>
          ))}
        </section>
      )}

      <section className="stack-12">
        <div className="row-between">
          <h2 className="h2">People</h2>
          {!t.system && (
            <form className="inline-form" onSubmit={(e) => { e.preventDefault(); if (pick) run(async () => { await api.post(`/api/admin/teams/${t.id}/members`, { userId: Number(pick) }); setPick(""); }); }}>
              <label className="sr-only" htmlFor="add-member">Add someone from Unassigned</label>
              <select id="add-member" className="input" value={pick} onChange={(e) => setPick(e.target.value)}>
                <option value="">Add someone from Unassigned…</option>
                {t.candidates.map((c) => <option key={c.id} value={c.id}>{c.name} · {c.email}</option>)}
              </select>
              <button className="btn btn-primary" type="submit" disabled={!pick}>Add</button>
            </form>
          )}
        </div>
        <div className="card table-wrap">
          <table className="table">
            <thead><tr><th>Person</th><th>Role</th><th>Last seen</th><th /></tr></thead>
            <tbody>
              {t.members.length === 0 && <tr><td colSpan={4} className="muted">Nobody yet.</td></tr>}
              {t.members.map((m) => {
                const canRemove = !t.system && m.id !== me.id && (me.isAdmin || m.role !== "team_admin");
                return (
                  <tr key={m.id} className={m.disabled ? "row-disabled" : ""}>
                    <td><div className="strong">{m.name}</div><div className="muted small">{m.email}</div></td>
                    <td><span className={"chip " + (m.role === "member" ? "chip-grey" : "chip-purple")}>{ROLE_LABEL[m.role]}</span></td>
                    <td className="muted">{ago(m.lastSeenAt)}</td>
                    <td className="right">{canRemove && <button className="btn btn-text btn-sm" onClick={() => { if (confirm(`Move ${m.name} back to Unassigned? They keep their chats but lose this team's tools.`)) run(() => api.del(`/api/admin/teams/${t.id}/members/${m.id}`)); }}>Remove</button>}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {me.isAdmin && !t.system && <p className="muted small">Make someone a team admin on the Users and access page.</p>}
      </section>
      {me.isAdmin && !t.system && <UsageView endpoint={`/api/admin/teams/${t.id}/usage`} title="Usage" lead="Runs and cost for this team." compact />}
    </div>
  );
}

function UsageView({ endpoint, title, lead, compact }: { endpoint: string; title: string; lead: string; compact?: boolean }) {
  const [days, setDays] = useState(30);
  const [u, setU] = useState<Usage | null>(null);
  const [open, setOpen] = useState<number | null>(null);
  useEffect(() => { api.get<Usage>(`${endpoint}${endpoint.includes("?") ? "&" : "?"}days=${days}`).then(setU); }, [days, endpoint]);
  if (!u) return <p className="muted">Loading…</p>;
  const maxDay = Math.max(0.01, ...u.byDay.map((d) => d.costUsd));
  const posted = u.byUser.reduce((n, x) => n + x.writes.posted, 0);
  const H = compact ? "h2" : "h1";
  return (
    <div className="stack-24">
      <div className="row-between">
        <div className="page-head"><H className={compact ? "h2" : "h1"}>{title}</H><p className="lead">{lead}</p></div>
        <div className="field">
          <label className="field-label" htmlFor={`period-${endpoint}`}>Period</label>
          <select id={`period-${endpoint}`} className="input" value={days} onChange={(e) => setDays(Number(e.target.value))}>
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
            <thead><tr><th>Person</th><th className="num">Runs</th><th className="num">Cost</th><th className="num">Tokens</th><th>Tools used</th><th className="num">Comments posted</th><th>Last run</th></tr></thead>
            <tbody>
              {u.byUser.length === 0 && <tr><td colSpan={7} className="muted">No runs in this period.</td></tr>}
              {u.byUser.map((x) => (
                <Fragment key={x.user.id}>
                  <tr className="clickable" onClick={() => setOpen(open === x.user.id ? null : x.user.id)}>
                    <td><div className="strong">{x.user.name}</div><div className="muted small">{x.user.team ?? "No team"} · {ROLE_LABEL[x.user.role]}</div></td>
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
                          <thead><tr><th>Tool</th><th className="num">Runs</th><th className="num">Cost</th><th className="num">Time</th><th className="num">Tool calls</th><th className="num">Guard blocks</th></tr></thead>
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
        <div><h2 className="h2">By chat</h2><span className="muted small">Chat titles and messages are never shown here, to anyone.</span></div>
        <div className="card table-wrap">
          <table className="table">
            <thead><tr><th>Chat</th><th>Person</th><th>Tool</th><th className="num">Runs</th><th className="num">Cost</th><th>Last run</th></tr></thead>
            <tbody>
              {u.byChat.length === 0 && <tr><td colSpan={6} className="muted">No chats in this period.</td></tr>}
              {u.byChat.map((c) => (
                <tr key={c.chatId}>
                  <td className="mono small">{c.chatId.slice(0, 8)}</td>
                  <td>{c.user?.name ?? "—"}</td>
                  <td>{c.tool}</td>
                  <td className="num">{c.runs}{c.failed ? <span className="muted small"> ({c.failed} failed)</span> : null}</td>
                  <td className="num strong">{money(c.costUsd)}</td>
                  <td className="muted">{ago(c.lastRunAt)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {!compact && (
        <section className="stack-12">
          <h2 className="h2">By tool</h2>
          <div className="card table-wrap">
            <table className="table">
              <thead><tr><th>Tool</th><th className="num">Runs</th><th className="num">Cost</th><th className="num">Avg cost</th><th className="num">Avg time</th><th className="num">Guard blocks</th></tr></thead>
              <tbody>{u.bySkill.map((s) => (
                <tr key={s.skillId}><td className="strong">{s.name}</td><td className="num">{s.runs}</td><td className="num">{money(s.costUsd)}</td><td className="num">{money(s.runs ? s.costUsd / s.runs : 0)}</td><td className="num">{duration(s.runs ? s.durationMs / s.runs : 0)}</td><td className="num">{s.guardBlocks}</td></tr>
              ))}</tbody>
            </table>
          </div>
          <p className="muted small">Pilot note: runs use the owner's Claude subscription, so cost is what the same usage would cost on the API.</p>
        </section>
      )}
    </div>
  );
}

type ModelOpt = { id: string; label: string; input: number; output: number; note: string };
type AdminTool = { id: string; name: string; mark: string; description: string; skills: string[]; connections: string[]; everyone: boolean; model: string; manifestModel: string; recommendedModel: string; overridden: boolean; effort: string };
type ToolChange = { id: number; at: string; tool: string; field: string; from: string; to: string; user: { name: string; email: string } | null };

function ToolsTab() {
  const [data, setData] = useState<{ tools: AdminTool[]; modelOptions: ModelOpt[] } | null>(null);
  const [hist, setHist] = useState<ToolChange[]>([]);
  const [msg, setMsg] = useState("");
  const load = useCallback(async () => {
    const [d, h] = await Promise.all([api.get<{ tools: AdminTool[]; modelOptions: ModelOpt[] }>("/api/admin/tools"), api.get<ToolChange[]>("/api/admin/tools/history")]);
    setData(d); setHist(h);
  }, []);
  useEffect(() => { load(); }, [load]);
  if (!data) return <p className="muted">Loading…</p>;
  const label = (id: string) => data.modelOptions.find((m) => m.id === id)?.label ?? id;
  const optText = (m: ModelOpt, t: AdminTool) => `${m.label} · $${m.input} / $${m.output} per M tokens${m.id === t.recommendedModel ? " (recommended)" : ""}`;
  return (
    <div className="stack-24">
      <div className="page-head">
        <h1 className="h1">Tools and models</h1>
        <p className="lead">A tool is one or more skills plus the connections they need. Pick which Claude model each tool runs on; the change applies from the next message.</p>
      </div>
      {msg && <div className="note note-info" role="status">{msg}</div>}
      <div className="card table-wrap">
        <table className="table">
          <thead><tr><th>Tool</th><th>Skills</th><th>Connects to</th><th>Access</th><th>Model</th></tr></thead>
          <tbody>
            {data.tools.map((t) => (
              <tr key={t.id}>
                <td><div className="row-8"><span className="skill-mark on" aria-hidden="true">{t.mark}</span><span className="strong">{t.name}</span></div><div className="muted small tool-desc">{t.description}</div></td>
                <td><div className="chips">{t.skills.map((s) => <span key={s} className="chip chip-purple">{s}</span>)}</div></td>
                <td><div className="chips">{t.connections.length ? t.connections.map((c) => <span key={c} className="chip chip-grey">{c}</span>) : <span className="muted small">Knowledge base only</span>}</div></td>
                <td>{t.everyone ? <span className="chip chip-success">Everyone</span> : <span className="muted small">By team</span>}</td>
                <td className="model-cell">
                  <label className="sr-only" htmlFor={`model-${t.id}`}>Model for {t.name}</label>
                  <select id={`model-${t.id}`} className="input input-sm model-select" value={t.model} onChange={async (e) => {
                    const next = e.target.value;
                    if (!confirm(`Switch ${t.name} from ${label(t.model)} to ${label(next)}? It applies from the next message.`)) return;
                    try { await api.put(`/api/admin/tools/${t.id}/model`, { model: next }); setMsg(`${t.name} now runs on ${label(next)}.`); await load(); }
                    catch (x) { setMsg((x as Error).message); }
                  }}>
                    {data.modelOptions.map((m) => <option key={m.id} value={m.id}>{optText(m, t)}</option>)}
                  </select>
                  <div className="muted small">{t.model === t.recommendedModel ? "Using the recommended model" : `Recommended: ${label(t.recommendedModel)}`}</div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="card pad">
        <h2 className="h3">Models</h2>
        <ul className="model-notes">{data.modelOptions.map((m) => <li key={m.id}><b>{m.label}</b> · ${m.input} / ${m.output} per M tokens. {m.note}</li>)}</ul>
      </div>
      <section className="stack-12">
        <h2 className="h2">Change history</h2>
        <div className="card table-wrap">
          <table className="table">
            <thead><tr><th>When</th><th>Who</th><th>Tool</th><th>Change</th></tr></thead>
            <tbody>
              {hist.length === 0 && <tr><td colSpan={4} className="muted">No changes yet. Every tool uses the model from its manifest.</td></tr>}
              {hist.map((h) => (
                <tr key={h.id}>
                  <td className="muted nowrap">{new Date(h.at).toLocaleString()}</td>
                  <td>{h.user ? <><div className="strong">{h.user.name}</div><div className="muted small">{h.user.email}</div></> : "—"}</td>
                  <td>{h.tool}</td>
                  <td>Model: {label(h.from)} → <b>{label(h.to)}</b></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

const ACTIONS = ["", "tool_model_changed", "kb_sites_import", "kb_saved", "kb_rejected", "kb_lookup", "run_started", "run_finished", "proposal_drafted", "proposal_posted", "proposal_discarded", "guard_blocked", "sign_in", "break_glass_sign_in", "access_requested", "access_decided", "user_added", "user_changed", "team_created", "team_changed", "team_deleted", "team_member_added", "team_member_removed", "keys_rotated", "jira_connected"];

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
          <thead><tr><th>When</th><th>Who</th><th>Event</th><th>Tool · target</th><th>Detail</th><th>Outcome</th></tr></thead>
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
