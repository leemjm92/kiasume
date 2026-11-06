"""Process-level locks, so a fetch, a classify run or a LinkedIn session never runs twice at once -
whether it was started from the CLI, launchd or the web UI."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

from .config import resolve


class LockBusy(RuntimeError):
    pass


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class PidLock:
    """A pid file. Stale files (dead pid) are taken over."""

    def __init__(self, path: Path, what: str):
        self.path = path
        self.what = what

    def holder(self) -> int | None:
        try:
            pid = int(self.path.read_text())
        except (FileNotFoundError, ValueError):
            return None
        return pid if _alive(pid) else None

    def __enter__(self) -> PidLock:
        if (pid := self.holder()) is not None:
            raise LockBusy(f"{self.what} is already running (pid {pid})")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(str(os.getpid()))
        return self

    def __exit__(self, *exc: object) -> None:
        if self.path.exists() and self.path.read_text().strip() == str(os.getpid()):
            self.path.unlink(missing_ok=True)


def lock(cfg: dict[str, Any], name: str, what: str) -> PidLock:
    return PidLock(resolve(cfg["run"].get("db_path", "data/jobs.db")).parent / f"{name}.pid", what)


def classify_lock(cfg: dict[str, Any], user: str) -> PidLock:
    """Per user: two people can rank at the same time, one person can't twice."""
    return lock(cfg, f"classify-{user}", f"ranking for {user}")


def fetch_lock(cfg: dict[str, Any]) -> PidLock:
    return lock(cfg, "fetch", "a fetch")


def other_processes(pattern: str) -> list[int]:
    """Pids (other than ours) whose command line matches `pattern` - catches runs started
    before the lock files existed."""
    try:
        out = subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [int(p) for p in out.split() if p.isdigit() and int(p) != os.getpid()]
