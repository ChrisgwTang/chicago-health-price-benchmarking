"""Stream each file in a batch from the publisher straight into the sink.

Nothing is written to local disk and no file is held in memory: bytes flow from the
HTTP response through a sha256 hasher into a resumable upload. Every file gets one
JSON line in the download log, whatever the outcome.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from .http import PoliteSession
from .manifest import ManifestRow
from .storage import Sink, content_type_for

log = logging.getLogger(__name__)

GZIP_MAGIC = b"\x1f\x8b"
CHUNK = 8 * 1024 * 1024


class DownloadError(Exception):
    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class DownloadRecord:
    run_id: str
    payer: str
    file_key: str
    file_name: str
    object_uri: str
    filename_date: str
    reported_bytes: int | None
    content_length: int | None
    bytes_written: int
    sha256: str
    http_status: int | None
    status: str                 # ok | skipped_exists | size_mismatch | not_gzip | http_error | error
    error: str
    started_at: str
    finished_at: str
    seconds: float
    mb_per_s: float


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def download_one(row: ManifestRow, http: PoliteSession, sink: Sink, run_id: str,
                 progress_every: int = 1024 * 1024 * 1024) -> DownloadRecord:
    path = row.object_path
    started, t0 = _now(), time.monotonic()
    rec = dict(run_id=run_id, payer=row.payer, file_key=row.file_key, file_name=row.file_name,
               object_uri=sink.uri(path), filename_date=row.filename_date,
               reported_bytes=row.reported_bytes, content_length=None, bytes_written=0,
               sha256="", http_status=None, status="error", error="", started_at=started)

    existing = sink.size(path)
    if existing is not None and (row.reported_bytes is None or existing == row.reported_bytes):
        rec.update(status="skipped_exists", bytes_written=existing)
        return _finish(rec, t0)

    hasher = hashlib.sha256()
    written = 0
    try:
        resp = http.get(row.url, stream=True)
        rec["http_status"] = resp.status_code
        cl = resp.headers.get("Content-Length")
        rec["content_length"] = int(cl) if cl and cl.isdigit() else None
        expected = row.reported_bytes if row.reported_bytes is not None else rec["content_length"]
        try:
            with sink.open_write(path, content_type_for(row.file_name)) as out:
                next_report = progress_every
                for chunk in resp.iter_content(chunk_size=CHUNK):
                    if not chunk:
                        continue
                    if written == 0 and row.file_name.endswith(".gz") and not chunk.startswith(GZIP_MAGIC):
                        raise DownloadError("not_gzip", f"first bytes {chunk[:2]!r} are not gzip")
                    hasher.update(chunk)
                    out.write(chunk)
                    written += len(chunk)
                    if written >= next_report:
                        rate = written / 1e6 / max(time.monotonic() - t0, 1e-9)
                        log.info("  %s: %.1f GB (%.0f MB/s)", row.file_name[:60], written / 1e9, rate)
                        next_report += progress_every
                if expected is not None and written != expected:
                    # raising inside `with` discards the partial upload
                    raise DownloadError("size_mismatch", f"got {written} bytes, expected {expected}")
        finally:
            resp.close()
        sink.set_metadata(path, {
            "sha256": hasher.hexdigest(),
            "source_file_key": row.file_key,
            "reported_bytes": "" if row.reported_bytes is None else str(row.reported_bytes),
            "filename_date": row.filename_date,
            "snapshot_date": row.snapshot_date,
            "downloaded_at": _now(),
            "run_id": run_id,
        })
        rec.update(status="ok", bytes_written=written, sha256=hasher.hexdigest())
    except DownloadError as exc:
        rec.update(status=exc.status, error=str(exc), bytes_written=written)
    except Exception as exc:  # noqa: BLE001 - one bad file must not stop the batch
        status = "http_error" if exc.__class__.__name__ in {"HTTPError", "ConnectionError", "Timeout"} else "error"
        rec.update(status=status, error=f"{type(exc).__name__}: {exc}", bytes_written=written)
    return _finish(rec, t0)


def _finish(rec: dict, t0: float) -> DownloadRecord:
    secs = time.monotonic() - t0
    rec.update(finished_at=_now(), seconds=round(secs, 2),
               mb_per_s=round(rec["bytes_written"] / 1e6 / secs, 2) if secs > 0 and rec["status"] == "ok" else 0.0)
    return DownloadRecord(**rec)


def run_batch(rows: list[ManifestRow], http: PoliteSession, sink: Sink, log_path: str,
              log_object: str | None = None, max_hours: float | None = None) -> list[DownloadRecord]:
    """Download rows in order. Appends one JSON line per file to log_path and, if
    log_object is set, re-uploads the whole log to the sink after each file."""
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    deadline = time.monotonic() + max_hours * 3600 if max_hours else None
    records = []
    for i, row in enumerate(rows, 1):
        if deadline and time.monotonic() > deadline:
            log.info("max hours reached; stopping before %s", row.file_name)
            break
        log.info("[%d/%d] %s (%s)", i, len(rows), row.file_name,
                 f"{row.reported_bytes / 1e9:.2f} GB" if row.reported_bytes else "size unknown")
        rec = download_one(row, http, sink, run_id)
        records.append(rec)
        log.info("  -> %s %.2f GB in %.0fs (%.1f MB/s) %s", rec.status, rec.bytes_written / 1e9,
                 rec.seconds, rec.mb_per_s, rec.error)
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(asdict(rec)) + "\n")
        if log_object:
            with open(log_path, "rb") as fh:
                sink.write_bytes(log_object, fh.read(), "application/x-ndjson")
    return records
