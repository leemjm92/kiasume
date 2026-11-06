"""Careers@Gov (jobs.careers.gov.sg).

robots.txt disallows /api/, so we never call it. Instead:
- list: the home page embeds every open job (id, title, agency, experience
  levels, timestamps) in its Next.js flight data - one request for ~2k jobs;
- detail: each job page carries a schema.org JobPosting JSON-LD block.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from ..models import Job
from ..textutil import clean_inline, html_to_text
from . import Source

BASE = "https://jobs.careers.gov.sg"

_FLIGHT_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
_JSON_LD = re.compile(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.S | re.I)


def _iso_date(ms: Any) -> str | None:
    if not isinstance(ms, (int, float)):
        return None
    return datetime.fromtimestamp(ms / 1000, UTC).date().isoformat()


def parse_listing(page_html: str) -> list[dict[str, Any]]:
    payload = "".join(json.loads(c) for c in _FLIGHT_CHUNK.findall(page_html))
    decoder = json.JSONDecoder()
    jobs: dict[str, dict[str, Any]] = {}
    for m in re.finditer(r'"jobs":\[', payload):
        try:
            arr, _ = decoder.raw_decode(payload, m.end() - 1)
        except json.JSONDecodeError:
            continue
        for j in arr:
            if isinstance(j, dict) and isinstance(j.get("id"), str) and j.get("name"):
                jobs[j["id"]] = j
    return list(jobs.values())


def listing_to_job(j: dict[str, Any]) -> Job:
    source_kind = j.get("jobSource") or "hrp"
    return Job(
        source="careers_gov",
        native_id=j["id"],
        url=f"{BASE}/jobs/{source_kind}/{j['id']}",
        title=clean_inline(j["name"]),
        company=clean_inline(j.get("agency")) or None,
        location="Singapore",
        posted_at=_iso_date(j.get("activityTimestamp")),
        meta={
            "department": j.get("department"),
            "employment_type": j.get("employmentType"),
            "experience_levels": j.get("experienceLevels"),
            "closes": _iso_date(j.get("closingTimestamp")),
        },
    )


def parse_detail(page_html: str) -> dict[str, Any] | None:
    for block in _JSON_LD.findall(page_html):
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            continue
        for item in data if isinstance(data, list) else [data]:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                return item
    return None


class CareersGov(Source):
    name = "careers_gov"

    def list_jobs(self) -> Iterator[Job]:
        resp = self.client.get(f"{BASE}/")
        resp.raise_for_status()
        for j in parse_listing(resp.text):
            if j.get("isAvailable") is False:
                continue
            yield listing_to_job(j)

    def fetch_detail(self, job: Job) -> Job | None:
        resp = self.client.get(job.url)
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        posting = parse_detail(resp.text)
        if posting is None:
            return None
        job.description = html_to_text(posting.get("description"))
        if posting.get("datePosted"):
            job.posted_at = str(posting["datePosted"])[:10]
        return job

    def health_check(self) -> str:
        resp = self.client.get(f"{BASE}/")
        resp.raise_for_status()
        n = len(parse_listing(resp.text))
        return "ok" if n > 100 else f"degraded: only {n} jobs parsed from home page"
