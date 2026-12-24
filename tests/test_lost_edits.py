"""Edits that used to get lost: two quick clicks, a comment added while Claude works, a print without Chrome."""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from kiasume import applications, resume, tailor
from kiasume.store import Store
from tests.test_web import RESUME, env  # noqa: F401 (env is a fixture)

RAW = [
    {"ref": "experience.1", "action": "replace", "field": "", "original": "Built a deploy pipeline serving 40 teams",
     "text": "Built the pipeline 40 teams deploy with", "risk": "safe", "why": "w"},
    {"ref": "basics", "action": "set_field", "field": "headline", "original": "", "text": "Platform engineer",
     "risk": "safe", "why": "w"},
]


@pytest.fixture
def slow_files(monkeypatch):
    """Widens the gap between reading and writing back, so an unlocked route always loses one."""
    for name in ("load_changes", "load_comments"):
        real = getattr(applications, name)
        monkeypatch.setattr(applications, name, lambda *a, real=real: (real(*a), time.sleep(0.15))[0])


def at_once(client, path, bodies):
    with ThreadPoolExecutor(len(bodies)) as pool:
        return [r.status_code for r in pool.map(lambda b: client.post(path, json=b), bodies)]


def test_two_changes_accepted_at_once_both_land(env, slow_files):  # noqa: F811
    cfg, client = env
    changes = [{**c, "unbacked": []} for c in tailor.resolve(RESUME, RAW)]
    applications.save_changes(cfg, "mcf:0", changes)
    assert at_once(client, "/api/application/change",
                   [{"id": "mcf:0", "change_id": c["id"], "action": "accept"} for c in changes]) == [200, 200]
    text = json.dumps(client.get("/api/resume", params={"id": "mcf:0"}).json())
    assert "Built the pipeline 40 teams deploy with" in text and "Platform engineer" in text
    assert client.get("/api/application/review", params={"id": "mcf:0"}).json()["changes"] == []


def test_two_comments_added_at_once_are_both_kept(env, slow_files):  # noqa: F811
    cfg, client = env
    assert at_once(client, "/api/application/comment",
                   [{"id": "mcf:0", "text": t} for t in ("one", "two")]) == [200, 200]
    assert {c["text"] for c in applications.load_comments(cfg, "mcf:0")} == {"one", "two"}


def test_a_comment_added_while_claude_revises_is_kept(env):  # noqa: F811
    cfg, client = env
    client.post("/api/application/comment", json={"id": "mcf:0", "text": "sent"})

    def fake_call(*args, **kw):
        client.post("/api/application/comment", json={"id": "mcf:0", "text": "typed meanwhile"})
        return {"resume_changes": [], "cover_letter": "", "answers": "", "reply": "Done.", "style_notes": [],
                "web_facts": []}

    store = Store(Path(cfg["run"]["db_path"]))
    applications.revise_application(cfg, store, "mcf:0", call=fake_call)
    store.close()
    assert [c["text"] for c in applications.load_comments(cfg, "mcf:0")] == ["typed meanwhile"]


def test_pdf_without_chrome_says_so(env, monkeypatch, tmp_path):  # noqa: F811
    _, client = env
    monkeypatch.setattr(resume, "CHROME", tmp_path / "none")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
    r = client.get("/api/resume/pdf")
    assert r.status_code == 503 and "Chrome didn't start" in r.json()["detail"]


def test_profile_backup_is_utf8(env, monkeypatch):  # noqa: F811
    cfg, client = env
    path = Path(cfg["classifier"]["profile"])
    path.write_text("Café, 数据\n", encoding="utf-8")
    encodings, real = [], Path.write_text

    def write_text(self, data, encoding=None, **kw):
        encodings.append(encoding)
        return real(self, data, encoding=encoding, **kw)

    monkeypatch.setattr(Path, "write_text", write_text)
    assert client.post("/api/me/settings", json={"profile": "New"}).status_code == 200
    assert encodings == ["utf-8", "utf-8"]
    assert path.with_name("profile.bak.md").read_text(encoding="utf-8") == "Café, 数据\n"
