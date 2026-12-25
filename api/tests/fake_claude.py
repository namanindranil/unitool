#!/usr/bin/env python3
"""Stand-in for the claude CLI in tests: records its argv and prints a scripted stream-json turn."""
import json
import os
import sys
from pathlib import Path

argv = sys.argv[1:]
try:
    log = Path.cwd().parents[2] / "argv.jsonl"   # <tmp>/data/conversations/<id> -> <tmp>/argv.jsonl
except IndexError:                               # inside a run container (cwd /work)
    log = Path("/tmp/argv.jsonl")
with open(log, "a") as fh:
    mcp = json.loads(Path(argv[argv.index("--mcp-config") + 1]).read_text()).get("mcpServers", {})
    kap = (mcp.get("kapture") or {}).get("env") or {}
    fh.write(json.dumps({"argv": argv, "cwd": os.getcwd(), "env_has_key": "ANTHROPIC_API_KEY" in os.environ,
                         "key_last4": os.environ.get("ANTHROPIC_API_KEY", "")[-4:],
                         "token_last4": os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "")[-4:],
                         "read_roots": os.environ.get("PLATFORM_READ_ROOTS", ""),
                         "servers": sorted(mcp), "kapture_user": kap.get("KAPTURE_USERNAME"),
                         "kapture_pw": kap.get("KAPTURE_PASSWORD")}) + "\n")
prompt = argv[argv.index("-p") + 1]


def out(ev):
    print(json.dumps(ev), flush=True)


out({"type": "system", "subtype": "init", "session_id": "sess-1"})
out({"type": "assistant", "message": {"content": [
    {"type": "tool_use", "id": "t1", "name": "mcp__claude_ai_Atlassian_MCP__getJiraIssue", "input": {"issueIdOrKey": "CR-1"}}]}})
out({"type": "assistant", "message": {"content": [
    {"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "cat /etc/hosts"}}]}})
out({"type": "user", "message": {"content": [
    {"type": "tool_result", "tool_use_id": "t2", "is_error": True, "content": "PreToolUse:Bash hook error: platform guard: nope"}]}})
if "FAIL" in prompt:
    out({"type": "result", "subtype": "error_during_execution", "is_error": True, "result": "boom", "total_cost_usd": 0.1})
    sys.exit(1)
Path("out").mkdir(exist_ok=True)
Path("out/CR-1-sonic-v1.md").write_text("# CR-1 doc\n")
out({"type": "assistant", "message": {"content": [
    {"type": "tool_use", "id": "t3", "name": "mcp__platform__propose_jira_comment",
     "input": {"issue_key": "CR-1", "body": "**\\[CR solutioning\\] Needs info | Config**\n\n| Q | Owner |\n|---|---|\n| Server? | reporter |"}}]}})
out({"type": "assistant", "message": {"content": [{"type": "text", "text": "Needs info. Draft waiting for approval."}]}})
mult = 2 if "--resume" in argv else 1          # real Claude reports running totals for a resumed session
out({"type": "result", "subtype": "success", "is_error": False, "result": "Needs info. Draft waiting for approval.",
     "session_id": "sess-1", "total_cost_usd": 0.42 * mult, "duration_ms": 61000,
     "modelUsage": {"claude-sonnet-5-5": {"inputTokens": 1000 * mult, "outputTokens": 500 * mult,
                                          "cacheReadInputTokens": 20000 * mult, "cacheCreationInputTokens": 3000 * mult}},
     "usage": {"input_tokens": 1000, "output_tokens": 500, "cache_read_input_tokens": 20000, "cache_creation_input_tokens": 3000}})
