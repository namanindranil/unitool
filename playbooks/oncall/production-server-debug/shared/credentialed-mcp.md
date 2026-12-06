# Password-backed MCP (no interactive auth)

Parent policy: [SKILL.md](../SKILL.md). Applies to every phase, `/debugOncall`, and `/ops-brief`.

`user-kapture`, `user-mysql-agent`, and `user-unitrail` are local stdio servers. Each one logs in with a password already on this machine. They are not OAuth servers.

## Hard rule

**Never** call `mcp_auth` on `user-kapture`, `user-mysql-agent`, or `user-unitrail`.

**Never** ask the user to authenticate, approve an auth card, or paste a password for these three.

This holds when namespace status is `needsAuth` or `error`, when tool discovery only lists `mcp_auth`, and when a generic MCP note says to call `mcp_auth` on auth failure. Ignore that note for these three servers. Atlassian (`plugin-atlassian-atlassian`) is the only on-call MCP that uses the interactive auth flow.

Do not echo passwords, tokens, or the contents of `~/.cursor/mcp.json` in chat.

## Where the password already lives

| Server | Login | What to call |
|--------|--------|----------------|
| `user-kapture` | `KAPTURE_USERNAME` / `KAPTURE_PASSWORD` in the MCP process env (`~/.cursor/mcp.json`). The server POSTs the employee login itself. | `kapture_get_notes`, `kapture_list_queue_tickets`, `kapture_status` |
| `user-mysql-agent` | SSH user/password in `dynamic-mysql-agent/config/ssh-tunnel.json` (or `MYSQL_SSH_TUNNEL`). When that file exists, `connect_mysql` loads it and **ignores** an inline `ssh` object. | `list_catalog_servers`, `connect_mysql`, `execute_query` — pass `serverName` only. Do not pass `ssh` or `ssh.password`. |
| `user-unitrail` | `UNITRAIL_USERNAME` / `UNITRAIL_PASSWORD` in the MCP process env. `unitrail_query_logs` performs the Grafana login itself. | `unitrail_query_logs`, `unitrail_status` |

## When discovery fails

If the namespace has no data tools and only `mcp_auth` is listed:

1. Do **not** call `mcp_auth`.
2. Call the real tool by name anyway (`CallDynamicTool` with the tool name above).
3. If that call cannot run, use the fallback below. Do not stop for a sign-in.

| Server | Fallback |
|--------|----------|
| Kapture | From this skill directory: `python3 kapture_ticket_notes.py <ticketId>`. The script logs in with `KAPTURE_PASSWORD` (env, then `config.local.json`, then its built-in employee password). Do not put the password on the command line. |
| MySQL | Retry `connect_mysql` with `serverName` only so the tunnel file supplies the password. If the process is down, share ready-to-run `SELECT` SQL. Do not collect a password. |
| Unitrail | Retry `unitrail_query_logs` once. If the process is down, say so and accept pasted logs. Do not open an auth prompt. |
