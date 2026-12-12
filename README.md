<div align="center">

# Chicago Health Price Benchmarking

### From 10.7 TB of public price files to like-for-like insurer comparisons for Chicago

![Python](https://img.shields.io/badge/Python-3.11-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Google Cloud Storage](https://img.shields.io/badge/Cloud_Storage-4285F4?style=for-the-badge&logo=googlecloud&logoColor=white)
![Cloud SQL](https://img.shields.io/badge/Cloud_SQL-PostgreSQL_16-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)
![Snowflake](https://img.shields.io/badge/Snowflake-29B5E8?style=for-the-badge&logo=snowflake&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-FF4B4B?style=for-the-badge&logo=streamlit&logoColor=white)
![Claude + MCP](https://img.shields.io/badge/Claude_+_MCP-8B5CF6?style=for-the-badge&logo=anthropic&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white)
[![CI/CD](https://github.com/ChrisgwTang/chicago-health-price-benchmarking/actions/workflows/ci.yml/badge.svg)](https://github.com/ChrisgwTang/chicago-health-price-benchmarking/actions/workflows/ci.yml)

**Can a self-funded employer or employee tell whether published negotiated rates for routine outpatient care in Chicago are competitive across insurers, networks and facilities?**

An end-to-end, cloud-native pipeline that turns terabytes of public *Transparency in Coverage* (TiC) price files into a reconciled Snowflake star schema, served through a Streamlit app and explored with Claude over an MCP server.

**Team SELECT \* FROM Winners** · Chaobo Bian · Terry Hu · Christopher Tang · Kevin Zhu<br/>
ADSP 31011 Cloud-Native Data Engineering · Prof. Steve Barry · The University of Chicago · Autumn 2026

[Key findings](#key-findings) · [Architecture](#3-architecture) · [The hard parts](#6-the-hard-parts-and-how-we-handled-them) · [App and MCP](#9-serving-streamlit-and-claude-over-mcp) · [How to run](#10-how-to-run)

</div>

---

## At a glance

<table>
<tr>
<td width="25%" align="center"><h3>10.7 TB</h3>decoded JSON streamed and parsed<br/>from <b>48</b> files (0.54 TB compressed)</td>
<td width="25%" align="center"><h3>28.6 M</h3>rate rows kept from the 48 files;<br/><b>79.8 M</b> fact rows in Snowflake (3 plans,<br/>one row per price × place of service)</td>
<td width="25%" align="center"><h3>36,474</h3>Chicago NPIs from NPPES<br/>(99.998 % of NPIs matched)</td>
<td width="25%" align="center"><h3>25 / 25 · 24 / 24</h3>warehouse and serving checks pass;<br/>Silver → OLTP exact to the cent</td>
</tr>
</table>

| | |
|---|---|
| **Sources** | UnitedHealthcare / UMR TiC files · Blue Cross and Blue Shield of Illinois TiC files · CMS NPPES provider registry |
| **Volume processed** | **10.7 TB** of decoded JSON streamed and parsed from **48** files (37 UMR + 11 BCBSIL; one UMR file ≈ 15 GB compressed → ≈ 295 GB of JSON) |
| **Class tools** | Cloud Storage · Cloud SQL · Snowflake · Streamlit · Claude + MCP |
| **Warehouse** | Star schema at one-price-per-row grain, SCD2 provider dimension, idempotent MERGE loads, 25 reconciliation checks |

---

## Key findings

<table>
<tr>
<td width="33%" align="center" valign="top">
<h3>BCBSIL pays more, like for like</h3>
At the same Chicago providers:<br/>
<b>MRI brain 1.32×</b> (whole service)<br/>
<b>1.35×</b> (radiologist's read)<br/>
<b>Office visit 1.14–1.28×</b><br/><br/>
BCBSIL PPO is cheaper at only<br/><b>9–38 %</b> of shared providers (§8.5)
</td>
<td width="33%" align="center" valign="top">
<h3>0.38× → 1.32×: the coding trap</h3>
UMR marks the part of an MRI<br/>with modifiers (<code>26</code> / <code>TC</code>);<br/>
BCBSIL with the place of service.<br/><br/>
Comparing "no modifier" prices<br/>reversed the answer. Aligning the<br/>
components fixed it (§6, <a href="docs/anomalies_log.md">anomaly log</a>)
</td>
<td width="33%" align="center" valign="top">
<h3>Volume is not information</h3>
<b>187 GB</b> of JSON → <b>73 MB</b> of rates<br/>
(18,008 codes scanned, 5 kept)<br/><br/>
Employer files repeat their network's<br/>price table: prices are set by the<br/>
<b>network</b>, not the employer (§8.3)
</td>
</tr>
</table>

<div align="center">

<img src="eda/figures/07_mri_naive_vs_aligned.png" width="80%" alt="BCBSIL / UMR for MRI brain before and after aligning price components"/>

</div>

---

## Tech stack

<div align="center">

| Layer | Technologies |
|---|---|
| **Ingest and parse** | ![Python](https://img.shields.io/badge/-Python_3.11-3776AB?logo=python&logoColor=white) ![ijson](https://img.shields.io/badge/-ijson_(yajl2__c)-555555) ![Compute Engine](https://img.shields.io/badge/-Compute_Engine_VMs-4285F4?logo=googlecloud&logoColor=white) |
| **Raw storage (bronze / silver)** | ![Cloud Storage](https://img.shields.io/badge/-Cloud_Storage-4285F4?logo=googlecloud&logoColor=white) |
| **Operational store (OLTP, 3NF)** | ![Cloud SQL](https://img.shields.io/badge/-Cloud_SQL_·_PostgreSQL_16-4169E1?logo=postgresql&logoColor=white) |
| **Warehouse (OLAP, star schema)** | ![Snowflake](https://img.shields.io/badge/-Snowflake-29B5E8?logo=snowflake&logoColor=white) ![SQL](https://img.shields.io/badge/-SQL-4479A1) |
| **Serving** | ![Streamlit](https://img.shields.io/badge/-Streamlit-FF4B4B?logo=streamlit&logoColor=white) ![Altair](https://img.shields.io/badge/-Altair-1F77B4) ![Pandas](https://img.shields.io/badge/-Pandas-150458?logo=pandas&logoColor=white) |
| **AI** | ![Claude MCP](https://img.shields.io/badge/-Claude_over_MCP-8B5CF6?logo=anthropic&logoColor=white) ![Ask Claude](https://img.shields.io/badge/-Claude_tool_use_in_the_app-8B5CF6?logo=anthropic&logoColor=white) |
| **DevOps** | ![Docker](https://img.shields.io/badge/-Docker-2496ED?logo=docker&logoColor=white) ![GitHub Actions](https://img.shields.io/badge/-GitHub_Actions-2088FF?logo=githubactions&logoColor=white) ![pytest](https://img.shields.io/badge/-pytest-0A9EDC?logo=pytest&logoColor=white) |

</div>

---

## Contents

[At a glance](#at-a-glance) · [Key findings](#key-findings) · [Tech stack](#tech-stack)

1. [Business problem](#1-business-problem)
2. [Data sources](#2-data-sources)
3. [Architecture](#3-architecture)
4. [Medallion layers](#4-medallion-layers)
5. [Data model: OLTP → OLAP](#5-data-model-oltp--olap)
6. [The hard parts and how we handled them](#6-the-hard-parts-and-how-we-handled-them)
7. [Proving the numbers](#7-proving-the-numbers)
8. [Findings](#8-findings)
9. [Serving: Streamlit and Claude over MCP](#9-serving-streamlit-and-claude-over-mcp)
10. [How to run](#10-how-to-run)
11. [Repository layout](#11-repository-layout)
12. [Limitations and next steps](#12-limitations-and-next-steps)
13. [Team](#13-team)

---

## 1. Business problem

Self-funded employers pay their employees' medical claims directly, yet they usually cannot tell whether the prices negotiated inside their administrator's network are competitive. Since 2022 the federal Transparency in Coverage rules require every plan and insurer to publish every negotiated in-network rate. The data is public but practically unusable: a single file can be hundreds of gigabytes of one-line nested JSON, prices point to providers through file-local references, and the same price table is repeated across thousands of employer files.

| Audience | Question we answer |
|---|---|
| **Employers** (self-funded, Chicago) | For a routine service, is my network's median published rate competitive with other networks and insurers? |
| **Employees** | What are the published rates for this service at providers near me, and how do they compare? |
| **Both** | How much of the data supports a valid comparison, and what changed between monthly releases? |

**Services benchmarked** (routine, schedulable, on the CMS "shoppable services" list):

| CPT | Service | Why this one |
|---|---|---|
| 70553 | MRI brain without then with contrast | High-cost imaging |
| 73721 | MRI lower-extremity joint (knee) | Paired with 70553 to reveal fee-schedule structure |
| 45378 | Colonoscopy, diagnostic | Has both a professional and a facility (institutional) bill |
| 80053 | Comprehensive metabolic panel | Low-cost lab |
| 99213 | Office visit, established patient | The most common outpatient service |

**What a good answer changes.** An employer can bring service-level evidence to a renewal conversation ("at the same Chicago providers, BCBSIL PPO pays about 1.3× what UMR Choice Plus pays for an MRI"); an employee can see which nearby providers publish the lowest rate before booking.

**Out of scope.** We benchmark *published negotiated rates*. We do not compute a patient's bill, choose the best plan for an individual, or estimate an employer's savings; those also depend on benefit design and utilization.

---

## 2. Data sources

| Source | What | Size (measured) | How we obtain it | Right to use |
|---|---|---|---|---|
| **UnitedHealthcare / UMR** TiC portal | Monthly in-network rate files for employer plans administered by UMR (a UnitedHealthcare TPA for self-funded employers) | Dec-2026 inventory: 158,928 files, 8,313 in-network (≈ 108 TB reported). The 727 UMR Choice Plus files alone are **10.96 TB compressed**; one file ≈ 15 GB → ≈ 295 GB of JSON | `python -m ingest inventory --payer uhc` reads the public blob inventory; files are downloaded over HTTPS, no login | Posted publicly without authentication; CMS requires machine-readable files to be re-usable without restriction. Non-commercial academic use, attributed, raw files not redistributed |
| **Blue Cross and Blue Shield of Illinois** | In-network rate files referenced from the public employer index (CMS schema 2.0) | 50 Illinois employer TOCs → 773 distinct files, 175 GB, from ≈ 60 Blue plans (BlueCard). **11 files, 3.3 GB, are BCBSIL's own networks**: PPO, Blue Options, TraditionalBlue, Blue Advantage HMO, Blue High Performance Network | `python -m ingest inventory --payer bcbsil --states IL --max-tocs 50 --head-sizes`, then filter on `reporting_entity_name` | Same as above |
| **NPPES** | NPI registry: provider name, taxonomy, practice address → Chicago filter | ≈ 9 M NPIs; we keep the 1,707,284 NPIs that appear in our rates: 1,707,249 matched (99.998 %), **36,474 in Chicago** | CMS NPPES Data Dissemination V.2, 2026-11-09, streamed by `tools/run_nppes.sh` + `tools/nppes_attrs.py`. Chicago = practice state IL and ZIP 606xx, plus 60707 / 60827 only when the city is CHICAGO | Public federal data |

**Big-data rule.** The selected collection is several terabytes compressed and single files decode to ≈ 295 GB, far beyond a laptop's memory or disk. Every file is streamed end to end (all ≈ 18,800 billing-code entries scanned) and only our five codes are kept. The bytes actually processed are recorded per file (`summary.json`) and reconciled in §7.

---

## 3. Architecture

```mermaid
flowchart LR
  subgraph SRC["Public sources"]
    UHC["UHC / UMR TiC portal<br/>monthly releases"]
    BCBS["BCBSIL employer index<br/>BlueCard TOCs"]
    NPPES["CMS NPPES registry<br/>V.2, Nov 2026"]
  end

  subgraph GCP["Google Cloud · us-central1"]
    DISC["Discover<br/>ingest inventory / select"]
    BRONZE[("Cloud Storage · bronze<br/>raw/payer/release/*.json.gz<br/>bytes + sha256")]
    PARSE["Parse fleet · Compute Engine<br/>parse_queue.sh on N VMs<br/>streaming ijson, C backend"]
    SILVER[("Cloud Storage · silver<br/>rates.csv · provider_groups.csv<br/>summary.json · source.json")]
    OLTP[("Cloud SQL · Postgres 16 · OLTP<br/>3NF price model<br/>file + job registry<br/>mapping review + audit")]
  end

  subgraph SF["Snowflake · OLAP"]
    STG["STAGING<br/>COPY INTO from GCS"]
    MART[("MART · star schema<br/>fact_negotiated_rate<br/>SCD2 dim_provider")]
    SERVE[("SERVE · platinum<br/>pre-aggregated benchmarks")]
  end

  subgraph APP["Serve"]
    ST["Streamlit app<br/>employer + employee views"]
    MCP["MCP server<br/>Claude exploration"]
  end

  UHC --> DISC
  BCBS --> DISC
  DISC --> BRONZE --> PARSE --> SILVER
  SILVER --> OLTP
  OLTP -- "export to GCS" --> STG
  SILVER -- "bulk path for all files" --> STG
  NPPES --> STG
  STG --> MART --> SERVE
  SERVE --> ST
  SERVE --> MCP
  OLTP -. "reviewed mappings → SCD2" .-> STG
  ST -. "saved comparisons" .-> OLTP
```

### Each tool has one job

| Tool | Job in the pipeline | Why this tool |
|---|---|---|
| **Cloud Storage** | Bronze (raw files per release, with bytes + sha256) and silver (parsed CSVs); the hand-off point between every stage | Cheap object storage; same-region reads from VMs and Snowflake are fast and free |
| **Compute Engine** (supporting) | Parse fleet: one VM per account, one parser per core | Parsing one gzip JSON stream is single-threaded; we scale by parsing many files in parallel |
| **Cloud SQL** (Postgres 16) | OLTP: 3NF normalized price model, file and job registry, analyst-reviewed provider mappings committed together with their audit event, saved comparisons from the app | Transactions, constraints and foreign keys: the operational system of record |
| **Snowflake** | OLAP: staging, star schema with SCD2, reconciliation checks, pre-aggregated SERVE layer | Columnar warehouse that handles tens of millions of fact rows on an X-Small warehouse |
| **Streamlit** | Employer benchmark, employee lookup, data coverage and mapping review | Python-native app directly on the warehouse |
| **Claude + MCP** | Natural-language exploration over read-only SERVE tables | Narrow, documented tools; the scope caveat is returned with every answer |

**Design choices.**
- *Land, then parse.* The publisher drops slow connections, so each file is first copied to Cloud Storage at full speed (≈ 7 min for 15 GB) and then parsed from there (§6).
- *Streaming parser, not Spark.* A gzip stream cannot be split, so a cluster would still read each file on one core. Parallelism comes from parsing many files at once across VMs.
- *SQL transforms inside Snowflake.* Every step is a re-runnable MERGE checked by `warehouse/verify.sql`.

---

## 4. Medallion layers

```mermaid
flowchart LR
  B["Bronze<br/>raw .json.gz<br/>bytes, sha256, manifest"] --> S["Silver<br/>5 codes kept<br/>rates + provider groups"]
  S --> SE["Silver-enriched<br/>POS exploded, TIN+NPI group hash,<br/>NPPES address, Chicago flag"]
  SE --> G["Gold<br/>star schema, SCD2,<br/>idempotent MERGE"]
  G --> P["Platinum<br/>benchmarks for app + MCP"]
```

| Layer | Contents | Where | Grain |
|---|---|---|---|
| **Bronze** | Publisher files exactly as downloaded; inventory snapshot; `source.json` (bytes, sha256, URL) | `gs://…/raw/<payer>/<release>/` | One file |
| **Silver** | `rates.csv`, `provider_groups.csv`, `summary.json` per file | `gs://…/silver/<payer>/<file>/` | One price × file-local provider group |
| **Silver-enriched** | Staged CSVs; place-of-service lists exploded; provider groups resolved to `SHA2(tin_type:tin \| sorted NPIs)`; NPPES attributes and `is_chicago` | Snowflake `STAGING` | One price × POS × TIN group |
| **Gold** | `FACT_NEGOTIATED_RATE` and dimensions | Snowflake `MART` | See §5.2 |
| **Platinum** | `SERVICE_BENCHMARK`, `PROVIDER_LOOKUP`, `COVERAGE`, `CROSS_PAYER`, `RELEASE_CHANGE` | Snowflake `SERVE` | One row per question the app or Claude asks |

Each monthly release lands under its own date prefix, so history accumulates: every release becomes a new `release_sk`. (Raw objects expire after 45 days via `infra/lifecycle.json` to stay inside free-trial credits; silver and the warehouse keep the history.)

---

## 5. Data model: OLTP → OLAP

### 5.1 OLTP: 3NF in Cloud SQL

The normalized source model. A representative release (Choice-Plus_8) is loaded with full keys and foreign keys by `ops_sql/load_price_oltp.sql`, exported to Cloud Storage and staged in Snowflake, with row counts and sums reconciled at each hop. All other files take the bulk path GCS → Snowflake, because a `db-f1-micro` instance is the wrong place for hundreds of millions of rows.

```mermaid
erDiagram
  SOURCE_FILE ||--o{ INGESTION_JOB : "logged by"
  SOURCE_FILE ||--o{ PROVIDER_GROUP : contains
  PROVIDER_GROUP ||--o{ PROVIDER_GROUP_MEMBER : "has TIN and NPI"
  PROVIDER_GROUP ||--o{ NEGOTIATED_RATE : "priced for"
  BILLING_CODE ||--o{ NEGOTIATED_RATE : service
  NEGOTIATED_RATE ||--o{ NEGOTIATED_RATE_POS : "valid at"
  NEGOTIATED_RATE ||--o{ NEGOTIATED_RATE_MODIFIER : "qualified by"
  PROVIDER_MAPPING ||--o{ MAPPING_AUDIT_EVENT : "audited by"

  SOURCE_FILE {
    bigint source_file_id PK
    text payer
    text file_key
    text file_name
    text filename_date
    text internal_last_updated_on
    boolean date_mismatch "generated"
    bigint bytes
    char sha256
  }
  INGESTION_JOB {
    bigint job_id PK
    text run_id
    text stage
    bigint source_file_id FK
    text status
    bigint bytes_written
    numeric mb_per_s
  }
  BILLING_CODE {
    text billing_code_type PK
    text billing_code PK
    text description
  }
  PROVIDER_GROUP {
    bigint source_file_id PK
    text provider_group_id PK
  }
  PROVIDER_GROUP_MEMBER {
    bigint source_file_id PK
    text provider_group_id PK
    text tin_type PK
    text tin PK
    text npi PK
  }
  NEGOTIATED_RATE {
    bigint rate_id PK
    bigint source_file_id FK
    text provider_group_id FK
    text billing_code FK
    text negotiation_arrangement
    text negotiated_type
    numeric negotiated_rate
    text billing_class
    date expiration_date
  }
  NEGOTIATED_RATE_POS {
    bigint rate_id PK
    text pos_code PK
  }
  NEGOTIATED_RATE_MODIFIER {
    bigint rate_id PK
    text modifier PK
  }
  PROVIDER_MAPPING {
    char npi PK
    text practice_zip
    boolean is_chicago
    text mapping_status
    int version
  }
  MAPPING_AUDIT_EVENT {
    bigint event_id PK
    char npi FK
    text action
    jsonb old_values
    jsonb new_values
    text reason
  }
  SAVED_COMPARISON {
    bigint comparison_id PK
    text name
    text billing_code
    jsonb filters
  }
```

`provider_group_id` is only unique inside one file, so its key includes `source_file_id`. List-valued fields (place of service, modifiers) are split into child tables (1NF). A mapping correction and its audit event commit in one transaction; a blank reason violates a `CHECK` and the whole change rolls back.

### 5.2 OLAP: star schema in Snowflake

```mermaid
erDiagram
  FACT_NEGOTIATED_RATE }o--|| DIM_PAYER : payer_sk
  FACT_NEGOTIATED_RATE }o--|| DIM_PLAN : plan_sk
  FACT_NEGOTIATED_RATE }o--|| DIM_RELEASE : release_sk
  FACT_NEGOTIATED_RATE }o--|| DIM_SERVICE : service_sk
  FACT_NEGOTIATED_RATE }o--|| DIM_PLACE_OF_SERVICE : pos_code
  FACT_NEGOTIATED_RATE }o--|| DIM_PROVIDER_GROUP : provider_group_sk
  FACT_NEGOTIATED_RATE }o--o| DIM_SOURCE_FILE : first_seen_file_sk
  DIM_PROVIDER_GROUP ||--o{ BRIDGE_PROVIDER_GROUP : "TIN plus NPI set"
  BRIDGE_PROVIDER_GROUP }o--o{ DIM_PROVIDER : "npi and is_current"

  FACT_NEGOTIATED_RATE {
    varchar rate_nk PK "SHA2 of the grain"
    number negotiated_rate "measure"
    varchar negotiated_type
    varchar billing_class
    varchar modifier_set
    varchar negotiation_arrangement
    boolean is_comparable
    boolean has_rate_conflict
    integer source_row_count
    date expiration_date
    varchar load_run_id
  }
  DIM_PAYER {
    integer payer_sk PK
    varchar payer_code "uhc, bcbsil"
    varchar payer_name
  }
  DIM_PLAN {
    integer plan_sk PK
    integer payer_sk FK
    varchar plan_name
    varchar network_name
    varchar administrator
  }
  DIM_RELEASE {
    integer release_sk PK
    integer payer_sk FK
    date filename_date
    date last_updated_on
    boolean date_mismatch
  }
  DIM_SERVICE {
    integer service_sk PK
    varchar billing_code_type
    varchar billing_code
    varchar service_label
  }
  DIM_PLACE_OF_SERVICE {
    varchar pos_code PK
    varchar pos_name
    boolean is_custom
  }
  DIM_PROVIDER_GROUP {
    varchar provider_group_sk PK "SHA2 TIN + sorted NPIs"
    varchar tin_type
    varchar tin
    integer npi_count
  }
  BRIDGE_PROVIDER_GROUP {
    varchar provider_group_sk PK
    varchar npi PK
  }
  DIM_PROVIDER {
    integer provider_sk PK
    varchar npi
    varchar provider_name
    varchar primary_taxonomy
    varchar practice_zip
    boolean is_chicago
    varchar mapping_status
    timestamp valid_from
    timestamp valid_to
    boolean is_current
  }
  DIM_SOURCE_FILE {
    integer file_sk PK
    varchar file_name
    varchar sha256
  }
```

**Grain:** one published price × payer × plan × release × billing code × provider group (TIN + NPI set) × negotiated type × billing class × place of service × modifier set.

**Three modeling decisions that make prices comparable**

1. **Bridge keyed on NPI, not on the SCD2 version.** `BRIDGE_PROVIDER_GROUP(provider_group_sk, npi)` joins `DIM_PROVIDER` on `npi AND is_current`, so a provider's new version never drops rates. Price changes arrive as new fact rows under a new `release_sk`; identity and location changes arrive as SCD2 versions.
2. **Provider group = SHA2(TIN + sorted NPIs).** A file's `provider_group_id` only means something inside that file; the hash matches the same group across files, plans and payers.
3. **No file key in the natural key.** `rate_nk` hashes the grain, so a price repeated in several files of the same plan and release is one row; lineage stays in `first_seen_file_sk`. Only dollar-valued rows of the same billing class are compared (`is_comparable`).

---

## 6. The hard parts and how we handled them

| Challenge | Evidence | Handling |
|---|---|---|
| One-line JSON files of ≈ 295 GB | 15 GB of gzip → 295 GB of JSON per UMR file | Streaming `ijson` with the C (`yajl2_c`) backend; nothing is held in memory but the current object |
| Single-threaded parsing | 16–25 MB/s of JSON per core; 6 TB compressed would be ≈ 88 core-days | Parallel by file across a VM fleet (`tools/make_queues.py`, `tools/parse_queue.sh`); the free trial caps each account at 8 vCPUs, so one VM per account |
| Publisher drops slow connections | Streaming straight from UHC into the parser failed with `EOFError` after ≈ 30 min | Land at full speed in Cloud Storage first (one download per VM, size checked, 3 retries), then parse from GCS |
| Prices reference file-local provider groups | `provider_group_id` reused across files | Resolve to `SHA2(TIN + sorted NPIs)`; 0 rates without a provider |
| Huge provider groups | One group lists > 10,000 NPIs (> 128 KB in a single CSV field) and crashed the first run | Raised Python's CSV field limit; the re-run reproduced exactly 770,480 rows |
| Place-of-service lists | ≈ 8.4 POS codes per price | Exploded to one fact row per POS code |
| Repeated employer files | 6 Dec-2026 Choice Plus employer files: 3 have identical prices, the other 3 differ in < 0.02 % of rows | Content fingerprint per file; load one representative per network into the warehouse |
| BlueCard | 98 % of files behind BCBSIL employer indexes belong to other states' Blue plans | Keep files whose `reporting_entity_name` is Blue Cross and Blue Shield of Illinois |
| Different coding conventions | UMR splits MRI into `26` (read) / `TC` (scan) modifiers plus a global price; BCBSIL publishes no modifiers and prices the same code by place of service (hospital ≈ $175, the read; office ≈ $810, global). Comparing "no modifier" prices made BCBSIL imaging look ~60 % cheaper | Every SERVE price carries a `price_component` (global / professional component / technical component / facility fee) and a `setting` (office / facility / lab / other), derived from modifiers or, for a payer without 26/TC, from place of service; cross-payer pairs require the same component and setting (`warehouse/build_serve.sql`). Imaging prices whose component cannot be told are left out and counted. The TiC schema makes modifiers optional, a known gap ([CMS discussion #633](https://github.com/CMSgov/price-transparency-guide/discussions/633)) |
| Mismatched release dates | HCA and Children's files: filename 2026-11-01, internal date 2026-12-01; BCBSIL "2026-12" files dated 2026-11-02 inside | Keep both dates, flag `date_mismatch`; the release is defined by the filename date |
| Non-dollar and conflicting rates | Percentage-of-charge prices; 61,475 grain rows published with two rates (0.21 %) | `is_comparable = FALSE`; lowest rate kept with `has_rate_conflict = TRUE` |
| TIN formats differ by payer | BCBSIL `01-0636277` vs UHC `010636277` | Cross-payer matching on NPI; TINs normalized before hashing |

---

## 7. Proving the numbers

Every hop is reconciled. One release end to end (Choice-Plus_8, Nov 2026):

| Hop | Check | Value | Result |
|---|---|---|---|
| Bronze | bytes and sha256 = download log = Cloud SQL `source_file` | 9,378,765,784 bytes · `bf6d4111aa1c…` | ✅ |
| Bronze → Silver | JSON streamed · billing codes scanned · kept | 187.2 GB · 18,008 · 5 | ✅ |
| Silver | rate rows kept · rates without a provider group | 489,566 · 0 | ✅ |
| Silver → OLTP | `negotiated_rate` rows and sum of rates = `rates.csv`, per file (4 representative files in Cloud SQL) | 1,983,863 rows · $539,265,518.92 · 4 / 4 files exact to the cent (`docs/evidence/silver_oltp_reconciliation.csv`) | ✅ |
| OLTP → Staging | `STG_RATES` = Cloud SQL rows = `summary.json`, per code | 489,566 | ✅ |
| Staging → Gold | after POS explode → after TIN split → distinct grain → fact | 4,113,090 → 29,381,335 → 29,219,983 → 29,219,983 | ✅ |
| Gold | `warehouse/verify.sql`: duplicate keys · orphan keys · exactly one current version per NPI · lowest price unchanged silver → gold · no negative price · sha256 lineage | 0 · 0 · ✅ · ✅ · 0 · ✅ | ✅ 25 / 25 checks (`docs/figures/verify_25_checks_2.png`, `docs/evidence/verify_results.csv`) |
| Re-run | second load inserts 0 rows | 0 | ✅ idempotent |
| Gold → Platinum | `verify_serve.sql`: row tie-out, percentile ordering, Chicago ⊆ national, price-component tagging, cross-payer pairing (no setting `other`, `small_sample` flag) | 24 / 24 checks PASS (build 2026-12-11) | ✅ |

**Volume processed** (`tools/tally_silver.py` over every `summary.json` in the bucket):

| Payer | Files | Compressed | Decoded JSON streamed and parsed | Rate rows kept |
|---|---|---|---|---|
| UMR | 37 | ≈ 541 GB ¹ | 10.70 TB | 27,864,354 |
| BCBSIL | 11 | 3.3 GB | 11.1 GB | 728,027 |
| **Total** | **48** | **≈ 0.54 TB** | **10.71 TB** | **28,592,381** |

All 48 files finished (`status = complete`). UMR: 34 Dec-2026 employer / network files plus 3 Nov-2026 files (Choice-Plus_8, Children's of MN, HCA Richmond), each parsed in full even where employer files repeat their network's price table (§8.3). BCBSIL: 6 of the 11 files are the small Blue Advantage HMO sub-network files that list the codes but no attributable prices (0 rows kept, §12).

¹ Compressed sizes come from each file's `source.json` (bytes counted by `tools/hash_tee.py` while landing): 34 Dec UMR files = 501.6 GB, BCBSIL = 3.3 GB. The 3 Nov UMR files were landed before `source.json` existed: Choice-Plus_8 is 9.38 GB (sha256 check above); Children's of MN and HCA Richmond are estimated at ≈ 14.9 GB each from the measured 19.8 : 1 decoded-to-compressed ratio. Gzip expands the JSON ≈ 20×, which is why 0.54 TB of downloads is 10.7 TB of parsing.

**Loaded into the warehouse.** All 48 files are parsed to silver; one representative file per distinct price table is loaded into Snowflake MART, because employer files on the same network carry the same rates (§8.3):

| Payer | Plan (network) | Release | Fact rows |
|---|---|---|---|
| UMR | Choice-Plus_8 (Choice Plus 8) | 2026-11-01 | 29,219,983 |
| UMR | UHC-CHOICE-PLUS_P4 (Choice Plus) | 2026-12-01 | 48,516,479 |
| BCBSIL | PPO-Participating-Provider-Options (BCBSIL PPO) | 2026-11-16 | 2,099,217 |
| **Total** | | | **79,835,679** |

`warehouse/verify.sql` runs its 25 checks over all of them (structure: `docs/figures/snowflake_tables.png`, `docs/figures/snowflake_fact_schema.png`). The December Choice-Plus_8 file is compared from silver (§8.6) but not loaded, so SERVE keeps one release per plan. BCBSIL PPO publishes 198 comparable prices of exactly $0.00 (2–3 provider groups, all five codes); they are kept in MART as published and left out of every benchmark by SERVE's `negotiated_rate > 0`. Snowflake `file_sk` 101 / 102 (BCBSIL PPO / P4) were assigned while Cloud SQL was stopped; the matching Cloud SQL `source_file_id`s are 16 / 47.

**Performance.** One parse worker reads 16–25 MB/s of JSON, so a 15 GB file takes 3.5–5 h; throughput comes from ≈ 30 workers across VMs. The employer query (`warehouse/employer_query.sql`, Chicago filter on, result cache off, 0 % scanned from cache) runs in 3.4 s on an X-Small warehouse (60 s auto-suspend) over all 79.8 M fact rows, scanning 2.54 GB; most of the time is the fact-table scan (remote-disk I/O), which returns the 2.2 M rows of Chicago provider groups before the joins. The SERVE layer pre-aggregates it so the app and Claude answer in under a second. Query profile: `docs/figures/query_profile_employer_query.png`.

---

## 8. Findings

> All figures are **published negotiated rates**, professional claims, fee-for-service, dollar-valued, unless noted. §8.1–8.3 describe the national files; §8.4–8.5 are Chicago providers (NPPES practice location, 36,474 NPIs), like for like by price component and setting.

### 8.1 Volume is not information

![Volume funnel](eda/figures/12_volume_funnel.png)

Of the 10.96 TB of UMR Choice Plus files UHC published in December, we downloaded and parsed **48 files** (37 UMR employer / network files and BCBSIL's 11 own network files): **0.54 TB compressed**, which decode to **10.7 TB of JSON** streamed and parsed for **28.6 M rate rows**. Within one file, ≈ 18,800 billing codes are scanned and 5 are kept: 187 GB of JSON becomes 73 MB of rates. Most employer files repeat their network's price table (§8.3), so one representative per table is loaded into the warehouse (§7).

### 8.2 Same plan, same service, very different prices

![Rate dispersion, Chicago](eda/figures/13_dispersion_chicago.png)

Chicago provider groups, whole service at the office (like for like, §6), latest release of each plan (`SERVE.SERVICE_BENCHMARK`):

| Service | Choice Plus 8: p10 · median · p90 (p90 ÷ p10) | Choice Plus: p10 · median · p90 (p90 ÷ p10) | BCBSIL PPO: p10 · median · p90 (p90 ÷ p10) |
|---|---|---|---|
| MRI brain (70553) | $318 · $650 · $1,096 (**3.4×**) | $309 · $409 · $962 (**3.1×**) | $689 · $810 · $810 (**1.2×**) |
| MRI knee (73721) | $201 · $393 · $625 (**3.1×**) | $194 · $256 · $593 (**3.1×**) | $425 · $500 · $500 (**1.2×**) |
| Colonoscopy (45378) | $308 · $414 · $777 (**2.5×**) | $290 · $398 · $782 (**2.7×**) | $299 · $673 · $673 (**2.3×**) |
| Office visit (99213) | $62 · $77 · $152 (**2.4×**) | $63 · $77 · $156 (**2.5×**) | $88 · $103 · $103 (**1.2×**) |
| Metabolic panel (80053) | – (3 groups) | – (8 groups) | $8.98 · $10.56 · $10.56 (**1.2×**) |

Within a UMR network the same service costs 2.4–3.4× more at the 90th-percentile provider than at the 10th. BCBSIL PPO pays most Chicago providers one schedule price (the median equals the p90), so its spread is 1.2× except for colonoscopy; its higher median (§8.5) comes from that single price being high, not from a long tail. UMR's metabolic panel is left out: almost all of its lab prices are under the custom place-of-service code `CSTM-00` (§6). An earlier version of this table used Choice-Plus_8 nationwide with office and facility prices pooled (A12 in `docs/anomalies_log.md`).

Nationwide in Choice-Plus_8 (Nov 2026), MRI knee is priced at 63 % of MRI brain at the same providers (p10–p90: 0.57–0.66): prices follow a shared fee schedule scaled per provider. The modifier matters as much as the provider: a professional-component (`26`) MRI knee is a fraction of the global price.

![MRI knee by modifier](eda/figures/04_mri_knee_by_modifier.png)

### 8.3 Same network, same prices, whatever the employer

| Dec-2026 Choice Plus employer file | Rate rows | Price fingerprint |
|---|---|---|
| GEHA (GCA1) | 776,389 | `9738aecdbb` |
| GEHA (GMAC) | 776,389 | `9738aecdbb` (identical) |
| Livongo | 776,389 | `9738aecdbb` (identical) |
| Michigan Medicine | 776,390 | +1 row |
| Sharp PHO | 776,490 | +101 rows |
| UHC Choice Plus P4 | 776,541 | +152 rows |

The medians of all five services are identical to the cent. **Prices are set at the network, not by the employer**: comparing two employers on the same network says nothing, and the comparisons that matter are across providers, networks and insurers.

### 8.4 Across networks

UMR's two loaded networks and BCBSIL PPO, Chicago provider groups, like for like (same price component and setting, §6). Medians over each network's own provider groups (`SERVE.SERVICE_BENCHMARK`, `geography = 'chicago'`, latest loaded release: Choice Plus Dec 2026, Choice Plus 8 Nov 2026, BCBSIL PPO Nov 2026):

| Service | Component · setting | UMR Choice Plus | UMR Choice Plus 8 | Choice Plus 8 vs Choice Plus | BCBSIL PPO |
|---|---|---|---|---|---|
| MRI brain (70553) | global · office | $409.08 | $649.69 | **+58.8 %** | $810.08 |
| MRI brain (70553) | read (`26` / hospital) · facility | $118.05 | $123.31 | +4.5 % | $174.74 |
| MRI brain (70553) | scan (`TC`) · office | $278.68 | $463.72 | **+66.4 %** | – |
| MRI knee (73721) | global · office | $255.66 | $392.69 | **+53.6 %** | $499.67 |
| MRI knee (73721) | read · facility | $69.85 | $71.39 | +2.2 % | $157.99 |
| MRI knee (73721) | scan (`TC`) · office | $179.44 | $281.10 | **+56.7 %** | – |
| Colonoscopy (45378) | global · office | $397.78 | $413.50 | +4.0 % | $672.78 |
| Colonoscopy (45378) | global · facility | $225.90 | $235.25 | +4.1 % | $337.63 |
| Office visit (99213) | global · office | $76.52 | $76.52 | 0 % | $103.09 |
| Office visit (99213) | global · facility | $53.01 | $53.01 | 0 % | $63.84 |

Chicago provider groups: Choice Plus ≈ 4,500–4,800 per service, Choice Plus 8 ≈ 1,900–2,100, BCBSIL PPO ≈ 4,300–12,300. Metabolic panel left out: UMR publishes almost all lab prices under `CSTM-00` (setting `other`), leaving 3–8 Chicago groups in office / facility.

Within UMR, the two networks pay the same for an office visit and about 4 % apart for a colonoscopy and the radiologist's read, but Choice Plus 8's **imaging scan** (technical component) is 57–66 % higher, which carries through to the global MRI price. These are medians over different provider sets (Choice Plus 8 has fewer than half the Chicago groups), so part of the gap is which providers each network contracts, not only what it pays them; §8.5 compares matched providers. An earlier version of this table pooled all modifiers and settings and showed +3–10 %. More networks (Options PPO, Choice EPO, Core, Select Plus, the Advocate-centred Nexus ACO networks): future work (§12).

### 8.5 Across insurers, at the same providers

BCBSIL PPO vs UMR Choice Plus (`UHC-CHOICE-PLUS_P4`) at the **Chicago NPIs that both price a service, like for like**: same price component and same setting (§6). UMR marks the imaging components with modifiers (`26` = read, `TC` = scan); BCBSIL prices the same code by place of service (office = global, hospital = the read, because the hospital bills the scan). The ratio is the median over NPIs of BCBSIL ÷ UMR at the same NPI (`SERVE.CROSS_PAYER.median_of_ratios`); the medians are each insurer's median over those NPIs.

| Service | Price component | Setting | Chicago NPIs | BCBSIL median | UMR median | BCBSIL ÷ UMR | BCBSIL cheaper at |
|---|---|---|---|---|---|---|---|
| MRI brain (70553) | global (read + scan) | office | 9,844 | $810.08 | $560.26 | **1.32** | 19 % |
| MRI brain (70553) | professional component (read) | facility | 9,831 | $174.74 | $153.50 | **1.35** | 24 % |
| MRI knee (73721) | global (read + scan) | office | 10,711 | $499.67 | $355.29 | **1.38** | 24 % |
| MRI knee (73721) | professional component (read) | facility | 10,693 | $157.99 | $90.49 | **1.93** | 9 % |
| Colonoscopy (45378) | global | office | 10,842 | $672.78 | $543.77 | **1.31** | 16 % |
| Colonoscopy (45378) | global | facility | 10,841 | $337.63 | $310.18 | **1.16** | 27 % |
| Office visit (99213) | global | office | 13,299 | $103.09 | $102.85 | **1.28** | 31 % |
| Office visit (99213) | global | facility | 13,299 | $63.84 | $71.25 | **1.14** | 38 % |
| Metabolic panel (80053) | global | – | 6 | – | – | not comparable | – |

**At the same Chicago providers and like for like, BCBSIL PPO pays more than UMR Choice Plus for every service we can compare:** 1.3–1.4× for MRI as a whole service, 1.35× (brain) to 1.93× (knee) for the radiologist's read alone, 1.16–1.31× for a colonoscopy and 1.14–1.28× for an office visit. BCBSIL is cheaper at only 9–38 % of the shared providers. Ratios still vary widely by provider, so an employer has to compare service by service. Two details:

- BCBSIL pays nearly the same for the read of a brain and a knee MRI ($175 vs $158), while UMR scales it with the study ($154 vs $90); that is why the knee read is the largest gap.
- For 99213 the two insurers' medians are almost equal (office $103.09 vs $102.85; facility $63.84 vs $71.25), yet the typical provider gets more from BCBSIL (1.28× and 1.14×): the price levels match, but not provider by provider.

What the table does not do:

- **Compare "no modifier" prices directly.** That gives BCBSIL ÷ UMR = 0.38 for MRI brain, because BCBSIL's typical unmodified MRI price is the hospital read and UMR's is the global price. An earlier version of this section reported "BCBSIL imaging 11–18 % below UMR" for that reason; it was wrong.
- **Rate the metabolic panel.** UMR publishes almost all of its 80053 prices under the undocumented place-of-service code `CSTM-00` (setting `other`, never paired), while BCBSIL prices it in two tiers ($10.56 office / lab, $3.50 facility). Only 6 NPIs overlap in office or facility, so those pairs are flagged `small_sample` and no ratio is reported.

Setting `facility` is POS 19, 21, 22, 23, 24. BCBSIL publishes one identical price on 19, 22, 23 and 24 for both MRIs (Chicago median $163.86 across the two codes), so including ER (23) and ASC (24) changes nothing.

Source: `SERVE.CROSS_PAYER`, `geography = 'chicago'`, test build of 2026-12-11 14:46 (`verify_serve.sql`: all checks PASS).

### 8.6 What changed between releases

Nov → Dec 2026: Choice Plus employer files grew from 770,480 to ≈ 776,400 rate rows (+0.8 %) and from 1.587 M to 1.602 M NPIs. Price changes for the same plan (Choice-Plus_8, Nov vs Dec), matched at the fact grain on the same provider groups (`warehouse/compare_releases.sql`; comparable prices): of 28,242,190 prices published in both releases, 74,800 (0.26 %) changed (51,225 up, 23,575 down), with a median change of +2.0 % among those that changed; office visits (99213) moved almost only up (9,481 up vs 149 down, median +4.0 %). Entries coming and going mattered more than repricing: 977,788 prices (3.3 %) were dropped and 622,433 (2.2 %) added in December. A self-test of the November file against itself returns 0 differences (`docs/figures/compare_selftest.png`). The December file is compared from its silver CSVs and not loaded into MART, so SERVE keeps one release per plan. Per service: `docs/evidence/nov_vs_dec_cp8.csv`, `docs/figures/nov_vs_dec_cp8.png`.

### 8.7 The data itself

- **Provider groups range from one NPI to very large networks** (below); the largest broke a CSV field limit.
- **BlueCard:** an Illinois employer index points to ≈ 60 Blue plans; only 2 % of its files are BCBSIL's own.
- **Clean enough to compare:** 0 rates without a provider; 0.21 % of fact rows carry conflicting published rates; a handful are percentage-of-charge and excluded.

![NPIs per provider group](eda/figures/05_npis_per_group.png)

---

## 9. Serving: Streamlit and Claude over MCP

### Streamlit (`app/`)

| Page | For | Shows | Reads / writes |
|---|---|---|---|
| Overview | Both | Headline numbers and the eight like-for-like BCBSIL PPO vs Choice Plus comparisons (typical per-provider gap, who is cheaper provider by provider), median price by plan for every service | `SERVE.CROSS_PAYER`, `SERVE.SERVICE_BENCHMARK`, `SERVE.SERVE_BUILD` |
| Employer benchmark | Employers | p10–p90 per network for a service; "my network ÷ others" and rank; same-provider insurer comparison; save the comparison | `SERVE.SERVICE_BENCHMARK`, `SERVE.CROSS_PAYER` → Cloud SQL `saved_comparison` |
| Employee lookup | Employees | Chicago providers for a service by ZIP, rank in the ZIP and vs the Chicago median, facility vs professional | `SERVE.PROVIDER_LOOKUP` |
| Data coverage | Both | Share comparable, conflicts, Chicago providers, date mismatches, what changed between releases | `SERVE.COVERAGE`, `SERVE.RELEASE_CHANGE`, `SERVE.SERVE_BUILD` |
| Ask Claude panel | Both | Side panel on every page (toggle): plain-English questions answered by Claude, whose only tools are the five read-only tools of our MCP server, called over MCP; example questions, the tools used under each answer, and the scope caveat. Needs `ANTHROPIC_API_KEY` | `serving/mcp_chat.py` → MCP → `mcp_server/server.py` → `serving/queries.py` → `SERVE.*` (read-only role) |

The mapping-correction demo (update + audit event in one transaction, then a new SCD2 version) runs in `psql` against Cloud SQL (`ops_sql/demo_transactions.sql`), not in the app.

Every page carries the scope caveat: *published negotiated rates from UMR and BCBSIL files only; not a patient's bill and not the whole Chicago market.* Until NPPES locations are loaded, the Chicago filter is switched off and pages say they show national rates.

Screenshots (`docs/figures/`):

| Overview: BCBSIL PPO vs Choice Plus, 8 like-for-like comparisons | Employer benchmark: MRI brain, whole service · office, Chicago |
|---|---|
| ![Overview](docs/figures/app_overview.png) | ![Employer benchmark](docs/figures/app_employer.png) |

| Employee lookup: lowest and highest MRI prices near ZIP 60611 | Data coverage: can the numbers be trusted? |
|---|---|
| ![Employee lookup](docs/figures/app_employee.png) | ![Data coverage](docs/figures/app_coverage.png) |

| Ask Claude panel (on every page): *"Is BCBSIL PPO more expensive than Choice Plus for a brain MRI in Chicago?"* answered from two read-only tool calls |
|---|
| ![Ask Claude](docs/figures/app_ask_claude.png) |

### Claude over MCP (`mcp_server/`)

| Tool | Answers |
|---|---|
| `list_services()` | Which services and billing classes are available, and whether Chicago data is loaded |
| `benchmark_service(code, chicago_only=True, billing_class=None, price_component=None, setting=None)` | Percentiles per network for one service, one row per price component × setting |
| `lookup_provider_rates(code, zip_prefix, billing_class="professional", plan_name=None, limit=20, price_component="global", setting=None)` | Lowest published rates at Chicago providers near a ZIP |
| `compare_payers(code, chicago_only=True, billing_class=None, price_component=None, setting=None)` | Shared-provider overlap and the BCBSIL ÷ UMR ratio, like for like (setting `other` is never compared; `small_sample` < 30 NPIs is flagged) |
| `data_coverage()` | Comparable and conflicting shares per plan and release |

The server connects as the read-only role `HP_SERVE_READER` (`warehouse/serve_role.sql`), which can only `SELECT` from `SERVE`. All five tools are marked read-only, run fixed parameterized SQL (`serving/queries.py`), validate every argument, and return the scope caveat with their rows so Claude repeats it. The folder is `mcp_server/`, not `mcp/`, so it cannot shadow the `mcp` SDK package.

Connect it in Claude Desktop (Settings → Developer → Edit Config), using absolute paths:

```json
{
  "mcpServers": {
    "chicago-health-prices": {
      "command": "/ABSOLUTE/PATH/chicago-health-price-benchmarking/.venv/bin/python",
      "args": ["/ABSOLUTE/PATH/chicago-health-price-benchmarking/mcp_server/server.py"]
    }
  }
}
```

The server reads Snowflake settings from the repo's `.env`, so no credentials go in this file.

Any MCP client works, not only Claude Desktop. Without a local Python environment, run the server from the Docker image (`docker compose build` first), e.g. in Claude Code:

```bash
claude mcp add chicago-health-prices -- docker run -i --rm \
  --env-file /ABSOLUTE/PATH/chicago-health-price-benchmarking/.env \
  chicago-health-prices python mcp_server/server.py
```

or in Cursor (`.cursor/mcp.json`): `"command": "docker", "args": ["run", "-i", "--rm", "--env-file", "/ABSOLUTE/PATH/.env", "chicago-health-prices", "python", "mcp_server/server.py"]`.

[`docs/evidence/mcp_compare_payers_answer.md`](docs/evidence/mcp_compare_payers_answer.md) (Claude Code): asked to compare BCBSIL and UMR for brain MRI in Chicago like for like, Claude called `compare_payers` and answered per component — global (office) 1.32×, radiologist's read (facility) 1.35× against Choice Plus, BCBSIL cheaper at only 19–25 % of shared providers — quoted the per-provider median of ratios rather than the ratio of medians, noted that facility fees are not covered, and ended with the scope caveat.

Example questions: *"For MRI brain in Chicago, is Choice Plus competitive with BCBSIL PPO?"* · *"Which providers in 60611 publish the lowest professional rate for a diagnostic colonoscopy?"*

---

## 10. How to run

> Data is not included in this repository; everything is downloaded from the public sources in §2. Credentials live only in your local `.env` (copy `.env.example`); nothing secret is committed.

### Local setup

```bash
git clone https://github.com/ChrisgwTang/chicago-health-price-benchmarking.git
cd chicago-health-price-benchmarking
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # fill in your own values
pytest -q
```

### Cloud setup (one time)

| Step | Command | What it does |
|---|---|---|
| Bucket + service account | `GCP_PROJECT_ID=<project> GCS_RAW_BUCKET=<bucket> bash infra/setup_gcp.sh` | Creates a `us-central1` bucket with public access blocked, applies `infra/lifecycle.json`, creates the `tic-ingest` service account with write access to that bucket only |
| Parse VM | `GCP_PROJECT_ID=<project> bash infra/create_vm.sh` | Creates `tic-ingest-vm` in `us-central1-a` running as `tic-ingest` (no key file on the VM). We ran it as `e2-standard-8` |
| Cloud SQL | see [docs/ops_sql_runbook.md](docs/ops_sql_runbook.md) | Postgres 16 instance `ops-pg`, database `ops` |
| Snowflake | run `warehouse/ddl.sql` | Warehouse `HP_XS` (X-Small, 60 s auto-suspend), schemas `STAGING`, `MART` |

### Pipeline

```bash
# 1. Discover: monthly inventory → selection → manifest (url, bytes)
python -m ingest inventory --payer uhc
python -m ingest inventory --payer bcbsil --states IL --max-tocs 50 --head-sizes
python -m ingest select --manifest data/manifests/uhc_<date>.csv --file-type in-network \
  --include 'umr.*choice.?plus' --min-gb 5 --max-gb 16 --out data/batches/selection.csv
python tools/manifest_to_tsv.py data/batches/selection.csv > data/manifest_uhc.tsv

# 2. Split the files across VMs (one queue per VM, balanced by size)
python tools/make_queues.py data/manifest_uhc.tsv --vms A:6,B:6,C:6 --target-decoded-tb 6 --outdir queues

# 3. On each VM: land in bronze, parse to silver, upload; re-runnable (skips finished files)
bash tools/parse_queue.sh queues/queue_A.tsv 6 uhc

# 4. Volume and completeness across all VMs
python tools/tally_silver.py --csv logs/tally_silver.csv

# 5. Operational records in Cloud SQL
python -m ops_sql init
python -m ops_sql load-log            # download log → source_file + ingestion_job, reconciled
python -m ops_sql set-internal-date   # internal last_updated_on from summary.json
```

Single-machine alternative for steps 3: `python -m ingest download --batch data/batches/selection.csv`, then `gcloud storage cat <object> | python -m parse.tic_stream --codes 70553,73721,45378,80053,99213 --out data/silver/<file>`.

```sql
-- 6. Cloud SQL (psql): 3NF price model for a representative release
\i ops_sql/price_oltp_schema.sql
\set sfid <source_file_id>
\i ops_sql/load_price_oltp.sql            -- prints the CSV vs table reconciliation
```

```text
7. Snowflake
   warehouse/ddl.sql             schemas, tables, reference seeds
   warehouse/load_release.sql    one release: dims → provider groups → fact MERGE → reconciliation
   warehouse/verify.sql          25 checks in one result table (the traced file uploaded to STAGING)
   warehouse/scd2_provider.sql   NPPES / reviewed mappings → DIM_PROVIDER versions
   warehouse/employer_query.sql  my plan vs other plans, per service
   warehouse/compare_releases.sql  a newer release (in STAGING) vs the plan's release in MART, read-only
   warehouse/serve_role.sql      once, as ACCOUNTADMIN: SERVE schema for HP_TEAM + read-only role HP_SERVE_READER
   warehouse/build_serve.sql     SERVE layer (re-run after every load), then warehouse/verify_serve.sql
```

```bash
# 8. Serve (set SNOWFLAKE_SERVE_ROLE=HP_SERVE_READER in .env)
streamlit run app/app.py
# MCP: add mcp_server/server.py to Claude Desktop (config in §9)
```

### CI/CD (GitHub Actions, `.github/workflows/ci.yml`)

```mermaid
flowchart LR
  L["Lint<br/>ruff"] --> T["Test<br/>pytest: parser, OLTP, SERVE queries,<br/>MCP tools, Ask Claude, every Streamlit page"]
  T --> B["Build<br/>Docker image, tests inside it,<br/>push to ghcr.io on every push"]
  B --> S["Smoke test<br/>app container healthy,<br/>MCP server loads 5 read-only tools"]
  S --> R["Release<br/>on a v* tag: GitHub Release<br/>+ versioned image"]
```

Runs on every push and pull request to `develop` and `main`. No project secrets are involved: the image is published with the workflow's own token as `ghcr.io/chrisgwtang/chicago-health-prices` (`:sha-<commit>`, `:develop`, `:main` / `:latest`, `:v*`), and Snowflake / Cloud SQL / Anthropic credentials are supplied at run time from `.env` (`docker run -p 8501:8501 --env-file .env ghcr.io/chrisgwtang/chicago-health-prices:latest`). Cloud deployment (Cloud Run with Secret Manager) is a next step (§12).

Runbooks: [docs/ingest_runbook.md](docs/ingest_runbook.md), [docs/ops_sql_runbook.md](docs/ops_sql_runbook.md). Data dictionaries for every table: [docs/data_dictionary/](docs/data_dictionary/).

**Cost.** Built entirely on free-trial credits: parse VMs are deleted after each run, Cloud SQL is stopped when idle, raw objects expire after 45 days, and the Snowflake warehouse auto-suspends after 60 s.

---

## 11. Repository layout

```
chicago-health-price-benchmarking/
├── infra/        GCP setup: bucket, lifecycle, service account, VM
├── ingest/       discover + land: inventory, select, streaming download (bytes, sha256)
├── parse/        tic_stream.py: streaming TiC parser, keeps SERVICE_CODES
├── tools/        parse_queue.sh (land → parse → upload), hash_tee.py, make_queues.py,
│                 manifest_to_tsv.py, tally_silver.py
├── ops_sql/      Cloud SQL: schema.sql (operational store), price_oltp_schema.sql +
│                 load_price_oltp.sql (3NF price model), audited mapping updates
├── warehouse/    Snowflake: ddl, load_release, verify, scd2_provider, employer_query,
│                 compare_releases, build_serve + verify_serve (SERVE layer),
│                 serve_role (read-only role)
├── eda/          EDA notebook, figures, findings.json
├── serving/      read-only SERVE queries shared by the app and MCP server; saved comparisons
├── app/          Streamlit app
├── mcp_server/   MCP server for Claude
├── tests/        pytest with saved fixtures
└── docs/         runbooks, data dictionaries, figures
```

---

## 12. Limitations and next steps

**Limitations**

- Two payers (UMR, BCBSIL), not the whole Chicago market; cross-insurer comparisons use only providers both publish.
- Five services; conclusions do not describe a plan's overall cost.
- Two monthly releases: UHC keeps only the current month online, so history starts with our snapshots.
- Six tiny BCBSIL HMO sub-network files list the codes but no attributable prices; excluded.
- Published rates are not patient out-of-pocket costs or employer savings.

**Next steps**

- **Monthly automation:** Cloud Scheduler → a Docker image of the parser on Cloud Run Jobs → `COPY INTO` → `verify.sql` alerts. UHC moves to quarterly publication in 2027, which the same schedule absorbs.
- **Cloud deployment:** add Deploy dev → Deploy prod (manual approval) jobs that run the published `ghcr.io` image on Cloud Run, with the read-only Snowflake credential in Secret Manager.
- **Ask Claude for everyone:** the in-app panel already calls the same read-only MCP tools as Claude Desktop; a hosted deployment would let users without Claude Desktop ask questions.
- **Parse once per price table:** fingerprint files before parsing; most employer files repeat their network's table, so most of the compute can be skipped.
- **More payers:** each new payer is a source adapter and a row in `DIM_PAYER`, not a redesign.

---

## 13. Team

<div align="center">

| Name | GitHub | LinkedIn |
|---|---|---|
| **Chaobo Bian** | [@ChaoboB](https://github.com/ChaoboB) | – |
| **Terry Hu** | [@jiacheng-terry-hu](https://github.com/jiacheng-terry-hu) | [LinkedIn](https://www.linkedin.com/in/jiacheng-terry-hu-811ba9320/) |
| **Christopher Tang** | [@ChrisgwTang](https://github.com/ChrisgwTang) | [LinkedIn](https://www.linkedin.com/in/guowen-tang0309/) |
| **Kevin Zhu** | [@Kev1nzzy](https://github.com/Kev1nzzy) | [LinkedIn](https://www.linkedin.com/in/kevin-zhu-32856b3a3) |

</div>

---

*Data: UnitedHealthcare and Blue Cross and Blue Shield of Illinois Transparency in Coverage machine-readable files; CMS NPPES (V.2, 2026-11-09). Used for non-commercial academic analysis; the publishers disclaim fitness for purposes other than regulatory compliance. Figures are published negotiated rates, not price quotes.*
