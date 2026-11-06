from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from ..http import PoliteClient
from ..models import Job


class Source:
    """A job source. `list_jobs` should be cheap; `fetch_detail` is called only
    for new postings that pass the rule filters."""

    name: str = ""
    # Sources whose list already includes descriptions skip fetch_detail.
    respect_robots: bool = True

    def __init__(self, client: PoliteClient, cfg: dict[str, Any]):
        self.client = client
        self.cfg = cfg

    def list_jobs(self) -> Iterator[Job]:
        raise NotImplementedError

    def detail_budget(self) -> int:
        """Max detail fetches this run (only postings without a description cost one)."""
        return int(self.cfg.get("max_details_per_run", 100))

    def fetch_detail(self, job: Job) -> Job | None:
        """Return the job with its description filled in, or None if it is closed/gone."""
        return job

    def health_check(self) -> str:
        """One small request; returns a one-line status."""
        raise NotImplementedError


def all_sources() -> dict[str, type[Source]]:
    from .ats import AtsBoards
    from .careers_gov import CareersGov
    from .linkedin import LinkedInGuest
    from .mcf import MyCareersFuture
    from .workday import WorkdayPublicService

    return {s.name: s for s in (MyCareersFuture, CareersGov, WorkdayPublicService, AtsBoards, LinkedInGuest)}
