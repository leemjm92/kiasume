from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date
from pathlib import Path

from .config import build_client, load_config, resolve
from . import tracker, users
from .locks import LockBusy
from .pipeline import classify_pending, collect, refilter
from .report import render
from .sources import all_sources
from .store import Store


def _store(cfg: dict) -> Store:
    store = Store(resolve(cfg["run"].get("db_path", "data/jobs.db")))
    if summary := users.ensure_admin(cfg, store):
        print(f"(first run with profiles: {summary})", file=sys.stderr)
    return store


def _user(args: argparse.Namespace, cfg: dict) -> str:
    return getattr(args, "user", None) or users.admin_id(cfg)


def cmd_fetch(args: argparse.Namespace, cfg: dict) -> int:
    store = _store(cfg)
    try:
        reports = collect(cfg, store, only=args.source)
    except LockBusy as e:
        print(e)
        return 1
    for name, r in reports.items():
        print(f"{name:12} listed={r.listed} known={r.known} filtered={r.filtered} dup={r.duplicates} "
              f"closed={r.closed} added={r.added} deferred={r.deferred}")
        for e in r.errors:
            print(f"{'':12} ! {e}")
    print("db:", store.counts())
    return 0


def cmd_classify(args: argparse.Namespace, cfg: dict) -> int:
    store = _store(cfg)
    user = _user(args, cfg)
    job_ids = None
    if args.rerank:
        # Postings already ranked, again (after a profile change), as the Employer filter splits them.
        agencies = store.agency_companies()
        job_ids = [r["id"] for r in store.list_postings(user, limit=100_000)
                   if args.rerank == "all" or tracker.is_government(r, agencies) == (args.rerank == "government")]
        print(f"re-ranking {len(job_ids[:args.limit] if args.limit else job_ids)} {args.rerank} postings")
    try:
        rep = classify_pending(cfg, store, user, limit=args.limit, workers=args.workers, job_ids=job_ids,
                               backend=args.backend, model=args.model, effort=args.effort)
    except LockBusy as e:
        print(e)
        return 1
    print(f"classified {rep.done}, failed {len(rep.failed)}")
    for f in rep.failed:
        print("  !", f)
    return 0 if not rep.failed else 1


def cmd_report(args: argparse.Namespace, cfg: dict) -> int:
    store = _store(cfg)
    fits = tuple(args.fits.split(","))
    text = render(store, args.days, fits, _user(args, cfg))
    out = resolve(cfg["run"].get("reports_dir", "data/reports")) / f"{date.today().isoformat()}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)
    print(text)
    print(f"\n(saved to {out})", file=sys.stderr)
    return 0


def cmd_run(args: argparse.Namespace, cfg: dict) -> int:
    cmd_fetch(args, cfg)
    rc = cmd_classify(args, cfg)
    cmd_report(args, cfg)
    return rc


def cmd_health(args: argparse.Namespace, cfg: dict) -> int:
    with build_client(cfg) as client:
        for name, cls in all_sources().items():
            src_cfg = cfg.get("sources", {}).get(name, {})
            if args.source and name not in args.source:
                continue
            state = "enabled" if src_cfg.get("enabled") else "disabled"
            if state == "disabled" and not args.source:
                print(f"{name:12} [disabled] skipped (probe with --source {name})")
                continue
            try:
                status = cls(client, src_cfg).health_check()
            except Exception as e:
                status = f"broken: {e}"
            print(f"{name:12} [{state}] {status}")
    return 0


def cmd_refilter(args: argparse.Namespace, cfg: dict) -> int:
    store = _store(cfg)
    counts = refilter(cfg, store)
    if not counts:
        print("nothing changed under the current rules")
    for src, c in counts.items():
        print(f"{src:12} {c['released']} rejects released (re-processed on next fetch), "
              f"{c['newly_filtered']} pending postings now filtered")
    return 0


def cmd_linkedin_session(args: argparse.Namespace, cfg: dict) -> int:
    from .linkedin_session import LinkedInSession, SessionLock, lock_path

    store = _store(cfg)
    session = LinkedInSession(cfg, store)
    if args.status:
        ok, why = session.ready()
        st = session.state()
        print(json.dumps({"ready": ok, "reason": why, **st}, indent=2))
        return 0
    try:
        with SessionLock(lock_path(cfg)):
            session.run(max_rounds=args.rounds, report=lambda m: print(m, flush=True))
    except RuntimeError as e:
        print(e)
    return 0


LAUNCH_AGENTS = Path.home() / "Library/LaunchAgents"
# launchd jobs: the LinkedIn checker (every 30 min) and the always-on web UI.
SCHEDULED = {
    "linkedin": {"label": "com.jobsfilter.linkedin", "args": ["linkedin-session"], "log": "linkedin-session.log",
                 # Check every 30 min; the command exits at once unless a session is due.
                 "keys": "<key>StartInterval</key><integer>1800</integer>"},
    "ui": {"label": "com.jobsfilter.ui", "args": ["ui"], "log": "ui.log",
           # Start at login, restart if it ever exits (at most every 10s).
           "keys": "<key>RunAtLoad</key><true/>\n  <key>KeepAlive</key><true/>\n"
                   "  <key>ThrottleInterval</key><integer>10</integer>"},
}


def plist_path(name: str) -> Path:
    return LAUNCH_AGENTS / f"{SCHEDULED[name]['label']}.plist"


def render_plist(name: str, uv: str, root: Path, log: Path, path_env: str) -> str:
    job = SCHEDULED[name]
    args = "".join(f"<string>{a}</string>" for a in job["args"])
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{job['label']}</string>
  <key>ProgramArguments</key>
  <array>
    <string>{uv}</string><string>run</string><string>--project</string><string>{root}</string>
    <string>jobs-filter</string>{args}
  </array>
  <key>WorkingDirectory</key><string>{root}</string>
  <!-- launchd's default PATH lacks uv and claude (Rank / Draft need it). -->
  <key>EnvironmentVariables</key>
  <dict><key>PATH</key><string>{path_env}</string></dict>
  {job['keys']}
  <key>StandardOutPath</key><string>{log}</string>
  <key>StandardErrorPath</key><string>{log}</string>
</dict>
</plist>
"""


def cmd_schedule(args: argparse.Namespace, cfg: dict) -> int:
    import shutil
    import subprocess

    from .config import ROOT

    names = [args.only] if args.only else list(SCHEDULED)
    if args.action == "status":
        for name in names:
            path = plist_path(name)
            loaded = subprocess.run(["launchctl", "list", SCHEDULED[name]["label"]],
                                    capture_output=True).returncode == 0
            print(f"{name:9} {path}: {'installed' if path.exists() else 'not installed'}"
                  f"{', loaded' if loaded else ''}")
        return 0
    if args.action == "uninstall":
        for name in names:
            subprocess.run(["launchctl", "unload", str(plist_path(name))], check=False, capture_output=True)
            plist_path(name).unlink(missing_ok=True)
            print(f"{name}: removed")
        return 0
    uv = shutil.which("uv")
    if not uv:
        print("uv not found on PATH")
        return 1
    dirs = [str(Path(t).parent) for t in (uv, shutil.which("claude")) if t]
    path_env = ":".join(dict.fromkeys([*dirs, "/usr/local/bin", "/opt/homebrew/bin", "/usr/bin", "/bin",
                                       "/usr/sbin", "/sbin"]))
    data = resolve(cfg["run"].get("db_path", "data/jobs.db")).parent
    LAUNCH_AGENTS.mkdir(parents=True, exist_ok=True)
    for name in names:
        path, log = plist_path(name), data / SCHEDULED[name]["log"]
        path.write_text(render_plist(name, uv, ROOT, log, path_env))
        subprocess.run(["launchctl", "unload", str(path)], check=False, capture_output=True)
        subprocess.run(["launchctl", "load", str(path)], check=True)
        print(f"{name}: installed {path}; log: {log}")
    if "ui" in names and not (ROOT / "frontend" / "dist").exists():
        print("note: frontend not built yet - run (cd frontend && npm install && npm run build)")
    return 0


def cmd_ui(args: argparse.Namespace, cfg: dict) -> int:
    from .web.server import main as serve

    serve(cfg, args.host, args.port, args.token)
    return 0


def cmd_mark(args: argparse.Namespace, cfg: dict) -> int:
    ok = _store(cfg).set_label(args.job_id, args.label, args.note, _user(args, cfg))
    print("saved" if ok else f"no job {args.job_id!r}")
    return 0 if ok else 1


def cmd_show(args: argparse.Namespace, cfg: dict) -> int:
    row = _store(cfg).get(args.job_id, _user(args, cfg))
    if row is None:
        print(f"no job {args.job_id!r}")
        return 1
    d = dict(row)
    if d.get("payload"):
        d["payload"] = json.loads(d["payload"])
    d["meta"] = json.loads(d["meta"])
    print(json.dumps(d, indent=2, ensure_ascii=False))
    return 0


def cmd_user(args: argparse.Namespace, cfg: dict) -> int:
    import getpass

    store = _store(cfg)
    if args.action == "list":
        for u in store.users():
            st = json.loads(u["settings"] or "{}")
            print(f"{u['id']:16} {u['name']:24} {'admin' if u['is_admin'] else ''}"
                  f"{'' if u['pw_hash'] else ' (no password)'}{'' if users.config_search(u) or st.get('onboarded') else ' (setting up)'}")
        return 0
    if args.action == "invite":
        token = users.new_invite(store, users.admin_id(cfg))
        base = cfg.get("ui", {}).get("public_url", "http://127.0.0.1:18780").rstrip("/")
        print(f"{base}/setup/{token}   (one use, valid 7 days)")
        return 0
    uid = args.id or users.admin_id(cfg)
    if store.user(uid) is None:
        print(f"no user {uid!r}")
        return 1
    password = sys.stdin.readline().rstrip("\n") if args.password_stdin else getpass.getpass(f"new password for {uid}: ")
    if not args.password_stdin and getpass.getpass("again: ") != password:
        print("passwords differ")
        return 1
    try:
        users.check_new_password(password)
    except ValueError as e:
        print(e)
        return 1
    store.set_password_hash(uid, users.hash_password(password))
    print(f"password set for {uid}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="jobs-filter")
    p.add_argument("--config", type=Path)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_fetch_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--source", action="append", choices=list(all_sources()),
                        help="only this source (repeatable)")

    def add_user_arg(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--user", help="whose ranks / marks (default: the admin)")

    def add_classify_args(sp: argparse.ArgumentParser) -> None:
        add_user_arg(sp)
        sp.add_argument("--limit", type=int, help="classify at most N pending postings")
        sp.add_argument("--workers", type=int)
        sp.add_argument("--backend", choices=["claude-cli", "anthropic"])
        sp.add_argument("--model")
        sp.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"])

    def add_report_args(sp: argparse.ArgumentParser) -> None:
        if not any(a.dest == "user" for a in sp._actions):
            add_user_arg(sp)
        sp.add_argument("--days", type=int, default=1, help="include postings classified in the last N days")
        sp.add_argument("--fits", default="strong,maybe")

    sp = sub.add_parser("fetch", help="collect new postings from enabled sources")
    add_fetch_args(sp)
    sp.set_defaults(fn=cmd_fetch)

    sp = sub.add_parser("classify", help="rate pending postings with Claude")
    add_classify_args(sp)
    sp.add_argument("--rerank", choices=["government", "private", "all"],
                    help="rank already-ranked postings again (e.g. after editing your profile)")
    sp.set_defaults(fn=cmd_classify)

    sp = sub.add_parser("report", help="write the markdown digest")
    add_report_args(sp)
    sp.set_defaults(fn=cmd_report)

    sp = sub.add_parser("run", help="fetch + classify + report")
    add_fetch_args(sp)
    add_classify_args(sp)
    add_report_args(sp)
    sp.set_defaults(fn=cmd_run)

    sp = sub.add_parser("health", help="one small probe per source")
    add_fetch_args(sp)
    sp.set_defaults(fn=cmd_health)

    sp = sub.add_parser("refilter", help="re-apply current rules to stored postings (no downloads)")
    sp.set_defaults(fn=cmd_refilter)

    sp = sub.add_parser("linkedin-session",
                        help="LinkedIn rounds 5-10 min apart until nothing new, then wait for tomorrow")
    sp.add_argument("--rounds", type=int, help="stop after N rounds (the session resumes next time)")
    sp.add_argument("--status", action="store_true", help="show session state and exit")
    sp.set_defaults(fn=cmd_linkedin_session)

    sp = sub.add_parser("schedule", help="install/remove the launchd jobs: linkedin-session (every 30 min) "
                                         "and the always-on web UI")
    sp.add_argument("action", choices=["install", "uninstall", "status"])
    sp.add_argument("--only", choices=list(SCHEDULED), help="just this job (default: both)")
    sp.set_defaults(fn=cmd_schedule)

    sp = sub.add_parser("ui", help="web UI for triage, marking, fetch/rank and drafts")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=18780)
    sp.add_argument("--token", help="required when binding beyond localhost (or set JOBS_FILTER_TOKEN)")
    sp.set_defaults(fn=cmd_ui)

    sp = sub.add_parser("mark", help="record your verdict; fed back to the classifier as calibration")
    sp.add_argument("job_id")
    sp.add_argument("label", choices=["applied", "interested", "considering", "not_interested", "irrelevant"])
    sp.add_argument("--note")
    add_user_arg(sp)
    sp.set_defaults(fn=cmd_mark)

    sp = sub.add_parser("show", help="print one stored posting")
    sp.add_argument("job_id")
    add_user_arg(sp)
    sp.set_defaults(fn=cmd_show)

    sp = sub.add_parser("user", help="profiles: list, invite (a one-time setup link), passwd (set a password)")
    sp.add_argument("action", choices=["list", "invite", "passwd"])
    sp.add_argument("id", nargs="?", help="passwd: whose (default: the admin)")
    sp.add_argument("--password-stdin", action="store_true", help="passwd: read the password from stdin")
    sp.set_defaults(fn=cmd_user)

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.INFO if args.verbose else logging.WARNING)
    return args.fn(args, load_config(args.config))


if __name__ == "__main__":
    sys.exit(main())
