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
| source_file_id | integer | Cloud SQL `source_file.source_file_id`. Equals Snowflake `DIM_SOURCE_FILE.file_sk` for Choice-Plus_8 Nov (1); BCBSIL PPO is 16 here vs 101 in Snowflake and UHC-CHOICE-PLUS_P4 is 47 vs 102 (README §7). File 50 (Choice-Plus_8 Dec) is in Cloud SQL only |
| payer | text | `uhc` or `bcbsil` |
| silver_folder | text | Silver folder of the file |
| silver_rows / oltp_rows | integer | Rows in `rates.csv` / rows in `tic.negotiated_rate` |
| silver_sum_cents / oltp_sum_cents | integer | Sum of `negotiated_rate` × 100, rounded half up |
| match | boolean | Both rows and sums equal |

## verify_results.csv — one row per warehouse check (`warehouse/verify.sql`, README §7)

Run with Choice-Plus_8 Nov 2026 (`silver/uhc/cp8`) uploaded to `STAGING`. Screenshot: `docs/figures/verify_25_checks_*.png`.

| Column | Type | Meaning |
|---|---|---|
| id | text | Check id: A–J = 25 pass/fail checks, INFO1–9 = numbers for the README, TOTAL = checks passed |
| check_name | text | What is checked |
| expected / actual | integer | Expected value (blank for INFO) / value found |
| status | text | `PASS`, `FAIL` or `INFO` |

## nov_vs_dec_cp8.csv — one row per service + ALL (`warehouse/compare_releases.sql`, README §8.6)

Choice-Plus_8: Nov 2026 rows in MART vs the Dec 2026 file uploaded to `STAGING`, matched at the fact grain without the release; comparable prices only. Screenshot: `docs/figures/nov_vs_dec_cp8.png`.

| Column | Type | Meaning |
|---|---|---|
| billing_code | text | CPT code, or `ALL` |
| staged_rows | integer | `STG_RATES` rows (487,165 = the December file) |
| old_rows / new_rows | integer | Grain rows in November / December |
| in_both | integer | Grain rows present in both releases |
| changed / pct_changed | integer / number | Rows whose price changed / as % of `in_both` |
| went_up / went_down | integer | Changed rows priced higher / lower in December |
| median_ratio_if_changed | number | Median December ÷ November price among changed rows |
| only_old / only_new | integer | Grain rows dropped / added in December |

## mcp_compare_payers_answer.md

One recorded Claude Code answer over the MCP server (question, tool called, verbatim answer),
with the numbers checked against `SERVE.CROSS_PAYER`. Text, not a dataset.

## service_benchmark_chicago_national.csv — `SERVE.SERVICE_BENCHMARK`, professional, office and facility

One row per geography (chicago / national) × plan × service × price component × setting, from the
production SERVE build of 2026-12-11 (`verify_serve.sql` 24 / 24). Columns: GEOGRAPHY, PAYER_CODE,
PLAN_NAME, NETWORK_NAME, BILLING_CODE, PRICE_COMPONENT, SETTING, PROVIDER_GROUPS (benchmark units),
P10, MEDIAN, P90 (USD over provider groups). Used by README §8.2 / §8.4 and `eda/final_figures.py`.
