"""Turn payer inventories into one manifest row per downloadable file.

UHC publishes a single inventory: {"blobs": [{"name", "downloadUrl", "size"}, ...]}.
BCBSIL publishes an employer index (a list of TOC URLs); each TOC lists signed
in-network file URLs under reporting_structure[].in_network_files[].
"""
from __future__ import annotations

import csv
import re
from dataclasses import asdict, dataclass, fields
from urllib.parse import urlsplit

_DATE_PREFIX = re.compile(r"^(\d{4}-\d{2}(?:-\d{2})?)_")


@dataclass
class ManifestRow:
    payer: str                  # "uhc" or "bcbsil"
    file_type: str              # in-network | allowed-amounts | index | other
    file_name: str              # file name without query string
    url: str                    # full download URL (BCBSIL URLs are signed and expire)
    file_key: str               # stable identity: host + path, no query string
    filename_date: str          # date prefix parsed from the file name, "" if none
    reported_bytes: int | None  # size reported by the publisher (None if unknown)
    description: str            # publisher description (BCBSIL) or ""
    source: str                 # inventory or TOC this row came from
    ref_count: int              # how many inventory/TOC entries point to this file
    snapshot_date: str          # date we captured the inventory (YYYY-MM-DD)

    @property
    def release(self) -> str:
        return self.filename_date or self.snapshot_date

    @property
    def object_path(self) -> str:
        return f"raw/{self.payer}/{self.release}/{self.file_name}"


FIELDNAMES = [f.name for f in fields(ManifestRow)]


def file_key(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.netloc}{parts.path}"


def file_name_from_url(url: str) -> str:
    return urlsplit(url).path.rsplit("/", 1)[-1]


def classify(name: str) -> str:
    low = name.lower()
    if "in-network" in low:
        return "in-network"
    if "allowed-amounts" in low:
        return "allowed-amounts"
    if low.endswith("index.json"):
        return "index"
    return "other"


def parse_filename_date(name: str) -> str:
    m = _DATE_PREFIX.match(name)
    return m.group(1) if m else ""


def uhc_rows(inventory: dict, snapshot_date: str, source: str = "uhc_blobs") -> list[ManifestRow]:
    rows = []
    for blob in inventory["blobs"]:
        name, url = blob["name"], blob["downloadUrl"]
        rows.append(ManifestRow(
            payer="uhc",
            file_type=classify(name),
            file_name=name,
            url=url,
            file_key=file_key(url),
            filename_date=parse_filename_date(name),
            reported_bytes=int(blob["size"]) if blob.get("size") is not None else None,
            description="",
            source=source,
            ref_count=1,
            snapshot_date=snapshot_date,
        ))
    return dedupe(rows)


def bcbsil_toc_entries(index: list[dict], states: set[str] | None = None) -> list[dict]:
    """Employer TOC entries from the BCBSIL index, optionally filtered by state."""
    out = [e for e in index if states is None or e.get("state") in states]
    return sorted(out, key=lambda e: e["url"])


def bcbsil_rows_from_toc(toc: dict, toc_url: str, snapshot_date: str) -> list[ManifestRow]:
    rows = []
    for structure in toc.get("reporting_structure", []):
        for f in structure.get("in_network_files", []):
            url = f["location"]
            name = file_name_from_url(url)
            rows.append(ManifestRow(
                payer="bcbsil",
                file_type=classify(name),
                file_name=name,
                url=url,
                file_key=file_key(url),
                filename_date=parse_filename_date(name),
                reported_bytes=None,
                description=f.get("description", ""),
                source=file_key(toc_url),
                ref_count=1,
                snapshot_date=snapshot_date,
            ))
    return rows


def dedupe(rows: list[ManifestRow]) -> list[ManifestRow]:
    """One row per file_key; ref_count records how many entries pointed at it."""
    seen: dict[str, ManifestRow] = {}
    for row in rows:
        if row.file_key in seen:
            seen[row.file_key].ref_count += row.ref_count
        else:
            seen[row.file_key] = row
    return list(seen.values())


def write_csv(rows: list[ManifestRow], path: str) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDNAMES)
        writer.writeheader()
        for row in rows:
            d = asdict(row)
            d["reported_bytes"] = "" if row.reported_bytes is None else row.reported_bytes
            writer.writerow(d)


def read_csv(path: str) -> list[ManifestRow]:
    rows = []
    with open(path, newline="", encoding="utf-8") as fh:
        for d in csv.DictReader(fh):
            d["reported_bytes"] = int(d["reported_bytes"]) if d["reported_bytes"] else None
            d["ref_count"] = int(d["ref_count"])
            rows.append(ManifestRow(**d))
    return rows
