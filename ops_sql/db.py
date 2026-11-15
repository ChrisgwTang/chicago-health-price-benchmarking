"""Connections to the operational Postgres database (Cloud SQL).

Two ways in, chosen by environment variables (see .env.example):
- CLOUDSQL_HOST set: plain TCP, e.g. through the Cloud SQL Auth Proxy or a local Postgres.
- otherwise: the Cloud SQL Python Connector, using CLOUDSQL_INSTANCE_CONNECTION_NAME
  and your gcloud application-default credentials (needs roles/cloudsql.client).
"""
from __future__ import annotations

import atexit
import os
import re
from pathlib import Path

import pg8000.dbapi

from ingest.config import _load_dotenv

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
_connector = None


def _require(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"Set {name} in .env (see .env.example).")
    return value


def connect(dotenv: bool = True) -> pg8000.dbapi.Connection:
    global _connector
    if dotenv:
        _load_dotenv()
    user, password, db = _require("CLOUDSQL_USER"), _require("CLOUDSQL_PASSWORD"), _require("CLOUDSQL_DB")
    host = os.environ.get("CLOUDSQL_HOST")
    if host:
        return pg8000.dbapi.connect(host=host, port=int(os.environ.get("CLOUDSQL_PORT", "5432")),
                                    user=user, password=password, database=db)
    from google.cloud.sql.connector import Connector  # imported lazily so tests don't need it

    if _connector is None:
        _connector = Connector()
        atexit.register(_connector.close)
    return _connector.connect(_require("CLOUDSQL_INSTANCE_CONNECTION_NAME"), "pg8000",
                              user=user, password=password, db=db)


def split_sql(text: str) -> list[str]:
    """Split a .sql file into statements. Strips `--` comments, then splits on `;`."""
    no_comments = re.sub(r"--[^\n]*", "", text)
    return [s.strip() for s in no_comments.split(";") if s.strip()]


def apply_schema(conn, path: Path = SCHEMA_PATH) -> int:
    """Create all tables (idempotent). Returns the number of statements run."""
    statements = split_sql(path.read_text(encoding="utf-8"))
    cur = conn.cursor()
    try:
        for stmt in statements:
            cur.execute(stmt)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return len(statements)
