# The runner image with the fake claude CLI from the test suite, for end-to-end container tests:
#   docker build -f api/tests/docker/runner-test.Dockerfile -t unitool-runner:test .
ARG RUNNER_IMAGE=unitool-runner:dev
FROM ${RUNNER_IMAGE}
USER root
COPY api/tests/fake_claude.py /opt/node-tools/node_modules/.bin/claude
RUN chmod 0755 /opt/node-tools/node_modules/.bin/claude
USER runner
