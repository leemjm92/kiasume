"""Import the browser extension's export: a zip of LinkedIn postings captured as the user browsed.

The extension (extension/) reads each job the user opens on linkedin.com/jobs and keeps it in the
browser; "Export zip" writes

    manifest.json           {"format": "kiasume-capture", "version": 1, "exported_at", "count"}
    postings/<id>.json      {"id", "url", "title", "company", "details", "description", "captured_at"}

The fields are already structured, so there is no Claude parse: each posting is stored as source
"linkedin" (native id = the LinkedIn job id, the same row the LinkedIn source would make), unless it
is already stored (same id, same URL, or same company + title from any source). One seen in a
listing but hidden (filtered by the title rules, or never fetched) becomes a kept posting with the
captured text, as with Add posting. Each newly kept posting is then ranked for the importing user;
a failure ranking one doesn't stop the rest (Rank picks it up later).

The zip is untrusted: its size, entry count and entry sizes are capped, names must be exactly the
ones above (nothing is ever written to disk), and every field is checked and trimmed. Posting text
is third-party data that only ever reaches Claude inside the ranking prompt's tags.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from .manual import _HIDDEN
from .models import Job
from .store import Store
from .textutil import clean_inline, strip_invisible

FORMAT = "kiasume-capture"
_FORMATS = (FORMAT, "jobs-filter-capture")  # the second: exports made before the rename
VERSION = 1
MAX_ZIP_BYTES = 25 * 1024 * 1024
MAX_POSTINGS = 2000
MAX_ENTRY_BYTES = 256 * 1024  # one posting's JSON (the extension caps the text at 30,000 characters)
MAX_DESCRIPTION = 30_000
MAX_INLINE = 500

_POSTING_NAME = re.compile(r"^postings/(\d{1,20})\.json$")
_RELATIVE = re.compile(r"\b(\d+|an?)\s+(minute|hour|day|week|month)s?\s+ago\b", re.I)
_UNIT_DAYS = {"minute": 0, "hour": 0, "day": 1, "week": 7, "month": 30}


class CaptureError(Exception):
    """The upload as a whole can't be read (shown to the user as is)."""


def read_export(data: bytes) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """The postings in an export zip, checked, and the entries that were rejected ({"name", "error"})."""
    if len(data) > MAX_ZIP_BYTES:
        raise CaptureError(f"That file is over {MAX_ZIP_BYTES // (1024 * 1024)} MB.")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        infos = zf.infolist()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, OSError) as e:
        raise CaptureError("That isn't a zip file from the Kiasumé extension.") from e
    if len(infos) > MAX_POSTINGS + 1:
        raise CaptureError(f"Too many files in that zip (at most {MAX_POSTINGS} postings at a time).")
    names = {i.filename for i in infos}
    if "manifest.json" not in names:
        raise CaptureError("That zip has no manifest.json: export it again from the Kiasumé extension.")
    try:
        manifest = _json(zf, zf.getinfo("manifest.json"))
    except CaptureError as e:
        raise CaptureError(f"That zip's manifest.json is unreadable ({e}).") from e
    if not isinstance(manifest, dict) or manifest.get("format") not in _FORMATS:
        raise CaptureError("That zip isn't a Kiasumé extension export.")
    if manifest.get("version") != VERSION:
        raise CaptureError(f"Export format version {manifest.get('version')!r} isn't supported: update Kiasumé.")

    postings: list[dict[str, Any]] = []
    rejected: list[dict[str, str]] = []
    seen: set[str] = set()
    for info in infos:
        name = info.filename
        if name in ("manifest.json", "postings/") or info.is_dir():
            continue
        m = _POSTING_NAME.match(name)
        if m is None:  # anything else (incl. "../x", absolute paths) is never opened
            rejected.append({"name": _shown(name), "error": "unexpected file"})
            continue
        if m.group(1) in seen:
            rejected.append({"name": name, "error": "listed twice"})
            continue
        seen.add(m.group(1))
        try:
            postings.append(_check(_json(zf, info), m.group(1)))
        except CaptureError as e:
            rejected.append({"name": name, "error": str(e)})
    return postings, rejected


def _shown(name: str) -> str:
    return clean_inline(name)[:120] or "(unnamed)"


def _json(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> Any:
    if info.file_size > MAX_ENTRY_BYTES or info.flag_bits & 0x1:
        raise CaptureError("too large" if info.file_size > MAX_ENTRY_BYTES else "encrypted")
    try:
        with zf.open(info) as f:
            raw = f.read(MAX_ENTRY_BYTES + 1)  # the header's size may lie
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, ValueError, OSError, EOFError) as e:
        raise CaptureError("unreadable") from e
    if len(raw) > MAX_ENTRY_BYTES:
        raise CaptureError("too large")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise CaptureError("not valid JSON") from e


def _text(value: Any, limit: int) -> str:
    return strip_invisible(value).strip()[:limit] if isinstance(value, str) else ""


def _check(obj: Any, file_id: str) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise CaptureError("not a posting")
    if str(obj.get("id", "")) != file_id:
        raise CaptureError("its id doesn't match its file name")
    title = clean_inline(_text(obj.get("title"), MAX_INLINE))
    description = _text(obj.get("description"), MAX_DESCRIPTION)
    if not title:
        raise CaptureError("no title")
    if not description:
        raise CaptureError("no description")
    return {
        "id": file_id,
        "title": title,
        "company": clean_inline(_text(obj.get("company"), MAX_INLINE)),
        "details": clean_inline(_text(obj.get("details"), MAX_INLINE)),
        "description": description,
        "captured_at": _when(obj.get("captured_at")),
    }


def _when(value: Any) -> str | None:
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).astimezone(UTC).isoformat(timespec="seconds")


def _posted(details: str, captured_at: str | None) -> str | None:
    """LinkedIn shows "3 days ago" (or "Reposted 2 weeks ago"): a date, counted from the capture."""
    m = _RELATIVE.search(details)
    if m is None:
        return None
    n = 1 if m.group(1).lower() in ("a", "an") else int(m.group(1))
    base = datetime.fromisoformat(captured_at).date() if captured_at else date.today()
    return (base - timedelta(days=n * _UNIT_DAYS[m.group(2).lower()])).isoformat()


def build_job(p: dict[str, Any], user: str) -> Job:
    location = p["details"].split(" · ")[0].strip() if p["details"] else ""
    return Job(
        source="linkedin",
        native_id=p["id"],
        url=f"https://www.linkedin.com/jobs/view/{p['id']}",
        title=p["title"],
        company=p["company"] or None,
        location=location if location and not _RELATIVE.search(location) else None,
        posted_at=_posted(p["details"], p["captured_at"]),
        description=p["description"],
        meta={"added_by": user, "added_at": datetime.now(UTC).isoformat(timespec="seconds"), "via": "extension export",
              "captured_at": p["captured_at"], "details": p["details"] or None},
    )


def store_posting(store: Store, job: Job) -> tuple[str, bool]:
    """Store one captured posting, or find it already stored. Returns (id, newly kept)."""
    row = store.find_existing(job)
    if row is None:
        store.insert(job, "new")
        return job.id, True
    if row["status"] not in _HIDDEN:
        return row["id"], False
    # Seen in a listing but hidden (title rules, or its detail never fetched): you opened it, so it is kept.
    old = Job(source=row["source"], native_id=row["native_id"], url=row["url"], title=row["title"],
              company=row["company"], posted_at=row["posted_at"] or job.posted_at,
              description=row["description"] or job.description,
              meta={**json.loads(row["meta"] or "{}"), **{k: v for k, v in job.meta.items() if v}})
    store.update_detail(old, "new")
    return row["id"], True


def import_export(store: Store, user: str, data: bytes, rank: Callable[[str], dict[str, Any]] | None,
                  emit: Callable[[dict[str, Any]], None] = lambda e: None,
                  should_stop: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """Store every posting in the export, then rank the new ones with `rank(job_id)` (None: don't rank).
    Emits start, added {id, title, existing} / failed {name, error}, ranking, ranked / rank_failed, and
    last summary {postings, added, existing, failed, ranked, rank_failed}, which it also returns."""
    postings, rejected = read_export(data)
    total = len(postings) + len(rejected)
    steps = total + (len(postings) if rank else 0)
    done = 0
    out = {"postings": total, "added": 0, "existing": 0, "failed": len(rejected), "ranked": 0, "rank_failed": 0}
    emit({"type": "start", "done": 0, "total": steps})
    for r in rejected:
        done += 1
        emit({"type": "failed", "done": done, **r})
    new: list[str] = []
    for p in postings:
        done += 1
        try:
            job_id, added = store_posting(store, build_job(p, user))
        except Exception as e:  # noqa: BLE001  one bad row must not stop the rest
            out["failed"] += 1
            emit({"type": "failed", "done": done, "name": f"postings/{p['id']}.json", "error": str(e)[:300]})
            continue
        out["added" if added else "existing"] += 1
        if added:
            new.append(job_id)
        emit({"type": "added", "done": done, "id": job_id, "title": p["title"], "existing": not added})
    if rank is not None:
        _rank_all(new, rank, out, done, emit, should_stop)
    emit({"type": "summary", **out})
    return out


def _rank_all(new: list[str], rank: Callable[[str], dict[str, Any]], out: dict[str, Any], done: int,
              emit: Callable[[dict[str, Any]], None], should_stop: Callable[[], bool]) -> None:
    steps = done + len(new)
    for job_id in new:
        if should_stop():
            break
        emit({"type": "ranking", "id": job_id, "total": steps})
        done += 1
        try:
            result = rank(job_id)
        except Exception as e:  # noqa: BLE001  saved either way; Rank picks it up later
            out["rank_failed"] += 1
            emit({"type": "rank_failed", "done": done, "id": job_id, "error": str(e)[:300]})
            continue
        out["ranked"] += 1
        emit({"type": "ranked", "done": done, "id": job_id, "fit": result.get("fit"), "score": result.get("score")})
