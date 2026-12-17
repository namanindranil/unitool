#!/usr/bin/env bash
# Start Unitool on this machine: http://localhost:8000
set -euo pipefail
cd "$(dirname "$0")"
[[ -f .env ]] || { echo "Create .env from .env.example first"; exit 1; }
set -a; source .env; set +a
export DATA_DIR="${DATA_DIR:-$HOME/unitool-data}"
export DATA_DIR="${DATA_DIR/#\~/$HOME}"
[[ -n "${PLAYBOOKS_DIR:-}" ]] && export PLAYBOOKS_DIR="${PLAYBOOKS_DIR/#\~/$HOME}"
VENV=api/.venv
[[ -x $VENV/bin/python ]] || { python3 -m venv $VENV && $VENV/bin/pip install -q -r api/requirements.txt; }
export PLATFORM_PYTHON="$PWD/$VENV/bin/python"
# python.org builds of Python on macOS ship without root certificates.
export SSL_CERT_FILE="${SSL_CERT_FILE:-$($VENV/bin/python -m certifi)}"
if [[ ! -f web/dist/index.html ]]; then (cd web && npm install --no-audit --no-fund && npm run build); fi
cd api
exec caffeinate -i "$PLATFORM_PYTHON" -m uvicorn platform_api.main:app --host 127.0.0.1 --port "${PORT:-8000}" --no-access-log
