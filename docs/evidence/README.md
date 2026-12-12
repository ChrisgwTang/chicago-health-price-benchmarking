# Evidence files

Small CSV/TSV outputs behind numbers quoted in README §7. Regenerate with the commands below.

## tally_silver.csv — one row per parsed file (`python tools/tally_silver.py --csv logs/tally_silver.csv`)

| Column | Type | Meaning |
|---|---|---|
| file | text | Silver folder under `gs://health-price-benchmarking-raw/silver/` (`<payer>/<file slug>`) |
| status | text | `complete` when the parser finished the whole file |
| rows_kept | integer | Rate rows kept for the 5 billing codes (`summary.json`) |
| decoded_gb | number | Decoded JSON streamed and parsed, GB |
| has_decoded_field | boolean | `summary.json` had a decoded-size field |

## compressed_bytes.tsv — one row per parsed file (loop over `silver/**/source.json`, README §7)

Two tab-separated columns, no header: silver folder, compressed bytes landed (from
`tools/hash_tee.py`), or `MISSING` for the 3 Nov UMR files landed before `source.json` existed.

## silver_oltp_reconciliation.csv — one row per file loaded into Cloud SQL

Silver side: `rates.csv` re-read from the bucket (row count, exact decimal sum). OLTP side:
`tic.negotiated_rate` grouped by `source_file_id`.

| Column | Type | Meaning |
|---|---|---|
| source_file_id | integer | Cloud SQL `source_file.source_file_id` (= Snowflake `DIM_SOURCE_FILE.file_sk`) |
| payer | text | `uhc` or `bcbsil` |
| silver_folder | text | Silver folder of the file |
| silver_rows / oltp_rows | integer | Rows in `rates.csv` / rows in `tic.negotiated_rate` |
| silver_sum_cents / oltp_sum_cents | integer | Sum of `negotiated_rate` × 100, rounded half up |
| match | boolean | Both rows and sums equal |

## mcp_compare_payers_answer.md

One recorded Claude Code answer over the MCP server (question, tool called, verbatim answer),
with the numbers checked against `SERVE.CROSS_PAYER`. Text, not a dataset.
