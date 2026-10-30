from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .classify import ClassifyError, build_posting_message, build_system_prompt, make_backend, prompt_hash
from .config import build_client, resolve
from .filters import Rules
from .http import HostUnavailable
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


def collect(cfg: dict[str, Any], store: Store, only: list[str] | None = None) -> dict[str, SourceReport]:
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
                continue  # runs on its own schedule (e.g. `jobs-filter linkedin-session`)
            rep = reports[name] = SourceReport()
            min_gap = src_cfg.get("min_hours_between_runs")
            last = store.last_run(name)
            if min_gap and last and datetime.now(UTC) - last < timedelta(hours=min_gap):
                rep.errors.append(f"skipped: last run {last:%Y-%m-%d %H:%M} UTC, "
                                  f"min_hours_between_runs = {min_gap}")
                continue
            store.mark_run(name)
            source = cls(client, src_cfg)
            rules = Rules.from_config({**filters_cfg, **src_cfg.get("filters", {})})
            budget = source.detail_budget()
            candidates = []
            try:
                for job in source.list_jobs():
                    rep.listed += 1
                    if store.exists(job.id):
                        rep.known += 1
                        store.touch(job.id)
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

            fetched = 0
            for i, job in enumerate(candidates):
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
    """
    filters_cfg = cfg.get("filters", {})
    source_of = {"greenhouse": "ats", "lever": "ats", "ashby": "ats"}
    rules_by_source: dict[str, Rules] = {}

    def rules_for(source: str) -> tuple[str, Rules]:
        src = source_of.get(source, source)
        if src not in rules_by_source:
            src_cfg = cfg.get("sources", {}).get(src, {})
            rules_by_source[src] = Rules.from_config({**filters_cfg, **src_cfg.get("filters", {})})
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


def classify_pending(cfg: dict[str, Any], store: Store, limit: int | None = None, workers: int | None = None,
                     **backend_overrides: Any) -> ClassifyReport:
    ccfg = cfg.get("classifier", {})
    backend = make_backend(ccfg, **{k: v for k, v in backend_overrides.items() if v})
    profile = Path(resolve(ccfg.get("profile", "profile.md"))).read_text()
    system = build_system_prompt(profile, store.labelled_examples())
    phash = prompt_hash(system, backend.model)
    rows = store.pending(limit)
    rep = ClassifyReport()
    workers = workers or ccfg.get("workers", 4)
    log.info("classifying %d postings with %s/%s (%d workers)", len(rows), backend.name, backend.model, workers)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(backend.classify, system, build_posting_message(r)): r for r in rows}
        for fut in as_completed(futures):
            row = futures[fut]
            try:
                result = fut.result()
            except (ClassifyError, Exception) as e:
                rep.failed.append(f"{row['id']}: {e}")
                continue
            # SQLite writes stay on this thread.
            store.save_classification(row["id"], backend.name, backend.model, result, phash)
            rep.done += 1
            log.info("[%d/%d] %-5s %3d  %s @ %s", rep.done, len(rows), result["fit"], result["score"],
                     row["title"], row["company"])
    return rep
