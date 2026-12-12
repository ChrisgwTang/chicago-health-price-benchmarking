"""Provider mappings: every change commits in the same transaction as its audit event."""
from __future__ import annotations

import csv
import json
import re

EDITABLE = {"entity_type", "provider_name", "taxonomy_code", "practice_city", "practice_state",
            "practice_zip", "is_chicago", "mapping_status"}
STATUS_TO_ACTION = {"confirmed": "confirm", "corrected": "correct", "excluded": "exclude"}
_NPI = re.compile(r"^\d{10}$")


class MappingError(Exception):
    pass


class ForcedFailure(RuntimeError):
    """Raised on purpose by --force-error to demonstrate rollback."""


def _check_npi(npi: str) -> str:
    npi = str(npi).strip()
    if not _NPI.match(npi):
        raise MappingError(f"NPI must be 10 digits, got {npi!r}")
    return npi


def npis_from_provider_groups(path: str, limit: int | None = None) -> list[str]:
    """Distinct NPIs from the parser's provider_groups.csv, in file order."""
    seen: dict[str, None] = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            seen.setdefault(_check_npi(row["npi"]), None)
            if limit and len(seen) >= limit:
                break
    return list(seen)


def seed_npis(conn, npis: list[str], actor: str, reason: str = "seeded from parser output") -> int:
    """Insert unreviewed mappings for new NPIs, each with a 'create' audit event.
    Existing NPIs are left alone. Returns how many were created."""
    cur = conn.cursor()
    created = 0
    try:
        for npi in npis:
            npi = _check_npi(npi)
            cur.execute("""
                INSERT INTO provider_mapping (npi, updated_by) VALUES (%s, %s)
                ON CONFLICT (npi) DO NOTHING RETURNING npi
            """, (npi, actor))
            if cur.fetchone():
                cur.execute("""
                    INSERT INTO mapping_audit_event (npi, action, old_values, new_values, reason, actor,
                                                     mapping_version)
                    VALUES (%s, 'create', NULL, %s::jsonb, %s, %s, 1)
                """, (npi, json.dumps({"mapping_status": "unreviewed"}), reason, actor))
                created += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return created


def update_mapping(conn, npi: str, changes: dict, actor: str, reason: str,
                   expected_version: int | None = None, force_error: bool = False) -> int:
    """Apply `changes` to one NPI and write its audit event, atomically.

    Locks the row (SELECT ... FOR UPDATE). If expected_version is given and the row has
    moved on, nothing is written. force_error raises after the UPDATE and before the
    audit insert, to show the UPDATE is rolled back too. Returns the new version.
    """
    npi = _check_npi(npi)
    bad = set(changes) - EDITABLE
    if bad:
        raise MappingError(f"not editable: {sorted(bad)}")
    if not changes:
        raise MappingError("no changes given")
    if not reason or not reason.strip():
        raise MappingError("a reason is required")
    status = changes.get("mapping_status", "corrected")
    if status not in STATUS_TO_ACTION:
        raise MappingError(f"mapping_status must be one of {sorted(STATUS_TO_ACTION)}")
    changes = {**changes, "mapping_status": status}
    cols = sorted(changes)

    cur = conn.cursor()
    try:
        cur.execute(f"SELECT {', '.join(cols)}, version FROM provider_mapping WHERE npi = %s FOR UPDATE",
                    (npi,))
        row = cur.fetchone()
        if row is None:
            raise MappingError(f"NPI {npi} is not in provider_mapping")
        old = dict(zip(cols, row[:-1]))
        version = row[-1]
        if expected_version is not None and version != expected_version:
            raise MappingError(f"NPI {npi} is at version {version}, expected {expected_version}")

        sets = ", ".join(f"{c} = %s" for c in cols)
        cur.execute(f"""
            UPDATE provider_mapping SET {sets}, version = version + 1, updated_at = now(), updated_by = %s
            WHERE npi = %s RETURNING version
        """, (*[changes[c] for c in cols], actor, npi))
        new_version = cur.fetchone()[0]

        if force_error:
            raise ForcedFailure("forced failure after UPDATE, before the audit event")

        cur.execute("""
            INSERT INTO mapping_audit_event (npi, action, old_values, new_values, reason, actor,
                                             mapping_version)
            VALUES (%s, %s, %s::jsonb, %s::jsonb, %s, %s, %s)
        """, (npi, STATUS_TO_ACTION[status], json.dumps(old, default=str),
              json.dumps(changes, default=str), reason, actor, new_version))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return new_version
