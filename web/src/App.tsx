import { useCallback, useEffect, useState } from "react";
import { api, ApiError, ConversationSummary, Me, Skill } from "./api";
import { Header, InfoBar, Rail } from "./components/TopBar";
import { usePath } from "./router";
import { BreakGlass, SignIn } from "./pages/SignIn";
import { Chat } from "./pages/Chat";
import { Connections } from "./pages/Connections";
import { Admin } from "./pages/Admin";
import { KnowledgeGraph } from "./pages/KnowledgeGraph";

export function App() {
  const path = usePath();
  const [me, setMe] = useState<Me | null | undefined>(undefined);
  const [skills, setSkills] = useState<Skill[]>([]);
  const [convs, setConvs] = useState<ConversationSummary[]>([]);

  const loadMe = useCallback(async () => {
    try {
      const m = await api.get<Me>("/api/me");
      setMe(m);
      setSkills(await api.get<Skill[]>("/api/skills"));
      setConvs(await api.get<ConversationSummary[]>("/api/conversations"));
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setMe(null);
      else throw e;
    }
  }, []);
  const reloadConvs = useCallback(async () => setConvs(await api.get<ConversationSummary[]>("/api/conversations")), []);

  useEffect(() => { loadMe(); }, [loadMe]);

  if (path.startsWith("/break-glass") && !me) return <BreakGlass />;
  if (me === undefined) return <div className="center-page"><span className="muted">Loading…</span></div>;
  if (me === null) return <SignIn />;

  if (path.startsWith("/admin/knowledge/graph") && me.isAdmin) return <KnowledgeGraph />;

  let page;
  if (path.startsWith("/connections")) page = <Connections me={me} onChange={loadMe} />;
  else if (path.startsWith("/admin") && (me.isAdmin || me.isTeamAdmin)) page = <Admin path={path} skills={skills} me={me} />;
  else page = <Chat me={me} skills={skills} convs={convs} path={path} reloadConvs={reloadConvs} reloadSkills={loadMe} />;

  return (
    <div className="app">
      <InfoBar />
      <Header me={me} />
      <div className="app-main">
        <Rail me={me} path={path} />
        <div className="app-body">{page}</div>
      </div>
    </div>
  );
}
