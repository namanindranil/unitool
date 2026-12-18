// Builds docs/unitool-design-spec.docx. Run: cd docs/design && npm install && node build-spec.js
// The .docx is generated; edit this file, not the Word document.
const fs = require("fs");
const path = require("path");
const {
  Document, Packer, Paragraph, TextRun, Table, TableRow, TableCell, WidthType, ShadingType, ImageRun,
  HeadingLevel, AlignmentType, LevelFormat, BorderStyle, Footer, PageNumber, TableOfContents,
} = require("docx");

const FONT = "Arial";
const W = 9638; // A4 text width with 2 cm margins
const OUT = path.resolve(__dirname, "..", "unitool-design-spec.docx");
const DIAGRAM = path.resolve(__dirname, "architecture.png");

const run = (t, o = {}) => new TextRun({ text: t, font: FONT, ...o });
const runs = (s, o = {}) => s.split(/(\*\*[^*]+\*\*|`[^`]+`)/).filter(Boolean).map((p) =>
  p.startsWith("**") ? run(p.slice(2, -2), { bold: true, ...o })
    : p.startsWith("`") ? run(p.slice(1, -1), { font: "Courier New", size: 19, ...o })
      : run(p, o));
const P = (s, o = {}) => new Paragraph({ children: runs(s), spacing: { after: 120 }, ...o });
const H1 = (s) => new Paragraph({ heading: HeadingLevel.HEADING_1, pageBreakBefore: true, children: [run(s)] });
const H2 = (s) => new Paragraph({ heading: HeadingLevel.HEADING_2, children: [run(s)] });
const H3 = (s) => new Paragraph({ heading: HeadingLevel.HEADING_3, children: [run(s)] });
const B = (s) => new Paragraph({ numbering: { reference: "bul", level: 0 }, children: runs(s), spacing: { after: 60 } });
let numRef = 0;
const steps = (items) => { const ref = `num${numRef++}`; numConfigs.push(ref);
  return items.map((s) => new Paragraph({ numbering: { reference: ref, level: 0 }, children: runs(s), spacing: { after: 60 } })); };
const numConfigs = [];
const note = (s) => new Paragraph({
  children: runs(s), spacing: { before: 60, after: 160 },
  shading: { type: ShadingType.CLEAR, fill: "FFF4E0" },
  border: { left: { style: BorderStyle.SINGLE, size: 18, color: "E8A33D", space: 6 } },
});
const gap = () => new Paragraph({ children: [], spacing: { after: 80 } });

function table(head, rows, widths) {
  const total = widths.reduce((a, b) => a + b, 0);
  if (total !== W) throw new Error(`table widths ${total} != ${W}: ${head.join("|")}`);
  const cell = (t, i, hdr) => new TableCell({
    width: { size: widths[i], type: WidthType.DXA },
    shading: hdr ? { type: ShadingType.CLEAR, fill: "1F3A5F" } : undefined,
    margins: { top: 50, bottom: 50, left: 90, right: 90 },
    children: [new Paragraph({ children: hdr ? [run(t, { bold: true, color: "FFFFFF", size: 18 })] : runs(t, { size: 19 }),
      spacing: { after: 0 } })],
  });
  return [new Table({
    width: { size: total, type: WidthType.DXA }, columnWidths: widths,
    rows: [new TableRow({ tableHeader: true, children: head.map((h, i) => cell(h, i, true)) }),
      ...rows.map((r) => new TableRow({ cantSplit: true, children: r.map((c, i) => cell(c, i, false)) }))],
  }), gap()];
}

const body = [
  new Paragraph({ heading: HeadingLevel.TITLE, children: [run("Unitool")] }),
  new Paragraph({ children: [run("Platform design and specification for company-wide launch", { size: 28, color: "555555" })], spacing: { after: 240 } }),
  ...table(["Field", "Value"], [
    ["Document", "Unitool design and spec, version 1.5"],
    ["Status", "Draft for review. Phases 0a, 0b (application side), 1, 2 and 3 implemented (section 14)"],
    ["Owner", "Naman Indranil (Product, Uniware WMS)"],
    ["Reviewers", "Tech lead, DevOps, Information Security"],
    ["Last updated", "17 December 2026"],
    ["Scope", "Teams and roles, team-owned tools, Claude access and spend caps, connectors, security, architecture, infrastructure, operations and delivery plan"],
  ], [2200, W - 2200]),
  new Paragraph({ children: [run("Contents", { bold: true, size: 30, color: "1F3A5F" })], spacing: { before: 240, after: 120 } }),
  new TableOfContents("Contents", { hyperlink: true, headingStyleRange: "1-2" }),
  P("Right-click the table and choose Update Field if page numbers are missing."),

  // 1
  H1("1. Summary"),
  P("Unitool is Unicommerce's internal AI workspace. People sign in with their Unicommerce Google account and chat with **tools**: an AI agent (Claude Code) combined with instructions (skills) and approved data connectors such as Jira, Kapture, MySQL replicas and Unitrail. Today it runs as a pilot on one laptop for one team."),
  P("This document specifies what it takes to run Unitool as an enterprise product for every team: about **400 users and up to 100 runs at the same time**. It covers four product capabilities and the engineering foundation under them."),
  B("**Teams.** Every user belongs to one team. Teams have their own admins, tools, budgets and usage reports."),
  B("**Team-owned tools.** Team admins create tools through a builder, test them, publish them to their team and share them with other teams."),
  B("**Controlled AI spend.** Each tool runs on an org API key or the user's own Claude login, with a default model and monthly cost caps per tool and per user."),
  B("**Reviewed connectors.** New data connections are reviewed by a super admin and approved per team, with write access off by default."),
  P("The foundation is a hardened, horizontally scalable service on AWS EC2: Docker images, Postgres, Redis, a sandbox container per run, secrets in AWS Secrets Manager and KMS, and CI quality gates. Estimated delivery is **4 to 5 weeks** of focused work in five phases."),

  // 2
  H1("2. Goals and non-goals"),
  H2("Goals"),
  B("Any Unicommerce team can get its own AI tools without engineering help, within guardrails set centrally."),
  B("No one can see or use data their team is not approved for, and AI spend cannot exceed the limits set for it."),
  B("The platform serves 400 users and 100 concurrent runs with no single point of failure in the web tier."),
  B("Every action that changes access, money or data is attributable to a named person and kept in an audit log."),
  B("Platform components (permissions, Claude access, spend caps, connector registry) are built once and reused by every feature."),
  H2("Non-goals for this release"),
  B("Access for people outside Unicommerce, including sellers and partners."),
  B("Writing to production systems. Connectors stay read-only unless a write tool is approved individually."),
  B("A public API for other systems. Unitool is used through its web interface."),
  B("Multi-region deployment. One AWS region with multi-zone databases is sufficient."),

  // 3
  H1("3. Current state"),
  P("The pilot works and is used daily, but it was built for one person on one machine. These are the gaps found in a code review on 17 December 2026."),
  H2("Security findings"),
  ...table(["#", "Finding", "Risk", "Fix (phase)"], [
    ["S1", "Files the AI writes, including HTML, are served inline from Unitool's own domain", "A prompt planted in a ticket could make the AI write a page whose script runs as the signed-in user", "Serve as downloads, or from a separate sandbox domain, with nosniff (0a)"],
    ["S2", "Localhost-only checks for dev login and the internal knowledge API trust the connecting address", "Behind a load balancer every request looks local, so dev login could be reachable", "Remove dev login from server builds; authenticate internal calls by token only (0a)"],
    ["S3", "Runs inherit the server's home folder", "A run can read the operator's Claude login and connector passwords", "Per-run sandbox container with only that run's credentials (0a, 0b)"],
    ["S4", "No CSRF tokens and no security headers", "Missing defence in depth against cross-site attacks and clickjacking", "CSRF tokens, CSP, HSTS, frame-deny, nosniff (0a)"],
    ["S5", "Sessions last 7 days and are not re-checked", "People removed from Google Workspace keep access for a week", "12-hour sessions, re-checked against the database on each request (0a)"],
    ["S6", "No rate limits", "Cost abuse and denial of service", "Per-user and per-IP limits in Redis (0a)"],
    ["S7", "Dependencies are version ranges with no lockfile; no vulnerability scanning", "A compromised or broken upstream release reaches production", "Hash-locked dependencies, pip-audit, npm audit, Dependabot (0a)"],
    ["S8", "One encryption key protects every stored credential, with no rotation", "One leaked key exposes all Jira, Kapture and Claude credentials", "Envelope encryption with AWS KMS and key versioning (0b)"],
  ], [500, 3000, 3138, 3000]),
  H2("Scalability and structure findings"),
  ...table(["#", "Finding", "Impact"], [
    ["A1", "SQLite with create_all and hand-written ALTER TABLE statements", "One writer at a time; no safe schema changes"],
    ["A2", "Runs execute inside the web process; run tokens are held in memory", "Cannot add a second server or scale workers separately"],
    ["A3", "One 957-line API module with permission checks written inline", "New rules would be copied into many endpoints; easy to miss one"],
    ["A4", "No CI, linting, type checks or coverage gate", "Regressions are found by users"],
    ["A5", "Connector configuration comes from one person's ~/.claude.json", "Cannot run on a server or per team"],
    ["A6", "Console logs only; no request IDs, metrics or alerts", "Outages are noticed late and are hard to diagnose"],
  ], [500, 5138, 4000]),

  // 4
  H1("4. Product specification"),
  H2("4.1 Roles and permissions"),
  ...table(["Action", "Member", "Team admin", "Super admin"], [
    ["Use tools granted to them", "Yes", "Yes", "Yes"],
    ["Request access to a tool, or a higher cap", "Yes", "Yes", "n/a"],
    ["Grant tools to members", "No", "Own team", "Any team"],
    ["Create, edit, test, publish tools", "No", "Own team's tools", "Any tool"],
    ["Change a tool's model, caps and Claude access", "No", "Own team's tools", "Any tool"],
    ["Share a tool with another team's admin", "No", "Tools their team owns", "Any tool"],
    ["See usage and cost per chat and per user", "Own only", "Own team", "All teams"],
    ["Read chat content", "Own only", "No", "No"],
    ["Request a new connector", "No", "Yes", "Yes"],
    ["Review connectors and approve them for teams", "No", "No", "Yes"],
    ["Create teams, appoint team admins and super admins", "No", "No", "Yes"],
  ], [3838, 1500, 2150, 2150]),
  H2("4.2 Teams"),
  B("Each user belongs to exactly one team. Today's roles migrate into teams one to one."),
  B("A user can use a tool granted to their whole team or to them directly."),
  B("Team admins see usage and cost per chat and per user for their team. They never see chat content or chat titles, because titles are generated from the first message."),
  H2("4.3 Sign-in and super admins"),
  B("Google sign-in only, restricted to @unicommerce.com by the Google hosted-domain claim and by an email check. Both are already in place."),
  B("Sessions last 12 hours and are re-checked on every request, so disabled users lose access immediately."),
  B("**Super admins are named Google accounts.** The first ones come from SUPER_ADMIN_EMAILS in the server's secret configuration; they show a lock and cannot be demoted in the UI. Any super admin can promote or demote others. Unitool refuses to go below two super admins, and nobody can demote themselves."),
  B("**Break-glass account** for when Google sign-in is down: its own unlinked URL, password plus authenticator code, lockout after 5 failed attempts, hashed password kept in the team password vault, and an alert to all super admins on every use. Created only by a command on the server."),
  H2("4.4 Tools"),
  P("A tool is instructions (one or more skills), a set of approved connectors and settings. Every tool has one owning team and a version history; each published version is frozen."),
  H3("Tool settings"),
  ...table(["Setting", "What it does", "Default"], [
    ["Default model", "The model new chats start on (Haiku, Sonnet or Opus), with prices shown", "Chosen in the builder"],
    ["Models users may pick", "Other models a user can switch a chat to. Leave only the default to lock it", "Default only"],
    ["Claude access", "Org key, or the user's own Claude login", "Org key"],
    ["Tool monthly cost cap", "Total the tool may spend per month across all users", "Required to publish"],
    ["Per-user monthly cap", "What one person may spend on the tool per month; per-person overrides sit under it", "Required to publish"],
    ["Knowledge access", "None, read, or read and write (write needs super admin approval)", "Read"],
  ], [2300, 5038, 2300]),
  P("Changes apply from the next message, including in open chats. Every change is audited with the old and new value."),
  H3("Tool builder"),
  ...steps([
    "**Draft.** A team admin describes the job in chat, or uploads a skill file (markdown and text only, size-limited). The builder drafts instructions, starter prompts and settings.",
    "**Configure.** The admin picks connectors from those approved for their team, then the model, Claude access, caps and knowledge access.",
    "**Test.** The admin runs test chats against the draft, which only they can see. Test runs count against the tool's caps.",
    "**Publish.** Publishing freezes a new version and grants it to the whole team or chosen members.",
    "**Roll back.** Any earlier version can be made current again.",
  ]),
  P("If a tool needs a connector that is not yet approved, the builder files a connector request and the tool cannot be published until it is approved. The existing tools (sonic, on-call debugging, Info Lookup) are imported as version 1, owned by the tech team."),
  H3("Sharing between teams"),
  ...steps([
    "An admin of the owning team shares a tool with one named admin of another team.",
    "That admin accepts or declines.",
    "Once accepted, they grant it to their whole team or chosen members. They cannot edit it, see drafts, or share it further.",
    "If the owner revokes the share, every grant made from it is removed immediately.",
  ]),
  note("**Who pays for shared tools:** an org-key tool runs on its own key, so the owning team pays; the receiving team's admin can lower, but not raise, the per-user cap for their members. A user-login tool runs on each user's own Claude login, so the receiving team's members must connect Claude first."),
  H2("4.5 Claude access"),
  ...table(["Mode", "Who pays", "Set up by", "Used for"], [
    ["Org key (default)", "The owning team's workspace in the common Anthropic Console account", "Tool's team admin, once per tool", "Most tools, for example Info Lookup"],
    ["User's Claude login", "Each user's own claude.ai Team seat, within its usage limits", "Each user, once, with Connect Claude", "On-call debugging, CR solutioning (sonic)"],
  ], [1900, 3100, 2300, 2338]),
  H3("Org key setup"),
  ...steps([
    "One common Anthropic Console organisation for Unicommerce, with billing set up.",
    "One workspace per team that owns tools, for example unitool-tech. Each has a monthly spend limit as the final backstop.",
    "One API key per tool inside its team's workspace, named after the tool.",
    "The key is entered in the tool's settings, tested with a small call, stored encrypted and never displayed again (only the last four characters).",
  ]),
  H3("Connect Claude (user-login tools)"),
  ...steps([
    "Connect Claude appears on a user's Connections page only if they can use a user-login tool. Until they connect, those tools show a connect prompt instead of the chat box.",
    "The user runs `claude setup-token` on their laptop, signs in to claude.ai and pastes the one-year token into Unitool.",
    "Unitool tests it, stores it encrypted and uses it only for that user's runs. Users can disconnect at any time or revoke it at claude.ai/settings/claude-code.",
    "Unitool asks users to reconnect when a token fails, and warns them a month before the one-year mark.",
  ]),
  note("**No fallbacks.** An org-key tool never uses a personal login, and a user-login tool never uses an org key or another person's login. User-login runs use an empty Claude configuration so the only credential available is that user's token."),
  note("**Check before launch:** Team seats are per person. Using each person's own seat for their own work is close to normal use, but Unitool stores the tokens and starts the runs. Get a yes from the admin of the Unicommerce Product Claude organisation before rolling this out beyond tech."),
  H2("4.6 Spend caps"),
  ...table(["Cap", "Set by", "Behaviour"], [
    ["Per-user monthly cap", "Tool's team admin", "Default for every user of the tool, including shared-in users"],
    ["Per-user override", "Tool's team admin or super admin", "Raises or lowers one person's cap"],
    ["Shared-team cap", "Receiving team's admin", "Can only lower caps for their own members"],
    ["Tool monthly cap", "Tool's team admin", "Stops all runs of the tool when reached"],
    ["Workspace spend limit", "Anthropic Console owner", "Org-key tools only; enforced by Anthropic"],
  ], [2500, 2600, 4538]),
  ...steps([
    "Caps reset on the 1st of each month, India time.",
    "**Before a run,** Unitool adds the user's spend on the tool this month to the budget reserved by their runs in progress. If nothing is left, the run is refused with the amount, the reset date and who to ask.",
    "**During a run,** Claude Code is started with a hard budget equal to what is left (its `--max-budget-usd` option), also limited per run, so one run cannot overshoot.",
    "**At 80%** of a cap, the user sees what is left and admins see it on the usage page.",
    "**More budget** is requested from the chat and approved by an admin; every change is audited.",
  ]),
  P("Costs come from Claude Code's per-run report, which prices tokens at list rates. For user-login tools it measures how much of a person's plan the tool uses. The Anthropic Console's usage reports remain the source of truth for billing."),
  H2("4.7 Connectors"),
  ...table(["Kind", "Accepted when", "Examples"], [
    ["Remote MCP", "HTTPS URL run by a known vendor or by Unicommerce", "Atlassian, Linear"],
    ["Published package", "npm or PyPI package pinned to an exact version and hash", "Vendor MCP packages"],
    ["Internal MCP", "Code in a Unicommerce GitHub repository, pinned to a commit and reviewed like a pull request", "mysql-agent, unitrail, kapture"],
  ], [2000, 4638, 3000]),
  P("Not accepted: uploaded binaries, zip files, one-off scripts and unpinned versions."),
  ...steps([
    "A team admin requests a connector and says what it is for.",
    "Unitool starts it in an isolated container and lists the tools it exposes, so the reviewer sees exactly what the AI could call.",
    "A super admin approves it for specific teams and chooses which tools are allowed. Write tools are off until approved one by one.",
    "A new version is a new request. Tool versions pin the connector versions they were published with.",
  ]),
  P("Each connector process receives only its own credentials: none, a shared service credential stored by a super admin, or per-user credentials connected by each user (as Jira and Kapture work today)."),

  // 5
  H1("5. Architecture"),
  H2("5.1 Overview"),
  ...(fs.existsSync(DIAGRAM) ? [new Paragraph({ alignment: AlignmentType.CENTER, children: [new ImageRun({ type: "png", data: fs.readFileSync(DIAGRAM), transformation: { width: 620, height: 400 } })] }),
    new Paragraph({ alignment: AlignmentType.CENTER, children: [run("Figure 1. Production architecture on AWS", { italics: true, size: 18, color: "555555" })], spacing: { after: 200 } })] : []),
  ...table(["Component", "Responsibility", "Scales by"], [
    ["Web/API (FastAPI)", "Sign-in, permissions, chats, admin, settings, streaming run progress to browsers", "More containers behind the load balancer; stateless"],
    ["Run queue (Postgres)", "Queued runs are rows in the runs table; workers claim them with FOR UPDATE SKIP LOCKED. Run tokens are stored hashed on the run", "With Postgres"],
    ["Redis", "Rate limits shared by every API container; later, pub/sub for live run events", "Managed Redis; vertical"],
    ["Worker", "Takes runs from the queue, checks caps, starts the sandbox, records results and cost", "More worker hosts; each runs N slots"],
    ["Run launcher", "The only component allowed to start containers. Accepts a fixed run specification from its worker; nothing else", "One per worker host"],
    ["Run sandbox", "One container per run: Claude Code, the tool's skills and its connectors, with only this run's credentials", "Created and destroyed per run"],
    ["Postgres", "Users, teams, tools, versions, grants, chats, runs, audit, knowledge base", "Managed RDS, Multi-AZ; read replica if needed"],
    ["Object storage (S3)", "Files the AI writes and users download; tool skill bundles", "Unlimited"],
    ["Secrets Manager and KMS", "Server secrets; master key that encrypts stored credentials", "Managed"],
  ], [2200, 5038, 2400]),
  H2("5.2 Run lifecycle"),
  ...steps([
    "The user sends a message. The API checks session, CSRF token, rate limit, tool access and Claude access, then writes the message and a queued run to Postgres in one transaction. A partial unique index allows one queued or running turn per chat.",
    "A worker with a free slot claims the oldest queued run (at most two running per user), stores a hash of a new run token on it, re-checks caps, reserves the remaining budget and resolves credentials (org key or user token, connector credentials). It sends a heartbeat every 15 seconds; a reaper fails runs whose worker has been silent for 2 minutes.",
    "The worker asks its run launcher to start a sandbox from the tool version's frozen specification. Credentials are passed only to that container.",
    "Claude Code runs inside the sandbox. Guard hooks block anything outside the tool's allowed connectors and tools. Knowledge-base calls go to the API with a run token that expires with the run.",
    "Progress events are written to Postgres as they happen; whichever API container holds the user's connection streams them to the browser. Redis pub/sub can replace the polling if load requires it.",
    "On finish, the worker records cost and tokens, releases the reservation, uploads output files to S3 and destroys the sandbox. Runs that exceed time or budget are stopped and marked as such.",
  ]),
  H2("5.3 Code structure"),
  ...table(["Layer", "Contents", "Rule"], [
    ["api/routers", "HTTP endpoints grouped by area: auth, chats, tools, teams, admin, connectors, knowledge", "No business logic; call services"],
    ["api/services", "Business rules: access, Claude access resolution, spend caps, sharing, tool versions, connector review", "No HTTP; reusable by API, workers and CLI"],
    ["api/policy", "One permission module answering \"can user X do action Y on resource Z\"", "Every endpoint goes through it; deny by default"],
    ["data access", "SQLAlchemy ORM inside services; hand-written SQL only where databases differ (search, queue claims), always fixed text with bound parameters", "No SQL built from input"],
    ["worker", "Queue consumer, cap enforcement, launcher client", "Shares services with the API"],
    ["launcher", "Minimal container launcher", "Accepts only a validated run specification"],
    ["web", "React app with a typed API client generated from the OpenAPI schema", "No hand-written fetch calls"],
  ], [2000, 4838, 2800]),

  // 6
  H1("6. Security design"),
  H2("6.1 Threat model"),
  ...table(["Threat", "Example", "Mitigations"], [
    ["Prompt injection from data", "A Jira ticket tells the AI to export a table or call a write tool", "Connectors read-only by default; guard hooks allow only the tool's approved MCP tools; outputs downloaded, never rendered inline; per-run credentials limit what a hijacked run can reach"],
    ["Cross-team data access", "A user opens another team's chat or tool by ID", "Single policy module on every endpoint; object-level checks; tests for every route"],
    ["Credential theft", "Database dump or server compromise", "Envelope encryption with KMS; secrets never logged; per-run sandbox; least-privilege IAM"],
    ["Malicious or vulnerable connector", "A package update adds data exfiltration", "Pinned versions and hashes; review before use; isolated containers; restricted network egress"],
    ["Account takeover", "Stolen session cookie", "Secure, HttpOnly, SameSite cookies; 12-hour sessions; CSP; CSRF tokens"],
    ["Runaway cost", "A loop of long Opus runs", "Per-user, per-tool and workspace caps; per-run budget; rate limits; concurrency limit per user"],
    ["Insider misuse", "An admin quietly grants themselves access", "Every privileged change audited and alerted; append-only audit table; at least two super admins"],
    ["Denial of service", "Flood of chat requests", "Rate limits; queue with per-user concurrency limit; load balancer protections"],
  ], [2200, 2900, 4538]),
  H2("6.2 Controls"),
  H3("Identity and access"),
  B("Google OpenID Connect restricted to the Workspace domain; break-glass account with authenticator code."),
  B("Roles: member, team admin, super admin. Object-level authorisation for chats, tools, files and settings."),
  B("Disabled users and removed Workspace accounts lose access on their next request."),
  H3("Secrets and encryption"),
  B("Server secrets in AWS Secrets Manager, read by the instance role at start-up. Nothing secret in images, environment files in git, or logs."),
  B("Stored credentials (Claude keys and tokens, Jira, Kapture, connector secrets) use envelope encryption: a data key per record, wrapped by a KMS key. Keys are versioned so they can be rotated without downtime."),
  B("TLS 1.2+ at the load balancer; encryption at rest for RDS, Redis, S3 and EBS."),
  H3("Run isolation"),
  B("One container per run, non-root user, read-only root filesystem, dropped Linux capabilities, CPU and memory limits, and a wall-clock timeout."),
  B("Network egress limited to Anthropic, approved connector endpoints and the Unitool API."),
  B("Workers never mount the Docker socket. Only the launcher can start containers, and only from a validated run specification."),
  H3("Web application"),
  B("Content Security Policy, HSTS, X-Frame-Options deny, nosniff, Referrer-Policy."),
  B("CSRF tokens on every state-changing request; strict input validation on every endpoint."),
  B("AI-written files are served as attachments, or from a separate domain with a sandbox CSP."),
  H3("Audit and data protection"),
  B("Audit records are append-only: the application's database user cannot update or delete them."),
  B("Chat content is visible only to its owner. Retention: chats kept 12 months, audit kept 24 months (to be confirmed by Information Security)."),
  B("Connectors that touch customer data mask emails, phone numbers and payment details in AI-visible output where possible; the knowledge base already rejects them."),
  H3("Supply chain and code"),
  B("Hash-locked dependencies; Dependabot updates; pip-audit and npm audit in CI; Bandit or Semgrep static analysis; Gitleaks secret scanning."),
  B("Container images built in CI from pinned base images, scanned before push, and signed."),
  B("Protected main branch: pull request, one approval and green CI required."),

  // 7
  H1("7. Scalability and performance"),
  H2("7.1 Capacity model"),
  P("Target: 400 users, 100 concurrent runs at peak. The numbers below are estimates to be confirmed by a load test in Phase 0b."),
  ...table(["Resource", "Estimate", "Basis"], [
    ["Memory per run", "300 to 600 MB", "Claude Code process plus two or three connector processes"],
    ["CPU per run", "0.25 to 0.5 vCPU on average", "Mostly waiting on the model and connectors"],
    ["Total for 100 runs", "30 to 60 GB memory, 25 to 50 vCPU", "Plus 30% headroom"],
    ["Worker hosts", "4 x m6i.4xlarge (16 vCPU, 64 GB)", "About 30 run slots each, 120 in total"],
    ["Web/API", "2 x t3.large behind the load balancer", "Two for availability; mostly streaming"],
    ["Postgres", "RDS db.m6g.large, Multi-AZ, 100 GB gp3", "Hundreds of writes per second at most"],
    ["Redis", "ElastiCache cache.t4g.medium, with a replica", "Queue, pub/sub and rate limits"],
  ], [2200, 3438, 4000]),
  H2("7.2 Load management"),
  B("**Per-user concurrency:** at most 2 runs per user at a time; further messages queue."),
  B("**Fair queueing:** runs are taken round-robin across teams so one busy team cannot starve others."),
  B("**Back-pressure:** when every slot is busy, users see their position in the queue rather than a timeout."),
  B("**Anthropic rate limits:** 100 concurrent runs can exceed a key's tokens-per-minute limit. Confirm the Console usage tier before launch and spread heavy tools across team workspaces."),
  B("**Statelessness:** no state in API or worker memory; any instance can be replaced at any time."),
  B("**Auto-scaling (later):** worker hosts in an Auto Scaling group driven by queue depth."),

  // 8
  H1("8. Infrastructure"),
  H2("8.1 Decisions"),
  ...table(["Decision", "Choice", "Alternatives considered", "Why"], [
    ["Compute", "EC2 with Docker", "ECS on Fargate; bare EC2 without containers", "Matches the company's EC2 practice; Docker gives reproducible builds and per-run sandboxes. Fargate cannot start a container per run cheaply"],
    ["Web framework", "FastAPI (kept)", "Flask", "Native async streaming for live run progress, typed validation, no rewrite of working code"],
    ["Orchestration", "Docker Compose per host at launch; ECS on EC2 later", "Kubernetes", "Kubernetes is more than 5 hosts need. ECS is the natural next step"],
    ["Database", "Amazon RDS for PostgreSQL, Multi-AZ", "Self-run Postgres; keep SQLite", "Managed backups, failover and patching. SQLite allows one writer"],
    ["Run queue", "Postgres (the runs table, FOR UPDATE SKIP LOCKED)", "Redis lists; SQS", "Transactional with the run itself, so a run can never be queued without its row or lost between two systems; the run table already holds the state"],
    ["Rate limits and cache", "Amazon ElastiCache for Redis", "Postgres counters", "Fast shared counters for every API container; pub/sub later for streaming"],
    ["Files", "Amazon S3, private, signed URLs", "EBS volumes", "Shared by every host; lifecycle rules for retention"],
    ["Secrets", "AWS Secrets Manager and KMS", "Environment files on hosts", "Rotation, audit trail, no secrets on disk"],
    ["Ingress", "Application Load Balancer with ACM certificate, AWS WAF", "nginx on one host", "Managed TLS, health checks, no single point of failure"],
    ["Host access", "AWS Systems Manager Session Manager", "SSH with keys", "No open SSH port; sessions logged"],
    ["Images", "Amazon ECR, built and scanned in CI", "Docker Hub", "Private, IAM-controlled, scanning built in"],
    ["Monitoring", "CloudWatch logs, metrics and alarms; OpenTelemetry in code", "Self-hosted Grafana stack", "No extra servers to run; can export later"],
  ], [1500, 2300, 2400, 3438]),
  H2("8.2 Docker: pros and cons"),
  ...table(["Pros", "Cons"], [
    ["The same image runs on laptops, CI and EC2, with Python, Node, Claude Code and connector packages pinned inside it", "More moving parts: an image registry, image builds in CI and container skills on the team"],
    ["A throwaway sandbox per run holds only that user's credentials", "Starting containers needs care: workers must not hold the Docker socket, hence the separate launcher"],
    ["Scaling out is starting the same image on another host", "Each run starts 1 to 2 seconds later while its container starts"],
    ["Releases are image tags; rollback is redeploying the previous tag", "Docker Desktop needs a paid licence at companies over 250 staff or $10M revenue; OrbStack or Colima are alternatives on Macs. Docker Engine on EC2 is free"],
    ["Moving to ECS later needs no code change", "Debugging happens inside containers rather than directly on the host"],
  ], [4819, 4819]),
  H2("8.3 Network layout"),
  B("One VPC across two availability zones. Public subnets hold only the load balancer and NAT gateways."),
  B("Web, worker, RDS and Redis live in private subnets. Security groups allow: load balancer to web, web and workers to RDS and Redis, nothing inbound to workers."),
  B("Sandbox containers reach Anthropic and approved connector endpoints through the NAT gateway, filtered by an egress allow-list (AWS Network Firewall or a proxy)."),
  B("Connectivity to the MySQL replicas, Unitrail and Kapture must be arranged with their owners: VPC peering, PrivateLink or IP allow-listing of the NAT addresses."),
  B("VPC endpoints for S3, ECR, Secrets Manager and CloudWatch keep AWS traffic private."),
  H2("8.4 Environments"),
  ...table(["Environment", "Where", "Purpose", "Data"], [
    ["Local", "Developer Mac, Docker Compose", "Development and tests", "Seed data only"],
    ["Staging", "AWS, smaller copy of production (1 web, 1 worker, single-AZ databases)", "Release testing, load tests, connector reviews", "Synthetic data; read-only connector access"],
    ["Production", "AWS, as in section 7.1", "All users", "Real data"],
  ], [1800, 3200, 2600, 2038]),
  H2("8.5 Suggestions"),
  B("Tag every AWS resource with team and cost centre, and set an AWS Budget alarm for the Unitool account."),
  B("Put Unitool in its own AWS account (or at least its own VPC) to contain the effect of a compromise."),
  B("Pre-pull images and keep a warm pool of sandbox containers if run start time becomes noticeable."),
  B("Move from Docker Compose to ECS on EC2 once there are more than about 5 hosts or deploys become frequent."),
  B("Ask Information Security to run a penetration test on staging before launch."),

  // 9
  H1("9. Reliability and operations"),
  H2("9.1 Service levels"),
  ...table(["Measure", "Target"], [
    ["Availability (business hours, India)", "99.5% per month"],
    ["Run start time when slots are free", "95% under 10 seconds"],
    ["Data loss on failure (RPO)", "Under 5 minutes, using RDS point-in-time recovery"],
    ["Time to restore service (RTO)", "Under 4 hours"],
  ], [5000, 4638]),
  H2("9.2 Observability"),
  B("Structured JSON logs with a request ID that follows a request from the browser through API, queue, worker and sandbox."),
  B("Metrics: queue depth and wait time, run duration and outcome, errors by route, spend by team and tool, cap refusals, sandbox start time."),
  B("Alarms: error rate, queue wait over 2 minutes, worker host down, database or Redis health, Claude key failures, break-glass use, spend at 80% of any workspace limit."),
  H2("9.3 Deployment"),
  B("Pull request, then CI (lint, type checks, tests, security scans, image build and scan), then staging, then production with a rolling update."),
  B("Database migrations with Alembic, always backward-compatible with the previous release so rollbacks are safe."),
  B("Feature flags for new capabilities so they can be enabled per team."),
  H2("9.4 Backup and recovery"),
  B("RDS automated backups with 14 days of point-in-time recovery, plus a weekly snapshot kept 90 days."),
  B("S3 versioning on the files bucket. Redis holds nothing that cannot be rebuilt from Postgres."),
  B("A restore drill to staging every quarter."),
  H2("9.5 Runbooks to write"),
  B("Run queue backed up; worker host lost; database failover; Claude key revoked or exhausted; Google sign-in outage (break-glass); suspected credential leak (rotation); connector misbehaving (disable)."),

  // 10
  H1("10. Data model"),
  ...table(["Table", "Key fields"], [
    ["teams", "id, name, description"],
    ["users (changed)", "+ team_id, + role (member, team_admin, super_admin); replaces is_admin and role_id"],
    ["tools", "id, slug, name, owner_team_id, status, claude_mode (org_key, user_login), encrypted Claude key, key last four, key verified_at, default_model, allowed_models, per_user_monthly_cap, tool_monthly_cap, current_version_id"],
    ["tool_versions", "tool_id, version number, frozen manifest and skill bundle location in S3, pinned connector versions, created_by, published_at"],
    ["tool_grants", "tool_id, team_id or user_id, granted_by, share_id when granted through a share"],
    ["tool_shares", "tool_id, from_admin_id, to_admin_id, status (pending, accepted, declined, revoked)"],
    ["tool_setting_changes", "tool_id, field, old value, new value, changed_by, at"],
    ["spend_caps", "tool_id, user_id or team_id, monthly cap in USD, set_by, reason"],
    ["cap_requests", "tool_id, user_id, amount requested, status, decided_by"],
    ["claude_logins", "user_id, encrypted token, connected_at, last_verified_at, last_error"],
    ["connectors", "name, kind, source, version, exposed tools with read or write, auth type, status, reviewed_by"],
    ["connector_teams", "connector_id, team_id, allowed tools, write allowed"],
    ["break_glass", "username, password hash, encrypted authenticator secret, failed attempts, locked_until"],
    ["runs (changed)", "+ tool_version_id, + budget_reserved_usd, + claude_mode, + queued_at"],
    ["audit (changed)", "append-only; + request_id, + ip"],
  ], [2400, W - 2400]),

  // 11
  H1("11. Engineering standards"),
  B("**Reusable core:** permissions, Claude access resolution, spend caps, connector registry and audit are services used by every feature, never re-implemented in endpoints."),
  B("**Tests:** unit tests for services and policy; API tests for every route including a forbidden-access case; end-to-end tests for sign-in, chat and the builder; 80% line coverage on the backend as a CI gate."),
  B("**Static checks:** ruff and mypy for Python; ESLint and tsc for the web app."),
  B("**Configuration:** typed settings validated at start-up; the service refuses to start with missing or unsafe settings (for example dev login enabled outside local)."),
  B("**API:** versioned under /api/v1, OpenAPI schema published, typed client generated for the web app."),
  B("**Documentation:** README for local setup, this design document, runbooks and an architecture decision record for each significant change."),

  // 12
  H1("12. Delivery plan"),
  ...table(["Phase", "Scope", "Done when", "Estimate"], [
    ["0a. Foundation (local Mac)", "Fix S1, S2 and S4 to S7, and the first part of S3; split the API into routers, services and one policy module; Postgres, Redis and Alembic in Docker Compose; database run queue and separate worker process; structured logging; CI pipeline", "All current features work on the new structure; CI green with gates on. Done, see section 14", "6 to 7 days"],
    ["0b. AWS deployment", "Images, ECR, VPC, ALB, RDS, Redis, S3, Secrets Manager and KMS (S8), launcher and run sandbox (S3), monitoring, backups, staging, load test", "Staging passes a 100-run load test; restore drill done", "6 to 8 days"],
    ["1. Teams and admins", "Teams, roles, migration, team admin pages, super admin pages, break-glass", "Role matrix enforced and tested on every route", "3 days"],
    ["2. Tools and spend", "Tools in the database, versions, grants, sharing, Claude access modes, Connect Claude, tool settings, caps and run budgets", "Existing tools run from the database with caps enforced", "4 to 5 days"],
    ["3. Builder and connectors", "Builder chat and upload, test runs, publish and rollback, connector requests and review", "A non-tech team publishes a tool without engineering help", "5 days"],
  ], [1900, 3938, 2400, 1400]),
  P("Total: about 4 to 5 weeks of focused work. Phase 0a starts immediately on the local Mac; 0b needs the AWS account and network access listed in section 13."),

  // 13
  H1("13. Risks and open items"),
  ...table(["Item", "Owner", "Needed by"], [
    ["AWS account, VPC and network access to MySQL replicas, Unitrail and Kapture", "DevOps", "Phase 0b"],
    ["Common Anthropic Console account, team workspaces, keys, usage tier for 100 concurrent runs", "Anthropic account owner", "Phase 2"],
    ["Approval to use Team seat tokens in Unitool (user-login tools)", "Unicommerce Product Claude org admin", "Phase 2"],
    ["First two super admins for SUPER_ADMIN_EMAILS", "Naman", "Phase 1"],
    ["Starting caps per tool and workspace spend limits", "Team leads", "Phase 2"],
    ["Retention periods for chats and audit; penetration test", "Information Security", "Before launch"],
    ["Docker Desktop licence for developer Macs, or OrbStack or Colima instead", "IT", "Phase 0a"],
    ["GitHub Actions support for this repository's SHA-256 object format; fallback CI if unsupported", "Naman", "Phase 0a"],
  ], [5238, 2600, 1800]),

  // 14
  H1("14. Implementation status"),
  P("Phase 0a was built on the branch phase-0a. All checks pass locally: lint, type checks, Bandit, pip-audit and npm audit, and 102 tests at 84% coverage on SQLite, with the suite also passing on Postgres."),
  ...table(["Item", "What was built"], [
    ["S1 AI-written files", "Inline only as plain text or images; everything else downloads as application/octet-stream; sandbox CSP and nosniff on every file"],
    ["S2 Dev login, internal API", "Dev login only when ENV is local or test; internal knowledge API authorised by a hashed per-run token valid only while the run is running"],
    ["S3 Run isolation (part)", "RUN_ISOLATION=config: per-chat Claude config folder, only the tool's MCP servers, explicit credential required. Required in staging and production. Container per run is phase 0b"],
    ["S4 CSRF and headers", "Double-submit CSRF token on every state-changing request; CSP, HSTS on https, frame-deny, nosniff, Referrer-Policy, Permissions-Policy"],
    ["S5 Sessions", "12-hour absolute sessions, re-checked against the database on every request"],
    ["S6 Rate limits", "Per user and per address, in Redis when configured; 429 with Retry-After"],
    ["S7 Supply chain", "Hash-locked dependencies, pip-audit, npm audit, Bandit, gitleaks, Dependabot; cryptography and Vite upgraded for known advisories"],
    ["A1 Database", "Postgres with Alembic migrations; pilot SQLite stamped at the baseline; Postgres full-text search; append-only audit trigger; copy script from SQLite"],
    ["A2 Runs", "Database run queue, standalone worker processes, heartbeats and reaper, one active turn per chat, two running turns per user"],
    ["A3 Structure", "Routers, services and one permission module; tests sweep every admin and API route"],
    ["A4 CI", "GitHub Actions with lint, types, security, tests on SQLite and Postgres, coverage gate; Makefile for the same checks locally"],
    ["A6 Observability", "Request IDs, JSON logs, one access line per request, error handler that returns only the request ID, /healthz and /readyz"],
    ["Settings", "ENV, validation that refuses unsafe staging or production settings, and new settings for database, Redis, sessions, workers and isolation"],
  ], [2600, W - 2600]),
  H2("Changes from the original design"),
  B("**Run queue in Postgres, not Redis.** Keeping the queue in the runs table makes queuing transactional with the run itself; Redis stays for rate limits and, later, streaming."),
  B("**No separate repository layer.** Services use the SQLAlchemy ORM directly; hand-written SQL is limited to search and queue claims and is always fixed text with bound parameters."),
  B("**S3 split in two.** Config isolation now; the container per run arrives with the AWS setup in phase 0b, where the launcher can run."),
  H2("Still open from phase 0a"),
  B("S8 (KMS envelope encryption) and the container per run move with phase 0b, as planned."),
  B("CI has not run on GitHub yet; confirm GitHub Actions accepts this repository's SHA-256 object format when the branch is pushed."),

  H2("Phase 0b, application side (built locally; AWS waits for DevOps)"),
  ...table(["Item", "What was built"], [
    ["Images", "App (API and workers), runner (one per turn) and launcher. Non-root, pinned base images (Python 3.12.16, Node 22.24.0, Docker CLI 29.10.2), hash-locked Python and Node dependencies. CI builds all three"],
    ["S3 container per turn", "Read-only root, no capabilities, no-new-privileges, CPU, memory and process limits, own network, non-root user; mounts only the chat folder, a per-run config folder (removed after the turn) and a snapshot of the skill files. Verified inside a real container in CI"],
    ["Launcher service", "The only component with the Docker socket. Validates every run against a fixed policy (runner image only, data-folder mounts only, allowed environment only); workers reach it over a Unix socket with a shared token"],
    ["Jira and Confluence in containers", "Unitool's own read-only Atlassian server (HTTP GET only) using each user's own Jira token, as decided"],
    ["Connector registry", "Packaged connectors (Kapture, Unitrail) run from the images; mysql-agent stays a host connector for now, so CR solutioning and On-call keep config isolation"],
    ["S8 stored credentials", "AES-256-GCM with per-value KMS data keys (KMS_KEY_ID, required in staging and production) or a local keyring with key ids; the pilot's values still open; rotate_keys re-seals everything"],
    ["Metrics", "Prometheus /metrics behind a bearer token: requests by route, queue depth and age, running turns, turns, duration and cost per tool"],
    ["Load test", "100 users x 2 turns on the Compose stack (fake model, 16 worker slots): 200 of 200 finished. It found and fixed connection-pool starvation and an address-based rate limit that would throttle a whole office"],
    ["Runbooks", "docs/runbooks.md: queueing, lost worker, database failover, Claude key problems, Google outage, leaked credentials, connector problems, launcher down, deploy and rollback"],
  ], [2600, W - 2600]),
  H2("Decisions made during 0b"),
  B("**Jira reads use each user's own Jira token** in isolated runs (the claude.ai connector is not available there)."),
  B("**mysql-agent is not packaged yet.** CR solutioning and On-call cannot run on AWS until it is (or until the connector catalog in phase 3 packages it); Info Lookup and new team tools can."),
  B("**Infrastructure as code waits for DevOps' choice of tool.** Section 8 remains the target design."),
  B("**Database connection budget:** each API container runs 4 processes with up to 15 connections each (60); workers size their pool from their slots. Keep the total under Postgres max_connections or use RDS Proxy."),

  H2("Phase 1: teams and admins"),
  ...table(["Item", "What was built"], [
    ["Teams", "Every user in one team; the system team Unassigned for new people (open tools only); the pilot's role became a team with the same tools (migration 0004, checked on a copy of the pilot database)"],
    ["Roles", "Member, team admin (own team), super admin; one permission module decides everything; tests sweep every admin route for each role"],
    ["Team admins", "See their team and its pending requests; pull people from Unassigned and send them back; never take people from other teams; see usage per person and per chat with no chat titles or text"],
    ["Super admins", "Teams and their tools, roles, access decisions (to the person or the whole team), tools, knowledge, audit. Pinned by SUPER_ADMIN_EMAILS; nobody changes their own role; never fewer than two once there are two"],
    ["Break-glass", "Created only by a server command; argon2id password plus one-time TOTP code; lockout after five failures; one answer for every failure; one-hour session; audited, logged at WARNING and shown to every super admin"],
    ["Admin pages", "Users (team, role, pinned badge), Teams (tool matrix, rename, delete), team detail, My team and Team usage for team admins, by-chat usage without titles, the break-glass page"],
  ], [2600, W - 2600]),
  P("Decisions: new people land in Unassigned; super admins and team admins can move people (team admins only between Unassigned and their own team); roles became teams; break-glass built now. In this phase super admins decide which tools a team has; team admins gain tool decisions with team-owned tools in phase 2."),

  H2("Phase 2: tools and spend"),
  ...table(["Item", "What was built"], [
    ["Tools in the database", "Tools, versions (manifest and every file), owning team, status. The tool files of each version are written once, read-only, under DATA_DIR/tool-files/<tool>/v<n>; runs record the version they used. A cached registry serves the API and workers and refreshes when a tool changes, with no restart"],
    ["Import", "On first start the tools in tools/*.yaml become version 1 (migration 0005, checked on a copy of the pilot database: every chat and message kept). A server command publishes a new version from the files and keeps each tool's settings"],
    ["Claude access", "Per tool: its own key, checked with Anthropic before it is saved, or each person's own Claude login (Connect Claude, a claude setup-token token). Runs get exactly one credential; the server's login and global keys are never used. A rejected credential is reported to the person with what to do"],
    ["Caps and budgets", "Per person and per tool, monthly in India time. Spend is finished runs plus what queued and running runs reserved. Before a run Unitool reserves what is left (at most RUN_BUDGET_MAX_USD, default $3) under a row lock and starts Claude Code with --max-budget-usd. Refused before queueing when nothing is left; warning at 80%"],
    ["Requests for more", "From the chat; the tool's admins grant (with an amount) or decline; personal caps can be set and reset; all audited"],
    ["Tool settings", "Owning team's admins and super admins: default model, other models people may pick per chat, Claude access and key, caps, and grants to their own team or its members. Opening a tool to everyone is for super admins. Every change goes to the tool's history and the audit log"],
    ["Sharing", "One admin of the owning team to one named admin of another team, who accepts or declines. Any admin of the receiving team then grants it to the team or to members and may lower the per-person cap for them. Revoking removes every grant made through the share; leaving the team removes the person's"],
    ["Pages", "Tools (settings, key, caps with this month's spend, who can use it, shares, requests, history), Shared with us, Connect Claude on Connections, and in the chat: the model picker, what is left this month, the connect prompt and Ask for more"],
  ], [2600, W - 2600]),
  H2("Decisions made during phase 2"),
  B("**Launch ownership:** Info Lookup is owned by Tech and open to everyone, on a key; CR solutioning is owned by Product and also granted to Tech; On-call debug is owned by Tech. Both run on each person's own Claude login."),
  B("**Starting caps:** $5 per person and $40 per tool, per month, for every tool."),
  B("**Credentials required everywhere,** including on a developer's machine: no fallback to the machine's Claude login, PLATFORM_ANTHROPIC_API_KEY or CLAUDE_CODE_OAUTH_TOKEN (both settings are removed)."),
  B("**Sharing only from admin to admin;** super admins can still grant a tool to any team directly."),
  H2("Differences from section 4 and still open"),
  B("**Info Lookup has no key after the upgrade.** Nobody can use it until Tech's admins set one (or switch it to each person's own login)."),
  B("**Personal tokens are checked for shape only,** not with a call to Anthropic; a token Claude rejects is flagged on the person's Connections page at their next run. The reminder a month before a token's one-year expiry is not built yet."),
  B("**Connect Claude shows for everyone** on Connections, not only people with a user-login tool; the chat shows the prompt only where it is needed."),
  B("**Costs come from Claude Code's report** at list prices. For user-login tools this is a measure of plan use, not money billed."),

  H2("Phase 3: builder and connectors"),
  ...table(["Item", "What was built"], [
    ["Drafts", "Team admins and super admins start a tool for their team; it is a draft nobody can use. Editing a published tool starts a draft copied from its current version. Files are .md or .txt only, size-limited, with plain relative paths; every folder with a SKILL.md is a skill. Settings: name, description, starter prompts, connectors approved for the team, knowledge access (none, read, read and save), effort, Jira reads, Jira comment drafts, attachments"],
    ["Tool builder", "A platform tool owned by Tech on its own key, with its instructions shipped in Unitool (a release that changes them publishes a new version). It reads and edits one draft through four tools that act as the person chatting, with the editor's checks, and stop working if that person loses the right to manage the tool. It cannot publish"],
    ["Test chats", "Private chats on the latest saved draft; only the person who starts them sees them; they count against the tool's caps. When the draft is published or discarded, the chat says so instead of running the live version"],
    ["Publish and roll back", "Publishing checks the draft (instructions written, caps, a key or per-person Claude access, approved connectors, a super admin for knowledge writes), freezes it with the exact connector tools allowed at that moment, makes it live and can grant it to the team. Any earlier version can be made live again; both are audited and in the tool's history"],
    ["Connector requests", "Remote https:// MCP servers (no IP addresses, local names or credentials in the URL) and npm or PyPI packages at exact versions, with the registry's hash recorded. Shared credential: none, one HTTP header or one environment variable, stored encrypted by a super admin"],
    ["Inspection and review", "A super admin inspects a request: Unitool connects to the server, or starts the package in a locked-down container (read-only, no capabilities, memory, CPU and process limits, non-root), and lists its tools. Read-only tools start ticked; everything else stays off until ticked. Approve per team, reject, or retire"],
    ["Runs", "Runs receive approved remote and package connectors with their credential, and drop retired connectors and unticked tools from the next message, even in versions published earlier. A Jira comment is drafted only for tools allowed to draft them, whatever the model calls"],
    ["Pages", "Tools (New tool, Edit and versions), the builder page (builder chat beside the editor, test and publish, versions), Connectors (request; inspect and review for super admins), and test and builder chats in the chat page"],
  ], [2600, W - 2600]),
  H2("Decisions made during phase 3"),
  B("**Drafting:** an AI builder chat, plus an editor and uploads of .md and .txt skill files."),
  B("**The builder runs on a platform key** owned by Tech, so admins of teams without Claude seats can build tools."),
  B("**Connector kinds now:** remote HTTPS servers and pinned npm and PyPI packages. Internal servers built from Unicommerce repositories (mysql-agent and others) wait for a build pipeline."),
  B("**Connector credentials:** none or one shared credential. Per-person credentials stay limited to Jira and Kapture."),
  H2("Differences from section 4 and still open"),
  B("**Package pins cover the package itself.** The registry hash of the exact version is recorded at request time; the package's own dependencies are resolved by npm or uv when it starts. Isolation and review limit the risk; a lockfile per connector would close it."),
  B("**Package connectors cannot run inside a turn's container yet:** the run image has no npx or uvx, so tools using them run with config isolation. Remote connectors can."),
  B("**The tool builder needs its key set** on the Tools page before anyone can use it."),
  B("**Code repositories are not chosen in the builder.** Tools that need a repository are still added from the repository by engineering."),
];

const doc = new Document({
  creator: "Unitool", title: "Unitool design and specification", features: { updateFields: true },
  styles: {
    default: { document: { run: { font: FONT, size: 21 } } },
    paragraphStyles: [
      { id: "Title", name: "Title", basedOn: "Normal", run: { font: FONT, size: 52, bold: true, color: "1F3A5F" }, paragraph: { spacing: { before: 0, after: 60 }, keepNext: true } },
      { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true, run: { font: FONT, size: 30, bold: true, color: "1F3A5F" }, paragraph: { spacing: { before: 0, after: 160 }, keepNext: true, outlineLevel: 0 } },
      { id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", quickFormat: true, run: { font: FONT, size: 25, bold: true, color: "1F3A5F" }, paragraph: { spacing: { before: 240, after: 100 }, keepNext: true, outlineLevel: 1 } },
      { id: "Heading3", name: "Heading 3", basedOn: "Normal", next: "Normal", quickFormat: true, run: { font: FONT, size: 22, bold: true, color: "333333" }, paragraph: { spacing: { before: 160, after: 80 }, keepNext: true, outlineLevel: 2 } },
    ],
  },
  numbering: { config: [
    { reference: "bul", levels: [{ level: 0, format: LevelFormat.BULLET, text: "•", alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 540, hanging: 270 } } } }] },
    ...numConfigs.map((reference) => ({ reference, levels: [{ level: 0, format: LevelFormat.DECIMAL, text: "%1.", alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 540, hanging: 330 } } } }] })),
  ] },
  sections: [{
    properties: { page: { size: { width: 11906, height: 16838 }, margin: { top: 1134, bottom: 1134, left: 1134, right: 1134 } } },
    footers: { default: new Footer({ children: [new Paragraph({ alignment: AlignmentType.RIGHT, children: [run("Unitool design and specification  ·  page ", { size: 16, color: "888888" }), new TextRun({ children: [PageNumber.CURRENT], font: FONT, size: 16, color: "888888" })] })] }) },
    children: body,
  }],
});

Packer.toBuffer(doc).then((b) => { fs.writeFileSync(OUT, b); console.log("wrote", OUT); });
