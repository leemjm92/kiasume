import copy
import datetime
import json
import threading
import time
from pathlib import Path, PurePosixPath

import pytest
from fastapi.testclient import TestClient

from kiasume import applications, users
from kiasume.config import load_config
from kiasume.locks import classify_lock
from kiasume.models import Job
from kiasume.store import Store
from kiasume.web import jobs as web_jobs
from kiasume.web.server import create_app

RESULT = {"summary": "Builds agents", "reasons": ["agents"], "gaps": ["Kafka"], "red_flags": [],
          "role_type": "ai_engineering", "seniority_match": "match", "swe_depth_required": "medium",
          "remote_eligibility": "not_remote", "interest_signals": [], "score": 80, "fit": "strong"}


# The shape of a Reactive Resume (v5) export, trimmed.
RESUME = {
    "picture": {"url": "http://localhost:3000/uploads/x.png", "hidden": False, "size": 80},
    "basics": {"name": "Alex", "headline": "", "email": "m@example.com", "phone": "+65 1234 5678",
               "location": "Singapore", "website": {"url": "", "label": ""},
               "customFields": [{"id": "c1", "icon": "github-logo", "text": "admin", "link": "https://github.com/m"}]},
    "summary": {"title": "", "columns": 1, "hidden": False, "content": "<p>AI engineer, 5 years.</p>"},
    "sections": {
        "experience": {"title": "", "columns": 1, "hidden": False, "items": [
            {"id": "e1", "hidden": False, "options": {"showLinkInTitle": False}, "company": "Northwind",
             "position": "Senior Technologist", "location": "", "period": "Dec 2024 - Present",
             "website": {"url": "", "label": ""}, "roles": [],
             "description": "<p>AI for Ops</p><ul><li><p>Built a deploy pipeline serving 40 teams</p></li>"
                            "<li><p>Ran workshops &amp; demos</p></li></ul>"},
            {"id": "e2", "hidden": True, "options": {}, "company": " ", "position": "Research Assistant",
             "location": "", "period": "May 2021 - Feb 2023", "website": {"url": "", "label": ""}, "roles": [],
             "description": "<ul><li><p>Fine-tuned vision models</p></li></ul>"}]},
        "projects": {"title": "", "columns": 1, "hidden": False, "items": [
            {"id": "p1", "hidden": False, "options": {}, "name": "Chatbot", "period": "2023",
             "website": {"url": "", "label": ""}, "description": "<p>Technical Lead<br>Served 500+ students</p>"}]},
        "skills": {"title": "", "columns": 1, "hidden": False, "items": [
            {"id": "s1", "hidden": False, "icon": "wrench", "name": "Tools", "proficiency": "", "level": 4,
             "keywords": ["Python", "FastAPI"]}]},
        "awards": {"title": "", "columns": 1, "hidden": False, "items": []},
    },
    "customSections": [],
    "metadata": {"template": "onyx", "layout": {"sidebarWidth": 35, "pages": [
        {"fullWidth": False, "main": ["summary", "experience", "projects", "skills", "awards"], "sidebar": []}]},
        "css": {"enabled": False, "value": ""}, "page": {"marginX": 14, "marginY": 12, "gapX": 4, "gapY": 6,
                                                         "format": "free-form", "locale": "en-US"},
        "design": {"colors": {"primary": "rgba(220, 38, 38, 1)"}}, "typography": {}, "notes": ""},
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    return _env(tmp_path, monkeypatch)


@pytest.fixture
def auto_env(tmp_path, monkeypatch):
    return _env(tmp_path, monkeypatch, auto_draft=True)


def _env(tmp_path, monkeypatch, auto_draft=False):
    cfg = copy.deepcopy(load_config())
    cfg["run"]["db_path"] = str(tmp_path / "jobs.db")
    resume = tmp_path / "resume.json"
    resume.write_text(json.dumps(RESUME), encoding="utf-8")
    cfg["applications"] = {"resume": str(resume), "photo": str(tmp_path / "none.png"), "model": "test-model",
                           "effort": "high", "auto_draft": auto_draft}  # off: marking interested would call Claude
    profile = tmp_path / "profile.md"
    profile.write_text("Wants agent platforms.", encoding="utf-8")
    cfg["classifier"]["profile"] = str(profile)
    # Never see processes outside the test (the real CLI may be running a classify).
    monkeypatch.setattr("kiasume.web.server.other_processes", lambda pattern: [])

    store = Store(tmp_path / "jobs.db")
    for i, (fit, score, source) in enumerate([("strong", 80, "mcf"), ("maybe", 60, "greenhouse"), ("no", 10, "mcf")]):
        job = Job(source=source, native_id=str(i), url=f"https://x/{i}", title=f"AI Engineer {i}", company="Acme",
                  location="Singapore", description="Requirements: Python, agents, 3+ years.")
        store.insert(job, "new")
        store.save_classification(job.id, "claude-cli", "haiku", {**RESULT, "fit": fit, "score": score}, "h", "admin")
    store.close()
    client = TestClient(create_app(cfg))  # first start: creates the admin "admin" from the files above
    login(cfg, client, "admin")
    return users.for_user(cfg, "admin"), client


def login(cfg, client, uid, password="correct horse"):
    store = Store(Path(cfg["run"]["db_path"]))
    store.set_password_hash(uid, users.hash_password(password))
    store.close()
    assert client.post("/api/auth/login", json={"id": uid, "password": password}).status_code == 200


def test_postings_sort_by_closing_date_and_newest(env):
    cfg, client = env
    store = Store(Path(cfg["run"]["db_path"]))
    soon = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
    later = (datetime.date.today() + datetime.timedelta(days=30)).isoformat()
    past = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    for jid, closes, posted in [("mcf:0", later, "2026-01-01"), ("greenhouse:1", soon, None), ("mcf:2", past, "2020-01-01")]:
        store.db.execute("UPDATE jobs SET meta = json_set(COALESCE(meta, '{}'), '$.closes', ?), posted_at = ? WHERE id = ?",
                         (closes, posted, jid))
    store.db.commit()
    store.touch("mcf:0", closes="2099-01-01")  # a listing never overwrites a stored closing date
    store.close()
    rows = client.get("/api/postings?sort=closing").json()
    assert [(r["id"], r["closes"]) for r in rows] == [("greenhouse:1", soon), ("mcf:0", later), ("mcf:2", past)]
    # Newest: posted date, else first seen (today for the Greenhouse one).
    assert [r["id"] for r in client.get("/api/postings?sort=newest").json()] == ["greenhouse:1", "mcf:0", "mcf:2"]
    assert [r["id"] for r in client.get("/api/postings?days=7").json()] == ["greenhouse:1"]
    assert [r["id"] for r in client.get("/api/postings?deadline=expired").json()] == ["mcf:2"]
    assert {r["id"] for r in client.get("/api/postings?deadline=open").json()} == {"mcf:0", "greenhouse:1"}


def test_postings_by_role_type_and_government_employer(env):
    cfg, client = env
    store = Store(Path(cfg["run"]["db_path"]))
    store.save_classification("greenhouse:1", "claude-cli", "haiku", {**RESULT, "fit": "maybe", "score": 60,
                                                                       "role_type": "data"}, "h", "admin")
    gov = Job(source="careers_gov", native_id="9", url="https://x/9", title="Data Scientist", company="Acme")
    store.insert(gov, "new")  # Acme now counts as a government employer, on every source
    store.db.execute("UPDATE jobs SET company = 'Stripe' WHERE id = 'greenhouse:1'")
    store.db.commit()
    store.close()
    assert [r["id"] for r in client.get("/api/postings?role=data").json()] == ["greenhouse:1"]
    roles = {r["role_type"] for r in client.get("/api/postings?role=data," + RESULT["role_type"]).json()}
    assert roles == {"data", RESULT["role_type"]}
    assert [r["id"] for r in client.get("/api/postings?employer=private").json()] == ["greenhouse:1"]
    assert [r["id"] for r in client.get("/api/postings?employer=government").json()] == ["mcf:0", "mcf:2"]
    assert client.get("/api/facets").json()["role"]["data"] == 1


def test_postings_sorted_and_filtered(env):
    _, client = env
    rows = client.get("/api/postings").json()
    assert [r["score"] for r in rows] == [80, 60, 10]
    assert [r["fit"] for r in client.get("/api/postings?fit=strong,maybe").json()] == ["strong", "maybe"]
    assert [r["source"] for r in client.get("/api/postings?source=ats").json()] == ["greenhouse"]
    assert len(client.get("/api/postings?remote=not_remote").json()) == 3


def test_label_roundtrip_and_unmarked_filter(env):
    _, client = env
    assert client.post("/api/label", json={"id": "mcf:0", "label": "interested", "note": "agents!"}).status_code == 200
    d = client.get("/api/posting", params={"id": "mcf:0"}).json()
    assert (d["user_label"], d["user_note"], d["can_draft"]) == ("interested", "agents!", True)
    assert d["user_label_at"]
    assert "mcf:0" not in [r["id"] for r in client.get("/api/postings?unmarked=1").json()]
    client.post("/api/label", json={"id": "mcf:0", "label": None})
    assert client.get("/api/posting", params={"id": "mcf:0"}).json()["user_label"] is None
    assert client.post("/api/label", json={"id": "nope", "label": "applied"}).status_code == 404


def test_status_shape(env):
    _, client = env
    s = client.get("/api/status").json()
    assert s["pending"] == 0 and s["counts"]["classified"] == 3
    assert {"state", "queue", "cooldown", "log_tail"} <= set(s["linkedin"])
    assert s["classify"]["running"] is False


def test_rank_refused_while_cli_classify_holds_lock(env):
    cfg, client = env
    with classify_lock(cfg, "admin"):
        r = client.post("/api/rank", json={})
    assert r.status_code == 409 and "command line" in r.json()["detail"]


def test_rank_job_streams_progress(env, monkeypatch):
    cfg, client = env

    def fake_classify(cfg, store, user, limit=None, workers=None, on_event=None, should_stop=None, **kw):
        on_event({"type": "start", "total": 2})
        on_event({"type": "result", "id": "a", "done": 1, "total": 2})
        on_event({"type": "result", "id": "b", "done": 2, "total": 2})
        return type("R", (), {"done": 2, "failed": []})()

    monkeypatch.setattr("kiasume.web.server.classify_pending", fake_classify)
    snap = client.post("/api/rank", json={}).json()
    for _ in range(50):
        if web_jobs.get_job(snap["id"]).status != "running":
            break
        time.sleep(0.05)
    body = client.get(f"/api/jobs/{snap['id']}/events").text
    assert body.count("event: item") == 3 and "event: end" in body and '"status": "done"' in body


def test_only_marking_interested_starts_a_draft(auto_env):
    cfg, client = auto_env
    before = set(web_jobs._JOBS)
    for label in ("applied", "considering", "not_interested"):
        assert client.post("/api/label", json={"id": "mcf:0", "label": label}).json()["draft"] is None
    store = Store(Path(cfg["run"]["db_path"]))
    store.set_label("mcf:1", "interested", None, "admin")  # the CLI / chat path: never drafts
    store.close()
    assert not any(j.kind == "draft" for i, j in web_jobs._JOBS.items() if i not in before)
    assert not applications.app_dir(cfg, "mcf:0").exists()


def test_marking_interested_drafts_once_in_the_background(auto_env, monkeypatch):
    cfg, client = auto_env
    calls = []

    def fake_draft(cfg, store, job_id, force=False):
        calls.append(job_id)
        out = applications.app_dir(cfg, job_id)
        out.mkdir(parents=True, exist_ok=True)
        (out / "cover-letter.md").write_text("Dear Acme hiring team,", encoding="utf-8")
        return out

    monkeypatch.setattr(applications, "draft_application", fake_draft)
    snap = client.post("/api/label", json={"id": "mcf:0", "label": "interested"}).json()["draft"]
    assert snap["kind"] == "draft" and snap["meta"]["auto"] is True
    _wait(snap["id"])
    assert calls == ["mcf:0"] and web_jobs._JOBS[snap["id"]].status == "done"
    # Already drafted: re-marking interested (or marking it again) leaves the draft alone.
    client.post("/api/label", json={"id": "mcf:0", "label": "considering"})
    assert client.post("/api/label", json={"id": "mcf:0", "label": "interested"}).json()["draft"] is None
    assert calls == ["mcf:0"]


def test_draft_requires_mark(env):
    _, client = env
    r = client.post("/api/draft", json={"id": "mcf:0"})
    assert r.status_code == 409


DRAFT = {
    "requirements": [{"requirement": "Python", "evidence": "AI engineer, 5 years", "match": "strong"},
                     {"requirement": "Kafka", "evidence": "", "match": "gap"}],
    "resume_changes": [
        {"ref": "experience.1", "action": "replace", "field": "", "original": "Built a deploy pipeline serving 40 teams",
         "text": "Built the deploy pipeline behind agent tools for 40 teams", "risk": "safe", "why": "agents"},
        {"ref": "experience.1", "action": "insert_after", "field": "", "original": "Ran workshops & demos",
         "text": "Cut latency by 73% for 2,000 users", "risk": "stretch", "why": "y"},
        {"ref": "basics", "action": "set_field", "field": "headline", "original": "", "text": "AI Engineer, agents",
         "risk": "safe", "why": "role title"}],
    "other_suggestions": ["Lead with the platform work"],
    "cover_letter": "Dear Acme hiring team,\n\nI build agents.\n\nAlex",
    "honest_gaps": ["No Kafka experience"],
    "to_confirm": ["Team size"],
}


def test_draft_writes_files_and_flags_unsupported_numbers(env):
    cfg, client = env
    store = Store(Path(cfg["run"]["db_path"]))
    store.set_label("mcf:0", "applied", None, "admin")
    calls = []

    def fake_call(system, user, schema, model, effort, timeout, **kw):
        calls.append((system, user, model))
        return DRAFT

    out = applications.draft_application(cfg, store, "mcf:0", call=fake_call)
    system, user, model = calls[0]
    assert "<resume>" in system and "[experience.1] Northwind" in system and model == "test-model"
    assert user.startswith("<posting>") and "</posting>" in user
    notes = (out / "notes.md").read_text(encoding="utf-8")
    # 73% and 2,000 are nowhere in the resume/profile/posting; 40 is.
    assert "`73%`" in notes and "`2,000`" in notes and "`40`" not in notes
    assert "**(stretch)**" in (out / "resume-edits.md").read_text(encoding="utf-8")
    assert json.loads((out / "draft.json").read_text(encoding="utf-8"))["model"] == "test-model"

    files = client.get("/api/application", params={"id": "mcf:0"}).json()
    assert set(files) == {"cover-letter.md", "resume-edits.md", "notes.md"}
    assert client.post("/api/application/save", json={"id": "mcf:0", "name": "cover-letter.md",
                                                       "text": "edited"}).status_code == 200
    r = client.get("/api/application/download", params={"id": "mcf:0", "name": "cover-letter.md"})
    assert r.text == "edited" and "attachment" in r.headers["content-disposition"]
    assert client.post("/api/application/save", json={"id": "mcf:0", "name": "../x", "text": "x"}).status_code == 400

    # Re-drafting keeps the edited file as a backup.
    applications.draft_application(cfg, store, "mcf:0", call=fake_call)
    assert any(p.name.startswith("cover-letter.") and p.name.endswith(".bak.md") for p in out.iterdir())


def test_token_required_beyond_localhost(env):
    cfg, _ = env
    client = TestClient(create_app(cfg, token="s3cret"))
    assert client.get("/api/auth/profiles").status_code == 401
    assert client.get("/api/auth/profiles", params={"token": "s3cret"}).status_code == 200
    assert client.get("/api/auth/profiles").status_code == 200  # cookie remembered
    fresh = TestClient(create_app(cfg, token="s3cret"))
    assert fresh.get("/api/auth/profiles", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert fresh.get("/api/auth/profiles", headers={"Authorization": "Bearer s3cret"}).status_code == 200


def _wait(job_id):
    for _ in range(100):
        if web_jobs.get_job(job_id).status != "running":
            return web_jobs.get_job(job_id)
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_fetch_job_reports_per_source_progress(env, monkeypatch):
    cfg, client = env

    def fake_collect(cfg, store, only=None, on_event=None, should_stop=None):
        for name in ("mcf", "ats"):
            on_event({"type": "source_start", "source": name})
            on_event({"type": "source_done", "source": name, "added": 2})
        return {}

    monkeypatch.setattr("kiasume.web.server.collect", fake_collect)
    snap = client.post("/api/fetch", json={}).json()
    job = _wait(snap["id"])
    assert job.status == "done" and job.done == 2 and job.total == 4  # mcf, careers_gov, workday, ats enabled
    assert [i["type"] for i in job.items] == ["source_start", "source_done"] * 2


def test_fetch_refused_while_cli_fetch_holds_lock(env):
    from kiasume.locks import fetch_lock

    cfg, client = env
    with fetch_lock(cfg):
        r = client.post("/api/fetch", json={})
    assert r.status_code == 409


def test_pgrep_pattern_matches_cli_runs_only():
    import re

    pattern = re.compile(r"kiasume (classify|run)( |$)")
    assert pattern.search("/x/.venv/bin/python3 /x/.venv/bin/kiasume classify")
    assert pattern.search("uv run kiasume run --limit 5")
    assert not pattern.search("/x/.venv/bin/kiasume linkedin-session")
    assert not pattern.search("uv run kiasume runner")


def test_additional_info_persists_without_drafting(env):
    cfg, client = env
    before = set(web_jobs._JOBS)
    assert client.get("/api/posting", params={"id": "mcf:0"}).json()["additional_info"] == ""
    r = client.post("/api/application/extra", json={"id": "mcf:0", "text": "  Built an eval harness for 40 agents.\n"})
    assert r.status_code == 200
    d = client.get("/api/posting", params={"id": "mcf:0"}).json()
    assert d["additional_info"] == "Built an eval harness for 40 agents."
    assert d["application"] == []  # stored next to the drafts, but is not one
    assert not any(j.kind == "draft" for i, j in web_jobs._JOBS.items() if i not in before)
    assert client.post("/api/application/extra", json={"id": "nope", "text": "x"}).status_code == 404


def test_draft_prompt_includes_additional_info_as_a_source(env):
    cfg, _ = env
    store = Store(Path(cfg["run"]["db_path"]))
    store.set_label("mcf:0", "applied", None, "admin")
    calls = []

    def fake_call(system, user, schema, model, effort, timeout, **kw):
        calls.append(system)
        return {**DRAFT, "resume_changes": [], "cover_letter": "I ran evals for 40 agents and cut costs by 73%."}

    out = applications.draft_application(cfg, store, "mcf:0", call=fake_call)
    assert "<additional_information>" not in calls[0]

    applications.save_extra(cfg, "mcf:0", "Built an eval harness for 40 agents {not a format field}.")
    out = applications.draft_application(cfg, store, "mcf:0", call=fake_call)
    assert "<additional_information>" in calls[1] and "40 agents {not a format field}" in calls[1]
    notes = (out / "notes.md").read_text(encoding="utf-8")
    assert "`40`" not in notes and "`73%`" in notes  # 40 is backed by the user's text, 73% by nothing

    # The user's writing style notes go into every draft's prompt and back its numbers too.
    assert "<writing_style>" not in calls[1]
    (Path(cfg["user"]["dir"]) / applications.STYLE).write_text("Sign as Alex Tan. Cut costs by 73%.", encoding="utf-8")
    out = applications.draft_application(cfg, store, "mcf:0", call=fake_call)
    assert "<writing_style>" in calls[2] and "Sign as Alex Tan" in calls[2]
    assert "`73%`" not in (out / "notes.md").read_text(encoding="utf-8")


def test_ui_launchd_job_starts_at_login_and_stays_up():
    import plistlib

    from kiasume.schedule import render_plist

    P = PurePosixPath  # a macOS file, whatever OS the tests run on
    d = plistlib.loads(render_plist("ui", "/bin/uv", P("/repo"), P("/repo/data/ui.log"), "/bin").encode())
    assert d["Label"] == "com.kiasume.ui" and d["RunAtLoad"] and d["KeepAlive"]
    assert d["ProgramArguments"][-2:] == ["kiasume", "ui"]  # default bind: 127.0.0.1:18780
    assert d["StandardOutPath"] == "/repo/data/ui.log" and d["EnvironmentVariables"]["PATH"] == "/bin"


def test_systemd_units_keep_the_ui_up_and_time_linkedin():
    from kiasume.schedule import render_systemd

    P = PurePosixPath  # Linux files, whatever OS the tests run on
    ui = render_systemd("ui", "/home/a/.local/bin/uv", P("/home/a/my repo"), P("/home/a/my repo/data/ui.log"),
                        "/usr/bin")["kiasume-ui.service"]
    assert 'ExecStart="/home/a/.local/bin/uv" "run" "--project" "/home/a/my repo" "kiasume" "ui"' in ui
    assert "Restart=always" in ui and "WantedBy=default.target" in ui and 'Environment="PATH=/usr/bin"' in ui
    li = render_systemd("linkedin", "/bin/uv", P("/repo"), P("/repo/data/l.log"), "/bin")
    assert "Type=oneshot" in li["kiasume-linkedin.service"]
    assert "OnUnitActiveSec=30min" in li["kiasume-linkedin.timer"]


def test_windows_tasks_run_windowless_and_log_to_a_file():
    import xml.etree.ElementTree as ET

    from kiasume.schedule import render_task

    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    ui = ET.fromstring(render_task("ui", r"C:\r\.venv\Scripts\pythonw.exe", Path(r"C:\r"),
                                   Path(r"C:\my data\ui.log")).split("\n", 1)[1])
    assert ui.find(".//t:LogonTrigger", ns) is not None and ui.find(".//t:RestartOnFailure", ns) is not None
    assert ui.find(".//t:Command", ns).text.endswith("pythonw.exe")
    assert ui.find(".//t:Arguments", ns).text == '-m kiasume --log "C:\\my data\\ui.log" ui'
    li = ET.fromstring(render_task("linkedin", "pythonw.exe", Path("C:/r"), Path("C:/r/l.log")).split("\n", 1)[1])
    assert li.find(".//t:Repetition/t:Interval", ns).text == "PT30M"


def test_log_flag_sends_output_to_a_file(tmp_path, monkeypatch, capsys):
    import sys

    from kiasume import cli

    monkeypatch.setattr(sys, "stdout", sys.stdout)
    monkeypatch.setattr(sys, "stderr", sys.stderr)
    log = tmp_path / "logs" / "x.log"
    cli.main(["--log", str(log), "schedule", "status", "--only", "ui"])
    sys.stdout.flush()
    assert "ui" in log.read_text(encoding="utf-8")


def test_considering_is_a_label_and_a_view(env):
    _, client = env
    assert client.post("/api/label", json={"id": "mcf:0", "label": "considering"}).status_code == 200
    assert [r["id"] for r in client.get("/api/postings?label=considering&fit=strong,maybe,no").json()] == ["mcf:0"]
    assert client.get("/api/posting", params={"id": "mcf:0"}).json()["can_draft"] is False
    assert client.post("/api/label", json={"id": "mcf:0", "label": "maybe"}).status_code == 422


def test_marking_without_a_note_keeps_the_saved_one(env):
    _, client = env
    mark = lambda **body: client.post("/api/label", json={"id": "mcf:0", **body}).json()["note"]  # noqa: E731
    saved = lambda: client.get("/api/posting", params={"id": "mcf:0"}).json()["user_note"]  # noqa: E731
    assert mark(label="considering", note="good team") == saved() == "good team"
    assert mark(label="interested") == saved() == "good team"  # a shortcut key or a swipe: no note sent
    assert mark(label="interested", note="") is None and saved() is None  # cleared on purpose
    mark(label="interested", note="again")
    assert mark(label=None) is None and saved() is None


def test_search_takes_percent_and_underscore_literally(env):
    cfg, client = env
    store = Store(Path(cfg["run"]["db_path"]))
    store.db.execute("UPDATE jobs SET title = 'Engineer, 100% remote' WHERE id = 'mcf:0'")
    store.db.execute(r"UPDATE jobs SET title = 'C:\dev_ops' WHERE id = 'mcf:2'")
    store.db.commit()
    store.close()
    found = lambda q: [p["id"] for p in client.get("/api/postings", params={"q": q}).json()]  # noqa: E731
    assert found("100%") == found("%") == ["mcf:0"]
    assert found("_") == found("\\") == ["mcf:2"]
    assert len(found("acme")) == 3


def test_running_jobs_are_never_evicted(monkeypatch):
    monkeypatch.setattr(web_jobs, "_JOBS", type(web_jobs._JOBS)())
    go = threading.Event()
    waiting = [web_jobs.start_job("draft", lambda job: go.wait(10), meta={"key": i}) for i in range(web_jobs.MAX_JOBS + 5)]
    try:
        assert all(web_jobs.running("draft", i) is job for i, job in enumerate(waiting))
    finally:
        go.set()
    for _ in range(200):
        if all(j.status == "done" for j in waiting):
            break
        time.sleep(0.01)
    last = web_jobs.start_job("draft", lambda job: None)
    assert len(web_jobs._JOBS) == web_jobs.MAX_JOBS and web_jobs.get_job(last.id) is last
