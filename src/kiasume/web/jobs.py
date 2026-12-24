"""Server-side jobs with live progress over Server-Sent Events.

A job is one long function (a fetch, a classify run, a draft) that reports progress through `emit`.
The function runs on a worker thread, so it keeps going if the phone sleeps or the tab
closes. Clients follow GET /api/jobs/{id}/events: every emitted item is an `item` event whose
SSE id is its index, so a reconnecting EventSource (Last-Event-ID) or a reloaded page
(?start=N) resumes without gaps. The stream ends with an `end` event carrying the final status.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

log = logging.getLogger(__name__)

MAX_JOBS = 32
KEEPALIVE_S = 15

router = APIRouter()
_JOBS: OrderedDict[str, Job] = OrderedDict()
_LOCK = threading.Lock()


class Job:
    def __init__(self, kind: str, fn: Callable[[Job], Any], meta: dict[str, Any] | None = None):
        self.id = uuid.uuid4().hex[:12]
        self.kind, self.meta = kind, meta or {}
        self.items: list[dict[str, Any]] = []
        self.done = 0
        self.total = 0
        self.status = "running"  # running | done | error | cancelled
        self.error: str | None = None
        self.result: Any = None
        self.created = time.time()
        self.finished: float | None = None
        self._fn = fn
        self._cancel = threading.Event()

    def emit(self, item: dict[str, Any]) -> None:
        """Record a progress item; `done`/`total` keys update the progress bar."""
        if "total" in item:
            self.total = int(item["total"])
        if "done" in item:
            self.done = int(item["done"])
        self.items.append(item)

    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def cancel(self) -> None:
        self._cancel.set()

    def snapshot(self, include_items: bool = True, start: int = 0) -> dict[str, Any]:
        out = {"id": self.id, "kind": self.kind, "status": self.status, "done": self.done, "total": self.total,
               "error": self.error, "meta": self.meta}
        if include_items:
            out["items"] = self.items[start:]
        return out

    def _run(self) -> None:
        try:
            self.result = self._fn(self)
            self.status = "cancelled" if self.cancelled() else "done"
        except Exception as e:  # reported to the client as the job's error
            log.exception("job %s (%s) failed", self.id, self.kind)
            self.error = str(e) or type(e).__name__
            self.status = "error"
        finally:
            self.finished = time.time()


def start_job(kind: str, fn: Callable[[Job], Any], meta: dict[str, Any] | None = None) -> Job:
    job = Job(kind, fn, meta)
    with _LOCK:
        _JOBS[job.id] = job
        # Only finished jobs make room: a running one must stay findable (or it could be started twice).
        finished = [j.id for j in _JOBS.values() if j.status != "running"]
        for old in finished[:max(0, len(_JOBS) - MAX_JOBS)]:
            del _JOBS[old]
    threading.Thread(target=job._run, name=f"job-{kind}-{job.id}", daemon=True).start()
    return job


def running(kind: str, key: Any = None) -> Job | None:
    """The running job of this kind (and meta key, if given), if any."""
    for job in list(_JOBS.values()):
        if job.kind == kind and job.status == "running" and (key is None or job.meta.get("key") == key):
            return job
    return None


def get_job(job_id: str) -> Job:
    job = _JOBS.get(job_id)
    if job is None:
        raise HTTPException(404, f"job {job_id} not found (the server may have restarted)")
    return job


def _sse(event: str, data: Any, event_id: int | None = None) -> str:
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}event: {event}\ndata: {json.dumps(data)}\n\n"


@router.get("/{job_id}")
def job_status(job_id: str, start: int = 0) -> dict[str, Any]:
    return get_job(job_id).snapshot(start=start)


@router.post("/{job_id}/cancel")
def job_cancel(job_id: str) -> dict[str, Any]:
    job = get_job(job_id)
    job.cancel()
    return job.snapshot(include_items=False)


@router.get("/{job_id}/events")
async def job_events(job_id: str, request: Request, start: int = 0) -> StreamingResponse:
    job = get_job(job_id)
    last = request.headers.get("last-event-id")
    pos = int(last) + 1 if last and last.isdigit() else start

    async def stream():
        nonlocal pos
        yield _sse("start", job.snapshot(include_items=False))
        quiet = 0.0
        while True:
            while pos < len(job.items):
                yield _sse("item", {**job.items[pos], "_done": job.done, "_total": job.total}, pos)
                pos += 1
                quiet = 0.0
            if job.status != "running" and pos >= len(job.items):
                yield _sse("end", job.snapshot(include_items=False))
                return
            if await request.is_disconnected():
                return
            await asyncio.sleep(0.25)
            quiet += 0.25
            if quiet >= KEEPALIVE_S:  # keep proxies (tailscale serve) from closing an idle stream
                yield ": keepalive\n\n"
                quiet = 0.0

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
