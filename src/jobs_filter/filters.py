"""Cheap rule filters, applied before any LLM call.

`reject_reason` runs on list data (before any detail fetch); `detail_reject_reason`
runs once the description is known.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from .models import Job


def _title_reason(include: re.Pattern[str] | None, exclude: re.Pattern[str] | None, title: str) -> str | None:
    if exclude and (m := exclude.search(title)):
        return f"title excludes {m.group(0)!r}"
    if include and not include.search(title):
        return "title matches no include pattern"
    return None


def _compile(patterns: list[str]) -> re.Pattern[str] | None:
    if not patterns:
        return None
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.I)


@dataclass
class Rules:
    title_include: re.Pattern[str] | None = None
    title_exclude: re.Pattern[str] | None = None
    # Locations that are fine outright (Singapore / APAC / anywhere).
    location_include: re.Pattern[str] | None = None
    # Other locations that are kept only because they are remote; such jobs get
    # meta["remote_outside_sg"] and must pass `remote_exclude` on the description.
    remote_location: re.Pattern[str] | None = None
    # Remote, but qualified with a non-APAC country/state/region ("Remote - USA").
    remote_location_exclude: re.Pattern[str] | None = None
    # Description phrases that rescue a region-tied remote role ("work from anywhere").
    remote_rescue: re.Pattern[str] | None = None
    remote_exclude: re.Pattern[str] | None = None
    # Per-user title filters {user: (include, exclude)}: when set, a title is kept if any user's
    # filters keep it, and title_include / title_exclude above are not used.
    titles: dict[str, tuple[re.Pattern[str] | None, re.Pattern[str] | None]] | None = None
    min_monthly_salary: float = 0
    max_age_days: int | None = None  # unset = never reject by age
    today: date = field(default_factory=date.today)

    @classmethod
    def from_config(cls, raw: dict[str, Any], **overrides: Any) -> Rules:
        rules = cls(
            title_include=_compile(raw.get("title_include", [])),
            title_exclude=_compile(raw.get("title_exclude", [])),
            location_include=_compile(raw.get("location_include", [])),
            remote_location=_compile(raw.get("remote_location", [])),
            remote_location_exclude=_compile(raw.get("remote_location_exclude", [])),
            remote_rescue=_compile(raw.get("remote_rescue", [])),
            remote_exclude=_compile(raw.get("remote_exclude", [])),
            min_monthly_salary=raw.get("min_monthly_salary", 0),
            max_age_days=raw.get("max_age_days"),
        )
        for k, v in overrides.items():
            setattr(rules, k, v)
        return rules

    def reject_reason(self, job: Job) -> str | None:
        """Return why the job should be dropped, or None to keep it."""
        title = job.title or ""
        if self.titles is not None:
            reasons = [_title_reason(inc, exc, title) for inc, exc in self.titles.values()]
            if reasons and all(reasons):
                return reasons[0]
        elif reason := _title_reason(self.title_include, self.title_exclude, title):
            return reason
        if self.location_include and not self.location_include.search(job.location or ""):
            location = job.location or ""
            if not (self.remote_location and self.remote_location.search(location)):
                return f"location {job.location!r}"
            if self.remote_location_exclude and self.remote_location_exclude.search(location):
                rescued = self.remote_rescue and self.remote_rescue.search(job.description or "")
                if not rescued:
                    return f"remote, but limited to {job.location!r}"
            job.meta["remote_outside_sg"] = True
        if self.min_monthly_salary and job.salary_max:
            monthly = job.salary_max / 12 if job.salary_period == "annual" else job.salary_max
            if monthly < self.min_monthly_salary:
                return f"salary max {monthly:.0f}/month below floor"
        if self.max_age_days and job.posted_at:
            try:
                posted = date.fromisoformat(job.posted_at[:10])
            except ValueError:
                posted = None
            if posted and posted < self.today - timedelta(days=self.max_age_days):
                return f"posted {job.posted_at[:10]}, older than {self.max_age_days}d"
        return None

    def detail_reject_reason(self, job: Job) -> str | None:
        if job.meta.get("remote_outside_sg") and self.remote_exclude and job.description:
            if m := self.remote_exclude.search(job.description):
                return f"remote, but restricted: {' '.join(m.group(0).split())!r}"
        return None
