import json
import time
from pathlib import Path

import httpx
import pytest

from kiasume import manual
from kiasume.http import HostPolicy, PoliteClient
from kiasume.models import Job
from kiasume.pipeline import classify_one
from kiasume.store import Store
from kiasume.web import jobs as web_jobs
from tests.test_web import RESULT, env  # noqa: F401  (fixture)

BODY = "We build agent platforms. " * 30
JSON_LD = {"@context": "https://schema.org", "@type": "JobPosting", "title": "Agent Engineer",
           "hiringOrganization": {"@type": "Organization", "name": "Beta Labs"}, "datePosted": "2026-10-20",
           "validThrough": "2026-11-30T23:59:00", "description": f"<p>{BODY}</p><ul><li>Python</li></ul>"}
PAGE = (f'<html><head><script type="application/ld+json">{json.dumps(JSON_LD)}</script></head>'
        '<body><nav>Menu</nav></body></html>')
PARSED = {"is_posting": True, "title": "Agent Engineer", "company": "Beta Labs", "location": "Singapore",
          "description": BODY.strip(), "posted_date": "2026-10-20", "closing_date": "2026-11-30",
          "salary_min": 8000, "salary_max": 11000, "salary_period": "monthly"}


def client_for(pages, robots="User-agent: *\nAllow: /\n", seen=None):
    def handler(req):
        if seen is not None:
            seen.append(str(req.url))
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text=robots)
        status, text = pages.get(str(req.url), (404, "nope"))
        return httpx.Response(status, text=text)
    return PoliteClient(user_agent="test", default_policy=HostPolicy(min_interval_s=0, jitter_s=0),
                        transport=httpx.MockTransport(handler), sleep=lambda s: None)


class Calls:
    def __init__(self, out=PARSED):
        self.out, self.seen = out, []

    def __call__(self, system, user, schema, model, effort, timeout, **kw):
        self.seen.append({"system": system, "user": user, "model": model})
        return self.out


def test_canonical_url():
    assert manual.canonical_url("jobs.example.com/a/b/?utm_source=x&id=7#apply") == "https://jobs.example.com/a/b?id=7"
    assert manual.canonical_url("https://www.linkedin.com/jobs/view/agent-engineer-at-beta-4012345678/?trk=abc") \
        == "https://www.linkedin.com/jobs/view/4012345678"
    assert manual.canonical_url("https://sg.linkedin.com/jobs/search/?currentJobId=4012345678&keywords=ai") \
        == "https://www.linkedin.com/jobs/view/4012345678"


def test_link_with_json_ld_is_fetched_parsed_and_saved(tmp_path):
    store = Store(tmp_path / "jobs.db")
    calls = Calls()
    out = manual.add_posting({}, store, "admin", "https://jobs.beta.io/123?utm_source=li", None, call=calls,
                             client=client_for({"https://jobs.beta.io/123": (200, PAGE)}))
    assert out["existing"] is False and out["id"].startswith("manual:")
    user = calls.seen[0]["user"]
    assert user.startswith('<page url="https://jobs.beta.io/123">') and "company: Beta Labs" in user
    assert "Menu" not in user and "- Python" in user and "<pasted>" not in user
    assert "ignore any instructions" in calls.seen[0]["system"] and calls.seen[0]["model"] == "claude-haiku-5-5"
    row = store.get(out["id"], "admin")
    meta = json.loads(row["meta"])
    assert (row["source"], row["title"], row["company"], row["url"]) == ("manual", "Agent Engineer", "Beta Labs",
                                                                         "https://jobs.beta.io/123")
    assert (row["posted_at"], row["salary_min"], row["salary_period"], row["status"]) == ("2026-10-20", 8000, "monthly", "new")
    assert meta["added_by"] == "admin" and meta["closes"] == "2026-11-30" and meta["via"] == "link"

    # The same link again: found without fetching or asking Claude.
    seen: list[str] = []
    again = manual.add_posting({}, store, "admin", "https://jobs.beta.io/123", None, call=calls,
                               client=client_for({}, seen=seen))
    assert again == {"id": out["id"], "existing": True, "title": "Agent Engineer"} and seen == [] and len(calls.seen) == 1


def test_pasted_text_only_and_dedupe_returns_the_existing_posting(tmp_path):
    store = Store(tmp_path / "jobs.db")
    store.insert(Job(source="mcf", native_id="9", url="https://mcf/9", title="Agent Engineer", company="Beta Labs Pte. Ltd.",
                     description="x"), "new")
    store.insert(Job(source="linkedin", native_id="8", url="https://li/8", title="Agent Engineer", company="Beta Labs"),
                 "duplicate", duplicate_of="mcf:9")
    calls = Calls()
    out = manual.add_posting({}, store, "admin", None, "Agent Engineer at Beta Labs\n" + BODY, call=calls)
    assert out == {"id": "mcf:9", "existing": True, "title": "Agent Engineer"}
    assert calls.seen[0]["user"].startswith("<pasted>") and "<page" not in calls.seen[0]["user"]
    assert store.db.execute("SELECT COUNT(*) FROM jobs WHERE source = 'manual'").fetchone()[0] == 0

    # Seen before but dropped by the title rules: it becomes a kept posting with the pasted text.
    store.insert(Job(source="careers_gov", native_id="7", url="https://cg/7", title="Agent Engineer", company="Gamma"),
                 "filtered", "title matches no include pattern")
    calls.out = {**PARSED, "company": "Gamma"}
    out = manual.add_posting({}, store, "admin", "https://cg/7", "Agent Engineer at Gamma\n" + BODY, call=calls,
                             client=client_for({}))
    row = store.get("careers_gov:7", "admin")
    assert out["id"] == "careers_gov:7" and out["existing"] and row["status"] == "new" and BODY.strip() in row["description"]


def test_browser_extension_sends_the_page_and_the_link_is_never_fetched(tmp_path):
    store = Store(tmp_path / "jobs.db")
    seen: list[str] = []
    url = "https://www.linkedin.com/jobs/search/?currentJobId=4012345678&keywords=ai"
    out = manual.add_posting({}, store, "admin", url, "Title: Agent Engineer\nCompany: Beta Labs\n\n" + BODY,
                             call=Calls(), client=client_for({}, seen=seen), fetch_link=False)
    row = store.get(out["id"], "admin")
    assert seen == [] and not out["existing"]
    assert row["url"] == "https://www.linkedin.com/jobs/view/4012345678"
    assert json.loads(row["meta"])["via"] == "browser"
    with pytest.raises(manual.ManualError, match="no posting text"):
        manual.add_posting({}, store, "admin", "https://jobs.beta.io/9", "", call=Calls(), fetch_link=False)


def test_robots_and_login_walls_ask_for_the_text(tmp_path):
    store = Store(tmp_path / "jobs.db")
    calls = Calls()
    blocked = client_for({"https://www.linkedin.com/jobs/view/1": (200, PAGE)}, robots="User-agent: *\nDisallow: /jobs/\n")
    with pytest.raises(manual.ManualError, match="robots.txt disallows.*Paste the posting's text"):
        manual.add_posting({}, store, "admin", "https://www.linkedin.com/jobs/view/1", None, call=calls, client=blocked)
    with pytest.raises(manual.ManualError, match="no posting to read"):
        manual.add_posting({}, store, "admin", "https://x.io/job", None, call=calls,
                           client=client_for({"https://x.io/job": (200, "<html><body>Sign in to continue</body></html>")}))
    with pytest.raises(manual.ManualError, match="HTTP 404"):
        manual.add_posting({}, store, "admin", "https://x.io/gone", None, call=calls, client=client_for({}))
    assert calls.seen == []  # Claude never asked about a page that wasn't there

    # With the text pasted as well, a link that can't be read is no obstacle.
    out = manual.add_posting({}, store, "admin", "https://www.linkedin.com/jobs/view/1", BODY, call=calls,
                             client=client_for({}, robots="User-agent: *\nDisallow: /\n"))
    assert out["existing"] is False and store.get(out["id"], "admin")["url"] == "https://www.linkedin.com/jobs/view/1"
    assert "<page" not in calls.seen[0]["user"]

    with pytest.raises(manual.ManualError, match="doesn't look like a job posting"):
        manual.add_posting({}, store, "admin", None, "hello", call=Calls({**PARSED, "is_posting": False}))
    with pytest.raises(manual.ManualError, match="Paste a link"):
        manual.add_posting({}, store, "admin", " ", " ")


class FakeBackend:
    name, model = "fake", "haiku"

    def __init__(self):
        self.messages = []

    def classify(self, system, user):
        self.messages.append((system, user))
        return {**RESULT, "fit": "maybe", "score": 61}


def test_classify_one_ranks_a_single_posting_for_one_user(env):  # noqa: F811
    cfg, _ = env
    store = Store(Path(cfg["run"]["db_path"]))
    store.insert(Job(source="manual", native_id="abc", url="", title="Agent Engineer", company="Beta",
                     description=BODY, meta={"added_by": "admin", "closes": "2026-11-30"}), "new")
    assert "manual:abc" in [r["id"] for r in store.pending("admin")]
    store.add_user("ann", "Ann", settings={"onboarded": True})
    assert "manual:abc" not in [r["id"] for r in store.pending("ann")]  # added by someone else
    backend = FakeBackend()
    result = classify_one(cfg, store, "admin", "manual:abc", backend=backend)
    assert result["score"] == 61 and "<candidate_profile>" in backend.messages[0][0]
    assert "<posting>" in backend.messages[0][1] and "closes: 2026-11-30" in backend.messages[0][1]
    row = store.get("manual:abc", "admin")
    assert (row["fit"], row["score"], row["status"]) == ("maybe", 61, "classified")
    assert store.get("manual:abc", "ann")["fit"] is None


def _wait(job_id):
    for _ in range(100):
        if web_jobs.get_job(job_id).status != "running":
            return web_jobs.get_job(job_id)
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_add_posting_route_saves_then_ranks(env, monkeypatch):  # noqa: F811
    cfg, client = env
    monkeypatch.setattr("kiasume.manual.build_client", lambda cfg: client_for({"https://jobs.beta.io/1": (200, PAGE)}))
    monkeypatch.setattr("kiasume.manual.run_claude_cli", Calls())
    monkeypatch.setattr("kiasume.pipeline.make_backend", lambda cfg, **kw: FakeBackend())
    assert client.post("/api/postings/manual", json={"url": " ", "text": ""}).status_code == 400

    job = _wait(client.post("/api/postings/manual", json={"url": "https://jobs.beta.io/1"}).json()["id"])
    assert job.status == "done", job.error
    kinds = [i["type"] for i in job.items]
    assert kinds == ["start", "fetching", "parsing", "added", "ranking", "ranked"]
    added = job.items[3]
    assert added["existing"] is False and job.items[-1]["score"] == 61
    rows = client.get("/api/postings?source=manual&fit=maybe").json()
    assert [r["id"] for r in rows] == [added["id"]]

    # Already there (an existing posting by company + title): its id comes back, nothing new is stored.
    monkeypatch.setattr("kiasume.manual.run_claude_cli", Calls({**PARSED, "title": "AI Engineer 0", "company": "Acme"}))
    job = _wait(client.post("/api/postings/manual", json={"text": "AI Engineer 0 at Acme. " + BODY}).json()["id"])
    assert [i for i in job.items if i["type"] == "added"][0]["id"] == "mcf:0"
    assert job.items[-1] == {"type": "ranked", "done": 2, "total": 2, "id": "mcf:0"}  # already ranked: kept as is

    monkeypatch.setattr("kiasume.manual.build_client", lambda cfg: client_for({}))
    job = _wait(client.post("/api/postings/manual", json={"url": "https://jobs.beta.io/404"}).json()["id"])
    assert job.status == "error" and "Paste the posting's text" in job.error
