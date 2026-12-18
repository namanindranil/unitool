# Unitool runbooks

What to do when something goes wrong in staging or production. Each runbook starts with how you notice it, then the
checks, then the fix. Every log line carries a request ID (`X-Request-ID` on responses, `run-<id>` for turns), so
search the logs for the ID a user quotes first.

Useful signals (from `GET /metrics` with the `METRICS_TOKEN` bearer token):

| Metric | Meaning |
|---|---|
| `unitool_runs{state="queued"}` | Turns waiting for a worker slot |
| `unitool_runs{state="running"}` | Turns being run now |
| `unitool_queue_oldest_seconds` | Age of the oldest waiting turn |
| `unitool_runs_finished_15m{tool,status}` | Turns finished in the last 15 minutes, by tool and outcome |
| `unitool_cost_usd_15m{tool}` | Estimated spend in the last 15 minutes |
| `unitool_http_requests_total{route,status}` | Requests by route template and status |
| `unitool_database_up` | 1 if the API can reach Postgres |

---

## 1. Turns are queueing (users wait before anything happens)

**Notice:** `unitool_queue_oldest_seconds` above 120, or users report "nothing happens after I send".

1. Are workers running? `docker ps` on each worker host; worker logs show `worker pool started` and, per turn,
   `run container started` in the launcher log.
2. Are slots full? Compare `unitool_runs{state="running"}` with the total slots (worker processes x `WORKER_SLOTS`).
3. Is one user holding slots? Each user can run two turns at once; check the admin usage page for a user with many
   queued turns.
4. Is the launcher refusing runs? Launcher logs show `refused a run: …` with the reason.

**Fix:** start more worker processes or hosts (same image, `python -m platform_api.worker_main`), or raise
`WORKER_SLOTS` if the hosts have memory to spare (about 300–600 MB per running turn). If the launcher refuses
runs, fix the cause it logs (usually a wrong `RUNNER_IMAGE` or `LAUNCHER_ALLOWED_ROOTS`).

## 2. A worker host was lost

**Notice:** turns fail with "The worker running this turn stopped" about two minutes after the host went away.

Nothing to do for the turns themselves: other workers' reapers fail them after 2 minutes without a heartbeat, and
queued turns are picked up by the remaining workers. Replace the host, then check `unitool_runs` returns to normal.
Users re-send their message.

## 3. Database failover or outage

**Notice:** `unitool_database_up` 0, `/readyz` returns 503, the load balancer takes API containers out of service.

1. RDS Multi-AZ fails over by itself in one to two minutes; connections are re-established (`pool_pre_ping`).
2. Turns that were running keep going, but their events cannot be written; the worker records the failure when the
   database returns. Users re-send.
3. If the database does not come back: restore from the latest automated backup (point in time) into a new instance,
   point `DATABASE_URL` at it, run `alembic upgrade head`, restart API and workers.

## 4. A Claude key is revoked, exhausted or rate-limited

**Notice:** turns fail with authentication or rate-limit errors from Claude; `unitool_runs_finished_15m{status="failed"}`
rises for one tool or all tools.

1. Authentication errors: the key or token was revoked or expired. For an org-key tool, an admin of the team that
   owns it sets a new key on its Tools page (it is checked with Anthropic before it is saved; no restart needed).
   For a user-login tool, the person sees "Claude rejected your login" and connects again with a fresh
   `claude setup-token` token on the Connections page.
2. Rate limits: the Console workspace hit its tokens-per-minute limit, or its spend limit. Check the Anthropic
   Console; raise the limit or the usage tier, or spread heavy tools across team workspaces.

## 5. Google sign-in is down

**Notice:** sign-in fails for everyone; Google's status page shows an incident.

Signed-in users keep working until their session ends (`SESSION_HOURS`). For admin work that cannot wait, use the
break-glass account:

1. Open `<BASE_URL>/break-glass` (not linked anywhere). Sign in with the username, the password from the team
   password vault, and a code from the authenticator app. The session lasts one hour.
2. Every super admin sees a banner, and the log has a WARNING from `platform.security`. Say in the incident channel
   that it was you.
3. Afterwards rotate the password: `cd api && .venv/bin/python -m platform_api.break_glass reset-password --username
   <name>`, and store the new one in the vault.

Five wrong attempts lock the account for 15 minutes (`... break_glass unlock --username <name>` on the server lifts it).
Do not turn on `DEV_LOGIN`: settings refuse it outside local.

## 6. A credential may have leaked

**Notice:** a key, token or password shows up in a log, a chat, a ticket or a repository.

1. Revoke it at the source first (Anthropic Console, Atlassian, Kapture, AWS).
2. Platform secrets (`SECRET_KEY`, `LAUNCHER_TOKEN`, `METRICS_TOKEN`): replace in Secrets Manager and restart.
   Replacing `SECRET_KEY` signs everyone out.
3. Stored-credential keys: create a new KMS key (or add a new local key first in `ENC_KEYS`), restart, then run
   `python -m platform_api.rotate_keys` and confirm it reports nothing left to re-seal.
4. A user's own Jira or Kapture credential: ask them to revoke it and reconnect on the Connections page.
5. Record what happened in the incident log; the audit log shows who used what and when.

## 7. A connector misbehaves

**Notice:** one tool's turns fail or return wrong data; the step list in the chat shows the connector failing.

1. Check the connector's own service (Unitrail, Kapture, Jira, or the vendor of a remote connector) is up.
2. To stop a connector at once, a super admin retires it on Admin → Connectors. Every tool stops using it from the
   next message, with no deploy; tools keep working without it.
3. To stop one of its tools only, untick that tool in the connector's review and save. Runs leave it out from the
   next message, even in tool versions published while it was allowed.
4. If a requested connector's new version is at fault, its owners request the previous version again under a new
   id; tool admins switch to it in their draft and publish. If a platform connector (Kapture, Unitrail) is at fault,
   roll back `docker/node-tools/package.json`, rebuild the images and redeploy.
5. If a tool version is at fault rather than a connector, its admins make the previous version live again from the
   tool's Versions list.

## 8. The launcher is down

**Notice:** every turn fails at start; worker logs show it cannot reach `/run/unitool/launcher.sock`.

1. `docker ps` for the launcher container; restart it. It needs the Docker socket and the shared data folder.
2. If the socket exists but workers are refused with 401, `LAUNCHER_TOKEN` differs between workers and launcher.
3. Leftover run containers from a crash: `docker ps --filter label=unitool.run` and remove them.

## 9. Deploying and rolling back

1. CI must be green on `main`. Build and push the three images with the commit as the tag.
2. Run `alembic upgrade head` with the new app image (migrations are always backward compatible with the previous
   release).
3. Roll the API containers one at a time (the load balancer drains each), then the workers (SIGTERM lets running
   turns finish for `WORKER_GRACE_S`).
4. Roll back by redeploying the previous image tags. Do not downgrade the database unless a release note says so.

## 10. Unitool on the Mac is not answering

**Notice:** http://localhost:8000 does not load.

1. `scripts/service.sh status`. If it is not installed, install it: `scripts/service.sh install`.
2. If it is running but not listening, read `scripts/service.sh logs` (the log is `~/Library/Logs/unitool/unitool.log`;
   it rolls over at 50 MB on start). Common causes: `.env` missing a value, a migration that failed, the port taken
   by a second copy (stop it: only the service should run).
3. `scripts/service.sh restart`. launchd also restarts it within 10 seconds if it stops.

## 11. Retention removed something it should not have

Retention only removes chat text after `RETAIN_CHATS_DAYS` without activity, run logs after `RETAIN_RUN_LOGS_DAYS`
and audit entries after `RETAIN_AUDIT_DAYS` (never under a year). Each run is in the audit log as `retention_run`
with its counts. Restore from the backup taken before that run; to stop it, set `RETENTION_SCHEDULE=0` and restart.

