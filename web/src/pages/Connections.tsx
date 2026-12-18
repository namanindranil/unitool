import { useEffect, useState } from "react";
import { api, day, Me } from "../api";

type Shared = { id: string; name: string; detail: string; ok: boolean; usedBy: string[] };
type RepoS = { name: string; url: string; branch: string; cloned: boolean; sha?: string; date?: string; usedBy: string[] };

export function Connections({ me, onChange }: { me: Me; onChange: () => Promise<void> }) {
  const [data, setData] = useState<{ shared: Shared[]; repos: RepoS[] } | null>(null);
  const [email, setEmail] = useState(me.email);
  const [kUser, setKUser] = useState(me.email);
  const [kPass, setKPass] = useState("");
  const [kBusy, setKBusy] = useState(false);
  const [kError, setKError] = useState("");
  const [token, setToken] = useState("");
  const [cToken, setCToken] = useState("");
  const [cBusy, setCBusy] = useState(false);
  const [cError, setCError] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { api.get<{ shared: Shared[]; repos: RepoS[] }>("/api/connections").then(setData); }, []);

  return (
    <main className="page">
      <div className="page-head">
        <h1 className="h1">Connections</h1>
        <p className="lead">Tools read through shared connections that the platform manages. Anything a tool writes, such as a Jira comment, goes out under your own account, and only after you approve it in the chat.</p>
      </div>

      <section className="stack-12">
        <div><h2 className="h2">Your accounts</h2><span className="muted small">Each is used only for your own runs and the writes you approve</span></div>
        <div className="card">
          <div className="conn-row">
            <span className="conn-icon claude" aria-hidden="true">C</span>
            <div className="grow min0">
              <div className="strong">Claude</div>
              <div className="muted small">{me.claude.connected
                ? `Connected with the token ending ${me.claude.last4}. Used by tools that run on your own account. ${me.claude.expired ? "It expired" : "It expires"} on ${day(me.claude.expiresAt)}.`
                : "Some tools run on your own Claude account rather than a shared key. Connect it to use them."}</div>
              {me.claude.error && <div className="note note-warning">{me.claude.error}. Connect again with a fresh token.</div>}
              {!me.claude.error && (me.claude.expired || me.claude.expiresSoon) && (
                <div className="note note-warning">{me.claude.expired ? "Your token has expired." : `Your token expires on ${day(me.claude.expiresAt)}.`} Run <code>claude setup-token</code> and connect again below.</div>
              )}
            </div>
            {me.claude.connected ? (
              <>
                <span className={"chip " + (me.claude.error || me.claude.expired ? "chip-gold" : "chip-success")}>{me.claude.error || me.claude.expired ? "Needs a new token" : "Connected"}</span>
                <button className="btn btn-tertiary btn-sm" onClick={async () => { await api.del("/api/me/claude"); await onChange(); }}>Disconnect</button>
              </>
            ) : <span className="chip chip-grey">Not connected</span>}
          </div>
          {(!me.claude.connected || me.claude.error || me.claude.expired || me.claude.expiresSoon) && (
            <form className="conn-form" onSubmit={async (e) => {
              e.preventDefault(); setCBusy(true); setCError("");
              try { await api.put("/api/me/claude", { token: cToken }); setCToken(""); await onChange(); }
              catch (x) { setCError((x as Error).message); } finally { setCBusy(false); }
            }}>
              <ol className="muted small conn-steps">
                <li>In a terminal on your laptop, run <code>claude setup-token</code> and sign in with your Unicommerce Claude account.</li>
                <li>Paste the token it prints (it starts with <code>sk-ant-oat</code>). It lasts a year.</li>
              </ol>
              <div className="field">
                <label className="field-label" htmlFor="claude-token">Claude token</label>
                <input id="claude-token" className="input mono" type="password" required autoComplete="off" value={cToken} onChange={(e) => setCToken(e.target.value)} />
                <span className="muted small">Stored encrypted and used only for your own runs. Revoke it any time at claude.ai, Settings, Claude Code.</span>
              </div>
              {cError && <div className="note note-danger">{cError}</div>}
              <div><button className="btn btn-primary" type="submit" disabled={cBusy}>Connect Claude</button></div>
            </form>
          )}
          <div className="conn-row conn-row-sep">
            <span className="conn-icon info" aria-hidden="true">J</span>
            <div className="grow min0">
              <div className="strong">Jira</div>
              <div className="muted small">{me.jira.connected ? `Connected as ${me.jira.displayName} (${me.jira.email}). Posts the comments you approve.` : "Needed to approve comments that skills draft. Use an Atlassian API token for your own account."}</div>
            </div>
            {me.jira.connected ? (
              <>
                <span className="chip chip-success">Connected</span>
                <button className="btn btn-tertiary btn-sm" onClick={async () => { await api.del("/api/me/jira"); await onChange(); }}>Disconnect</button>
              </>
            ) : <span className="chip chip-grey">Not connected</span>}
          </div>
          {!me.jira.connected && (
            <form className="conn-form" onSubmit={async (e) => {
              e.preventDefault(); setBusy(true); setError("");
              try { await api.put("/api/me/jira", { email, token }); setToken(""); await onChange(); }
              catch (x) { setError((x as Error).message); } finally { setBusy(false); }
            }}>
              <div className="field">
                <label className="field-label" htmlFor="jira-email">Atlassian account email</label>
                <input id="jira-email" className="input" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
              </div>
              <div className="field">
                <label className="field-label" htmlFor="jira-token">API token</label>
                <input id="jira-token" className="input" type="password" required autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} />
                <span className="muted small">Create one at <a href="https://id.atlassian.com/manage-profile/security/api-tokens" target="_blank" rel="noreferrer">id.atlassian.com, Security, API tokens</a>. It is checked with Jira, then stored encrypted.</span>
              </div>
              {error && <div className="note note-danger">{error}</div>}
              <div><button className="btn btn-primary" type="submit" disabled={busy}>Connect Jira</button></div>
            </form>
          )}
          <div className="conn-row conn-row-sep">
            <span className="conn-icon kapture" aria-hidden="true">K</span>
            <div className="grow min0">
              <div className="strong">Kapture</div>
              <div className="muted small">{me.kapture.connected ? `Connected as ${me.kapture.displayName} (${me.kapture.username}). On-call runs read Kapture tickets with this login.` : "Needed by On-call debug to read Kapture tickets and notes. Use your own Kapture login."}</div>
            </div>
            {me.kapture.connected ? (
              <>
                <span className="chip chip-success">Connected</span>
                <button className="btn btn-tertiary btn-sm" onClick={async () => { await api.del("/api/me/kapture"); await onChange(); }}>Disconnect</button>
              </>
            ) : <span className="chip chip-grey">Not connected</span>}
          </div>
          {!me.kapture.connected && (
            <form className="conn-form" onSubmit={async (e) => {
              e.preventDefault(); setKBusy(true); setKError("");
              try { await api.put("/api/me/kapture", { username: kUser, password: kPass }); setKPass(""); await onChange(); }
              catch (x) { setKError((x as Error).message); } finally { setKBusy(false); }
            }}>
              <div className="field">
                <label className="field-label" htmlFor="kap-user">Kapture username</label>
                <input id="kap-user" className="input" type="text" autoComplete="username" required value={kUser} onChange={(e) => setKUser(e.target.value)} />
              </div>
              <div className="field">
                <label className="field-label" htmlFor="kap-pass">Kapture password</label>
                <input id="kap-pass" className="input" type="password" autoComplete="current-password" required value={kPass} onChange={(e) => setKPass(e.target.value)} />
                <span className="muted small">Checked by logging in to Kapture, then stored encrypted. Only your own runs use it.</span>
              </div>
              {kError && <div className="note note-danger">{kError}</div>}
              <div><button className="btn btn-primary" type="submit" disabled={kBusy}>{kBusy ? "Checking with Kapture…" : "Connect Kapture"}</button></div>
            </form>
          )}
        </div>
      </section>

      <section className="stack-12">
        <div><h2 className="h2">Shared by the platform</h2><span className="muted small">Read only. Every user with the tool uses these.</span></div>
        <div className="card table-wrap">
          <table className="table">
            <thead><tr><th>Connection</th><th>Access</th><th>Used by</th><th>Status</th></tr></thead>
            <tbody>
              {data?.shared.map((c) => (
                <tr key={c.id}>
                  <td className="strong">{c.name}</td><td>{c.detail}</td><td>{c.usedBy.join(", ")}</td>
                  <td>{c.ok ? <span className="chip chip-success" title="Registered on the platform host. A login failure shows up in the run itself.">Configured</span> : <span className="chip chip-danger">Not set up</span>}</td>
                </tr>
              ))}
              {data?.repos.map((r) => (
                <tr key={r.name}>
                  <td><div className="strong">Code: {r.name}</div><div className="mono small muted">{r.url.replace(/^git@github.com:/, "")} · {r.branch}</div></td>
                  <td>Platform clone, pulled before runs. You do not need GitHub access.</td>
                  <td>{r.usedBy.join(", ")}</td>
                  <td>{r.cloned ? <span className="chip chip-success">{r.sha} · {r.date}</span> : <span className="chip chip-grey">Cloned on first run</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </main>
  );
}
