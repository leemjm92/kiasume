from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .models import Job, dedupe_key

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id            TEXT PRIMARY KEY,          -- source:native_id
    source        TEXT NOT NULL,
    native_id     TEXT NOT NULL,
    url           TEXT NOT NULL,
    title         TEXT NOT NULL,
    company       TEXT,
    location      TEXT,
    posted_at     TEXT,
    description   TEXT,
    salary_min    REAL,
    salary_max    REAL,
    salary_period TEXT,
    meta          TEXT NOT NULL DEFAULT '{}',
    dedupe_key    TEXT NOT NULL,
    status        TEXT NOT NULL,             -- pending_detail | new | filtered | duplicate | classified
    status_reason TEXT,
    duplicate_of  TEXT,
    user_label    TEXT,                      -- applied | interested | considering | not_interested | irrelevant
    user_note     TEXT,
    first_seen    TEXT NOT NULL,
    last_seen     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS jobs_dedupe ON jobs(dedupe_key);

CREATE TABLE IF NOT EXISTS classifications (
    job_id        TEXT PRIMARY KEY REFERENCES jobs(id),
    backend       TEXT NOT NULL,
    model         TEXT NOT NULL,
    fit           TEXT NOT NULL,
    score         INTEGER NOT NULL,
    payload       TEXT NOT NULL,
    profile_hash  TEXT NOT NULL,
    classified_at TEXT NOT NULL
);

-- Hosts we must leave alone until a given time (e.g. LinkedIn after a 429/999).
CREATE TABLE IF NOT EXISTS host_cooldowns (
    host   TEXT PRIMARY KEY,
    until  TEXT NOT NULL,
    reason TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kv_state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_runs (
    source   TEXT PRIMARY KEY,
    last_run TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path, check_same_thread: bool = True):
        path.parent.mkdir(parents=True, exist_ok=True)
        # timeout: the LinkedIn session, classify and the UI can overlap. The web UI opens one
        # connection per request, which FastAPI may hand between worker threads.
        self.db = sqlite3.connect(path, timeout=30, check_same_thread=check_same_thread)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self._add_column("jobs", "user_label_at", "TEXT")

    def _add_column(self, table: str, column: str, decl: str) -> None:
        """Additive migrations: older databases simply gain the column."""
        cols = {r["name"] for r in self.db.execute(f"PRAGMA table_info({table})")}
        if column not in cols:
            self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
            self.db.commit()

    def close(self) -> None:
        self.db.close()

    # -- jobs -------------------------------------------------------------

    def exists(self, job_id: str) -> bool:
        return self.db.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone() is not None

    def touch(self, job_id: str) -> None:
        self.db.execute("UPDATE jobs SET last_seen = ? WHERE id = ?", (now_iso(), job_id))
        self.db.commit()

    def find_duplicate(self, job: Job) -> str | None:
        """An earlier job from a *different* source with the same company+title."""
        row = self.db.execute(
            "SELECT id FROM jobs WHERE dedupe_key = ? AND source != ? AND status != 'filtered' "
            "ORDER BY first_seen LIMIT 1",
            (dedupe_key(job), job.source),
        ).fetchone()
        return row["id"] if row else None

    def insert(self, job: Job, status: str, reason: str | None = None, duplicate_of: str | None = None) -> None:
        ts = now_iso()
        self.db.execute(
            """INSERT INTO jobs (id, source, native_id, url, title, company, location, posted_at,
                   description, salary_min, salary_max, salary_period, meta, dedupe_key,
                   status, status_reason, duplicate_of, first_seen, last_seen)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET last_seen = excluded.last_seen""",
            (
                job.id, job.source, job.native_id, job.url, job.title, job.company, job.location,
                job.posted_at, job.description, job.salary_min, job.salary_max, job.salary_period,
                json.dumps(job.meta, ensure_ascii=False), dedupe_key(job),
                status, reason, duplicate_of, ts, ts,
            ),
        )
        self.db.commit()

    def get(self, job_id: str) -> sqlite3.Row | None:
        return self.db.execute(
            "SELECT j.*, c.fit, c.score, c.payload FROM jobs j "
            "LEFT JOIN classifications c ON c.job_id = j.id WHERE j.id = ?",
            (job_id,),
        ).fetchone()

    def pending(self, limit: int | None = None) -> list[sqlite3.Row]:
        # Round-robin across sources so a --limit sample isn't all from one source.
        sql = (
            "SELECT * FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY source ORDER BY first_seen, id) AS rn "
            "FROM jobs WHERE status = 'new') ORDER BY rn, source"
        )
        if limit:
            sql += f" LIMIT {int(limit)}"
        return list(self.db.execute(sql))

    def set_label(self, job_id: str, label: str | None, note: str | None) -> bool:
        cur = self.db.execute(
            "UPDATE jobs SET user_label = ?, user_note = ?, user_label_at = ? WHERE id = ?",
            (label, note, now_iso() if label else None, job_id),
        )
        self.db.commit()
        return cur.rowcount > 0

    def labelled_examples(self, limit: int = 8) -> list[sqlite3.Row]:
        return list(
            self.db.execute(
                "SELECT title, company, user_label, user_note FROM jobs "
                "WHERE user_label IS NOT NULL ORDER BY last_seen DESC LIMIT ?",
                (limit,),
            )
        )

    # -- classifications --------------------------------------------------

    def save_classification(
        self, job_id: str, backend: str, model: str, result: dict[str, Any], profile_hash: str
    ) -> None:
        self.db.execute(
            """INSERT OR REPLACE INTO classifications
               (job_id, backend, model, fit, score, payload, profile_hash, classified_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (job_id, backend, model, result["fit"], int(result["score"]),
             json.dumps(result, ensure_ascii=False), profile_hash, now_iso()),
        )
        self.db.execute("UPDATE jobs SET status = 'classified' WHERE id = ?", (job_id,))
        self.db.commit()

    def ranked(self, days: int, fits: tuple[str, ...]) -> list[sqlite3.Row]:
        since = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")
        marks = ",".join("?" * len(fits))
        return list(
            self.db.execute(
                f"""SELECT j.*, c.fit, c.score, c.payload, c.model FROM jobs j
                    JOIN classifications c ON c.job_id = j.id
                    WHERE c.classified_at >= ? AND c.fit IN ({marks})
                    ORDER BY c.score DESC, j.first_seen DESC""",
                (since, *fits),
            )
        )

    # -- rate-limit memory -------------------------------------------------

    def active_cooldowns(self) -> dict[str, tuple[str, str]]:
        rows = self.db.execute("SELECT host, until, reason FROM host_cooldowns WHERE until > ?", (now_iso(),))
        return {r["host"]: (r["until"], r["reason"]) for r in rows}

    def set_cooldown(self, host: str, hours: float, reason: str) -> str:
        until = (datetime.now(UTC) + timedelta(hours=hours)).isoformat(timespec="seconds")
        self.db.execute("INSERT OR REPLACE INTO host_cooldowns (host, until, reason) VALUES (?,?,?)",
                        (host, until, reason))
        self.db.commit()
        return until

    def last_run(self, source: str) -> datetime | None:
        row = self.db.execute("SELECT last_run FROM source_runs WHERE source = ?", (source,)).fetchone()
        return datetime.fromisoformat(row["last_run"]) if row else None

    def mark_run(self, source: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO source_runs (source, last_run) VALUES (?,?)", (source, now_iso()))
        self.db.commit()

    def get_state(self, key: str) -> Any:
        row = self.db.execute("SELECT value FROM kv_state WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else None

    def set_state(self, key: str, value: Any) -> None:
        self.db.execute("INSERT OR REPLACE INTO kv_state (key, value) VALUES (?,?)", (key, json.dumps(value)))
        self.db.commit()

    def update_detail(self, job: Job, status: str, reason: str | None = None, duplicate_of: str | None = None) -> None:
        """Fill in a pending_detail row once its detail page has been fetched."""
        self.db.execute(
            """UPDATE jobs SET description = ?, posted_at = ?, meta = ?, dedupe_key = ?, status = ?,
                   status_reason = ?, duplicate_of = ?, last_seen = ? WHERE id = ?""",
            (job.description, job.posted_at, json.dumps(job.meta, ensure_ascii=False), dedupe_key(job),
             status, reason, duplicate_of, now_iso(), job.id),
        )
        self.db.commit()

    # -- refilter -----------------------------------------------------------

    def rows_with_status(self, status: str, source: str | None = None) -> list[sqlite3.Row]:
        if source:
            return list(self.db.execute("SELECT * FROM jobs WHERE status = ? AND source = ? ORDER BY first_seen",
                                        (status, source)))
        return list(self.db.execute("SELECT * FROM jobs WHERE status = ?", (status,)))

    def set_filtered(self, job_id: str, reason: str) -> None:
        self.db.execute("UPDATE jobs SET status = 'filtered', status_reason = ? WHERE id = ?", (reason, job_id))
        self.db.commit()

    def delete(self, job_ids: list[str]) -> None:
        self.db.executemany("DELETE FROM jobs WHERE id = ?", [(i,) for i in job_ids])
        self.db.commit()

    # -- web UI -------------------------------------------------------------

    SOURCE_FAMILIES = {"ats": ("greenhouse", "lever", "ashby")}

    def list_postings(self, fits: list[str] | None = None, sources: list[str] | None = None,
                      remote: list[str] | None = None, unmarked: bool = False, labels: list[str] | None = None,
                      query: str | None = None, limit: int = 2000) -> list[sqlite3.Row]:
        where, args = [], []
        if fits:
            where.append(f"c.fit IN ({','.join('?' * len(fits))})")
            args += fits
        if sources:
            expanded = [x for s in sources for x in self.SOURCE_FAMILIES.get(s, (s,))]
            where.append(f"j.source IN ({','.join('?' * len(expanded))})")
            args += expanded
        if remote:
            # Verdicts made before remote_eligibility existed count as not remote.
            where.append(f"COALESCE(json_extract(c.payload, '$.remote_eligibility'), 'not_remote') "
                         f"IN ({','.join('?' * len(remote))})")
            args += remote
        if unmarked:
            where.append("j.user_label IS NULL")
        if labels:
            where.append(f"j.user_label IN ({','.join('?' * len(labels))})")
            args += labels
        if query:
            where.append("(j.title LIKE ? OR j.company LIKE ?)")
            args += [f"%{query}%", f"%{query}%"]
        sql = ("SELECT j.id, j.source, j.url, j.title, j.company, j.location, j.posted_at, j.salary_min, "
               "j.salary_max, j.salary_period, j.user_label, j.user_note, j.user_label_at, j.first_seen, "
               "c.fit, c.score, c.payload, c.model, c.classified_at "
               "FROM jobs j JOIN classifications c ON c.job_id = j.id")
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY c.score DESC, j.first_seen DESC LIMIT ?"
        return list(self.db.execute(sql, (*args, limit)))

    def facets(self) -> dict[str, dict[str, int]]:
        def group(sql: str) -> dict[str, int]:
            return {str(r[0]): r[1] for r in self.db.execute(sql)}
        return {
            "fit": group("SELECT fit, COUNT(*) FROM classifications GROUP BY fit"),
            "source": group("SELECT source, COUNT(*) FROM jobs j JOIN classifications c ON c.job_id = j.id "
                            "GROUP BY source"),
            "label": group("SELECT COALESCE(user_label, 'unmarked'), COUNT(*) FROM jobs j "
                           "JOIN classifications c ON c.job_id = j.id GROUP BY 1"),
        }

    def source_runs(self) -> dict[str, str]:
        return {r["source"]: r["last_run"] for r in self.db.execute("SELECT source, last_run FROM source_runs")}

    def counts(self) -> dict[str, int]:
        return {r["status"]: r["n"] for r in self.db.execute("SELECT status, COUNT(*) n FROM jobs GROUP BY status")}

    def alt_urls(self, job_id: str) -> list[str]:
        return [r["url"] for r in self.db.execute("SELECT url FROM jobs WHERE duplicate_of = ?", (job_id,))]
