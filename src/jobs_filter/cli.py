from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date
from pathlib import Path

from .config import build_client, load_config, resolve
from .locks import LockBusy
from .pipeline import classify_pending, collect, refilter
from .report import render
from .sources import all_sources
from .store import Store


def _store(cfg: dict) -> Store:
    return Store(resolve(cfg["run"].get("db_path", "data/jobs.db")))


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
    try:
        rep = classify_pending(cfg, store, limit=args.limit, workers=args.workers,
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
    text = render(store, args.days, fits)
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


PLIST_LABEL = "com.jobsfilter.linkedin"
PLIST_PATH = Path.home() / "Library/LaunchAgents" / f"{PLIST_LABEL}.plist"


def cmd_schedule(args: argparse.Namespace, cfg: dict) -> int:
    import shutil
    import subprocess

    from .config import ROOT

    if args.action == "status":
        print(f"{PLIST_PATH}: {'installed' if PLIST_PATH.exists() else 'not installed'}")
        return 0
    if args.action == "uninstall":
        subprocess.run(["launchctl", "unload", str(PLIST_PATH)], check=False)
        PLIST_PATH.unlink(missing_ok=True)
        print("removed")
        return 0
    uv = shutil.which("uv")
    if not uv:
        print("uv not found on PATH")
        return 1
    log = resolve(cfg["run"].get("db_path", "data/jobs.db")).parent / "linkedin-session.log"
    PLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
    PLIST_PATH.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{PLIST_LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>{uv}</string><string>run</string><string>--project</string><string>{ROOT}</string>
    <string>jobs-filter</string><string>linkedin-session</string>
  </array>
  <key>WorkingDirectory</key><string>{ROOT}</string>
  <!-- Check every 30 min; the command exits at once unless a session is due. -->
  <key>StartInterval</key><integer>1800</integer>
  <key>StandardOutPath</key><string>{log}</string>
  <key>StandardErrorPath</key><string>{log}</string>
</dict>
</plist>
""")
    subprocess.run(["launchctl", "unload", str(PLIST_PATH)], check=False, capture_output=True)
    subprocess.run(["launchctl", "load", str(PLIST_PATH)], check=True)
    print(f"installed {PLIST_PATH}; log: {log}")
    return 0


def cmd_ui(args: argparse.Namespace, cfg: dict) -> int:
    from .web.server import main as serve

    serve(cfg, args.host, args.port, args.token)
    return 0


def cmd_draft(args: argparse.Namespace, cfg: dict) -> int:
    from .applications import draft_application

    try:
        out = draft_application(cfg, _store(cfg), args.job_id, force=args.force)
    except ValueError as e:
        print(e)
        return 1
    print(f"drafts written to {out}")
    return 0


def cmd_mark(args: argparse.Namespace, cfg: dict) -> int:
    ok = _store(cfg).set_label(args.job_id, args.label, args.note)
    print("saved" if ok else f"no job {args.job_id!r}")
    return 0 if ok else 1


def cmd_show(args: argparse.Namespace, cfg: dict) -> int:
    row = _store(cfg).get(args.job_id)
    if row is None:
        print(f"no job {args.job_id!r}")
        return 1
    d = dict(row)
    if d.get("payload"):
        d["payload"] = json.loads(d["payload"])
    d["meta"] = json.loads(d["meta"])
    print(json.dumps(d, indent=2, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="jobs-filter")
    p.add_argument("--config", type=Path)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_fetch_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--source", action="append", choices=list(all_sources()),
                        help="only this source (repeatable)")

    def add_classify_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--limit", type=int, help="classify at most N pending postings")
        sp.add_argument("--workers", type=int)
        sp.add_argument("--backend", choices=["claude-cli", "anthropic"])
        sp.add_argument("--model")
        sp.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"])

    def add_report_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--days", type=int, default=1, help="include postings classified in the last N days")
        sp.add_argument("--fits", default="strong,maybe")

    sp = sub.add_parser("fetch", help="collect new postings from enabled sources")
    add_fetch_args(sp)
    sp.set_defaults(fn=cmd_fetch)

    sp = sub.add_parser("classify", help="rate pending postings with Claude")
    add_classify_args(sp)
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

    sp = sub.add_parser("schedule", help="install/remove the launchd job that runs linkedin-session")
    sp.add_argument("action", choices=["install", "uninstall", "status"])
    sp.set_defaults(fn=cmd_schedule)

    sp = sub.add_parser("ui", help="web UI for triage, marking, fetch/rank and drafts")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=18780)
    sp.add_argument("--token", help="required when binding beyond localhost (or set JOBS_FILTER_TOKEN)")
    sp.set_defaults(fn=cmd_ui)

    sp = sub.add_parser("draft", help="draft resume edits + cover letter for a posting you marked")
    sp.add_argument("job_id")
    sp.add_argument("--force", action="store_true", help="draft even if not marked applied/interested")
    sp.set_defaults(fn=cmd_draft)

    sp = sub.add_parser("mark", help="record your verdict; fed back to the classifier as calibration")
    sp.add_argument("job_id")
    sp.add_argument("label", choices=["applied", "interested", "not_interested", "irrelevant"])
    sp.add_argument("--note")
    sp.set_defaults(fn=cmd_mark)

    sp = sub.add_parser("show", help="print one stored posting")
    sp.add_argument("job_id")
    sp.set_defaults(fn=cmd_show)

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.INFO if args.verbose else logging.WARNING)
    return args.fn(args, load_config(args.config))


if __name__ == "__main__":
    sys.exit(main())
