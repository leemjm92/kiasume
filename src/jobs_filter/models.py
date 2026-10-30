from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Job:
    source: str
    native_id: str
    url: str
    title: str
    company: str | None = None
    location: str | None = None
    posted_at: str | None = None  # ISO date (YYYY-MM-DD) when known
    description: str | None = None  # plain text
    salary_min: float | None = None
    salary_max: float | None = None
    salary_period: str | None = None  # "monthly" | "annual"
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def id(self) -> str:
        return f"{self.source}:{self.native_id}"


_COMPANY_NOISE = re.compile(
    r"\b(pte|ltd|limited|inc|llc|corp|corporation|co|company|singapore|sg|holdings|group|the)\b"
)
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def _norm(text: str | None, noise: re.Pattern[str] | None = None) -> str:
    t = (text or "").lower()
    t = re.sub(r"\([^)]*\)", " ", t)  # drop parentheticals: "(Hybrid)", "(Contract)"
    t = _NON_ALNUM.sub(" ", t)
    if noise is not None:
        t = noise.sub(" ", t)
    return " ".join(t.split())


def dedupe_key(job: Job) -> str:
    """Cross-source identity: the same role often appears on MCF, LinkedIn and the company board."""
    return f"{_norm(job.company, _COMPANY_NOISE)}|{_norm(job.title)}"
