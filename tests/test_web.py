import copy
import json
import time
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from jobs_filter import applications
from jobs_filter.config import load_config
from jobs_filter.locks import classify_lock
from jobs_filter.models import Job
from jobs_filter.store import Store
from jobs_filter.web import jobs as web_jobs
from jobs_filter.web.server import create_app

RESULT = {"summary": "Builds agents", "reasons": ["agents"], "gaps": ["Kafka"], "red_flags": [],
          "role_type": "ai_engineering", "seniority_match": "match", "swe_depth_required": "medium",
          "remote_eligibility": "not_remote", "interest_signals": [], "score": 80, "fit": "strong"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg = copy.deepcopy(load_config())
    cfg["run"]["db_path"] = str(tmp_path / "jobs.db")
    resume = tmp_path / "resume.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Alex\nAI Engineer, 5 years. Built a deploy pipeline serving 40 teams.")
    doc.save(resume)
    cfg["applications"] = {"resume": str(resume), "model": "test-model"}
    profile = tmp_path / "profile.md"
    profile.write_text("Wants agent platforms.")
    cfg["classifier"]["profile"] = str(profile)
    # Never see processes outside the test (the real CLI may be running a classify).
    monkeypatch.setattr("jobs_filter.web.server.other_processes", lambda pattern: [])

    store = Store(tmp_path / "jobs.db")
    for i, (fit, score, source) in enumerate([("strong", 80, "mcf"), ("maybe", 60, "greenhouse"), ("no", 10, "mcf")]):
        job = Job(source=source, native_id=str(i), url=f"https://x/{i}", title=f"AI Engineer {i}", company="Acme",
                  location="Singapore", description="Requirements: Python, agents, 3+ years.")
        store.insert(job, "new")
        store.save_classification(job.id, "claude-cli", "haiku", {**RESULT, "fit": fit, "score": score}, "h")
    store.close()
    return cfg, TestClient(create_app(cfg))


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
    with classify_lock(cfg):
        r = client.post("/api/rank", json={})
    assert r.status_code == 409 and "command line" in r.json()["detail"]


def test_rank_job_streams_progress(env, monkeypatch):
    cfg, client = env

    def fake_classify(cfg, store, limit=None, workers=None, on_event=None, should_stop=None, **kw):
        on_event({"type": "start", "total": 2})
        on_event({"type": "result", "id": "a", "done": 1, "total": 2})
        on_event({"type": "result", "id": "b", "done": 2, "total": 2})
        return type("R", (), {"done": 2, "failed": []})()

    monkeypatch.setattr("jobs_filter.web.server.classify_pending", fake_classify)
    snap = client.post("/api/rank", json={}).json()
    for _ in range(50):
        if web_jobs.get_job(snap["id"]).status != "running":
            break
        time.sleep(0.05)
    body = client.get(f"/api/jobs/{snap['id']}/events").text
    assert body.count("event: item") == 3 and "event: end" in body and '"status": "done"' in body


def test_marking_never_starts_a_draft(env):
    cfg, client = env
    assert client.post("/api/label", json={"id": "mcf:0", "label": "applied"}).status_code == 200
    assert not any(j.kind == "draft" for j in web_jobs._JOBS.values())
    assert not applications.app_dir(cfg, "mcf:0").exists()


def test_draft_requires_mark(env):
    _, client = env
    r = client.post("/api/draft", json={"id": "mcf:0"})
    assert r.status_code == 409


DRAFT = {
    "requirements": [{"requirement": "Python", "evidence": "AI Engineer, 5 years", "match": "strong"},
                     {"requirement": "Kafka", "evidence": "", "match": "gap"}],
    "headline": "AI engineer for agent platforms",
    "tailored_summary": "AI engineer with 5 years building agent infrastructure.",
    "bullet_edits": [{"original": "Built a deploy pipeline", "rewrite": "Built a deploy pipeline serving 40 teams",
                      "risk": "safe", "why": "relevant"},
                     {"original": "x", "rewrite": "Cut latency by 73% for 2,000 users", "risk": "stretch", "why": "y"}],
    "other_suggestions": ["Lead with the platform work"],
    "cover_letter": "Dear Acme hiring team,\n\nI build agents.\n\nAlex",
    "honest_gaps": ["No Kafka experience"],
    "to_confirm": ["Team size"],
}


def test_draft_writes_files_and_flags_unsupported_numbers(env):
    cfg, client = env
    store = Store(Path(cfg["run"]["db_path"]))
    store.set_label("mcf:0", "applied", None)
    calls = []

    def fake_call(system, user, schema, model, effort, timeout):
        calls.append((system, user, model))
        return DRAFT

    out = applications.draft_application(cfg, store, "mcf:0", call=fake_call)
    system, user, model = calls[0]
    assert "<resume>" in system and "deploy pipeline" in system and model == "test-model"
    assert user.startswith("<posting>") and "</posting>" in user
    notes = (out / "notes.md").read_text()
    # 73% and 2,000 are nowhere in the resume/profile/posting; 40 and 5 are.
    assert "`73%`" in notes and "`2,000`" in notes and "`40`" not in notes
    assert "**(stretch)**" in (out / "resume-edits.md").read_text()
    assert json.loads((out / "draft.json").read_text())["model"] == "test-model"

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
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status", params={"token": "s3cret"}).status_code == 200
    assert client.get("/api/status").status_code == 200  # cookie remembered
    fresh = TestClient(create_app(cfg, token="s3cret"))
    assert fresh.get("/api/status", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert fresh.get("/api/status", headers={"Authorization": "Bearer s3cret"}).status_code == 200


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

    monkeypatch.setattr("jobs_filter.web.server.collect", fake_collect)
    snap = client.post("/api/fetch", json={}).json()
    job = _wait(snap["id"])
    assert job.status == "done" and job.done == 2 and job.total == 3  # mcf, careers_gov, ats enabled
    assert [i["type"] for i in job.items] == ["source_start", "source_done"] * 2


def test_fetch_refused_while_cli_fetch_holds_lock(env):
    from jobs_filter.locks import fetch_lock

    cfg, client = env
    with fetch_lock(cfg):
        r = client.post("/api/fetch", json={})
    assert r.status_code == 409


def test_pgrep_pattern_matches_cli_runs_only():
    import re

    pattern = re.compile(r"jobs-filter (classify|run)( |$)")
    assert pattern.search("/x/.venv/bin/python3 /x/.venv/bin/jobs-filter classify")
    assert pattern.search("uv run jobs-filter run --limit 5")
    assert not pattern.search("/x/.venv/bin/jobs-filter linkedin-session")
    assert not pattern.search("uv run jobs-filter runner")


def test_additional_info_persists_without_drafting(env):
    cfg, client = env
    assert client.get("/api/posting", params={"id": "mcf:0"}).json()["additional_info"] == ""
    r = client.post("/api/application/extra", json={"id": "mcf:0", "text": "  Built an eval harness for 40 agents.\n"})
    assert r.status_code == 200
    d = client.get("/api/posting", params={"id": "mcf:0"}).json()
    assert d["additional_info"] == "Built an eval harness for 40 agents."
    assert d["application"] == []  # stored next to the drafts, but is not one
    assert not any(j.kind == "draft" for j in web_jobs._JOBS.values())
    assert client.post("/api/application/extra", json={"id": "nope", "text": "x"}).status_code == 404


def test_draft_prompt_includes_additional_info_as_a_source(env):
    cfg, _ = env
    store = Store(Path(cfg["run"]["db_path"]))
    store.set_label("mcf:0", "applied", None)
    calls = []

    def fake_call(system, user, schema, model, effort, timeout):
        calls.append(system)
        return {**DRAFT, "cover_letter": "I ran evals for 40 agents and cut costs by 73%."}

    out = applications.draft_application(cfg, store, "mcf:0", call=fake_call)
    assert "<additional_information>" not in calls[0]

    applications.save_extra(cfg, "mcf:0", "Built an eval harness for 40 agents {not a format field}.")
    out = applications.draft_application(cfg, store, "mcf:0", call=fake_call)
    assert "<additional_information>" in calls[1] and "40 agents {not a format field}" in calls[1]
    notes = (out / "notes.md").read_text()
    assert "`40`" not in notes and "`73%`" in notes  # 40 is backed by the user's text, 73% by nothing


def test_ui_launchd_job_starts_at_login_and_stays_up():
    import plistlib

    from jobs_filter.cli import render_plist

    d = plistlib.loads(render_plist("ui", "/bin/uv", Path("/repo"), Path("/repo/data/ui.log"), "/bin").encode())
    assert d["Label"] == "com.jobsfilter.ui" and d["RunAtLoad"] and d["KeepAlive"]
    assert d["ProgramArguments"][-2:] == ["jobs-filter", "ui"]  # default bind: 127.0.0.1:18780
    assert d["StandardOutPath"] == "/repo/data/ui.log" and d["EnvironmentVariables"]["PATH"] == "/bin"
