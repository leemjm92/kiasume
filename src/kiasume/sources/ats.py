"""Company job boards via the public, documented ATS APIs (Greenhouse, Lever, Ashby).

One request per company returns every open role with its description, so
there is no detail stage.
"""

from __future__ import annotations

import html as _html
import logging
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from ..http import HostUnavailable
from ..models import Job
from ..textutil import clean_inline, html_to_text
from . import Source

log = logging.getLogger(__name__)


def _ms_to_date(ms: Any) -> str | None:
    if not isinstance(ms, (int, float)):
        return None
    return datetime.fromtimestamp(ms / 1000, UTC).date().isoformat()


def parse_greenhouse(slug: str, company: str, data: dict[str, Any]) -> list[Job]:
    jobs = []
    for j in data.get("jobs") or []:
        jobs.append(Job(
            source="greenhouse",
            native_id=f"{slug}/{j['id']}",
            url=j.get("absolute_url") or "",
            title=clean_inline(j.get("title")),
            company=company,
            location=clean_inline((j.get("location") or {}).get("name")) or None,
            posted_at=(j.get("first_published") or j.get("updated_at") or "")[:10] or None,
            # Greenhouse returns HTML-escaped HTML.
            description=html_to_text(_html.unescape(j.get("content") or "")),
            meta={"departments": [d.get("name") for d in j.get("departments") or []]},
        ))
    return jobs


def parse_lever(slug: str, company: str, data: list[dict[str, Any]]) -> list[Job]:
    jobs = []
    for j in data or []:
        cats = j.get("categories") or {}
        locations = [cats.get("location")] + list(cats.get("allLocations") or [])
        parts = [j.get("descriptionPlain") or ""]
        for lst in j.get("lists") or []:
            parts.append(f"{lst.get('text', '')}:\n{html_to_text(lst.get('content'))}")
        parts.append(j.get("additionalPlain") or "")
        jobs.append(Job(
            source="lever",
            native_id=f"{slug}/{j['id']}",
            url=j.get("hostedUrl") or "",
            title=clean_inline(j.get("text")),
            company=company,
            location=" / ".join(dict.fromkeys(l for l in locations if l)) or None,
            posted_at=_ms_to_date(j.get("createdAt")),
            description=html_to_text("\n\n".join(p for p in parts if p).replace("\n", "<br>")),
            meta={"team": cats.get("team"), "commitment": cats.get("commitment"), "workplace": j.get("workplaceType")},
        ))
    return jobs


def parse_ashby(slug: str, company: str, data: dict[str, Any]) -> list[Job]:
    jobs = []
    for j in data.get("jobs") or []:
        if j.get("isListed") is False:
            continue
        locations = [j.get("location")] + [s.get("location") for s in j.get("secondaryLocations") or []]
        if j.get("isRemote"):
            locations.append("Remote")
        comp = (j.get("compensation") or {}).get("compensationTierSummary")
        jobs.append(Job(
            source="ashby",
            native_id=f"{slug}/{j['id']}",
            url=j.get("jobUrl") or "",
            title=clean_inline(j.get("title")),
            company=company,
            location=" / ".join(dict.fromkeys(l for l in locations if l)) or None,
            posted_at=(j.get("publishedAt") or "")[:10] or None,
            description=html_to_text(j.get("descriptionHtml")) or (j.get("descriptionPlain") or ""),
            meta={"department": j.get("department"), "team": j.get("team"),
                  "employment_type": j.get("employmentType"), "compensation": comp},
        ))
    return jobs


BOARDS = {
    "greenhouse": ("https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true", parse_greenhouse),
    "lever": ("https://api.lever.co/v0/postings/{slug}?mode=json", parse_lever),
    "ashby": ("https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true", parse_ashby),
}


class AtsBoards(Source):
    name = "ats"

    def list_jobs(self) -> Iterator[Job]:
        for entry in self.cfg.get("companies", []):
            kind, slug = entry["ats"], entry["slug"]
            company = entry.get("name", slug)
            url_tpl, parser = BOARDS[kind]
            try:
                resp = self.client.get(url_tpl.format(slug=slug))
                resp.raise_for_status()
                jobs = parser(slug, company, resp.json())
            except HostUnavailable as e:
                log.warning("skipping %s board %s: %s", kind, slug, e)
                continue
            except Exception as e:
                log.warning("%s board %s failed: %s", kind, slug, e)
                continue
            yield from jobs

    def health_check(self) -> str:
        bad = []
        for entry in self.cfg.get("companies", [])[:3]:
            url_tpl, _ = BOARDS[entry["ats"]]
            resp = self.client.get(url_tpl.format(slug=entry["slug"]))
            if resp.status_code != 200:
                bad.append(f"{entry['slug']}={resp.status_code}")
        return "ok" if not bad else "degraded: " + ", ".join(bad)
