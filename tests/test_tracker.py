import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from kiasume import tracker
from kiasume.models import Job
from kiasume.store import Store
from kiasume.web.server import create_app
from tests.test_web import RESULT, env, login  # noqa: F401  (fixture)

CFG = {"tracker": {"no_reply_days": 21, "after_closing_days": 28}}


def _ev(stage, on, **meta):
    return {"stage": stage, "on_date": on, "meta": meta, "created_at": on}


def test_backfill_applied_marks_once(tmp_path):
    path = tmp_path / "jobs.db"
    db = sqlite3.connect(path)  # a database from before the tracker: marks, no events table
    db.executescript("CREATE TABLE marks (user_id TEXT NOT NULL, job_id TEXT NOT NULL, label TEXT NOT NULL, "
                     "note TEXT, at TEXT NOT NULL, PRIMARY KEY (user_id, job_id));")
    db.executemany("INSERT INTO marks VALUES (?,?,?,?,?)", [
        ("admin", "mcf:1", "applied", None, "2026-10-01T03:00:00+00:00"),
        ("admin", "mcf:2", "interested", None, "2026-10-02T03:00:00+00:00"),
        ("ann", "mcf:1", "applied", "via referral", "2026-10-05T03:00:00+00:00")])
    db.commit()
    db.close()

    s = Store(path)
    rows = [(e["user_id"], e["job_id"], e["stage"], e["on_date"]) for e in s.db.execute(
        "SELECT * FROM application_events ORDER BY user_id")]
    assert rows == [("admin", "mcf:1", "applied", "2026-10-01"), ("ann", "mcf:1", "applied", "2026-10-05")]
    # Deleting one and reopening (twice) must not bring it back or duplicate the other.
    s.delete_event("ann", s.events("ann")[0]["id"])
    s.close()
    for _ in range(2):
        s = Store(path)
        s.close()
    s = Store(path)
    assert [e["job_id"] for e in s.events("admin")] == ["mcf:1"] and s.events("ann") == []


def test_marking_applied_elsewhere_records_the_event_and_unmarking_keeps_it(tmp_path):
    s = Store(tmp_path / "jobs.db")
    s.insert(Job(source="mcf", native_id="1", url="u", title="AI Engineer", company="Acme"), "new")
    s.set_label("mcf:1", "applied", None, "admin")
    s.set_label("mcf:1", "applied", "again", "admin")
    assert [e["stage"] for e in s.events("admin", "mcf:1")] == ["applied"]
    s.set_label("mcf:1", None, None, "admin")
    assert len(s.events("admin", "mcf:1")) == 1


def test_stage_derivation_and_no_reply():
    d = date.fromisoformat
    events = [_ev("applied", "2026-10-01")]
    st = tracker.state(events, None, CFG, now=d("2026-10-21"))
    assert (st["status"], st["days_since"], st["follow_up"]) == ("applied", 20, False)
    st = tracker.state(events, None, CFG, now=d("2026-10-22"))
    assert (st["stage"], st["status"], st["follow_up"]) == ("applied", "no_reply", True)
    # A known closing date pushes it back: closes + 28 days is later than applied + 21.
    assert tracker.state(events, d("2026-10-20"), CFG, now=d("2026-11-16"))["status"] == "applied"
    assert tracker.state(events, d("2026-10-20"), CFG, now=d("2026-11-17"))["status"] == "no_reply"
    # Acknowledged waits the same way; the clock restarts at the acknowledgement.
    ack = [*events, _ev("acknowledged", "2026-10-10")]
    assert tracker.state(ack, None, CFG, now=d("2026-10-30"))["status"] == "acknowledged"
    assert tracker.state(ack, None, CFG, now=d("2026-10-31"))["status"] == "no_reply"
    # Any later event clears it; an interview gone quiet only asks for a follow-up.
    iv = [*ack, _ev("interview", "2026-10-12")]
    st = tracker.state(iv, None, CFG, now=d("2026-12-01"))
    assert (st["status"], st["follow_up"]) == ("interview", True)
    assert tracker.state([*iv, _ev("rejected", "2026-10-20")], None, CFG, now=d("2026-12-01"))["follow_up"] is False


def test_events_api_add_edit_delete(env):  # noqa: F811
    cfg, client = env
    assert client.post("/api/applications/event", json={"id": "mcf:0", "stage": "interview"}).status_code == 409
    client.post("/api/label", json={"id": "mcf:0", "label": "applied"})  # creates the applied event, today
    apps = client.get("/api/applications").json()
    assert [(a["id"], a["stage"], a["applied_on"]) for a in apps] == [("mcf:0", "applied", date.today().isoformat())]

    applied_id = apps[0]["events"][0]["id"]
    r = client.post("/api/applications/event/edit", json={"event_id": applied_id, "on_date": "2026-09-01"})
    assert r.json()["application"]["applied_on"] == "2026-09-01"
    add = lambda stage, on, note=None: client.post(  # noqa: E731
        "/api/applications/event", json={"id": "mcf:0", "stage": stage, "on_date": on, "note": note})
    assert add("applied", "2026-09-02").status_code == 409
    add("acknowledged", "2026-09-05")
    add("interview", "2026-09-20", "with the team lead")
    second = add("interview", "2026-09-27").json()["event_id"]
    app = add("rejected", "2026-10-01", "  ").json()["application"]
    assert [(e["stage"], e["meta"]) for e in app["events"]] == [
        ("applied", {}), ("acknowledged", {}), ("interview", {"round": 1}), ("interview", {"round": 2}),
        ("rejected", {"at_stage": "interview"})]
    assert app["events"][2]["note"] == "with the team lead" and app["events"][4]["note"] is None
    assert app["stage"] == "rejected" and app["follow_up"] is False

    # Mistakes: the second interview was really an assessment, and the rejection came after the first.
    app = client.post("/api/applications/event/edit", json={"event_id": second, "stage": "assessment"}).json()["application"]
    assert [e["meta"] for e in app["events"]][2:] == [{"round": 1}, {}, {"at_stage": "assessment"}]
    assert client.post("/api/applications/event/edit", json={"event_id": applied_id, "stage": "offer"}).status_code == 400
    assert client.post("/api/applications/event/delete", json={"event_id": applied_id}).status_code == 409
    rejected = app["events"][-1]["id"]
    app = client.post("/api/applications/event/delete", json={"event_id": rejected}).json()["application"]
    assert app["stage"] == "assessment"
    assert client.post("/api/applications/event/delete", json={"event_id": rejected}).status_code == 404
    assert client.post("/api/applications/event", json={"id": "nope", "stage": "applied"}).status_code == 404
    assert client.post("/api/applications/event", json={"id": "mcf:0", "stage": "ghosted"}).status_code == 422


def test_events_are_per_user_and_need_a_login(env):  # noqa: F811
    cfg, client = env
    client.post("/api/label", json={"id": "mcf:0", "label": "applied"})
    event_id = client.get("/api/applications").json()[0]["events"][0]["id"]
    store = Store(Path(cfg["run"]["db_path"]))
    store.add_user("ann", "Ann", settings={"onboarded": True})
    store.close()
    other = TestClient(create_app(cfg))
    assert other.get("/api/applications").status_code == 401
    assert other.post("/api/applications/event/delete", json={"event_id": event_id}).status_code == 401
    login(cfg, other, "ann")
    assert other.get("/api/applications").json() == []
    assert other.post("/api/applications/event/edit", json={"event_id": event_id, "note": "x"}).status_code == 404
    assert other.post("/api/applications/event/delete", json={"event_id": event_id}).status_code == 404
    assert other.post("/api/applications/event", json={"id": "mcf:0", "stage": "offer"}).status_code == 409
    assert len(client.get("/api/applications").json()[0]["events"]) == 1


def test_closing_date_from_meta_but_not_workday():
    assert tracker.closing_date({"closes": "2026-12-31"}) == date(2026, 12, 31)
    assert tracker.closing_date({"end_date": "2026-12-31"}) is None
    assert tracker.closing_date({"closes": "soon"}) is None


def test_analytics_on_a_small_fixture(tmp_path):
    s = Store(tmp_path / "jobs.db")
    jobs = [  # (source, company, score, role, timeline)
        ("careers_gov", "GovTech", 80, "ai_engineering", [("applied", "2026-10-05"), ("acknowledged", "2026-10-07"),
                                                          ("interview", "2026-10-15"), ("offer", "2026-10-25"),
                                                          ("accepted", "2026-10-27")]),
        ("mcf", "GovTech", 78, "ai_engineering", [("applied", "2026-10-06"), ("rejected", "2026-10-26")]),
        ("greenhouse", "Stripe", 60, "software_engineering", [("applied", "2026-10-13"), ("assessment", "2026-10-16")]),
        ("lever", "Palantir", 30, "data", [("applied", "2026-10-14")]),
        ("manual", "Tiny Co", None, None, [("applied", "2026-10-20"), ("withdrawn", "2026-10-21")]),
    ]
    for i, (source, company, score, role, timeline) in enumerate(jobs):
        job = Job(source=source, native_id=str(i), url=f"u{i}", title=f"Engineer {i}", company=company)
        s.insert(job, "new")
        if score is not None:
            s.save_classification(job.id, "cli", "haiku", {**RESULT, "score": score, "role_type": role}, "h", "admin")
        for stage, on in timeline:
            s.add_event("admin", job.id, stage, on, None)
        tracker.renumber(s, "admin", job.id)
    s.add_event("ann", "mcf:1", "applied", "2026-10-06", None)  # someone else's: never counted

    a = tracker.analytics(CFG, s, "admin", now=date(2026, 11, 1))
    assert a["total"] == 5
    assert {f["key"]: f["count"] for f in a["funnel"]} == {
        "applied": 5, "responded": 3, "assessment_or_interview": 2, "offer": 1, "accepted": 1}
    assert {(f["source"], f["target"]): f["count"] for f in a["flow"]} == {
        ("applied", "acknowledged"): 1, ("acknowledged", "interview"): 1, ("interview", "offer"): 1,
        ("offer", "accepted@offer"): 1, ("applied", "rejected@applied"): 1, ("applied", "assessment"): 1,
        ("assessment", "waiting@assessment"): 1, ("applied", "waiting@applied"): 1, ("applied", "withdrawn@applied"): 1}
    assert a["per_week"] == [{"week": "2026-10-05", "count": 2}, {"week": "2026-10-12", "count": 2},
                             {"week": "2026-10-19", "count": 1}, {"week": "2026-10-26", "count": 0}]
    bands = {b["key"]: (b["applications"], b["responded"], b["interviewed"]) for b in a["by_band"]}
    assert bands == {"75-100": (2, 2, 1), "50-74": (1, 1, 1), "25-49": (1, 0, 0), "unranked": (1, 0, 0)}
    assert [b["key"] for b in a["by_band"]] == ["75-100", "50-74", "25-49", "unranked"]
    assert {g["key"]: g["applications"] for g in a["by_source"]} == {"careers_gov": 1, "mcf": 1, "ats": 2, "manual": 1}
    assert next(g for g in a["by_role"] if g["key"] == "ai_engineering")["response_rate"] == 1.0
    # GovTech on MCF counts as government: it is an agency seen on Careers@Gov.
    rt = {r["key"]: r for r in a["response_time"]}
    assert (rt["government"]["applications"], rt["government"]["responses"], rt["government"]["median_days"]) == (2, 2, 11)
    assert (rt["private"]["applications"], rt["private"]["responses"], rt["private"]["median_days"]) == (3, 1, 3)


def test_stats_route(env):  # noqa: F811
    cfg, client = env
    assert client.get("/api/applications/stats").json()["total"] == 0
    client.post("/api/label", json={"id": "mcf:0", "label": "applied"})
    stats = client.get("/api/applications/stats").json()
    assert stats["funnel"][0] == {"key": "applied", "count": 1} and stats["by_band"][0]["key"] == "75-100"
    assert json.loads(json.dumps(stats)) == stats


def test_open_until_filled_is_no_closing_date():
    from kiasume.tracker import closing_date
    assert closing_date({"closes": "9999-12-31"}) is None and closing_date({"closes": "2099-12-30"}) is None
    assert closing_date({"closes": "2026-11-30"}).isoformat() == "2026-11-30" and closing_date({}) is None


def test_implausible_dates_are_refused(env):  # noqa: F811
    _, client = env
    day = lambda n: (date.today() + timedelta(days=n)).isoformat()  # noqa: E731
    post = lambda path, **body: client.post(path, json=body)  # noqa: E731
    bad = {day(2): "future", "9999-12-31": "future", "0026-12-20": "check the year"}
    for on, why in bad.items():
        r = post("/api/applied", id="mcf:0", on_date=on)
        assert r.status_code == 400 and why in r.json()["detail"]
    assert client.get("/api/applications").json() == []  # nothing recorded
    ok = post("/api/applications/event", id="mcf:0", stage="applied", on_date=day(1))  # a time zone ahead
    assert ok.status_code == 200
    assert len(client.get("/api/applications/stats").json()["per_week"]) >= 1
    for on in bad:
        assert post("/api/applications/event", id="mcf:0", stage="offer", on_date=on).status_code == 400
        assert post("/api/applications/event/edit", event_id=ok.json()["event_id"], on_date=on).status_code == 400
    assert [e["on_date"] for e in client.get("/api/applications").json()[0]["events"]] == [day(1)]


def test_bad_dates_already_stored_break_nothing(tmp_path):
    s = Store(tmp_path / "jobs.db")
    s.insert(Job(source="mcf", native_id="1", url="u", title="AI Engineer", company="Acme"), "new")
    event = s.add_event("admin", "mcf:1", "applied", "0026-12-20", None)
    now = date(2026, 12, 20)
    weeks = tracker.analytics(CFG, s, "admin", now)["per_week"]
    assert len(weeks) == tracker.MAX_WEEKS and weeks[-1]["week"] == "2026-12-14"
    for on in ("9999-12-31", "2027-03-01", "2026-12-21"):
        s.update_event("admin", event, on_date=on)
        assert tracker.applications(CFG, s, "admin", now)[0]["status"] == "applied"
        weeks = tracker.analytics(CFG, s, "admin", now)["per_week"]
        assert 1 <= len(weeks) <= 2, on
    assert weeks == [{"week": "2026-12-21", "count": 1}]  # a Sunday here, Monday in the browser
