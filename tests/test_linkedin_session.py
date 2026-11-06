import random
from datetime import datetime, timedelta, timezone

import httpx

from jobs_filter.config import load_config
from jobs_filter.http import HostPolicy, PoliteClient
from jobs_filter.linkedin_session import LinkedInSession, next_day_start
from jobs_filter.store import Store

NOW = datetime(2026, 10, 30, 15, 0, tzinfo=timezone(timedelta(hours=8)))


def card(i: int) -> str:
    return (f'<li><div data-entity-urn="urn:li:jobPosting:{i}">'
            f'<h3 class="base-search-card__title">AI Engineer {i}</h3>'
            f'<h4 class="base-search-card__subtitle">Co {i}</h4>'
            f'<span class="job-search-card__location">Singapore</span></div></li>')


class FakeLinkedIn:
    """Each query has `per_query` postings (ids unique per query); pages of 10."""

    def __init__(self, per_query: int = 25, block_on: int | None = None):
        self.per_query = per_query
        self.calls: list[str] = []
        self.block_on = block_on
        self.bases: dict[str, int] = {}  # a fixed id block per query (str hash is randomised per run)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(str(request.url))
        if self.block_on and len(self.calls) >= self.block_on:
            return httpx.Response(429)
        if "/jobPosting/" in request.url.path:
            return httpx.Response(200, text='<div class="show-more-less-html__markup"><p>Build agents</p></div>')
        q = request.url.params["keywords"]
        base = self.bases.setdefault(q, (len(self.bases) + 1) * 1000)
        start = int(request.url.params["start"])
        ids = range(start, min(start + 10, self.per_query))
        return httpx.Response(200, text="".join(card(base + i) for i in ids))


def make_session(tmp_path, fake, queries=("a", "b", "c")):
    cfg = load_config()
    cfg["sources"]["linkedin"] = {**cfg["sources"]["linkedin"], "enabled": True, "queries": list(queries)}  # off in config.toml
    store = Store(tmp_path / "db.sqlite")
    sleeps: list[float] = []

    def client():
        return PoliteClient(user_agent="t", default_policy=HostPolicy(min_interval_s=0, jitter_s=0, max_retries=0,
                                                                     trip_after_429s=1, cooldown_h=48),
                            transport=httpx.MockTransport(fake), sleep=lambda s: None)

    session = LinkedInSession(cfg, store, rng=random.Random(1), client_factory=client,
                              sleep=sleeps.append, now=lambda: NOW)
    return session, store, sleeps


def test_session_runs_until_nothing_new_then_schedules_tomorrow(tmp_path):
    fake = FakeLinkedIn(per_query=25)
    session, store, sleeps = make_session(tmp_path, fake)
    msgs = []
    assert session.run(report=msgs.append) == "done"
    st = session.state()
    assert st["active"] is False and st["finish_reason"] == "nothing new left"
    nxt = datetime.fromisoformat(st["next_allowed"])
    assert nxt.date() == NOW.date() + timedelta(days=1) and 8 <= nxt.hour < 11
    # 3 queries x 25 postings, all fetched in detail, nothing left queued
    assert store.counts().get("new") == 75 and "pending_detail" not in store.counts()
    lo, hi = session.src_cfg["session_gap_min"]
    assert all(lo * 60 <= s <= hi * 60 for s in sleeps) and len(sleeps) == st["rounds"] - 1
    ok, why = session.ready()
    assert not ok and "next session allowed" in why


def test_query_stops_paging_once_a_page_has_nothing_new(tmp_path):
    fake = FakeLinkedIn(per_query=100)
    session, store, _ = make_session(tmp_path, fake, queries=("a",))
    session.run()
    first = len([c for c in fake.calls if "seeMoreJobPostings" in c])
    # Second session (next day): page 0 holds only known postings -> exhausted after one page.
    session.now = lambda: NOW + timedelta(days=2)
    fake.calls.clear()
    session.run()
    assert first == 10  # max_pages_per_query
    assert len([c for c in fake.calls if "seeMoreJobPostings" in c]) == 1


def test_block_stops_session_and_sets_cooldown(tmp_path):
    fake = FakeLinkedIn(block_on=2)
    session, store, _ = make_session(tmp_path, fake)
    assert session.run().startswith("blocked")
    assert "www.linkedin.com" in store.active_cooldowns()
    ok, why = session.ready()
    assert not ok and "cooling down" in why


def test_rounds_flag_pauses_and_resumes(tmp_path):
    fake = FakeLinkedIn(per_query=25)
    session, store, _ = make_session(tmp_path, fake)
    assert session.run(max_rounds=1) == "paused"
    assert session.state()["active"] is True
    assert session.run() == "done"


def test_next_day_window():
    rng = random.Random(0)
    times = {next_day_start(NOW, [8, 11], rng) for _ in range(50)}
    assert all(t.date() == NOW.date() + timedelta(days=1) and 8 <= t.hour < 11 for t in times)
    assert len(times) > 10


def test_queries_added_mid_session_join_it(tmp_path):
    fake = FakeLinkedIn(per_query=25)
    session, store, _ = make_session(tmp_path, fake)
    assert session.run(max_rounds=1) == "paused"
    session.src_cfg["queries"].append("d")
    assert session.run() == "done"
    assert set(session.state()["queries"]) == {"a", "b", "c", "d"}


def test_linkedin_is_off_until_you_opt_in(tmp_path):
    session = LinkedInSession(load_config(), Store(tmp_path / "db.sqlite"))
    assert session.ready() == (False, "linkedin is disabled in config.toml")
