"""Shared code clones. The platform pulls them with its own machine credentials so users need no GitHub access."""
from __future__ import annotations

import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import yaml

from platform_api.config import Settings, subst

_locks: dict[str, threading.Lock] = {}
_last_pull: dict[str, float] = {}


@dataclass(frozen=True)
class Repo:
    name: str
    url: str
    branch: str
    path: Path
    refresh_minutes: int


def load_repos(s: Settings) -> dict[str, Repo]:
    raw = yaml.safe_load(s.repos_file.read_text()) or {}
    return {name: Repo(name=name, url=r["url"], branch=r.get("branch", "main"), path=Path(subst(r["path"], s)),
                       refresh_minutes=int(r.get("refresh_minutes", 10))) for name, r in raw.items()}


def _git(path: Path, *args: str, timeout: int = 900) -> str:
    r = subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def refresh(repo: Repo) -> tuple[str, str | None]:
    """Clone or pull (at most every refresh_minutes). Returns (short sha, warning or None)."""
    lock = _locks.setdefault(repo.name, threading.Lock())
    with lock:
        warning = None
        if not (repo.path / ".git").exists():
            repo.path.parent.mkdir(parents=True, exist_ok=True)
            r = subprocess.run(["git", "clone", "--depth", "1", "-b", repo.branch, repo.url, str(repo.path)],
                               capture_output=True, text=True, timeout=1800)
            if r.returncode != 0:
                raise RuntimeError(f"cannot clone {repo.name}: {r.stderr.strip()[:300]}")
            _last_pull[repo.name] = time.time()
        elif time.time() - _last_pull.get(repo.name, 0) > repo.refresh_minutes * 60:
            try:
                _git(repo.path, "fetch", "--depth", "1", "origin", repo.branch)
                _git(repo.path, "reset", "--hard", "FETCH_HEAD")
                _last_pull[repo.name] = time.time()
            except RuntimeError as exc:
                date = _git(repo.path, "log", "-1", "--format=%cd", "--date=short")
                warning = f"could not pull {repo.name}/{repo.branch} ({str(exc)[:120]}); using the copy from {date}"
        return _git(repo.path, "rev-parse", "--short", "HEAD"), warning


def status(repo: Repo) -> dict:
    if not (repo.path / ".git").exists():
        return {"name": repo.name, "url": repo.url, "branch": repo.branch, "cloned": False}
    try:
        line = _git(repo.path, "log", "-1", "--format=%h|%cd", "--date=short", timeout=20)
        sha, date = line.split("|")
    except RuntimeError:
        sha, date = "?", "?"
    return {"name": repo.name, "url": repo.url, "branch": repo.branch, "cloned": True, "sha": sha, "date": date}
