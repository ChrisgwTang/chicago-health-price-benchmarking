# Chicago Health Price Benchmarking (ADSP 31011 final project)

## What this is
A pipeline from public Transparency in Coverage (TiC) rate files (UMR + BCBSIL) to
comparable negotiated prices for 3–5 outpatient services at Chicago providers.
Stack: GCS (raw) → streaming parser → NPPES resolution → Cloud SQL (operational) +
Snowflake star schema (analytics) → Streamlit + MCP server. See README.md.

## How to run
- Python 3.11 in `.venv`; pin dependencies in `requirements.txt`.
- Tests: `pytest -q` from the repo root. Fixtures live in `tests/fixtures/`.
- Config and secrets come from `.env` (copy `.env.example`), read via `os.environ` only.

## Rules
- Never commit `.env`, keys, service-account JSON, or anything in `data/`.
- Never load a whole TiC file into memory. Stream gzip + JSON and keep only the selected
  billing codes. Files can be hundreds of GB of single-line JSON.
- Every parser gets a pytest against a small saved fixture, never the live site.
- Downloads: respect rate limits (≤1 request/second, retries with backoff). Record bytes
  and sha256 for every file in `source_file` / `ingestion_job`.
- Loads must be re-runnable: MERGE on natural keys, never blind INSERT. Reconcile row
  counts and totals between source and warehouse for every job.
- Keep both the filename date and the internal `last_updated_on` date. Flag mismatches;
  never silently pick one.
- Rate changes across releases are new fact rows (new `release_sk`). SCD2 applies only
  to `dim_provider` (NPI identity/mapping).
- `negotiated_type` and `billing_class` are part of the fact grain. Only dollar-valued
  rows of matching class are comparable (`is_comparable`).
- Mapping corrections in Cloud SQL commit in the same transaction as their audit event.
- Every dataset written gets a data dictionary (column, type, meaning) in `docs/`.
- Count bytes once: files shared across employer indexes are not double-counted.
- Show the diff and test output before saying a change is done.
