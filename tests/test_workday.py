import json
from datetime import date
from pathlib import Path

import httpx

from jobs_filter import pipeline
from jobs_filter.config import load_config
from jobs_filter.http import HostPolicy, PoliteClient
from jobs_filter.models import Job, dedupe_key
from jobs_filter.sources import careers_gov, workday
from jobs_filter.store import Store

FIXTURES = Path(__file__).parent / "fixtures" / "workday"


def fixture(name: str):
    return json.loads((FIXTURES / f"{name}.json").read_text())


def test_parse_search_page():
    jobs = workday.parse_search(fixture("search_page0"), today=date(2026, 10, 31))
    assert [j.native_id for j in jobs] == [
        "Senior-Data-Data-Scientist--Contract-_JR-10000050248",
        "AI-Engineer-2--Data-and-Analytics-Department-_JR-10000049995",
        "XMLNAME--LTA-RAOM--MGR---SNR---EXEC-ENGINEER--DATA-ANALYTICS---APPLICATIONS-_JR-10000055582",
    ]
    mas = jobs[0]
    assert mas.id == "workday:Senior-Data-Data-Scientist--Contract-_JR-10000050248"
    assert mas.url == fixture("detail_mas")["jobPostingInfo"]["externalUrl"]
    assert mas.company is None and mas.location == "Singapore"
    assert mas.posted_at == "2026-10-31"  # "Posted Today"
    assert jobs[1].posted_at == "2026-10-13"  # "Posted 18 Days Ago"
    assert mas.meta == {"path": "/job/MAS-MAS-Building/Senior-Data-Data-Scientist--Contract-_JR-10000050248",
                        "job_req_id": "JR-10000050248", "office": "MAS: MAS Building"}
    assert workday._posted_on("Posted 30+ Days Ago", date(2026, 10, 31)) is None


def test_apply_detail():
    job = workday.parse_search(fixture("search_page0"))[0]
    job = workday.apply_detail(job, fixture("detail_mas"))
    assert job.company == "Monetary Authority of Singapore"
    assert job.title == "Senior Data/Data Scientist (Contract)"
    assert job.posted_at == "2026-10-31"  # startDate
    assert "Data Analytics & Engineering Division" in job.description and "<p>" not in job.description
    assert job.meta["agency_code"] == "MAS" and job.meta["job_req_id"] == "JR-10000050248"
    assert job.meta["office"] == "MAS: MAS Building" and job.meta["end_date"] == "2026-11-16"

    lta = workday.apply_detail(workday.parse_search(fixture("search_page0"))[2], fixture("detail_lta"))
    assert lta.company == "Land Transport Authority" and lta.meta["office"] == "LTA HSO B11 01"

    gone = {**fixture("detail_mas"), "jobPostingInfo": {**fixture("detail_mas")["jobPostingInfo"], "posted": False}}
    assert workday.apply_detail(workday.parse_search(fixture("search_page0"))[0], gone) is None


def test_same_id_as_the_manually_added_row():
    # data/jobs.db already has workday:M-SM--Artificial-Intelligence_JR-10000038384 (added by hand).
    page = {"jobPostings": [{"title": "Senior Manager, Artificial Intelligence", "postedOn": "Posted 30+ Days Ago",
                             "externalPath": "/job/Singapore/M-SM--Artificial-Intelligence_JR-10000038384",
                             "bulletFields": ["JR-10000038384"]}]}
    job = workday.apply_detail(workday.parse_search(page)[0], fixture("detail_imda"))
    assert job.id == "workday:M-SM--Artificial-Intelligence_JR-10000038384"
    assert job.native_id == fixture("detail_imda")["jobPostingInfo"]["jobPostingId"]
    assert job.url == "https://sggovterp.wd102.myworkdayjobs.com/PublicServiceCareers/job/Singapore/M-SM--Artificial-Intelligence_JR-10000038384"
    assert job.posted_at == "2025-05-05" and job.company == "Info-communications Media Development Authority"


def test_agency_names():
    names = {v["descriptor"]: workday.agency_name(v["descriptor"])
             for f in fixture("agencies")["facets"] for v in f["values"]}
    assert len(names) > 30
    # Every agency on the site carries a code prefix, and it is always stripped.
    for raw, (name, code) in names.items():
        assert code and raw.startswith(code + " ")
        assert name == workday.AGENCY_NAMES.get(code, raw[len(code) + 1:])
    assert names["MAS Monetary Authority of Singapore"] == ("Monetary Authority of Singapore", "MAS")
    assert names["JTC JTC Corporation"] == ("JTC Corporation", "JTC")
    assert names["SDC-SLM Sentosa Leisure Management Pte. Ltd."] == ("Sentosa Leisure Management Pte. Ltd.", "SDC-SLM")
    # Spelled differently on Careers@Gov:
    assert names["HDB Housing & Development Board"][0] == "Housing and Development Board"
    assert names["PUB Public Utilities Board - SGP"][0] == "PUB, The National Water Agency"
    assert names["WSG Workforce Singapore Agency"][0] == "Skills and Workforce Development Agency"
    assert workday.agency_name("Singapore Polytechnic") == ("Singapore Polytechnic", None)
    assert workday.agency_name("") == (None, None)


def _careers_gov_twin() -> Job:
    # As Careers@Gov lists the same MAS posting.
    return careers_gov.listing_to_job({"id": "17509211/005056a3-d347-1fe1-b29a-baba00d8c2c3",
                                       "name": "Senior Data/Data Scientist (Contract)",
                                       "agency": "Monetary Authority of Singapore", "jobSource": "hrp"})


def test_dedupe_key_matches_careers_gov_twin():
    wd = workday.apply_detail(workday.parse_search(fixture("search_page0"))[0], fixture("detail_mas"))
    assert dedupe_key(wd) == dedupe_key(_careers_gov_twin()) == "monetary authority of|senior data data scientist"


def _fake_client(calls: list[httpx.Request]) -> PoliteClient:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        path = request.url.path
        if path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /PublicServiceCareers/\nDisallow: /refreshFacet/\n")
        if path.endswith("/PublicServiceCareers/jobs"):
            body = json.loads(request.content)
            if body["searchText"] == "data scientist":
                page = fixture("search_page0") if body["offset"] == 0 else fixture("search_page1")
                return httpx.Response(200, json=page)
            return httpx.Response(200, json={"total": 1, "jobPostings": fixture("search_page0")["jobPostings"][:1]})
        if "Senior-Data-Data-Scientist" in path:
            return httpx.Response(200, json=fixture("detail_mas"))
        if "EXEC-ENGINEER" in path:
            return httpx.Response(200, json=fixture("detail_lta"))
        return httpx.Response(404)
    return PoliteClient(user_agent="test", default_policy=HostPolicy(min_interval_s=0, jitter_s=0),
                        transport=httpx.MockTransport(handler), sleep=lambda s: None)


def test_list_jobs_pages_and_dedupes_across_terms():
    calls: list[httpx.Request] = []
    src = workday.WorkdayPublicService(_fake_client(calls), {"queries": ["data scientist", "AI engineer"],
                                                             "max_pages": 3})
    jobs = list(src.list_jobs())
    searches = [json.loads(r.content) for r in calls if r.method == "POST"]
    # The fixture's first page is short (3 of total 29), so no second page is asked for.
    assert [(s["searchText"], s["offset"], s["limit"]) for s in searches] == [("data scientist", 0, 20),
                                                                              ("AI engineer", 0, 20)]
    assert len(jobs) == 3  # the AI engineer hit is the MAS posting again


def test_collect_marks_careers_gov_twin_as_duplicate(tmp_path, monkeypatch):
    store = Store(tmp_path / "db.sqlite")
    store.insert(_careers_gov_twin(), "new")
    cfg = load_config()
    cfg["run"] = {**cfg["run"], "db_path": str(tmp_path / "db.sqlite")}
    cfg["sources"] = {"workday": {**cfg["sources"]["workday"], "queries": ["data scientist"]}}
    calls: list[httpx.Request] = []
    monkeypatch.setattr(pipeline, "build_client", lambda cfg: _fake_client(calls))
    rep = pipeline._collect(cfg, store, ["workday"], lambda e: None, lambda: False)["workday"]
    assert rep.listed == 3 and rep.errors == []
    # MAS duplicates Careers@Gov; LTA is new; EMA's AI Engineer detail 404s in this fake (closed).
    assert (rep.duplicates, rep.added, rep.closed) == (1, 1, 1)
    row = store.db.execute("SELECT * FROM jobs WHERE id = ?",
                           ("workday:Senior-Data-Data-Scientist--Contract-_JR-10000050248",)).fetchone()
    assert row["status"] == "duplicate" and row["duplicate_of"] == _careers_gov_twin().id
    assert row["company"] == "Monetary Authority of Singapore" and row["posted_at"] == "2026-10-31"
