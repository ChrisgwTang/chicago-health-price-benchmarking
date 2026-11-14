"""Pick a bounded batch of files from a manifest."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .manifest import ManifestRow

GB = 1_000_000_000


@dataclass
class Selection:
    file_type: str | None = "in-network"
    include: str | None = None          # regex, case-insensitive, on file_name + description
    exclude: str | None = None
    min_bytes: int | None = None
    max_bytes: int | None = None
    max_files: int | None = None
    max_total_bytes: int | None = None
    order: str = "name"                 # "name" or "size"


def select(rows: list[ManifestRow], sel: Selection) -> list[ManifestRow]:
    inc = re.compile(sel.include, re.I) if sel.include else None
    exc = re.compile(sel.exclude, re.I) if sel.exclude else None

    def keep(r: ManifestRow) -> bool:
        text = f"{r.file_name} {r.description}"
        if sel.file_type and r.file_type != sel.file_type:
            return False
        if inc and not inc.search(text):
            return False
        if exc and exc.search(text):
            return False
        size = r.reported_bytes
        if sel.min_bytes is not None and (size is None or size < sel.min_bytes):
            return False
        if sel.max_bytes is not None and (size is None or size > sel.max_bytes):
            return False
        return True

    candidates = [r for r in rows if keep(r)]
    if sel.order == "size":
        candidates.sort(key=lambda r: (r.reported_bytes or 0, r.file_name))
    else:
        candidates.sort(key=lambda r: r.file_name)

    out, total = [], 0
    for r in candidates:
        if sel.max_files is not None and len(out) >= sel.max_files:
            break
        size = r.reported_bytes or 0
        if sel.max_total_bytes is not None and total + size > sel.max_total_bytes:
            continue  # skip files that would blow the byte budget; smaller ones may still fit
        out.append(r)
        total += size
    return out
