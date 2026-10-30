import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jobs_filter import applications, resume
from jobs_filter.store import Store
from jobs_filter.web.server import create_app
from tests.test_web import DRAFT, env  # noqa: F401  (fixture)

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
def jenv(env, tmp_path):  # noqa: F811
    cfg, _ = env
    path = tmp_path / "resume.json"
    path.write_text(json.dumps(RESUME))
    cfg["applications"] = {**cfg["applications"], "resume": str(path), "photo": str(tmp_path / "none.png")}
    return cfg, TestClient(create_app(cfg)), path


def test_prompt_text_tags_items_and_flags_hidden():
    text = resume.to_text(RESUME)
    assert "[experience.1] Northwind | Senior Technologist | Dec 2024 - Present" in text
    assert "  - Built a deploy pipeline serving 40 teams" in text and "Ran workshops & demos" in text
    assert "[experience.2] (hidden in the master resume) Research Assistant" in text
    assert "[projects.1] Chatbot | 2023" in text and "  Served 500+ students" in text
    assert "Python, FastAPI" in text and "## Summary [summary]" in text


def test_apply_tailoring_changes_only_the_copy():
    draft = {**DRAFT, "bullet_edits": [
        {"ref": "experience.1", "original": "Built a deploy pipeline serving 40 teams",
         "rewrite": "Built the deploy pipeline behind 40 teams' <chat> tools", "risk": "safe", "why": ""},
        {"ref": "projects.1", "original": "Served 500+ students", "rewrite": "Served 500+ learners", "risk": "safe",
         "why": ""},
        {"ref": "experience.1", "original": "Ran workshops & demos", "rewrite": "Led 40 workshops", "risk": "stretch",
         "why": ""},
        {"ref": "experience.1", "original": "Not a line in the resume", "rewrite": "x", "risk": "safe", "why": ""}],
        "tailored_resume": {"tailor": True, "why": "agent focus", "headline": "AI Engineer, agent platforms",
                            "use_tailored_summary": True, "hide": ["projects.1"], "show": ["experience.2"],
                            "section_order": ["skills"]}}
    out, skipped = resume.apply_tailoring(RESUME, draft)
    exp = out["sections"]["experience"]["items"]
    assert "Built the deploy pipeline behind 40 teams&#x27; &lt;chat&gt; tools" in exp[0]["description"] or \
        "Built the deploy pipeline behind 40 teams' &lt;chat&gt; tools" in exp[0]["description"]
    assert "Ran workshops &amp; demos" in exp[0]["description"]  # stretch: left alone
    assert out["sections"]["projects"]["items"][0]["description"] == "<p>Technical Lead<br>Served 500+ learners</p>"
    assert exp[1]["hidden"] is False and out["sections"]["projects"]["items"][0]["hidden"] is True
    assert out["basics"]["headline"] == "AI Engineer, agent platforms"
    assert out["summary"]["content"] == f"<p>{DRAFT['tailored_summary']}</p>"
    assert out["metadata"]["layout"]["pages"][0]["main"][0] == "skills"
    assert skipped == ["experience.1: Not a line in the resume"]
    assert RESUME["sections"]["experience"]["items"][0]["description"].count("40 teams</p>") == 1  # master intact


def test_render_html_respects_hidden_and_escapes():
    data = json.loads(json.dumps(RESUME))
    data["basics"]["name"] = "Mel <script>alert(1)</script>"
    data["sections"]["projects"]["items"][0]["description"] = '<p onclick="x()">ok<script>bad()</script></p>'
    page = resume.render_html(data, "a4")
    assert "&lt;script&gt;" in page and "<script>" not in page and "onclick" not in page
    assert "Research Assistant" not in page  # hidden item
    assert "Awards" not in page  # empty section
    assert "@page{size:A4" in page and "IBM Plex Serif" in page
    assert "localhost:3000" not in page  # unreachable self-hosted photo URL is dropped
    assert "@page{margin:0}" in resume.render_html(data, "free")


def test_resume_api_master_and_tailored_copy(jenv):
    cfg, client, path = jenv
    data = client.get("/api/resume").json()
    assert data["basics"]["name"] == "Alex"
    data["basics"]["headline"] = "Edited"
    assert client.post("/api/resume/save", json={"resume": data}).status_code == 200
    assert json.loads(path.read_text())["basics"]["headline"] == "Edited"
    assert len(list((path.parent / "resume-history").glob("resume.*.json"))) == 1
    assert client.post("/api/resume/save", json={"resume": {"nope": 1}}).status_code == 400

    assert client.get("/api/resume", params={"id": "mcf:0"}).status_code == 404
    assert client.post("/api/resume/tailor", json={"id": "mcf:0"}).status_code == 200
    assert client.post("/api/resume/tailor", json={"id": "mcf:0"}).status_code == 409
    assert client.get("/api/posting", params={"id": "mcf:0"}).json()["tailored_resume"] is True
    copy_ = client.get("/api/resume", params={"id": "mcf:0"}).json()
    copy_["basics"]["headline"] = "For Acme"
    client.post("/api/resume/save", json={"id": "mcf:0", "resume": copy_})
    assert client.get("/api/resume").json()["basics"]["headline"] == "Edited"  # master untouched
    html_ = client.get("/api/resume/html", params={"id": "mcf:0", "page": "free"}).text
    assert "For Acme" in html_
    assert client.get("/api/resume/html", params={"page": "letter"}).status_code == 400


def test_pdf_endpoint_names_the_file(jenv, monkeypatch):
    _, client, _ = jenv
    monkeypatch.setattr("jobs_filter.web.server.resume.render_pdf", lambda html_, page: b"%PDF-fake")
    client.post("/api/resume/tailor", json={"id": "mcf:0"})
    r = client.get("/api/resume/pdf", params={"id": "mcf:0", "page": "free"})
    assert r.content == b"%PDF-fake" and 'filename="Alex Resume - Acme.pdf"' in r.headers["content-disposition"]
    assert resume.pdf_name({"basics": {"name": "Mélvin Lee"}}, "Ácme/Co") == "Mlvin Lee Resume - cmeCo.pdf"


def test_draft_uses_json_resume_and_tailors_at_the_models_discretion(jenv):
    cfg, client, _ = jenv
    store = Store(Path(cfg["run"]["db_path"]))
    store.set_label("mcf:0", "applied", None)
    systems = []
    edit = {"ref": "experience.1", "original": "Built a deploy pipeline serving 40 teams",
            "rewrite": "Built a deploy pipeline for 40 teams", "risk": "safe", "why": ""}

    def call(tailor):
        def fake(system, user, schema, model, effort, timeout):
            systems.append(system)
            return {**DRAFT, "bullet_edits": [edit], "tailored_resume": {
                "tailor": tailor, "why": "because", "headline": "", "use_tailored_summary": False,
                "hide": [], "show": [], "section_order": []}}
        return fake

    out = applications.draft_application(cfg, store, "mcf:0", call=call(False))
    assert "[experience.1] Northwind" in systems[0] and "Fine-tuned vision models" in systems[0]
    assert not (out / "resume.json").exists()
    assert "No tailored copy; the master resume fits: because" in (out / "notes.md").read_text()

    out = applications.draft_application(cfg, store, "mcf:0", call=call(True))
    tailored = json.loads((out / "resume.json").read_text())
    assert "Built a deploy pipeline for 40 teams" in tailored["sections"]["experience"]["items"][0]["description"]
    d = client.get("/api/posting", params={"id": "mcf:0"}).json()
    assert d["tailored_resume"] is True and d["tailoring"]["why"] == "because"
    assert d["application"] == ["cover-letter.md", "notes.md", "resume-edits.md"]


@pytest.mark.skipif(not resume.CHROME.exists(), reason="needs Google Chrome")
def test_real_pdf_with_chrome():
    import pymupdf

    for page, pages in (("a4", 1), ("free", 1)):
        pdf = resume.render_pdf(resume.render_html(RESUME, page), page)
        doc = pymupdf.open(stream=pdf, filetype="pdf")
        assert len(doc) == pages and "Senior Technologist" in doc[0].get_text()
        assert abs(doc[0].rect.width - 595.3) < 1  # A4 / 210mm
