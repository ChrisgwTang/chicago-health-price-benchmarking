# Data dictionary: ingest stage

## Manifest (`manifests/<payer>_<snapshot>.csv`, also batch files in `data/batches/`)

One row per distinct downloadable file. Batch files have the same columns.

| Column | Type | Meaning |
|---|---|---|
| payer | string | Publisher: `uhc` (UnitedHealthcare/UMR) or `bcbsil` |
| file_type | string | `in-network`, `allowed-amounts`, `index` or `other`, from the file name |
| file_name | string | File name with any query string removed |
| url | string | Full download URL. BCBSIL URLs are signed and expire (`Expires=` parameter) |
| file_key | string | Stable identity: URL host + path, no query string. Used to deduplicate |
| filename_date | string | Date prefix in the file name (`YYYY-MM-DD` or `YYYY-MM`), empty if none |
| reported_bytes | integer, nullable | Compressed size reported by the publisher (UHC inventory, or BCBSIL HEAD with `--head-sizes`) |
| description | string | Publisher's description (BCBSIL TOC), empty for UHC |
| source | string | Inventory object or TOC (host + path) that listed this file first |
| ref_count | integer | Number of inventory/TOC entries pointing to this file (shared files count once) |
| snapshot_date | string (`YYYY-MM-DD`) | Date the inventory was captured |

## Download log (`logs/download_<batch>.jsonl`)

One JSON object per file per run. Re-runs append new lines.

| Field | Type | Meaning |
|---|---|---|
| run_id | string | UTC timestamp + random suffix identifying one `download` invocation |
| payer | string | As in the manifest |
| file_key | string | As in the manifest |
| file_name | string | As in the manifest |
| object_uri | string | Destination, e.g. `gs://<bucket>/raw/uhc/2026-11-01/<file>` |
| filename_date | string | As in the manifest |
| reported_bytes | integer, nullable | Size the publisher reported |
| content_length | integer, nullable | `Content-Length` header of the download response |
| bytes_written | integer | Bytes streamed into the object (existing size if skipped) |
| sha256 | string | Hex sha256 of the bytes written. Empty unless status is `ok` |
| http_status | integer, nullable | HTTP status of the final download response |
| status | string | `ok`, `skipped_exists`, `size_mismatch`, `not_gzip`, `http_error` or `error` |
| error | string | Error message, empty on success |
| started_at / finished_at | string (ISO 8601, UTC) | Wall-clock start and end |
| seconds | float | Elapsed time |
| mb_per_s | float | Throughput in MB/s (10^6 bytes) for `ok` rows, else 0 |

## Object metadata on each landed file (`raw/...`)

`sha256`, `source_file_key`, `reported_bytes`, `filename_date`, `snapshot_date`,
`downloaded_at` and `run_id`, with the same meanings as above. They are set after the
upload finishes. Partial or mismatched uploads are discarded, never left in the bucket.
