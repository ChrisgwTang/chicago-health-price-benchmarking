# Data dictionary: Snowflake warehouse (`HEALTH_PRICE.MART`)

Built by `warehouse/ddl.sql`, loaded by `warehouse/load_release.sql` (one parsed file per run),
provider history by `warehouse/scd2_provider.sql`. Snowflake records PK/UNIQUE/FK but does not
enforce them; loads MERGE on natural keys, so re-runs insert 0 rows.

**Fact grain:** one published negotiated price per payer × plan × release × service ×
provider group (TIN + sorted NPI set) × negotiated_type × billing_class × place of service ×
modifier set. No file key in the grain: a price repeated across employer files is one row.
Plan benefit data (deductibles, copays) is out of scope.

## FACT_NEGOTIATED_RATE

| Column | Type | Meaning |
|---|---|---|
| rate_nk | VARCHAR(64) | PK. SHA2 of payer, plan, release dates, billing code type + code, provider_group_sk, negotiated_type, billing_class, pos_code, modifier_set |
| payer_sk / plan_sk / release_sk / service_sk | INTEGER | FKs to the dimensions below |
| provider_group_sk | VARCHAR(64) | FK to DIM_PROVIDER_GROUP |
| pos_code | VARCHAR | Place of service. Source lists are exploded to one row per code; `UNSPECIFIED` if none |
| negotiated_type | VARCHAR | negotiated / fee schedule / derived / percentage / per diem |
| billing_class | VARCHAR | professional / institutional |
| modifier_set | VARCHAR | Billing code modifiers, sorted and `\|`-joined; `''` if none |
| negotiation_arrangement | VARCHAR | ffs / bundle / capitation |
| negotiated_rate | NUMBER(14,4) | Dollar amount (or percent when negotiated_type = percentage). Lowest value if the source conflicts |
| is_comparable | BOOLEAN | TRUE for dollar-valued types (negotiated, fee schedule, derived). Compare only within the same billing_class |
| has_rate_conflict | BOOLEAN | Same grain published with different rates in one file |
| source_row_count | INTEGER | Source rows collapsed into this fact row |
| expiration_date | DATE | `9999-12-31` = no expiration published |
| first_seen_file_sk | INTEGER | Lineage: Cloud SQL `source_file.source_file_id` of the file that first produced the row |
| load_run_id / loaded_at | VARCHAR / TIMESTAMP_NTZ | Load audit |

## Dimensions

| Table | Key | Columns and meaning |
|---|---|---|
| DIM_PAYER | payer_sk; UNIQUE payer_code | payer_code (`uhc`, `bcbsil`), payer_name |
| DIM_PLAN | plan_sk; UNIQUE (payer_sk, plan_name) | plan_name (e.g. `Choice-Plus_8`), network_name, administrator (e.g. UMR) |
| DIM_RELEASE | release_sk; UNIQUE (payer_sk, filename_date, last_updated_on) | filename_date (from file name), last_updated_on (file header), date_mismatch (both kept, mismatch flagged) |
| DIM_SERVICE | service_sk; UNIQUE (billing_code_type, billing_code) | billing_code_type, billing_code, service_label |
| DIM_PLACE_OF_SERVICE | pos_code | pos_name, is_custom (payer custom codes such as UHC `CSTM-00`) |
| DIM_PROVIDER (SCD2) | provider_sk; UNIQUE (npi, valid_from) | npi, provider_name, entity_type, primary_taxonomy, practice_city/state/zip, is_chicago, mapping_status + mapping_version (from Cloud SQL provider_mapping), valid_from, valid_to (NULL = current), is_current |
| DIM_PROVIDER_GROUP | provider_group_sk = SHA2(tin_type:tin \| sorted NPIs) | tin_type, tin (VARCHAR, keeps leading zeros; digits only, see below), npi_count. The file's provider_group_id is file-local and is never stored |
| BRIDGE_PROVIDER_GROUP | (provider_group_sk, npi) | Group membership. Joins DIM_PROVIDER on `npi AND is_current`, never on provider_sk, so new provider versions cannot drop rates |
| DIM_SOURCE_FILE | file_sk = Cloud SQL source_file_id | payer_sk, plan_sk, release_sk, file_name, sha256 |

**TIN normalization.** Before hashing provider groups, TINs are reduced to digits only (`REGEXP_REPLACE(tin, '[^0-9]', '')` in `load_release.sql`). BCBSIL publishes EINs as `27-3338307` while UHC publishes `273338307`; without this rule the same group would get two keys across payers. The bridge join uses the same rule. Choice-Plus_8 TINs were already digits-only, so its group hashes did not change.

**Checks.** `warehouse/verify.sql` (25 checks: source counts, duplicate and orphan keys, SCD2, group size, comparability, price integrity, re-runs, negative prices, dates and sha256 lineage) and `warehouse/compare_releases.sql` (release-over-release changes at the fact grain, read-only).

## Staging (`HEALTH_PRICE.STAGING`)

| Table | Source | Notes |
|---|---|---|
| STG_RATES | parser `rates.csv` | Same column order as the CSV. Truncate before each file |
| STG_PROVIDER_GROUPS | parser `provider_groups.csv` | provider_group_id, tin_type, tin, npi |
| STG_PROVIDER_ATTRS | NPPES + Cloud SQL provider_mapping export | Input to `scd2_provider.sql` |

### STG_PROVIDER_ATTRS (written by `tools/nppes_attrs.py`)

One row per NPI that appears in our parsed provider groups. A reviewed mapping exported from Cloud SQL (`mapping_status` confirmed / corrected / excluded) overrides the NPPES row for that NPI.

| Column | Type | Meaning |
|---|---|---|
| npi | VARCHAR(10) | National Provider Identifier |
| provider_name | VARCHAR | Organization legal name (entity type 2) or "Last, First" (entity type 1) |
| entity_type | VARCHAR | `individual` or `organization` |
| primary_taxonomy | VARCHAR | Taxonomy code flagged as primary in NPPES (first listed if none flagged) |
| practice_city / practice_state | VARCHAR | Business practice location, upper case |
| practice_zip | VARCHAR(5) | First five digits of the practice location postal code |
| is_chicago | BOOLEAN | State IL and ZIP 60601–60699, or ZIP 60707 / 60827 with practice city CHICAGO (those two straddle the city line) |
| mapping_status | VARCHAR | `nppes` for unreviewed NPPES rows; otherwise the Cloud SQL `provider_mapping.mapping_status` |
| mapping_version | INTEGER | 1 for NPPES rows; otherwise Cloud SQL `provider_mapping.version` |

## Serving layer (`HEALTH_PRICE.SERVE`, platinum)

Built by `warehouse/build_serve.sql` from MART only (full rebuild with `CREATE OR REPLACE … AS SELECT`, so re-running gives the same tables), checked by `warehouse/verify_serve.sql`, read by `app/app.py` and `mcp_server/server.py` through `serving/` with the read-only role `HP_SERVE_READER` (`warehouse/serve_role.sql`).

**Benchmark price** (SERVICE_BENCHMARK, PROVIDER_LOOKUP, CROSS_PAYER): `is_comparable` AND fee-for-service AND `negotiated_rate > 0` AND `modifier_set` in `''`, `26`, `TC` (other modifiers left out), from the **latest release of each plan**. One price per provider group × plan × service × billing class × price component × setting = median over its place-of-service rows in that setting. An NPI's price = median over the provider groups (TINs) it bills under. Billing classes, price components and settings are never mixed.

**Price component and setting.** Payers label the professional / technical split of imaging differently: UHC/UMR publishes modifier `26` (read) and `TC` (scan) rows plus a no-modifier global price; BCBSIL publishes no 26/TC rows and prices the same code by place of service instead. Every price is tagged:

| setting | POS codes |
|---|---|
| office | 11 |
| facility | 19, 21, 22, 23, 24 |
| independent_lab | 81 |
| other | everything else (including `UNSPECIFIED`, `CSTM-00`) |

| price_component | Rule (first match wins) |
|---|---|
| professional_component | modifier `26` |
| technical_component | modifier `TC` |
| facility_fee | institutional claim |
| global | no modifier and the code is never split by any payer (`component_source = not_split`), or the payer splits this code with 26/TC (`modifier`) |
| professional_component | no modifier, the code is split by another payer but not this one, professional claim in a facility setting (`place_of_service`) |
| global | same, office setting (`place_of_service`) |
| unresolved | same, independent_lab / other setting: left out of every benchmark, counted in COVERAGE and SERVE_BUILD |

A code is "split" when a loaded payer publishes 26 or TC rows for at least 10 % of its prices for that code (no hard-coded CPT list); stray 26/TC rows below that share keep their modifier tag but do not change how the rest of the code is tagged. Cross-payer pairs require the same billing class, price component and setting, and never use setting `other` (it mixes payer-specific codes such as UHC `CSTM-00`, whose price tier cannot be matched across payers).

**Chicago:** a provider group is Chicago if any of its NPIs has a current `DIM_PROVIDER` version with `is_chicago = TRUE`; an NPI is Chicago if its own current version is. No Chicago rows exist until NPPES attributes are loaded (`scd2_provider.sql`); `SERVE_BUILD.chicago_available` tells the app and MCP server to fall back to national and say so.

### SERVICE_BENCHMARK — one row per geography × plan × service × billing class × price component × setting

| Column | Type | Meaning |
|---|---|---|
| geography | VARCHAR | `national` (all provider groups) or `chicago` (groups with a Chicago NPI) |
| payer_code / payer_name | VARCHAR | From DIM_PAYER |
| plan_sk / plan_name / network_name / administrator | INTEGER / VARCHAR | From DIM_PLAN |
| release_date / last_updated_on / date_mismatch | DATE / DATE / BOOLEAN | Latest release of the plan (DIM_RELEASE; release = filename date) |
| billing_code / service_label | VARCHAR | From DIM_SERVICE |
| billing_class | VARCHAR | professional / institutional |
| price_component | VARCHAR | global / professional_component / technical_component / facility_fee (rules above) |
| setting | VARCHAR | office / facility / independent_lab / other |
| component_source | VARCHAR | How the component was set: modifier / place_of_service / not_split / institutional_claim |
| provider_groups | NUMBER | Benchmark units (provider groups) behind the percentiles |
| fact_rows | NUMBER | Fact rows collapsed into those units (POS rows) |
| rate_min, p10, p25, median, p75, p90, rate_max, mean | NUMBER(…,2) | Distribution of the benchmark price over provider groups, dollars |
| p90_over_p10 | NUMBER | Spread: p90 ÷ p10 |
| built_at | TIMESTAMP_NTZ | Build time |

### PROVIDER_LOOKUP — one row per Chicago NPI × plan × service × billing class × price component × setting

| Column | Type | Meaning |
|---|---|---|
| payer_code / payer_name / plan_sk / plan_name / network_name / release_date | | As above |
| billing_code / service_label / billing_class / price_component / setting | VARCHAR | As above |
| npi, provider_name, entity_type, primary_taxonomy, practice_city, practice_zip | VARCHAR | Current DIM_PROVIDER version (NPPES or reviewed Cloud SQL mapping) |
| provider_groups | NUMBER | Provider groups (TINs) the NPI's price is taken over |
| rate / rate_min / rate_max | NUMBER(…,2) | NPI benchmark price (median over its groups), and the lowest / highest underlying fact rate |
| chicago_npi_median | NUMBER(…,2) | Median NPI price in Chicago for the same plan × service × class × component × setting |
| pct_vs_chicago_median | NUMBER | rate ÷ chicago_npi_median − 1 (−0.20 = 20 % below) |
| chicago_percentile | NUMBER | PERCENT_RANK of rate among Chicago NPIs (0 = lowest) for the same plan × service × class |
| rank_in_zip / providers_in_zip | NUMBER | RANK by rate within the same plan × service × class × ZIP (1 = lowest) and the partition size |
| built_at | TIMESTAMP_NTZ | Build time |

### CROSS_PAYER — one row per geography × service × billing class × price component × setting × (plan A, plan B) from two payers

Matched-provider comparison: only NPIs that both plans price, with the same price component and setting; setting `other` is never paired. Plan A is the payer whose `payer_code` sorts first (`bcbsil` before `uhc`), so `a_over_b` reads BCBSIL ÷ UMR. `median_of_ratios` is the headline ratio.

| Column | Type | Meaning |
|---|---|---|
| geography | VARCHAR | `national` or `chicago` (the NPI is Chicago) |
| billing_code / service_label / billing_class / price_component / setting | VARCHAR | As above; both plans' prices have the same values |
| payer_a_code, payer_a_name, plan_a_name, network_a | VARCHAR | Plan A |
| payer_b_code, payer_b_name, plan_b_name, network_b | VARCHAR | Plan B |
| shared_npis | NUMBER | NPIs priced by both plans |
| npis_a / npis_b | NUMBER | NPIs priced by each plan (same geography, service, class) |
| share_of_a_shared | NUMBER | shared_npis ÷ npis_a |
| median_a / median_b | NUMBER(…,2) | Median NPI price over the shared NPIs |
| a_over_b | NUMBER | median_a ÷ median_b |
| median_of_ratios | NUMBER | Median over shared NPIs of (price A ÷ price B) |
| share_a_cheaper / share_b_cheaper / share_same_price | NUMBER | Shares of shared NPIs; sum to 1 |
| small_sample | BOOLEAN | TRUE when shared_npis < 30: the ratio is anecdotal (app warns, MCP notes it) |
| built_at | TIMESTAMP_NTZ | Build time |

### COVERAGE — one row per plan × release (all releases)

| Column | Type | Meaning |
|---|---|---|
| payer_code, payer_name, plan_sk, plan_name, network_name, administrator | | As above |
| release_date / last_updated_on / date_mismatch | DATE / DATE / BOOLEAN | DIM_RELEASE |
| is_latest_release | BOOLEAN | TRUE for the release the benchmarks use |
| source_files / file_names | NUMBER / VARCHAR | DIM_SOURCE_FILE rows for this plan × release (lineage) |
| fact_rows / source_rows | NUMBER | Fact rows, and source rows collapsed into them |
| comparable_rows / global_comparable_rows / conflict_rows | NUMBER | Dollar-valued rows; of those with no modifier; rows with conflicting published rates |
| share_comparable / share_global_comparable / share_conflict | NUMBER | The three counts ÷ fact_rows |
| benchmark_rows / unresolved_component_rows | NUMBER | Latest release only: eligible rows used in benchmarks / imaging rows whose component cannot be told (left out) |
| other_modifier_rows | NUMBER | Latest release only: comparable rows with modifiers other than 26/TC (e.g. U1, 27, QW, GT), left out |
| provider_groups / npis | NUMBER | Distinct provider groups and NPIs priced |
| npis_with_attrs / chicago_npis | NUMBER | NPIs with NPPES attributes; of those in Chicago |
| chicago_fact_rows | NUMBER | Fact rows whose provider group has a Chicago NPI |
| built_at | TIMESTAMP_NTZ | Build time |

### RELEASE_CHANGE — one row per plan × consecutive release pair × service × billing class

Comparable fact rows matched on provider group, POS, negotiated_type and modifier_set between the previous and the current release of the same plan. Empty until a plan has two releases.

| Column | Type | Meaning |
|---|---|---|
| payer_code, plan_sk, plan_name, network_name | | As above |
| prev_release_sk / cur_release_sk, prev_release_date / cur_release_date | INTEGER / DATE | The two releases compared |
| billing_code / service_label / billing_class | VARCHAR | As above |
| prev_rows / cur_rows | NUMBER | Comparable fact rows in each release |
| matched_rows | NUMBER | Grain rows present in both |
| unchanged_rows / increased_rows / decreased_rows | NUMBER | Matched rows by direction of price change |
| added_rows / dropped_rows | NUMBER | Only in the current / only in the previous release |
| share_unchanged | NUMBER | unchanged_rows ÷ matched_rows |
| median_change_when_changed | NUMBER | Median of (new ÷ old − 1) over rows whose price changed |
| prev_median / cur_median | NUMBER(…,2) | Median price over each release's rows |
| built_at | TIMESTAMP_NTZ | Build time |

### SERVE_BUILD — one row describing the build

| Column | Type | Meaning |
|---|---|---|
| built_at | TIMESTAMP_NTZ | Build time |
| fact_rows / payers / plans / plan_releases | NUMBER | MART size at build time |
| npis_with_attrs / chicago_npis | NUMBER | Current DIM_PROVIDER versions with NPPES attributes / in Chicago |
| chicago_available | BOOLEAN | Any Chicago NPI loaded; otherwise app and MCP fall back to national with a note |
| cross_payer_available / release_change_available | BOOLEAN | CROSS_PAYER / RELEASE_CHANGE have rows |
| split_services | NUMBER | Services that at least one payer splits with 26/TC |
| unresolved_component_rows | NUMBER | Latest-release rows left out because their component is unknown |
