# Data dictionary: Cloud SQL operational store (`ops_sql/schema.sql`)

PostgreSQL 16 on Cloud SQL, database `ops`. Holds pipeline metadata and reviewed provider
mappings. Negotiated rates are not stored here; they go to Snowflake.

## source_file

One row per distinct landed file. Natural key: (`payer`, `file_key`, `sha256`). A file
listed by many employer indexes is stored once, so its bytes are counted once.

| Column | Type | Meaning |
|---|---|---|
| source_file_id | bigint, PK | Surrogate key |
| payer | text | `uhc` or `bcbsil` |
| file_key | text | URL host + path, no query string (as in the manifest) |
| file_name | text | File name without query string |
| object_uri | text | Where the file landed, e.g. `gs://<bucket>/raw/uhc/2026-11-01/<file>` |
| filename_date | text | Date prefix parsed from the file name (`YYYY-MM-DD` or `YYYY-MM`), `''` if none |
| internal_last_updated_on | text, nullable | `last_updated_on` from the file header, set after parsing (`YYYY-MM-DD`) |
| date_mismatch | boolean, generated | True when both dates are present and the internal date does not start with the filename date. Both dates are kept; neither is silently chosen |
| reported_bytes | bigint, nullable | Compressed size reported by the publisher |
| bytes | bigint | Compressed bytes actually written to GCS |
| sha256 | char(64) | Hex sha256 of the landed bytes |
| first_run_id | text | Download run that first landed this exact file |
| landed_at | timestamptz | When that download finished |
| created_at | timestamptz | When the row was loaded |

## ingestion_job

One row per file per run per stage. Natural key: (`run_id`, `stage`, `payer`, `file_key`).

| Column | Type | Meaning |
|---|---|---|
| job_id | bigint, PK | Surrogate key |
| run_id | text | Run identifier from the download log (UTC timestamp + suffix) |
| stage | text | `download` (now) or `parse` (later) |
| payer, file_key, file_name | text | As in `source_file` |
| source_file_id | bigint, FK, nullable | Landed file. Null when the download failed, or when it was skipped and the run that landed it was never loaded |
| status | text | Download: `ok`, `skipped_exists`, `size_mismatch`, `not_gzip`, `http_error`, `error` |
| http_status | integer, nullable | Final HTTP status |
| reported_bytes | bigint, nullable | Publisher-reported size |
| content_length | bigint, nullable | `Content-Length` of the response |
| bytes_written | bigint | Bytes written (existing size if skipped) |
| mb_per_s | numeric(10,2) | Throughput for `ok` rows, else 0 |
| error | text | Error message, `''` on success |
| started_at / finished_at | timestamptz | Wall-clock start and end |
| seconds | numeric(12,2) | Elapsed time |
| loaded_at | timestamptz | When the row was loaded |

## provider_mapping

One row per NPI: its reviewed identity and location. NPPES attributes are filled by the
resolution stage. Every change commits in the same transaction as a `mapping_audit_event`.

| Column | Type | Meaning |
|---|---|---|
| npi | char(10), PK | National Provider Identifier |
| entity_type | smallint, nullable | NPPES entity type: 1 individual, 2 organization |
| provider_name | text, nullable | Name from NPPES or a reviewer |
| taxonomy_code | text, nullable | Primary NPPES taxonomy code |
| practice_city / practice_state / practice_zip | text, nullable | Practice location |
| is_chicago | boolean, nullable | Whether the practice location counts as Chicago. Null until resolved |
| mapping_status | text | `unreviewed`, `confirmed`, `corrected` or `excluded` |
| version | integer | Starts at 1, +1 on every change (used for optimistic locking) |
| updated_at / updated_by | timestamptz / text | Last change and who made it |

## mapping_audit_event

Append-only history of `provider_mapping` changes.

| Column | Type | Meaning |
|---|---|---|
| event_id | bigint, PK | Surrogate key |
| npi | char(10), FK | Mapping that changed |
| action | text | `create`, `confirm`, `correct` or `exclude` |
| old_values | jsonb, nullable | Changed columns before the change (null for `create`) |
| new_values | jsonb | Changed columns after the change |
| reason | text | Why. Must not be blank (CHECK) |
| actor | text | Who made the change |
| mapping_version | integer | `provider_mapping.version` after the change |
| created_at | timestamptz | When the event was written |

## saved_comparison

Comparisons saved from the dashboard. Empty until the app exists.

| Column | Type | Meaning |
|---|---|---|
| comparison_id | bigint, PK | Surrogate key |
| name | text | User-given name |
| billing_code | text | Service compared, e.g. `70553` |
| filters | jsonb | Payers, networks, providers and other filters |
| created_by / created_at | text / timestamptz | Who saved it and when |
