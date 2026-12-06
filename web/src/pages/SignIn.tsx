import { useEffect, useState } from "react";
import { api } from "../api";
import { Info } from "../components/Icons";
import { UnitoolLogo } from "../components/UnitoolLogo";

type AuthConfig = { google: boolean; devLogin: boolean; domain: string };

export function SignIn() {
  const [cfg, setCfg] = useState<AuthConfig | null>(null);
  const [email, setEmail] = useState("");
  const [error, setError] = useState("");
  useEffect(() => { api.get<AuthConfig>("/auth/config").then(setCfg); }, []);
  const err = new URLSearchParams(location.search).get("error");

  return (
    <div className="center-page signin-page">
      <main className="signin-card">
        <div className="signin-brand">
          <UnitoolLogo height={44} />
          <div className="muted small">Unicommerce internal</div>
        </div>
        <div>
          <h1 className="h1">Sign in</h1>
          <p className="lead">Chat with the skills your team uses for CRs and on-call. You see only the skills your admin has given you.</p>
        </div>
        {cfg?.google && (
          <a className="btn-google" href="/auth/login">
            <svg width="20" height="20" viewBox="0 0 48 48" role="img" aria-label="Google">
              <path fill="#4285F4" d="M45.1 24.5c0-1.6-.1-3.1-.4-4.5H24v8.5h11.8c-.5 2.8-2.1 5.1-4.4 6.7v5.5h7.1c4.2-3.8 6.6-9.5 6.6-16.2z" />
              <path fill="#34A853" d="M24 46c5.9 0 10.9-2 14.5-5.3l-7.1-5.5c-2 1.3-4.5 2.1-7.4 2.1-5.7 0-10.5-3.8-12.2-9H4.5v5.7C8.1 41.1 15.5 46 24 46z" />
              <path fill="#FBBC05" d="M11.8 28.3c-.4-1.3-.7-2.7-.7-4.3s.3-3 .7-4.3V14H4.5C3 17 2.2 20.4 2.2 24s.8 7 2.3 10l7.3-5.7z" />
              <path fill="#EA4335" d="M24 10.7c3.2 0 6.1 1.1 8.4 3.3l6.3-6.3C34.9 4.2 29.9 2 24 2 15.5 2 8.1 6.9 4.5 14l7.3 5.7c1.7-5.2 6.5-9 12.2-9z" />
            </svg>
            Continue with Google
          </a>
        )}
        {cfg && !cfg.google && !cfg.devLogin && <div className="note note-warning">Google sign-in is not configured yet. Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET.</div>}
        {cfg?.devLogin && (
          <form className="stack-8" onSubmit={async (e) => {
            e.preventDefault(); setError("");
            try { await api.post("/auth/dev-login", { email }); location.href = "/"; }
            catch (x) { setError((x as Error).message); }
          }}>
            <label className="field-label" htmlFor="dev-email">Local test sign-in (this machine only)</label>
            <div className="row-8">
              <input id="dev-email" className="input grow" type="email" required placeholder={`name@${cfg.domain}`} value={email} onChange={(e) => setEmail(e.target.value)} />
              <button className="btn btn-secondary" type="submit">Continue</button>
            </div>
          </form>
        )}
        {(error || err) && <div className="note note-danger">{error || err}</div>}
        <div className="note note-info"><Info size={16} color="#1f87c2" /><span>Only @{cfg?.domain ?? "unicommerce.com"} accounts can sign in. New users get no skills until an admin assigns a role.</span></div>
      </main>
    </div>
  );
}
