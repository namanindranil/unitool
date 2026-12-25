"""A chat's own working copy of a code repository, for tools allowed to change code (manifest: code_changes).

- Each chat gets a git worktree of the shared clone at <chat folder>/code/<repo>, on its own branch, so chats never
  touch each other's work or the shared read copy that runs search.
- Branches must start with "cr/" (for example cr/CR-5968-ageing-buckets): never main, master, production or any
  other shared branch.
- The run edits files there with its Edit and Write tools. Unitool itself runs every git command, with fixed
  arguments and no shell, and with git hooks turned off, so repository content can never run code.
- Commits are authored as the person chatting. Pushing needs that person's approval in the chat: the push goes out
  through this machine's git login, never forced, and only if the branch still points at the commit they approved.
"""
from __future__ import annotations

import contextlib
import os
import re
import subprocess  # nosec B404 - fixed argument lists, never a shell
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from platform_api.config import Settings
from platform_api.repos import Repo

BRANCH = re.compile(r"^cr/[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*$")
MAX_DIFF_CHARS = 30_000
GIT_TIMEOUT_S = 120


class GitError(Exception):
    """A git command failed; the message is shown to the run or the person."""


def folder(s: Settings, conversation_id: str, repo: str) -> Path:
    return s.data_dir / "conversations" / conversation_id / "code" / repo


def check_branch(branch: str) -> str:
    branch = branch.strip()
    if len(branch) > 100 or not BRANCH.match(branch) or ".." in branch or branch.endswith((".lock", "/", ".")):
        raise HTTPException(400, "Name the branch cr/<CR key>-<short-name>, for example cr/CR-5968-ageing-buckets: "
                                 "letters, digits, dot, dash and underscore only.")
    return branch


def git(cwd: Path, *args: str, author: tuple[str, str] | None = None, timeout: int = GIT_TIMEOUT_S) -> str:
    """Run one git command. Hooks are off; nothing is read from the terminal."""
    cfg = ["-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", "-c", "core.fsmonitor=false"]
    if author:
        cfg += ["-c", f"user.name={author[0]}", "-c", f"user.email={author[1]}"]
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/bin/false"}
    try:
        out = subprocess.run(["git", *cfg, *args], cwd=cwd, env=env, capture_output=True, text=True,  # noqa: S603,S607
                             timeout=timeout, check=False)  # nosec B603 B607 - fixed arguments, no shell
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"git {args[0]} took longer than {timeout} s") from exc
    if out.returncode != 0:
        raise GitError((out.stderr or out.stdout).strip()[-600:] or f"git {args[0]} failed")
    return out.stdout


def _repo_lock(repo: Repo):
    import threading

    from platform_api import repos as repos_mod
    return repos_mod._locks.setdefault(repo.name, threading.Lock())


def _dirty(path: Path) -> bool:
    return bool(git(path, "status", "--porcelain").strip())


def start_branch(s: Settings, repo: Repo, conversation_id: str, branch: str, base: str = "") -> dict[str, Any]:
    """Create the chat's working copy on a new branch from the latest base (the repo's branch by default), or start
    another new branch in an existing one."""
    branch = check_branch(branch)
    base = (base or repo.branch).strip()
    if not re.fullmatch(r"[A-Za-z0-9._/-]{1,100}", base) or ".." in base:
        raise HTTPException(400, "Not a valid base branch")
    path = folder(s, conversation_id, repo.name)
    with _repo_lock(repo):                       # the pre-run refresh fetches into the same clone
        git(repo.path, "fetch", "--quiet", "--depth", "50", "origin", f"+refs/heads/{base}:refs/remotes/origin/{base}")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        git(repo.path, "worktree", "add", "--quiet", "-b", branch, str(path), f"origin/{base}")
    else:
        if _dirty(path):
            raise GitError("This working copy has uncommitted changes: commit them first.")
        git(path, "switch", "--quiet", "-c", branch, f"origin/{base}")
    return status(path, base)


def switch(s: Settings, repo: Repo, conversation_id: str, branch: str) -> dict[str, Any]:
    path = _existing(s, repo, conversation_id)
    branch = check_branch(branch)
    if _dirty(path):
        raise GitError("This working copy has uncommitted changes: commit them first.")
    git(path, "switch", "--quiet", branch)
    return status(path, repo.branch)


def _existing(s: Settings, repo: Repo, conversation_id: str) -> Path:
    path = folder(s, conversation_id, repo.name)
    if not path.exists():
        raise HTTPException(409, "No working copy yet: start a branch first.")
    return path


def current_branch(path: Path) -> str:
    return git(path, "rev-parse", "--abbrev-ref", "HEAD").strip()


def status(path: Path, base: str) -> dict[str, Any]:
    branch = current_branch(path)
    changes = git(path, "status", "--porcelain").splitlines()
    try:
        commits = git(path, "log", "--oneline", "--no-decorate", f"origin/{base}..HEAD").splitlines()
    except GitError:
        commits = []
    return {"path": str(path), "branch": branch, "base": base, "changes": changes[:200], "commits": commits[:50],
            "head": git(path, "rev-parse", "HEAD").strip()}


def diff(path: Path, base: str, committed: bool = False) -> str:
    """Uncommitted changes, or (committed=True) everything on the branch since the base."""
    args = ["diff", f"origin/{base}...HEAD"] if committed else ["diff", "HEAD"]
    text = git(path, *args, "--stat") + "\n" + git(path, *args)
    return text if len(text) <= MAX_DIFF_CHARS else text[:MAX_DIFF_CHARS] + "\n[cut off: diff a single file with paths]"


def commit(path: Path, message: str, files: list[str], author: tuple[str, str]) -> dict[str, Any]:
    message = message.strip()
    if not message or len(message) > 5000:
        raise HTTPException(400, "Give a commit message (up to 5,000 characters).")
    branch = current_branch(path)
    if not BRANCH.match(branch):
        raise GitError(f"Commits go on a cr/ branch; this working copy is on {branch}.")
    for f in files:
        full = (path / f).resolve()
        if path.resolve() not in full.parents and full != path.resolve():
            raise HTTPException(400, f"{f} is outside the working copy")
    git(path, "add", "--all", "--", *(files or ["."]))
    if not git(path, "diff", "--cached", "--name-only").strip():
        raise GitError("Nothing to commit.")
    git(path, "commit", "--quiet", "-m", message, author=author)
    return {"branch": branch, "head": git(path, "rev-parse", "HEAD").strip(),
            "commit": git(path, "log", "-1", "--oneline", "--no-decorate").strip()}


def push(path: Path, branch: str, sha: str, base: str = "") -> dict[str, Any]:
    """Push exactly the approved commit to the branch. Never forced: GitHub refuses anything that is not a fast
    forward, and the branch name is checked again here."""
    check_branch(branch)
    if current_branch(path) != branch or git(path, "rev-parse", "HEAD").strip() != sha:
        raise GitError("The branch changed after the push was requested. Ask for the push again.")
    git(path, "push", "--porcelain", "origin", f"{sha}:refs/heads/{branch}")
    remote = git(path, "remote", "get-url", "origin").strip()
    return {"branch": branch, "sha": sha, "url": compare_url(remote, base, branch)}


def compare_url(remote: str, base: str, branch: str) -> str:
    """GitHub's compare page: the full diff of the branch against its base, with the Create pull request button."""
    m = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(\.git)?$", remote)
    if not m:
        return ""
    repo = f"https://github.com/{m.group(1)}/{m.group(2)}"
    return f"{repo}/compare/{base}...{branch}" if base else f"{repo}/tree/{branch}"


def remove(s: Settings, repo: Repo, conversation_id: str) -> None:
    """Drop a chat's working copy (retention); its branches stay in the shared clone until pruned."""
    path = folder(s, conversation_id, repo.name)
    if path.exists():
        with contextlib.suppress(GitError):
            git(repo.path, "worktree", "remove", "--force", str(path))
