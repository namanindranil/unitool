import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api, ago, Conversation, ConversationSummary, duration, Me, money, Proposal, RunEventT, RunT, Skill } from "../api";
import { Alert, Check, Chevron, Download, External, FileText, Lock, Pencil, Plus, Send, Shield, Spinner, Trash } from "../components/Icons";
import { Link, navigate } from "../router";

type Props = {
  me: Me; skills: Skill[]; convs: ConversationSummary[]; path: string;
  reloadConvs: () => Promise<void>; reloadSkills: () => Promise<void>;
};

type Live = { runId: string | null; steps: RunEventT[]; texts: string[]; files: RunEventT[]; status: string };
const emptyLive: Live = { runId: null, steps: [], texts: [], files: [], status: "" };

function Md({ text }: { text: string }) {
  return (
    <div className="md">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={{ a: (p) => <a {...p} target="_blank" rel="noreferrer" /> }}>{text}</ReactMarkdown>
    </div>
  );
}

export function Chat({ me, skills, convs, path, reloadConvs, reloadSkills }: Props) {
  const cid = path.startsWith("/c/") ? path.slice(3) : null;
  const mine = skills.filter((s) => s.granted);
  const [conv, setConv] = useState<Conversation | null>(null);
  const [live, setLive] = useState<Live>(emptyLive);
  const [newSkill, setNewSkill] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [files, setFiles] = useState<{ name: string; size: number }[]>([]);
  const es = useRef<EventSource | null>(null);
  const bottom = useRef<HTMLDivElement | null>(null);

  const skillId = conv?.skillId ?? newSkill ?? mine[0]?.id ?? null;
  const skill = skills.find((s) => s.id === skillId) ?? null;

  const load = useCallback(async (id: string) => {
    const c = await api.get<Conversation>(`/api/conversations/${id}`);
    setConv(c);
    setFiles(await api.get(`/api/conversations/${id}/files`));
    return c;
  }, []);

  const follow = useCallback((id: string, after: number, runId: string) => {
    es.current?.close();
    const src = new EventSource(`/api/conversations/${id}/events?after=${after}`);
    es.current = src;
    const add = (kind: string) => (ev: MessageEvent) => {
      const data = JSON.parse(ev.data) as RunEventT & { status?: string; id?: string; target?: string; body?: string };
      // Only the turn being followed: earlier turns' events (replayed for safety) must not close the stream.
      if (data.runId && data.runId !== runId) return;
      setLive((l) => {
        const base = { ...l, runId };
        if (kind === "step" || kind === "blocked" || kind === "notice") return { ...base, steps: [...base.steps, { ...data, kind }] };
        if (kind === "text") return { ...base, texts: [...base.texts, data.text ?? ""] };
        if (kind === "file") return { ...base, files: [...base.files, data] };
        if (kind === "status") return { ...base, status: data.status ?? "" };
        return base;
      });
      if (kind === "proposal" || kind === "proposal_update") load(id);
      if (kind === "status" && (data.status === "done" || data.status === "failed")) {
        src.close();
        load(id).then(() => setLive(emptyLive));
        reloadConvs();
      }
    };
    ["step", "blocked", "notice", "text", "file", "status", "proposal", "proposal_update", "error"].forEach((k) => src.addEventListener(k, add(k)));
    src.addEventListener("idle", () => { src.close(); load(id).then(() => setLive(emptyLive)); });
    src.onerror = () => { /* EventSource retries by itself */ };
  }, [load, reloadConvs]);

  useEffect(() => {
    es.current?.close();
    setLive(emptyLive); setError("");
    if (!cid) { setConv(null); setFiles([]); return; }
    load(cid).then((c) => {
      const running = c.runs[c.runs.length - 1];
      if (c.busy && running) follow(cid, 0, running.id);
    })
      .catch((e) => setError(e.message));
    return () => es.current?.close();
  }, [cid, load, follow]);

  useEffect(() => {
    const q = new URLSearchParams(location.search).get("skill");
    if (!cid && q) setNewSkill(q);
  }, [cid, path]);

  useEffect(() => { bottom.current?.scrollIntoView({ block: "end" }); }, [conv?.messages.length, live.steps.length, live.texts.length]);

  const busy = !!conv?.busy || !!live.runId || sending;

  async function send(message?: string) {
    const body = (message ?? text).trim();
    if (!body || !skillId) return;
    setSending(true); setError("");
    try {
      if (!conv) {
        const r = await api.post<{ id: string }>("/api/conversations", { skillId, text: body });
        setText("");
        await reloadConvs();
        navigate(`/c/${r.id}`);
      } else {
        const r = await api.post<{ runId: string }>(`/api/conversations/${conv.id}/messages`, { text: body });
        setText("");
        const c = await load(conv.id);
        follow(conv.id, Math.max(0, c.lastEventId - 20), r.runId);
      }
    } catch (e) { setError((e as Error).message); }
    finally { setSending(false); }
  }

  const lastRun = conv?.runs[conv.runs.length - 1];

  return (
    <div className="chat">
      <aside className="chat-side" aria-label="Tools and recent chats">
        <button className="btn btn-primary btn-block" onClick={() => { setNewSkill(null); navigate("/"); }}><Plus /> New chat</button>
        <section>
          <h2 className="side-h">Your tools</h2>
          {mine.length === 0 && <p className="muted small">No tools yet. Ask an admin to give your role access.</p>}
          {mine.map((s) => (
            <button key={s.id} className={"skill-row" + (!cid && skillId === s.id ? " selected" : "")}
                    onClick={() => { setNewSkill(s.id); navigate(`/?skill=${s.id}`); }}>
              <span className={"skill-mark" + (!cid && skillId === s.id ? " on" : "")} aria-hidden="true">{s.mark}</span>{s.name}
            </button>
          ))}
          {skills.filter((s) => !s.granted).map((s) => (
            <div key={s.id} className="skill-row locked">
              <span className="skill-mark" aria-hidden="true"><Lock size={12} /></span>
              <span className="grow">{s.name}</span>
              {s.requested ? <span className="chip chip-gold">Requested</span>
                : <button className="btn-text small" onClick={async () => { await api.post(`/api/skills/${s.id}/request`); reloadSkills(); }}>Request</button>}
            </div>
          ))}
        </section>
        <section>
          <h2 className="side-h">Recent</h2>
          {convs.length === 0 && <p className="muted small">Your chats show up here.</p>}
          {convs.map((c) => (
            <div key={c.id} className={"recent" + (c.id === cid ? " active" : "")}>
              <Link to={`/c/${c.id}`} className="recent-link">
                <span className="recent-title">{c.title}</span>
                <span className="recent-meta">{skills.find((s) => s.id === c.skillId)?.name ?? c.skillId} · {ago(c.updatedAt)}</span>
              </Link>
              <button className="icon-btn" aria-label={`Archive ${c.title}`} onClick={async () => {
                await api.del(`/api/conversations/${c.id}`); await reloadConvs(); if (c.id === cid) navigate("/");
              }}><Trash size={14} /></button>
            </div>
          ))}
        </section>
      </aside>

      <main className="chat-main">
        {conv ? (
          <div className="chat-head">
            <h1 className="chat-title">{conv.title}</h1>
            {skill && <span className="chip chip-purple">{skill.name}</span>}
            {busy && <span className="chip chip-info"><Spinner size={12} /> Working</span>}
          </div>
        ) : null}

        <div className="chat-scroll">
          <div className="chat-col">
            {!conv && skill && (
              <div className="empty">
                <span className="skill-mark big on" aria-hidden="true">{skill.mark}</span>
                <h1 className="h1">New chat with {skill.name}</h1>
                <p className="lead">{skill.description}</p>
                <div className="chips"><span className="muted small">Skills</span>{skill.skills.map((x) => <span key={x} className="chip chip-purple">{x}</span>)}</div>
                <div className="chips"><span className="muted small">Connects to</span>{skill.connections.map((c) => <span key={c} className="chip chip-grey">{c}</span>)}</div>
                {!skill.available && <div className="note note-warning">One of this tool's skills is missing on the server. An admin needs to fix its path.</div>}
                <div className="stack-8">
                  {skill.starterPrompts.map((p) => <button key={p} className="starter" onClick={() => setText(p)}>{p}</button>)}
                </div>
              </div>
            )}
            {!conv && !skill && <div className="empty"><h1 className="h1">No tools yet</h1><p className="lead">An admin needs to give your role at least one tool.</p></div>}

            {conv?.messages.map((m) => m.role === "user" ? (
              <div key={m.id} className="bubble-user">{m.content}</div>
            ) : (
              <AssistantTurn key={m.id} me={me} conv={conv} run={conv.runs.find((r) => r.id === m.runId)} content={m.content}
                             onChanged={() => load(conv.id)} />
            ))}
            {conv && conv.runs.filter((r) => r.status === "failed").map((r) => !conv.messages.some((m) => m.role === "assistant" && m.runId === r.id) && (
              <div key={r.id} className="note note-danger"><Alert size={16} color="#b71c1c" /><span>That run failed: {r.error || "unknown error"}. Send your message again to retry.</span></div>
            ))}
            {conv && live.runId && (
              <LiveTurn live={live} conv={conv} me={me} onChanged={() => load(conv.id)} />
            )}
            {conv && busy && !live.runId && <div className="activity"><div className="activity-head static"><Spinner /> <span>Starting…</span></div></div>}
            <div ref={bottom} />
          </div>
        </div>

        <div className="composer-wrap">
          {error && <div className="note note-danger composer-error">{error}</div>}
          <form className="composer" onSubmit={(e) => { e.preventDefault(); send(); }}>
            <label htmlFor="composer" className="sr-only">Message</label>
            <textarea id="composer" rows={2} value={text} disabled={!skill}
                      placeholder={skill ? (conv ? "Reply, or ask a follow-up" : `Message ${skill.name}`) : "No tool available"}
                      onChange={(e) => setText(e.target.value)}
                      onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); if (!busy) send(); } }} />
            <div className="composer-row">
              {skill && <span className="chip chip-purple">{skill.name}</span>}
              <span className="muted small">{skill ? "Uses " + skill.connections.join(" · ") : ""}</span>
              <span className="grow" />
              <button className="btn btn-primary btn-icon" type="submit" aria-label="Send" disabled={busy || !text.trim() || !skill}>
                {busy ? <Spinner /> : <Send />}
              </button>
            </div>
          </form>
        </div>
      </main>

      <aside className="chat-ctx" aria-label="Run context">
        <h2 className="h3">Run context</h2>
        {skill && (
          <section className="ctx-sec">
            <h3 className="side-h">Tool</h3>
            <div className="strong">{skill.name}</div>
            <div className="muted small">{skill.description}</div>
            <div className="chips"><span className="muted small">Skills</span>{skill.skills.map((x) => <span key={x} className="chip chip-purple">{x}</span>)}</div>
            <div className="muted small">Model {skill.model.replace("claude-", "")} · effort {skill.effort}</div>
          </section>
        )}
        {skill && (
          <section className="ctx-sec">
            <h3 className="side-h">Connections</h3>
            {skill.connections.filter((c) => c !== "Kapture").map((c) => (
              <div key={c} className="ctx-conn"><span className="dot ok" aria-hidden="true" /><span>{c}{lastRun?.codeShas && c.startsWith("Code: ") && lastRun.codeShas[c.slice(6)] ? ` · ${lastRun.codeShas[c.slice(6)]}` : ""}</span></div>
            ))}
            <div className="ctx-conn"><span className={"dot " + (me.jira.connected ? "ok" : "warn")} aria-hidden="true" /><span>Jira writes: {me.jira.connected ? me.jira.displayName : <Link to="/connections">connect your account</Link>}</span></div>
            {skill.connections.includes("Kapture") && (
              <div className="ctx-conn"><span className={"dot " + (me.kapture.connected ? "ok" : "warn")} aria-hidden="true" /><span>Kapture: {me.kapture.connected ? me.kapture.displayName : <Link to="/connections">connect your login</Link>}</span></div>
            )}
          </section>
        )}
        <section className="ctx-sec">
          <h3 className="side-h">Guardrails</h3>
          <ul className="ctx-list">
            <li>Every Jira write waits for your approval</li>
            <li>Replicas are read-only, catalog servers only</li>
            <li>No shell except attachment download</li>
          </ul>
        </section>
        {files.length > 0 && conv && (
          <section className="ctx-sec">
            <h3 className="side-h">Files in this chat</h3>
            {files.map((f) => <FileCard key={f.name} cid={conv.id} name={f.name} size={f.size} compact />)}
          </section>
        )}
        {lastRun && lastRun.status !== "running" && lastRun.status !== "queued" && (
          <section className="ctx-sec">
            <h3 className="side-h">Last run</h3>
            <div className="tiles-2">
              <div className="tile-sm"><div className="muted small">Duration</div><div className="strong">{duration(lastRun.durationMs)}</div></div>
              <div className="tile-sm"><div className="muted small">Cost</div><div className="strong">{money(lastRun.costUsd)}</div></div>
            </div>
            <div className="muted small">{lastRun.toolCalls} tool calls{lastRun.guardBlocks ? ` · ${lastRun.guardBlocks} blocked by the guard` : ""}</div>
          </section>
        )}
      </aside>
    </div>
  );
}

function Steps({ steps, running }: { steps: RunEventT[]; running: boolean }) {
  return (
    <ol className="steps">
      {steps.map((s, i) => (
        <li key={i} className={s.kind === "blocked" ? "step blocked" : s.kind === "notice" ? "step notice" : "step"}>
          {s.kind === "blocked" ? `Blocked by the guard: ${s.tool?.replace(/^mcp__\w+?__/, "") || "a tool call"}` : s.text}
        </li>
      ))}
      {running && <li className="step muted">Working…</li>}
    </ol>
  );
}

function Activity({ steps, run, running }: { steps: RunEventT[]; run?: RunT; running: boolean }) {
  const [open, setOpen] = useState(running);
  useEffect(() => { if (running) setOpen(true); }, [running]);
  const shown = steps.filter((s) => s.kind === "step" || s.kind === "blocked" || s.kind === "notice");
  const blocked = shown.filter((s) => s.kind === "blocked").length;
  return (
    <div className="activity">
      <button className="activity-head" aria-expanded={open} onClick={() => setOpen(!open)}>
        {running ? <Spinner /> : run?.status === "failed" ? <Alert color="#b71c1c" /> : <Check color="#336918" />}
        <span className="strong">{running ? "Working" : `Worked for ${duration(run?.durationMs ?? 0)}`}</span>
        <span className="muted">{shown.length} steps{blocked ? ` · ${blocked} blocked` : ""}{run && !running ? ` · ${money(run.costUsd)}` : ""}</span>
        <span className="grow" />
        <span className="link-like">{open ? "Hide steps" : "Show steps"}</span>
        <Chevron open={open} />
      </button>
      {open && <Steps steps={shown} running={running} />}
    </div>
  );
}

function FileCard({ cid, name, size, compact }: { cid: string; name: string; size?: number; compact?: boolean }) {
  return (
    <div className={"file-card" + (compact ? " compact" : "")}>
      <span className="file-icon" aria-hidden="true"><FileText size={compact ? 14 : 18} /></span>
      <div className="grow min0">
        <div className="strong ellipsis">{name}</div>
        {!compact && size !== undefined && <div className="muted small">{(size / 1024).toFixed(1)} KB</div>}
      </div>
      <a className="btn btn-secondary btn-sm" href={`/api/conversations/${cid}/files/${encodeURIComponent(name)}`} target="_blank" rel="noreferrer">Open</a>
      <a className="btn btn-secondary btn-sm btn-icon" aria-label={`Download ${name}`} href={`/api/conversations/${cid}/files/${encodeURIComponent(name)}?download=true`}><Download size={14} /></a>
    </div>
  );
}

function ProposalCard({ p, me, onChanged }: { p: Proposal; me: Me; onChanged: () => void }) {
  const [editing, setEditing] = useState(false);
  const [body, setBody] = useState(p.body);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (p.status === "posted") {
    return (
      <div className="note note-success" role="status">
        <Check color="#336918" /><span className="strong">Posted on {p.target}{me.jira.displayName ? ` as ${me.jira.displayName}` : ""}</span>
        <span className="grow" />
        {p.result?.url && <a href={p.result.url} target="_blank" rel="noreferrer" className="success-link">View in Jira <External size={12} /></a>}
      </div>
    );
  }
  if (p.status === "discarded") return <div className="note note-grey" role="status">Draft for {p.target} discarded. Nothing was posted.</div>;
  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true); setError("");
    try { await fn(); onChanged(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  return (
    <section className="approval" aria-label={`Approval needed for ${p.target}`}>
      <div className="approval-head">
        <Shield color="#946500" />
        <span className="strong">Approval needed: post a comment on {p.target}</span>
        <span className="muted small">{me.jira.connected ? `as ${me.jira.displayName}, your Jira account` : "your Jira account is not connected"}</span>
      </div>
      <div className="approval-body">
        {editing ? (
          <>
            <label className="sr-only" htmlFor={`edit-${p.id}`}>Edit comment</label>
            <textarea id={`edit-${p.id}`} className="approval-edit" value={body} onChange={(e) => setBody(e.target.value)} rows={12} />
          </>
        ) : <pre className="approval-preview">{body}</pre>}
        <span className="muted small">Posts as a new comment on {p.target}, exactly as shown, under your account.</span>
        {!me.jira.connected && <div className="note note-warning">Connect your Jira account to approve. <Link to="/connections">Open Connections</Link></div>}
        {error && <div className="note note-danger">{error}</div>}
        <div className="approval-actions">
          <button className="btn btn-text" disabled={busy} onClick={() => act(() => api.post(`/api/proposals/${p.id}/discard`))}>Discard</button>
          <button className="btn btn-tertiary" disabled={busy} onClick={() => { setEditing(!editing); if (editing) setBody(p.body); }}>
            <Pencil size={14} /> {editing ? "Cancel edit" : "Edit"}
          </button>
          <button className="btn btn-primary" disabled={busy || !me.jira.connected || !body.trim()}
                  onClick={() => act(() => api.post(`/api/proposals/${p.id}/approve`, editing ? { body } : {}))}>
            {busy ? <Spinner /> : null} Approve and post
          </button>
        </div>
      </div>
    </section>
  );
}

function AssistantTurn({ me, conv, run, content, onChanged }: { me: Me; conv: Conversation; run?: RunT; content: string; onChanged: () => void }) {
  const files = useMemo(() => {
    const seen = new Map<string, RunEventT>();
    (run?.events ?? []).filter((e) => e.kind === "file").forEach((e) => seen.set(e.name ?? "", e));
    return [...seen.values()];
  }, [run]);
  const proposals = conv.proposals.filter((p) => p.runId === run?.id);
  return (
    <div className="turn">
      <span className="turn-mark" aria-hidden="true">{conv.skillId === "sonic" ? "CR" : "OC"}</span>
      <div className="turn-body">
        {run && <Activity steps={run.events} run={run} running={false} />}
        <Md text={content} />
        {files.map((f) => <FileCard key={f.name} cid={conv.id} name={f.name ?? ""} size={f.size} />)}
        {proposals.map((p) => <ProposalCard key={p.id} p={p} me={me} onChanged={onChanged} />)}
      </div>
    </div>
  );
}

function LiveTurn({ live, conv, me, onChanged }: { live: Live; conv: Conversation; me: Me; onChanged: () => void }) {
  const proposals = conv.proposals.filter((p) => p.runId === live.runId);
  return (
    <div className="turn">
      <span className="turn-mark" aria-hidden="true">{conv.skillId === "sonic" ? "CR" : "OC"}</span>
      <div className="turn-body">
        <Activity steps={live.steps} running />
        {live.texts.length > 0 && <Md text={live.texts[live.texts.length - 1]} />}
        {live.files.map((f) => <FileCard key={f.name} cid={conv.id} name={f.name ?? ""} size={f.size} />)}
        {proposals.map((p) => <ProposalCard key={p.id} p={p} me={me} onChanged={onChanged} />)}
      </div>
    </div>
  );
}
