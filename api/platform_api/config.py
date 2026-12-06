"""Settings from the environment (see ../../.env.example)."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]          # skills-platform/


def _bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, "1" if default else "0").strip().lower() in ("1", "true", "yes")


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    database_url: str
    secret_key: str                 # signs the session cookie
    enc_key: str                    # Fernet key that encrypts users' Jira tokens
    base_url: str                   # http://localhost:8000
    allowed_domain: str             # unicommerce.com
    admin_emails: frozenset[str]
    google_client_id: str
    google_client_secret: str
    dev_login: bool                 # localhost-only "continue as" login for testing without Google
    jira_site: str
    jira_cloud_id: str
    claude_bin: str
    model: str
    run_timeout_s: int
    workers: int
    python: str
    tools_dir: Path
    repos_file: Path
    web_dist: Path
    internal_url: str = "http://127.0.0.1:8000"
    env_subst: dict = field(default_factory=dict)

    @property
    def google_enabled(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)


@lru_cache
def get_settings() -> Settings:
    data_dir = Path(os.environ.get("DATA_DIR", str(Path.home() / "unitool-data"))).expanduser()
    secret = os.environ.get("SECRET_KEY", "")
    enc = os.environ.get("ENC_KEY", "")
    if not secret or not enc:
        raise RuntimeError("SECRET_KEY and ENC_KEY must be set (see .env.example)")
    subst = {
        "DATA_DIR": str(data_dir),
        # Skill playbooks bundled with Unitool (playbooks/); point elsewhere to use a live checkout instead.
        "PLAYBOOKS_DIR": str(Path(os.environ.get("PLAYBOOKS_DIR", str(ROOT / "playbooks"))).expanduser()),
    }
    return Settings(
        data_dir=data_dir,
        database_url=os.environ.get("DATABASE_URL", f"sqlite:///{data_dir / 'platform.db'}"),
        secret_key=secret,
        enc_key=enc,
        base_url=os.environ.get("BASE_URL", "http://localhost:8000").rstrip("/"),
        allowed_domain=os.environ.get("ALLOWED_DOMAIN", "unicommerce.com").lower(),
        admin_emails=frozenset(e.strip().lower() for e in os.environ.get("ADMIN_EMAILS", "").split(",") if e.strip()),
        google_client_id=os.environ.get("GOOGLE_CLIENT_ID", ""),
        google_client_secret=os.environ.get("GOOGLE_CLIENT_SECRET", ""),
        dev_login=_bool("DEV_LOGIN"),
        jira_site=os.environ.get("JIRA_SITE", "https://unicommerce.atlassian.net").rstrip("/"),
        jira_cloud_id=os.environ.get("JIRA_CLOUD_ID", "873296d7-1b1c-4a0f-8fa1-bdb2dffd4fab"),
        claude_bin=os.environ.get("CLAUDE_BIN", "claude"),
        model=os.environ.get("MODEL", "claude-opus-5-5"),
        run_timeout_s=int(os.environ.get("RUN_TIMEOUT_S", "2400")),
        workers=int(os.environ.get("WORKERS", "2")),
        python=os.environ.get("PLATFORM_PYTHON", sys.executable),
        tools_dir=Path(os.environ.get("TOOLS_DIR", os.environ.get("SKILLS_MANIFEST_DIR", str(ROOT / "tools")))),
        repos_file=Path(os.environ.get("REPOS_FILE", str(ROOT / "repos.yaml"))),
        web_dist=Path(os.environ.get("WEB_DIST", str(ROOT / "web" / "dist"))),
        env_subst=subst,
        internal_url=os.environ.get("INTERNAL_URL", f"http://127.0.0.1:{os.environ.get('PORT', '8000')}"),
    )


def subst(value: str, s: Settings) -> str:
    for k, v in s.env_subst.items():
        value = value.replace("${" + k + "}", v)
    return os.path.expanduser(value)
