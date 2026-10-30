"""A deliberately slow HTTP client.

Every request goes through `PoliteClient.request`, which enforces, per host:
- robots.txt (RFC 9309: 4xx = allow all, 5xx/unreachable = disallow all),
  including any Crawl-delay, unless a source explicitly opts out;
- a minimum interval between requests, plus random jitter and, optionally,
  occasional longer random pauses;
- a hard request budget per run;
- retries on 429/5xx that honour Retry-After, with capped exponential backoff;
- a circuit breaker: after repeated 429s, or a block signal (403, LinkedIn's
  non-standard 999, or a source-detected login wall), the host is left alone
  for the rest of the run. Hosts with `cooldown_h` set stay off-limits across
  runs too - the pipeline persists those trips.
"""

from __future__ import annotations

import email.utils
import logging
import random
import time
import urllib.robotparser
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import urlsplit

import httpx

log = logging.getLogger(__name__)

BLOCK_STATUSES = {403, 999}


class HostUnavailable(Exception):
    """The host is off-limits for the rest of this run (robots, budget or breaker)."""


@dataclass(frozen=True)
class HostPolicy:
    min_interval_s: float = 2.0
    jitter_s: float = 1.0
    # With this probability, add an extra uniform(pause_min_s, pause_max_s) wait.
    pause_prob: float = 0.0
    pause_min_s: float = 0.0
    pause_max_s: float = 0.0
    max_requests: int = 200
    max_retries: int = 4
    max_backoff_s: float = 60.0
    trip_after_429s: int = 3
    # After a 429/block trip, stay away for this many hours (persisted by the pipeline).
    cooldown_h: float = 0.0


@dataclass
class _HostState:
    last_request: float | None = None
    requests: int = 0
    consecutive_429: int = 0
    tripped: str | None = None
    trip_kind: str | None = None  # "blocked" | "rate_limited" | "budget" | "cooldown"
    robots: urllib.robotparser.RobotFileParser | None = None
    robots_loaded: bool = False
    robots_allow_all: bool = True
    crawl_delay: float = 0.0


@dataclass
class PoliteClient:
    user_agent: str
    default_policy: HostPolicy = field(default_factory=HostPolicy)
    host_policies: dict[str, HostPolicy] = field(default_factory=dict)
    timeout_s: float = 20.0
    transport: httpx.BaseTransport | None = None
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    rng: random.Random = field(default_factory=random.Random)

    def __post_init__(self) -> None:
        self._client = httpx.Client(
            headers={"User-Agent": self.user_agent, "Accept-Language": "en-SG,en;q=0.9"},
            timeout=self.timeout_s,
            follow_redirects=True,
            transport=self.transport,
        )
        self._hosts: dict[str, _HostState] = {}

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> PoliteClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- public -----------------------------------------------------------

    def policy(self, host: str) -> HostPolicy:
        return self.host_policies.get(host, self.default_policy)

    def stats(self) -> dict[str, dict[str, Any]]:
        return {h: {"requests": s.requests, "tripped": s.tripped, "kind": s.trip_kind}
                for h, s in self._hosts.items()}

    def trip(self, host: str, reason: str, kind: str = "blocked") -> None:
        """Take a host out of service for the rest of the run."""
        state = self._hosts.setdefault(host, _HostState())
        state.tripped, state.trip_kind = reason, kind

    def get(self, url: str, **kw: Any) -> httpx.Response:
        return self.request("GET", url, **kw)

    def post(self, url: str, **kw: Any) -> httpx.Response:
        return self.request("POST", url, **kw)

    def request(self, method: str, url: str, *, respect_robots: bool = True, **kw: Any) -> httpx.Response:
        host = urlsplit(url).netloc
        state = self._hosts.setdefault(host, _HostState())
        policy = self.policy(host)
        if state.tripped:
            raise HostUnavailable(f"{host}: {state.tripped}")

        if respect_robots:
            self._ensure_robots(url, host, state, policy)
            if not self._robots_allows(state, url):
                raise HostUnavailable(f"{host}: robots.txt disallows {urlsplit(url).path}")

        attempt = 0
        while True:
            resp = self._send(method, url, host, state, policy, **kw)
            status = resp.status_code
            if status in BLOCK_STATUSES:
                # "Go away", not something to retry around.
                self.trip(host, f"HTTP {status} (blocked); not retrying", "blocked")
                raise HostUnavailable(f"{host}: {state.tripped}")
            if status == 429:
                state.consecutive_429 += 1
                if state.consecutive_429 >= policy.trip_after_429s:
                    self.trip(host, f"rate-limited {state.consecutive_429}x in a row; backing off",
                              "rate_limited")
                    raise HostUnavailable(f"{host}: {state.tripped}")
            else:
                state.consecutive_429 = 0

            if status == 429 or status >= 500:
                if attempt >= policy.max_retries:
                    resp.raise_for_status()
                delay = self._retry_delay(resp, attempt, policy)
                log.warning("%s %s -> %s; retrying in %.1fs", method, url, status, delay)
                self.sleep(delay)
                attempt += 1
                continue
            return resp

    # -- internals --------------------------------------------------------

    def _send(self, method: str, url: str, host: str, state: _HostState, policy: HostPolicy, **kw: Any) -> httpx.Response:
        if state.requests >= policy.max_requests:
            self.trip(host, f"request budget of {policy.max_requests} used up", "budget")
            raise HostUnavailable(f"{host}: {state.tripped}")
        interval = max(policy.min_interval_s, state.crawl_delay)
        if state.last_request is not None:
            gap = interval + self.rng.uniform(0, policy.jitter_s)
            if policy.pause_prob and self.rng.random() < policy.pause_prob:
                gap += self.rng.uniform(policy.pause_min_s, policy.pause_max_s)
            wait = state.last_request + gap - self.clock()
            if wait > 0:
                self.sleep(wait)
        state.requests += 1
        try:
            return self._client.request(method, url, **kw)
        finally:
            state.last_request = self.clock()

    def _retry_delay(self, resp: httpx.Response, attempt: int, policy: HostPolicy) -> float:
        retry_after = resp.headers.get("Retry-After")
        delay: float | None = None
        if retry_after:
            try:
                delay = float(retry_after)
            except ValueError:
                parsed = email.utils.parsedate_to_datetime(retry_after)
                if parsed is not None:
                    delay = parsed.timestamp() - time.time()
        if delay is None or delay < 0:
            delay = 2.0 * (2**attempt) + self.rng.uniform(0, 1)
        return min(delay, policy.max_backoff_s)

    def _ensure_robots(self, url: str, host: str, state: _HostState, policy: HostPolicy) -> None:
        if state.robots_loaded:
            return
        state.robots_loaded = True
        scheme = urlsplit(url).scheme
        robots_url = f"{scheme}://{host}/robots.txt"
        try:
            # Budgeted and spaced like any other request, but never retried.
            resp = self._send("GET", robots_url, host, state, replace(policy, max_retries=0))
        except httpx.HTTPError as e:
            log.warning("robots.txt unreachable for %s (%s); treating host as disallowed", host, e)
            state.robots_allow_all = False
            state.robots = None
            return
        if 400 <= resp.status_code < 500:
            state.robots_allow_all = True
            return
        if resp.status_code >= 500:
            state.robots_allow_all = False
            return
        parser = urllib.robotparser.RobotFileParser()
        parser.parse(resp.text.splitlines())
        state.robots = parser
        state.robots_allow_all = False
        delay = parser.crawl_delay(self._robots_agent())
        if delay:
            state.crawl_delay = float(delay)

    def _robots_agent(self) -> str:
        return "jobs-filter"

    def _robots_allows(self, state: _HostState, url: str) -> bool:
        if state.robots is None:
            return state.robots_allow_all
        return state.robots.can_fetch(self._robots_agent(), url)
