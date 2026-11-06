"""MyCareersFuture (mycareersfuture.gov.sg) via the JSON API its website uses.

Undocumented but unauthenticated; the host has no robots.txt (404 = allow).
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

from ..http import HostUnavailable
from ..models import Job
from ..textutil import clean_inline, html_to_text
from . import Source

log = logging.getLogger(__name__)

API = "https://api.mycareersfuture.gov.sg/v2"


def parse_result(r: dict[str, Any]) -> Job:
    meta = r.get("metadata") or {}
    company = (r.get("hiringCompany") or {}).get("name") or (r.get("postedCompany") or {}).get("name")
    salary = r.get("salary") or {}
    hide_salary = meta.get("isHideSalary")
    districts = ((r.get("address") or {}).get("districts") or [])
    location = ", ".join(d.get("location", "") for d in districts if d.get("location")) or "Singapore"
    return Job(
        source="mcf",
        native_id=r["uuid"],
        url=meta.get("jobDetailsUrl") or f"https://www.mycareersfuture.gov.sg/job/{r['uuid']}",
        title=clean_inline(r.get("title")),
        company=clean_inline(company) or None,
        location=location,
        posted_at=meta.get("newPostingDate"),
        salary_min=None if hide_salary else salary.get("minimum"),
        salary_max=None if hide_salary else salary.get("maximum"),
        salary_period="monthly" if (salary.get("type") or {}).get("salaryType") == "Monthly" else None,
        meta={
            "position_levels": [p.get("position") for p in r.get("positionLevels") or []],
            "employment_types": [e.get("employmentType") for e in r.get("employmentTypes") or []],
            "skills": [s.get("skill") for s in r.get("skills") or []][:25],
            "flexible_work": [f.get("flexibleWorkArrangement") for f in r.get("flexibleWorkArrangements") or []],
            "applications": meta.get("totalNumberJobApplication"),
            "closes": (meta.get("expiryDate") or "")[:10] or None,  # the tracker's no-reply rule uses it
        },
    )


class MyCareersFuture(Source):
    name = "mcf"

    def list_jobs(self) -> Iterator[Job]:
        # Optional search window: stop paging once results get older than this.
        # Unset = no cutoff; volume is bounded by max_pages instead.
        max_age = self.cfg.get("max_age_days")
        cutoff = (date.today() - timedelta(days=max_age)).isoformat() if max_age else None
        page_size = self.cfg.get("page_size", 50)
        seen: set[str] = set()
        for query in self.cfg.get("queries", []):
            for page in range(self.cfg.get("max_pages", 3)):
                body: dict[str, Any] = {"search": query, "sortBy": ["new_posting_date"]}
                if self.cfg.get("min_salary"):
                    body["salary"] = self.cfg["min_salary"]
                try:
                    resp = self.client.post(f"{API}/search?limit={page_size}&page={page}", json=body)
                    resp.raise_for_status()
                except HostUnavailable:
                    raise
                except Exception as e:
                    log.warning("mcf search %r page %d failed: %s", query, page, e)
                    break
                results = resp.json().get("results") or []
                stale = False
                for r in results:
                    job = parse_result(r)
                    if cutoff and job.posted_at and job.posted_at < cutoff:
                        stale = True
                        continue
                    if job.native_id not in seen:
                        seen.add(job.native_id)
                        yield job
                # Results are newest-first: once we hit stale ones, later pages are older still.
                if stale or len(results) < page_size:
                    break

    def fetch_detail(self, job: Job) -> Job | None:
        resp = self.client.get(f"{API}/jobs/{job.native_id}")
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        d = resp.json()
        if ((d.get("status") or {}).get("jobStatus") or "Open") != "Open":
            return None
        job.description = html_to_text(d.get("description"))
        if d.get("minimumYearsExperience") is not None:
            job.meta["min_years_experience"] = d["minimumYearsExperience"]
        return job

    def health_check(self) -> str:
        resp = self.client.post(f"{API}/search?limit=1&page=0", json={"search": "engineer"})
        resp.raise_for_status()
        n = len(resp.json().get("results") or [])
        return "ok" if n else "degraded: 0 results for 'engineer'"
