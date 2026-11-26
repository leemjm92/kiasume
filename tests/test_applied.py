import base64
import json
from datetime import date
from pathlib import Path

import pytest

from kiasume import applications, resume
from kiasume.store import Store
from tests.test_web import DRAFT, env  # noqa: F401  (fixture)


@pytest.fixture
def printed(monkeypatch):
    """Rendering monkeypatched: records each HTML page instead of starting Chrome."""
    pages = []

    def fake(html_text, page):
        pages.append(html_text)
        return b"%PDF-fake " + str(len(pages)).encode()

    monkeypatch.setattr("kiasume.resume.render_pdf", fake)
    return pages


def test_applied_without_a_draft_snapshots_the_master(env, printed):  # noqa: F811
    cfg, client = env
    r = client.post("/api/applied", json={"id": "mcf:0", "on_date": "2026-10-20", "note": "via the portal"}).json()
    assert r["snapshot_error"] is None and r["sent"]
    app = r["application"]
    assert (app["stage"], app["applied_on"], app["label"]) == ("applied", "2026-10-20", "applied")
    assert app["events"][0]["note"] == "via the portal" and app["events"][0]["meta"] == {"sent": r["sent"]}

    folder = applications.app_dir(cfg, "mcf:0") / "sent" / r["sent"]
    assert sorted(p.name for p in folder.iterdir()) == ["resume.json", "resume.pdf", "sent.json"]
    assert json.loads((folder / "resume.json").read_text(encoding="utf-8"))["basics"]["name"] == "Alex"
    assert len(printed) == 1 and "Senior Technologist" in printed[0]
    assert json.loads((folder / "sent.json").read_text(encoding="utf-8"))["resume"] == "master"

    d = client.get("/api/posting", params={"id": "mcf:0"}).json()
    assert d["user_label"] == "applied" and [s["stamp"] for s in d["sent"]] == [r["sent"]]
    assert d["sent"][0]["files"] == ["resume.pdf", "resume.json"] and d["has_letter"] is False
    assert d["application"] == []  # not a draft
    dl = client.get("/api/applications/sent", params={"id": "mcf:0", "stamp": r["sent"], "name": "resume.pdf"})
    assert dl.content == b"%PDF-fake 1" and "Alex Resume - Acme.pdf" in dl.headers["content-disposition"]
    for bad in ({"stamp": "../..", "name": "resume.pdf"}, {"stamp": r["sent"], "name": "sent.json"},
                {"stamp": r["sent"], "name": "cover-letter.pdf"}):
        assert client.get("/api/applications/sent", params={"id": "mcf:0", **bad}).status_code == 404

    # Choices that don't exist for this posting are refused before anything is recorded.
    assert client.post("/api/applied", json={"id": "mcf:2", "resume": "tailored"}).status_code == 400
    assert client.post("/api/applied", json={"id": "mcf:2", "cover": "drafted"}).status_code == 400
    assert client.post("/api/applied", json={"id": "nope"}).status_code == 404
    assert [a["id"] for a in client.get("/api/applications").json()] == ["mcf:0"]


def test_applied_with_a_draft_sends_the_tailored_copy_and_letter(env, printed):  # noqa: F811
    cfg, client = env
    store = Store(Path(cfg["run"]["db_path"]))
    store.set_label("mcf:0", "interested", "agents", "admin")
    applications.draft_application(cfg, store, "mcf:0", call=lambda *a, **kw: DRAFT)
    copy_ = json.loads(applications.tailored_path(cfg, "mcf:0").read_text(encoding="utf-8"))
    copy_["basics"]["headline"] = "Agent platforms"
    resume.save(applications.tailored_path(cfg, "mcf:0"), copy_)

    d = client.get("/api/posting", params={"id": "mcf:0"}).json()
    assert d["tailored_resume"] and d["has_letter"] and d["events"] == []
    r = client.post("/api/applied", json={"id": "mcf:0", "resume": "tailored", "cover": "drafted"}).json()
    folder = applications.app_dir(cfg, "mcf:0") / "sent" / r["sent"]
    assert {p.name for p in folder.iterdir()} == {"resume.pdf", "resume.json", "cover-letter.pdf", "cover-letter.md",
                                                  "sent.json"}
    assert "Agent platforms" in printed[0] and "I build agents." in printed[1]
    assert (folder / "cover-letter.md").read_text(encoding="utf-8").startswith("Dear Acme hiring team,")
    assert r["application"]["applied_on"] == date.today().isoformat()
    d = client.get("/api/posting", params={"id": "mcf:0"}).json()
    assert (d["user_label"], d["user_note"]) == ("applied", "agents")  # the mark's note is kept
    dl = client.get("/api/applications/sent", params={"id": "mcf:0", "stamp": r["sent"], "name": "cover-letter.pdf"})
    assert "Alex Cover Letter - Acme.pdf" in dl.headers["content-disposition"]

    # Applying again (a better copy, an uploaded letter): one applied event, its date moves, a second snapshot.
    pdf = b"%PDF-1.7 my own letter"
    again = client.post("/api/applied", json={"id": "mcf:0", "on_date": "2026-10-30", "cover": "upload",
                                              "cover_pdf_base64": base64.b64encode(pdf).decode()}).json()
    assert [e["stage"] for e in again["application"]["events"]] == ["applied"]
    assert again["application"]["applied_on"] == "2026-10-30" and again["sent"] != r["sent"]
    sent = client.get("/api/posting", params={"id": "mcf:0"}).json()["sent"]
    assert [s["stamp"] for s in sent] == [again["sent"], r["sent"]]
    upload = applications.app_dir(cfg, "mcf:0") / "sent" / again["sent"] / "cover-letter.pdf"
    assert upload.read_bytes() == pdf
    bad = client.post("/api/applied", json={"id": "mcf:0", "cover": "upload",
                                            "cover_pdf_base64": base64.b64encode(b"hello").decode()})
    assert bad.status_code == 400

    # Discarding the whole draft keeps the record of what was sent.
    assert client.post("/api/application/discard", json={"id": "mcf:0", "mode": "all"}).status_code == 200
    assert [s["stamp"] for s in client.get("/api/posting", params={"id": "mcf:0"}).json()["sent"]] == \
        [again["sent"], r["sent"]]
    assert client.post("/api/application/discard", json={"id": "mcf:0", "mode": "all"}).status_code == 404


def test_applied_is_recorded_even_when_printing_fails(env, monkeypatch):  # noqa: F811
    cfg, client = env

    def broken(html_text, page):
        raise RuntimeError("Chrome is not installed")

    monkeypatch.setattr("kiasume.resume.render_pdf", broken)
    r = client.post("/api/applied", json={"id": "mcf:0"}).json()
    assert r["sent"] is None and "Chrome" in r["snapshot_error"]
    assert r["application"]["stage"] == "applied"
    assert not (applications.app_dir(cfg, "mcf:0") / "sent").exists()


def test_letter_html():
    page = resume.letter_html("# Cover letter\n\nDear team,\n\nI **built** <agents>.\nSecond line\n\n- one\n- two\n\nAlex\n")
    assert "Cover letter" not in page and "<p>Dear team,</p>" in page
    assert "<p>I <b>built</b> &lt;agents&gt;.<br>Second line</p>" in page
    assert "<ul><li>one</li><li>two</li></ul>" in page and "@page{size:A4" in page


@pytest.mark.skipif(not resume.CHROME.exists(), reason="needs Google Chrome")
def test_real_letter_pdf_with_chrome():
    import pymupdf

    pdf = resume.render_pdf(resume.letter_html("Dear Acme hiring team,\n\n- agents\n\nAlex"), "a4")
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    assert len(doc) == 1 and "Dear Acme hiring team" in doc[0].get_text()
    assert abs(doc[0].rect.width - 595.3) < 1
