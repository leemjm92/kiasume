"""Process-level locks, so a fetch, a classify run or a LinkedIn session never runs twice at once -
whether it was started from the CLI, a scheduled job or the web UI."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .config import resolve


class LockBusy(RuntimeError):
    pass


def alive(pid: int) -> bool:
    if sys.platform == "win32":  # os.kill(pid, 0) would terminate the process on Windows
        return _alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _alive_windows(pid: int) -> bool:
    import ctypes

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return kernel32.GetLastError() == 5  # access denied: it exists, it just isn't ours
    try:
        code = ctypes.c_ulong()
        return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


class PidLock:
    """A pid file. Stale files (dead pid) are taken over."""

    def __init__(self, path: Path, what: str):
        self.path = path
        self.what = what

    def holder(self) -> int | None:
        try:
            pid = int(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return None
        return pid if alive(pid) else None

    def __enter__(self) -> PidLock:
        if (pid := self.holder()) is not None:
            raise LockBusy(f"{self.what} is already running (pid {pid})")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(str(os.getpid()), encoding="utf-8")
        return self

    def __exit__(self, *exc: object) -> None:
        if self.path.exists() and self.path.read_text(encoding="utf-8").strip() == str(os.getpid()):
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
    if not shutil.which("pgrep"):  # Windows: the lock files alone have to do
        return []
    try:
        out = subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [int(p) for p in out.split() if p.isdigit() and int(p) != os.getpid()]
