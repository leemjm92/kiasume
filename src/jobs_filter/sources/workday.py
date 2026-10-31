"""Singapore public service on Workday (sggovterp.wd102.myworkdayjobs.com).

Statutory boards and polytechnics (LTA, IMDA, MAS, EMA, JTC, HPB, ...) post here;
many of their roles never reach Careers@Gov. The JSON API behind the careers
site is public; robots.txt only disallows /refreshFacet/.
- list: keyword search, 20 per page, relevance order (no date sort);
- detail: one GET per posting, with the agency, description and posting date.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

from ..http import HostUnavailable
from ..models import Job
from ..textutil import clean_inline, html_to_text
from . import Source

log = logging.getLogger(__name__)

SITE = "https://sggovterp.wd102.myworkdayjobs.com"
API = f"{SITE}/wday/cxs/sggovterp/PublicServiceCareers"
PAGE_SIZE = 20  # the API's maximum
_HEADERS = {"Accept": "application/json"}

# Workday prefixes agency names with an internal code ("MAS Monetary Authority of
# Singapore", "SDC-SLM Sentosa ..."). Stripping it gives Careers@Gov's name for most
# agencies; these are the ones whose names differ, so cross-source dedupe still works.
AGENCY_NAMES = {
    "HDB": "Housing and Development Board",       # Workday: "Housing & Development Board"
    "PUB": "PUB, The National Water Agency",       # Workday: "Public Utilities Board - SGP"
    "SSG": "Skills and Workforce Development Agency",  # SSG and WSG merged
    "WSG": "Skills and Workforce Development Agency",
}
_CODE = re.compile(r"^([A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*)\s+(?=\S+\s+\S)")
_REQ_ID = re.compile(r"JR-\d+")
_POSTED_DAYS = re.compile(r"(\d+)\+?\s+days?\s+ago", re.I)


def agency_name(raw: str | None) -> tuple[str | None, str | None]:
    """(agency name as Careers@Gov spells it, Workday's agency code)."""
    name = clean_inline(raw)
    if not name:
        return None, None
    m = _CODE.match(name)
    if not m:
        return name, None
    code = m.group(1)
    return AGENCY_NAMES.get(code, name[m.end():]), code


def _posted_on(text: str | None, today: date) -> str | None:
    """Approximate date from "Posted Today" / "Posted 3 Days Ago" ("30+" is a lower bound,
    so it is left unknown). The detail's startDate replaces it."""
    t = (text or "").lower()
    if "today" in t:
        return today.isoformat()
    if "yesterday" in t:
        return (today - timedelta(days=1)).isoformat()
    m = _POSTED_DAYS.search(t)
    if m and "+" not in t:
        return (today - timedelta(days=int(m.group(1)))).isoformat()
    return None


def parse_search(data: dict[str, Any], today: date | None = None) -> list[Job]:
    today = today or date.today()
    jobs = []
    for p in data.get("jobPostings") or []:
        path = p.get("externalPath") or ""
        if not path.startswith("/job/"):
            continue
        req = _REQ_ID.search(" ".join(p.get("bulletFields") or []) or path)
        jobs.append(Job(
            source="workday",
            native_id=path.rsplit("/", 1)[-1],  # == the detail's jobPostingId
            url=f"{SITE}/PublicServiceCareers{path}",
            title=clean_inline(p.get("title")),
            location="Singapore",
            posted_at=_posted_on(p.get("postedOn"), today),
            meta={"path": path, "job_req_id": req.group(0) if req else None,
                  "office": clean_inline(p.get("locationsText")) or None},
        ))
    return jobs


def apply_detail(job: Job, data: dict[str, Any]) -> Job | None:
    """Fill a listed job from its detail response; None if it is no longer posted."""
    info = data.get("jobPostingInfo") or {}
    if not info or info.get("posted") is False:
        return None
    company, code = agency_name((data.get("hiringOrganization") or {}).get("name"))
    job.url = info.get("externalUrl") or job.url
    job.title = clean_inline(info.get("title")) or job.title
    job.company = company
    job.posted_at = (info.get("startDate") or "")[:10] or job.posted_at
    job.description = html_to_text(info.get("jobDescription"))
    office = (info.get("jobRequisitionLocation") or {}).get("descriptor") or info.get("location")
    job.meta.update({
        "job_req_id": info.get("jobReqId") or job.meta.get("job_req_id"),
        "office": clean_inline(office) or job.meta.get("office"),
        "agency_code": code,
        "time_type": info.get("timeType"),
        # Workday's posting end date. Not always the advertised closing date (it can
        # differ from Careers@Gov's for the same role), and absent on some postings.
        "end_date": info.get("endDate"),
    })
    return job


class WorkdayPublicService(Source):
    name = "workday"

    def list_jobs(self) -> Iterator[Job]:
        max_pages = self.cfg.get("max_pages", 3)
        seen: set[str] = set()
        for query in self.cfg.get("queries", []):
            total = 0
            for page in range(max_pages):
                body = {"appliedFacets": {}, "limit": PAGE_SIZE, "offset": page * PAGE_SIZE, "searchText": query}
                try:
                    resp = self.client.post(f"{API}/jobs", json=body, headers=_HEADERS)
                    resp.raise_for_status()
                except HostUnavailable:
                    raise
                except Exception as e:
                    log.warning("workday search %r page %d failed: %s", query, page, e)
                    break
                data = resp.json()
                if page == 0:
                    total = data.get("total") or 0  # later pages report 0
                jobs = parse_search(data)
                for job in jobs:
                    if job.native_id not in seen:
                        seen.add(job.native_id)
                        yield job
                if len(jobs) < PAGE_SIZE or (page + 1) * PAGE_SIZE >= total:
                    break

    def fetch_detail(self, job: Job) -> Job | None:
        resp = self.client.get(f"{API}{job.meta['path']}", headers=_HEADERS)
        if resp.status_code in (404, 410):
            return None
        resp.raise_for_status()
        return apply_detail(job, resp.json())

    def health_check(self) -> str:
        body = {"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""}
        resp = self.client.post(f"{API}/jobs", json=body, headers=_HEADERS)
        resp.raise_for_status()
        n = resp.json().get("total") or 0
        return "ok" if n > 100 else f"degraded: only {n} open postings"
