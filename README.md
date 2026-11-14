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

## Setup

Requires Python 3.11.

```bash
git clone <repo-url> && cd <repo>
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then fill in your own credentials
pytest -q
```

**Landing data:** see [docs/ingest_runbook.md](docs/ingest_runbook.md) for GCP setup
(`infra/`) and the overnight download (`python -m ingest inventory | select | download`).

All secrets are read from environment variables (`os.environ`). Never commit `.env`,
service-account keys, or anything under `data/`.

## Repository layout

Folders marked (planned) are added as each stage lands.

```
ingest/        inventory snapshots, batch selection, streaming download to GCS
infra/         GCP setup scripts (bucket, lifecycle, service account, VM)
parse/         streaming TiC parser (planned)
ops_sql/       Cloud SQL schema + mapping/audit transactions (planned)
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
