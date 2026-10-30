"""LinkedIn's logged-out "jobs-guest" endpoints. Never uses your account or cookies.

Parsing is ported from ai-job-search-dev/ai-job-search (MIT, (c) 2026 Mads
Lorentzen), .agents/skills/linkedin-search/cli/src/helpers.ts.

LinkedIn's robots.txt disallows these paths for generic crawlers and its User
Agreement forbids automated access. It only runs with `enabled = true` and
`ignore_robots = true` in config.toml, and is tuned to be as conservative as
possible (see config.toml [sources.linkedin] and the www.linkedin.com host policy).
"""

from __future__ import annotations

import logging
import random
import re
from collections.abc import Iterator
from urllib.parse import urlencode

from ..http import HostUnavailable, PoliteClient
from ..models import Job
from ..textutil import clean_inline, html_to_text
from . import Source

log = logging.getLogger(__name__)

SEARCH_URL = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
DETAIL_URL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting"
WORKPLACE = {"onsite": "1", "remote": "2", "hybrid": "3"}


def extract_div(html: str, class_name: str) -> str | None:
    """Inner HTML of the first <div> with the class, tracking nested <div> depth."""
    m = re.search(rf'<div[^>]*class="[^"]*{re.escape(class_name)}[^"]*"[^>]*>', html, re.I)
    if not m:
        return None
    i = m.end()
    depth = 1
    while depth > 0:
        nxt_open = html.find("<div", i)
        nxt_close = html.find("</div>", i)
        if nxt_close == -1:
            return None
        if nxt_open != -1 and nxt_open < nxt_close:
            depth += 1
            i = nxt_open + 4
        else:
            depth -= 1
            i = nxt_close + 6
    return html[m.end(): i - 6]


def parse_cards(html: str) -> list[Job]:
    jobs = []
    for chunk in re.split(r'data-entity-urn="urn:li:jobPosting:', html)[1:]:
        id_m = re.match(r"(\d+)", chunk)
        if not id_m:
            continue
        job_id = id_m.group(1)
        title = None
        if h3 := re.search(r'class="base-search-card__title"[^>]*>([\s\S]*?)</h3>', chunk, re.I):
            title = clean_inline(h3.group(1))
        if not title and (sr := re.search(r'class="sr-only"[^>]*>([\s\S]*?)</span>', chunk, re.I)):
            title = clean_inline(sr.group(1))
        if not title:
            continue
        company = None
        if sub := re.search(r'class="base-search-card__subtitle"[^>]*>([\s\S]*?)</h4>', chunk, re.I):
            company = clean_inline(sub.group(1)) or None
        loc = re.search(r'class="job-search-card__location"[^>]*>([\s\S]*?)</span>', chunk, re.I)
        dt = re.search(r'class="job-search-card__listdate[^"]*"[^>]*datetime="([^"]+)"', chunk, re.I)
        jobs.append(Job(
            source="linkedin",
            native_id=job_id,
            url=f"https://www.linkedin.com/jobs/view/{job_id}",
            title=title,
            company=company,
            location=clean_inline(loc.group(1)) if loc else None,
            posted_at=dt.group(1) if dt else None,
        ))
    return jobs


def parse_detail(html: str) -> dict[str, object]:
    desc_html = extract_div(html, "show-more-less-html__markup") or extract_div(html, "description__text")
    criteria = {}
    for m in re.finditer(
        r'class="description__job-criteria-subheader"[^>]*>([\s\S]*?)</h3>[\s\S]*?'
        r'class="description__job-criteria-text[^"]*"[^>]*>([\s\S]*?)</span>',
        html, re.I,
    ):
        criteria[clean_inline(m.group(1)).lower()] = clean_inline(m.group(2))
    # Closed banner lives in the top card; recruiter boilerplate in the
    # description can quote the same phrase, so only search above it.
    desc_start = re.search(r'class="(?:show-more-less-html__markup|description__text)', html, re.I)
    top = html[: desc_start.start()] if desc_start else html
    return {
        "description": html_to_text(desc_html) if desc_html else None,
        "seniority": criteria.get("seniority level"),
        "employment_type": criteria.get("employment type"),
        "job_function": criteria.get("job function"),
        "industries": criteria.get("industries"),
        "is_active": not re.search(r"closed-job__flavor|no longer accepting applications", top, re.I),
    }


def _pick(value: object, rng: random.Random) -> int:
    """An int, or a random int from an inclusive [low, high] range."""
    if isinstance(value, (list, tuple)):
        return rng.randint(int(value[0]), int(value[1]))
    return int(value)  # type: ignore[arg-type]


class LinkedInGuest(Source):
    """Deliberately conservative: a random subset of queries in random order,
    one results page each, and a random detail budget per run, so no two runs
    look alike. Rate limits, the login-wall check and the cross-run cooldown
    live in the HTTP client / pipeline."""

    name = "linkedin"

    def __init__(self, client: PoliteClient, cfg: dict[str, object], rng: random.Random | None = None):
        super().__init__(client, cfg)
        self.rng = rng or random.Random()

    @property
    def respect_robots(self) -> bool:  # type: ignore[override]
        return not self.cfg.get("ignore_robots", False)

    def detail_budget(self) -> int:
        return _pick(self.cfg.get("max_details_per_round", 5), self.rng)

    def _get(self, url: str):
        resp = self.client.get(url, respect_robots=self.respect_robots)
        final = str(resp.url)
        if any(marker in final for marker in ("/authwall", "/login", "/checkpoint", "/uas/")):
            host = resp.url.host
            self.client.trip(host, f"redirected to a login wall ({resp.url.path})", "blocked")
            raise HostUnavailable(f"{host}: login wall")
        return resp

    def search_page(self, query: str, page: int) -> list[Job] | None:
        """One results page, newest first. None = past the last page."""
        params = {"keywords": query, "location": self.cfg.get("location", "Singapore"),
                  "f_TPR": f"r{int(self.cfg.get('search_window_days', 7)) * 86400}",
                  "sortBy": "DD", "start": page * 10}
        if wt := WORKPLACE.get(str(self.cfg.get("workplace", ""))):
            params["f_WT"] = wt
        resp = self._get(f"{SEARCH_URL}?{urlencode(params)}")
        if resp.status_code == 400 or not resp.text.strip():
            return None
        resp.raise_for_status()
        return parse_cards(resp.text)

    def list_jobs(self) -> Iterator[Job]:
        """Single-shot listing (used by `fetch --source linkedin` and health checks).
        The normal path is `linkedin_session`, which pages gradually across rounds."""
        queries = list(self.cfg.get("queries", []))
        self.rng.shuffle(queries)
        queries = queries[: _pick(self.cfg.get("queries_per_round", len(queries)), self.rng)]
        log.info("linkedin: %d queries: %s", len(queries), queries)
        seen: set[str] = set()
        for query in queries:
            cards = self.search_page(query, 0) or []
            for job in cards:
                if job.native_id not in seen:
                    seen.add(job.native_id)
                    yield job

    def fetch_detail(self, job: Job) -> Job | None:
        resp = self._get(f"{DETAIL_URL}/{job.native_id}")
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        d = parse_detail(resp.text)
        if not d["is_active"]:
            return None
        job.description = d["description"]  # type: ignore[assignment]
        job.meta.update({k: v for k, v in d.items() if k not in ("description", "is_active") and v})
        return job

    def health_check(self) -> str:
        params = urlencode({"keywords": "engineer", "location": "Singapore", "start": 0})
        resp = self._get(f"{SEARCH_URL}?{params}")
        resp.raise_for_status()
        n = len(parse_cards(resp.text))
        return "ok" if n else "degraded: 0 cards parsed"
