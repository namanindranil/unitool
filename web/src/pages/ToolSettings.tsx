import { useCallback, useEffect, useState } from "react";
import { ago, api, ClaudeMode, Me, modelLabel, money } from "../api";
import { Link } from "../router";
import { NewToolForm } from "./Builder";

type Person = { id: number; name: string; email: string };
type ModelOpt = { id: string; label: string; input: number; output: number; note: string };
type ShareT = {
  id: number; toolId: string; tool: string; status: string; from: Person | null; to: Person | null;
  team: { id: number; name: string }; teamCap: number | null; createdAt: string; decidedAt: string | null;
};
type ManagedTool = {
  id: string; name: string; mark: string; description: string; ownerTeam: string; ownerTeamId: number; version: number;
  everyone: boolean; claudeMode: ClaudeMode; defaultModel: string; allowedModels: string[]; recommendedModel: string;
  perUserCap: number; toolCap: number; toolSpent: number;
  key: { hasKey: boolean; last4: string; verifiedAt: string | null };
  teams: { id: number; name: string; viaShare: number | null }[];
  people: (Person & { viaShare: number | null })[];
  shares: ShareT[];
  overrides: (Person & { monthlyCap: number; reason: string; updatedAt: string })[];
  teamMembers: Person[];
  history: { id: number; at: string; field: string; from: string; to: string; user: Person | null }[];
  status: string; hasDraft: boolean; kind: string;
};
type CapReq = { id: number; amount: number; reason: string; createdAt: string; current: number; user: Person };
type TeamTarget = {
  id: number; name: string; access: "owner" | "granted" | "shared" | "pending" | "none"; peopleWithAccess: number;
  admins: Person[]; shareWith: Person | null; canShare: boolean;
};
const ACCESS_LABEL: Record<TeamTarget["access"], string> = {
  owner: "owns it", granted: "has it", shared: "has it (shared)", pending: "share waiting", none: "doesn't have it",
};
function targetLabel(t: TeamTarget): string {
  let s = `${t.name}: ${ACCESS_LABEL[t.access]}`;
  if (t.access === "pending" && t.shareWith) s += ` for ${t.shareWith.name}`;
  if (t.access === "none" && t.peopleWithAccess) s += `, but ${t.peopleWithAccess} ${t.peopleWithAccess === 1 ? "person has" : "people have"} it`;
  if (t.access === "none" && !t.admins.length) s += " (no team admin yet)";
  return s;
}
type Incoming = ShareT & { teamGranted: boolean; people: Person[]; members: Person[] };

const FIELD_LABEL: Record<string, string> = {
  default_model: "Default model", allowed_models: "Other models allowed", claude_mode: "Claude access",
  per_user_monthly_cap: "Cap per person", tool_monthly_cap: "Tool cap", claude_key: "Claude key", everyone: "Open to everyone",
  model: "Model",
};

/** The tools this person manages: those their team owns, or every tool for super admins. */
export function ManagedTools({ me }: { me: Me }) {
  const [data, setData] = useState<{ tools: ManagedTool[]; modelOptions: ModelOpt[]; canCreate: boolean } | null>(null);
  const [error, setError] = useState("");
  const [creating, setCreating] = useState(false);
  const load = useCallback(async () => {
    try { setData(await api.get("/api/tools/managed")); } catch (e) { setError((e as Error).message); }
  }, []);
  useEffect(() => { load(); }, [load]);
  if (error) return <div className="note note-danger">{error}</div>;
  if (!data) return <p className="muted">Loading…</p>;
  return (
    <div className="stack-24">
      <div className="page-head">
        <h1 className="h1">Tools</h1>
        <p className="lead">{me.isAdmin ? "Every tool's model, Claude access, monthly caps and who can use it."
          : `Tools owned by ${me.team?.name ?? "your team"}: their model, Claude access, monthly caps and who can use them.`}</p>
      </div>
      {data.canCreate && (creating ? <NewToolForm onCancel={() => setCreating(false)} />
        : <div><button className="btn btn-primary" onClick={() => setCreating(true)}>New tool</button></div>)}
      {data.tools.length === 0 && <div className="card pad muted">Your team does not own any tools yet.</div>}
      {data.tools.map((t) => <ToolCard key={t.id} tool={t} me={me} models={data.modelOptions} reload={load} />)}
    </div>
  );
}

function ToolCard({ tool, me, models, reload }: { tool: ManagedTool; me: Me; models: ModelOpt[]; reload: () => Promise<void> }) {
  const [msg, setMsg] = useState<{ kind: "info" | "danger"; text: string } | null>(null);
  const [perUser, setPerUser] = useState(String(tool.perUserCap));
  const [toolCap, setToolCap] = useState(String(tool.toolCap));
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [reqs, setReqs] = useState<CapReq[]>([]);
  const [targets, setTargets] = useState<TeamTarget[] | null>(null);
  const [shareTo, setShareTo] = useState("");
  const [shareAdmin, setShareAdmin] = useState("");
  const loadReqs = useCallback(async () => setReqs(await api.get(`/api/tools/${tool.id}/cap-requests`)), [tool.id]);
  useEffect(() => { loadReqs(); }, [loadReqs]);
  useEffect(() => { setPerUser(String(tool.perUserCap)); setToolCap(String(tool.toolCap)); }, [tool.perUserCap, tool.toolCap]);

  const act = async (fn: () => Promise<unknown>, done: string) => {
    setBusy(true); setMsg(null);
    try { await fn(); setMsg({ kind: "info", text: done }); await reload(); await loadReqs(); }
    catch (e) { setMsg({ kind: "danger", text: (e as Error).message }); }
    finally { setBusy(false); }
  };
  const patch = (body: Record<string, unknown>, done: string) => act(() => api.patch(`/api/tools/${tool.id}`, body), done);
  const ownTeam = tool.teams.find((g) => g.id === tool.ownerTeamId);
  const direct = new Set(tool.people.filter((p) => p.viaShare === null).map((p) => p.id));
  const spentPct = tool.toolCap > 0 ? Math.min(100, Math.round(100 * tool.toolSpent / tool.toolCap)) : 0;

  return (
    <section className="card pad stack-16" aria-labelledby={`tool-${tool.id}`}>
      <div className="row-8">
        <span className="skill-mark on" aria-hidden="true">{tool.mark}</span>
        <h2 className="h2 grow" id={`tool-${tool.id}`}>{tool.name}</h2>
        <span className="chip chip-grey">Owned by {tool.ownerTeam}</span>
        {tool.status === "draft" ? <span className="chip chip-gold">Draft, never published</span> : <span className="chip chip-grey">Version {tool.version}</span>}
        {tool.status !== "draft" && tool.hasDraft && <span className="chip chip-purple">Draft in progress</span>}
        {tool.everyone && <span className="chip chip-success">Everyone</span>}
        {tool.kind === "tool" && <Link to={`/admin/tools/${tool.id}/build`} className="btn btn-secondary btn-sm">{tool.hasDraft ? "Continue building" : "Edit and versions"}</Link>}
      </div>
      <p className="muted small">{tool.description}</p>
      {msg && <div className={`note note-${msg.kind}`} role="status">{msg.text}</div>}

      <div className="settings-grid">
        <div className="stack-8">
          <h3 className="h3">Model</h3>
          <label className="field-label" htmlFor={`dm-${tool.id}`}>Default model</label>
          <select id={`dm-${tool.id}`} className="input" value={tool.defaultModel} disabled={busy}
                  onChange={(e) => patch({ defaultModel: e.target.value }, `${tool.name} now runs on ${modelLabel(e.target.value)} by default.`)}>
            {models.map((m) => <option key={m.id} value={m.id}>{m.label} · ${m.input} / ${m.output} per M tokens{m.id === tool.recommendedModel ? " (recommended)" : ""}</option>)}
          </select>
          <fieldset className="plain">
            <legend className="field-label">People may also pick</legend>
            {models.filter((m) => m.id !== tool.defaultModel).map((m) => (
              <label key={m.id} className="check">
                <input type="checkbox" checked={tool.allowedModels.includes(m.id)} disabled={busy}
                       onChange={(e) => patch({ allowedModels: e.target.checked ? [...tool.allowedModels, m.id] : tool.allowedModels.filter((x) => x !== m.id) },
                                              "Model choices saved.")} />
                {m.label}
              </label>
            ))}
          </fieldset>
        </div>

        <div className="stack-8">
          <h3 className="h3">Claude access</h3>
          <fieldset className="plain">
            <legend className="sr-only">Which Claude account runs use</legend>
            <label className="check"><input type="radio" name={`mode-${tool.id}`} checked={tool.claudeMode === "org_key"} disabled={busy}
                                            onChange={() => patch({ claudeMode: "org_key" }, "Runs now use the tool's key.")} />
              The tool's key, shared by everyone who uses it</label>
            <label className="check"><input type="radio" name={`mode-${tool.id}`} checked={tool.claudeMode === "user_login"} disabled={busy}
                                            onChange={() => patch({ claudeMode: "user_login" }, "Runs now use each person's own Claude account.")} />
              Each person's own Claude account (they connect it once)</label>
          </fieldset>
          {tool.claudeMode === "org_key" && (
            <div className="stack-8">
              {tool.key.hasKey
                ? <div className="row-8"><span className="chip chip-success">Key ending {tool.key.last4}</span><span className="muted small">checked {ago(tool.key.verifiedAt)}</span>
                    <button className="btn btn-text btn-sm" disabled={busy} onClick={() => confirm(`Remove ${tool.name}'s key? Runs stop until a new one is set.`) && act(() => api.del(`/api/tools/${tool.id}/claude-key`), "Key removed.")}>Remove</button></div>
                : <div className="note note-warning">No key yet: nobody can run {tool.name} until one is set.</div>}
              <form className="row-8" onSubmit={(e) => { e.preventDefault(); act(() => api.put(`/api/tools/${tool.id}/claude-key`, { key }), "Key checked with Anthropic and saved.").then(() => setKey("")); }}>
                <label className="sr-only" htmlFor={`key-${tool.id}`}>Anthropic API key</label>
                <input id={`key-${tool.id}`} className="input mono grow" type="password" autoComplete="off" placeholder="sk-ant-api…" value={key} onChange={(e) => setKey(e.target.value)} />
                <button className="btn btn-secondary" type="submit" disabled={busy || !key.trim()}>{tool.key.hasKey ? "Replace key" : "Set key"}</button>
              </form>
              <span className="muted small">Create a key in the Anthropic Console workspace for this tool. It is checked, stored encrypted and never shown again.</span>
            </div>
          )}
        </div>

        <div className="stack-8">
          <h3 className="h3">Monthly caps</h3>
          <form className="stack-8" onSubmit={(e) => { e.preventDefault(); patch({ perUserCap: Number(perUser), toolCap: Number(toolCap) }, "Caps saved."); }}>
            <div className="row-8">
              <div className="field grow"><label className="field-label" htmlFor={`pu-${tool.id}`}>Per person ($)</label>
                <input id={`pu-${tool.id}`} className="input" type="number" min="0" step="0.5" value={perUser} onChange={(e) => setPerUser(e.target.value)} /></div>
              <div className="field grow"><label className="field-label" htmlFor={`tc-${tool.id}`}>Whole tool ($)</label>
                <input id={`tc-${tool.id}`} className="input" type="number" min="0" step="1" value={toolCap} onChange={(e) => setToolCap(e.target.value)} /></div>
            </div>
            <div className="row-8"><button className="btn btn-secondary" type="submit" disabled={busy}>Save caps</button><span className="muted small">Reset on the 1st of each month, India time.</span></div>
          </form>
          <div className="meter" role="meter" aria-valuenow={spentPct} aria-valuemin={0} aria-valuemax={100} aria-label="Tool spend this month">
            <div className={"meter-fill" + (spentPct >= 80 ? " warn" : "")} style={{ width: `${spentPct}%` }} />
          </div>
          <span className="muted small">{money(tool.toolSpent)} of {money(tool.toolCap)} used this month</span>
        </div>
      </div>

      <div className="stack-8">
        <h3 className="h3">Who can use it</h3>
        {me.isAdmin && (
          <label className="check"><input type="checkbox" checked={tool.everyone} disabled={busy}
                                          onChange={(e) => patch({ everyone: e.target.checked }, e.target.checked ? "Open to everyone." : "No longer open to everyone.")} />
            Everyone at Unicommerce</label>
        )}
        <label className="check"><input type="checkbox" checked={!!ownTeam} disabled={busy}
                                        onChange={(e) => act(() => api.put(`/api/tools/${tool.id}/grants/teams/${tool.ownerTeamId}`, { on: e.target.checked }), "Saved.")} />
          Everyone in {tool.ownerTeam}</label>
        {!ownTeam && tool.teamMembers.length > 0 && (
          <fieldset className="plain">
            <legend className="field-label">Or only these people in {tool.ownerTeam}</legend>
            <div className="check-grid">
              {tool.teamMembers.map((p) => (
                <label key={p.id} className="check" title={p.email}>
                  <input type="checkbox" checked={direct.has(p.id)} disabled={busy}
                         onChange={(e) => act(() => api.put(`/api/tools/${tool.id}/grants/people/${p.id}`, { on: e.target.checked }), "Saved.")} />
                  {p.name}
                </label>
              ))}
            </div>
          </fieldset>
        )}
        {tool.teams.filter((g) => g.id !== tool.ownerTeamId).length > 0 && (
          <div className="chips"><span className="muted small">Also</span>
            {tool.teams.filter((g) => g.id !== tool.ownerTeamId).map((g) => <span key={g.id} className="chip chip-purple">{g.name}{g.viaShare ? " (shared)" : ""}</span>)}
          </div>
        )}
      </div>

      <div className="stack-8">
        <h3 className="h3">Shared with other teams</h3>
        <p className="muted small">Share with another team. Its admin accepts it, then decides who in the team gets it, and can lower the per-person cap for them. A team needs a team admin to receive a share.</p>
        {tool.shares.length > 0 && (
          <div className="table-wrap"><table className="table">
            <thead><tr><th>Team</th><th>Admin</th><th>Status</th><th>Their cap</th><th /></tr></thead>
            <tbody>
              {tool.shares.map((s) => (
                <tr key={s.id}>
                  <td className="strong">{s.team.name}</td><td>{s.to?.name}<div className="muted small">{s.to?.email}</div></td>
                  <td><span className={"chip " + (s.status === "accepted" ? "chip-success" : "chip-gold")}>{s.status === "accepted" ? "Accepted" : "Waiting"}</span></td>
                  <td>{s.teamCap !== null ? money(s.teamCap) : "Same as yours"}</td>
                  <td><button className="btn btn-text btn-sm" disabled={busy}
                              onClick={() => confirm(`Stop sharing ${tool.name} with ${s.team.name}? Everyone there loses access.`) && act(() => api.del(`/api/tools/${tool.id}/shares/${s.id}`), "Share revoked.")}>Revoke</button></td>
                </tr>
              ))}
            </tbody>
          </table></div>
        )}
        {targets === null
          ? <div><button className="btn btn-secondary btn-sm" onClick={async () => setTargets(await api.get(`/api/tools/${tool.id}/share-targets`))}>Share with another team</button></div>
          : (
            <form className="row-8 wrap" onSubmit={(e) => {
              e.preventDefault();
              const team = targets.find((x) => String(x.id) === shareTo);
              const body = team && team.admins.length > 1 ? { toUserId: Number(shareAdmin) } : { toTeamId: Number(shareTo) };
              act(() => api.post(`/api/tools/${tool.id}/shares`, body), `Shared with ${team?.name}. It waits for their admin to accept.`)
                .then(() => { setTargets(null); setShareTo(""); setShareAdmin(""); });
            }}>
              <label className="sr-only" htmlFor={`share-${tool.id}`}>Team to share with</label>
              <select id={`share-${tool.id}`} className="input grow" required value={shareTo} onChange={(e) => { setShareTo(e.target.value); setShareAdmin(""); }}>
                <option value="">Choose a team</option>
                {targets.map((x) => <option key={x.id} value={x.id} disabled={!x.canShare}>{targetLabel(x)}</option>)}
              </select>
              {(() => {
                const team = targets.find((x) => String(x.id) === shareTo);
                if (!team) return null;
                if (team.admins.length > 1) return (
                  <>
                    <label className="sr-only" htmlFor={`share-admin-${tool.id}`}>Admin who receives it</label>
                    <select id={`share-admin-${tool.id}`} className="input" required value={shareAdmin} onChange={(e) => setShareAdmin(e.target.value)}>
                      <option value="">Which of {team.name}'s admins?</option>
                      {team.admins.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
                    </select>
                  </>
                );
                return <span className="muted small">Goes to {team.admins[0]?.name}, {team.name}'s admin</span>;
              })()}
              <button className="btn btn-primary" type="submit" disabled={busy || !shareTo || (targets.find((x) => String(x.id) === shareTo)?.admins.length ?? 0) > 1 && !shareAdmin}>Share</button>
              <button className="btn btn-text" type="button" onClick={() => setTargets(null)}>Cancel</button>
            </form>
          )}
      </div>

      {(reqs.length > 0 || tool.overrides.length > 0) && (
        <div className="stack-8">
          <h3 className="h3">Requests for more and personal caps</h3>
          {reqs.map((r) => <CapRequestRow key={r.id} r={r} busy={busy}
                                          decide={(grant, amount) => act(() => api.post(`/api/tools/${tool.id}/cap-requests/${r.id}`, { grant, amount }), grant ? "Granted." : "Declined.")} />)}
          {tool.overrides.map((o) => (
            <div key={o.id} className="row-8">
              <span className="strong">{o.name}</span><span className="muted small">{money(o.monthlyCap)} a month{o.reason ? ` · ${o.reason}` : ""}</span>
              <span className="grow" />
              <button className="btn btn-text btn-sm" disabled={busy}
                      onClick={() => act(() => api.put(`/api/tools/${tool.id}/caps/${o.id}`, { monthlyCap: null, reason: "reset" }), "Back to the tool's cap.")}>Reset</button>
            </div>
          ))}
        </div>
      )}

      {tool.history.length > 0 && (
        <details>
          <summary className="link-like">Change history</summary>
          <ul className="history">
            {tool.history.map((h) => (
              <li key={h.id}><span className="muted">{new Date(h.at).toLocaleString()}</span> · {h.user?.name ?? "—"} changed {FIELD_LABEL[h.field] ?? h.field}
                {h.from || h.to ? <>: <s>{h.from || "none"}</s> → <b>{h.to || "none"}</b></> : null}</li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

function CapRequestRow({ r, busy, decide }: { r: CapReq; busy: boolean; decide: (grant: boolean, amount?: number) => void }) {
  const [amount, setAmount] = useState(String(r.amount));
  return (
    <div className="row-8 cap-req">
      <div className="grow min0">
        <div><span className="strong">{r.user.name}</span> asks for {money(r.amount)} a month (now {money(r.current)})</div>
        {r.reason && <div className="muted small">“{r.reason}” · {ago(r.createdAt)}</div>}
      </div>
      <label className="sr-only" htmlFor={`amt-${r.id}`}>Monthly cap to grant</label>
      <input id={`amt-${r.id}`} className="input input-sm amount" type="number" min="0" step="0.5" value={amount} onChange={(e) => setAmount(e.target.value)} />
      <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => decide(true, Number(amount))}>Grant</button>
      <button className="btn btn-text btn-sm" disabled={busy} onClick={() => decide(false)}>Decline</button>
    </div>
  );
}

/** Tools other teams shared with this admin's team. */
export function SharedWithUs({ me }: { me: Me }) {
  const [rows, setRows] = useState<Incoming[] | null>(null);
  const [msg, setMsg] = useState<{ kind: "info" | "danger"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => setRows(await api.get("/api/shares")), []);
  useEffect(() => { load(); }, [load]);
  const act = async (fn: () => Promise<unknown>, done: string) => {
    setBusy(true); setMsg(null);
    try { await fn(); setMsg({ kind: "info", text: done }); await load(); }
    catch (e) { setMsg({ kind: "danger", text: (e as Error).message }); }
    finally { setBusy(false); }
  };
  if (!rows) return <p className="muted">Loading…</p>;
  return (
    <div className="stack-24">
      <div className="page-head">
        <h1 className="h1">Shared with {me.isAdmin ? "teams" : me.team?.name ?? "your team"}</h1>
        <p className="lead">Tools other teams have offered you. Accept one, then choose who in your team gets it.</p>
      </div>
      {msg && <div className={`note note-${msg.kind}`} role="status">{msg.text}</div>}
      {rows.length === 0 && <div className="card pad muted">Nothing has been shared with you.</div>}
      {rows.map((s) => <IncomingCard key={s.id} s={s} me={me} busy={busy} act={act} />)}
    </div>
  );
}

function IncomingCard({ s, me, busy, act }: { s: Incoming; me: Me; busy: boolean; act: (fn: () => Promise<unknown>, done: string) => Promise<void> }) {
  const [cap, setCap] = useState(s.teamCap !== null ? String(s.teamCap) : "");
  const granted = new Set(s.people.map((p) => p.id));
  return (
    <section className="card pad stack-12" aria-label={`${s.tool} shared by ${s.from?.name ?? "another team"}`}>
      <div className="row-8">
        <h2 className="h2 grow">{s.tool}</h2>
        <span className={"chip " + (s.status === "accepted" ? "chip-success" : "chip-gold")}>{s.status === "accepted" ? "Accepted" : "Waiting for you"}</span>
      </div>
      <p className="muted small">Shared by {s.from?.name} with {s.to?.name} for {s.team.name}, {ago(s.createdAt)}.</p>
      {s.status === "pending" && (s.to?.id === me.id || me.isAdmin) && (
        <div className="row-8">
          <button className="btn btn-primary" disabled={busy} onClick={() => act(() => api.post(`/api/shares/${s.id}/decision`, { accept: true }), "Accepted. Now choose who gets it.")}>Accept</button>
          <button className="btn btn-text" disabled={busy} onClick={() => act(() => api.post(`/api/shares/${s.id}/decision`, { accept: false }), "Declined.")}>Decline</button>
        </div>
      )}
      {s.status === "accepted" && (
        <>
          <label className="check"><input type="checkbox" checked={s.teamGranted} disabled={busy}
                                          onChange={(e) => act(() => api.put(`/api/shares/${s.id}/team`, { on: e.target.checked }), "Saved.")} />
            Everyone in {s.team.name}</label>
          {!s.teamGranted && (
            <fieldset className="plain">
              <legend className="field-label">Or only these people</legend>
              <div className="check-grid">
                {s.members.map((p) => (
                  <label key={p.id} className="check" title={p.email}>
                    <input type="checkbox" checked={granted.has(p.id)} disabled={busy}
                           onChange={(e) => act(() => api.put(`/api/shares/${s.id}/people/${p.id}`, { on: e.target.checked }), "Saved.")} />
                    {p.name}
                  </label>
                ))}
              </div>
            </fieldset>
          )}
          <form className="row-8" onSubmit={(e) => { e.preventDefault(); act(() => api.put(`/api/shares/${s.id}/cap`, { teamCap: cap === "" ? null : Number(cap) }), "Cap saved."); }}>
            <label className="field-label" htmlFor={`cap-${s.id}`}>Lower the monthly cap per person to ($)</label>
            <input id={`cap-${s.id}`} className="input input-sm amount" type="number" min="0" step="0.5" placeholder="no change" value={cap} onChange={(e) => setCap(e.target.value)} />
            <button className="btn btn-secondary btn-sm" type="submit" disabled={busy}>Save</button>
          </form>
        </>
      )}
    </section>
  );
}
