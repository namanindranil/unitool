# Unitool

Unitool is an internal Unicommerce web app for running Uniware tools from a chat. People sign in with Google, chat the way they would in claude.ai, and see only the tools their role allows.

A **tool** is one or more **skills** (playbooks) plus the **MCP servers** and connections they need. Three tools ship today:

| Tool | Skills | What it does | Connections |
|---|---|---|---|
| **CR solutioning** | sonic | Classifies a Jira Client Request, asks for what is missing, and solutions it into a doc and a status comment | Jira, MySQL replicas, Uniware code |
| **On-call debug** | debug-oncall, production-server-debug | Debugs a production issue from a Kapture ticket and drafts the reply or a Jira bug | Kapture, Unitrail logs, MySQL replicas, Uniware code |
| **Info Lookup** (QnA), open to everyone | qna | Answers questions about Uniware features, processes, APIs, past tickets and decisions, with sources; read only | Knowledge base (incl. the Support Portal and API docs), Confluence, Jira |

**Recommended models**, which admins can change under **Admin → Tools**:

| Tool | Recommended | Why |
|---|---|---|
| Info Lookup | Haiku 5.5 ($0.10 / $0.50 per M tokens) | Retrieval and summarising; the cheapest model answers well, at about 1/20 of Sonnet's price |
| CR solutioning | Sonnet 5.5 ($2 / $10) | Code tracing, data checks and judgment across several sources. Opus 5.5 for the hardest CRs |
| On-call debug | Sonnet 5.5 ($2 / $10) | Multi-source debugging: logs, replicas, code and tickets |

Each chat turn runs headless [Claude Code](https://docs.claude.com/en/docs/claude-code) with the tool's skills as its playbook. The safety rules and access checks are enforced by the platform, not left to the model.

---

## Contents

- [Features](#features)
- [How it works](#how-it-works)
- [Safety model](#safety-model)
- [Knowledge base](#knowledge-base)
- [Quick start (local pilot)](#quick-start-local-pilot)
- [Configuration](#configuration)
- [Adding a tool from the repository](#adding-a-tool-from-the-repository)
- [Project layout](#project-layout)
- [Building a tool](#building-a-tool)
- [Connectors](#connectors)
- [Teams and roles](#teams-and-roles)
- [Retention](#retention)
- [Claude access, caps and sharing](#claude-access-caps-and-sharing)
- [Tests](#tests)
- [Going to production](#going-to-production)
- [Known limits](#known-limits)

## Features

**Sign-in and access**
- Google sign-in, limited to one Workspace domain (`@unicommerce.com`). The people listed in `ADMIN_EMAILS` are admins, and admins can make others admins.
- Role-based access: each role has a set of tools, and admins can give one person an extra tool. Users can request a locked tool, and admins grant or decline it.

**Chat**
- One tool per chat. Follow-up messages continue the same Claude session.
- A live activity panel shows each step: Jira reads, code reads, replica queries, logs, knowledge base lookups.
- Documents the tool writes appear as download cards, and every proposed Jira comment appears as an Approve card.

**Access to company systems**
- **Shared reads:** Jira, Confluence, replicas, logs, tickets, and platform-managed code clones. Users need no GitHub access.
- **Writes go out under the user's own account:** a tool can only propose a Jira comment. Unitool posts it with the user's Jira API token, classic or scoped, stored encrypted, after they click Approve.
- **Kapture under the user's own login:** each user connects Kapture with their username and password. Unitool checks the login against Kapture, stores it encrypted, and starts the Kapture MCP server with it only for that user's runs. The host machine's Kapture credentials are never used.

**Knowledge base**
- A knowledge graph shared across all chats. Runs look things up before exploring, and save facts they've verified under strict rules. See [Knowledge base](#knowledge-base).

**Admin**
- **Users and access:** a role-by-tool grid and pending access requests.
- **Tools:** each tool's Claude model (with prices and a recommended tag), Claude access, caps, who can use it and sharing, with a history of who changed what and when.
- **Usage and cost:** per person, per tool and per day, including tokens, cost, the tools each person used and approved writes.
- **Knowledge:** an interactive graph with Obsidian, GraphML and JSON export. **Open full view** opens `/admin/knowledge/graph` in a new tab: a full-screen canvas graph with zoom buttons (`+`, `-`, `0` to fit), node names that appear as you zoom in, a search box over titles and note contents (`/` to focus), a read-only note panel with **Export this note** (markdown), and type filters (Support articles and API docs are off by default). The selected note is kept in the URL (`?node=<id>`), so a view can be bookmarked or shared with another admin.
- **Audit log:** every run, draft, post, guard block and access change.

**Uniware look:** the black information bar, white header, left icon rail, black primary buttons and blue accents. The logo is the real Uniware "uni" followed by TOOL, with eyes for the O's.

## How it works

```
browser (React) ──POST message──> FastAPI ──queue──> worker thread
     ▲                               │                 │ 1. refresh shared code clones (repos.yaml)
     └────── SSE live events ────────┘                 │ 2. "Known context" from the knowledge base
                                                       │ 3. claude -p --resume <session> --output-format stream-json
                                                       │      system prompt = platform contract + the tool's skills
                                                       │      --permission-mode dontAsk + allow-list from tools/<id>.yaml
                                                       │      MCP: Atlassian (read), mysql-agent, unitrail, kapture,
                                                       │           platform (propose_jira_comment, kb_search/kb_get/kb_propose)
                                                       │ 4. events, drafts, files, usage → SQLite → UI
                                                       └ approved drafts are posted to Jira with the user's own token
```

- **Platform contract** (`api/platform_api/runner.py`): tells the tool how to behave in chat.
  - Ask questions in the reply.
  - Never write to Jira directly, only propose.
  - Put documents in `./out`.
  - Keep reads small.
  - Use the knowledge base.
- **Cost controls:**
  - Each tool sets its model and effort (Sonnet 5.5 at medium by default).
  - Jira issues are fetched with only the fields needed.
  - Server names come from the run context instead of the full catalog.
  - Subagents are blocked.
  - Tool output is capped at 25k tokens.
  - Each turn is charged only its own share of a resumed session.

## Safety model

| Layer | What it enforces |
|---|---|
| `--permission-mode dontAsk` + allow-list | A tool can only call the MCP tools listed in its manifest; everything else is refused |
| File writes | Only inside the chat's `./out` folder |
| Jira | No direct writes (comment, edit, transition, create are disallowed). Comments are drafts the user approves; they post under the user's account |
| Guard hook (`api/platform_api/guard.py`) | Bash only for the Jira attachment download and the converter. MySQL: one read-only statement per call (`SELECT`/`WITH`/`EXPLAIN`/`SHOW`/`DESCRIBE`), connections by catalog `serverName` only, never `readOnly:false`, custom hosts or SSH settings |
| Access | Every API call checks the user's role and tools; chats and files are visible only to their owner |
| Credentials | Jira tokens and Kapture passwords are encrypted at rest (Fernet, `ENC_KEY`). The per-run MCP config that carries a Kapture login lives outside the agent's readable folders and is deleted when the run ends |
| Audit | Runs, drafts, posts, guard blocks, knowledge saves and rejections, access changes |

The MySQL guard is a second line of defence. The replica users should also have SELECT-only grants.

## Knowledge base

A graph of notes (code components, tables, settings, flows, tickets, incidents, tenants, servers, lessons), each with facts that cite their source. Only admins can see it, under **Admin → Knowledge**. Every tool run can read it and save to it.

- **Reading:** at the start of each turn, the platform adds notes for the tickets, tenants and code names mentioned to the run's context. The agent can also call `kb_search` and `kb_get`. Notes are hints: the agent opens a code fact's cited line before relying on it.
- **Saving:** the agent calls `kb_propose`, and the platform enforces these rules (`api/platform_api/knowledge.py`):

| Fact | Rule |
|---|---|
| Code | Must cite `uniware:<path>:<line>` plus an anchor (method, class or column) that exists near that line; saved automatically, replacing the old fact for the same spot |
| Business | Must cite a Jira key or Kapture id that the same chat actually read, so stakeholders can see it on the ticket |
| Tenant | Only tenant to server, with a server from the replica catalog |
| Anything | Rejected if it looks like personal data, credentials or money figures |

- **Help sites:** "Import help sites" loads every article from the [Unicommerce Support Portal](https://support.unicommerce.com/) (through its WordPress API) and every page of the [API documentation](https://documentation.unicommerce.com/docs/using-the-document.html) (through its page data) as `doc` notes, with categories, full-text search and source links. Re-running it updates pages in place. You can also run it from the command line: `cd api && .venv/bin/python -m platform_api.docsites`.
- **Upkeep:**
  - "Re-check code facts" marks facts stale when their cited code changes.
  - "Import seed docs" loads the sonic lessons log, the on-call RCA docs and the domain map.
- **Export:** an Obsidian vault (markdown with `[[links]]`), GraphML or JSON.

## Quick start (local pilot)

**Prerequisites**
- macOS or Linux with Python 3.10+, Node 18+ and git.
- [Claude Code](https://docs.claude.com/en/docs/claude-code), installed and logged in (`claude`).
- In Claude Code (`claude mcp list`):
  - the **claude.ai Atlassian MCP**, connected
  - **mysql-agent**, **unitrail** and **kapture**, registered in `~/.claude.json`
- SSH access to `devops-unicommerce/Uniware`, for the shared code clone.

**Setup**

```bash
git clone git@github.com:namanindranil/unitool.git
cd unitool
cp .env.example .env
```

Generate the two keys and put them in `.env`, with your email in `ADMIN_EMAILS`:

```bash
python3 -c "import secrets;from cryptography.fernet import Fernet;print('SECRET_KEY='+secrets.token_urlsafe(32));print('ENC_KEY='+Fernet.generate_key().decode())"
```

(Install the `cryptography` package first if it's missing: `pip install cryptography`.)

**Run**

```bash
./run-local.sh
```

The first run creates `api/.venv`, installs the Python packages, and builds the web app (`web/dist`).

To keep it running on this Mac (starts at login, restarts if it stops, logs in `~/Library/Logs/unitool`), install it
as a background service instead, and run only that copy:

```bash
scripts/service.sh install
```

`scripts/service.sh status | restart | logs | uninstall` manage it. After pulling a new version, rebuild the web
app (`cd web && npm run build`) and run `scripts/service.sh restart`; database migrations run on start, so back up
`platform.db` first.

Then:
1. Open http://localhost:8000. Until Google is set up, use the "Local test sign-in" box (`DEV_LOGIN=1`), which only works from the same machine.
2. On **Admin → Knowledge**, click **Import seed docs**.
3. On **Connections**, connect your Jira account with an Atlassian API token so the Approve button works, and your Kapture login so On-call debug can read tickets.
4. Start a chat with **CR solutioning** (for example `Run on CR-5840`) or **On-call debug** (`Debug UC958633`).

**Google sign-in**
1. In Google Cloud console, under APIs and Services, set the OAuth consent screen to **Internal**.
2. Under Credentials, create an OAuth client ID of type **Web application**, with redirect URI `http://localhost:8000/auth/callback`.
3. Put the client ID and secret in `.env`, set `DEV_LOGIN=0`, and restart.

**Frontend development:** `cd web && npm run dev` serves on :5173 and forwards `/api` and `/auth` to :8000.

**Postgres and Redis locally (optional).** The pilot runs on SQLite with no extra services. To run as production
does:

```bash
docker compose up -d
```

Then add to `.env` and restart:

```
DATABASE_URL=postgresql+psycopg://unitool:unitool@localhost:5432/unitool
REDIS_URL=redis://localhost:6379/0
```

To bring the pilot's data across, stop Unitool and run
`cd api && .venv/bin/python scripts/sqlite_to_postgres.py --sqlite ~/unitool-data/platform.db --postgres <DATABASE_URL>`.
It copies every table into the empty Postgres database and checks the row counts.

## Data and storage

| What | Where |
|---|---|
| Users, roles, role tools, extra grants, access requests | SQLite `DATA_DIR/platform.db`: `users`, `roles`, `role_skills`, `user_skills`, `access_requests` |
| Jira and Kapture logins | `jira_credentials`, `kapture_credentials`: token or password encrypted with `ENC_KEY` |
| Chats | `conversations`, `messages` (user and assistant text), `run_events` (live steps, notices, files), `proposals` (drafted comments and outcomes) |
| Usage and cost | `runs`: per turn duration, cost, input, output and cache tokens, tool calls, guard blocks, code commit |
| Knowledge graph | `kb_notes`, `kb_facts`, `kb_links`, plus the `kb_fts` full-text index |
| Tool model choices and their history | `tool_settings`, `tool_setting_changes` |
| Audit log | `audit` |
| Chat files | `DATA_DIR/conversations/<id>/`: `out/` (documents), `input/` (run context, attachments), `stream-*.jsonl` (full run transcripts) |
| Code clones | `DATA_DIR/repos/` |
| Claude sessions (used by `--resume`) | Claude Code's own store, `~/.claude/projects/` |

SQLite runs in WAL mode. Set `DATABASE_URL` to a Postgres URL in production; the knowledge search then falls back from FTS5 to `ILIKE`.

## Configuration

All settings come from `.env`; see `.env.example`.

| Variable | Purpose | Default |
|---|---|---|
| `SECRET_KEY` | Signs the session cookie | required |
| `ENC_KEY` | Fernet key that encrypts users' Jira tokens | required |
| `ADMIN_EMAILS` | Comma-separated admin emails | none |
| `ALLOWED_DOMAIN` | Google Workspace domain allowed to sign in | `unicommerce.com` |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | Google sign-in | empty |
| `ENV` | `local`, `test`, `staging` or `production`. Staging and production refuse to start with unsafe settings | `local` |
| `DEV_LOGIN` | Test sign-in from this machine; only works when `ENV` is `local` or `test` | `1` |
| `BASE_URL` | Public URL (https turns on secure cookies) | `http://localhost:8000` |
| `PORT` | Server port | `8000` |
| `DATA_DIR` | Chat folders, shared code clones, and the SQLite database when `DATABASE_URL` is empty | `~/unitool-data` |
| `DATABASE_URL` | Postgres URL (`postgresql+psycopg://…`); empty means SQLite in `DATA_DIR` | empty |
| `MIGRATE_ON_START` | Apply database migrations at start-up. Off in staging and production, where `alembic upgrade head` is a deploy step | on locally |
| `REDIS_URL` | Redis for rate limits shared across servers; empty means in-process counters (one server only) | empty |
| `SESSION_HOURS` | Sign-in sessions end this long after sign-in, however active the user is | `12` |
| `LOG_LEVEL` / `LOG_FORMAT` | Log level, and `text` or `json` | `INFO` / `text` locally, `json` deployed |
| `PLAYBOOKS_DIR` | Skill playbooks | `./playbooks` |
| `TOOLS_DIR` | Tool manifests | `./tools` |
| `JIRA_SITE` / `JIRA_CLOUD_ID` | Jira site and cloud id | Unicommerce |
| `CLAUDE_BIN` / `MODEL` | Claude CLI path and default model | `claude` / `claude-opus-5-5` (tools override) |
| `WORKERS` / `RUN_TIMEOUT_S` | Turns run in parallel inside the API process, and the per-turn timeout | `2` / `2400` |
| `WORKERS_IN_API` | Run turns inside the API process. Off in staging and production, which run `platform_api.worker_main` | on locally |
| `WORKER_SLOTS` | Turns run in parallel by each standalone worker process | `8` |
| `RUN_ISOLATION` | `none`: runs use this machine's Claude config folder and MCP servers (local). `config`: each chat gets its own Claude config folder and only its tool's MCP servers. `container`: a locked-down container per turn. Required to be `config` or `container` outside local and test | `none` locally |
| `RUN_BUDGET_MAX_USD` | The most one run may spend; also limited by what is left under the month's caps | `3` |
| `RETAIN_CHATS_DAYS` | A chat untouched this long loses its text (messages, steps, drafts, files, Claude's transcript); its usage and cost stay. `0` keeps chats forever | `180` |
| `RETAIN_RUN_LOGS_DAYS` | Raw run logs (`stream-*.jsonl`, `stderr-*.log`) are deleted after this many days. `0` keeps them | `30` |
| `RETAIN_AUDIT_DAYS` | Audit entries are deleted after this many days, never fewer than 365 (the database refuses). `0` keeps them | `730` |
| `RETENTION_SCHEDULE` | Run retention once a day from the API (`python -m platform_api.retention [--dry-run]` runs it by hand) | `1` |
| `INSPECT_NODE_IMAGE` / `INSPECT_UV_IMAGE` | Images used to start npm and PyPI connectors in a locked-down container when a super admin inspects them. Pin them by digest in production | `node:22.24.0-bookworm-slim` / `ghcr.io/astral-sh/uv:python3.12-bookworm-slim` |

Shared code clones are listed in `repos.yaml` (URL, branch, path, refresh interval).

## Building a tool

Team admins (and super admins) build tools in the app, under **Admin → Tools → New tool**:

1. **Draft.** Chat with the **tool builder**, upload `.md` or `.txt` skill files, or write them in the editor. Each
   folder with a `SKILL.md` is one skill. The builder runs on its own key (set it on the Tools page; it is owned
   by Tech) and edits only the draft, through the same checks as the editor. It never publishes.
2. **Configure.** Pick connectors approved for the team, knowledge-base access, effort and starter prompts. Set the
   model, Claude access and caps on the Tools page.
3. **Test.** Start a private test chat on the draft. Only you see it; it counts against the tool's caps.
4. **Publish.** The draft is checked (instructions written, caps set, a key or per-person Claude access, connectors
   approved, and a super admin to publish anything that saves to the knowledge base), frozen as the next version
   and made live, optionally for the whole team.
5. **Roll back.** Any earlier version can be made live again from the tool's Versions list.

**Tools built in the app live in the database, not in git.** To keep a reviewed copy in the repository, export the
live versions and commit them like any other change:

```bash
cd api && .venv/bin/python -m platform_api.services.tool_import export --all
```

It writes `tools/<id>.yaml` and `playbooks/<id>/` only where they differ from the live version, and keeps a
hand-written manifest (and its comments) when it already says the same thing. It never deletes: files the live
version doesn't have are listed, and removed only with `--prune`. Settings managed in the app (owner, who may use the
tool, shares, Claude access and key, caps, allowed models) are not exported. Exporting and then publishing gives
back the same version.

## Connectors

- **Requests:** team admins request a connector on **Admin → Connectors**: an `https://` MCP server run by a known
  vendor or by Unicommerce, or an npm or PyPI package at an exact version. Unitool records the registry's hash for
  packages. Uploaded programs, zip files, scripts and version ranges are refused.
- **Review:** a super admin inspects it. Unitool connects to the server, or starts the package in a locked-down
  container, and lists the tools it exposes. The reviewer approves it for chosen teams and ticks the tools allowed:
  tools the server marks read-only start ticked, everything else stays off until ticked one by one. Or they reject
  it.
- **Credentials:** none, or one shared credential (an HTTP header or an environment variable) that the super admin
  stores during review. It is encrypted and reaches only runs that use the connector.
- **Versions:** an approved connector is never edited; a new version is a new request with a new id. A published
  tool version keeps the exact connector tools it was published with, and runs still drop any tool a reviewer has
  since unticked and any connector since retired.
- **Where they run:** remote connectors can run inside a turn's container; package connectors run with config
  isolation until the run image carries `npx` and `uvx`.

## Adding a tool from the repository

Tools can also be kept in this repository, as the launch tools are. A tool is one or more skills plus the
connections they need.

1. Put each skill under `playbooks/<skill>/`, as a folder with a `SKILL.md`.
2. Add `tools/<id>.yaml`:

```yaml
id: mytool
name: My tool
mark: MT
description: One line shown in the sidebar.
model: claude-sonnet-5-5
effort: medium
skills:                                       # one or more, appended to the system prompt in order
  - name: my-skill
    path: ${PLAYBOOKS_DIR}/my-skill
  - name: my-helper-skill
    path: ${PLAYBOOKS_DIR}/my-helper-skill
files_dir: ${PLAYBOOKS_DIR}                   # optional; folder the agent may read (default: the skills' common folder)
everyone: false                               # true = every signed-in user gets this tool
recommended_model: claude-sonnet-5-5          # shown as (recommended) in Admin → Tools
knowledge: readwrite                          # or read: search the knowledge base but never save
repos: [uniware]                              # shared code clones from repos.yaml
mcp_servers: [mysql-agent]                    # names in ~/.claude.json (kapture uses each user's own login)
mcp_tools:                                    # exact MCP tool names it may call
  - mcp__mysql-agent__execute_query
atlassian_read: true
attachments: false                            # allow the Jira attachment download + converter
proposals: [jira_comment]
starter_prompts: [Example request]
```

3. Publish it: `cd api && .venv/bin/python -m platform_api.services.tool_import publish mytool`. This stores the
   manifest and every file as the tool's next version (version 1 for a new tool, owned by Tech with an org key).
   Running tools pick it up without a restart.
4. Set it up under **Admin → Tools**: its Claude access (and key), models, caps and who can use it.

Tools live in the database. `tools/*.yaml` and the playbooks are imported once, when the tools table is empty; after
that, editing them changes nothing until you publish again. Publishing keeps the tool's owner, grants, Claude access,
models and caps.

Manifests in the older single-skill format (`entry`, `skill_dir`, `tools`) still load.

The bundled skills are copies:
- `playbooks/sonic` comes from `uniware-skills/sonic`.
- `playbooks/oncall` comes from the on-call-debug-agent plugin, without its Python scripts, cookies, data snapshots, the browser companion page and the SeaTable feedback flow.

Refresh them from those sources when the skills change. In the database and API, a tool's id is still stored as `skill_id`, for history.

## Project layout

```
unitool/
├── api/
│   ├── platform_api/
│   │   ├── main.py           assembles settings, logging, middleware and routers
│   │   ├── routers/          HTTP endpoints, one module per area; no business rules
│   │   ├── services/         business rules: chats and the run queue, drafts, connections, users,
│   │   │                     reports, tool settings, sign-in. No HTTP; used by the API and workers
│   │   ├── policy.py         every permission decision (deny by default)
│   │   ├── deps.py schemas.py presenters.py   dependencies, request limits, response shapes
│   │   ├── web_security.py   CSRF tokens, security headers, safe serving of AI-written files
│   │   ├── ratelimit.py      per-user and per-address limits (Redis or in-process)
│   │   ├── observability.py  request IDs, JSON logs, access log
│   │   ├── worker.py         run workers: claim, heartbeat, reaper, run one turn
│   │   ├── worker_main.py    standalone worker process
│   │   ├── runner.py         builds and runs the Claude command for a turn; run isolation
│   │   ├── guard.py          PreToolUse hook (Bash and MySQL rules)
│   │   ├── knowledge.py      knowledge graph, save rules, search (SQLite FTS5 or Postgres), export
│   │   ├── proposals_mcp.py  MCP tools for runs: propose_jira_comment, kb_search, kb_get, kb_propose
│   │   ├── jira.py kapture.py docsites.py tools.py repos.py steps.py convert.py security.py db.py config.py
│   ├── migrations/           Alembic migrations (the database schema's source of truth)
│   ├── scripts/              sqlite_to_postgres.py
│   ├── tests/                pytest suite with a fake claude CLI; runs on SQLite and Postgres
│   ├── requirements*.in/.txt dependency inputs and hash-locked files
│   └── pyproject.toml        ruff, mypy, pytest and coverage settings
├── web/                      React + Vite frontend
├── tools/                    tool manifests (MCPs + skills)
├── playbooks/                bundled skills (one folder per skill)
├── docs/                     design and spec (generated .docx and its source)
├── docker-compose.yml        local Postgres and Redis
├── .github/                  CI and Dependabot
├── Makefile                  install, lint, typecheck, security, test, check, lock
├── repos.yaml                shared code clones
├── run-local.sh              start locally
└── .env.example
```

## Tests and checks

```bash
make check          # lint, type checks, security scans, dependency audits, tests with the coverage gate
make test           # tests only
```

End-to-end browser tests drive the installed Google Chrome against a throwaway server (port 8020, temporary data,
the fake Claude, dev sign-in): sign-in and a chat, Connect Claude, building, testing and publishing a tool, and the
connector request checks. They run on this Mac only:

```bash
make e2e
```

The same suite runs against Postgres when `DATABASE_URL_FOR_TESTS` is set (start it with `docker compose up -d`):

```bash
cd api && DATABASE_URL_FOR_TESTS=postgresql+psycopg://unitool:unitool@localhost:5432/unitool_test .venv/bin/python -m pytest
```

CI (`.github/workflows/ci.yml`) runs on every pull request and on `main`: ruff, mypy, bandit, pip-audit, the tests on
SQLite with an 80% coverage gate, migrations and tests on Postgres, the web type check, build and `npm audit`, and a
gitleaks secret scan. Dependabot proposes dependency updates weekly.

To change dependencies, edit `api/requirements.in` or `api/requirements-dev.in` and run `make lock`; the `.txt` files
are hash-locked and installed with `--require-hashes`.

The suite covers:
- sign-in by domain, sessions that expire, CSRF tokens, security headers, rate limits, safe file serving
- every admin route refusing non-admins and every API route requiring sign-in
- full chat turns through a fake `claude`, including resume, drafts, approval and posting as the user
- the database run queue: atomic claims, per-user limits, the reaper, one active turn per chat
- run isolation, usage and per-turn cost, the audit log (append-only on Postgres), the event stream
- every guard rule, markdown to Jira conversion, the knowledge base save rules, search, export and imports

## Teams and roles

- **Teams:** everyone is in exactly one team and sees that team's tools, plus any tool granted to them personally,
  plus the tools open to everyone. New people start in the system team **Unassigned**, which has only the open tools.
- **Roles:**
  - **Member:** uses their tools.
  - **Team admin:** sees their own team. They can pull people from Unassigned into the team and send them back, and
    they see the team's usage per person and per chat (never chat titles or text) and its pending access requests.
  - **Super admin:** creates teams and chooses each team's tools, appoints team admins and super admins, decides
    access requests, and manages tools, knowledge and the audit log.
- **Super admin safeguards:**
  - People in `SUPER_ADMIN_EMAILS` are pinned: the app cannot demote or disable them.
  - Nobody changes their own role.
  - Once there are two super admins, Unitool won't let you go below two.
- **Break-glass sign-in** for Google outages lives at `/break-glass` and isn't linked anywhere. Manage accounts on the
  server with `cd api && .venv/bin/python -m platform_api.break_glass create|reset-password|reset-code|unlock|list
  --username <name>`.
  - Sign-in needs a password plus a code from an authenticator app.
  - Five failures lock the account for 15 minutes.
  - Sessions last one hour.
  - Every use is shown to all super admins.

## Retention

Once a day Unitool removes what it no longer needs: the text of chats untouched for 180 days (usage and cost are
kept, so reports and caps still work), raw run logs after 30 days, and audit entries after two years. Chats with a
reply in progress are never touched, and every run is audited with its counts. The periods are settings (see
Configuration); `cd api && .venv/bin/python -m platform_api.retention --dry-run` shows what would go. Audit entries
record a chat by its id, never its title, so the audit log holds no chat text.

## Claude access, caps and sharing

- **Claude access, per tool.** A tool runs either on its own Anthropic key, shared by everyone who uses it, or on each
  person's own Claude account. For their own account, people run `claude setup-token` and paste the token on the
  Connections page. Tokens last a year from when they are connected; people are reminded in the app a month before,
  and an expired token is refused with what to do. There is no fallback to this machine's login or to a global key, even locally: without the
  credential, Unitool refuses the message and says what to do.
- **At launch:** Info Lookup (Tech, open to everyone) runs on a key that Tech's admins set. CR solutioning (Product,
  also granted to Tech) and On-call debug (Tech) run on each person's own account.
- **Who manages a tool:** admins of the team that owns it, and super admins. They set the default model, the other
  models people may pick per chat, Claude access and key, and the caps, and they choose who in their team gets it.
  Keys are checked with Anthropic, stored encrypted and never shown again.
- **Caps:** per person ($5 a month by default) and per tool ($40), resetting on the 1st, India time. Before each run
  Unitool reserves what is left (at most `RUN_BUDGET_MAX_USD`) and starts Claude Code with that as a hard budget
  (`--max-budget-usd`). People see what is left and a warning at 80%. When nothing is left they can ask for more
  from the chat; the tool's admins grant or decline it on the Tools page.
- **Sharing:** an admin of the owning team shares a tool with one named admin of another team. That admin accepts
  it, then grants it to their whole team or to chosen members, and may lower the per-person cap for their team
  (never raise it). Revoking the share removes every grant made through it, and people who leave that team lose it.
- Every change is audited and listed in each tool's change history.

## Containers

Three images, all non-root with pinned base images and hash-locked dependencies:

| Image | Dockerfile | Runs |
|---|---|---|
| `unitool-app` | `docker/app.Dockerfile` | The API (default command) and workers (`python -m platform_api.worker_main`) |
| `unitool-runner` | `docker/runner.Dockerfile` | One container per turn: Claude Code, Node, the packaged connectors and the guard. Nothing else |
| `unitool-launcher` | `docker/launcher.Dockerfile` | The launcher service, the only component with the Docker socket |

With `RUN_ISOLATION=container` every turn runs in its own run container, which:
- has a read-only root filesystem, no Linux capabilities and no privilege escalation;
- has CPU, memory and process limits and its own network;
- runs as a non-root user;
- mounts only the chat folder, a per-run config folder (read-only, deleted after the turn) and a copy of the tool's
  skill files.

Workers ask the launcher service to start each run over a Unix socket. The launcher checks the request against a fixed
policy before starting anything: only the runner image, mounts inside the data folder only, and allowed environment
variables only.

Jira and Confluence reads in containers go through Unitool's own read-only server (`atlassian_mcp.py`, HTTP GET only),
using each user's own Jira token. Tools whose connectors aren't packaged yet (mysql-agent, used by CR solutioning and
On-call debug) run with config isolation instead.

Run the whole platform the way staging will:

```bash
docker build -f docker/runner.Dockerfile -t unitool-runner:dev .
docker compose --profile stack up -d --build      # API on http://localhost:8080
```

`.env` needs `LAUNCHER_TOKEN` (32+ characters). Claude credentials are per tool or per person (see Claude access), not in `.env`.

To test without calling Claude, build the test runner and point the stack at it:

```bash
docker build -f api/tests/docker/runner-test.Dockerfile -t unitool-runner:test .
RUNNER_IMAGE=unitool-runner:test docker compose --profile stack up -d
```

Load test: `cd api && .venv/bin/python scripts/loadtest.py --base-url http://localhost:8080 --users 100`.

## Operations

- **Logs:** one line per request with its request ID (also returned as `X-Request-ID`); unhandled errors are logged
  once with the traceback and shown to the user only as that ID. JSON in staging and production.
- **Health:** `GET /healthz` (process up) and `GET /readyz` (database and Redis reachable).
- **Metrics:** `GET /metrics` (Prometheus) with `Authorization: Bearer <METRICS_TOKEN>`. Covers requests by route,
  queue depth and age, running turns, and turns and estimated cost per tool.
- **Stored credentials:** AES-256-GCM. AWS KMS envelopes (`KMS_KEY_ID`) in staging and production; a local keyring
  (`ENC_KEY`, `ENC_KEYS`) otherwise. After changing keys, run `cd api && .venv/bin/python -m platform_api.rotate_keys`.
- **Runbooks:** [docs/runbooks.md](docs/runbooks.md).
- **Migrations:** `cd api && .venv/bin/alembic upgrade head`. New migration: change the models, then
  `.venv/bin/alembic revision --autogenerate -m "…"` and review the file.
- **Workers:** turns are rows in the `runs` table. Workers claim them atomically, send a heartbeat every 15 seconds,
  and fail turns whose worker has been silent for 2 minutes. Scale by running more
  `python -m platform_api.worker_main` processes; SIGTERM lets running turns finish first.

## Going to production

The full plan for the company-wide launch (teams, team-owned tools, Claude access and spend caps, connector review, security, architecture, AWS infrastructure and delivery phases) is in [docs/unitool-design-spec.docx](docs/unitool-design-spec.docx). Its source is [docs/design/build-spec.js](docs/design/build-spec.js); edit that and run `npm install && npm run build` in `docs/design` to regenerate it. The items below are the pilot-era summary.

Phase 0a (security fixes, layered API, Postgres and migrations, database run queue, standalone workers, logging,
CI) is done.

Phase 0b's application side is done: images, a container per turn, the launcher service, KMS-ready credential
encryption, metrics, the load test and the runbooks. Its AWS side waits for DevOps: infrastructure, secrets and
network access to the MySQL replicas, Unitrail and Kapture.

- **Model:** each org-key tool's admins set its key from the Anthropic Console workspace for that tool.
- **Jira reads:** replace the owner's Atlassian connector with a read-only service account.
- **Hosting:** run on an EC2 instance in the company VPC, behind HTTPS and the VPN.
  - Set `BASE_URL=https://…`.
  - Use Postgres through `DATABASE_URL`.
  - Use a read-only deploy key for `repos.yaml`.
- **Isolation:** run each turn in its own container that can reach only the hosts it needs.
- **Slack:** point the Slack bot (sonic-bot) at this API so there's one runtime.

## Known limits

- **Pilot identity:** Jira reads use the owner's claude.ai Atlassian connector, so they appear as that user in Jira. Writes are always the approving user's.
- **Kibana** is left out of on-call because its `execute_kb_api` tool can write. Unitrail covers logs.
- **Google Sheets** linked from tickets can't be read. Attach the file instead (.xlsx, .docx and .pptx are converted).
- **MCP logins:** Unitrail and the replica tunnel use logins stored on the host machine. If one changes, update it in `~/.claude.json` or in mysql-agent's config. Kapture uses each user's own login.
