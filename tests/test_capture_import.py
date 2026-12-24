import base64
import io
import json
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from kiasume import capture_import as ci
from kiasume.models import Job
from kiasume.store import Store
from tests.test_manual import FakeBackend, _wait
from tests.test_web import env  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parent.parent
BODY = "We build agent platforms for logistics teams. You will design evaluation harnesses. " * 5
MANIFEST = {"format": "kiasume-capture", "version": 1, "exported_at": "2026-12-01T09:30:00Z", "count": 2}


def posting(id="4012345678", **kw):
    return {"id": id, "url": f"https://www.linkedin.com/jobs/view/{id}", "title": "Agent Engineer",
            "company": "Beta Labs", "details": "Singapore · 3 days ago · 45 applicants", "description": BODY,
            "captured_at": "2026-12-01T09:00:00.000Z", **kw}


def make_zip(entries, manifest=MANIFEST):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        if manifest is not None:
            zf.writestr("manifest.json", json.dumps(manifest))
        for name, data in entries:
            zf.writestr(name, data if isinstance(data, (str, bytes)) else json.dumps(data))
    return buf.getvalue()


def export(*postings):
    return make_zip([(f"postings/{p['id']}.json", p) for p in postings])


def test_read_export_checks_every_entry():
    data = make_zip([
        ("postings/4012345678.json", posting()),
        ("postings/4000000001.json", posting("4000000001", title="  <b>Data</b>   Engineer ", company=7)),
        ("postings/4000000002.json", posting("4000000003")),             # id doesn't match the name
        ("postings/4000000004.json", posting("4000000004", title="")),   # no title
        ("postings/4000000005.json", "{not json"),
        ("postings/4000000006.json", "[1, 2]"),
        ("../../etc/passwd", "x"),                                        # zip slip: never opened
        ("/abs/postings/1.json", "x"),
        ("postings/../4000000007.json", posting("4000000007")),
        ("postings/notes.txt", "x"),
    ])
    postings, rejected = ci.read_export(data)
    assert [p["id"] for p in postings] == ["4012345678", "4000000001"]
    assert postings[1]["title"] == "Data Engineer" and postings[1]["company"] == ""
    assert postings[0]["captured_at"] == "2026-12-01T09:00:00+00:00"
    errors = {r["name"]: r["error"] for r in rejected}
    assert errors["postings/4000000002.json"] == "its id doesn't match its file name"
    assert errors["postings/4000000004.json"] == "no title"
    assert errors["postings/4000000005.json"] == "not valid JSON"
    assert errors["postings/4000000006.json"] == "not a posting"
    assert errors["../../etc/passwd"] == errors["postings/../4000000007.json"] == "unexpected file"
    assert len(rejected) == 8


def test_exports_made_before_the_rename_still_import():
    old = make_zip([("postings/1.json", posting("1"))], manifest={**MANIFEST, "format": "jobs-filter-capture"})
    assert [p["id"] for p in ci.read_export(old)[0]] == ["1"]


def test_read_export_refuses_what_isnt_an_export(monkeypatch):
    with pytest.raises(ci.CaptureError, match="isn't a zip"):
        ci.read_export(b"PK\x03\x04 not really a zip")
    with pytest.raises(ci.CaptureError, match="no manifest"):
        ci.read_export(make_zip([("postings/1.json", posting("1"))], manifest=None))
    with pytest.raises(ci.CaptureError, match="isn't a Kiasumé"):
        ci.read_export(make_zip([], manifest={"format": "other", "version": 1}))
    with pytest.raises(ci.CaptureError, match="version 2"):
        ci.read_export(make_zip([], manifest={**MANIFEST, "version": 2}))
    monkeypatch.setattr(ci, "MAX_ZIP_BYTES", 1000)
    with pytest.raises(ci.CaptureError, match="over"):
        ci.read_export(b"x" * 1001)
    monkeypatch.undo()
    with pytest.raises(ci.CaptureError, match="manifest.json is unreadable"):
        ci.read_export(make_zip([("manifest.json", "{oops")], manifest=None))
    monkeypatch.setattr(ci, "MAX_POSTINGS", 2)
    with pytest.raises(ci.CaptureError, match="Too many files"):
        ci.read_export(make_zip([(f"postings/{i}.json", posting(str(i))) for i in range(3)]))


def test_oversized_entries_are_rejected_even_if_the_header_lies(monkeypatch):
    monkeypatch.setattr(ci, "MAX_ENTRY_BYTES", 2000)
    big = posting("2", description="x" * 3000)
    _, rejected = ci.read_export(make_zip([("postings/2.json", big)]))
    assert rejected == [{"name": "postings/2.json", "error": "too large"}]

    # A header claiming a small size can't make it read more than the cap.
    data = bytearray(make_zip([("postings/2.json", big)]))
    i = data.index(b"PK\x01\x02")  # central directory entry for postings/2.json comes after the manifest's
    i = data.index(b"PK\x01\x02", i + 4)
    data[i + 24:i + 28] = (100).to_bytes(4, "little")  # uncompressed size
    _, rejected = ci.read_export(bytes(data))
    assert rejected[0]["error"] in ("too large", "unreadable")


def test_build_job_matches_the_linkedin_source():
    job = ci.build_job(ci._check(posting(), "4012345678"), "ann")
    assert (job.id, job.url) == ("linkedin:4012345678", "https://www.linkedin.com/jobs/view/4012345678")
    assert (job.title, job.company, job.location, job.posted_at) == ("Agent Engineer", "Beta Labs", "Singapore", "2026-11-28")
    assert job.meta["added_by"] == "ann" and job.meta["via"] == "extension export"
    job = ci.build_job(ci._check(posting(details="Reposted 2 weeks ago · Over 100 applicants"), "4012345678"), "ann")
    assert job.location is None and job.posted_at == "2026-11-17"


def test_import_stores_dedupes_revives_and_ranks(tmp_path):
    store = Store(tmp_path / "jobs.db")
    # Already kept from MCF under the same company + title, and a LinkedIn listing hidden by title rules.
    store.insert(Job(source="mcf", native_id="9", url="https://mcf/9", title="Platform Engineer", company="Gamma Pte Ltd",
                     description="x"), "new")
    store.insert(Job(source="linkedin", native_id="4000000002", url="https://www.linkedin.com/jobs/view/4000000002",
                     title="ML Ops Lead", company="Delta"), "filtered")
    data = export(posting(), posting("4000000001", title="Platform Engineer", company="Gamma"),
                  posting("4000000002", title="ML Ops Lead", company="Delta"), posting("4000000003", title="Broken"))
    ranked, items = [], []

    def rank(job_id):
        if job_id == "linkedin:4000000003":
            raise RuntimeError("claude timed out")
        ranked.append(job_id)
        return {"fit": "maybe", "score": 61}

    out = ci.import_export(store, "ann", data, rank, emit=items.append)
    assert out == {"postings": 4, "added": 3, "existing": 1, "failed": 0, "ranked": 2, "rank_failed": 1}
    assert ranked == ["linkedin:4012345678", "linkedin:4000000002"]
    assert items[-1] == {"type": "summary", **out}
    assert [i["id"] for i in items if i["type"] == "added" and i["existing"]] == ["mcf:9"]
    row = store.db.execute("SELECT * FROM jobs WHERE id = 'linkedin:4000000002'").fetchone()
    assert row["status"] == "new" and row["description"] == BODY.strip()
    row = store.db.execute("SELECT * FROM jobs WHERE id = 'linkedin:4012345678'").fetchone()
    assert (row["source"], row["status"], row["location"]) == ("linkedin", "new", "Singapore")

    # Again: everything is already there, nothing is ranked.
    out = ci.import_export(store, "ann", data, rank)
    assert (out["added"], out["existing"], out["ranked"]) == (0, 4, 0)


def test_import_route_saves_then_ranks(env, monkeypatch):  # noqa: F811
    cfg, client = env
    monkeypatch.setattr("kiasume.pipeline.make_backend", lambda cfg, **kw: FakeBackend())
    assert client.post("/api/postings/import", json={"zip_base64": "not base64!"}).status_code == 400
    bad = base64.b64encode(b"hello").decode()
    r = client.post("/api/postings/import", json={"zip_base64": bad})
    assert r.status_code == 400 and "isn't a zip" in r.json()["detail"]

    data = base64.b64encode(export(posting(), posting("4000000001", title="AI Engineer 0", company="Acme"))).decode()
    job = _wait(client.post("/api/postings/import", json={"zip_base64": data}).json()["id"])
    assert job.status == "done", job.error
    assert job.items[-1] == {"type": "summary", "postings": 2, "added": 1, "existing": 1, "failed": 0,
                             "ranked": 1, "rank_failed": 0}
    rows = client.get("/api/postings?source=linkedin").json()
    assert [(r["id"], r["fit"], r["score"]) for r in rows] == [("linkedin:4012345678", "maybe", 61)]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_extension_zip_writer_makes_a_zip_python_reads(tmp_path):
    out = tmp_path / "export.zip"
    script = f"""
        import {{ makeZip, crc32 }} from {json.dumps((ROOT / 'extension' / 'zip.js').as_uri())}
        import {{ writeFileSync }} from 'node:fs'
        if (crc32(new TextEncoder().encode('123456789')) !== 0xcbf43926) throw new Error('crc32')
        const files = [
          {{ name: 'manifest.json', data: JSON.stringify({json.dumps(MANIFEST)}) }},
          {{ name: 'postings/4012345678.json', data: JSON.stringify({json.dumps(posting(title="Ingénieur · IA ✓"))}) }},
          {{ name: 'postings/4000000001.json', data: JSON.stringify({json.dumps(posting("4000000001"))}) }},
        ]
        writeFileSync({json.dumps(str(out))}, makeZip(files, new Date(2026, 11, 1, 9, 30, 14)))
    """
    subprocess.run(["node", "--input-type=module", "-e", script], check=True, timeout=30)
    with zipfile.ZipFile(out) as zf:
        assert zf.testzip() is None
        assert zf.namelist() == ["manifest.json", "postings/4012345678.json", "postings/4000000001.json"]
        assert zf.getinfo("manifest.json").date_time == (2026, 12, 1, 9, 30, 14)
    postings, rejected = ci.read_export(out.read_bytes())
    assert rejected == [] and postings[0]["title"] == "Ingénieur · IA ✓"
