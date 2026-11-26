"""Background jobs: the LinkedIn checker (every 30 min) and the always-on web UI.

One backend per OS - launchd agents on macOS, systemd user units on Linux, Task Scheduler tasks on
Windows - behind the same install / uninstall / status / restart commands."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

UI_PORT = 18780  # `kiasume ui`'s default, which the job uses
JOBS = {
    "linkedin": {"args": ["linkedin-session"], "log": "linkedin-session.log"},
    "ui": {"args": ["ui"], "log": "ui.log"},
}


def _run(cmd: list[str], check: bool = False) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, check=check, capture_output=not check, text=True,
                              encoding="locale", errors="replace")  # OS tools print in the locale
    except FileNotFoundError:
        if check:
            raise SystemExit(f"`{cmd[0]}` not found: this OS has no {cmd[0]} for background jobs")
        return subprocess.CompletedProcess(cmd, 127, "", "")


# --- macOS: launchd ---------------------------------------------------------------------------

LAUNCH_AGENTS = Path.home() / "Library/LaunchAgents"
LAUNCHD_KEYS = {
    # Check every 30 min; the command exits at once unless a session is due.
    "linkedin": "<key>StartInterval</key><integer>1800</integer>",
    # Start at login, restart if it ever exits (at most every 10s).
    "ui": "<key>RunAtLoad</key><true/>\n  <key>KeepAlive</key><true/>\n"
          "  <key>ThrottleInterval</key><integer>10</integer>",
}


def label(name: str) -> str:
    return f"com.kiasume.{name}"


def plist_path(name: str) -> Path:
    return LAUNCH_AGENTS / f"{label(name)}.plist"


def render_plist(name: str, uv: str, root: Path, log: Path, path_env: str) -> str:
    args = "".join(f"<string>{escape(a)}</string>" for a in JOBS[name]["args"])
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{label(name)}</string>
  <key>ProgramArguments</key>
  <array>
    <string>{escape(uv)}</string><string>run</string><string>--project</string><string>{escape(str(root))}</string>
    <string>kiasume</string>{args}
  </array>
  <key>WorkingDirectory</key><string>{escape(str(root))}</string>
  <!-- launchd's default PATH lacks uv and claude (Rank / Draft need it). -->
  <key>EnvironmentVariables</key>
  <dict><key>PATH</key><string>{escape(path_env)}</string></dict>
  {LAUNCHD_KEYS[name]}
  <key>StandardOutPath</key><string>{escape(str(log))}</string>
  <key>StandardErrorPath</key><string>{escape(str(log))}</string>
</dict>
</plist>
"""


class Launchd:
    def where(self, name: str) -> Path:
        return plist_path(name)

    def installed(self, name: str) -> bool:
        return plist_path(name).exists()

    def running(self, name: str) -> bool:
        return _run(["launchctl", "list", label(name)]).returncode == 0

    def install(self, name: str, uv: str, root: Path, log: Path, path_env: str) -> None:
        path = plist_path(name)
        LAUNCH_AGENTS.mkdir(parents=True, exist_ok=True)
        path.write_text(render_plist(name, uv, root, log, path_env), encoding="utf-8")
        _run(["launchctl", "unload", str(path)])
        _run(["launchctl", "load", str(path)], check=True)

    def uninstall(self, name: str) -> None:
        _run(["launchctl", "unload", str(plist_path(name))])
        plist_path(name).unlink(missing_ok=True)

    def restart(self, name: str) -> None:
        _run(["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{label(name)}"], check=True)


# --- Linux: systemd user units ----------------------------------------------------------------

SYSTEMD_USER = Path.home() / ".config/systemd/user"


def _q(s: str) -> str:
    """Quote one systemd command-line word."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def render_systemd(name: str, uv: str, root: Path, log: Path, path_env: str) -> dict[str, str]:
    """Unit file name -> contents. The UI is a service that always restarts; the LinkedIn checker
    is a oneshot service fired by a 30-minute timer."""
    cmd = " ".join(_q(a) for a in [uv, "run", "--project", str(root), "kiasume", *JOBS[name]["args"]])
    service = f"""[Unit]
Description=kiasume {name}

[Service]
WorkingDirectory={root}
Environment={_q("PATH=" + path_env)}
ExecStart={cmd}
StandardOutput=append:{log}
StandardError=append:{log}
"""
    if name == "ui":
        return {"kiasume-ui.service": service + "Restart=always\nRestartSec=10\n\n"
                                               "[Install]\nWantedBy=default.target\n"}
    return {"kiasume-linkedin.service": service + "Type=oneshot\n",
            "kiasume-linkedin.timer": """[Unit]
Description=kiasume linkedin, every 30 min

[Timer]
OnActiveSec=1min
OnUnitActiveSec=30min

[Install]
WantedBy=timers.target
"""}


class Systemd:
    unit = {"ui": "kiasume-ui.service", "linkedin": "kiasume-linkedin.timer"}

    def where(self, name: str) -> Path:
        return SYSTEMD_USER / self.unit[name]

    def installed(self, name: str) -> bool:
        return self.where(name).exists()

    def running(self, name: str) -> bool:
        return _run(["systemctl", "--user", "is-active", "--quiet", self.unit[name]]).returncode == 0

    def install(self, name: str, uv: str, root: Path, log: Path, path_env: str) -> None:
        SYSTEMD_USER.mkdir(parents=True, exist_ok=True)
        for file, text in render_systemd(name, uv, root, log, path_env).items():
            (SYSTEMD_USER / file).write_text(text, encoding="utf-8")
        _run(["systemctl", "--user", "daemon-reload"], check=True)
        _run(["systemctl", "--user", "enable", self.unit[name]], check=True)
        _run(["systemctl", "--user", "restart", self.unit[name]], check=True)

    def uninstall(self, name: str) -> None:
        _run(["systemctl", "--user", "disable", "--now", self.unit[name]])
        for file in render_systemd(name, "", Path(), Path(), ""):
            (SYSTEMD_USER / file).unlink(missing_ok=True)
        _run(["systemctl", "--user", "daemon-reload"])

    def restart(self, name: str) -> None:
        _run(["systemctl", "--user", "restart", "kiasume-ui.service" if name == "ui" else self.unit[name]],
             check=True)


# --- Windows: Task Scheduler ------------------------------------------------------------------


def _port_free(port: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def task_name(name: str) -> str:
    return f"\\kiasume\\{name}"


def render_task(name: str, pythonw: str, root: Path, log: Path) -> str:
    """Task Scheduler XML. Runs the project's pythonw.exe (no console window) directly; the
    command writes its own log via --log, since a windowless process has no stdout."""
    args = subprocess.list2cmdline(["-m", "kiasume", "--log", str(log), *JOBS[name]["args"]])
    if name == "ui":  # at logon, restarted if it exits with an error
        user = escape(f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".lstrip("\\"))
        trigger = f"<LogonTrigger><Enabled>true</Enabled><UserId>{user}</UserId></LogonTrigger>"
        extra = "<RestartOnFailure><Interval>PT1M</Interval><Count>999</Count></RestartOnFailure>"
        limit = "PT0S"
    else:  # every 30 min from now; the command exits at once unless a session is due
        start = datetime.now().replace(microsecond=0).isoformat()
        trigger = (f"<TimeTrigger><StartBoundary>{start}</StartBoundary><Enabled>true</Enabled>"
                   "<Repetition><Interval>PT30M</Interval></Repetition></TimeTrigger>")
        extra, limit = "", "PT12H"
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>kiasume {name}</Description></RegistrationInfo>
  <Triggers>{trigger}</Triggers>
  <Principals><Principal id="Author"><LogonType>InteractiveToken</LogonType>
    <RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>{limit}</ExecutionTimeLimit>
    {extra}
  </Settings>
  <Actions Context="Author"><Exec>
    <Command>{escape(pythonw)}</Command>
    <Arguments>{escape(args)}</Arguments>
    <WorkingDirectory>{escape(str(root))}</WorkingDirectory>
  </Exec></Actions>
</Task>
"""


class TaskScheduler:
    def where(self, name: str) -> str:
        return f"Task Scheduler {task_name(name)}"

    def installed(self, name: str) -> bool:
        return _run(["schtasks", "/Query", "/TN", task_name(name)]).returncode == 0

    def running(self, name: str) -> bool:
        out = _run(["schtasks", "/Query", "/TN", task_name(name), "/FO", "LIST"]).stdout or ""
        return "Running" in out

    def install(self, name: str, uv: str, root: Path, log: Path, path_env: str) -> None:
        pythonw = root / ".venv" / "Scripts" / "pythonw.exe"
        if not pythonw.exists():
            raise SystemExit(f"{pythonw} not found - run `uv sync` first")
        xml = log.parent / f"task-{name}.xml"
        xml.write_text(render_task(name, str(pythonw), root, log), encoding="utf-16")
        try:
            self._stop(name)
            _run(["schtasks", "/Create", "/TN", task_name(name), "/XML", str(xml), "/F"], check=True)
        finally:
            xml.unlink(missing_ok=True)
        if name == "ui":  # don't wait for the next logon
            _run(["schtasks", "/Run", "/TN", task_name(name)], check=True)

    def uninstall(self, name: str) -> None:
        self._stop(name)
        _run(["schtasks", "/Delete", "/TN", task_name(name), "/F"])

    def restart(self, name: str) -> None:
        self._stop(name)
        _run(["schtasks", "/Run", "/TN", task_name(name)], check=True)

    def _stop(self, name: str, timeout_s: float = 20) -> None:
        """End the task and wait until it has: /End returns at once, and a UI started while the old
        one still holds the port fails to bind (Task Scheduler retries only a minute later)."""
        _run(["schtasks", "/End", "/TN", task_name(name)])
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline and (self.running(name) or (name == "ui" and not _port_free(UI_PORT))):
            time.sleep(0.5)


def backend() -> Launchd | Systemd | TaskScheduler:
    if sys.platform == "darwin":
        return Launchd()
    if sys.platform == "win32":
        return TaskScheduler()
    return Systemd()


def path_env(uv: str) -> str:
    """PATH for the jobs: launchd and systemd start them without the login shell's PATH."""
    dirs = [str(Path(t).parent) for t in (uv, shutil.which("claude")) if t]
    system = ["/usr/local/bin", "/opt/homebrew/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    return os.pathsep.join(dict.fromkeys([*dirs, *system]))
