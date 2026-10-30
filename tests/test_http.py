import httpx
import pytest

from jobs_filter.http import HostPolicy, HostUnavailable, PoliteClient


class FakeTime:
    def __init__(self):
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.now += s


def make_client(handler, policy=HostPolicy(min_interval_s=2.0, jitter_s=0.0), **kw):
    t = FakeTime()
    client = PoliteClient(
        user_agent="test",
        default_policy=policy,
        transport=httpx.MockTransport(handler),
        sleep=t.sleep,
        clock=t.clock,
        **kw,
    )
    return client, t


def robots_ok(request: httpx.Request) -> httpx.Response | None:
    if request.url.path == "/robots.txt":
        return httpx.Response(404)
    return None


def test_min_interval_between_requests_to_same_host():
    calls = []

    def handler(req):
        calls.append(req.url.path)
        return robots_ok(req) or httpx.Response(200, text="ok")

    client, t = make_client(handler)
    client.get("https://a.test/1")
    client.get("https://a.test/2")
    # robots + 2 requests, each spaced by the 2s minimum interval
    assert calls == ["/robots.txt", "/1", "/2"]
    assert t.sleeps == [2.0, 2.0]


def test_hosts_are_rate_limited_independently():
    client, t = make_client(lambda r: robots_ok(r) or httpx.Response(200))
    client.get("https://a.test/1")
    client.get("https://b.test/1")
    assert t.sleeps == [2.0, 2.0]  # one wait per host after its robots fetch, none across hosts


def test_retry_after_is_honoured_then_succeeds():
    responses = iter([httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200)])
    client, t = make_client(lambda r: robots_ok(r) or next(responses))
    assert client.get("https://a.test/x").status_code == 200
    assert 7.0 in t.sleeps


def test_breaker_trips_after_consecutive_429s():
    policy = HostPolicy(min_interval_s=0, jitter_s=0, max_retries=10, trip_after_429s=3)
    client, _ = make_client(lambda r: robots_ok(r) or httpx.Response(429), policy=policy)
    with pytest.raises(HostUnavailable, match="rate-limited"):
        client.get("https://a.test/x")
    with pytest.raises(HostUnavailable):
        client.get("https://a.test/y")  # host stays off-limits for the run


def test_403_trips_without_retry():
    hits = []

    def handler(r):
        hits.append(r.url.path)
        return robots_ok(r) or httpx.Response(403)

    client, _ = make_client(handler)
    with pytest.raises(HostUnavailable, match="403"):
        client.get("https://a.test/x")
    assert hits == ["/robots.txt", "/x"]


def test_request_budget():
    policy = HostPolicy(min_interval_s=0, jitter_s=0, max_requests=3)
    client, _ = make_client(lambda r: robots_ok(r) or httpx.Response(200), policy=policy)
    client.get("https://a.test/1")
    client.get("https://a.test/2")  # robots + 2 = 3
    with pytest.raises(HostUnavailable, match="budget"):
        client.get("https://a.test/3")


def test_robots_disallow_blocks_request():
    def handler(r):
        if r.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /api/\n")
        return httpx.Response(200)

    client, _ = make_client(handler)
    client.get("https://a.test/jobs/1")
    with pytest.raises(HostUnavailable, match="robots"):
        client.get("https://a.test/api/jobs")


def test_robots_crawl_delay_raises_interval():
    def handler(r):
        if r.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nCrawl-delay: 10\n")
        return httpx.Response(200)

    client, t = make_client(handler)
    client.get("https://a.test/1")
    client.get("https://a.test/2")
    assert t.sleeps[-1] == 10.0


def test_robots_opt_out_skips_robots_fetch():
    paths = []

    def handler(r):
        paths.append(r.url.path)
        return httpx.Response(200)

    client, _ = make_client(handler)
    client.get("https://a.test/x", respect_robots=False)
    assert paths == ["/x"]
