"""Local web UI: profiles, triage and marking, the LinkedIn session, fetch / rank, applications
and resumes. Serves the React app in frontend/dist and a JSON API under /api.

    uv run kiasume ui                 # http://127.0.0.1:18780

Binds to 127.0.0.1 by default. For the phone, put it behind `tailscale serve` (see README);
binding any other address requires a token (`--token` or KIASUME_TOKEN).

Every /api route except /api/auth/* needs a login cookie (see users.py). Postings and fetching
are shared; ranks, marks, resumes and applications belong to the logged-in user.
"""

from __future__ import annotations

import base64
import datetime
import functools
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import applications, capture_import, manual, onboard, resume, tailor, tracker, users
from ..config import ROOT, load_config, resolve
from ..linkedin_session import STATE_KEY, lock_path
from ..locks import PidLock, classify_lock, fetch_lock, other_processes
from ..pipeline import classify_one, classify_pending, collect
from ..store import Store
from . import jobs

DIST = ROOT / "frontend" / "dist"
LINKEDIN_HOST = "www.linkedin.com"
COOKIE = "jf_session"
MAX_PDF_BYTES = 10 * 1024 * 1024


class LabelBody(BaseModel):
    id: str
    label: Literal["applied", "interested", "considering", "not_interested", "irrelevant"] | None
    note: str | None = None  # None keeps the saved note, "" clears it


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


class DocBody(BaseModel):
    id: str
    doc: Literal["cover-letter", "answers"]
    action: Literal["accept", "reject"]


class QuestionsBody(BaseModel):
    id: str
    questions: list[str]


class StyleNoteBody(BaseModel):
    id: str
    note_id: str
    action: Literal["accept", "dismiss"]
    note: str | None = None  # accept: the note as edited


class ReviseBody(BaseModel):
    id: str
    instruction: str = ""


class DiscardBody(BaseModel):
    id: str
    mode: Literal["all", "resume"]


class TailorBody(BaseModel):
    id: str
    force: bool = False


class FileBody(BaseModel):
    id: str
    name: str
    text: str


Stage = Literal["applied", "acknowledged", "assessment", "interview", "offer", "accepted", "declined", "rejected",
                "withdrawn"]


class EventBody(BaseModel):
    id: str
    stage: Stage
    on_date: datetime.date | None = None  # default today
    note: str | None = None


class EventEditBody(BaseModel):
    event_id: int
    stage: Stage | None = None
    on_date: datetime.date | None = None
    note: str | None = None


class EventDeleteBody(BaseModel):
    event_id: int


class AppliedBody(BaseModel):
    id: str
    on_date: datetime.date | None = None  # default today
    note: str | None = None
    resume: Literal["tailored", "master"] = "master"
    cover: Literal["drafted", "upload", "none"] = "none"
    cover_pdf_base64: str | None = None  # cover == "upload"


class ManualBody(BaseModel):
    url: str = ""
    text: str = ""
    fetch: bool = True  # False from the browser extension: the text is the page, don't fetch the link


class CaptureImportBody(BaseModel):
    zip_base64: str


class LoginBody(BaseModel):
    id: str
    password: str


class SetupBody(BaseModel):
    token: str
    name: str
    password: str


class PasswordBody(BaseModel):
    current: str = ""
    new: str


class Company(BaseModel):
    name: str
    ats: Literal["greenhouse", "lever", "ashby"]
    slug: str


class SettingsBody(BaseModel):
    name: str | None = None
    profile: str | None = None
    queries: list[str] | None = None
    title_include: list[str] | None = None
    title_exclude: list[str] | None = None
    companies: list[Company] | None = None
    onboarded: bool | None = None


class SuggestBody(BaseModel):
    answers: dict[str, str]


class UploadBody(BaseModel):
    pdf_base64: str


class CheckCompanyBody(BaseModel):
    name: str
    slug: str
    ats: str = "unknown"


@dataclass
class Me:
    id: str
    row: sqlite3.Row
    cfg: dict[str, Any]  # users.for_user: this user's resume, profile and application folder

    @property
    def is_admin(self) -> bool:
        return bool(self.row["is_admin"])


def one_at_a_time(route: Callable[..., Any]) -> Callable[..., Any]:
    """For routes that read files or settings, change them and write them back (see resume.LOCK)."""
    @functools.wraps(route)
    def locked(*args: Any, **kwargs: Any) -> Any:
        with resume.LOCK:
            return route(*args, **kwargs)
    return locked


def create_app(cfg: dict[str, Any] | None = None, token: str | None = None) -> FastAPI:
    cfg = cfg or load_config()
    db_path = resolve(cfg["run"].get("db_path", "data/jobs.db"))
    app = FastAPI(title="kiasume")
    boot = Store(db_path)
    try:
        if summary := users.ensure_admin(cfg, boot):
            print(f"kiasume: {summary}", flush=True)
    finally:
        boot.close()

    @app.exception_handler(resume.NoChrome)
    def no_chrome(_: Request, e: resume.NoChrome) -> JSONResponse:
        return JSONResponse({"detail": str(e)}, 503)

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

    def me(request: Request, s: Store = Depends(store)) -> Me:
        user = users.session_user(cfg, s, request.cookies.get(COOKIE))
        if user is None:
            raise HTTPException(401, "log in first")
        return Me(user["id"], user, users.for_user(cfg, user["id"]))

    def admin(m: Me = Depends(me)) -> Me:
        if not m.is_admin:
            raise HTTPException(403, "only the admin can do that")
        return m

    def log_in(request: Request, resp: Response, user: sqlite3.Row) -> None:
        resp.set_cookie(COOKIE, users.session_token(cfg, user), max_age=users.SESSION_DAYS * 86400, httponly=True,
                        samesite="lax", secure=request.url.scheme == "https")

    def who(user: sqlite3.Row) -> dict[str, Any]:
        settings = json.loads(user["settings"] or "{}")
        return {"id": user["id"], "name": user["name"], "is_admin": bool(user["is_admin"]),
                "onboarded": bool(users.config_search(user) or settings.get("onboarded"))}

    # -- auth: profiles, login, setup links, resets ------------------------------------------------

    @app.get("/api/auth/profiles")
    def profiles(s: Store = Depends(store)) -> list[dict[str, Any]]:
        return [{"id": u["id"], "name": u["name"], "is_admin": bool(u["is_admin"]), "has_password": bool(u["pw_hash"])}
                for u in s.users()]

    @app.get("/api/auth/me")
    def whoami(m: Me = Depends(me)) -> dict[str, Any]:
        return who(m.row)

    @app.post("/api/auth/login")
    def login(body: LoginBody, request: Request, s: Store = Depends(store)) -> Response:
        user = s.user(body.id)
        if user is None or not users.verify_password(body.password, user["pw_hash"]):
            time.sleep(1)  # slows guessing; the UI is tailnet-only anyway
            raise HTTPException(401, "wrong password" if user and user["pw_hash"] else
                                "no password set yet" if user else "no such profile")
        resp = JSONResponse(who(user))
        log_in(request, resp, user)
        return resp

    @app.post("/api/auth/logout")
    def logout() -> Response:
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(COOKIE)
        return resp

    @app.post("/api/auth/reset")
    def reset(body: LoginBody, request: Request, s: Store = Depends(store)) -> Response:
        """Forgot password: anyone can set a new one for a non-admin profile (your choice: the UI is
        tailnet-only). The admin's password is reset from the command line only."""
        user = s.user(body.id)
        if user is None:
            raise HTTPException(404, "no such profile")
        if user["is_admin"]:
            raise HTTPException(403, "the admin password is reset on the host machine: uv run kiasume user passwd "
                                     f"{user['id']}")
        try:
            users.check_new_password(body.password)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        s.set_password_hash(user["id"], users.hash_password(body.password))
        user = s.user(user["id"])
        resp = JSONResponse(who(user))
        log_in(request, resp, user)
        return resp

    @app.get("/api/auth/invite")
    def invite_status(token: str, s: Store = Depends(store)) -> dict[str, Any]:
        return {"valid": s.invite(users.invite_hash(token)) is not None}

    @app.post("/api/auth/setup")
    def setup(body: SetupBody, request: Request, s: Store = Depends(store)) -> Response:
        inv = s.invite(users.invite_hash(body.token))
        if inv is None:
            raise HTTPException(410, "this setup link was used or has expired; ask for a new one")
        name = body.name.strip()
        if not name:
            raise HTTPException(400, "enter your name")
        try:
            users.check_new_password(body.password)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        base = users.slug(name)
        uid, n = base, 1
        while s.user(uid) is not None:
            n += 1
            uid = f"{base}-{n}"
        s.add_user(uid, name, settings={"onboarded": False})
        s.set_password_hash(uid, users.hash_password(body.password))
        s.use_invite(inv["token_hash"], uid)
        users.user_dir(cfg, uid).mkdir(parents=True, exist_ok=True)
        user = s.user(uid)
        resp = JSONResponse(who(user))
        log_in(request, resp, user)
        return resp

    # -- admin ----------------------------------------------------------------------------------

    @app.get("/api/admin/users")
    def list_users(_: Me = Depends(admin), s: Store = Depends(store)) -> list[dict[str, Any]]:
        return [{**who(u), "created_at": u["created_at"], "has_password": bool(u["pw_hash"])} for u in s.users()]

    @app.post("/api/admin/invite")
    def make_invite(m: Me = Depends(admin), s: Store = Depends(store)) -> dict[str, Any]:
        return {"path": f"/setup/{users.new_invite(s, m.id)}", "days": 7}

    # -- your settings -----------------------------------------------------------------------------

    def profile_path(m: Me) -> Path:
        return Path(m.cfg["classifier"]["profile"])

    @app.get("/api/me/settings")
    def get_settings(m: Me = Depends(me), s: Store = Depends(store)) -> dict[str, Any]:
        st = s.user_settings(m.id)
        path = profile_path(m)
        out = {**who(m.row), "profile": path.read_text(encoding="utf-8") if path.exists() else "",
               "queries": st.get("queries", []), "title_include": st.get("title_include", []),
               "title_exclude": st.get("title_exclude", []), "companies": st.get("companies", []),
               "has_resume": Path(m.cfg["applications"]["resume"]).exists()}
        if users.config_search(m.row):  # yours live in config.toml
            src = cfg.get("sources", {})
            out["config"] = {"mcf": src.get("mcf", {}).get("queries", []),
                             "workday": src.get("workday", {}).get("queries", []),
                             "linkedin": src.get("linkedin", {}).get("queries", []),
                             "title_exclude": cfg.get("filters", {}).get("title_exclude", [])}
        return out

    @app.post("/api/me/settings")
    @one_at_a_time
    def save_settings(body: SettingsBody, m: Me = Depends(me), s: Store = Depends(store)) -> dict[str, Any]:
        if body.name is not None:  # the display name; the id (and folder) stays
            if not (name := " ".join(body.name.split())):
                raise HTTPException(400, "enter your name")
            s.set_user_name(m.id, name[:80])
        if body.profile is not None:
            path = profile_path(m)
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():
                path.with_name("profile.bak.md").write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
            path.write_text(body.profile.strip() + "\n", encoding="utf-8")
        st = s.user_settings(m.id)
        clean = lambda xs: list(dict.fromkeys(x.strip() for x in xs if x.strip()))  # noqa: E731
        for key in ("queries", "title_include", "title_exclude"):
            if (val := getattr(body, key)) is not None:
                if users.config_search(m.row):
                    raise HTTPException(400, "your search terms and filters live in config.toml")
                st[key] = clean(val)
        if body.companies is not None:
            st["companies"] = [c.model_dump() | {"slug": c.slug.strip().lower()} for c in body.companies]
        if body.onboarded is not None:
            if body.onboarded and not profile_path(m).exists():
                raise HTTPException(400, "write your profile first")
            st["onboarded"] = body.onboarded
        s.set_user_settings(m.id, st)
        return {"saved": True}

    @app.post("/api/me/password")
    def change_password(body: PasswordBody, request: Request, m: Me = Depends(me), s: Store = Depends(store)) -> Response:
        if m.is_admin:
            raise HTTPException(403, f"change the admin password on the host machine: uv run kiasume user passwd {m.id}")
        if not users.verify_password(body.current, m.row["pw_hash"]):
            raise HTTPException(400, "current password is wrong")
        try:
            users.check_new_password(body.new)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        s.set_password_hash(m.id, users.hash_password(body.new))
        resp = JSONResponse({"saved": True})
        log_in(request, resp, s.user(m.id))  # the old cookie stops working; this one replaces it
        return resp

    # -- onboarding: PDF -> resume, then profile and search suggestions ------------------------------

    @app.post("/api/onboarding/resume")
    def upload_resume(body: UploadBody, m: Me = Depends(me)) -> dict[str, Any]:
        try:
            pdf = base64.b64decode(body.pdf_base64, validate=True)
        except ValueError as e:
            raise HTTPException(400, "send the PDF base64-encoded") from e
        if len(pdf) > MAX_PDF_BYTES:
            raise HTTPException(413, "PDF over 10 MB")
        if not pdf.startswith(b"%PDF"):
            raise HTTPException(400, "that isn't a PDF")
        if (existing := jobs.running("parse", m.id)) is not None:
            return existing.snapshot(include_items=False)
        d = users.user_dir(cfg, m.id)
        d.mkdir(parents=True, exist_ok=True)
        (d / "resume-original.pdf").write_bytes(pdf)

        def run(job: jobs.Job) -> Any:
            job.emit({"type": "start", "done": 0, "total": 1})
            data = onboard.parse_resume(m.cfg, pdf)
            if m.is_admin and not users.config_search(m.row) and m.row["name"] == m.id.title() and data["basics"].get("name"):
                s = Store(db_path)  # a fresh admin was named after their id; invited profiles chose a name
                try:
                    s.set_user_name(m.id, data["basics"]["name"])
                finally:
                    s.close()
            job.emit({"type": "parsed", "done": 1, "total": 1, "name": data["basics"]["name"]})
            return {"name": data["basics"]["name"]}

        return jobs.start_job("parse", run, meta={"key": m.id}).snapshot(include_items=False)

    @app.get("/api/onboarding/resume.pdf")
    def original_pdf(m: Me = Depends(me)) -> FileResponse:
        path = users.user_dir(cfg, m.id) / "resume-original.pdf"
        if not path.exists():
            raise HTTPException(404, "no uploaded PDF")
        return FileResponse(path, media_type="application/pdf")

    @app.post("/api/onboarding/suggest")
    def make_suggestions(body: SuggestBody, m: Me = Depends(me)) -> dict[str, Any]:
        if not Path(m.cfg["applications"]["resume"]).exists():
            raise HTTPException(400, "upload your resume first")
        if (existing := jobs.running("suggest", m.id)) is not None:
            return existing.snapshot(include_items=False)
        out = users.user_dir(cfg, m.id) / "suggestions.json"

        def run(job: jobs.Job) -> Any:
            job.emit({"type": "start", "done": 0, "total": 1})
            result = onboard.suggest(m.cfg, body.answers)
            out.write_text(json.dumps({"answers": body.answers, **result}, indent=1, ensure_ascii=False), encoding="utf-8")
            job.emit({"type": "suggested", "done": 1, "total": 1})
            return {"companies": len(result["companies"])}

        return jobs.start_job("suggest", run, meta={"key": m.id}).snapshot(include_items=False)

    @app.get("/api/onboarding/suggestions")
    def suggestions(m: Me = Depends(me)) -> dict[str, Any]:
        path = users.user_dir(cfg, m.id) / "suggestions.json"
        if not path.exists():
            raise HTTPException(404, "no suggestions yet")
        return json.loads(path.read_text(encoding="utf-8"))

    @app.post("/api/onboarding/check-company")
    def check_company(body: CheckCompanyBody, _: Me = Depends(me)) -> dict[str, Any]:
        slug = re.sub(r"[^a-z0-9-]", "", body.slug.strip().lower())
        found = onboard.check_companies(cfg, [{"name": body.name, "ats": body.ats, "slug": slug}])
        if not found:
            raise HTTPException(404, f"no Greenhouse, Lever or Ashby board called {slug!r}")
        return found[0]

    # -- postings -------------------------------------------------------------

    @app.get("/api/postings")
    def postings(fit: str = "", source: str = "", remote: str = "", label: str = "", unmarked: bool = False,
                 q: str = "", sort: Literal["score", "closing", "newest"] = "score", days: int = 0, role: str = "",
                 employer: Literal["", "government", "private"] = "", deadline: Literal["", "open", "expired"] = "",
                 m: Me = Depends(me), s: Store = Depends(store)) -> list[dict[str, Any]]:
        split = lambda v: [x for x in v.split(",") if x]  # noqa: E731
        since = (tracker.today() - datetime.timedelta(days=days)).isoformat() if days > 0 else None
        agencies = s.agency_companies() if employer else set()
        out = []
        for r in s.list_postings(m.id, split(fit), split(source), split(remote), unmarked, split(label), q or None,
                                 sort, since, split(role), deadline or None):
            # Government: a public-service source, or an employer seen there (GovTech on MCF, HTX on LinkedIn).
            if employer and tracker.is_government(r, agencies) != (employer == "government"):
                continue
            p = json.loads(r["payload"])
            out.append({
                "id": r["id"], "source": r["source"], "url": r["url"], "title": r["title"], "company": r["company"],
                "location": r["location"], "posted_at": r["posted_at"], "first_seen": r["first_seen"],
                "closes": r["closes"], "salary": _salary(r), "fit": r["fit"], "score": r["score"], "role_type": p.get("role_type"),
                "remote": p.get("remote_eligibility"), "summary": p.get("summary"),
                "label": r["user_label"], "note": r["user_note"],
            })
        return out

    @app.get("/api/posting")
    def posting(id: str, m: Me = Depends(me), s: Store = Depends(store)) -> dict[str, Any]:
        r = s.get(id, m.id)
        if r is None:
            raise HTTPException(404, f"no posting {id}")
        d = dict(r)
        d["meta"] = json.loads(d["meta"] or "{}")
        d["payload"] = json.loads(d["payload"]) if d.get("payload") else None
        d["salary"] = _salary(r)
        d["also_posted_at"] = s.alt_urls(id)
        d["application"] = sorted(applications.list_files(m.cfg, id))
        d["can_draft"] = r["user_label"] in applications.ELIGIBLE_LABELS
        d["draft_job"] = (j := jobs.running("draft", key(m, id))) and j.id  # e.g. started by marking interested
        d["additional_info"] = applications.load_extra(m.cfg, id)
        d["tailored_resume"] = applications.tailored_path(m.cfg, id).exists()
        d["pending_changes"] = len(applications.load_changes(m.cfg, id))
        d["has_letter"] = applications.has_letter(m.cfg, id)
        d["sent"] = applications.list_sent(m.cfg, id)
        d["events"] = [tracker.event_dict(e) for e in s.events(m.id, id)]
        return d

    @app.post("/api/label")
    def label(body: LabelBody, m: Me = Depends(me), s: Store = Depends(store)) -> dict[str, Any]:
        before = s.get(body.id, m.id)
        if not s.set_label(body.id, body.label, body.note, m.id):
            raise HTTPException(404, f"no posting {body.id}")
        out: dict[str, Any] = {"id": body.id, "label": body.label, "note": s.get(body.id, m.id)["user_note"], "draft": None}
        # Marking interested in the UI drafts the resume changes and cover letter in the background,
        # once: not when it already has a draft or one is running. Marks from the CLI never draft.
        if (auto_draft and body.label == "interested" and before["user_label"] != "interested"
                and not applications.list_files(m.cfg, body.id) and not busy_drafting(m, body.id)):
            out["draft"] = start_draft(m, body.id, auto=True).snapshot(include_items=False)
        return out

    @app.get("/api/facets")
    def facets(m: Me = Depends(me), s: Store = Depends(store)) -> dict[str, Any]:
        return s.facets(m.id)

    # -- the tracker: your applications' timelines (tracker.py) --------------------------------------

    def event_date(d: datetime.date | None) -> datetime.date:
        try:
            return tracker.check_date(d or tracker.today())
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    def one_application(m: Me, s: Store, job_id: str) -> dict[str, Any] | None:
        return next((a for a in tracker.applications(cfg, s, m.id) if a["id"] == job_id), None)

    @app.get("/api/applications")
    def list_applications(m: Me = Depends(me), s: Store = Depends(store)) -> list[dict[str, Any]]:
        return tracker.applications(cfg, s, m.id)

    @app.get("/api/applications/stats")
    def application_stats(m: Me = Depends(me), s: Store = Depends(store)) -> dict[str, Any]:
        return tracker.analytics(cfg, s, m.id)

    @app.post("/api/applications/event")
    def add_event(body: EventBody, m: Me = Depends(me), s: Store = Depends(store)) -> dict[str, Any]:
        if not s.exists(body.id):
            raise HTTPException(404, f"no posting {body.id}")
        has_applied = any(e["stage"] == "applied" for e in s.events(m.id, body.id))
        if body.stage == "applied" and has_applied:
            raise HTTPException(409, "this application already has its applied date; edit that one")
        if body.stage != "applied" and not has_applied:
            raise HTTPException(409, "log the application first (Applied)")
        on = event_date(body.on_date).isoformat()
        event_id = s.add_event(m.id, body.id, body.stage, on, (body.note or "").strip() or None)
        tracker.renumber(s, m.id, body.id)
        return {"event_id": event_id, "application": one_application(m, s, body.id)}

    @app.post("/api/applications/event/edit")
    def edit_event(body: EventEditBody, m: Me = Depends(me), s: Store = Depends(store)) -> dict[str, Any]:
        e = s.event(m.id, body.event_id)
        if e is None:
            raise HTTPException(404, "no such event (refresh the page)")
        if body.stage and body.stage != e["stage"] and "applied" in (body.stage, e["stage"]):
            raise HTTPException(400, "the applied event stays applied; change its date instead")
        fields: dict[str, Any] = {}
        if body.stage:
            fields["stage"] = body.stage
        if body.on_date:
            fields["on_date"] = event_date(body.on_date).isoformat()
        if body.note is not None:
            fields["note"] = body.note.strip() or None
        s.update_event(m.id, body.event_id, **fields)
        tracker.renumber(s, m.id, e["job_id"])
        return {"application": one_application(m, s, e["job_id"])}

    @app.post("/api/applied")
    def applied(body: AppliedBody, m: Me = Depends(me), s: Store = Depends(store)) -> dict[str, Any]:
        """The Applied dialog: record the applied event (one per posting; again = change its date
        and note), mark the posting applied, then snapshot the resume and cover letter that were
        sent. The application is recorded even if printing fails; that comes back as snapshot_error."""
        r = s.get(body.id, m.id)
        if r is None:
            raise HTTPException(404, f"no posting {body.id}")
        if body.resume == "tailored" and not applications.tailored_path(m.cfg, body.id).exists():
            raise HTTPException(400, "this posting has no tailored resume")
        if body.cover == "drafted" and not applications.has_letter(m.cfg, body.id):
            raise HTTPException(400, "this posting has no drafted cover letter")
        pdf = None
        if body.cover == "upload":
            try:
                pdf = base64.b64decode(body.cover_pdf_base64 or "", validate=True)
            except ValueError as e:
                raise HTTPException(400, "send the PDF base64-encoded") from e
            if len(pdf) > MAX_PDF_BYTES:
                raise HTTPException(413, "PDF over 10 MB")
            if not pdf.startswith(b"%PDF"):
                raise HTTPException(400, "that isn't a PDF")
        on = event_date(body.on_date).isoformat()
        note = (body.note or "").strip() or None
        existing = next((e for e in s.events(m.id, body.id) if e["stage"] == "applied"), None)
        if existing:
            s.update_event(m.id, existing["id"], on_date=on, note=note)
            event_id = existing["id"]
        else:
            event_id = s.add_event(m.id, body.id, "applied", on, note)
        if r["user_label"] != "applied":
            s.set_label(body.id, "applied", r["user_note"], m.id)
        stamp, error = None, None
        try:
            stamp = applications.snapshot_sent(m.cfg, body.id, body.resume, body.cover, pdf, on)
            meta = json.loads(s.event(m.id, event_id)["meta"] or "{}")
            s.update_event(m.id, event_id, meta={**meta, "sent": stamp})
        except Exception as e:  # recorded anyway; the dialog says what went wrong
            error = str(e) or type(e).__name__
        tracker.renumber(s, m.id, body.id)
        return {"application": one_application(m, s, body.id), "sent": stamp, "snapshot_error": error}

    @app.get("/api/applications/sent")
    def sent_file(id: str, stamp: str, name: str, m: Me = Depends(me), s: Store = Depends(store)) -> FileResponse:
        path = applications.sent_file(m.cfg, id, stamp, name)
        if path is None:
            raise HTTPException(404, f"no {name} sent for {id}")
        row = s.get(id, m.id)
        company = row["company"] if row else None
        if name.endswith(".pdf"):
            data = resume.load(path.with_name("resume.json")) if path.with_name("resume.json").exists() else {}
            download = resume.pdf_name(data, company, "Resume" if name == "resume.pdf" else "Cover Letter")
        else:
            download = name
        return FileResponse(path, headers={"Content-Disposition": f'attachment; filename="{download}"'})

    @app.post("/api/applications/event/delete")
    def delete_event(body: EventDeleteBody, m: Me = Depends(me), s: Store = Depends(store)) -> dict[str, Any]:
        """Mistakes happen. Deleting the applied event takes the posting off the tracker (its mark
        and anything snapshotted stay)."""
        e = s.event(m.id, body.event_id)
        if e is None:
            raise HTTPException(404, "no such event (refresh the page)")
        if e["stage"] == "applied" and len(s.events(m.id, e["job_id"])) > 1:
            raise HTTPException(409, "delete the later events first")
        s.delete_event(m.id, body.event_id)
        tracker.renumber(s, m.id, e["job_id"])
        return {"application": one_application(m, s, e["job_id"])}

    # -- status -----------------------------------------------------------------

    @app.get("/api/status")
    def status(m: Me = Depends(me), s: Store = Depends(store)) -> dict[str, Any]:
        counts = s.counts()
        cooldown = s.active_cooldowns().get(LINKEDIN_HOST)
        session_pid = PidLock(lock_path(cfg), "linkedin session").holder()
        log_file = lock_path(cfg).parent / "linkedin-session.log"
        tail = log_file.read_text(encoding="utf-8").strip().splitlines()[-4:] if log_file.exists() else []
        return {
            "counts": counts,
            "pending": len(s.pending(m.id, users.visible_to(cfg, m.row))),
            "ranked": sum(s.facets(m.id)["fit"].values()),
            "last_runs": s.source_runs(),
            "linkedin": {
                "enabled": bool(cfg["sources"].get("linkedin", {}).get("enabled")),
                "state": s.get_state(STATE_KEY) or {},
                "queue": len(s.rows_with_status("pending_detail", source="linkedin")),
                "running_pid": session_pid,
                "cooldown": {"until": cooldown[0], "reason": cooldown[1]} if cooldown else None,
                "log_tail": tail,
            },
            "fetch": _busy("fetch", None, fetch_lock(cfg), r"kiasume (fetch|run)( |$)"),
            "classify": _busy("rank", m.id, classify_lock(cfg, m.id), rf"kiasume (classify|run) .*--user {m.id}"),
        }

    # -- jobs: fetch (shared) / rank / draft / revise ---------------------------------------------

    @app.post("/api/fetch")
    def fetch(body: FetchBody, _: Me = Depends(me)) -> dict[str, Any]:
        _refuse_if_busy("fetch", None, fetch_lock(cfg), r"kiasume (fetch|run)( |$)")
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
    def rank(body: RankBody, m: Me = Depends(me)) -> dict[str, Any]:
        _refuse_if_busy("rank", m.id, classify_lock(cfg, m.id), rf"kiasume (classify|run) .*--user {m.id}")
        if not Path(m.cfg["classifier"]["profile"]).exists():
            raise HTTPException(400, "write your profile first (Settings)")

        def run(job: jobs.Job) -> Any:
            st = Store(db_path)
            try:
                rep = classify_pending(cfg, st, m.id, limit=body.limit, on_event=job.emit, should_stop=job.cancelled)
            finally:
                st.close()
            return {"done": rep.done, "failed": rep.failed}

        return jobs.start_job("rank", run, meta={"key": m.id, "limit": body.limit}).snapshot(include_items=False)

    @app.post("/api/postings/manual")
    def add_posting(body: ManualBody, m: Me = Depends(me)) -> dict[str, Any]:
        """Add posting: a job that fetches the link (politely) and/or reads the pasted text with
        Claude, stores the posting unless it is already there, then ranks it for you. Its items:
        fetching, parsing, added {id, existing}, ranking, ranked {fit, score} (or rank_failed)."""
        if not body.url.strip() and not body.text.strip():
            raise HTTPException(400, "paste a link or the posting's text")
        if (existing := jobs.running("add", m.id)) is not None:
            return existing.snapshot(include_items=False)

        def run(job: jobs.Job) -> Any:
            job.emit({"type": "start", "done": 0, "total": 2})
            st = Store(db_path)
            try:
                out = manual.add_posting(cfg, st, m.id, body.url, body.text, emit=job.emit, fetch_link=body.fetch)
                job.emit({"type": "added", "done": 1, "total": 2, **out})
                ranked = st.db.execute("SELECT 1 FROM rankings WHERE user_id = ? AND job_id = ?", (m.id, out["id"])).fetchone()
                if not ranked and Path(m.cfg["classifier"]["profile"]).exists():
                    job.emit({"type": "ranking", "id": out["id"]})
                    try:
                        result = classify_one(cfg, st, m.id, out["id"])
                        job.emit({"type": "ranked", "done": 2, "total": 2, "id": out["id"], "fit": result["fit"],
                                  "score": result["score"]})
                    except Exception as e:  # the posting is saved either way; Rank picks it up later
                        job.emit({"type": "rank_failed", "done": 2, "total": 2, "id": out["id"], "error": str(e)[:300]})
                else:
                    job.emit({"type": "ranked", "done": 2, "total": 2, "id": out["id"]})
            finally:  # a ManualError ends the job; its message is shown in the Add posting box
                st.close()
            return out

        return jobs.start_job("add", run, meta={"key": m.id}).snapshot(include_items=False)

    @app.post("/api/postings/import")
    def import_capture(body: CaptureImportBody, m: Me = Depends(me)) -> dict[str, Any]:
        """Import the browser extension's export zip (base64): stores each captured LinkedIn posting
        unless it is already there, no Claude parse, then ranks the new ones for you. Its items:
        failed, added {id, existing}, ranking, ranked {fit, score} (or rank_failed); the result is
        the summary (capture_import.import_export)."""
        if len(body.zip_base64) > capture_import.MAX_ZIP_BYTES * 4 // 3 + 4:
            raise HTTPException(413, f"zip over {capture_import.MAX_ZIP_BYTES // (1024 * 1024)} MB")
        try:
            data = base64.b64decode(body.zip_base64, validate=True)
        except ValueError as e:
            raise HTTPException(400, "send the zip base64-encoded") from e
        try:
            capture_import.read_export(data)  # a bad file is refused now, not as a failed job
        except capture_import.CaptureError as e:
            raise HTTPException(400, str(e)) from e
        if (existing := jobs.running("import", m.id)) is not None:
            return existing.snapshot(include_items=False)
        can_rank = Path(m.cfg["classifier"]["profile"]).exists()

        def run(job: jobs.Job) -> Any:
            st = Store(db_path)
            try:
                rank = (lambda job_id: classify_one(cfg, st, m.id, job_id)) if can_rank else None
                return capture_import.import_export(st, m.id, data, rank, emit=job.emit, should_stop=job.cancelled)
            finally:
                st.close()

        return jobs.start_job("import", run, meta={"key": m.id}).snapshot(include_items=False)

    def key(m: Me, job_id: str) -> str:
        return f"{m.id}:{job_id}"

    # Opus drafts take minutes each: at most `applications.parallel_drafts` run at once, the rest wait.
    drafting = threading.BoundedSemaphore(int(cfg.get("applications", {}).get("parallel_drafts", 2)))
    auto_draft = cfg.get("applications", {}).get("auto_draft", True)

    def busy_drafting(m: Me, job_id: str) -> bool:
        return any(jobs.running(kind, key(m, job_id)) is not None for kind in ("draft", "revise"))

    def start_draft(m: Me, job_id: str, force: bool = False, auto: bool = False) -> jobs.Job:
        def run(job: jobs.Job) -> Any:
            model = cfg.get("applications", {}).get("model", "claude-opus-5-5")
            if not drafting.acquire(blocking=False):
                job.emit({"type": "queued", "done": 0, "total": 1})
                while not drafting.acquire(timeout=2):
                    if job.cancelled():
                        return None
            try:
                st = Store(db_path)
                try:
                    row = st.get(job_id, m.id)
                    if auto and (row is None or row["user_label"] != "interested"):
                        job.emit({"type": "skipped", "done": 1, "total": 1})  # un-marked while waiting
                        return None
                    job.emit({"type": "start", "done": 0, "total": 1, "model": model})
                    out = applications.draft_application(m.cfg, st, job_id, force=force)
                finally:
                    st.close()
            finally:
                drafting.release()
            job.emit({"type": "drafted", "done": 1, "total": 1,
                      "files": sorted(applications.list_files(m.cfg, job_id))})
            return str(out)

        return jobs.start_job("draft", run, meta={"key": key(m, job_id), "auto": auto})

    @app.post("/api/draft")
    def draft(body: DraftBody, m: Me = Depends(me), s: Store = Depends(store)) -> dict[str, Any]:
        if (existing := jobs.running("draft", key(m, body.id))) is not None:
            return existing.snapshot(include_items=False)
        if jobs.running("revise", key(m, body.id)) is not None:
            raise HTTPException(409, "Claude is still revising this application; wait for it to finish")
        r = s.get(body.id, m.id)
        if r is None:
            raise HTTPException(404, f"no posting {body.id}")
        if not body.force and r["user_label"] not in applications.ELIGIBLE_LABELS:
            raise HTTPException(409, "mark the posting applied or interested before drafting")
        return start_draft(m, body.id, force=body.force).snapshot(include_items=False)

    @app.post("/api/revise")
    def revise(body: ReviseBody, m: Me = Depends(me), s: Store = Depends(store)) -> dict[str, Any]:
        if (existing := jobs.running("revise", key(m, body.id))) is not None:
            return existing.snapshot(include_items=False)
        if jobs.running("draft", key(m, body.id)) is not None:
            raise HTTPException(409, "a draft is still running for this posting; wait for it to finish")
        if s.get(body.id, m.id) is None:
            raise HTTPException(404, f"no posting {body.id}")
        if not applications.load_comments(m.cfg, body.id) and not body.instruction.strip():
            raise HTTPException(400, "add a comment or an instruction first")

        def run(job: jobs.Job) -> Any:
            job.emit({"type": "start", "done": 0, "total": 1})
            st = Store(db_path)
            try:
                out = applications.revise_application(m.cfg, st, body.id, body.instruction)
            finally:
                st.close()
            job.emit({"type": "revised", "done": 1, "total": 1, **out})
            return out

        return jobs.start_job("revise", run, meta={"key": key(m, body.id)}).snapshot(include_items=False)

    # -- review: proposed resume changes, comments, the conversation ---------------------------

    def review_state(m: Me, id: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
        try:
            working = applications.working_copy(m.cfg, id)
        except FileNotFoundError as e:
            raise HTTPException(404, "no resume yet: add yours under Settings") from e
        return working, applications.load_changes(m.cfg, id), applications.load_comments(m.cfg, id)

    @app.get("/api/application/review")
    def review(id: str, m: Me = Depends(me)) -> dict[str, Any]:
        working, changes, comments = review_state(m, id)
        _, applied = tailor.proposed(working, changes)
        session = applications.load_session(m.cfg, id)
        return {
            "changes": [{k: c.get(k) for k in ("id", "ref", "action", "field", "original", "text", "risk", "why",
                                                "unbacked")}
                        | {"label": tailor.label(c, working), "applies": applied[c["id"]]} for c in changes],
            "comments": comments,
            "style_notes": applications.load_style_notes(m.cfg, id),
            "proposed": {doc: applications.load_doc(m.cfg, id, doc)[1] is not None for doc in applications.DOCS},
            "questions": applications.load_questions(m.cfg, id),
            "web_facts": applications.load_web_facts(m.cfg, id),
            "turns": session.get("turns", []) if session else [],
            "session": bool(session),
            "tailored": applications.tailored_path(m.cfg, id).exists(),
        }

    @app.get("/api/application/review/html", response_class=Response)
    def review_html(id: str, page: str = "a4", m: Me = Depends(me)) -> Response:
        if page not in resume.PAGES:
            raise HTTPException(400, f"page must be one of {resume.PAGES}")
        working, changes, comments = review_state(m, id)
        prop, marks = tailor.review_marks(working, changes, comments)
        return Response(resume.render_html(prop, page, resume.photo_path(m.cfg), marks), media_type="text/html")

    @app.get("/api/application/doc/html", response_class=Response)
    def doc_review(id: str, doc: Literal["cover-letter", "answers"], m: Me = Depends(me)) -> Response:
        """The cover letter or the answers for review: a proposed version as changes, comments highlighted."""
        current, proposed = applications.load_doc(m.cfg, id, doc)
        quotes = [c["quote"] for c in applications.load_comments(m.cfg, id) if c["ref"] == doc]
        return Response(resume.doc_review_html(current, proposed, quotes, doc), media_type="text/html")

    @app.post("/api/application/doc")
    @one_at_a_time
    def doc_decide(body: DocBody, m: Me = Depends(me)) -> dict[str, Any]:
        try:
            applications.decide_doc(m.cfg, body.id, body.doc, body.action)
        except FileNotFoundError as e:
            raise HTTPException(404, str(e)) from e
        return {"done": body.action}

    @app.post("/api/application/questions")
    def questions(body: QuestionsBody, m: Me = Depends(me), s: Store = Depends(store)) -> dict[str, Any]:
        if s.get(body.id, m.id) is None:
            raise HTTPException(404, f"no posting {body.id}")
        applications.save_questions(m.cfg, body.id, body.questions)
        return {"questions": applications.load_questions(m.cfg, body.id)}

    @app.post("/api/application/change")
    @one_at_a_time
    def change(body: ChangeBody, m: Me = Depends(me)) -> dict[str, Any]:
        working, changes, _ = review_state(m, body.id)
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
            resume.save(applications.tailored_path(m.cfg, body.id), working)
        done = {c["id"] for c in targets} - set(skipped)
        applications.save_changes(m.cfg, body.id, [c for c in changes if c["id"] not in done])
        return {"done": len(done), "skipped": len(skipped)}

    @app.post("/api/application/comment")
    @one_at_a_time
    def comment(body: CommentBody, m: Me = Depends(me)) -> dict[str, Any]:
        if not body.text.strip():
            raise HTTPException(400, "empty comment")
        comments = applications.load_comments(m.cfg, body.id)
        new = {"id": uuid.uuid4().hex[:8], "ref": body.ref, "quote": body.quote[:500], "text": body.text.strip()}
        applications.save_comments(m.cfg, body.id, [*comments, new])
        return new

    @app.post("/api/application/style-note")
    @one_at_a_time
    def style_note(body: StyleNoteBody, m: Me = Depends(me)) -> dict[str, Any]:
        """Accept a suggested writing-style note (into writing-style.md, for every application) or dismiss it."""
        notes = applications.load_style_notes(m.cfg, body.id)
        note = next((n for n in notes if n["id"] == body.note_id), None)
        if note is None:
            raise HTTPException(404, "no such suggestion (refresh the page)")
        if body.action == "accept":
            text = (body.note if body.note is not None else note["note"]).strip()
            if not text:
                raise HTTPException(400, "empty note")
            applications.add_style_note(m.cfg, note["scope"], text)
        applications.save_style_notes(m.cfg, body.id, [n for n in notes if n["id"] != body.note_id])
        return {"done": body.action}

    @app.post("/api/application/comment/delete")
    @one_at_a_time
    def delete_comment(body: CommentDeleteBody, m: Me = Depends(me)) -> dict[str, Any]:
        comments = applications.load_comments(m.cfg, body.id)
        applications.save_comments(m.cfg, body.id, [c for c in comments if c["id"] != body.comment_id])
        return {"deleted": body.comment_id}

    # -- application files ---------------------------------------------------------

    @app.get("/api/application")
    def application(id: str, m: Me = Depends(me)) -> dict[str, str]:
        return applications.list_files(m.cfg, id)

    @app.post("/api/application/save")
    def save(body: FileBody, m: Me = Depends(me)) -> dict[str, Any]:
        try:
            applications.save_file(m.cfg, body.id, body.name, body.text)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"saved": body.name}

    @app.post("/api/application/extra")
    def save_extra(body: ExtraBody, m: Me = Depends(me), s: Store = Depends(store)) -> dict[str, Any]:
        # Only stored; the next Draft / Redraft press picks it up.
        if s.get(body.id, m.id) is None:
            raise HTTPException(404, f"no posting {body.id}")
        applications.save_extra(m.cfg, body.id, body.text)
        return {"saved": True}

    @app.post("/api/application/discard")
    @one_at_a_time
    def discard(body: DiscardBody, m: Me = Depends(me), s: Store = Depends(store)) -> dict[str, Any]:
        # Drafts and revisions only run as jobs in this server, so a running one is the thing to refuse.
        for kind in ("draft", "revise"):
            if jobs.running(kind, key(m, body.id)) is not None:
                raise HTTPException(409, f"a {kind} is still running for this posting; wait for it to finish")
        if s.get(body.id, m.id) is None:
            raise HTTPException(404, f"no posting {body.id}")
        try:
            return applications.discard_application(m.cfg, body.id, body.mode)
        except FileNotFoundError as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/api/application/download")
    def download(id: str, name: str, m: Me = Depends(me)) -> Response:
        files = applications.list_files(m.cfg, id)
        if name not in files:
            raise HTTPException(404, f"no {name} for {id}")
        return PlainTextResponse(files[name], media_type="text/markdown",
                                 headers={"Content-Disposition": f'attachment; filename="{name}"'})

    # -- resume: yours (data/users/<you>/resume.json) and per-posting copies ---------------------

    def resume_file(m: Me, id: str | None) -> Path:
        return resume.master_path(m.cfg) if not id else applications.tailored_path(m.cfg, id)

    def load_resume(m: Me, id: str | None) -> dict[str, Any]:
        path = resume_file(m, id)
        if not path.exists():
            raise HTTPException(404, f"no tailored resume for {id}" if id else "no resume yet: add yours under Settings")
        return resume.load(path)

    @app.get("/api/resume")
    def get_resume(id: str | None = None, m: Me = Depends(me)) -> dict[str, Any]:
        return load_resume(m, id)

    @app.post("/api/resume/save")
    @one_at_a_time
    def save_resume(body: ResumeBody, m: Me = Depends(me), s: Store = Depends(store)) -> dict[str, Any]:
        if body.id and s.get(body.id, m.id) is None:
            raise HTTPException(404, f"no posting {body.id}")
        try:
            resume.save(resume_file(m, body.id), body.resume)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"saved": True}

    @app.post("/api/resume/tailor")
    @one_at_a_time
    def start_tailored(body: TailorBody, m: Me = Depends(me), s: Store = Depends(store)) -> dict[str, Any]:
        """Start a tailored copy for a posting from the master, by hand (no model involved)."""
        if s.get(body.id, m.id) is None:
            raise HTTPException(404, f"no posting {body.id}")
        if resume_file(m, body.id).exists() and not body.force:
            raise HTTPException(409, "this posting already has a tailored resume")
        resume.save(resume_file(m, body.id), load_resume(m, None))
        return {"saved": True}

    @app.get("/api/resume/html", response_class=Response)
    def resume_html(id: str | None = None, page: str = "a4", m: Me = Depends(me)) -> Response:
        if page not in resume.PAGES:
            raise HTTPException(400, f"page must be one of {resume.PAGES}")
        return Response(resume.render_html(load_resume(m, id), page, resume.photo_path(m.cfg)), media_type="text/html")

    @app.get("/api/resume/pdf", response_class=Response)
    def resume_pdf(id: str | None = None, page: str = "a4", m: Me = Depends(me), s: Store = Depends(store)) -> Response:
        if page not in resume.PAGES:
            raise HTTPException(400, f"page must be one of {resume.PAGES}")
        data = load_resume(m, id)
        row = s.get(id, m.id) if id else None
        pdf = resume.render_pdf(resume.render_html(data, page, resume.photo_path(m.cfg)), page)
        name = resume.pdf_name(data, row["company"] if row else None)
        return Response(pdf, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.get("/api/application/letter.pdf", response_class=Response)
    def letter_pdf(id: str, m: Me = Depends(me), s: Store = Depends(store)) -> Response:
        """The cover letter alone, A4, in the resume's font."""
        row = s.get(id, m.id)
        letter = applications.app_dir(m.cfg, id) / "cover-letter.md"
        if row is None or not letter.exists():
            raise HTTPException(404, "this posting has no drafted cover letter")
        pdf = resume.render_pdf(resume.letter_html(letter.read_text(encoding="utf-8")), "a4")
        name = resume.pdf_name(load_resume(m, id), row["company"], "Cover Letter")
        return Response(pdf, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.get("/api/application/pdf", response_class=Response)
    def letter_and_resume_pdf(id: str, page: str = "a4", m: Me = Depends(me), s: Store = Depends(store)) -> Response:
        """The cover letter (A4), then the posting's resume in the chosen page format, as one PDF."""
        if page not in resume.PAGES:
            raise HTTPException(400, f"page must be one of {resume.PAGES}")
        row = s.get(id, m.id)
        letter = applications.app_dir(m.cfg, id) / "cover-letter.md"
        if row is None or not letter.exists():
            raise HTTPException(404, "this posting has no drafted cover letter")
        data = load_resume(m, id)
        pdf = resume.join_pdfs([resume.render_pdf(resume.letter_html(letter.read_text(encoding="utf-8")), "a4"),
                                resume.render_pdf(resume.render_html(data, page, resume.photo_path(m.cfg)), page)])
        name = resume.pdf_name(data, row["company"], "Cover Letter and Resume")
        return Response(pdf, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    # Server-side jobs (progress streams): only for logged-in users.
    app.include_router(jobs.router, prefix="/api/jobs", dependencies=[Depends(me)])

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
            return PlainTextResponse("Frontend not built. In frontend/ run: npm install, then npm run build")

    return app


def _salary(r: Any) -> str | None:
    if not r["salary_max"]:
        return None
    low = f"{r['salary_min']:,.0f}" if r["salary_min"] else "?"
    return f"{low}-{r['salary_max']:,.0f}{'/mo' if r['salary_period'] == 'monthly' else ''}"


def _busy(kind: str, key: str | None, lock: PidLock, pattern: str) -> dict[str, Any]:
    job = jobs.running(kind, key)
    pid = lock.holder()
    others = [] if job or pid else other_processes(pattern)
    return {"running": bool(job or pid or others), "job_id": job.id if job else None,
            "pid": pid or (others[0] if others else None),
            "where": "ui" if job else ("cli" if pid or others else None)}


def _refuse_if_busy(kind: str, key: str | None, lock: PidLock, pattern: str) -> None:
    b = _busy(kind, key, lock, pattern)
    if b["running"]:
        where = "in this UI" if b["where"] == "ui" else f"from the command line (pid {b['pid']})"
        raise HTTPException(409, f"{kind} is already running {where}; wait for it to finish")


def main(cfg: dict[str, Any], host: str, port: int, token: str | None) -> None:
    import uvicorn

    token = token or os.environ.get("KIASUME_TOKEN")
    if host not in ("127.0.0.1", "localhost", "::1") and not token:
        raise SystemExit("binding beyond localhost needs a token: --token or KIASUME_TOKEN "
                         "(or keep 127.0.0.1 and use `tailscale serve`)")
    # As a background job (stdout is data/ui.log) skip per-request lines: the UI polls /api/status.
    uvicorn.run(create_app(cfg, token=token), host=host, port=port, log_level="info",
                access_log=sys.stdout.isatty(), proxy_headers=True, forwarded_allow_ips="127.0.0.1")
