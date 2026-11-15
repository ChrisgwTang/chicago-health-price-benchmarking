# Chicago Health Price Benchmarking

**Team SELECT \* FROM Winners**: Chaobo Bian, Terry Hu, Christopher Tang, Kevin Zhu
ADSP 31011 Cloud-Native Data Engineering · Prof. Steve Barry · Autumn 2026

A reproducible, auditable pipeline that turns public Transparency in Coverage (TiC)
machine-readable files into comparable negotiated prices for a few common outpatient
services at Chicago providers.

## Problem

Self-funded employers pay their employees' claims directly, but they usually cannot tell
whether the rates negotiated in their administrator's network are competitive. TiC rules
require insurers to publish every negotiated in-network rate. In practice the files are
too large to open, too ambiguous without context, and hard to compare. This project lets
employers and employees compare published rates for a selected service across insurers,
networks and Chicago facilities. It also shows how much of the data supports a valid
comparison and what changed between releases.

**Out of scope:** patient final bills, choosing the best plan for an individual, and an
employer's actual savings.

## Data sources

| Source | Role | Access |
|---|---|---|
| UnitedHealthcare / UMR TiC files | primary: 400 Choice Plus-related files, 6.0 TB compressed (measured Oct 26, 2026) | public HTTPS, no login |
| BCBSIL employer index (CMS schema v2.0) | second insurer: 282 distinct files behind the sampled indexes | public HTTPS |
| NPPES / NPI Registry | provider identity, taxonomy, practice address | NPI Registry API; NBER monthly copies as fallback |

The UHC inventory now lists only the 2026-11-01 release. Snapshot of Nov 14, 2026:
157,049 files, 7,551 of them in-network rate files (96.6 TB). Of those, 723 are UMR
Choice Plus-related (about 10.9 TB).

Raw files are never committed or redistributed. Findings describe these two sources
only, not the whole Chicago market.

## Architecture

```
UHC inventory / BCBSIL index
        │  Python job on GCP (bounded batches, bytes + sha256 recorded)
        ▼
Google Cloud Storage (raw landing)
        │  streaming parser: keep selected billing codes, never load a whole file
        ▼
NPPES resolution ──► Chicago filter
        │
        ├──► Cloud SQL: source files, ingestion jobs, reviewed provider mappings,
        │               audit events, saved comparisons
        ▼
Snowflake star schema
   fact_negotiated_rate + dim_payer, dim_network_plan, dim_service, dim_release,
   dim_source_file, bridge_provider_group, dim_provider (SCD2)
        │
        ▼
Streamlit dashboard  ·  Claude over an MCP server
```

**Fact grain:** one negotiated rate × billing code × provider group × network/plan ×
release × negotiated_type × billing_class × place of service × modifiers.

## Status

| Stage | State |
|---|---|
| Ingest: inventory snapshot, batch selection, streaming download to GCS | built; 22 tests pass; live run verified to a local folder |
| GCP infrastructure scripts (`infra/`) | written; not yet run against the team project |
| Cloud SQL ops store (`ops_sql/`): 5-table schema, download-log loader + reconciliation, audited mapping updates | built; tests pass against Postgres 16; runbook in [docs/ops_sql_runbook.md](docs/ops_sql_runbook.md) |
| Parser, NPPES resolution, Snowflake, Streamlit, MCP | planned |

## Local setup

Requires Python 3.11.

```bash
git clone https://github.com/ChrisgwTang/chicago-health-price-benchmarking.git
cd chicago-health-price-benchmarking
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then fill in your own values
pytest -q
```

All secrets are read from environment variables (`os.environ`); `.env` is loaded
automatically. Never commit `.env`, service-account keys, or anything under `data/`.

## Cloud setup (one time)

You need the [gcloud CLI](https://cloud.google.com/sdk/docs/install), logged in with an
account that owns the team's GCP project. Use a dedicated project for this work, not a
class lab project.

| Step | Command | What it does |
|---|---|---|
| 1. Budget alert | GCP console → Billing → Budgets & alerts | Set alerts at about $50 and $150 (no script; needs billing admin) |
| 2. Bucket + service account | `GCP_PROJECT_ID=<project> GCS_RAW_BUCKET=<bucket> bash infra/setup_gcp.sh` | Enables the Storage, Compute and IAM APIs. Creates a Standard bucket in `us-central1` with public access blocked and soft delete off. Applies [infra/lifecycle.json](infra/lifecycle.json) (deletes `raw/` objects after 45 days) and creates the `tic-ingest` service account with write access to this bucket only. Safe to re-run |
| 3. Download VM | `GCP_PROJECT_ID=<project> bash infra/create_vm.sh` | Creates `tic-ingest-vm` (e2-standard-2, Debian 12, 20 GB disk) in `us-central1-a`, running as the `tic-ingest` service account, so no key file is needed on the VM |

Optional overrides: `GCP_REGION`, `GCP_ZONE`, `SA_NAME`, `VM_NAME`, `VM_MACHINE_TYPE`.

Then put `GCP_PROJECT_ID` and `GCS_RAW_BUCKET` in `.env`. On a laptop, authenticate
with `gcloud auth application-default login`. On the VM, clone the repo and follow
[Local setup](#local-setup). The full step-by-step guide is in
[docs/ingest_runbook.md](docs/ingest_runbook.md).

## Landing data

The ingest stage is three commands. Run them on the VM inside `tmux`, so a long download
survives a dropped SSH session.

```bash
# 1. Snapshot what each payer publishes today -> data/manifests/<payer>_<date>.csv
python -m ingest inventory --payer uhc
python -m ingest inventory --payer bcbsil --states IL --max-tocs 50 --head-sizes

# 2. Choose a bounded batch (prints the file list and total GB before anything downloads)
python -m ingest select --manifest data/manifests/uhc_$(date +%F).csv \
  --include 'UMR.*choice.?plus' --max-files 12 --max-total-gb 200 \
  --out data/batches/pilot_uhc.csv

# 3. Stream the batch into GCS (re-running skips files already landed)
python -m ingest download --batch data/batches/pilot_uhc.csv --max-hours 10
```

- **Safe by design:** at most 1 request per second, with retries and exponential
  backoff. Files stream straight into a resumable GCS upload, never to disk or memory.
  Each file is checked for gzip format and its published size, and a failed upload
  leaves nothing in the bucket.
- **Dry run:** add `--local-root /tmp/landing` before the subcommand to write to a local
  folder instead of GCS.
- **Outputs in the bucket:** `inventory/` (publisher listings as fetched), `manifests/`,
  `raw/<payer>/<release>/` (landed files, with sha256 in object metadata) and
  `logs/download_<batch>.jsonl` (one line per file: bytes, sha256, MB/s, status).
  Column meanings are in [docs/data_dictionary/ingest.md](docs/data_dictionary/ingest.md).

**Cost guardrails:**
- Download selected batches only. UMR's in-network files total about 92 TB (Nov 2026
  inventory).
- Keep the VM in the same region as the bucket, and stop it after each run.
- Never copy `raw/` out of GCP.

## Repository layout

Folders marked (planned) are added as each stage lands.

```
ingest/        inventory snapshots, batch selection, streaming download to GCS
infra/         GCP setup scripts (bucket, lifecycle, service account, VM)
parse/         streaming TiC parser (planned)
ops_sql/       Cloud SQL schema, download-log loader, mapping/audit transactions
warehouse/     Snowflake DDL, MERGE loads, SCD2, reconciliation (planned)
app/           Streamlit dashboard (planned)
mcp/           MCP server for exploration with Claude (planned)
tests/         pytest, with saved fixtures in tests/fixtures/
docs/          runbooks and data dictionaries
data/          local raw/silver outputs (git-ignored)
```

## Milestones

| Milestone | Points | Due |
|---|---|---|
| Proposal and data sources | 10 | Mon Oct 26, 2026 |
| Week 8 check-in | 10 | slides Sun Nov 15, 11:59 PM CT; present Mon Nov 16 |
| Final submission | 200 | Fri Dec 11, 11:59 PM CT |

mamba out
