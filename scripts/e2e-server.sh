#!/usr/bin/env bash
# A throwaway Unitool for the end-to-end tests: temporary data folder and home folder, a fresh database, the fake
# Claude, dev sign-in, and test keys on the tools that need one. Never touches the real data or ~/.claude.json.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${E2E_PORT:-8020}"
# Runs live under one folder; each start clears earlier runs (Playwright may stop the server before it can clean up).
PARENT="${TMPDIR:-/tmp}/unitool-e2e"
rm -rf "$PARENT"
mkdir -p "$PARENT"
TMP="$(mktemp -d "$PARENT/run.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/home" "$TMP/data"
echo '{"mcpServers": {}}' >"$TMP/home/.claude.json"
PY="$ROOT/api/.venv/bin/python"
export HOME="$TMP/home" DATA_DIR="$TMP/data" ENV=test DEV_LOGIN=1 RETENTION_SCHEDULE=0 WORKERS=2
export SECRET_KEY="e2e-$(openssl rand -hex 24)" ENC_KEY="$("$PY" -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
export ADMIN_EMAILS="e2e-admin@unicommerce.com" CLAUDE_BIN="$ROOT/api/tests/fake_claude.py"
export WEB_DIST="$TMP/dist" REPOS_FILE="$TMP/repos.yaml" SSL_CERT_FILE="$("$PY" -m certifi)"
echo "{}" >"$REPOS_FILE"
(cd "$ROOT/web" && npx vite build --outDir "$WEB_DIST" --emptyOutDir --logLevel error)
cd "$ROOT/api"
"$PY" - <<'PYEOF'
from platform_api.config import get_settings
from platform_api.db import SessionLocal, ToolRow, init_db
from platform_api.security import Vault
from platform_api.services import tool_import
s = get_settings()
init_db(s.database_url, migrate=True)
vault = Vault.from_settings(s)
with SessionLocal() as db:
    tool_import.prepare(db, s)
    for row in db.query(ToolRow):
        row.claude_key_enc, row.claude_key_last4 = vault.seal("sk-ant-api03-e2e-test-only-" + "x" * 24), "TEST"
    db.commit()
PYEOF
"$PY" -m uvicorn platform_api.main:app --host 127.0.0.1 --port "$PORT" --no-access-log &
SERVER=$!
trap 'kill "$SERVER" 2>/dev/null; wait "$SERVER" 2>/dev/null; rm -rf "$TMP"' EXIT INT TERM
wait "$SERVER"
