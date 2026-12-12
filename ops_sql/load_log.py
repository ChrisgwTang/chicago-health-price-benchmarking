"""Load an ingest download log (JSONL) into source_file + ingestion_job.

Re-runnable: inserts use ON CONFLICT DO NOTHING on natural keys, so loading the same
log twice changes nothing. reconcile() compares the log with what is in the database.
"""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field

REQUIRED = ("run_id", "payer", "file_key", "file_name", "object_uri", "status", "bytes_written")


def read_log(path: str) -> list[dict]:
    """Parse a download log. Raises ValueError naming the line on bad input."""
    records = []
    with open(path, encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{n}: not JSON ({exc})") from exc
            missing = [k for k in REQUIRED if k not in rec]
            if missing:
                raise ValueError(f"{path}:{n}: missing {missing}")
            if rec["status"] == "ok" and len(rec.get("sha256") or "") != 64:
                raise ValueError(f"{path}:{n}: status ok but no sha256")
            records.append(rec)
    return records


@dataclass
class LoadStats:
    lines: int = 0
    files_inserted: int = 0
    jobs_inserted: int = 0
    jobs_already_loaded: int = 0
    jobs_without_file: int = 0


_INSERT_FILE = """
INSERT INTO source_file (payer, file_key, file_name, object_uri, filename_date,
                         reported_bytes, bytes, sha256, first_run_id, landed_at)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (payer, file_key, sha256) DO NOTHING
RETURNING source_file_id
"""
_FIND_FILE_BY_SHA = "SELECT source_file_id FROM source_file WHERE payer = %s AND file_key = %s AND sha256 = %s"
_FIND_LATEST_FILE = """
SELECT source_file_id FROM source_file
WHERE payer = %s AND file_key = %s AND object_uri = %s
ORDER BY landed_at DESC LIMIT 1
"""
_INSERT_JOB = """
INSERT INTO ingestion_job (run_id, stage, payer, file_key, file_name, source_file_id, status,
                           http_status, reported_bytes, content_length, bytes_written, mb_per_s,
                           error, started_at, finished_at, seconds)
VALUES (%s, 'download', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (run_id, stage, payer, file_key) DO NOTHING
RETURNING job_id
"""


def _source_file_id(cur, rec: dict, stats: LoadStats) -> int | None:
    if rec["status"] == "ok":
        cur.execute(_INSERT_FILE, (
            rec["payer"], rec["file_key"], rec["file_name"], rec["object_uri"],
            rec.get("filename_date") or "", rec.get("reported_bytes"), rec["bytes_written"],
            rec["sha256"], rec["run_id"], rec.get("finished_at") or rec.get("started_at"),
        ))
        row = cur.fetchone()
        if row:
            stats.files_inserted += 1
            return row[0]
        cur.execute(_FIND_FILE_BY_SHA, (rec["payer"], rec["file_key"], rec["sha256"]))
        return cur.fetchone()[0]
    if rec["status"] == "skipped_exists":
        # The object was landed by an earlier run; link to it if that run was loaded.
        cur.execute(_FIND_LATEST_FILE, (rec["payer"], rec["file_key"], rec["object_uri"]))
        row = cur.fetchone()
        return row[0] if row else None
    return None  # failed download: nothing landed


def load_records(conn, records: list[dict]) -> LoadStats:
    """Load all records in one transaction. Either the whole log lands or none of it."""
    stats = LoadStats(lines=len(records))
    cur = conn.cursor()
    try:
        for rec in records:
            sf_id = _source_file_id(cur, rec, stats)
            if sf_id is None:
                stats.jobs_without_file += 1
            cur.execute(_INSERT_JOB, (
                rec["run_id"], rec["payer"], rec["file_key"], rec["file_name"], sf_id, rec["status"],
                rec.get("http_status"), rec.get("reported_bytes"), rec.get("content_length"),
                rec["bytes_written"], rec.get("mb_per_s"), rec.get("error") or "",
                rec.get("started_at"), rec.get("finished_at"), rec.get("seconds"),
            ))
            if cur.fetchone():
                stats.jobs_inserted += 1
            else:
                stats.jobs_already_loaded += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return stats


@dataclass
class RunCheck:
    run_id: str
    log_jobs: int
    db_jobs: int
    log_ok_bytes: int
    db_ok_bytes: int

    @property
    def ok(self) -> bool:
        return self.log_jobs == self.db_jobs and self.log_ok_bytes == self.db_ok_bytes


@dataclass
class Reconciliation:
    runs: list[RunCheck] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(r.ok for r in self.runs)


def reconcile(conn, records: list[dict]) -> Reconciliation:
    """Per run_id: job count, and bytes of `ok` downloads in the log vs the bytes recorded
    on the linked source_file rows (an `ok` job with no source_file counts as 0)."""
    log_jobs: dict[str, int] = defaultdict(int)
    log_bytes: dict[str, int] = defaultdict(int)
    for rec in records:
        log_jobs[rec["run_id"]] += 1
        if rec["status"] == "ok":
            log_bytes[rec["run_id"]] += int(rec["bytes_written"])
    cur = conn.cursor()
    out = Reconciliation()
    for run_id in sorted(log_jobs):
        cur.execute("""
            SELECT count(*),
                   coalesce(sum(sf.bytes) FILTER (WHERE j.status = 'ok'), 0)
            FROM ingestion_job j
            LEFT JOIN source_file sf ON sf.source_file_id = j.source_file_id
            WHERE j.run_id = %s AND j.stage = 'download'
        """, (run_id,))
        db_jobs, db_bytes = cur.fetchone()
        out.runs.append(RunCheck(run_id, log_jobs[run_id], int(db_jobs),
                                 log_bytes[run_id], int(db_bytes)))
    conn.rollback()  # read-only; end the implicit transaction
    return out


def set_internal_date(conn, payer: str, file_name: str, last_updated_on: str) -> list[tuple]:
    """Record the file's internal `last_updated_on` (from the parser). Returns
    (source_file_id, filename_date, internal_last_updated_on, date_mismatch) per row updated."""
    cur = conn.cursor()
    try:
        cur.execute("""
            UPDATE source_file SET internal_last_updated_on = %s
            WHERE payer = %s AND file_name = %s
            RETURNING source_file_id, filename_date, internal_last_updated_on, date_mismatch
        """, (last_updated_on, payer, file_name))
        rows = [tuple(r) for r in cur.fetchall()]
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return rows
