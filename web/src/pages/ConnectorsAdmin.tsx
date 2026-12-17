import { useCallback, useEffect, useState } from "react";
import { ago, api, Me } from "../api";
import { Spinner } from "../components/Icons";

type ToolInfo = { name: string; description: string; readOnly: boolean | null; destructive: boolean | null };
type ConnectorT = {
  id: string; name: string; purpose: string; kind: string; status: string; url: string; package: string; version: string;
  integrity: string; credential: { kind: string; name: string; set: boolean; last4: string }; allowedTools: string[];
  teams: { id: number; name: string }[]; requestedBy: { id: number; name: string; email: string } | null;
  createdAt: string; reviewNote: string; discoveredTools?: ToolInfo[]; inspectedAt?: string | null; inspectError?: string;
};
type TeamT = { id: number; name: string; system: boolean };

const STATUS: Record<string, string> = { requested: "chip-gold", approved: "chip-success", rejected: "chip-danger", retired: "chip-grey" };
const KIND: Record<string, string> = { remote: "Remote", npm: "npm package", pypi: "PyPI package", builtin: "Platform", host: "This machine" };

export function ConnectorsAdmin({ me }: { me: Me }) {
  const [rows, setRows] = useState<ConnectorT[] | null>(null);
  const [teams, setTeams] = useState<TeamT[]>([]);
  const [asking, setAsking] = useState(false);
  const [msg, setMsg] = useState<{ kind: "info" | "danger"; text: string } | null>(null);
  const [busy, setBusy] = useState<string>("");
  const load = useCallback(async () => {
    setRows(await api.get<ConnectorT[]>("/api/connectors"));
    if (me.isAdmin) setTeams((await api.get<TeamT[]>("/api/admin/teams")).filter((t) => !t.system));
  }, [me.isAdmin]);
  useEffect(() => { load(); }, [load]);
  const act = async (id: string, fn: () => Promise<unknown>, done: string) => {
    setBusy(id); setMsg(null);
    try { await fn(); setMsg({ kind: "info", text: done }); await load(); }
    catch (e) { setMsg({ kind: "danger", text: (e as Error).message }); }
    finally { setBusy(""); }
  };
  if (!rows) return <p className="muted">Loading…</p>;
  const pending = rows.filter((r) => r.status === "requested");
  const others = rows.filter((r) => r.status !== "requested");
  return (
    <div className="stack-24">
      <div className="page-head">
        <h1 className="h1">Connectors</h1>
        <p className="lead">{me.isAdmin
          ? "The data connections tools may use. Inspect each request to see the tools it exposes, then approve it for teams and tick the tools allowed. Tools the server does not mark read-only stay off until ticked."
          : `Data connections approved for ${me.team?.name ?? "your team"}'s tools, and your requests. A super admin reviews every new connector.`}</p>
      </div>
      {msg && <div className={`note note-${msg.kind}`} role="status">{msg.text}</div>}
      {asking ? <RequestForm onDone={async (t) => { setAsking(false); if (t) { setMsg({ kind: "info", text: t }); await load(); } }} />
        : <div><button className="btn btn-primary" onClick={() => setAsking(true)}>Request a connector</button></div>}
      {pending.length > 0 && <h2 className="h2">Waiting for review</h2>}
      {pending.map((c) => <ConnectorCard key={c.id} c={c} me={me} teams={teams} busy={busy === c.id} act={act} />)}
      {others.length > 0 && <h2 className="h2">Connectors</h2>}
      {others.map((c) => <ConnectorCard key={c.id} c={c} me={me} teams={teams} busy={busy === c.id} act={act} />)}
    </div>
  );
}

function ConnectorCard({ c, me, teams, busy, act }: { c: ConnectorT; me: Me; teams: TeamT[]; busy: boolean;
  act: (id: string, fn: () => Promise<unknown>, done: string) => Promise<void> }) {
  const [open, setOpen] = useState(c.status === "requested" && me.isAdmin);
  const [allowed, setAllowed] = useState<string[]>(c.allowedTools);
  const [teamIds, setTeamIds] = useState<number[]>(c.teams.map((t) => t.id));
  const [note, setNote] = useState("");
  const [secret, setSecret] = useState("");
  useEffect(() => { setAllowed(c.allowedTools); setTeamIds(c.teams.map((t) => t.id)); }, [c.allowedTools, c.teams]);
  const where = c.kind === "remote" ? c.url : c.package ? `${c.package}@${c.version}` : "";
  const review = me.isAdmin && (c.kind === "remote" || c.kind === "npm" || c.kind === "pypi");
  return (
    <section className="card pad stack-8" aria-label={`Connector ${c.name}`}>
      <div className="row-8 wrap">
        <span className="strong">{c.name}</span><span className="mono small muted">{c.id}</span>
        <span className="chip chip-grey">{KIND[c.kind] ?? c.kind}</span>
        <span className={"chip " + (STATUS[c.status] ?? "chip-grey")}>{c.status}</span>
        <span className="grow" />
        {(c.discoveredTools || me.isAdmin) && <button className="btn btn-text btn-sm" onClick={() => setOpen(!open)}>{open ? "Hide" : "Details"}</button>}
      </div>
      {where && <div className="mono small ellipsis" title={where}>{where}{c.integrity ? ` · ${c.integrity.slice(0, 24)}…` : ""}</div>}
      <div className="muted small">{c.purpose}{c.requestedBy ? ` · requested by ${c.requestedBy.name} ${ago(c.createdAt)}` : ""}</div>
      <div className="chips">
        <span className="muted small">Teams</span>{c.teams.length ? c.teams.map((t) => <span key={t.id} className="chip chip-purple">{t.name}</span>) : <span className="muted small">none</span>}
        <span className="muted small">Tools</span>{c.allowedTools.length ? c.allowedTools.map((t) => <span key={t} className="chip chip-grey mono">{t}</span>) : <span className="muted small">none yet</span>}
      </div>
      {c.reviewNote && <div className="muted small">Review note: {c.reviewNote}</div>}
      {open && review && (
        <div className="stack-12 review">
          {c.credential.kind !== "none" && (
            <form className="row-8 wrap" onSubmit={(e) => { e.preventDefault(); act(c.id, () => api.put(`/api/connectors/${c.id}/credential`, { value: secret }), "Credential saved.").then(() => setSecret("")); }}>
              <label className="field-label" htmlFor={`cred-${c.id}`}>{c.credential.kind === "header" ? "Header" : "Environment variable"} {c.credential.name}</label>
              {c.credential.set && <span className="chip chip-success">ends {c.credential.last4}</span>}
              <input id={`cred-${c.id}`} className="input input-sm grow mono" type="password" autoComplete="off" value={secret} onChange={(e) => setSecret(e.target.value)} placeholder="shared service credential" />
              <button className="btn btn-secondary btn-sm" type="submit" disabled={busy || !secret}>{c.credential.set ? "Replace" : "Save"}</button>
            </form>
          )}
          <div className="row-8">
            <button className="btn btn-secondary btn-sm" disabled={busy} onClick={() => act(c.id, () => api.post(`/api/connectors/${c.id}/inspect`), "Inspected.")}>
              {busy ? <Spinner /> : null} {c.inspectedAt ? "Inspect again" : "Inspect: start it and list its tools"}</button>
            {c.inspectedAt && <span className="muted small">last inspected {ago(c.inspectedAt)}</span>}
          </div>
          {c.inspectError && <div className="note note-danger">Could not inspect: {c.inspectError}</div>}
          {(c.discoveredTools?.length ?? 0) > 0 && (
            <fieldset className="plain">
              <legend className="field-label">Tools the AI may call</legend>
              {c.discoveredTools!.map((t) => (
                <label key={t.name} className="check tool-check">
                  <input type="checkbox" checked={allowed.includes(t.name)} onChange={(e) => setAllowed(e.target.checked ? [...allowed, t.name] : allowed.filter((x) => x !== t.name))} />
                  <span className="mono">{t.name}</span>
                  {t.readOnly === true ? <span className="chip chip-success">read-only</span> : t.destructive ? <span className="chip chip-danger">destructive</span> : <span className="chip chip-gold">may write</span>}
                  <span className="muted small">{t.description}</span>
                </label>
              ))}
            </fieldset>
          )}
          <fieldset className="plain">
            <legend className="field-label">Approved for teams</legend>
            <div className="check-grid">
              {teams.map((t) => (
                <label key={t.id} className="check"><input type="checkbox" checked={teamIds.includes(t.id)} onChange={(e) => setTeamIds(e.target.checked ? [...teamIds, t.id] : teamIds.filter((x) => x !== t.id))} />{t.name}</label>
              ))}
            </div>
          </fieldset>
          <div className="field"><label className="field-label" htmlFor={`note-${c.id}`}>Note</label>
            <input id={`note-${c.id}`} className="input" maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} /></div>
          <div className="row-8">
            <button className="btn btn-primary" disabled={busy || c.status === "rejected" || c.status === "retired"}
                    onClick={() => act(c.id, () => api.post(`/api/connectors/${c.id}/approve`, { teamIds, allowedTools: allowed, note }), "Approved.")}>{c.status === "approved" ? "Save review" : "Approve"}</button>
            {c.status === "requested" && <button className="btn btn-text" disabled={busy} onClick={() => act(c.id, () => api.post(`/api/connectors/${c.id}/reject`, { note }), "Rejected.")}>Reject</button>}
            <span className="grow" />
            {c.status === "approved" && <button className="btn btn-text" disabled={busy}
                                                onClick={() => confirm(`Retire ${c.name}? Every tool stops using it from the next message.`) && act(c.id, () => api.post(`/api/connectors/${c.id}/retire`), "Retired.")}>Retire</button>}
          </div>
        </div>
      )}
      {open && !review && c.discoveredTools && c.discoveredTools.length > 0 && (
        <ul className="history">{c.discoveredTools.map((t) => <li key={t.name}><span className="mono">{t.name}</span> <span className="muted">{t.description}</span></li>)}</ul>
      )}
    </section>
  );
}

function RequestForm({ onDone }: { onDone: (msg: string) => void }) {
  const [f, setF] = useState({ id: "", name: "", purpose: "", kind: "remote", url: "", package: "", version: "", credentialKind: "none", credentialName: "" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  return (
    <form className="card pad stack-12" onSubmit={async (e) => {
      e.preventDefault(); setBusy(true); setError("");
      try { await api.post("/api/connectors", f); onDone("Requested. A super admin reviews it."); }
      catch (x) { setError((x as Error).message); } finally { setBusy(false); }
    }}>
      <h2 className="h3">Request a connector</h2>
      <p className="muted small">Accepted: an https:// MCP server run by a known vendor or by Unicommerce, or an npm or PyPI package at an exact version. Not accepted: uploaded programs, zip files or scripts.</p>
      <div className="row-8 wrap">
        <div className="field grow"><label className="field-label" htmlFor="cr-name">Name</label><input id="cr-name" className="input" required value={f.name} onChange={set("name")} placeholder="Linear" /></div>
        <div className="field"><label className="field-label" htmlFor="cr-id">Id</label><input id="cr-id" className="input mono" required pattern="[a-z][a-z0-9-]{1,38}" value={f.id} onChange={set("id")} placeholder="linear" /></div>
        <div className="field"><label className="field-label" htmlFor="cr-kind">Kind</label>
          <select id="cr-kind" className="input" value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value, credentialKind: "none", credentialName: "" })}>
            <option value="remote">Remote (https URL)</option><option value="npm">npm package</option><option value="pypi">PyPI package</option>
          </select></div>
      </div>
      {f.kind === "remote"
        ? <div className="field"><label className="field-label" htmlFor="cr-url">MCP server URL</label><input id="cr-url" className="input mono" type="url" required value={f.url} onChange={set("url")} placeholder="https://mcp.linear.app/mcp" /></div>
        : <div className="row-8 wrap">
            <div className="field grow"><label className="field-label" htmlFor="cr-pkg">Package</label><input id="cr-pkg" className="input mono" required value={f.package} onChange={set("package")} /></div>
            <div className="field"><label className="field-label" htmlFor="cr-ver">Exact version</label><input id="cr-ver" className="input mono" required value={f.version} onChange={set("version")} placeholder="1.4.2" /></div>
          </div>}
      <div className="field"><label className="field-label" htmlFor="cr-purpose">What is it for, and which tools need it?</label>
        <textarea id="cr-purpose" className="input" rows={2} required value={f.purpose} onChange={set("purpose")} /></div>
      <div className="row-8 wrap">
        <div className="field"><label className="field-label" htmlFor="cr-ck">Credential</label>
          <select id="cr-ck" className="input" value={f.credentialKind} onChange={set("credentialKind")}>
            <option value="none">None</option><option value={f.kind === "remote" ? "header" : "env"}>{f.kind === "remote" ? "A shared HTTP header" : "A shared environment variable"}</option>
          </select></div>
        {f.credentialKind !== "none" && <div className="field grow"><label className="field-label" htmlFor="cr-cn">{f.credentialKind === "header" ? "Header name" : "Variable name"}</label>
          <input id="cr-cn" className="input mono" required value={f.credentialName} onChange={set("credentialName")} placeholder={f.credentialKind === "header" ? "Authorization" : "API_TOKEN"} /></div>}
      </div>
      <span className="muted small">You never enter the credential here: a super admin stores it during review.</span>
      {error && <div className="note note-danger">{error}</div>}
      <div className="row-8"><button className="btn btn-primary" type="submit" disabled={busy}>{busy ? "Checking…" : "Send request"}</button>
        <button className="btn btn-text" type="button" onClick={() => onDone("")}>Cancel</button></div>
    </form>
  );
}
