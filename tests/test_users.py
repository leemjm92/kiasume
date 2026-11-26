import base64
import copy
import json
import random
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kiasume import onboard, users
from kiasume.config import load_config
from kiasume.filters import Rules
from kiasume.models import Job
from kiasume.store import Store
from kiasume.web.server import create_app
from tests.test_web import RESULT, env, login  # noqa: F401  (fixture)


def _join(cfg, client):
    """The admin makes a setup link; a new person uses it in their own browser."""
    path = client.post("/api/admin/invite").json()["path"]
    token = path.rsplit("/", 1)[1]
    other = TestClient(client.app)
    assert other.get("/api/auth/invite", params={"token": token}).json() == {"valid": True}
    r = other.post("/api/auth/setup", json={"token": token, "name": "Ana Tan", "password": "s3cret-pass"})
    assert r.status_code == 200 and r.json() == {"id": "ana-tan", "name": "Ana Tan", "is_admin": False, "onboarded": False}
    return other, token


def test_passwords_are_salted_hashes():
    h = users.hash_password("hunter22")
    assert h.startswith("scrypt$") and "hunter22" not in h and h != users.hash_password("hunter22")
    assert users.verify_password("hunter22", h) and not users.verify_password("hunter23", h)
    assert not users.verify_password("x", None) and not users.verify_password("x", "garbage")


def test_everything_needs_a_login(env):  # noqa: F811
    cfg, client = env
    anon = TestClient(client.app)
    assert anon.get("/api/status").status_code == 401
    assert anon.get("/api/postings").status_code == 401
    assert anon.get("/api/jobs/x/events").status_code == 401
    assert [p["id"] for p in anon.get("/api/auth/profiles").json()] == ["admin"]
    assert anon.post("/api/auth/login", json={"id": "admin", "password": "nope"}).status_code == 401
    assert client.get("/api/auth/me").json()["is_admin"] is True
    client.post("/api/auth/logout")
    assert client.get("/api/status").status_code == 401


def test_setup_link_creates_a_profile_once(env):  # noqa: F811
    cfg, client = env
    other, token = _join(cfg, client)
    assert other.get("/api/auth/me").json()["id"] == "ana-tan"
    again = TestClient(client.app).post("/api/auth/setup", json={"token": token, "name": "X", "password": "whatever1"})
    assert again.status_code == 410  # one use
    assert other.post("/api/admin/invite").status_code == 403  # only the admin invites
    store = Store(Path(cfg["run"]["db_path"]))
    assert users.verify_password("s3cret-pass", store.user("ana-tan")["pw_hash"])
    assert "s3cret-pass" not in Path(cfg["run"]["db_path"]).read_bytes().decode("latin-1")


def test_reset_is_open_for_users_but_not_the_admin(env):  # noqa: F811
    cfg, client = env
    other, _ = _join(cfg, client)
    anon = TestClient(client.app)
    assert anon.post("/api/auth/reset", json={"id": "admin", "password": "takeover!"}).status_code == 403
    assert anon.post("/api/auth/reset", json={"id": "ana-tan", "password": "short"}).status_code == 400
    assert anon.post("/api/auth/reset", json={"id": "ana-tan", "password": "brand-new-1"}).status_code == 200
    assert other.get("/api/status").status_code == 401  # the old login stops working with the old password
    assert client.post("/api/me/password", json={"current": "x", "new": "yyyyyyyy"}).status_code == 403  # admin: CLI


def test_marks_and_ranks_are_per_user(env):  # noqa: F811
    cfg, client = env
    other, _ = _join(cfg, client)
    client.post("/api/label", json={"id": "mcf:0", "label": "applied"})
    assert other.get("/api/postings").json() == []  # nothing ranked for Ana yet
    store = Store(Path(cfg["run"]["db_path"]))
    store.save_classification("mcf:0", "claude-cli", "haiku", {**RESULT, "score": 33, "fit": "weak"}, "h", "ana-tan")
    mine = other.get("/api/postings").json()
    assert [(p["id"], p["score"], p["label"]) for p in mine] == [("mcf:0", 33, None)]
    assert client.get("/api/posting", params={"id": "mcf:0"}).json()["score"] == 80
    assert other.get("/api/facets").json()["fit"] == {"weak": 1}


def test_settings_merge_into_fetching(env):  # noqa: F811
    cfg, client = env
    other, _ = _join(cfg, client)
    assert client.post("/api/me/settings", json={"queries": ["x"]}).status_code == 400  # admin: config.toml
    r = other.post("/api/me/settings", json={
        "profile": "# Ana\nWants data analyst roles.", "queries": ["data analyst", " "],
        "title_include": ["analy"], "title_exclude": ["intern"],
        "companies": [{"name": "Shopee", "ats": "lever", "slug": "Shopee"}], "onboarded": True})
    assert r.status_code == 200
    s = other.get("/api/me/settings").json()
    assert s["queries"] == ["data analyst"] and s["companies"][0]["slug"] == "shopee" and s["onboarded"] is True
    store = Store(Path(cfg["run"]["db_path"]))
    base = load_config()
    mcf = users.source_config(base, store, "mcf")["queries"]
    assert "data analyst" in mcf and "AI engineer" in mcf
    assert ("lever", "shopee") in {(c["ats"], c["slug"]) for c in users.source_config(base, store, "ats")["companies"]}

    # A title is fetched if anyone keeps it; each user only ranks / sees what they keep.
    rules = Rules.from_config({**base["filters"], **base["sources"]["ats"]["filters"]},
                              titles=users.compiled_title_rules(base, store, "ats"))
    job = lambda t: Job(source="greenhouse", native_id=t, url="u", title=t, location="Singapore")  # noqa: E731
    assert rules.reject_reason(job("Marketing Analyst")) is None  # Alex drops it, Ana keeps it
    assert rules.reject_reason(job("Data Analyst Intern")) is not None  # both drop it
    store.insert(job("Marketing Analyst"), "new")
    ana, admin = store.user("ana-tan"), store.user("admin")
    assert [r["title"] for r in store.pending("ana-tan", users.visible_to(base, ana))] == ["Marketing Analyst"]
    assert "Marketing Analyst" not in [r["title"] for r in store.pending("admin", users.visible_to(base, admin))]


def test_linkedin_rounds_take_turns(tmp_path):
    from kiasume.linkedin_session import LinkedInSession

    cfg = copy.deepcopy(load_config())
    cfg["run"]["db_path"] = str(tmp_path / "db.sqlite")
    cfg["sources"]["linkedin"] = {**cfg["sources"]["linkedin"], "queries": ["m1", "m2"], "queries_per_round": [1, 1]}
    store = Store(tmp_path / "db.sqlite")
    store.add_user("admin", "Alex", is_admin=True)
    store.add_user("ana", "Ana", settings={"onboarded": True, "queries": ["a1", "a2"]})
    session = LinkedInSession(cfg, store, rng=random.Random(3))
    st = session._start_or_resume()
    picks = [session._next_queries(st)[0] for _ in range(4)]
    owners = ["ana" if q.startswith("a") else "admin" for q in picks]
    assert owners == ["admin", "ana", "admin", "ana"] and st["owners"]["ana"] == ["a1", "a2"]


def test_first_start_makes_the_single_user_the_admin(tmp_path):
    cfg = copy.deepcopy(load_config())
    cfg["run"]["db_path"] = str(tmp_path / "jobs.db")
    (tmp_path / "resume.json").write_text(json.dumps({"basics": {"name": "Alex L"}, "sections": {}}), encoding="utf-8")
    (tmp_path / "applications" / "mcf_1").mkdir(parents=True)
    profile = tmp_path / "profile.md"
    profile.write_text("me", encoding="utf-8")
    cfg["applications"] = {"resume": str(tmp_path / "resume.json"), "photo": str(tmp_path / "none.png")}
    cfg["classifier"]["profile"] = str(profile)
    store = Store(tmp_path / "jobs.db")
    store.insert(Job(source="mcf", native_id="1", url="u", title="t"), "new")
    store.db.execute("UPDATE jobs SET user_label = 'applied'")
    store.db.execute("INSERT INTO classifications VALUES ('mcf:1','b','m','strong',90,'{}','h','2026-01-01')")
    summary = users.ensure_admin(cfg, store)
    assert "1 marks, 1 rankings" in summary
    d = tmp_path / "users" / "admin"
    assert (d / "resume.json").exists() and (d / "applications" / "mcf_1").is_dir() and (d / "profile.md").read_text(encoding="utf-8") == "me"
    assert profile.exists()  # copied, not moved
    assert store.user("admin")["name"] == "Alex L" and store.get("mcf:1", "admin")["user_label"] == "applied"
    assert users.ensure_admin(cfg, store) is None  # once


PARSED = {
    "name": "Ana Tan", "headline": "Data analyst", "email": "ana@example.com", "phone": "", "location": "Singapore",
    "website": "", "links": [{"label": "LinkedIn", "url": "https://linkedin.com/in/ana"}],
    "summary": "Analyst with 4 years in retail.",
    "experience": [{"company": "Shopee", "position": "Data Analyst", "location": "", "period": "2022 - Present",
                    "intro": "", "bullets": ["Built dashboards for 30 teams", "Cut report time by 50%"]}],
    "education": [{"school": "NUS", "degree": "BSc", "area": "Statistics", "grade": "", "location": "",
                   "period": "2016 - 2020", "bullets": []}],
    "projects": [], "skills": [{"name": "Tools", "keywords": ["SQL", "Python"]}], "certifications": [],
    "awards": [], "languages": [{"language": "English", "fluency": "Native"}], "volunteer": [], "publications": [],
}


def _pdf(text: str) -> bytes:
    import pymupdf

    doc = pymupdf.open()
    doc.new_page().insert_textbox(pymupdf.Rect(40, 40, 560, 800), text)
    return doc.tobytes()


def test_onboarding_parses_the_pdf_and_suggests(env, monkeypatch):  # noqa: F811
    cfg, client = env
    other, _ = _join(cfg, client)
    calls = []

    def fake(system, user, schema, model, effort, timeout, **kw):
        calls.append((system, user, schema))
        if schema is onboard.PARSE_SCHEMA:
            return PARSED
        return {"profile_md": "# Candidate profile\n...", "queries": ["data analyst", "business analyst"],
                "title_include": ["analy"], "title_exclude": ["intern"], "notes": "",
                "companies": [{"name": "Shopee", "ats": "lever", "slug": "shopee"},
                              {"name": "Nowhere", "ats": "unknown", "slug": "nowhere-xyz"}]}

    monkeypatch.setattr(onboard, "run_claude_cli", fake)
    monkeypatch.setattr(onboard.parse_resume, "__defaults__", (fake,))
    monkeypatch.setattr(onboard.suggest, "__defaults__", (fake,))
    monkeypatch.setattr(onboard, "check_companies",
                        lambda cfg, cs: [{**c, "ats": "lever", "jobs": 12} for c in cs if c["slug"] == "shopee"])

    b64 = lambda b: {"pdf_base64": base64.b64encode(b).decode()}  # noqa: E731
    assert other.post("/api/onboarding/resume", json=b64(b"not a pdf")).status_code == 400
    snap = other.post("/api/onboarding/resume", json=b64(_pdf("Ana Tan\nData Analyst at Shopee " * 20))).json()
    from tests.test_web import _wait
    assert _wait(snap["id"]).status == "done"
    assert "<resume>" in calls[0][1] and "Shopee" in calls[0][1]
    data = other.get("/api/resume").json()
    exp = data["sections"]["experience"]["items"][0]
    assert exp["company"] == "Shopee" and "<li><p>Cut report time by 50%</p></li>" in exp["description"]
    assert data["basics"]["customFields"][0]["icon"] == "linkedin-logo" and data["picture"]["hidden"] is True
    assert other.get("/api/onboarding/resume.pdf").content.startswith(b"%PDF")
    assert "Ana Tan" in other.get("/api/resume/html").text
    assert client.get("/api/resume").json()["basics"]["name"] == "Alex"  # the admin's own is untouched

    snap = other.post("/api/onboarding/suggest", json={"answers": {"target_roles": "data analyst"}}).json()
    assert _wait(snap["id"]).status == "done"
    sug = other.get("/api/onboarding/suggestions").json()
    assert sug["queries"] == ["data analyst", "business analyst"] and [c["slug"] for c in sug["companies"]] == ["shopee"]
    assert "target roles: data analyst" in calls[-1][1]


def test_to_resume_renders_like_the_admins():
    from kiasume import resume

    data = onboard.to_resume(PARSED, has_photo=False)
    page = resume.render_html(data, "a4")
    assert "Built dashboards for 30 teams" in page and "Statistics" in page
    assert "[experience.1] Shopee | Data Analyst | 2022 - Present" in resume.to_text(data)



def test_fresh_admin_onboards_and_searches_from_settings(tmp_path):
    """A fresh install (no resume yet): the admin goes through onboarding like an invited profile, and
    their search terms come from their settings, not config.toml's."""
    cfg = copy.deepcopy(load_config())
    cfg["run"]["db_path"] = str(tmp_path / "jobs.db")
    cfg["classifier"]["profile"] = str(tmp_path / "profile.md")  # none yet
    cfg["sources"]["mcf"]["queries"] = ["config term"]
    client = TestClient(create_app(cfg))
    login(cfg, client, "admin")
    assert client.get("/api/auth/me").json() == {"id": "admin", "name": "Admin", "is_admin": True, "onboarded": False}
    store = Store(tmp_path / "jobs.db")
    assert users.user_queries(cfg, store, "mcf") == {}  # nothing fetched for them until they're set up
    assert "config" not in client.get("/api/me/settings").json()
    r = client.post("/api/me/settings", json={"profile": "Wants data roles.", "queries": ["data analyst"],
                                               "title_include": ["analy"], "onboarded": True})
    assert r.status_code == 200
    assert client.get("/api/auth/me").json()["onboarded"] is True
    assert users.user_queries(cfg, store, "mcf") == {"admin": ["data analyst"]}
    rules = Rules.from_config({}, titles=users.compiled_title_rules(cfg, store, "mcf"))
    assert rules.reject_reason(Job(source="mcf", native_id="1", url="u", title="Data Analyst", company="A",
                                   location="Singapore")) is None
    assert "no include" in rules.reject_reason(Job(source="mcf", native_id="2", url="u", title="Chef", company="A",
                                                   location="Singapore"))


def test_fresh_admin_is_named_from_their_resume(tmp_path, monkeypatch):
    cfg = copy.deepcopy(load_config())
    cfg["run"]["db_path"] = str(tmp_path / "jobs.db")
    cfg["classifier"]["profile"] = str(tmp_path / "profile.md")
    client = TestClient(create_app(cfg))
    login(cfg, client, "admin")
    monkeypatch.setattr(onboard, "parse_resume", lambda ucfg, pdf: {"basics": {"name": "Alex Tan"}})
    job = client.post("/api/onboarding/resume", json={"pdf_base64": base64.b64encode(b"%PDF-1.4 x").decode()}).json()
    with client.stream("GET", f"/api/jobs/{job['id']}/events") as r:
        r.read()
    assert client.get("/api/auth/me").json()["name"] == "Alex Tan"


def test_anyone_can_change_their_display_name(tmp_path):
    cfg = copy.deepcopy(load_config())
    cfg["run"]["db_path"] = str(tmp_path / "jobs.db")
    cfg["classifier"]["profile"] = str(tmp_path / "profile.md")
    client = TestClient(create_app(cfg))
    login(cfg, client, "admin")
    assert client.post("/api/me/settings", json={"name": "  Alex   Tan "}).status_code == 200
    assert client.get("/api/auth/me").json()["name"] == "Alex Tan"
    assert client.get("/api/auth/profiles").json()[0] == {"id": "admin", "name": "Alex Tan", "is_admin": True,
                                                         "has_password": True}
    assert client.post("/api/me/settings", json={"name": " "}).status_code == 400
