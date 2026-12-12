"""Read-only Snowflake connection to HEALTH_PRICE.SERVE.

Settings come from environment variables (.env at the repo root, see .env.example):
  SNOWFLAKE_ACCOUNT, SNOWFLAKE_USER                      required
  SNOWFLAKE_PASSWORD                                     password or programmatic access token
  SNOWFLAKE_AUTHENTICATOR                                optional, e.g. externalbrowser (SSO / MFA)
  SNOWFLAKE_PRIVATE_KEY_FILE, SNOWFLAKE_PRIVATE_KEY_FILE_PWD   optional key-pair auth
  SNOWFLAKE_SERVE_ROLE                                   read-only role (warehouse/serve_role.sql);
                                                         falls back to SNOWFLAKE_ROLE
  SNOWFLAKE_WAREHOUSE, SNOWFLAKE_DATABASE                default HP_XS, HEALTH_PRICE
The schema is always SERVE. Only SELECT / WITH statements are sent.
"""
from __future__ import annotations

import datetime as dt
import os
import re
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Mapping

from ingest.config import _load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVE_SCHEMA = "SERVE"
_READ_ONLY = re.compile(r"^\s*(SELECT|WITH)\b", re.IGNORECASE)


def connection_params(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Build snowflake.connector.connect() keyword arguments from the environment."""
    env = os.environ if env is None else env

    def get(name: str) -> str | None:
        value = env.get(name)
        return value.strip() if value and value.strip() else None

    missing = [n for n in ("SNOWFLAKE_ACCOUNT", "SNOWFLAKE_USER") if not get(n)]
    if missing:
        raise RuntimeError(f"Set {', '.join(missing)} in .env (see .env.example).")

    params: dict[str, Any] = {
        "account": get("SNOWFLAKE_ACCOUNT"),
        "user": get("SNOWFLAKE_USER"),
        "warehouse": get("SNOWFLAKE_WAREHOUSE") or "HP_XS",
        "database": get("SNOWFLAKE_DATABASE") or "HEALTH_PRICE",
        "schema": SERVE_SCHEMA,
        "application": "chicago-health-price-benchmarking",
        "login_timeout": 60,
    }
    role = get("SNOWFLAKE_SERVE_ROLE") or get("SNOWFLAKE_ROLE")
    if role:
        params["role"] = role

    if get("SNOWFLAKE_PRIVATE_KEY_FILE"):
        params["private_key_file"] = get("SNOWFLAKE_PRIVATE_KEY_FILE")
        if get("SNOWFLAKE_PRIVATE_KEY_FILE_PWD"):
            params["private_key_file_pwd"] = get("SNOWFLAKE_PRIVATE_KEY_FILE_PWD")
    elif get("SNOWFLAKE_AUTHENTICATOR"):
        params["authenticator"] = get("SNOWFLAKE_AUTHENTICATOR")
        if get("SNOWFLAKE_PASSWORD"):
            params["password"] = get("SNOWFLAKE_PASSWORD")
    elif get("SNOWFLAKE_PASSWORD"):
        params["password"] = get("SNOWFLAKE_PASSWORD")
    else:
        raise RuntimeError("Set SNOWFLAKE_PASSWORD, SNOWFLAKE_AUTHENTICATOR or "
                           "SNOWFLAKE_PRIVATE_KEY_FILE in .env.")
    return params


def connect():
    """Open a Snowflake connection to the SERVE schema."""
    _load_dotenv(str(REPO_ROOT / ".env"))
    import snowflake.connector  # imported lazily so tests don't need it

    return snowflake.connector.connect(**connection_params())


def to_jsonable(value: Any) -> Any:
    """Snowflake types -> JSON-friendly Python values."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() and value.as_tuple().exponent >= 0 \
            else float(value)
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    return value


class ServeDB:
    """Lazy, reconnecting, read-only query runner. Rows come back as lower-case dicts."""

    def __init__(self, connect_fn: Callable[[], Any] = connect):
        self._connect_fn = connect_fn
        self._conn = None

    def _cursor(self):
        if self._conn is None:
            self._conn = self._connect_fn()
        return self._conn.cursor()

    def query(self, sql: str, params: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        if not _READ_ONLY.match(sql):
            raise ValueError("ServeDB only runs SELECT / WITH statements.")
        for attempt in (1, 2):
            try:
                cur = self._cursor()
                try:
                    cur.execute(sql, dict(params or {}))
                    cols = [d[0].lower() for d in cur.description]
                    return [dict(zip(cols, map(to_jsonable, row))) for row in cur.fetchall()]
                finally:
                    cur.close()
            except Exception:
                # Expired session or dropped connection: reconnect once, then give up.
                self.close()
                if attempt == 2:
                    raise
        return []  # unreachable

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None
