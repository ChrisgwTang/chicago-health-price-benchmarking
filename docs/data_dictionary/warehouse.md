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
| DIM_PROVIDER_GROUP | provider_group_sk = SHA2(tin_type:tin \| sorted NPIs) | tin_type, tin (VARCHAR, keeps leading zeros), npi_count. The file's provider_group_id is file-local and is never stored |
| BRIDGE_PROVIDER_GROUP | (provider_group_sk, npi) | Group membership. Joins DIM_PROVIDER on `npi AND is_current`, never on provider_sk, so new provider versions cannot drop rates |
| DIM_SOURCE_FILE | file_sk = Cloud SQL source_file_id | payer_sk, plan_sk, release_sk, file_name, sha256 |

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
