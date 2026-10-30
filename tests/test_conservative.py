import random

import httpx
import pytest

from jobs_filter.classify import normalise
from jobs_filter.config import load_config
from jobs_filter.filters import Rules
from jobs_filter.http import HostPolicy, HostUnavailable
from jobs_filter.models import Job
from jobs_filter.pipeline import refilter
from jobs_filter.sources.linkedin import LinkedInGuest
from jobs_filter.store import Store
from tests.test_http import make_client, robots_ok


def test_999_is_a_block_not_a_retry():
    hits = []

    def handler(r):
        hits.append(r.url.path)
        return robots_ok(r) or httpx.Response(999)

    client, _ = make_client(handler, policy=HostPolicy(min_interval_s=0, jitter_s=0, max_retries=5))
    with pytest.raises(HostUnavailable, match="999"):
        client.get("https://a.test/x")
    assert hits == ["/robots.txt", "/x"]
    assert client.stats()["a.test"]["kind"] == "blocked"


def test_random_long_pauses():
    policy = HostPolicy(min_interval_s=10, jitter_s=0, pause_prob=1.0, pause_min_s=30, pause_max_s=30)
    client, t = make_client(lambda r: httpx.Response(200), policy=policy)
    client.get("https://a.test/1", respect_robots=False)
    client.get("https://a.test/2", respect_robots=False)
    assert t.sleeps == [40.0]


def _ats_rules() -> Rules:
    cfg = load_config()
    return Rules.from_config({**cfg["filters"], **cfg["sources"]["ats"]["filters"]})


def _job(**kw) -> Job:
    return Job(source="ashby", native_id="1", url="u", **{"title": "Applied AI Engineer", **kw})


@pytest.mark.parametrize("location", ["Singapore", "APAC", "Remote - Anywhere", "Worldwide"])
def test_remote_tiers_kept_outright(location):
    job = _job(location=location)
    assert _ats_rules().reject_reason(job) is None
    assert "remote_outside_sg" not in job.meta


def test_region_tied_remote_rescued_by_global_hiring_text():
    job = _job(location="San Francisco / Remote", description="We are fully distributed and hire globally.")
    assert _ats_rules().reject_reason(job) is None
    assert job.meta["remote_outside_sg"] is True


def test_overseas_remote_kept_then_checked_on_description():
    rules = _ats_rules()
    job = _job(location="Remote")
    assert rules.reject_reason(job) is None
    assert job.meta["remote_outside_sg"] is True

    job.description = "Great team. Candidates must reside in the United States."
    assert "restricted" in rules.detail_reject_reason(job)
    job.description = "You must be authorized to work in the US."
    assert "restricted" in rules.detail_reject_reason(job)
    job.description = "We hire anywhere via an employer of record."
    assert rules.detail_reject_reason(job) is None


def test_onsite_overseas_still_rejected():
    assert "location" in _ats_rules().reject_reason(_job(location="San Francisco, CA"))


def test_head_of_and_old_postings_no_longer_rejected():
    rules = _ats_rules()
    assert rules.reject_reason(_job(title="Head of AI Engineering", location="Singapore")) is None
    assert rules.reject_reason(_job(location="Singapore", posted_at="2020-01-01")) is None
    assert rules.reject_reason(_job(title="Legal AI Engineer", location="Singapore")) is None


def test_not_eligible_is_capped_to_no():
    result = normalise({"fit": "strong", "score": 90, "remote_eligibility": "not_eligible"})
    assert (result["fit"], result["score"]) == ("no", 24)


def test_linkedin_randomises_queries_and_budget():
    cfg = {"queries": list("abcdefg"), "queries_per_round": [2, 4], "max_details_per_round": [6, 15],
           "ignore_robots": True}
    seen_counts, budgets = set(), set()
    for seed in range(40):
        paths = []

        def handler(r):
            paths.append(r.url.params["keywords"])
            return httpx.Response(200, text="")

        client, _ = make_client(handler, policy=HostPolicy(min_interval_s=0, jitter_s=0))
        src = LinkedInGuest(client, cfg, rng=random.Random(seed))
        list(src.list_jobs())
        seen_counts.add(len(paths))
        assert len(set(paths)) == len(paths)
        budgets.add(src.detail_budget())
    assert seen_counts == {2, 3, 4}
    assert min(budgets) >= 6 and max(budgets) <= 15 and len(budgets) > 3


def test_linkedin_login_wall_trips_host():
    def handler(r):
        if r.url.path.startswith("/jobs-guest"):
            return httpx.Response(302, headers={"Location": "https://www.linkedin.com/authwall?x=1"})
        return httpx.Response(200, text="<html>sign in</html>")

    client, _ = make_client(handler, policy=HostPolicy(min_interval_s=0, jitter_s=0))
    src = LinkedInGuest(client, {"queries": ["ai"], "ignore_robots": True})
    with pytest.raises(HostUnavailable, match="login wall"):
        list(src.list_jobs())
    assert client.stats()["www.linkedin.com"]["kind"] == "blocked"


def test_cooldowns_persist(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    store.set_cooldown("www.linkedin.com", 48, "HTTP 999")
    assert "www.linkedin.com" in store.active_cooldowns()
    store.set_cooldown("www.linkedin.com", -1, "expired")
    assert store.active_cooldowns() == {}


def test_refilter_releases_rows_the_rules_now_keep(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    keep = Job(source="greenhouse", native_id="a/1", url="u", title="Head of AI Platform", location="Singapore")
    still_bad = Job(source="greenhouse", native_id="a/2", url="u", title="Account Executive", location="Singapore")
    store.insert(keep, "filtered", "title excludes 'Head of'")
    store.insert(still_bad, "filtered", "title excludes 'Account Executive'")
    released = refilter(load_config(), store)
    assert released == {"ats": {"released": 1, "newly_filtered": 0}}
    assert not store.exists(keep.id) and store.exists(still_bad.id)


@pytest.mark.parametrize("location", [
    "Remote - USA", "Remote, Canada; Remote, United States", "US-Remote", "Remote - India",
    "Remote - California", "Remote-Friendly, United States", "US - San Francisco / Remote", "Remote (EMEA)",
    "Remote Germany", "San Francisco / Remote", "Tokyo, Japan / Remote",
])
def test_region_qualified_remote_rejected(location):
    assert "remote, but limited" in _ats_rules().reject_reason(_job(location=location))


@pytest.mark.parametrize("text", [
    "This position is open to candidates based in the United States and Canada only.",
    "This is a remote position, but candidates must currently reside in Colorado.",
    "This role is remote but requires candidates to be located in the Mountain or Pacific time zones.",
    "you must have work authorization in the US, UK, or Canada",
])
def test_real_world_restriction_wording(text):
    job = _job(location="Remote")
    assert _ats_rules().reject_reason(job) is None
    job.description = text
    assert _ats_rules().detail_reject_reason(job)


def test_refilter_marks_pending_rows_now_rejected(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    job = Job(source="ashby", native_id="a/3", url="u", title="AI Engineer", location="Remote - USA")
    store.insert(job, "new")
    assert refilter(load_config(), store) == {"ats": {"released": 0, "newly_filtered": 1}}
    assert store.get(job.id, "admin")["status"] == "filtered"
