import copy
import json
from pathlib import Path

import pytest

from kiasume import applications, resume, tailor
from kiasume.store import Store
from tests.test_web import DRAFT, RESUME, env  # noqa: F401  (fixture)


def test_prompt_text_tags_items_and_flags_hidden():
    text = resume.to_text(RESUME)
    assert "[experience.1] Northwind | Senior Technologist | Dec 2024 - Present" in text
    assert "  - Built a deploy pipeline serving 40 teams" in text and "Ran workshops & demos" in text
    assert "[experience.2] (hidden in the master resume) Research Assistant" in text
    assert "[projects.1] Chatbot | 2023" in text and "  Served 500+ students" in text
    assert "Python, FastAPI" in text and "## Summary [summary]" in text


def test_description_lines_roundtrip():
    for desc in ("<p>AI for Ops</p><ul><li><p>a &amp; b</p></li><li><p>c</p></li></ul>",
                 "<p>Technical Lead<br>Served 500+ students</p>", "<p>x</p><p>y</p>", ""):
        assert resume.build_blocks(resume.parse_blocks(desc)) == desc
    assert resume.parse_blocks("<table><tr><td>x</td></tr></table>") is None


def _changes(*raw):
    return tailor.resolve(RESUME, [{"field": "", "original": "", "text": "", "risk": "safe", "why": "", **r} for r in raw])


def test_changes_apply_to_a_copy_and_follow_the_item():
    changes = _changes(
        {"ref": "experience.1", "action": "replace", "original": "- Built a deploy pipeline serving 40 teams",
         "text": "Built the pipeline behind <chat> tools"},
        {"ref": "experience.1", "action": "insert_after", "original": "Ran workshops & demos", "text": "New line"},
        {"ref": "projects.1", "action": "delete", "original": "Technical Lead"},
        {"ref": "experience.2", "action": "show"},
        {"ref": "basics", "action": "set_field", "field": "headline", "text": "AI Engineer"},
        {"ref": "skills.1", "action": "set_field", "field": "keywords", "text": "Python, Agents"},
        {"ref": "layout", "action": "order_sections", "text": "skills, experience"},
        {"ref": "experience.1", "action": "replace", "original": "Not in the resume", "text": "x"},
        {"ref": "nope.9", "action": "hide"})
    assert changes[0]["target"] == {"kind": "item", "id": "e1"} and changes[-1]["target"] is None
    prop, applied = tailor.proposed(RESUME, changes)
    assert list(applied.values()) == [True] * 7 + [False, False]
    exp = prop["sections"]["experience"]["items"]
    assert exp[0]["description"] == ("<p>AI for Ops</p><ul><li><p>Built the pipeline behind &lt;chat&gt; tools</p></li>"
                                     "<li><p>Ran workshops &amp; demos</p></li><li><p>New line</p></li></ul>")
    assert prop["sections"]["projects"]["items"][0]["description"] == "<p>Served 500+ students</p>"
    assert exp[1]["hidden"] is False and prop["basics"]["headline"] == "AI Engineer"
    assert prop["sections"]["skills"]["items"][0]["keywords"] == ["Python", "Agents"]
    assert prop["metadata"]["layout"]["pages"][0]["main"][:3] == ["skills", "experience", "summary"]
    assert RESUME["basics"]["headline"] == ""  # the input is never touched

    # Reordering the working copy by hand doesn't break a change: it's pinned to the item id.
    moved = copy.deepcopy(RESUME)
    moved["sections"]["experience"]["items"].reverse()
    assert tailor.proposed(moved, changes[:1])[1][changes[0]["id"]] is True
    with pytest.raises(ValueError):
        tailor.accept(RESUME, changes, changes[7]["id"])


def test_review_marks_show_the_diff_and_click_targets():
    changes = _changes(
        {"ref": "experience.1", "action": "replace", "original": "Built a deploy pipeline serving 40 teams",
         "text": "Built a deploy pipeline serving 50 teams"},
        {"ref": "experience.1", "action": "insert_after", "original": "Ran workshops & demos", "text": "Added line"},
        {"ref": "projects.1", "action": "hide"})
    comments = [{"id": "k", "ref": "experience.1", "quote": "AI for Ops", "text": "say more"}]
    prop, marks = tailor.review_marks(RESUME, changes, comments)
    desc = marks.desc["e1"]
    c0, c1, c2 = (c["id"] for c in changes)
    assert f'<del class="d" data-change="{c0}">40</del>' in desc and f'<ins class="a" data-change="{c0}">50</ins>' in desc
    assert f'class="blk-add" data-change="{c1}"' in desc and 'data-quote="Added line"' in desc
    assert 'class="commented"' in desc  # the commented line is highlighted
    assert marks.items["p1"] == ("will-hide", c2)
    page = resume.render_html(prop, "a4", marks=marks)
    assert 'data-ref="experience.1"' in page and "Chatbot" in page  # a will-hide item still shows, struck through
    assert "jf-pick" in page and "postMessage" in page
    assert "jf-pick" not in resume.render_html(prop, "a4")  # PDFs have no review markup


def test_add_item_adds_a_new_item_where_asked_and_shows_it_as_added():
    changes = _changes(
        {"ref": "projects", "action": "add_item", "text": "Job tool | Oct 2026 - Present\nRanks postings <fast>\n- Built with Claude Code"},
        {"ref": "experience", "action": "add_item", "original": "experience.1", "text": "MOM | AI Engineer | 2027"},
        {"ref": "projects", "action": "insert_after", "text": "Old-style | 2025\nA line"},  # what Claude tried first
        {"ref": "awards", "action": "add_item", "text": "Prize | 2024"},  # an empty section
        {"ref": "nope", "action": "add_item", "text": "X | 2020"},
        {"ref": "projects", "action": "add_item", "text": "  "})
    assert changes[2]["action"] == "add_item"
    prop, applied = tailor.proposed(RESUME, changes)
    assert list(applied.values()) == [True] * 4 + [False, False]
    projects = prop["sections"]["projects"]["items"]
    assert [it["name"] for it in projects] == ["Old-style", "Job tool", "Chatbot"]  # each first, latest on top
    job = projects[1]
    assert job["period"] == "Oct 2026 - Present" and job["hidden"] is False and job["options"] == {}
    assert job["description"] == "<p>Ranks postings &lt;fast&gt;</p><ul><li><p>Built with Claude Code</p></li></ul>"
    exp = prop["sections"]["experience"]["items"]
    assert [it["id"] for it in exp][0] == "e1" and (exp[1]["company"], exp[1]["position"], exp[1]["period"]) == \
        ("MOM", "AI Engineer", "2027")
    assert prop["sections"]["awards"]["items"][0]["name"] == "Prize"
    assert tailor.label(changes[0], RESUME) == "Projects: new item, Job tool"

    # The new item keeps its id between builds, so accepting it is the item the review showed.
    _, marks = tailor.review_marks(RESUME, changes[:1], [])
    assert marks.items[job["id"]] == ("will-add", changes[0]["id"])
    accepted = tailor.accept(RESUME, changes, changes[0]["id"])
    assert accepted["sections"]["projects"]["items"][0]["id"] == job["id"]
    assert tailor.proposed(accepted, changes[:1])[0]["sections"]["projects"]["items"] == accepted["sections"]["projects"]["items"]
    page = resume.render_html(prop, "a4", marks=marks)
    assert "will-add" in page and "Job tool" in page

    # Placed after an item that has since gone: it no longer applies.
    gone = copy.deepcopy(RESUME)
    gone["sections"]["experience"]["items"] = gone["sections"]["experience"]["items"][1:]
    assert tailor.proposed(gone, changes[1:2])[1][changes[1]["id"]] is False


def test_letter_links_are_clickable_and_other_markup_is_escaped():
    page = resume.letter_html("I read [ORCA Part 1](https://blog.ai.gov.sg/orca/) and **liked** <b>it</b>.\n\n"
                              "- [bad](javascript:alert(1))")
    assert '<a href="https://blog.ai.gov.sg/orca/">ORCA Part 1</a>' in page and "<b>liked</b>" in page
    assert "&lt;b&gt;it&lt;/b&gt;" in page and 'href="javascript' not in page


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


def test_resume_api_master_and_tailored_copy(env):  # noqa: F811
    cfg, client = env
    path = Path(cfg["applications"]["resume"])
    data = client.get("/api/resume").json()
    data["basics"]["headline"] = "Edited"
    assert client.post("/api/resume/save", json={"resume": data}).status_code == 200
    assert json.loads(path.read_text(encoding="utf-8"))["basics"]["headline"] == "Edited"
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
    assert "For Acme" in client.get("/api/resume/html", params={"id": "mcf:0", "page": "free"}).text
    assert client.get("/api/resume/html", params={"page": "letter"}).status_code == 400


def test_pdf_endpoint_names_the_file(env, monkeypatch):  # noqa: F811
    _, client = env
    monkeypatch.setattr("kiasume.web.server.resume.render_pdf", lambda html_, page: b"%PDF-fake")
    client.post("/api/resume/tailor", json={"id": "mcf:0"})
    r = client.get("/api/resume/pdf", params={"id": "mcf:0", "page": "free"})
    assert r.content == b"%PDF-fake" and 'filename="Alex Resume - Acme.pdf"' in r.headers["content-disposition"]
    assert resume.pdf_name({"basics": {"name": "Mélvin Lee"}}, "Ácme/Co") == "Mlvin Lee Resume - cmeCo.pdf"


def test_letter_and_resume_in_one_pdf(env, monkeypatch):  # noqa: F811
    import pymupdf
    cfg, client = env

    def fake(html_, page):  # one page saying what it is and its format
        with pymupdf.open() as doc:
            doc.new_page().insert_text((72, 72), f"{'letter' if 'Dear' in html_ else 'resume'} {page}")
            return doc.tobytes()
    monkeypatch.setattr("kiasume.web.server.resume.render_pdf", fake)
    assert client.get("/api/application/pdf", params={"id": "mcf:0"}).status_code == 404  # no letter yet
    _drafted(cfg)
    (applications.app_dir(cfg, "mcf:0") / "cover-letter.md").write_text("Dear Acme,\n\nHello.\n", encoding="utf-8")
    r = client.get("/api/application/pdf", params={"id": "mcf:0", "page": "free"})
    assert 'filename="Alex Cover Letter and Resume - Acme.pdf"' in r.headers["content-disposition"]
    with pymupdf.open(stream=r.content, filetype="pdf") as doc:
        assert [p.get_text().strip() for p in doc] == ["letter a4", "resume free"]
    r = client.get("/api/application/letter.pdf", params={"id": "mcf:0"})
    assert 'filename="Alex Cover Letter - Acme.pdf"' in r.headers["content-disposition"]
    with pymupdf.open(stream=r.content, filetype="pdf") as doc:
        assert [p.get_text().strip() for p in doc] == ["letter a4"]
    assert client.get("/api/application/letter.pdf", params={"id": "nope"}).status_code == 404


def _drafted(cfg):
    store = Store(Path(cfg["run"]["db_path"]))
    store.set_label("mcf:0", "applied", None, "admin")
    calls = []

    def fake(system, user, schema, model, effort, timeout, **kw):
        calls.append({"system": system, "user": user, "schema": schema, **kw})
        if schema is applications.REVISE_SCHEMA:
            return {"resume_changes": [{"ref": "experience.1", "action": "replace", "field": "",
                                        "original": "Ran workshops & demos", "text": "Ran 37 workshops",
                                        "risk": "safe", "why": "per your comment"}],
                    "cover_letter": "", "reply": "Rewrote the workshops line."}
        return DRAFT

    applications.draft_application(cfg, store, "mcf:0", call=fake)
    return store, calls, fake


def test_draft_starts_a_session_and_proposes_changes(env):  # noqa: F811
    cfg, client = env
    _, calls, _ = _drafted(cfg)
    assert calls[0]["session_id"] and calls[0]["cwd"] == applications.sessions_dir(cfg) and not calls[0].get("resume")
    out = applications.app_dir(cfg, "mcf:0")
    assert json.loads((out / "session.json").read_text(encoding="utf-8"))["session_id"] == calls[0]["session_id"]
    assert (out / "resume.json").exists()  # the posting's working copy

    r = client.get("/api/application/review", params={"id": "mcf:0"}).json()
    assert [c["action"] for c in r["changes"]] == ["replace", "insert_after", "set_field"]
    assert r["changes"][1]["unbacked"] == ["73%", "2,000"] and r["changes"][1]["applies"] is True
    assert r["changes"][0]["label"] == "Experience: Northwind" and r["session"] is True
    page = client.get("/api/application/review/html", params={"id": "mcf:0"}).text
    assert "<ins" in page and "agent tools" in page


def test_accept_reject_and_accept_all(env):  # noqa: F811
    cfg, client = env
    _drafted(cfg)
    changes = client.get("/api/application/review", params={"id": "mcf:0"}).json()["changes"]
    client.post("/api/application/change", json={"id": "mcf:0", "change_id": changes[1]["id"], "action": "reject"})
    client.post("/api/application/change", json={"id": "mcf:0", "change_id": changes[0]["id"], "action": "accept"})
    working = client.get("/api/resume", params={"id": "mcf:0"}).json()
    assert "agent tools" in working["sections"]["experience"]["items"][0]["description"]
    assert "73%" not in working["sections"]["experience"]["items"][0]["description"]  # rejected
    assert client.get("/api/resume").json()["basics"]["headline"] == ""  # master untouched

    # A change whose line has gone (edited by hand meanwhile) can't be accepted, only rejected.
    working["sections"]["experience"]["items"][0]["description"] = "<p>rewritten by hand</p>"
    client.post("/api/resume/save", json={"id": "mcf:0", "resume": working})
    stale = applications.load_changes(cfg, "mcf:0")
    applications.save_changes(cfg, "mcf:0", [*stale, {**changes[0], "id": "stale1"}])
    assert client.post("/api/application/change", json={"id": "mcf:0", "change_id": "stale1",
                                                        "action": "accept"}).status_code == 409
    r = client.post("/api/application/change", json={"id": "mcf:0", "action": "accept"}).json()
    assert r == {"done": 1, "skipped": 1}  # accept all keeps what no longer applies
    assert client.get("/api/resume", params={"id": "mcf:0"}).json()["basics"]["headline"] == "AI Engineer, agents"
    assert [c["id"] for c in client.get("/api/application/review", params={"id": "mcf:0"}).json()["changes"]] == ["stale1"]


def test_comments_go_back_to_the_same_session(env):  # noqa: F811
    cfg, client = env
    store, calls, fake = _drafted(cfg)
    assert client.post("/api/revise", json={"id": "mcf:0"}).status_code == 400  # nothing to send
    c = client.post("/api/application/comment", json={"id": "mcf:0", "ref": "experience.1",
                                                       "quote": "Ran workshops & demos", "text": "How many?"}).json()
    client.post("/api/application/comment", json={"id": "mcf:0", "ref": "cover-letter",
                                                   "quote": "I am writing", "text": "Warmer opening"})
    client.post("/api/application/comment", json={"id": "mcf:0", "text": "drop me"})
    second = client.get("/api/application/review", params={"id": "mcf:0"}).json()["comments"][2]["id"]
    letter = applications.app_dir(cfg, "mcf:0") / "cover-letter.md"
    letter.write_text("Dear team,\nI am writing, edited by hand.\n", encoding="utf-8")
    client.post("/api/application/comment/delete", json={"id": "mcf:0", "comment_id": second})

    out = applications.revise_application(cfg, store, "mcf:0", "Keep it to one page", call=fake)
    sent = calls[-1]
    assert sent["resume"] is True and sent["session_id"] == calls[0]["session_id"]
    assert sent["system"] == calls[0]["system"]  # same system prompt as the draft
    assert '[experience.1] "Ran workshops & demos": How many?' in sent["user"] and "drop me" not in sent["user"]
    assert "Keep it to one page" in sent["user"] and "<pending_changes>" in sent["user"]
    # A comment on the letter: Claude gets the letter as it now reads and is asked for the whole of it.
    assert '[cover letter] "I am writing": Warmer opening' in sent["user"]
    assert "<cover_letter>\nDear team,\nI am writing, edited by hand.\n</cover_letter>" in sent["user"]
    assert "comments on the cover letter ask for a new cover_letter" in sent["user"]
    assert out["reply"] == "Rewrote the workshops line."

    r = client.get("/api/application/review", params={"id": "mcf:0"}).json()
    assert r["comments"] == [] and [x["text"] for x in r["changes"]] == ["Ran 37 workshops"]
    assert r["changes"][0]["unbacked"] == ["37"]  # in none of the sources: flagged for checking
    assert [t["role"] for t in r["turns"]] == ["draft", "you", "claude"]
    assert r["turns"][1]["comments"][0]["id"] == c["id"] and r["turns"][2]["reply"] == out["reply"]


def test_revise_starts_a_new_session_when_the_old_one_is_gone(env):  # noqa: F811
    from kiasume.classify import ClassifyError

    cfg, client = env
    store, calls, fake = _drafted(cfg)

    def gone_then_fake(*a, **kw):
        if kw.get("resume"):
            raise ClassifyError("claude exited 1: No conversation found with session ID: x")
        return fake(*a, **kw)

    applications.revise_application(cfg, store, "mcf:0", "Shorter", call=gone_then_fake)
    assert calls[-1]["session_id"] != calls[0]["session_id"] and calls[-1]["user"].startswith("<posting>")
    assert applications.load_session(cfg, "mcf:0")["session_id"] == calls[-1]["session_id"]


def test_discard_resume_only_keeps_the_letter_and_starts_a_new_session(env):  # noqa: F811
    cfg, client = env
    store, calls, fake = _drafted(cfg)
    first = client.get("/api/application/review", params={"id": "mcf:0"}).json()["changes"][0]["id"]
    client.post("/api/application/change", json={"id": "mcf:0", "change_id": first, "action": "accept"})
    client.post("/api/application/comment", json={"id": "mcf:0", "text": "keep me"})
    client.post("/api/application/save", json={"id": "mcf:0", "name": "cover-letter.md", "text": "my letter"})
    applications.save_extra(cfg, "mcf:0", "context")
    out = applications.app_dir(cfg, "mcf:0")
    assert (out / "resume-history").is_dir()  # the accept saved over the copy

    r = client.post("/api/application/discard", json={"id": "mcf:0", "mode": "resume"}).json()
    assert {"resume.json", "resume-history", "changes.json", "session.json"} <= set(r["moved"])
    backup = Path(cfg["user"]["dir"]) / r["backup"]
    assert backup.parent == applications.discarded_dir(cfg) and (backup / "resume.json").exists()
    assert not any((out / n).exists() for n in ("resume.json", "resume-history", "changes.json", "session.json"))
    assert (out / "cover-letter.md").read_text(encoding="utf-8") == "my letter" and applications.load_extra(cfg, "mcf:0") == "context"

    rv = client.get("/api/application/review", params={"id": "mcf:0"}).json()
    assert (rv["tailored"], rv["session"], rv["changes"], rv["turns"]) == (False, False, [], [])
    assert [c["text"] for c in rv["comments"]] == ["keep me"]
    assert client.get("/api/posting", params={"id": "mcf:0"}).json()["application"]  # still drafted
    # The next revision can't resume the old session; it starts over from the master resume.
    applications.revise_application(cfg, store, "mcf:0", "Shorter", call=fake)
    assert not calls[-1].get("resume") and calls[-1]["session_id"] != calls[0]["session_id"]
    assert "agent tools" not in calls[-1]["system"] and "Built a deploy pipeline serving 40 teams" in calls[-1]["system"]


def test_discard_all_undrafts_the_posting(env):  # noqa: F811
    cfg, client = env
    store, calls, fake = _drafted(cfg)
    first = client.get("/api/application/review", params={"id": "mcf:0"}).json()["changes"][0]["id"]
    client.post("/api/application/change", json={"id": "mcf:0", "change_id": first, "action": "accept"})

    r = client.post("/api/application/discard", json={"id": "mcf:0", "mode": "all"}).json()
    backup = Path(cfg["user"]["dir"]) / r["backup"]
    assert {"resume.json", "session.json", "cover-letter.md", "draft.json"} <= set(r["moved"])
    assert (backup / "cover-letter.md").exists() and not applications.app_dir(cfg, "mcf:0").exists()
    d = client.get("/api/posting", params={"id": "mcf:0"}).json()
    assert (d["application"], d["tailored_resume"], d["pending_changes"]) == ([], False, 0)

    applications.draft_application(cfg, store, "mcf:0", call=fake)  # a fresh draft: new session, master resume
    assert calls[-1]["session_id"] != calls[0]["session_id"] and not calls[-1].get("resume")
    assert "agent tools" not in calls[-1]["system"]
    # A second discard the same second doesn't overwrite the first backup.
    again = client.post("/api/application/discard", json={"id": "mcf:0", "mode": "all"}).json()
    assert again["backup"] != r["backup"] and backup.exists()


def test_discard_nothing_bad_mode_and_running_draft(env):  # noqa: F811
    from kiasume.web import jobs as web_jobs

    cfg, client = env
    for mode in ("all", "resume"):
        r = client.post("/api/application/discard", json={"id": "mcf:0", "mode": mode})
        assert r.status_code == 404 and "nothing to discard" in r.json()["detail"]
    applications.save_extra(cfg, "mcf:0", "context")  # a folder, but no resume work in it
    assert client.post("/api/application/discard", json={"id": "mcf:0", "mode": "resume"}).status_code == 404
    assert client.post("/api/application/discard", json={"id": "mcf:0", "mode": "both"}).status_code == 422
    assert client.post("/api/application/discard", json={"id": "nope", "mode": "all"}).status_code == 404
    assert not applications.discarded_dir(cfg).exists()

    job = web_jobs.Job("draft", lambda j: None, meta={"key": "admin:mcf:0"})  # registered, never started
    web_jobs._JOBS[job.id] = job
    try:
        assert client.post("/api/application/discard", json={"id": "mcf:0", "mode": "all"}).status_code == 409
    finally:
        del web_jobs._JOBS[job.id]
    assert applications.app_dir(cfg, "mcf:0").exists()


@pytest.mark.skipif(not resume.CHROME.exists(), reason="needs Google Chrome")
def test_real_pdf_with_chrome():
    import pymupdf

    for page in ("a4", "free"):
        pdf = resume.render_pdf(resume.render_html(RESUME, page), page)
        doc = pymupdf.open(stream=pdf, filetype="pdf")
        assert len(doc) == 1 and "Senior Technologist" in doc[0].get_text()
        assert abs(doc[0].rect.width - 595.3) < 1  # A4 / 210mm


def test_style_notes_suggested_on_revise_are_filed_by_scope(env):  # noqa: F811
    cfg, client = env
    style = Path(cfg["user"]["dir"]) / applications.STYLE
    style.write_text("# How I want my applications written\n\n## Wording\n- Short sentences.\n", encoding="utf-8")
    store, calls, fake = _drafted(cfg)
    suggested = [{"scope": "cover_letter", "note": "Never open with 'I am writing to'."},
                 {"scope": "both", "note": "Call it the Personal AI Tutor."},
                 {"scope": "resume", "note": "One-off."}]

    def with_notes(*a, **kw):
        out = fake(*a, **kw)
        return {**out, "style_notes": suggested} if a[2] is applications.REVISE_SCHEMA else out
    client.post("/api/application/comment", json={"id": "mcf:0", "ref": "cover-letter", "quote": "I am writing",
                                                   "text": "I never open like this"})
    out = applications.revise_application(cfg, store, "mcf:0", call=with_notes)
    assert "suggest it as a style note" in calls[-1]["user"] and out["style_notes"] == 3
    notes = client.get("/api/application/review", params={"id": "mcf:0"}).json()["style_notes"]
    assert [n["scope"] for n in notes] == ["cover_letter", "both", "resume"]

    post = lambda n, action, **kw: client.post("/api/application/style-note",  # noqa: E731
                                               json={"id": "mcf:0", "note_id": n["id"], "action": action, **kw})
    assert post(notes[0], "accept", note="Never open with “I am writing to”.").status_code == 200  # as edited
    post(notes[1], "accept")
    post(notes[2], "dismiss")
    assert client.get("/api/application/review", params={"id": "mcf:0"}).json()["style_notes"] == []
    assert style.read_text(encoding="utf-8") == ("# How I want my applications written\n\n## Wording\n- Short sentences.\n\n"
                                 "## Cover letter only\n- Never open with “I am writing to”.\n\n"
                                 "## Resume and cover letter\n- Call it the Personal AI Tutor.\n")
    assert post(notes[2], "accept").status_code == 404

    # The session's system prompt has the old notes: the next revision brings the new ones.
    applications.revise_application(cfg, store, "mcf:0", "Shorter", call=fake)
    assert "these replace the earlier ones" in calls[-1]["user"] and "Personal AI Tutor" in calls[-1]["user"]
    applications.add_style_note(cfg, "cover_letter", "Sign as Alex Tan.")  # into its existing section
    assert "## Cover letter only\n- Never open with “I am writing to”.\n- Sign as Alex Tan.\n\n## Resume and" in style.read_text(encoding="utf-8")


def test_a_revised_letter_waits_as_a_proposal(env):  # noqa: F811
    cfg, client = env
    store, calls, fake = _drafted(cfg)
    out = applications.app_dir(cfg, "mcf:0")
    letter = (out / "cover-letter.md").read_text(encoding="utf-8")
    new = letter.replace("I build agents.", "I build agent platforms people use.")

    def revising(*a, **kw):
        res = fake(*a, **kw)
        return {**res, "cover_letter": new} if a[2] is applications.REVISE_SCHEMA else res
    client.post("/api/application/comment", json={"id": "mcf:0", "ref": "cover-letter", "quote": "build agents",
                                                   "text": "Say which"})
    html_ = client.get("/api/application/doc/html", params={"id": "mcf:0", "doc": "cover-letter"}).text
    assert '<span class="commented">build agents.</span>' in html_ and 'data-ref="cover-letter"' in html_
    applications.revise_application(cfg, store, "mcf:0", call=revising)
    assert calls[-1]["tools"] == ("WebSearch",)
    assert (out / "cover-letter.md").read_text(encoding="utf-8") == letter  # unchanged until accepted
    assert client.get("/api/application/review", params={"id": "mcf:0"}).json()["proposed"]["cover-letter"] is True
    html_ = client.get("/api/application/doc/html", params={"id": "mcf:0", "doc": "cover-letter"}).text
    assert '<del class="d">agents.</del><ins class="a">agent platforms people use.</ins>' in html_

    applications.revise_application(cfg, store, "mcf:0", "Shorter", call=fake)  # no new letter: still waiting
    assert "<proposed_cover_letter>\n" + new.strip() in calls[-1]["user"]
    assert client.post("/api/application/doc", json={"id": "mcf:0", "doc": "cover-letter", "action": "accept"}).status_code == 200
    assert (out / "cover-letter.md").read_text(encoding="utf-8") == new and not (out / "cover-letter.proposed.md").exists()
    assert list(out.glob("cover-letter.*.bak.md"))  # the old one is kept
    assert client.post("/api/application/doc", json={"id": "mcf:0", "doc": "cover-letter", "action": "reject"}).status_code == 404


def test_draft_may_search_the_web_and_lists_what_it_found(env):  # noqa: F811
    cfg, client = env
    store = Store(Path(cfg["run"]["db_path"]))
    store.set_label("mcf:0", "applied", None, "admin")
    facts = [{"fact": "Acme, 8 Jurong Town Hall Road, Singapore 609434", "url": "https://acme.sg/contact"}]
    calls = []

    def fake(system, user, schema, *a, **kw):
        calls.append(kw)
        return {**DRAFT, "web_facts": facts,
                "cover_letter": "Acme\n8 Jurong Town Hall Road\nSingapore 609434\n\n" + DRAFT["cover_letter"]}
    out = applications.draft_application(cfg, store, "mcf:0", call=fake)
    assert calls[0]["tools"] == ("WebSearch",) and applications.load_web_facts(cfg, "mcf:0") == facts
    notes = (out / "notes.md").read_text(encoding="utf-8")
    assert "## From web searches" in notes and "https://acme.sg/contact" in notes
    assert "609434" not in notes.split("## From web searches")[0]  # backed by the search: not flagged
    assert client.get("/api/application/review", params={"id": "mcf:0"}).json()["web_facts"] == facts


def test_cli_allows_only_the_named_tools(monkeypatch):
    from kiasume import classify
    seen = []

    def run(cmd, **kw):
        seen.append(cmd)
        return type("P", (), {"returncode": 0, "stdout": '{"structured_output": {}}', "stderr": ""})()
    monkeypatch.setattr(classify.shutil, "which", lambda _: "/bin/claude")
    monkeypatch.setattr(classify.subprocess, "run", run)
    classify.run_claude_cli("s", "u", {}, "m", "low", 1)
    classify.run_claude_cli("s", "u", {}, "m", "low", 1, tools=("WebSearch",))
    assert seen[0][seen[0].index("--tools") + 1] == "" and "--allowedTools" not in seen[0]
    assert seen[1][seen[1].index("--tools") + 1] == "WebSearch" and "--allowedTools" in seen[1]


def test_questions_get_answers_reviewed_like_the_letter(env):  # noqa: F811
    cfg, client = env
    store, calls, fake = _drafted(cfg)
    out = applications.app_dir(cfg, "mcf:0")
    qs = ["Why Acme? (max 100 words)", "  ", "Your notice period?"]
    assert client.post("/api/application/questions", json={"id": "mcf:0", "questions": qs}).json()["questions"] \
        == ["Why Acme? (max 100 words)", "Your notice period?"]
    first = "**1. Why Acme? (max 100 words)**\n\nI build agents.\n\n**2. Your notice period?**\n\nOne month."
    second = first.replace("One month.", "Two months.")
    answering = lambda text: lambda *a, **kw: {**fake(*a, **kw), "answers": text}  # noqa: E731

    applications.revise_application(cfg, store, "mcf:0", "Answer the questions", call=answering(first))
    sent = calls[-1]["user"]
    assert "<questions>\n1. Why Acme? (max 100 words)\n2. Your notice period?\n</questions>" in sent
    assert "Keep to any word or character limit" in sent
    assert (out / "answers.md").read_text(encoding="utf-8") == first + "\n"  # the first answers: nothing to compare against
    assert client.get("/api/application", params={"id": "mcf:0"}).json()["answers.md"] == first + "\n"

    client.post("/api/application/comment", json={"id": "mcf:0", "ref": "answers", "quote": "One month.",
                                                   "text": "It is two"})
    html_ = client.get("/api/application/doc/html", params={"id": "mcf:0", "doc": "answers"}).text
    assert 'data-ref="answers"' in html_ and '<span class="commented">One month.</span>' in html_
    applications.revise_application(cfg, store, "mcf:0", call=answering(second))
    sent = calls[-1]["user"]
    assert '[answers to the application questions] "One month.": It is two' in sent
    assert "<answers>\n" + first in sent and "ask for a new answers" in sent
    review = client.get("/api/application/review", params={"id": "mcf:0"}).json()
    assert review["proposed"] == {"cover-letter": False, "answers": True}
    html_ = client.get("/api/application/doc/html", params={"id": "mcf:0", "doc": "answers"}).text
    assert '<del class="d">One</del><ins class="a">Two</ins> <del class="d">month.</del><ins class="a">months.</ins>' in html_
    client.post("/api/application/doc", json={"id": "mcf:0", "doc": "answers", "action": "reject"})
    assert (out / "answers.md").read_text(encoding="utf-8") == first + "\n" and list(out.glob("answers.*.rejected.md"))
