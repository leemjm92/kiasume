"""Application tracking after you applied: each posting's timeline of events, its current stage,
a derived "no reply", and the analytics over all of a user's applications.

Events live in the application_events table (store.py), one row per step:

    applied -> acknowledged -> assessment -> interview (round 1, 2, ...) -> offer -> accepted
                                                    any of them -> rejected | withdrawn | declined

The current stage is the latest event (by date, then by when it was logged). Interviews are
numbered in timeline order (meta.round) and rejected / withdrawn / declined record the stage they
happened at (meta.at_stage); both are recomputed whenever the timeline changes, so editing or
deleting an event never leaves them stale.

"No reply" is never stored. An application still at applied or acknowledged counts as no reply
once today is on or after the later of (last event + no_reply_days) and, when the posting has a
known closing date, (closing date + after_closing_days). Logging any later event clears it.
Closing dates: meta.closes, which Careers@Gov, MyCareersFuture (expiryDate) and postings added by
hand carry. Workday's end_date is not one (it can be months away or just the posting's expiry).
"""

from __future__ import annotations

import json
import sqlite3
import statistics
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from .models import _COMPANY_NOISE, _norm
from .store import Store

STAGES = ("applied", "acknowledged", "assessment", "interview", "offer", "accepted", "declined", "rejected",
          "withdrawn")
ENDS = ("accepted", "declined", "rejected", "withdrawn")  # nothing comes after these
_AFTER = ("rejected", "withdrawn", "declined")  # record the stage they happened at
# How far along the hiring process each step is (for the funnel); the ends count as where they happened.
RANK = {"applied": 0, "acknowledged": 1, "assessment": 2, "interview": 3, "offer": 4, "accepted": 5}
RESPONSES = ("acknowledged", "assessment", "interview", "offer", "accepted", "declined", "rejected")
GOV_SOURCES = ("careers_gov", "workday")
BANDS = (("75-100", 75), ("50-74", 50), ("25-49", 25), ("0-24", 0))
MAX_AGE_DAYS = 5 * 366  # older event dates are typos (year 0026)
MAX_WEEKS = 104  # bars in "applications per week"
_FAMILY = {"greenhouse": "ats", "lever": "ats", "ashby": "ats"}


def settings(cfg: dict[str, Any]) -> tuple[int, int]:
    t = cfg.get("tracker", {})
    return int(t.get("no_reply_days", 21)), int(t.get("after_closing_days", 28))


def today() -> date:
    return date.today()


def check_date(d: date) -> date:
    """Refuse dates that can only be typos. A day ahead is fine: the browser's time zone may be."""
    if d > today() + timedelta(days=1):
        raise ValueError(f"{d.isoformat()} is in the future; check the date")
    if d < today() - timedelta(days=MAX_AGE_DAYS):
        raise ValueError(f"{d.isoformat()} is more than five years ago; check the year")
    return d


def closing_date(meta: dict[str, Any]) -> date | None:
    """None when there's no real closing date: Careers@Gov writes 9999-12-31 for "open until filled"."""
    try:
        d = date.fromisoformat(str(meta.get("closes"))[:10]) if meta.get("closes") else None
    except ValueError:
        return None
    return d if d and d.year < 2099 else None


# -- timelines ----------------------------------------------------------------------------------

def renumber(store: Store, user: str, job_id: str) -> None:
    """Recompute interview rounds and the at_stage of rejected / withdrawn / declined, in timeline order."""
    rounds, previous = 0, None
    for e in store.events(user, job_id):
        meta = json.loads(e["meta"] or "{}")
        want = dict(meta)
        want.pop("round", None)
        want.pop("at_stage", None)
        if e["stage"] == "interview":
            rounds += 1
            want["round"] = rounds
        elif e["stage"] in _AFTER and previous:
            want["at_stage"] = previous
        if want != meta:
            store.update_event(user, e["id"], meta=want)
        if e["stage"] not in _AFTER:
            previous = e["stage"]


def event_dict(e: sqlite3.Row) -> dict[str, Any]:
    return {"id": e["id"], "stage": e["stage"], "on_date": e["on_date"], "note": e["note"],
            "meta": json.loads(e["meta"] or "{}"), "created_at": e["created_at"]}


def state(events: list[dict[str, Any]], closes: date | None, cfg: dict[str, Any], now: date | None = None) -> dict[str, Any]:
    """Current stage, whether it counts as no reply, and whether a follow-up is due.

    `events` in timeline order. A follow-up is due when nothing has happened for no_reply_days
    while waiting on the employer (applied, acknowledged, assessment, interview); for applied /
    acknowledged that is exactly "no reply" (closing-date rule included)."""
    now = now or today()
    no_reply_days, after_closing = settings(cfg)
    last = events[-1]
    stage = last["stage"]
    last_date = date.fromisoformat(last["on_date"])
    # (Capped: a year 9999 stored before dates were checked must not overflow.)
    due = min(last_date, now + timedelta(days=1)) + timedelta(days=no_reply_days)
    if stage in ("applied", "acknowledged") and closes:
        due = max(due, closes + timedelta(days=after_closing))
    waiting = stage in ("applied", "acknowledged", "assessment", "interview")
    no_reply = stage in ("applied", "acknowledged") and now >= due
    return {"stage": stage, "status": "no_reply" if no_reply else stage, "last_date": last["on_date"],
            "days_since": (now - last_date).days, "follow_up": waiting and now >= due,
            "follow_up_from": due.isoformat() if waiting else None}


def applications(cfg: dict[str, Any], store: Store, user: str, now: date | None = None) -> list[dict[str, Any]]:
    """Every posting this user has a timeline for, newest activity first."""
    by_job: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in store.events(user):
        by_job[e["job_id"]].append(event_dict(e))
    out = []
    for r in store.application_rows(user):
        events = by_job.get(r["id"])
        if not events:
            continue
        meta = json.loads(r["meta"] or "{}")
        closes = closing_date(meta)
        payload = json.loads(r["payload"]) if r["payload"] else {}
        applied = next((e for e in events if e["stage"] == "applied"), None)
        out.append({"id": r["id"], "title": r["title"], "company": r["company"], "source": r["source"],
                    "url": r["url"], "location": r["location"], "score": r["score"], "fit": r["fit"],
                    "role_type": payload.get("role_type"), "label": r["user_label"],
                    "closes": closes.isoformat() if closes else None,
                    "applied_on": applied["on_date"] if applied else None,
                    "events": events, **state(events, closes, cfg, now)})
    out.sort(key=lambda a: (a["last_date"], a["events"][-1]["created_at"]), reverse=True)
    return out


# -- analytics ----------------------------------------------------------------------------------

def _reached(events: list[dict[str, Any]]) -> int:
    """How far along an application got (RANK), counting rejected / declined where they happened."""
    best = 0
    for e in events:
        stage = e["meta"].get("at_stage") if e["stage"] in _AFTER else e["stage"]
        best = max(best, RANK.get(stage or "applied", 0))
    return best


def _responded(events: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((e for e in events if e["stage"] in RESPONSES), None)


def _path(app: dict[str, Any]) -> list[str]:
    """Applied, the steps reached in hiring order, then where it ended: "<end>@<last step>" so a
    rejection after an interview and one straight after applying are separate nodes."""
    steps = sorted({e["stage"] for e in app["events"]} & {"acknowledged", "assessment", "interview", "offer"},
                   key=RANK.__getitem__)
    ends = [e["stage"] for e in app["events"] if e["stage"] in ENDS]
    end = ends[-1] if ends else "no_reply" if app["status"] == "no_reply" else "waiting"
    path = ["applied", *steps]
    return [*path, f"{end}@{path[-1]}"]


def _flow(apps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    links: dict[tuple[str, str], int] = defaultdict(int)
    for a in apps:
        path = _path(a)
        for src, dst in zip(path, path[1:]):
            links[src, dst] += 1
    return [{"source": src, "target": dst, "count": n} for (src, dst), n in links.items()]


def is_government(app: dict[str, Any], agencies: set[str]) -> bool:
    return app["source"] in GOV_SOURCES or _norm(app["company"], _COMPANY_NOISE) in agencies


def _rates(apps: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(apps)
    responded = sum(1 for a in apps if _responded(a["events"]))
    interviewed = sum(1 for a in apps if _reached(a["events"]) >= RANK["assessment"])
    return {"applications": n, "responded": responded, "interviewed": interviewed,
            "response_rate": round(responded / n, 3) if n else None,
            "interview_rate": round(interviewed / n, 3) if n else None}


def _group(apps: list[dict[str, Any]], key) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for a in apps:
        groups[key(a)].append(a)
    return sorted(({"key": k, **_rates(v)} for k, v in groups.items()), key=lambda g: -g["applications"])


def band(score: int | None) -> str:
    if score is None:
        return "unranked"
    return next(name for name, low in BANDS if score >= low)


def _week(d: str) -> str:
    day = date.fromisoformat(d)
    return (day - timedelta(days=day.weekday())).isoformat()  # Monday


def analytics(cfg: dict[str, Any], store: Store, user: str, now: date | None = None) -> dict[str, Any]:
    """The funnel and the same applications as a flow (Sankey links), applications per week, and response / interview rates by score band, source and
    role type; time to first response for government vs private employers."""
    apps = [a for a in applications(cfg, store, user, now) if a["applied_on"]]
    funnel = [
        {"key": "applied", "count": len(apps)},
        {"key": "responded", "count": sum(1 for a in apps if _responded(a["events"]))},
        {"key": "assessment_or_interview", "count": sum(1 for a in apps if _reached(a["events"]) >= RANK["assessment"])},
        {"key": "offer", "count": sum(1 for a in apps if _reached(a["events"]) >= RANK["offer"])},
        {"key": "accepted", "count": sum(1 for a in apps if any(e["stage"] == "accepted" for e in a["events"]))},
    ]
    weeks: dict[str, int] = defaultdict(int)
    for a in apps:
        weeks[_week(a["applied_on"])] += 1
    per_week = []
    if weeks:
        # Bounded, whatever dates are stored: the last MAX_WEEKS, up to this week (or next, for an
        # application dated tomorrow in the browser's time zone).
        this = now or today()
        end = date.fromisoformat(max(_week(this.isoformat()), min(max(weeks), _week((this + timedelta(days=1)).isoformat()))))
        day = min(end, max(date.fromisoformat(min(weeks)), end - timedelta(weeks=MAX_WEEKS - 1)))
        while day <= end:  # every week, empty ones included, so the bars read as a timeline
            per_week.append({"week": day.isoformat(), "count": weeks.get(day.isoformat(), 0)})
            day += timedelta(days=7)
    order = [name for name, _ in BANDS] + ["unranked"]
    bands = sorted(_group(apps, lambda a: band(a["score"])), key=lambda g: order.index(g["key"]))

    agencies = store.agency_companies()
    first: dict[str, list[int]] = {"government": [], "private": []}
    for a in apps:
        if r := _responded(a["events"]):
            days = (date.fromisoformat(r["on_date"]) - date.fromisoformat(a["applied_on"])).days
            first["government" if is_government(a, agencies) else "private"].append(max(0, days))
    response_time = [{"key": k, "responses": len(v), "median_days": statistics.median(v) if v else None,
                      "applications": sum(1 for a in apps if is_government(a, agencies) == (k == "government"))}
                     for k, v in first.items()]
    return {"total": len(apps), "funnel": funnel, "flow": _flow(apps), "per_week": per_week, "by_band": bands,
            "by_source": _group(apps, lambda a: _FAMILY.get(a["source"], a["source"])),
            "by_role": _group(apps, lambda a: a["role_type"] or "unranked"),
            "response_time": response_time}
