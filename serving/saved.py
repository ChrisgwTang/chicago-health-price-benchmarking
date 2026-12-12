"""Save a benchmark comparison from the app into Cloud SQL `saved_comparison`.

The app reads Snowflake (SERVE, read-only) and writes only this one operational table,
through the same connection helper as the rest of ops_sql (ops_sql/db.py).
"""
from __future__ import annotations

import json
from typing import Any

from serving.queries import InvalidArgument, validate_code

INSERT_SQL = """
INSERT INTO saved_comparison (name, billing_code, filters, created_by)
VALUES (%s, %s, CAST(%s AS jsonb), %s)
RETURNING comparison_id
"""


def save_comparison(conn, name: str, billing_code: str, filters: dict[str, Any],
                    created_by: str) -> int:
    """Insert one row and commit; returns comparison_id. Rolls back on any error."""
    name = (name or "").strip()
    created_by = (created_by or "").strip()
    if not name or len(name) > 200:
        raise InvalidArgument("Give the comparison a name (up to 200 characters).")
    if not created_by or len(created_by) > 100:
        raise InvalidArgument("Say who is saving it (up to 100 characters).")
    code = validate_code(billing_code)
    cur = conn.cursor()
    try:
        cur.execute(INSERT_SQL, (name, code, json.dumps(filters, sort_keys=True, default=str),
                                 created_by))
        comparison_id = cur.fetchone()[0]
        conn.commit()
        return int(comparison_id)
    except Exception:
        conn.rollback()
        raise
