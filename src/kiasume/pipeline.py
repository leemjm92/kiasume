from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from collections.abc import Callable
from typing import Any

from . import users
from .classify import Backend, ClassifyError, build_posting_message, build_system_prompt, make_backend, prompt_hash
from .config import build_client
from .filters import Rules
from .http import HostUnavailable
from .locks import classify_lock, fetch_lock
from .models import Job
from .sources import all_sources
from .store import Store

log = logging.getLogger(__name__)


@dataclass
class SourceReport:
    listed: int = 0
    known: int = 0
    filtered: int = 0
    duplicates: int = 0
    added: int = 0
    closed: int = 0
    deferred: int = 0  # passed filters but over this run's detail budget; picked up next run
    errors: list[str] = field(default_factory=list)


Emit = Callable[[dict[str, Any]], None]


def collect(cfg: dict[str, Any], store: Store, only: list[str] | None = None,
            on_event: Emit | None = None, should_stop: Callable[[], bool] | None = None) -> dict[str, SourceReport]:
    """Collect new postings. `on_event` receives progress dicts (for the web UI); raises
    LockBusy if another fetch is running."""
    with fetch_lock(cfg):
        return _collect(cfg, store, only, on_event or (lambda e: None), should_stop or (lambda: False))


def _collect(cfg: dict[str, Any], store: Store, only: list[str] | None, emit: Emit,
             should_stop: Callable[[], bool]) -> dict[str, SourceReport]:
    reports: dict[str, SourceReport] = {}
    filters_cfg = cfg.get("filters", {})
    with build_client(cfg) as client:
        # Cooldowns from earlier runs (e.g. LinkedIn after a 429/999) still apply.
        for host, (until, reason) in store.active_cooldowns().items():
            client.trip(host, f"cooling down until {until} after: {reason}", "cooldown")
        for name, cls in all_sources().items():
            src_cfg = cfg.get("sources", {}).get(name, {})
            if only and name not in only:
                continue
            if not src_cfg.get("enabled", False):
                continue
            if src_cfg.get("session") and not only:
                continue  # runs on its own schedule (e.g. `kiasume linkedin-session`)
            if should_stop():
                break
            rep = reports[name] = SourceReport()
            emit({"type": "source_start", "source": name})
            min_gap = src_cfg.get("min_hours_between_runs")
            last = store.last_run(name)
            if min_gap and last and datetime.now(UTC) - last < timedelta(hours=min_gap):
                rep.errors.append(f"skipped: last run {last:%Y-%m-%d %H:%M} UTC, "
                                  f"min_hours_between_runs = {min_gap}")
                continue
            store.mark_run(name)
            source = cls(client, users.source_config(cfg, store, name))  # everyone's terms and boards
            rules = Rules.from_config({**filters_cfg, **src_cfg.get("filters", {})},
                                      titles=users.compiled_title_rules(cfg, store, name))
            budget = source.detail_budget()
            candidates = []
            try:
                for job in source.list_jobs():
                    rep.listed += 1
                    if store.exists(job.id):
                        rep.known += 1
                        store.touch(job.id, closes=job.meta.get("closes"))
                        continue
                    if reason := rules.reject_reason(job):
                        rep.filtered += 1
                        store.insert(job, "filtered", reason)
                        continue
                    candidates.append(job)
            except HostUnavailable as e:
                rep.errors.append(str(e))
            except Exception as e:  # keep other sources running
                log.exception("%s listing failed", name)
                rep.errors.append(f"listing failed: {e}")

            emit({"type": "listed", "source": name, "listed": rep.listed, "candidates": len(candidates)})
            fetched = 0
            for i, job in enumerate(candidates):
                if should_stop():
                    rep.deferred += len(candidates) - i
                    break
                if job.description is None:
                    # Budget only applies to postings that cost an extra request.
                    if fetched >= budget:
                        rep.deferred += 1
                        continue
                    fetched += 1
                try:
                    detailed = source.fetch_detail(job) if job.description is None else job
                except HostUnavailable as e:
                    rep.errors.append(str(e))
                    rep.deferred += len(candidates) - i
                    break
                except Exception as e:
                    rep.errors.append(f"detail {job.id}: {e}")
                    continue
                if detailed is None:
                    rep.closed += 1
                    continue
                if reason := rules.detail_reject_reason(detailed):
                    rep.filtered += 1
                    store.insert(detailed, "filtered", reason)
                    continue
                if dup := store.find_duplicate(detailed):
                    rep.duplicates += 1
                    store.insert(detailed, "duplicate", duplicate_of=dup)
                    continue
                store.insert(detailed, "new")
                rep.added += 1
                if job.description is None or fetched % 5 == 0:
                    emit({"type": "detail", "source": name, "fetched": fetched, "budget": min(budget, len(candidates)),
                          "added": rep.added})
            emit({"type": "source_done", "source": name, **rep.__dict__})
        for host, s in client.stats().items():
            log.info("http %s: %d requests%s", host, s["requests"], f" ({s['tripped']})" if s["tripped"] else "")
            hours = client.policy(host).cooldown_h
            if hours and s["kind"] in ("blocked", "rate_limited"):
                until = store.set_cooldown(host, hours, s["tripped"])
                log.warning("%s: no requests until %s", host, until)
    return reports


def _row_to_job(row: Any) -> Job:
    return Job(source=row["source"], native_id=row["native_id"], url=row["url"], title=row["title"],
               company=row["company"], location=row["location"], posted_at=row["posted_at"],
               description=row["description"], salary_min=row["salary_min"],
               salary_max=row["salary_max"], salary_period=row["salary_period"],
               meta=json.loads(row["meta"] or "{}"))


def refilter(cfg: dict[str, Any], store: Store) -> dict[str, dict[str, int]]:
    """Re-apply the current rules to stored postings, without downloading anything.

    - Rejected rows the rules would now keep are deleted, so the next fetch
      treats them as new (detail fetch, dedupe, classification).
    - Pending (not yet classified) rows the rules would now reject are marked
      filtered, so they never reach the classifier.
    A title counts as kept if any user's title filters keep it.
    """
    filters_cfg = cfg.get("filters", {})
    source_of = {"greenhouse": "ats", "lever": "ats", "ashby": "ats"}
    rules_by_source: dict[str, Rules] = {}

    def rules_for(source: str) -> tuple[str, Rules]:
        src = source_of.get(source, source)
        if src not in rules_by_source:
            src_cfg = cfg.get("sources", {}).get(src, {})
            rules_by_source[src] = Rules.from_config({**filters_cfg, **src_cfg.get("filters", {})},
                                                     titles=users.compiled_title_rules(cfg, store, src))
        return src, rules_by_source[src]

    counts: dict[str, dict[str, int]] = {}
    released: list[str] = []
    for row in store.rows_with_status("filtered"):
        src, rules = rules_for(row["source"])
        job = _row_to_job(row)
        if rules.reject_reason(job) is None and rules.detail_reject_reason(job) is None:
            released.append(job.id)
            counts.setdefault(src, {"released": 0, "newly_filtered": 0})["released"] += 1
    store.delete(released)
    for row in store.rows_with_status("new"):
        if row["source"] == "manual":
            continue  # added by hand: someone wants it whatever the rules say
        src, rules = rules_for(row["source"])
        job = _row_to_job(row)
        if reason := (rules.reject_reason(job) or rules.detail_reject_reason(job)):
            store.set_filtered(job.id, reason)
            counts.setdefault(src, {"released": 0, "newly_filtered": 0})["newly_filtered"] += 1
    return counts


@dataclass
class ClassifyReport:
    done: int = 0
    failed: list[str] = field(default_factory=list)


def classify_pending(cfg: dict[str, Any], store: Store, user: str, limit: int | None = None,
                     workers: int | None = None, on_event: Emit | None = None,
                     should_stop: Callable[[], bool] | None = None, job_ids: list[str] | None = None,
                     **backend_overrides: Any) -> ClassifyReport:
    """Rank the postings this user hasn't ranked yet against their profile - or, with job_ids,
    rank those again (a failed one keeps its old ranking). Raises LockBusy if their ranking is
    already running."""
    with classify_lock(cfg, user):
        return _classify_pending(cfg, store, user, limit, workers, on_event or (lambda e: None),
                                 should_stop or (lambda: False), job_ids, **backend_overrides)


def _ranking_setup(cfg: dict[str, Any], store: Store, user: str, backend: Backend | None = None,
                   **backend_overrides: Any) -> tuple[Backend, str, str]:
    """The backend, this user's system prompt (profile + their marks) and its hash."""
    backend = backend or make_backend(cfg.get("classifier", {}), **{k: v for k, v in backend_overrides.items() if v})
    if store.user(user) is None:
        raise ValueError(f"no user {user!r}")
    profile_path = Path(users.for_user(cfg, user)["classifier"]["profile"])
    if not profile_path.exists():
        raise ValueError(f"{user} has no profile yet ({profile_path})")
    system = build_system_prompt(profile_path.read_text(encoding="utf-8"), store.labelled_examples(user))
    return backend, system, prompt_hash(system, backend.model)


def classify_one(cfg: dict[str, Any], store: Store, user: str, job_id: str, backend: Backend | None = None,
                 **backend_overrides: Any) -> dict[str, Any]:
    """Rank one posting for one user now (a posting they just added by hand), whatever their title
    filters say. No lock: it never touches what a running ranking is working on."""
    backend, system, phash = _ranking_setup(cfg, store, user, backend, **backend_overrides)
    row = store.get(job_id, user)
    if row is None:
        raise ValueError(f"no posting {job_id!r}")
    result = backend.classify(system, build_posting_message(row))
    store.save_classification(job_id, backend.name, backend.model, result, phash, user)
    return result


def _classify_pending(cfg: dict[str, Any], store: Store, user: str, limit: int | None, workers: int | None,
                      emit: Emit, should_stop: Callable[[], bool], job_ids: list[str] | None,
                      **backend_overrides: Any) -> ClassifyReport:
    ccfg = cfg.get("classifier", {})
    backend, system, phash = _ranking_setup(cfg, store, user, **backend_overrides)
    if job_ids is not None:
        rows = [r for r in (store.get(i, user) for i in job_ids) if r is not None][:limit]
    else:
        rows = store.pending(user, users.visible_to(cfg, store.user(user)), limit)
    rep = ClassifyReport()
    workers = workers or ccfg.get("workers", 4)
    log.info("classifying %d postings with %s/%s (%d workers)", len(rows), backend.name, backend.model, workers)
    emit({"type": "start", "total": len(rows), "model": backend.model})
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(backend.classify, system, build_posting_message(r)): r for r in rows}
        for fut in as_completed(futures):
            row = futures[fut]
            if should_stop():
                for f in futures:
                    f.cancel()  # queued calls are dropped; the few in flight finish and are discarded
                break
            try:
                result = fut.result()
            except (ClassifyError, Exception) as e:
                rep.failed.append(f"{row['id']}: {e}")
                emit({"type": "failed", "id": row["id"], "error": str(e)[:300]})
                continue
            # SQLite writes stay on this thread.
            store.save_classification(row["id"], backend.name, backend.model, result, phash, user)
            rep.done += 1
            log.info("[%d/%d] %-5s %3d  %s @ %s", rep.done, len(rows), result["fit"], result["score"],
                     row["title"], row["company"])
            emit({"type": "result", "id": row["id"], "title": row["title"], "company": row["company"],
                  "fit": result["fit"], "score": result["score"], "done": rep.done + len(rep.failed),
                  "total": len(rows)})
    return rep
