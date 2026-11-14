"""Settings read from environment variables (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass

# Generic client name; no personal contact details go to external services.
# Note: the UHC portal returns 403 to any User-Agent containing "python-requests".
DEFAULT_USER_AGENT = "chicago-price-benchmarking-academic/0.1"


def _load_dotenv(path: str = ".env") -> None:
    """Minimal .env loader: KEY=VALUE lines, does not override real env vars."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip()
            if value and key not in os.environ:
                os.environ[key] = value


@dataclass(frozen=True)
class Settings:
    gcp_project: str | None
    bucket: str | None
    request_delay: float
    max_retries: int
    user_agent: str

    @classmethod
    def from_env(cls, dotenv: bool = True) -> "Settings":
        if dotenv:
            _load_dotenv()
        return cls(
            gcp_project=os.environ.get("GCP_PROJECT_ID") or None,
            bucket=os.environ.get("GCS_RAW_BUCKET") or None,
            request_delay=float(os.environ.get("REQUEST_DELAY_SECONDS", "1")),
            max_retries=int(os.environ.get("HTTP_MAX_RETRIES", "5")),
            user_agent=os.environ.get("HTTP_USER_AGENT", DEFAULT_USER_AGENT),
        )
