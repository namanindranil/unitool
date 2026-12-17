import { useCallback, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ago, api, Conversation, Me } from "../api";
import { Spinner, Send, Trash } from "../components/Icons";
import { Link, navigate } from "../router";

type FileT = { path: string; size: number; content: string };
type DraftT = {
  version: number; name: string; mark: string; description: string; starterPrompts: string[]; knowledge: string;
  effort: string; recommendedModel: string; attachments: boolean; atlassianRead: boolean; proposals: string[];
  connectors: string[]; skills: { name: string; path: string }[]; files: FileT[]; problems: string[];
};
type ToolDraft = {
  id: string; name: string; status: string; ownerTeam: string; ownerTeamId: number; currentVersion: number | null; draft: DraftT | null;
  availableConnectors: { id: string; tools: string[] }[];
};
type VersionT = { number: number; publishedAt: string | null; createdAt: string; current: boolean; draft: boolean; by: string | null; skills: string[]; connectors: string[] };

const MAX_UPLOAD = 1_000_000;

/** Build or edit one tool: a chat with the tool builder beside the draft it edits. */
export function Builder({ toolId, me }: { toolId: string; me: Me }) {
  const [tool, setTool] = useState<ToolDraft | null>(null);
  const [versions, setVersions] = useState<VersionT[]>([]);
  const [msg, setMsg] = useState<{ kind: "info" | "danger"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    try {
      const [t, v] = await Promise.all([api.get<ToolDraft>(`/api/tools/${toolId}/draft`), api.get<VersionT[]>(`/api/tools/${toolId}/versions`)]);
      setTool(t); setVersions(v);
    } catch (e) { setMsg({ kind: "danger", text: (e as Error).message }); }
  }, [toolId]);
  useEffect(() => { load(); }, [load]);

  const act = async (fn: () => Promise<unknown>, done: string) => {
    setBusy(true); setMsg(null);
    try { await fn(); if (done) setMsg({ kind: "info", text: done }); await load(); }
    catch (e) { setMsg({ kind: "danger", text: (e as Error).message }); }
    finally { setBusy(false); }
  };

  if (!tool) return msg ? <div className="note note-danger">{msg.text}</div> : <p className="muted">Loading…</p>;
  const d = tool.draft;
  return (
    <div className="stack-16">
      <div className="row-8">
        <Link to="/admin/tools" className="btn btn-text btn-sm">← Tools</Link>
        <h1 className="h1 grow">{d?.name ?? tool.name}</h1>
        <span className="chip chip-grey">Owned by {tool.ownerTeam}</span>
        {tool.currentVersion ? <span className="chip chip-success">Live: version {tool.currentVersion}</span> : <span className="chip chip-gold">Never published</span>}
        {d && <span className="chip chip-purple">Editing draft {d.version}</span>}
      </div>
      {msg && <div className={`note note-${msg.kind}`} role="status">{msg.text}</div>}
      {!d ? (
        <div className="card pad stack-12">
          <p>Version {tool.currentVersion} is live. Start a draft to change it; people keep using version {tool.currentVersion} until you publish.</p>
          <div><button className="btn btn-primary" disabled={busy} onClick={() => act(() => api.post(`/api/tools/${toolId}/draft`), "")}>Edit this tool</button></div>
        </div>
      ) : (
        <div className="builder-grid">
          <BuilderChat toolId={toolId} onTurnDone={load} />
          <div className="stack-16 min0">
            <PublishPanel tool={tool} draft={d} me={me} busy={busy} act={act} />
            <SettingsPanel tool={tool} draft={d} busy={busy} act={act} />
            <FilesPanel toolId={toolId} draft={d} busy={busy} act={act} />
          </div>
        </div>
      )}
      <VersionsPanel toolId={toolId} versions={versions} busy={busy} act={act} />
    </div>
  );
}

type Act = (fn: () => Promise<unknown>, done: string) => Promise<void>;

function PublishPanel({ tool, draft, busy, act }: { tool: ToolDraft; draft: DraftT; me: Me; busy: boolean; act: Act }) {
  const [grant, setGrant] = useState(!tool.currentVersion);
  const [testing, setTesting] = useState(false);
  const [prompt, setPrompt] = useState(draft.starterPrompts[0] ?? "");
  return (
    <section className="card pad stack-12" aria-label="Test and publish">
      <h2 className="h3">Test and publish</h2>
      {draft.problems.length > 0
        ? <ul className="problems">{draft.problems.map((p) => <li key={p}>{p}</li>)}</ul>
        : <div className="note note-success">Ready to publish.</div>}
      {testing ? (
        <form className="row-8" onSubmit={(e) => {
          e.preventDefault();
          act(async () => { const r = await api.post<{ id: string }>("/api/conversations/tests", { skillId: tool.id, text: prompt }); navigate(`/c/${r.id}`); }, "");
        }}>
          <label className="sr-only" htmlFor="test-prompt">First message</label>
          <input id="test-prompt" className="input grow" required value={prompt} placeholder="Ask what a user would ask" onChange={(e) => setPrompt(e.target.value)} />
          <button className="btn btn-primary" type="submit" disabled={busy || !prompt.trim()}>Start test chat</button>
        </form>
      ) : (
        <div className="row-8 wrap">
          <button className="btn btn-secondary" disabled={busy} onClick={() => setTesting(true)}>Test in a private chat</button>
          <label className="check"><input type="checkbox" checked={grant} onChange={(e) => setGrant(e.target.checked)} />Give everyone in {tool.ownerTeam} access</label>
          <span className="grow" />
          <button className="btn btn-text" disabled={busy} onClick={() => confirm(tool.currentVersion ? "Throw this draft away? The live version stays." : "Delete this tool? It was never published.") &&
            act(async () => { const r = await api.del<{ deleted: boolean }>(`/api/tools/${tool.id}/draft`); if (r.deleted) navigate("/admin/tools"); }, "Draft discarded.")}>
            {tool.currentVersion ? "Discard draft" : "Delete tool"}</button>
          <button className="btn btn-primary" disabled={busy || draft.problems.length > 0}
                  onClick={() => confirm(`Publish ${draft.name} as version ${draft.version}? It applies from the next message.`) &&
                    act(() => api.post(`/api/tools/${tool.id}/publish`, { grantTeam: grant }), `Version ${draft.version} is live.`)}>Publish version {draft.version}</button>
        </div>
      )}
      <span className="muted small">Test chats use the draft and only you see them. They count against the tool's monthly caps. Set the Claude key, model and caps on the <Link to="/admin/tools">Tools page</Link>.</span>
    </section>
  );
}

function SettingsPanel({ tool, draft, busy, act }: { tool: ToolDraft; draft: DraftT; busy: boolean; act: Act }) {
  const [f, setF] = useState(() => ({ ...draft, prompts: draft.starterPrompts.join("\n") }));
  useEffect(() => { setF({ ...draft, prompts: draft.starterPrompts.join("\n") }); }, [draft]);
  const save = () => act(() => api.patch(`/api/tools/${tool.id}/draft`, {
    name: f.name, mark: f.mark, description: f.description, starterPrompts: f.prompts.split("\n"), knowledge: f.knowledge,
    effort: f.effort, connectors: f.connectors, atlassianRead: f.atlassianRead, attachments: f.attachments,
    proposals: f.proposals,
  }), "Settings saved.");
  const toggle = (list: string[], v: string, on: boolean) => on ? [...list, v] : list.filter((x) => x !== v);
  return (
    <section className="card pad stack-12" aria-label="Draft settings">
      <h2 className="h3">What it is</h2>
      <div className="row-8">
        <div className="field grow"><label className="field-label" htmlFor="d-name">Name</label>
          <input id="d-name" className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
        <div className="field"><label className="field-label" htmlFor="d-mark">Mark</label>
          <input id="d-mark" className="input amount" maxLength={4} value={f.mark} onChange={(e) => setF({ ...f, mark: e.target.value })} /></div>
      </div>
      <div className="field"><label className="field-label" htmlFor="d-desc">One-line description</label>
        <input id="d-desc" className="input" value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></div>
      <div className="field"><label className="field-label" htmlFor="d-prompts">Starter prompts (one per line)</label>
        <textarea id="d-prompts" className="input" rows={3} value={f.prompts} onChange={(e) => setF({ ...f, prompts: e.target.value })} /></div>
      <div className="row-8 wrap">
        <div className="field"><label className="field-label" htmlFor="d-kb">Knowledge base</label>
          <select id="d-kb" className="input" value={f.knowledge} onChange={(e) => setF({ ...f, knowledge: e.target.value })}>
            <option value="none">Not used</option><option value="read">Read</option><option value="readwrite">Read and save notes (super admin publishes)</option>
          </select></div>
        <div className="field"><label className="field-label" htmlFor="d-effort">Effort</label>
          <select id="d-effort" className="input" value={f.effort} onChange={(e) => setF({ ...f, effort: e.target.value })}>
            <option value="low">Low: lookups</option><option value="medium">Medium</option><option value="high">High: long investigations</option>
          </select></div>
      </div>
      <fieldset className="plain">
        <legend className="field-label">Connectors approved for {tool.ownerTeam}</legend>
        {tool.availableConnectors.length === 0 && <span className="muted small">None yet. <Link to="/admin/connectors">Request one</Link>.</span>}
        {tool.availableConnectors.map((c) => (
          <label key={c.id} className="check" title={c.tools.join(", ")}>
            <input type="checkbox" checked={f.connectors.includes(c.id)} onChange={(e) => setF({ ...f, connectors: toggle(f.connectors, c.id, e.target.checked) })} />
            {c.id} <span className="muted small">({c.tools.length} tools)</span>
          </label>
        ))}
        <label className="check"><input type="checkbox" checked={f.atlassianRead} onChange={(e) => setF({ ...f, atlassianRead: e.target.checked })} />Read Jira and Confluence (each person's own Jira login)</label>
        <label className="check"><input type="checkbox" checked={f.proposals.includes("jira_comment")} onChange={(e) => setF({ ...f, proposals: toggle(f.proposals, "jira_comment", e.target.checked) })} />Draft Jira comments the person approves</label>
        <label className="check"><input type="checkbox" checked={f.attachments} onChange={(e) => setF({ ...f, attachments: e.target.checked })} />Read Jira attachments</label>
      </fieldset>
      <div><button className="btn btn-secondary" disabled={busy} onClick={save}>Save settings</button></div>
    </section>
  );
}

function FilesPanel({ toolId, draft, busy, act }: { toolId: string; draft: DraftT; busy: boolean; act: Act }) {
  const [open, setOpen] = useState<string | null>(draft.files[0]?.path ?? null);
  const [text, setText] = useState("");
  const [newPath, setNewPath] = useState("");
  const current = draft.files.find((f) => f.path === open) ?? null;
  useEffect(() => { setText(current?.content ?? ""); }, [current?.path, current?.content]);
  const upload = async (list: FileList | null) => {
    if (!list) return;
    for (const file of Array.from(list)) {
      if (!/\.(md|txt)$/i.test(file.name)) throw new Error(`${file.name}: only .md and .txt files`);
      if (file.size > MAX_UPLOAD) throw new Error(`${file.name}: larger than 1 MB`);
      const path = `${toolId}/${file.name}`;
      await api.put(`/api/tools/${toolId}/draft/files`, { path, content: await file.text() });
    }
  };
  return (
    <section className="card pad stack-12" aria-label="Files">
      <div className="row-8">
        <h2 className="h3 grow">Instructions</h2>
        <label className="btn btn-secondary btn-sm">Upload .md or .txt
          <input type="file" accept=".md,.txt,text/markdown,text/plain" multiple className="sr-only"
                 onChange={(e) => { const files = e.target.files; act(() => upload(files), "Uploaded."); e.target.value = ""; }} />
        </label>
      </div>
      <span className="muted small">Each folder with a SKILL.md is one skill: {draft.skills.map((s) => s.name).join(", ") || "none yet"}.</span>
      <div className="files-grid">
        <ul className="file-list">
          {draft.files.map((f) => (
            <li key={f.path}><button className={"file-pick" + (f.path === open ? " on" : "")} onClick={() => setOpen(f.path)}>{f.path}<span className="muted small"> {(f.size / 1024).toFixed(1)} KB</span></button></li>
          ))}
          <li>
            <form className="row-4" onSubmit={(e) => { e.preventDefault(); const p = newPath.trim(); act(() => api.put(`/api/tools/${toolId}/draft/files`, { path: p, content: "" }), "").then(() => { setOpen(p); setNewPath(""); }); }}>
              <label className="sr-only" htmlFor="new-file">New file path</label>
              <input id="new-file" className="input input-sm grow" placeholder={`${toolId}/notes.md`} value={newPath} onChange={(e) => setNewPath(e.target.value)} />
              <button className="btn btn-text btn-sm" type="submit" disabled={!newPath.trim()}>Add</button>
            </form>
          </li>
        </ul>
        {current ? (
          <div className="stack-8 min0">
            <label className="sr-only" htmlFor="file-text">{current.path}</label>
            <textarea id="file-text" className="input mono file-edit" rows={22} value={text} onChange={(e) => setText(e.target.value)} />
            <div className="row-8">
              <button className="btn btn-secondary btn-sm" disabled={busy || text === current.content}
                      onClick={() => act(() => api.put(`/api/tools/${toolId}/draft/files`, { path: current.path, content: text }), `Saved ${current.path}.`)}>Save file</button>
              <span className="grow" />
              <button className="btn btn-text btn-sm" disabled={busy} aria-label={`Delete ${current.path}`}
                      onClick={() => confirm(`Delete ${current.path}?`) && act(() => api.del(`/api/tools/${toolId}/draft/files?path=${encodeURIComponent(current.path)}`), "Deleted.").then(() => setOpen(null))}><Trash size={14} /> Delete</button>
            </div>
          </div>
        ) : <p className="muted">Pick a file, add one, or ask the builder to write it.</p>}
      </div>
    </section>
  );
}

function VersionsPanel({ toolId, versions, busy, act }: { toolId: string; versions: VersionT[]; busy: boolean; act: Act }) {
  const published = versions.filter((v) => v.publishedAt);
  if (published.length === 0) return null;
  return (
    <section className="card pad stack-8" aria-label="Versions">
      <h2 className="h3">Versions</h2>
      <div className="table-wrap"><table className="table">
        <thead><tr><th>Version</th><th>Published</th><th>Skills</th><th>Connectors</th><th /></tr></thead>
        <tbody>
          {published.map((v) => (
            <tr key={v.number}>
              <td className="strong">{v.number}{v.current && <span className="chip chip-success">Live</span>}</td>
              <td>{ago(v.publishedAt)}{v.by ? ` by ${v.by}` : ""}</td>
              <td>{v.skills.join(", ")}</td><td>{v.connectors.join(", ") || "—"}</td>
              <td>{!v.current && <button className="btn btn-text btn-sm" disabled={busy}
                                         onClick={() => confirm(`Make version ${v.number} live again? It applies from the next message.`) && act(() => api.post(`/api/tools/${toolId}/versions/${v.number}/restore`), `Version ${v.number} is live again.`)}>Make live</button>}</td>
            </tr>
          ))}
        </tbody>
      </table></div>
    </section>
  );
}

/** The chat with the tool builder. It edits the draft through its own tools; the draft reloads after each reply. */
function BuilderChat({ toolId, onTurnDone }: { toolId: string; onTurnDone: () => Promise<void> }) {
  const key = `builder-chat-${toolId}`;
  const [cid, setCid] = useState<string | null>(() => { try { return sessionStorage.getItem(key); } catch { return null; } });
  const [conv, setConv] = useState<Conversation | null>(null);
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const bottom = useRef<HTMLDivElement | null>(null);
  const wasBusy = useRef(false);

  const load = useCallback(async (id: string) => {
    try { const c = await api.get<Conversation>(`/api/conversations/${id}`); setConv(c); return c; }
    catch { setCid(null); try { sessionStorage.removeItem(key); } catch { /* private mode */ } return null; }
  }, [key]);
  useEffect(() => { if (cid) load(cid); }, [cid, load]);
  useEffect(() => {
    if (!cid || !conv?.busy) {
      if (wasBusy.current) { wasBusy.current = false; onTurnDone(); }
      return;
    }
    wasBusy.current = true;
    const t = setTimeout(() => load(cid), 1500);
    return () => clearTimeout(t);
  }, [cid, conv, load, onTurnDone]);
  useEffect(() => { bottom.current?.scrollIntoView({ block: "end" }); }, [conv?.messages.length, conv?.busy]);

  const send = async () => {
    const body = text.trim();
    if (!body) return;
    setSending(true); setError("");
    try {
      if (!cid) {
        const r = await api.post<{ id: string }>("/api/conversations/builds", { skillId: toolId, text: body });
        try { sessionStorage.setItem(key, r.id); } catch { /* private mode */ }
        setCid(r.id);
      } else {
        await api.post(`/api/conversations/${cid}/messages`, { text: body });
        await load(cid);
      }
      setText("");
    } catch (e) { setError((e as Error).message); }
    finally { setSending(false); }
  };
  const run = conv?.runs[conv.runs.length - 1];
  const steps = run?.events.filter((e) => e.kind === "step").length ?? 0;
  return (
    <section className="card builder-chat" aria-label="Tool builder chat">
      <div className="builder-chat-head row-8">
        <h2 className="h3 grow">Tool builder</h2>
        {cid && <button className="btn btn-text btn-sm" onClick={() => { setCid(null); setConv(null); try { sessionStorage.removeItem(key); } catch { /* private mode */ } }}>New chat</button>}
      </div>
      <div className="builder-chat-scroll">
        {!conv && <p className="muted">Describe the job: what the tool should do, for whom, where the information comes from, and what it must never do. The builder writes the instructions and settings into the draft; you review, test and publish.</p>}
        {conv?.messages.map((m) => m.role === "user"
          ? <div key={m.id} className="bubble-user">{m.content}</div>
          : <div key={m.id} className="md"><ReactMarkdown remarkPlugins={[remarkGfm]}>{m.content}</ReactMarkdown></div>)}
        {conv?.busy && <div className="muted row-8"><Spinner /> Working{steps ? ` · ${steps} steps` : ""}…</div>}
        {run?.status === "failed" && !conv?.busy && <div className="note note-danger">{run.error || "The builder failed."}</div>}
        <div ref={bottom} />
      </div>
      {error && <div className="note note-danger">{error}</div>}
      <form className="composer" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <label htmlFor="builder-input" className="sr-only">Message the tool builder</label>
        <textarea id="builder-input" rows={3} value={text} placeholder="For example: a tool that explains why a return order was rejected, using the replicas"
                  onChange={(e) => setText(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); if (!conv?.busy) send(); } }} />
        <div className="composer-row"><span className="muted small">Runs on the platform's key</span><span className="grow" />
          <button className="btn btn-primary btn-icon" type="submit" aria-label="Send" disabled={sending || !!conv?.busy || !text.trim()}>{sending || conv?.busy ? <Spinner /> : <Send />}</button>
        </div>
      </form>
    </section>
  );
}

/** Start a new tool: id, name and description. */
export function NewToolForm({ onCancel }: { onCancel: () => void }) {
  const [f, setF] = useState({ id: "", name: "", description: "" });
  const [error, setError] = useState("");
  return (
    <form className="card pad stack-12" onSubmit={async (e) => {
      e.preventDefault(); setError("");
      try { const r = await api.post<{ id: string }>("/api/tools", f); navigate(`/admin/tools/${r.id}/build`); }
      catch (x) { setError((x as Error).message); }
    }}>
      <h2 className="h3">New tool</h2>
      <div className="row-8 wrap">
        <div className="field grow"><label className="field-label" htmlFor="nt-name">Name</label>
          <input id="nt-name" className="input" required value={f.name} onChange={(e) => {
            const name = e.target.value;
            setF({ ...f, name, id: f.id && f.id !== slug(f.name) ? f.id : slug(name) });
          }} /></div>
        <div className="field"><label className="field-label" htmlFor="nt-id">Id</label>
          <input id="nt-id" className="input mono" required pattern="[a-z][a-z0-9-]{1,38}" value={f.id} onChange={(e) => setF({ ...f, id: e.target.value })} /></div>
      </div>
      <div className="field"><label className="field-label" htmlFor="nt-desc">One-line description</label>
        <input id="nt-desc" className="input" value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></div>
      {error && <div className="note note-danger">{error}</div>}
      <div className="row-8"><button className="btn btn-primary" type="submit">Create draft</button><button className="btn btn-text" type="button" onClick={onCancel}>Cancel</button></div>
    </form>
  );
}

function slug(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").replace(/^[^a-z]+/, "").slice(0, 39);
}
