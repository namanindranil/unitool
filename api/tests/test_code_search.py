"""Read-only code search for runs: Claude Code no longer has Grep and Glob tools, and the shell stays locked."""
import json
import os
import uuid

import pytest

from tests.conftest import wait_run


@pytest.fixture
def tree(tmp_path, monkeypatch):
    repo, chat, outside = tmp_path / "repo", tmp_path / "chat", tmp_path / "outside"
    (repo / "src" / "report").mkdir(parents=True)
    (repo / ".git").mkdir()
    (repo / "node_modules" / "x").mkdir(parents=True)
    chat.mkdir()
    outside.mkdir()
    (repo / "src" / "report" / "GrnAgeingReport.java").write_text(
        "package report;\n\nclass GrnAgeingReport {\n  double unitCost;\n  void run() {}\n}\n")
    (repo / "src" / "Other.java").write_text("class Other { String grn; }\n")
    (repo / "notes.md").write_text("GRN ageing notes\n")
    (repo / ".git" / "HEAD").write_text("GrnAgeingReport in git internals\n")
    (repo / "node_modules" / "x" / "a.js").write_text("GrnAgeingReport\n")
    (repo / "logo.png").write_bytes(b"\x89PNG\x00\x00GrnAgeingReport")
    (outside / "secret.txt").write_text("GrnAgeingReport password=hunter2\n")
    (repo / "escape").symlink_to(outside, target_is_directory=True)
    monkeypatch.setenv("PLATFORM_READ_ROOTS", os.pathsep.join([str(repo), str(chat)]))
    monkeypatch.chdir(chat)
    return repo, chat, outside


def test_search_finds_code_with_line_numbers_and_context(tree):
    from platform_api.proposals_mcp import search_code
    repo = tree[0]
    out = search_code(r"class \w+Report", glob="*.java")
    assert f"{repo}/src/report/GrnAgeingReport.java:3: class GrnAgeingReport {{" in out
    assert "Other.java" not in out
    out = search_code("unitCost", path=str(repo / "src"), context=1)
    assert ":3- class GrnAgeingReport {" in out and ":4: " in out and ":5- " in out
    assert "GRN ageing notes" in search_code("grn AGEING", ignore_case=True)
    assert search_code("a(b", fixed_string=False).startswith("Not a valid regular expression")
    assert search_code("a(b", fixed_string=True).startswith("No matches")


def test_search_stays_inside_the_runs_folders(tree):
    from platform_api.proposals_mcp import list_files, search_code
    repo, chat, outside = tree
    out = search_code("GrnAgeingReport")
    assert "hunter2" not in out and ".git" not in out and "node_modules" not in out and "logo.png" not in out
    assert "outside the folders" in search_code("x", path=str(outside))
    assert "outside the folders" in search_code("x", path="../outside")
    assert "outside the folders" in search_code("x", path="/etc")
    assert "outside the folders" in search_code("x", path=str(repo / "escape"))       # a link pointing out
    assert "secret.txt" not in list_files()
    files = list_files(glob="*.java")
    assert "GrnAgeingReport.java" in files and "Other.java" in files and "notes.md" not in files


def test_results_are_capped(tree):
    from platform_api.proposals_mcp import search_code
    repo = tree[0]
    (repo / "big.txt").write_text("hit\n" * 500)
    out = search_code("hit", max_results=5)
    assert out.count(": hit") == 5 and "cut off at 5 matches" in out


def test_no_folders_means_no_search(monkeypatch):
    from platform_api.proposals_mcp import list_files, search_code
    monkeypatch.delenv("PLATFORM_READ_ROOTS", raising=False)
    assert search_code("x") == "Code search is not available for this tool."
    assert list_files() == "Code search is not available for this tool."


def test_runs_get_the_search_tools_and_their_folders(client_for, env):
    boss = client_for("boss@unicommerce.com")
    c = client_for(f"code-{uuid.uuid4().hex[:6]}@unicommerce.com")
    tech = next(t for t in boss.get("/api/admin/teams").json() if t["name"] == "Tech")
    boss.patch(f"/api/admin/users/{c.get('/api/me').json()['id']}", json={"teamId": tech["id"]})
    cid = c.post("/api/conversations", json={"skillId": "sonic", "text": "Run on CR-1"}).json()["id"]
    assert wait_run(c, cid)["runs"][-1]["status"] == "done"
    ran = json.loads((env / "argv.jsonl").read_text().strip().splitlines()[-1])
    allowed = ran["argv"][ran["argv"].index("--allowedTools") + 1]
    blocked = ran["argv"][ran["argv"].index("--disallowedTools") + 1]
    assert "mcp__platform__search_code" in allowed and "mcp__platform__list_files" in allowed
    roots = ran["read_roots"].split(os.pathsep)
    assert any(r.endswith("repos/uniware") for r in roots)                       # the tool's code repository
    assert any(r.endswith(f"conversations/{cid}") for r in roots)                # this chat's folder
    assert "Bash(grep" not in allowed and "Bash" not in allowed.split(",")       # the shell stays locked
    assert blocked


def test_jira_reads_through_unitools_server_count_as_read():
    """A ticket read through Unitool's own Atlassian server must count as read, so its facts can be saved."""
    from platform_api.steps import describe, refs
    for prefix in ("mcp__atlassian__", "mcp__claude_ai_Atlassian_MCP__"):
        assert refs(prefix + "getJiraIssue", {"issueIdOrKey": "CR-5968"}) == ["CR-5968"]
        assert refs(prefix + "listJiraIssueComments", {"issueIdOrKey": "CR-5968"}) == ["CR-5968"]
        assert describe(prefix + "getJiraIssue", {"issueIdOrKey": "CR-5968"}, {}) == ("jira", "Read CR-5968")
    assert describe("mcp__atlassian__downloadJiraIssueAttachment", {"attachmentId": "50632"}, {})[1] == \
        "Fetched attachment 50632"
    assert describe("mcp__platform__search_code", {"pattern": "class .*Report"}, {}) == \
        ("code", "Searched code: class .*Report")
