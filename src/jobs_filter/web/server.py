"""Local web UI: triage and mark postings, watch the LinkedIn session, run fetch / rank, and
draft application materials. Serves the React app in frontend/dist and a JSON API under /api.

    uv run jobs-filter ui                 # http://127.0.0.1:18780

Binds to 127.0.0.1 by default. For the phone, put it behind `tailscale serve` (see README);
binding any other address requires a token (`--token` or JOBS_FILTER_TOKEN).
"""

from __future__ import annotations

import json
import os
import secrets
import uuid
import sys
from collections.abc import Iterator
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import applications, resume, tailor
from ..config import ROOT, load_config, resolve
from ..linkedin_session import STATE_KEY, lock_path
from ..locks import PidLock, classify_lock, fetch_lock, other_processes
from ..pipeline import classify_pending, collect
from ..store import Store
from . import jobs

DIST = ROOT / "frontend" / "dist"
LINKEDIN_HOST = "www.linkedin.com"


class LabelBody(BaseModel):
    id: str
    label: Literal["applied", "interested", "considering", "not_interested", "irrelevant"] | None
    note: str | None = None


class FetchBody(BaseModel):
    sources: list[str] | None = None


class RankBody(BaseModel):
    limit: int | None = None


class DraftBody(BaseModel):
    id: str
    force: bool = False


class ExtraBody(BaseModel):
    id: str
    text: str


class ResumeBody(BaseModel):
    id: str | None = None  # None = the master resume, else that posting's tailored copy
    resume: dict[str, Any]


class ChangeBody(BaseModel):
    id: str
    change_id: str | None = None  # None = every pending change
    action: Literal["accept", "reject"]


class CommentBody(BaseModel):
    id: str
    ref: str = ""
    quote: str = ""
    text: str


class CommentDeleteBody(BaseModel):
    id: str
    comment_id: str


class ReviseBody(BaseModel):
    id: str
    instruction: str = ""


class TailorBody(BaseModel):
    id: str
    force: bool = False


class FileBody(BaseModel):
    id: str
    name: str
    text: str


def create_app(cfg: dict[str, Any] | None = None, token: str | None = None) -> FastAPI:
    cfg = cfg or load_config()
    db_path = resolve(cfg["run"].get("db_path", "data/jobs.db"))
    app = FastAPI(title="jobs-filter")

    if token:
        @app.middleware("http")
        async def require_token(request: Request, call_next):
            if not request.url.path.startswith("/api"):
                return await call_next(request)
            given = (request.headers.get("authorization", "").removeprefix("Bearer ").strip()
                     or request.cookies.get("jf_token") or request.query_params.get("token") or "")
            if not secrets.compare_digest(given, token):
                return JSONResponse({"detail": "missing or wrong token; open the page with ?token=..."}, 401)
            resp = await call_next(request)
            if request.query_params.get("token"):  # first visit from the phone: remember it
                resp.set_cookie("jf_token", token, httponly=True, samesite="strict", max_age=90 * 86400)
            return resp

    def store() -> Iterator[Store]:
        s = Store(db_path, check_same_thread=False)
        try:
            yield s
        finally:
            s.close()

    # -- postings -------------------------------------------------------------

    @app.get("/api/postings")
    def postings(fit: str = "", source: str = "", remote: str = "", label: str = "", unmarked: bool = False,
                 q: str = "", s: Store = Depends(store)) -> list[dict[str, Any]]:
        split = lambda v: [x for x in v.split(",") if x]  # noqa: E731
        out = []
        for r in s.list_postings(split(fit), split(source), split(remote), unmarked, split(label), q or None):
            p = json.loads(r["payload"])
            out.append({
                "id": r["id"], "source": r["source"], "url": r["url"], "title": r["title"], "company": r["company"],
                "location": r["location"], "posted_at": r["posted_at"], "first_seen": r["first_seen"],
                "salary": _salary(r), "fit": r["fit"], "score": r["score"], "role_type": p.get("role_type"),
                "remote": p.get("remote_eligibility"), "summary": p.get("summary"),
                "label": r["user_label"], "note": r["user_note"],
            })
        return out

    @app.get("/api/posting")
    def posting(id: str, s: Store = Depends(store)) -> dict[str, Any]:
        r = s.get(id)
        if r is None:
            raise HTTPException(404, f"no posting {id}")
        d = dict(r)
        d["meta"] = json.loads(d["meta"] or "{}")
        d["payload"] = json.loads(d["payload"]) if d.get("payload") else None
        d["salary"] = _salary(r)
        d["also_posted_at"] = s.alt_urls(id)
        d["application"] = sorted(applications.list_files(cfg, id))
        d["can_draft"] = r["user_label"] in applications.ELIGIBLE_LABELS
        d["additional_info"] = applications.load_extra(cfg, id)
        d["tailored_resume"] = applications.tailored_path(cfg, id).exists()
        d["pending_changes"] = len(applications.load_changes(cfg, id))
        return d

    @app.post("/api/label")
    def label(body: LabelBody, s: Store = Depends(store)) -> dict[str, Any]:
        if not s.set_label(body.id, body.label, body.note or None):
            raise HTTPException(404, f"no posting {body.id}")
        return {"id": body.id, "label": body.label, "note": body.note}

    @app.get("/api/facets")
    def facets(s: Store = Depends(store)) -> dict[str, Any]:
        return s.facets()

    # -- status -----------------------------------------------------------------

    @app.get("/api/status")
    def status(s: Store = Depends(store)) -> dict[str, Any]:
        counts = s.counts()
        cooldown = s.active_cooldowns().get(LINKEDIN_HOST)
        session_pid = PidLock(lock_path(cfg), "linkedin session").holder()
        log_file = lock_path(cfg).parent / "linkedin-session.log"
        tail = log_file.read_text().strip().splitlines()[-4:] if log_file.exists() else []
        return {
            "counts": counts,
            "pending": counts.get("new", 0),
            "last_runs": s.source_runs(),
            "linkedin": {
                "enabled": bool(cfg["sources"].get("linkedin", {}).get("enabled")),
                "state": s.get_state(STATE_KEY) or {},
                "queue": len(s.rows_with_status("pending_detail", source="linkedin")),
                "running_pid": session_pid,
                "cooldown": {"until": cooldown[0], "reason": cooldown[1]} if cooldown else None,
                "log_tail": tail,
            },
            "fetch": _busy("fetch", fetch_lock(cfg), r"jobs-filter (fetch|run)( |$)"),
            "classify": _busy("rank", classify_lock(cfg), r"jobs-filter (classify|run)( |$)"),
        }

    # -- jobs: fetch / rank / draft ---------------------------------------------------

    @app.post("/api/fetch")
    def fetch(body: FetchBody) -> dict[str, Any]:
        _refuse_if_busy("fetch", fetch_lock(cfg), r"jobs-filter (fetch|run)( |$)")
        enabled = [n for n, c in cfg["sources"].items() if c.get("enabled") and not c.get("session")]
        names = body.sources or enabled

        def run(job: jobs.Job) -> Any:
            job.total = len(names)
            st = Store(db_path)
            finished = 0

            def emit(e: dict[str, Any]) -> None:
                nonlocal finished
                if e["type"] == "source_done":
                    finished += 1
                job.emit({**e, "done": finished, "total": len(names)})

            try:
                reports = collect(cfg, st, only=body.sources, on_event=emit, should_stop=job.cancelled)
            finally:
                st.close()
            return {k: v.__dict__ for k, v in reports.items()}

        return jobs.start_job("fetch", run, meta={"sources": names}).snapshot(include_items=False)

    @app.post("/api/rank")
    def rank(body: RankBody) -> dict[str, Any]:
        _refuse_if_busy("rank", classify_lock(cfg), r"jobs-filter (classify|run)( |$)")

        def run(job: jobs.Job) -> Any:
            st = Store(db_path)
            try:
                rep = classify_pending(cfg, st, limit=body.limit, on_event=job.emit, should_stop=job.cancelled)
            finally:
                st.close()
            return {"done": rep.done, "failed": rep.failed}

        return jobs.start_job("rank", run, meta={"limit": body.limit}).snapshot(include_items=False)

    @app.post("/api/draft")
    def draft(body: DraftBody, s: Store = Depends(store)) -> dict[str, Any]:
        if (existing := jobs.running("draft", body.id)) is not None:
            return existing.snapshot(include_items=False)
        if jobs.running("revise", body.id) is not None:
            raise HTTPException(409, "Claude is still revising this application; wait for it to finish")
        r = s.get(body.id)
        if r is None:
            raise HTTPException(404, f"no posting {body.id}")
        if not body.force and r["user_label"] not in applications.ELIGIBLE_LABELS:
            raise HTTPException(409, "mark the posting applied or interested before drafting")

        def run(job: jobs.Job) -> Any:
            job.emit({"type": "start", "done": 0, "total": 1,
                      "model": cfg.get("applications", {}).get("model", "claude-opus-5-5")})
            st = Store(db_path)
            try:
                out = applications.draft_application(cfg, st, body.id, force=body.force)
            finally:
                st.close()
            job.emit({"type": "drafted", "done": 1, "total": 1, "files": sorted(applications.list_files(cfg, body.id))})
            return str(out)

        return jobs.start_job("draft", run, meta={"key": body.id}).snapshot(include_items=False)

    @app.post("/api/revise")
    def revise(body: ReviseBody, s: Store = Depends(store)) -> dict[str, Any]:
        if (existing := jobs.running("revise", body.id)) is not None:
            return existing.snapshot(include_items=False)
        if jobs.running("draft", body.id) is not None:
            raise HTTPException(409, "a draft is still running for this posting; wait for it to finish")
        if s.get(body.id) is None:
            raise HTTPException(404, f"no posting {body.id}")
        if not applications.load_comments(cfg, body.id) and not body.instruction.strip():
            raise HTTPException(400, "add a comment or an instruction first")

        def run(job: jobs.Job) -> Any:
            job.emit({"type": "start", "done": 0, "total": 1})
            st = Store(db_path)
            try:
                out = applications.revise_application(cfg, st, body.id, body.instruction)
            finally:
                st.close()
            job.emit({"type": "revised", "done": 1, "total": 1, **out})
            return out

        return jobs.start_job("revise", run, meta={"key": body.id}).snapshot(include_items=False)

    # -- review: proposed resume changes, comments, the conversation ---------------------------

    def review_state(id: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
        try:
            working = applications.working_copy(cfg, id)
        except FileNotFoundError as e:
            raise HTTPException(404, f"no resume at {resume.master_path(cfg)}; put your Reactive Resume "
                                     "JSON export there") from e
        return working, applications.load_changes(cfg, id), applications.load_comments(cfg, id)

    @app.get("/api/application/review")
    def review(id: str) -> dict[str, Any]:
        working, changes, comments = review_state(id)
        _, applied = tailor.proposed(working, changes)
        session = applications.load_session(cfg, id)
        return {
            "changes": [{k: c.get(k) for k in ("id", "ref", "action", "field", "original", "text", "risk", "why",
                                                "unbacked")}
                        | {"label": tailor.label(c, working), "applies": applied[c["id"]]} for c in changes],
            "comments": comments,
            "turns": session.get("turns", []) if session else [],
            "session": bool(session),
            "tailored": applications.tailored_path(cfg, id).exists(),
        }

    @app.get("/api/application/review/html", response_class=Response)
    def review_html(id: str, page: str = "a4") -> Response:
        if page not in resume.PAGES:
            raise HTTPException(400, f"page must be one of {resume.PAGES}")
        working, changes, comments = review_state(id)
        prop, marks = tailor.review_marks(working, changes, comments)
        return Response(resume.render_html(prop, page, resume.photo_path(cfg), marks), media_type="text/html")

    @app.post("/api/application/change")
    def change(body: ChangeBody) -> dict[str, Any]:
        working, changes, _ = review_state(body.id)
        targets = [c for c in changes if body.change_id in (None, c["id"])]
        if body.change_id and not targets:
            raise HTTPException(404, "no such change (refresh the page)")
        skipped = []
        if body.action == "accept":
            for c in targets:
                try:
                    working = tailor.accept(working, [c], c["id"])
                except ValueError as e:
                    if body.change_id:
                        raise HTTPException(409, str(e)) from e
                    skipped.append(c["id"])
            resume.save(applications.tailored_path(cfg, body.id), working)
        done = {c["id"] for c in targets} - set(skipped)
        applications.save_changes(cfg, body.id, [c for c in changes if c["id"] not in done])
        return {"done": len(done), "skipped": len(skipped)}

    @app.post("/api/application/comment")
    def comment(body: CommentBody) -> dict[str, Any]:
        if not body.text.strip():
            raise HTTPException(400, "empty comment")
        comments = applications.load_comments(cfg, body.id)
        new = {"id": uuid.uuid4().hex[:8], "ref": body.ref, "quote": body.quote[:500], "text": body.text.strip()}
        applications.save_comments(cfg, body.id, [*comments, new])
        return new

    @app.post("/api/application/comment/delete")
    def delete_comment(body: CommentDeleteBody) -> dict[str, Any]:
        comments = applications.load_comments(cfg, body.id)
        applications.save_comments(cfg, body.id, [c for c in comments if c["id"] != body.comment_id])
        return {"deleted": body.comment_id}

    # -- application files ---------------------------------------------------------

    @app.get("/api/application")
    def application(id: str) -> dict[str, str]:
        return applications.list_files(cfg, id)

    @app.post("/api/application/save")
    def save(body: FileBody) -> dict[str, Any]:
        try:
            applications.save_file(cfg, body.id, body.name, body.text)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"saved": body.name}

    @app.post("/api/application/extra")
    def save_extra(body: ExtraBody, s: Store = Depends(store)) -> dict[str, Any]:
        # Only stored; the next Draft / Redraft press picks it up.
        if s.get(body.id) is None:
            raise HTTPException(404, f"no posting {body.id}")
        applications.save_extra(cfg, body.id, body.text)
        return {"saved": True}

    @app.get("/api/application/download")
    def download(id: str, name: str) -> Response:
        files = applications.list_files(cfg, id)
        if name not in files:
            raise HTTPException(404, f"no {name} for {id}")
        return PlainTextResponse(files[name], media_type="text/markdown",
                                 headers={"Content-Disposition": f'attachment; filename="{name}"'})

    # -- resume: the master (data/resume.json) and per-posting tailored copies ---------------------

    def resume_file(id: str | None) -> Any:
        return resume.master_path(cfg) if not id else applications.tailored_path(cfg, id)

    def load_resume(id: str | None) -> dict[str, Any]:
        path = resume_file(id)
        if not path.exists():
            raise HTTPException(404, f"no tailored resume for {id}" if id else
                                f"no resume at {path}; put your Reactive Resume JSON export there")
        return resume.load(path)

    @app.get("/api/resume")
    def get_resume(id: str | None = None) -> dict[str, Any]:
        return load_resume(id)

    @app.post("/api/resume/save")
    def save_resume(body: ResumeBody, s: Store = Depends(store)) -> dict[str, Any]:
        if body.id and s.get(body.id) is None:
            raise HTTPException(404, f"no posting {body.id}")
        try:
            resume.save(resume_file(body.id), body.resume)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"saved": True}

    @app.post("/api/resume/tailor")
    def start_tailored(body: TailorBody, s: Store = Depends(store)) -> dict[str, Any]:
        """Start a tailored copy for a posting from the master, by hand (no model involved)."""
        if s.get(body.id) is None:
            raise HTTPException(404, f"no posting {body.id}")
        if resume_file(body.id).exists() and not body.force:
            raise HTTPException(409, "this posting already has a tailored resume")
        resume.save(resume_file(body.id), load_resume(None))
        return {"saved": True}

    @app.get("/api/resume/html", response_class=Response)
    def resume_html(id: str | None = None, page: str = "a4") -> Response:
        if page not in resume.PAGES:
            raise HTTPException(400, f"page must be one of {resume.PAGES}")
        return Response(resume.render_html(load_resume(id), page, resume.photo_path(cfg)), media_type="text/html")

    @app.get("/api/resume/pdf", response_class=Response)
    def resume_pdf(id: str | None = None, page: str = "a4", s: Store = Depends(store)) -> Response:
        if page not in resume.PAGES:
            raise HTTPException(400, f"page must be one of {resume.PAGES}")
        data = load_resume(id)
        row = s.get(id) if id else None
        pdf = resume.render_pdf(resume.render_html(data, page, resume.photo_path(cfg)), page)
        name = resume.pdf_name(data, row["company"] if row else None)
        return Response(pdf, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    app.include_router(jobs.router, prefix="/api/jobs")

    # -- the React app ----------------------------------------------------------------

    if DIST.exists():
        app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            f = DIST / path
            return FileResponse(f if path and f.is_file() and DIST in f.resolve().parents else DIST / "index.html")
    else:
        @app.get("/", include_in_schema=False)
        def no_build() -> PlainTextResponse:
            return PlainTextResponse("Frontend not built. Run: (cd frontend && npm install && npm run build)")

    return app


def _salary(r: Any) -> str | None:
    if not r["salary_max"]:
        return None
    low = f"{r['salary_min']:,.0f}" if r["salary_min"] else "?"
    return f"{low}-{r['salary_max']:,.0f}{'/mo' if r['salary_period'] == 'monthly' else ''}"


def _busy(kind: str, lock: PidLock, pattern: str) -> dict[str, Any]:
    job = jobs.running(kind)
    pid = lock.holder()
    others = [] if job or pid else other_processes(pattern)
    return {"running": bool(job or pid or others), "job_id": job.id if job else None,
            "pid": pid or (others[0] if others else None),
            "where": "ui" if job else ("cli" if pid or others else None)}


def _refuse_if_busy(kind: str, lock: PidLock, pattern: str) -> None:
    b = _busy(kind, lock, pattern)
    if b["running"]:
        where = "in this UI" if b["where"] == "ui" else f"from the command line (pid {b['pid']})"
        raise HTTPException(409, f"{kind} is already running {where}; wait for it to finish")


def main(cfg: dict[str, Any], host: str, port: int, token: str | None) -> None:
    import uvicorn

    token = token or os.environ.get("JOBS_FILTER_TOKEN")
    if host not in ("127.0.0.1", "localhost", "::1") and not token:
        raise SystemExit("binding beyond localhost needs a token: --token or JOBS_FILTER_TOKEN "
                         "(or keep 127.0.0.1 and use `tailscale serve`)")
    # Under launchd (stdout is data/ui.log) skip per-request lines: the UI polls /api/status.
    uvicorn.run(create_app(cfg, token=token), host=host, port=port, log_level="info",
                access_log=sys.stdout.isatty())

