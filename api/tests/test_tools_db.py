"""Tools in the database: the one-time import, versions and their files, and the registry."""
import os


def test_import_follows_the_launch_plan(app):
    from platform_api.db import SessionLocal, Team, TeamTool, ToolRow, ToolVersion
    from tests.conftest import current_tools
    tools = current_tools(app)
    with SessionLocal() as db:
        rows = {r.id: r for r in db.query(ToolRow)}
        teams = {t.id: t.name for t in db.query(Team)}
        grants = {(teams[g.team_id], g.tool_id) for g in db.query(TeamTool)}
        assert teams[rows["oncall"].owner_team_id] == "Tech" and teams[rows["qna"].owner_team_id] == "Tech"
        assert teams[rows["sonic"].owner_team_id] == "Product"
        assert {("Product", "sonic"), ("Tech", "sonic"), ("Tech", "oncall")} <= grants
        assert rows["qna"].everyone and rows["qna"].claude_mode == "org_key"
        assert rows["sonic"].claude_mode == rows["oncall"].claude_mode == "user_login"
        assert all(rows[i].per_user_monthly_cap == 5 and rows[i].tool_monthly_cap == 40 for i in ("qna", "sonic", "oncall"))
        assert not rows["kapture-assistant"].everyone and not any(t == "kapture-assistant" for _, t in grants)
        v = db.get(ToolVersion, rows["oncall"].current_version_id)
        assert v.number == 1 and v.published_at is not None
        assert "debug-oncall/SKILL.md" in v.files and "production-server-debug/SKILL.md" in v.files
    oncall = tools["oncall"]
    assert oncall.version == 1 and oncall.owner_team == "Tech" and oncall.available
    entry = oncall.skills[0].entry
    assert entry.read_text().strip() and not os.access(entry, os.W_OK)          # version files are read-only


def test_import_runs_once(app):
    from platform_api.config import get_settings
    from platform_api.db import SessionLocal
    from platform_api.services.tool_import import import_if_empty
    with SessionLocal() as db:
        assert import_if_empty(db, get_settings()) == 0


def test_registry_sees_changes_without_a_restart(app):
    from platform_api.db import SessionLocal, ToolRow, now
    from tests.conftest import current_tools
    assert current_tools(app)["qna"].model
    with SessionLocal() as db:
        row = db.get(ToolRow, "qna")
        old = row.default_model
        row.default_model, row.updated_at = "claude-sonnet-5-5", now()
        db.commit()
        try:
            assert app.state.registry.get(db)["qna"].model == "claude-sonnet-5-5"
        finally:
            row.default_model, row.updated_at = old, now()
            db.commit()


def test_file_paths_cannot_escape_the_version_folder(tmp_path):
    from dataclasses import replace

    import pytest

    from platform_api.config import get_settings
    from platform_api.db import ToolVersion
    from platform_api.services.tool_registry import materialize
    s = replace(get_settings(), data_dir=tmp_path)
    bad = ToolVersion(tool_id="evil", number=1, manifest={}, files={"../../etc/x": "nope"})
    with pytest.raises(ValueError, match="escapes"):
        materialize(s, bad)


def test_publishing_a_new_version_from_the_files(app, env):
    from platform_api.config import get_settings
    from platform_api.db import SessionLocal, ToolRow, ToolVersion
    from platform_api.services.tool_import import main, publish_from_files
    from tests.conftest import current_tools
    s = get_settings()
    skill = env / "playbooks" / "qna" / "SKILL.md"
    before = skill.read_text()
    with SessionLocal() as db:
        assert publish_from_files(db, s, "qna") is None                 # nothing changed
        row = db.get(ToolRow, "qna")
        mode, cap = row.claude_mode, row.per_user_monthly_cap
    try:
        skill.write_text(before + "\nNew rule.\n")
        assert main(["publish", "qna"]) == 0
        with SessionLocal() as db:
            row = db.get(ToolRow, "qna")
            v = db.get(ToolVersion, row.current_version_id)
            assert v.number >= 2 and "New rule." in v.files["SKILL.md"]
            assert (row.claude_mode, row.per_user_monthly_cap) == (mode, cap)   # settings are kept
        tool = current_tools(app)["qna"]
        assert tool.version == v.number and "New rule." in tool.skills[0].entry.read_text()
    finally:
        skill.write_text(before)
        with SessionLocal() as db:
            publish_from_files(db, s, "qna")
    assert main(["publish", "nope"]) == 1
