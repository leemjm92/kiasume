"""LinkedIn in sessions: rounds 5-10 minutes apart (random) until nothing new is left,
then no more LinkedIn until a random time the next day.

Each round:
- 1-3 random not-yet-exhausted queries of one user (rounds take turns between users'
  search terms); fetch each one's next results page (newest first). A query is exhausted once a page has no postings we haven't seen, or the
  results run out.
- 3-8 random detail fetches from the queue of listed-but-not-yet-fetched postings.

The session ends when every query is exhausted and the queue is empty, when a round
cap is hit, or immediately on any block signal (which also starts the host cooldown).
A fresh HTTP client per round keeps the per-round request budget meaningful.
"""

from __future__ import annotations

import logging
import os
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import users
from .config import build_client, resolve
from .filters import Rules
from .http import HostUnavailable, PoliteClient
from .pipeline import _row_to_job
from .sources.linkedin import LinkedInGuest, _pick
from .store import Store

log = logging.getLogger(__name__)

STATE_KEY = "linkedin_session"


@dataclass
class RoundResult:
    queries: list[str] = field(default_factory=list)
    listed: int = 0
    new: int = 0
    filtered: int = 0
    details: int = 0
    added: int = 0
    closed: int = 0
    blocked: str | None = None


def _local_now() -> datetime:
    return datetime.now().astimezone()


def next_day_start(now: datetime, window_h: list[int], rng: random.Random) -> datetime:
    start, end = window_h
    day = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return day + timedelta(minutes=rng.randint(start * 60, end * 60 - 1))


class LinkedInSession:
    def __init__(self, cfg: dict[str, Any], store: Store, rng: random.Random | None = None,
                 client_factory: Callable[[], PoliteClient] | None = None,
                 sleep: Callable[[float], None] | None = None, now: Callable[[], datetime] = _local_now):
        self.cfg = cfg
        self.src_cfg = cfg["sources"]["linkedin"]
        self.store = store
        self.rng = rng or random.Random()
        self.client_factory = client_factory or (lambda: build_client(cfg))
        self.sleep = sleep or __import__("time").sleep
        self.now = now
        self.rules = Rules.from_config({**cfg.get("filters", {}), **self.src_cfg.get("filters", {})},
                                       titles=users.compiled_title_rules(cfg, store, "linkedin"))

    # -- state ------------------------------------------------------------

    def state(self) -> dict[str, Any]:
        return self.store.get_state(STATE_KEY) or {}

    def _save(self, st: dict[str, Any]) -> None:
        self.store.set_state(STATE_KEY, st)

    def ready(self) -> tuple[bool, str]:
        st = self.state()
        if not self.src_cfg.get("enabled"):
            return False, "linkedin is disabled in config.toml"
        cooldowns = self.store.active_cooldowns()
        if "www.linkedin.com" in cooldowns:
            until, reason = cooldowns["www.linkedin.com"]
            return False, f"cooling down until {until} ({reason})"
        nxt = st.get("next_allowed")
        if nxt and self.now() < datetime.fromisoformat(nxt) and not st.get("active"):
            return False, f"next session allowed after {nxt}"
        return True, "ok"

    def _start_or_resume(self) -> dict[str, Any]:
        st = self.state()
        owners = users.user_queries(self.cfg, self.store, "linkedin")
        if not st.get("active"):
            st = {"active": True, "started": self.now().isoformat(timespec="seconds"), "rounds": 0, "turn": 0,
                  "queries": {}}
        # Terms added mid-session (config.toml or a user's settings) join the running session.
        for q in (q for qs in owners.values() for q in qs):
            st["queries"].setdefault(q, {"page": 0, "done": False})
        st["owners"] = owners
        self._save(st)
        return st

    def _next_queries(self, st: dict[str, Any]) -> list[str]:
        """The next user (in turn) with search terms left, and a few of their open terms."""
        open_q = {q for q, s in st["queries"].items() if not s["done"]}
        owners = st.get("owners") or {"": list(st["queries"])}
        waiting = [u for u in sorted(owners) if open_q & set(owners[u])]
        if not waiting:
            return []
        turn = st.get("turn", 0)
        st["turn"] = turn + 1
        mine = [q for q in owners[waiting[turn % len(waiting)]] if q in open_q]
        self.rng.shuffle(mine)
        return mine[: _pick(self.src_cfg.get("queries_per_round", [1, 3]), self.rng)]

    def _finish(self, st: dict[str, Any], why: str) -> None:
        nxt = next_day_start(self.now(), self.src_cfg.get("next_session_window_h", [8, 11]), self.rng)
        st.update({"active": False, "finished": self.now().isoformat(timespec="seconds"), "finish_reason": why,
                   "next_allowed": nxt.isoformat(timespec="seconds")})
        self._save(st)
        log.info("linkedin session finished (%s); next session after %s", why, st["next_allowed"])

    # -- one round ----------------------------------------------------------

    def run_round(self, st: dict[str, Any]) -> RoundResult:
        res = RoundResult()
        res.queries = self._next_queries(st)
        max_pages = int(self.src_cfg.get("max_pages_per_query", 10))
        with self.client_factory() as client:
            src = LinkedInGuest(client, self.src_cfg, rng=self.rng)
            try:
                for q in res.queries:
                    qs = st["queries"][q]
                    cards = src.search_page(q, qs["page"])
                    fresh = 0
                    for job in cards or []:
                        res.listed += 1
                        if self.store.exists(job.id):
                            continue
                        fresh += 1
                        res.new += 1
                        if reason := self.rules.reject_reason(job):
                            res.filtered += 1
                            self.store.insert(job, "filtered", reason)
                        else:
                            self.store.insert(job, "pending_detail")
                    qs["page"] += 1
                    if not cards or fresh == 0 or len(cards) < 10 or qs["page"] >= max_pages:
                        qs["done"] = True
                    self._save(st)

                queue = self.store.rows_with_status("pending_detail", source="linkedin")
                self.rng.shuffle(queue)
                for row in queue[: src.detail_budget()]:
                    job = _row_to_job(row)
                    detailed = src.fetch_detail(job)
                    res.details += 1
                    if detailed is None:
                        res.closed += 1
                        self.store.update_detail(job, "filtered", "closed when fetched")
                    elif reason := self.rules.detail_reject_reason(detailed):
                        self.store.update_detail(detailed, "filtered", reason)
                    elif dup := self.store.find_duplicate(detailed):
                        self.store.update_detail(detailed, "duplicate", duplicate_of=dup)
                    else:
                        self.store.update_detail(detailed, "new")
                        res.added += 1
            except HostUnavailable as e:
                res.blocked = str(e)
            finally:
                for host, s in client.stats().items():
                    hours = client.policy(host).cooldown_h
                    if hours and s["kind"] in ("blocked", "rate_limited"):
                        self.store.set_cooldown(host, hours, s["tripped"])
        return res

    # -- whole session ------------------------------------------------------

    def run(self, max_rounds: int | None = None, report: Callable[[str], None] = print) -> str:
        ok, why = self.ready()
        if not ok:
            report(f"linkedin: not starting - {why}")
            return why
        st = self._start_or_resume()
        cap = max_rounds or float("inf")  # --rounds N: run a few rounds now, resume later
        rounds = 0
        while True:
            res = self.run_round(st)
            rounds += 1
            st["rounds"] = st.get("rounds", 0) + 1
            self._save(st)
            pending = len(self.store.rows_with_status("pending_detail", source="linkedin"))
            open_q = sum(not s["done"] for s in st["queries"].values())
            report(f"linkedin round {st['rounds']}: queries={res.queries} listed={res.listed} new={res.new} "
                   f"filtered={res.filtered} details={res.details} added={res.added} | "
                   f"open queries={open_q} detail queue={pending}")
            if res.blocked:
                st["active"] = False
                st["finish_reason"] = f"blocked: {res.blocked}"
                self._save(st)
                report(f"linkedin: stopped - {res.blocked}")
                return st["finish_reason"]
            if open_q == 0 and pending == 0:
                self._finish(st, "nothing new left")
                report(f"linkedin: done for today; next session after {st['next_allowed']}")
                return "done"
            if st["rounds"] >= int(self.src_cfg.get("max_rounds_per_session", 30)):
                self._finish(st, "round cap reached")
                report(f"linkedin: round cap reached; next session after {st['next_allowed']}")
                return "round cap"
            if rounds >= cap:
                report("linkedin: paused after the requested rounds; the session resumes next run")
                return "paused"
            gap = self.rng.uniform(*self.src_cfg.get("session_gap_min", [5, 10])) * 60
            report(f"linkedin: next round in {gap / 60:.1f} min")
            self.sleep(gap)


class SessionLock:
    """One session at a time (the scheduler may fire while a session is still running)."""

    def __init__(self, path: Path):
        self.path = path

    def __enter__(self) -> SessionLock:
        from .locks import alive

        try:
            pid = int(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            pid = None
        if pid is not None and alive(pid):
            raise RuntimeError(f"a linkedin session is already running (pid {pid})")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(str(os.getpid()), encoding="utf-8")
        return self

    def __exit__(self, *exc: object) -> None:
        self.path.unlink(missing_ok=True)


def lock_path(cfg: dict[str, Any]) -> Path:
    return resolve(cfg["run"].get("db_path", "data/jobs.db")).parent / "linkedin-session.pid"
