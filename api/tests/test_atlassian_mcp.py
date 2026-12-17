"""Read-only Atlassian MCP server used inside isolated runs."""
import json

import pytest


@pytest.fixture
def atl(monkeypatch):
    from platform_api import atlassian_mcp as m
    monkeypatch.setenv("ATLASSIAN_EMAIL", "u@unicommerce.com")
    monkeypatch.setenv("ATLASSIAN_TOKEN", "secret-token")
    monkeypatch.setenv("ATLASSIAN_SITE", "https://unicommerce.atlassian.net")
    monkeypatch.delenv("ATLASSIAN_JIRA_BASE", raising=False)
    calls = []

    class Resp:
        def __init__(self, body):
            self.body = body

        def read(self, *_):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    responses = {}

    def urlopen(req, timeout=0):
        calls.append(req)
        for prefix, body in responses.items():
            if req.full_url.startswith(prefix):
                return Resp(body if isinstance(body, bytes) else json.dumps(body).encode())
        raise AssertionError(f"unexpected URL {req.full_url}")

    monkeypatch.setattr(m.urllib.request, "urlopen", urlopen)
    return m, calls, responses


def test_issue_is_summarised_and_only_get_is_used(atl):
    m, calls, responses = atl
    responses["https://unicommerce.atlassian.net/rest/api/3/issue/CR-1"] = {"key": "CR-1", "fields": {
        "summary": "Picklist slow", "status": {"name": "Open"}, "reporter": {"displayName": "Asha"},
        "description": {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Hello"}]}]},
        "attachment": [{"id": "77", "filename": "data.xlsx", "size": 10}]}}
    out = json.loads(m.getJiraIssue("CR-1"))
    assert out["summary"] == "Picklist slow" and out["status"] == "Open" and out["reporter"] == "Asha"
    assert out["description"] == "Hello" and out["attachments"][0]["id"] == "77"
    assert all(c.get_method() == "GET" for c in calls)
    assert calls[0].headers["Authorization"].startswith("Basic ")


def test_bad_input_and_missing_login_are_explained(atl, monkeypatch):
    m, calls, _ = atl
    assert "issue key" in m.getJiraIssue("CR-1; rm -rf /")
    assert "numeric" in m.getConfluenceContent("abc")
    monkeypatch.delenv("ATLASSIAN_TOKEN")
    assert "not connected" in m._safe(m.getJiraIssue)("CR-1")
    assert not calls


@pytest.mark.parametrize("path", ["../secrets/x.txt", "/etc/passwd", "./input/attachments/../x.txt",
                                  "./input/attachments/a/b.txt", "./out/x.txt", "./input/attachments/bad;name"])
def test_attachment_paths_cannot_escape(atl, path):
    m, calls, _ = atl
    assert "must be ./input/attachments" in m.downloadJiraIssueAttachment("77", path)
    assert not calls


def test_attachment_is_saved_into_the_run_folder(atl, tmp_path, monkeypatch):
    m, _, responses = atl
    monkeypatch.chdir(tmp_path)
    responses["https://unicommerce.atlassian.net/rest/api/3/attachment/content/77"] = b"col\n1\n"
    assert "Saved 6 bytes" in m.downloadJiraIssueAttachment("77", "./input/attachments/77-data.csv")
    assert (tmp_path / "input" / "attachments" / "77-data.csv").read_bytes() == b"col\n1\n"


def test_scoped_tokens_use_the_api_gateway_for_confluence(atl, monkeypatch):
    m, calls, responses = atl
    monkeypatch.setenv("ATLASSIAN_JIRA_BASE", "https://api.atlassian.com/ex/jira/cloud-1")
    monkeypatch.setenv("ATLASSIAN_CLOUD_ID", "cloud-1")
    responses["https://api.atlassian.com/ex/confluence/cloud-1/rest/api/search"] = {"results": [
        {"content": {"title": "Picklist design", "id": "42"}, "excerpt": "<b>pick</b>list"}]}
    out = json.loads(m.searchConfluence('text ~ "picklist"'))
    assert out[0]["title"] == "Picklist design" and out[0]["excerpt"] == "picklist"


def test_adf_and_html_to_text():
    from platform_api.atlassian_mcp import adf_to_text, html_to_text
    doc = {"type": "doc", "content": [
        {"type": "paragraph", "content": [{"type": "text", "text": "a"}, {"type": "hardBreak"}, {"type": "text", "text": "b"}]},
        {"type": "bulletList", "content": [{"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "x"}]}]}]}]}
    assert adf_to_text(doc).strip() == "a\nb\n\n- x"
    assert html_to_text("<p>one</p><p>two</p>") == "one\ntwo"
