# syntax=docker/dockerfile:1.7
# Launcher service: the only container with the Docker socket. Docker CLI plus a small Python service that checks
# each run request against a fixed policy before starting the run container.
# Build from the repository root: docker build -f docker/launcher.Dockerfile -t unitool-launcher .
ARG DOCKER_CLI_IMAGE=docker:29.10.2-cli
FROM ${DOCKER_CLI_IMAGE}
RUN apk add --no-cache python3
COPY api/requirements-launcher.txt /tmp/requirements-launcher.txt
RUN python3 -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir --require-hashes -r /tmp/requirements-launcher.txt \
 && rm /tmp/requirements-launcher.txt
COPY api/platform_api/__init__.py api/platform_api/launcher.py api/platform_api/launcher_service.py \
     api/platform_api/observability.py /opt/launcher/platform_api/
ENV PATH=/opt/venv/bin:$PATH PYTHONPATH=/opt/launcher PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "-m", "platform_api.launcher_service"]
