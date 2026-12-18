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


ENVIRONMENTS = ("local", "test", "staging", "production")


class ConfigError(RuntimeError):
    """The service refuses to start with missing or unsafe settings."""


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    database_url: str
    secret_key: str                 # signs the session cookie
    enc_key: str                    # local key "k1" (and the key for values sealed before key ids existed)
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
    run_budget_max_usd: float           # the most one run may spend (also limited by what is left under the caps)
    retain_chats_days: int              # chats untouched this long lose their text (0: keep forever)
    retain_run_logs_days: int           # raw run logs (0: keep forever)
    retain_audit_days: int              # audit entries; never less than a year (0: keep forever)
    retention_schedule: bool            # run retention once a day from the API process
    workers: int
    python: str
    tools_dir: Path
    repos_file: Path
    web_dist: Path
    internal_url: str = "http://127.0.0.1:8000"
    env_subst: dict = field(default_factory=dict)
    env: str = "local"              # local | test | staging | production
    log_level: str = "INFO"
    log_format: str = "text"        # text | json
    redis_url: str = ""             # empty: in-process fallbacks (local pilot and tests only)
    session_hours: int = 12
    migrate_on_start: bool = True   # local and test; staging and production migrate as a deploy step
    workers_in_api: bool = True     # run turns inside the API process (local); separate worker processes when off
    worker_slots: int = 8           # concurrent turns per standalone worker process
    run_isolation: str = "none"     # none | config | container (see runner.isolation)
    connectors_source: str = "host" # host: ~/.claude.json (pilot); builtin: programs baked into the images
    runner_image: str = "unitool-runner:dev"
    inspect_node_image: str = "node:22.24.0-bookworm-slim"       # connector inspection: npm packages
    inspect_uv_image: str = "ghcr.io/astral-sh/uv:python3.12-bookworm-slim"   # and PyPI packages
    launcher: str = "docker"        # docker: this process runs docker itself (local); unix:///path: launcher service
    launcher_token: str = ""        # shared secret for the launcher service
    runner_network: str = "unitool-runs"
    runner_internal_url: str = ""   # how a run container reaches this API (default: internal_url)
    dev_login_private_networks: bool = False   # local Compose stack only: dev login from the Docker network
    enc_keys: dict = field(default_factory=dict)   # ENC_KEYS: local keyring {id: key}, newest first
    kms_key_id: str = ""            # AWS KMS key (ARN or alias) for stored credentials
    metrics_token: str = ""         # bearer token for GET /metrics (required to scrape outside local)
    db_pool_size: int = 20          # database connections kept per process
    db_max_overflow: int = 10       # extra connections allowed under bursts

    @property
    def google_enabled(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    @property
    def is_deployed(self) -> bool:
        """Staging and production: shared, internet-reachable environments with stricter rules."""
        return self.env in ("staging", "production")

    def validate(self) -> None:
        problems = []
        if self.env not in ENVIRONMENTS:
            problems.append(f"ENV must be one of {', '.join(ENVIRONMENTS)}")
        from cryptography.fernet import Fernet
        for kid, key in ([("ENC_KEY", self.enc_key)] if self.enc_key else []) + list(self.enc_keys.items()):
            try:
                Fernet(key.encode())
            except Exception:  # noqa: BLE001
                problems.append(f"{kid} is not a valid key (generate one with: python -c "
                                "'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')")
        if not self.enc_key and not self.enc_keys and not self.kms_key_id:
            problems.append("set KMS_KEY_ID (staging, production) or ENC_KEY (local) to encrypt stored credentials")
        if self.log_format not in ("text", "json"):
            problems.append("LOG_FORMAT must be text or json")
        if not 1 <= self.session_hours <= 24:
            problems.append("SESSION_HOURS must be between 1 and 24")
        if not 1 <= self.worker_slots <= 64:
            problems.append("WORKER_SLOTS must be between 1 and 64")
        if min(self.retain_chats_days, self.retain_run_logs_days, self.retain_audit_days) < 0:
            problems.append("RETAIN_*_DAYS must be 0 (keep forever) or a number of days")
        if self.run_isolation not in ("none", "config", "container"):
            problems.append("RUN_ISOLATION must be none, config or container")
        if self.connectors_source not in ("host", "builtin"):
            problems.append("CONNECTORS_SOURCE must be host or builtin")
        if self.launcher != "docker" and not self.launcher.startswith("unix://"):
            problems.append("LAUNCHER must be docker or unix:///path/to/launcher.sock")
        if self.launcher.startswith("unix://") and len(self.launcher_token) < 32:
            problems.append("LAUNCHER_TOKEN of at least 32 characters is required with a launcher service")
        if self.dev_login_private_networks and self.env != "local":
            problems.append("DEV_LOGIN_PRIVATE_NETWORKS is only for ENV=local")
        if self.is_deployed:
            if self.dev_login:
                problems.append("DEV_LOGIN must be off outside local and test")
            if not self.base_url.startswith("https://"):
                problems.append("BASE_URL must be https:// outside local and test")
            if len(self.secret_key) < 32:
                problems.append("SECRET_KEY must be at least 32 characters outside local and test")
            if self.database_url.startswith("sqlite"):
                problems.append("DATABASE_URL must point to Postgres outside local and test")
            if not self.redis_url:
                problems.append("REDIS_URL is required outside local and test")
            if not self.kms_key_id:
                problems.append("KMS_KEY_ID is required outside local and test (stored credentials use AWS KMS)")
            if self.run_isolation == "none":
                problems.append("RUN_ISOLATION must not be none outside local and test (runs would see the host's "
                                "Claude login and settings)")
            if not self.google_enabled:
                problems.append("GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are required outside local and test")
        if problems:
            raise ConfigError("Unsafe or missing settings:\n  - " + "\n  - ".join(problems))


@lru_cache
def get_settings() -> Settings:
    data_dir = Path(os.environ.get("DATA_DIR", str(Path.home() / "unitool-data"))).expanduser()
    secret = os.environ.get("SECRET_KEY", "")
    enc = os.environ.get("ENC_KEY", "")
    if not secret or not (enc or os.environ.get("ENC_KEYS") or os.environ.get("KMS_KEY_ID")):
        raise ConfigError("SECRET_KEY and ENC_KEY (or KMS_KEY_ID) must be set (see .env.example)")
    from platform_api.security import VaultError, parse_keyring
    try:
        keyring = parse_keyring(os.environ.get("ENC_KEYS", ""))
    except VaultError as exc:
        raise ConfigError(str(exc)) from exc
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
        # SUPER_ADMIN_EMAILS (ADMIN_EMAILS is the pilot's older name for it): always super admins, cannot be
        # demoted in the app, so there is always a way back in.
        admin_emails=frozenset(e.strip().lower() for e in (os.environ.get("SUPER_ADMIN_EMAILS")
                                                            or os.environ.get("ADMIN_EMAILS", "")).split(",") if e.strip()),
        google_client_id=os.environ.get("GOOGLE_CLIENT_ID", ""),
        google_client_secret=os.environ.get("GOOGLE_CLIENT_SECRET", ""),
        dev_login=_bool("DEV_LOGIN"),
        jira_site=os.environ.get("JIRA_SITE", "https://unicommerce.atlassian.net").rstrip("/"),
        jira_cloud_id=os.environ.get("JIRA_CLOUD_ID", "873296d7-1b1c-4a0f-8fa1-bdb2dffd4fab"),
        claude_bin=os.environ.get("CLAUDE_BIN", "claude"),
        model=os.environ.get("MODEL", "claude-opus-5-5"),
        run_timeout_s=int(os.environ.get("RUN_TIMEOUT_S", "2400")),
        run_budget_max_usd=float(os.environ.get("RUN_BUDGET_MAX_USD", "3")),
        retain_chats_days=int(os.environ.get("RETAIN_CHATS_DAYS", "180")),
        retain_run_logs_days=int(os.environ.get("RETAIN_RUN_LOGS_DAYS", "30")),
        retain_audit_days=int(os.environ.get("RETAIN_AUDIT_DAYS", "730")),
        retention_schedule=os.environ.get("RETENTION_SCHEDULE", "1") == "1",
        workers=int(os.environ.get("WORKERS", "2")),
        python=os.environ.get("PLATFORM_PYTHON", sys.executable),
        tools_dir=Path(os.environ.get("TOOLS_DIR", os.environ.get("SKILLS_MANIFEST_DIR", str(ROOT / "tools")))),
        repos_file=Path(os.environ.get("REPOS_FILE", str(ROOT / "repos.yaml"))),
        web_dist=Path(os.environ.get("WEB_DIST", str(ROOT / "web" / "dist"))),
        env_subst=subst,
        internal_url=os.environ.get("INTERNAL_URL", f"http://127.0.0.1:{os.environ.get('PORT', '8000')}"),
        env=os.environ.get("ENV", "local").strip().lower(),
        log_level=os.environ.get("LOG_LEVEL", "INFO").strip().upper(),
        log_format=os.environ.get("LOG_FORMAT", "json" if os.environ.get("ENV", "local") in ("staging", "production")
                                  else "text").strip().lower(),
        redis_url=os.environ.get("REDIS_URL", "").strip(),
        session_hours=int(os.environ.get("SESSION_HOURS", "12")),
        migrate_on_start=_bool("MIGRATE_ON_START", os.environ.get("ENV", "local") not in ("staging", "production")),
        workers_in_api=_bool("WORKERS_IN_API", os.environ.get("ENV", "local") not in ("staging", "production")),
        worker_slots=int(os.environ.get("WORKER_SLOTS", "8")),
        run_isolation=os.environ.get("RUN_ISOLATION", "config" if os.environ.get("ENV", "local") in ("staging", "production")
                                     else "none").strip().lower(),
        connectors_source=os.environ.get("CONNECTORS_SOURCE", "builtin" if os.environ.get("ENV", "local") in
                                         ("staging", "production") else "host").strip().lower(),
        runner_image=os.environ.get("RUNNER_IMAGE", "unitool-runner:dev"),
        inspect_node_image=os.environ.get("INSPECT_NODE_IMAGE", "node:22.24.0-bookworm-slim"),
        inspect_uv_image=os.environ.get("INSPECT_UV_IMAGE", "ghcr.io/astral-sh/uv:python3.12-bookworm-slim"),
        launcher=os.environ.get("LAUNCHER", "docker").strip(),
        launcher_token=os.environ.get("LAUNCHER_TOKEN", ""),
        runner_network=os.environ.get("RUNNER_NETWORK", "unitool-runs"),
        runner_internal_url=os.environ.get("RUNNER_INTERNAL_URL", "").rstrip("/"),
        dev_login_private_networks=_bool("DEV_LOGIN_PRIVATE_NETWORKS"),
        enc_keys=keyring,
        kms_key_id=os.environ.get("KMS_KEY_ID", "").strip(),
        metrics_token=os.environ.get("METRICS_TOKEN", ""),
        db_pool_size=int(os.environ.get("DB_POOL_SIZE", "20")),
        db_max_overflow=int(os.environ.get("DB_MAX_OVERFLOW", "10")),
    )


def subst(value: str, s: Settings) -> str:
    for k, v in s.env_subst.items():
        value = value.replace("${" + k + "}", v)
    return os.path.expanduser(value)
