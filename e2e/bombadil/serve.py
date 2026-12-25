"""The real UI server on made-up data, for Bombadil: `uv run python e2e/bombadil/serve.py --port 18901`.

Nothing leaves this machine: every outgoing HTTP request is answered here (one job board exists, any
other address is a 404), `claude` is bin/claude, which makes its answers up, and PDFs are drawn here
instead of by a browser. `lock_down` refuses whatever would get past that. Data goes in a new
temporary folder, never in data/. Everyone's password is PASSWORD: alex (the admin, a config.toml
search), kim (their own search settings) and sam (not onboarded yet); `--profiles sam` leaves only sam
on the profile picker, so that a short run is spent on their screens.
"""

from __future__ import annotations

import argparse
import copy
import json
import logging
import os
import random
import shutil
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
# onnxruntime (pymupdf loads it) reports to Microsoft from native code, which lock_down can't see.
os.environ["ORT_DISABLE_TELEMETRY"] = "1"
os.environ["PATH"] = f"{HERE / 'bin'}{os.pathsep}{os.environ['PATH']}"

import httpx  # noqa: E402
import pymupdf  # noqa: E402
import uvicorn  # noqa: E402

from kiasume import config, http, resume, users  # noqa: E402
from kiasume.models import Job  # noqa: E402
from kiasume.store import Store  # noqa: E402
from kiasume.web import server  # noqa: E402
from tests.test_web import RESUME  # noqa: E402

PASSWORD = "bombadil-pass"
COMPANIES = ["Harbour Example", "Northwind", "Lumen Widgets", "Quill & Co", "Ministry of Examples",
             "Averyveryverylongcompanynamewithoutanyspacesinitatallpteltd", "例子科技有限公司", None]
TITLES = ["Data Analyst", "AI Engineer", "Platform Engineer", "Senior Solutions Architect (Contract, 12 months, extendable)",
          "Forward-Deployed-Engineer/Technical-Lead/Principal-Architect/Everything", "Product Manager 100% remote"]


def answer(request: httpx.Request) -> httpx.Response:
    if "board-example" in str(request.url):
        return httpx.Response(200, json={"jobs": []})
    return httpx.Response(404, text="not found", extensions={"reason_phrase": b"Not Found (mocked)"})  # report.py skips these


def draw_pdf(html_text: str, page: str = "a4") -> bytes:
    """Instead of resume.render_pdf, which starts a browser (none here, or one that could fetch things)."""
    doc = pymupdf.open()
    doc.new_page().insert_text((50, 72), f"A made-up PDF of {len(html_text)} characters of HTML")
    return doc.tobytes()


def lock_down() -> None:
    """Refuse every connection or name lookup that isn't this machine, and every program but bin/claude."""
    fake = str(HERE / "bin" / "claude")
    if shutil.which("claude") != fake:
        sys.exit(f"claude is {shutil.which('claude')}, not {fake}")

    def check(event: str, args: tuple[Any, ...]) -> None:
        if event in ("socket.connect", "socket.sendto"):
            host = args[1][0] if isinstance(args[1], tuple) else None  # a path: a local socket
        elif event == "socket.getaddrinfo":
            host = args[0]
        elif event == "subprocess.Popen":
            if args[0] != fake:
                raise RuntimeError(f"serve.py refused to run {args[0]}")
            return
        else:
            return
        if host not in (None, "127.0.0.1", "::1", "localhost"):
            raise RuntimeError(f"serve.py refused a connection to {host}")

    sys.addaudithook(check)


def seed(db: Path, cfg: dict, profiles: list[str]) -> None:
    rng, today = random.Random(7), date.today()
    s = Store(db)
    for uid, name, settings in (
            ("kim", "Kim Ng", {"onboarded": True, "queries": ["data analyst"], "title_include": ["analy", "engineer"],
                               "title_exclude": ["intern"], "companies": [{"name": "Board Example", "ats": "greenhouse", "slug": "board-example"}]}),
            ("sam", "Sam Lim", {"onboarded": False})):
        s.add_user(uid, name, settings=settings)
    for uid in ("alex", "kim", "sam"):
        if uid in profiles:  # the picker shows only profiles with a password
            s.set_password_hash(uid, users.hash_password(PASSWORD))
        d = users.user_dir(cfg, uid)
        d.mkdir(parents=True, exist_ok=True)
        if uid != "sam":
            (d / "resume.json").write_text(json.dumps(RESUME), encoding="utf-8")
            (d / "profile.md").write_text("# Profile\n\nWants platform and data roles.\n", encoding="utf-8")
    sources = ["mcf", "greenhouse", "careers_gov", "linkedin", "lever", "workday"]
    for i in range(45):
        closes = rng.choice([None, None, -5, 0, 3, 12, 60])
        job = Job(source=sources[i % 6], native_id=str(i), url=f"https://jobs.example.invalid/{i}",
                  title=f"{TITLES[i % len(TITLES)]} {i}", company=COMPANIES[i % len(COMPANIES)], location="Singapore",
                  description="Requirements: Python, SQL, 3+ years.\n\n" + "You will build things. " * rng.randint(3, 120),
                  posted_at=(today - timedelta(days=rng.randint(0, 40))).isoformat(),
                  salary_min=5000 if i % 3 else None, salary_max=9000 if i % 3 else None, salary_period="monthly" if i % 3 else None,
                  meta={"closes": (today + timedelta(days=closes)).isoformat()} if closes is not None else {})
        s.insert(job, "new")
        if i >= 40:
            continue  # left to rank
        for uid in ("alex", "kim"):
            score = rng.randint(5, 98)
            s.save_classification(job.id, "claude-cli", "haiku", {
                "summary": "A made-up role.", "reasons": ["Uses Python"], "gaps": ["Kafka"],
                "red_flags": ["Contract"] if i % 5 == 0 else [],
                "role_type": rng.choice(["ai_engineering", "data", "software_engineering", "product_or_management", "other"]),
                "seniority_match": "too_junior", "swe_depth_required": "medium",
                "remote_eligibility": rng.choice(["not_remote", "eligible", "unclear"]), "interest_signals": [],
                "score": score, "fit": "strong" if score >= 75 else "maybe" if score >= 50 else "weak" if score >= 25 else "no"}, "h", uid)
            if i % 6 == 0:
                s.set_label(job.id, "interested", "A note I wrote", uid)
            if i % 7 == 1:
                s.set_label(job.id, "applied", None, uid)
                s.db.execute("UPDATE application_events SET on_date = ? WHERE job_id = ? AND user_id = ?",
                             ((today - timedelta(days=i * 2)).isoformat(), job.id, uid))
                if i % 2:
                    s.add_event(uid, job.id, "interview", (today - timedelta(days=i)).isoformat(), "Panel")
    s.db.commit()
    s.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18901)
    ap.add_argument("--profiles", default="alex,kim,sam", help="who can sign in")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING)

    client = httpx.Client
    http.httpx.Client = lambda **kw: client(**{**kw, "transport": httpx.MockTransport(answer)})
    resume.render_pdf = draw_pdf
    lock_down()
    config.LOCAL_CONFIG = Path("/nonexistent")
    server.other_processes = lambda pattern: []  # don't see a real fetch or rank on this machine
    cfg = copy.deepcopy(config.load_config())
    data = Path(tempfile.mkdtemp(prefix="kiasume-bombadil-"))
    db = data / "jobs.db"
    cfg["run"]["db_path"] = str(db)
    cfg["users"] = {"admin": "alex"}
    cfg["rate_limit"] = {"min_interval_s": 0.01, "jitter_s": 0, "max_retries": 0}  # only ever answered above
    cfg.setdefault("applications", {}).update(resume=str(data / "resume.json"), photo=str(data / "none.png"))
    cfg["classifier"]["profile"] = str(data / "profile.md")
    (data / "resume.json").write_text(json.dumps(RESUME), encoding="utf-8")
    (data / "profile.md").write_text("Wants platform roles.", encoding="utf-8")
    app = server.create_app(cfg)  # creates alex from the files above
    seed(db, cfg, args.profiles.split(","))
    print(f"data in {data}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info", access_log=True,
                timeout_graceful_shutdown=1)  # a browser may still be following a job


if __name__ == "__main__":
    main()
