from __future__ import annotations

import json
from datetime import date

from .store import Store


def _cell(text: str | None) -> str:
    return (text or "").replace("|", "/").replace("\n", " ")


def _remote(payload: dict) -> str:
    """Blank for onsite/hybrid roles and for verdicts made before the field existed."""
    value = payload.get("remote_eligibility")
    return "" if value in (None, "not_remote") else value


def render(store: Store, days: int, fits: tuple[str, ...], user: str) -> str:
    rows = store.ranked(days, fits, user)
    out = [f"# Job matches - {date.today().isoformat()}", ""]
    out.append(f"{len(rows)} postings rated {'/'.join(fits)} in the last {days} day(s).")
    out.append("")
    if not rows:
        return "\n".join(out)
    out += ["| # | Fit | Score | Title | Company | Type | Remote | Salary | Link |",
            "|---|---|---|---|---|---|---|---|---|"]
    for i, r in enumerate(rows, 1):
        p = json.loads(r["payload"])
        salary = ""
        if r["salary_max"]:
            low = f"{r['salary_min']:,.0f}" if r["salary_min"] else "?"
            salary = f"{low}-{r['salary_max']:,.0f}{'/mo' if r['salary_period'] == 'monthly' else ''}"
        out.append(
            f"| {i} | {r['fit']} | {r['score']} | {_cell(r['title'])} | {_cell(r['company'])} | "
            f"{p['role_type']} | {_remote(p)} | {salary} | [{r['source']}]({r['url']}) |"
        )
    out += ["", "## Details", ""]
    for i, r in enumerate(rows, 1):
        p = json.loads(r["payload"])
        out.append(f"### {i}. {r['title']} - {r['company']} ({r['fit']}, {r['score']})")
        out.append(f"`{r['id']}` · {r['location'] or ''} · posted {r['posted_at'] or '?'} · "
                   f"seniority: {p['seniority_match']} · SWE depth: {p['swe_depth_required']}"
                   + (f" · remote: {p['remote_eligibility']}" if _remote(p) else ""))
        out.append("")
        out.append(p["summary"])
        for label, key in (("Why", "reasons"), ("Gaps", "gaps"), ("Red flags", "red_flags"),
                           ("Interest signals", "interest_signals")):
            if p.get(key):
                out.append(f"- **{label}:** " + "; ".join(p[key]))
        if alts := store.alt_urls(r["id"]):
            out.append("- **Also posted at:** " + ", ".join(alts))
        out.append(f"- {r['url']}")
        out.append("")
    return "\n".join(out)
