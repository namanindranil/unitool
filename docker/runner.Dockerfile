# syntax=docker/dockerfile:1.7
# Run container: one per turn. Only Claude Code, Node, the approved connectors, and the three small Python
# programs a run calls (guard hook, platform MCP tools, Atlassian reads). No web code, no database drivers,
# no credentials baked in: each run gets only its own credentials, from the launcher.
# Build from the repository root: docker build -f docker/runner.Dockerfile -t unitool-runner .
ARG PYTHON_IMAGE=python:3.12.16-slim-bookworm
ARG NODE_IMAGE=node:22.24.0-bookworm-slim

FROM ${NODE_IMAGE} AS node-tools
WORKDIR /opt/node-tools
COPY docker/node-tools/package.json docker/node-tools/package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund

FROM ${PYTHON_IMAGE} AS runner
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY --from=node-tools /usr/local/bin/node /usr/local/bin/node
COPY --from=node-tools /opt/node-tools /opt/node-tools
ENV PATH=/opt/node-tools/node_modules/.bin:$PATH
COPY api/requirements-runner.txt /tmp/requirements-runner.txt
RUN pip install --require-hashes -r /tmp/requirements-runner.txt && rm /tmp/requirements-runner.txt
COPY api/platform_api/guard.py api/platform_api/proposals_mcp.py api/platform_api/convert.py \
     api/platform_api/atlassian_mcp.py /opt/unitool/
RUN useradd --uid 10002 --user-group --create-home --shell /usr/sbin/nologin runner \
 && mkdir -p /work /run-config && chown runner:runner /work
USER runner
WORKDIR /work
ENV HOME=/home/runner CLAUDE_CONFIG_DIR=/work/.claude DISABLE_AUTOUPDATER=1 DISABLE_TELEMETRY=1
ENTRYPOINT ["claude"]
