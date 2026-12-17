# syntax=docker/dockerfile:1.7
# Unitool API and worker image. One image, two commands:
#   API:    (default) uvicorn on :8000
#   Worker: python -m platform_api.worker_main
# Build from the repository root: docker build -f docker/app.Dockerfile -t unitool-app .
ARG PYTHON_IMAGE=python:3.12.16-slim-bookworm
ARG NODE_IMAGE=node:22.24.0-bookworm-slim

FROM ${NODE_IMAGE} AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM ${NODE_IMAGE} AS node-tools
WORKDIR /opt/node-tools
COPY docker/node-tools/package.json docker/node-tools/package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund

FROM ${PYTHON_IMAGE} AS app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update \
 && apt-get install -y --no-install-recommends git openssh-client ca-certificates \
 && rm -rf /var/lib/apt/lists/*
# Node runtime plus Claude Code and the connectors (config-isolated runs and Kapture login checks need them here).
COPY --from=node-tools /usr/local/bin/node /usr/local/bin/node
COPY --from=node-tools /opt/node-tools /opt/node-tools
ENV PATH=/opt/node-tools/node_modules/.bin:$PATH
WORKDIR /app/api
COPY api/requirements.txt ./
RUN pip install --require-hashes -r requirements.txt
COPY api/platform_api ./platform_api
COPY api/migrations ./migrations
COPY api/alembic.ini api/pyproject.toml ./
COPY api/scripts ./scripts
COPY tools /app/tools
COPY playbooks /app/playbooks
COPY repos.yaml /app/repos.yaml
COPY --from=web /web/dist /app/web/dist
RUN useradd --uid 10001 --user-group --create-home --shell /usr/sbin/nologin unitool \
 && mkdir -p /data && chown unitool:unitool /data
USER unitool
ENV DATA_DIR=/data TOOLS_DIR=/app/tools PLAYBOOKS_DIR=/app/playbooks REPOS_FILE=/app/repos.yaml \
    WEB_DIST=/app/web/dist PLATFORM_PYTHON=/usr/local/bin/python CLAUDE_BIN=claude \
    WEB_CONCURRENCY=4 DB_POOL_SIZE=10 DB_MAX_OVERFLOW=5
# WEB_CONCURRENCY API processes per container (uvicorn reads it), each with up to DB_POOL_SIZE + DB_MAX_OVERFLOW
# database connections: 60 per API container with these defaults. Keep the sum over all containers and workers below
# Postgres max_connections, or put RDS Proxy in front.
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"]
# Behind the load balancer set FORWARDED_ALLOW_IPS to its address range so client addresses (rate limits, audit)
# come from X-Forwarded-For; uvicorn reads it from the environment. Default trusts only localhost.
CMD ["uvicorn", "platform_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--proxy-headers"]
