-- =============================================================================
-- Medallion layers + OLTP copy in Snowflake (ADSP 31011, Session 06 / Session 04 pattern)
--
--   BRONZE           raw parser CSVs exactly as landed, append-only, + _source_file,
--                    _source_row, _ingest_ts, _batch_id (COPY skips files already loaded)
--   SILVER           typed, one row per natural key (file + row), rule failures to quarantine
--   SILVER_ENRICHED  business entities: provider group = SHA2(TIN + sorted NPIs);
--                    provider history is MART.DIM_PROVIDER (SCD2, warehouse/scd2_provider.sql)
--   GOLD  (= MART)   star schema at a defended grain, + DIM_DATE
--   PLATINUM (= SERVE) certified views for Streamlit and MCP (warehouse/build_serve.sql)
--   OLTP             copy of the Cloud SQL 3NF tables (ops_sql/export_oltp.sh), kept next to
--                    the warehouse so every Gold number can be checked against its source
--
-- Run sections in order in one Snowsight worksheet (warehouse HP_XS, database HEALTH_PRICE).
-- Section 0 is one-time and needs ACCOUNTADMIN.
-- =============================================================================
USE WAREHOUSE HP_XS;
USE DATABASE HEALTH_PRICE;

-- -----------------------------------------------------------------------------
-- 0. One-time: Snowflake reads Cloud Storage directly (no laptop in the path)
-- -----------------------------------------------------------------------------
-- USE ROLE ACCOUNTADMIN;
-- CREATE STORAGE INTEGRATION IF NOT EXISTS GCS_HEALTH_PRICE
--   TYPE = EXTERNAL_STAGE STORAGE_PROVIDER = 'GCS' ENABLED = TRUE
--   STORAGE_ALLOWED_LOCATIONS = ('gcs://health-price-benchmarking-raw/silver/',
--                                'gcs://health-price-benchmarking-raw/oltp_export/');
-- DESC STORAGE INTEGRATION GCS_HEALTH_PRICE;
--   -> copy STORAGE_GCP_SERVICE_ACCOUNT, then in Cloud Shell:
--      gcloud storage buckets add-iam-policy-binding gs://health-price-benchmarking-raw \
--        --member="serviceAccount:<that account>" --role=roles/storage.objectViewer
-- GRANT USAGE ON INTEGRATION GCS_HEALTH_PRICE TO ROLE SYSADMIN;

CREATE SCHEMA IF NOT EXISTS BRONZE;
CREATE SCHEMA IF NOT EXISTS SILVER;
CREATE SCHEMA IF NOT EXISTS SILVER_ENRICHED;
CREATE SCHEMA IF NOT EXISTS OLTP;

CREATE STAGE IF NOT EXISTS BRONZE.SILVER_FILES
  URL = 'gcs://health-price-benchmarking-raw/silver/' STORAGE_INTEGRATION = GCS_HEALTH_PRICE;
CREATE STAGE IF NOT EXISTS OLTP.EXPORT_FILES
  URL = 'gcs://health-price-benchmarking-raw/oltp_export/' STORAGE_INTEGRATION = GCS_HEALTH_PRICE;

CREATE FILE FORMAT IF NOT EXISTS BRONZE.CSV_HEADER
  TYPE = CSV SKIP_HEADER = 1 FIELD_OPTIONALLY_ENCLOSED_BY = '"' EMPTY_FIELD_AS_NULL = TRUE;
CREATE FILE FORMAT IF NOT EXISTS OLTP.CSV_NOHEADER
  TYPE = CSV SKIP_HEADER = 0 FIELD_OPTIONALLY_ENCLOSED_BY = '"' EMPTY_FIELD_AS_NULL = TRUE NULL_IF = ('\\N', '');

-- -----------------------------------------------------------------------------
-- 1. BRONZE: exactly as landed, every column VARCHAR, ingest metadata added
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS BRONZE.RATES_RAW (
  provider_group_id VARCHAR, billing_code VARCHAR, billing_code_type VARCHAR,
  negotiation_arrangement VARCHAR, negotiated_type VARCHAR, negotiated_rate VARCHAR,
  billing_class VARCHAR, service_code VARCHAR, billing_code_modifier VARCHAR, expiration_date VARCHAR,
  _source_file VARCHAR, _source_row NUMBER, _ingest_ts TIMESTAMP_NTZ, _batch_id VARCHAR
);
CREATE TABLE IF NOT EXISTS BRONZE.PROVIDER_GROUPS_RAW (
  provider_group_id VARCHAR, tin_type VARCHAR, tin VARCHAR, npi VARCHAR,
  _source_file VARCHAR, _source_row NUMBER, _ingest_ts TIMESTAMP_NTZ, _batch_id VARCHAR
);

SET batch_id = (SELECT 'bronze-' || TO_VARCHAR(CURRENT_TIMESTAMP(), 'YYYYMMDD"T"HH24MISS'));

-- The files represented in Gold. COPY remembers what it loaded, so re-running appends nothing.
COPY INTO BRONZE.RATES_RAW
FROM (SELECT $1, $2, $3, $4, $5, $6, $7, $8, $9, $10,
             METADATA$FILENAME, METADATA$FILE_ROW_NUMBER, CURRENT_TIMESTAMP()::TIMESTAMP_NTZ, $batch_id
      FROM @BRONZE.SILVER_FILES)
PATTERN = '.*(uhc/cp8|uhc/.*choice_plus_8_in_network_rates|uhc/.*uhc_choice_plus_p4_in_network_rates|bcbsil/.*ppo_participating_provider_options_in_network_rates)/rates[.]csv'
FILE_FORMAT = (FORMAT_NAME = 'BRONZE.CSV_HEADER');

COPY INTO BRONZE.PROVIDER_GROUPS_RAW
FROM (SELECT $1, $2, $3, $4,
             METADATA$FILENAME, METADATA$FILE_ROW_NUMBER, CURRENT_TIMESTAMP()::TIMESTAMP_NTZ, $batch_id
      FROM @BRONZE.SILVER_FILES)
PATTERN = '.*(uhc/cp8|uhc/.*choice_plus_8_in_network_rates|uhc/.*uhc_choice_plus_p4_in_network_rates|bcbsil/.*ppo_participating_provider_options_in_network_rates)/provider_groups[.]csv'
FILE_FORMAT = (FORMAT_NAME = 'BRONZE.CSV_HEADER');

-- -----------------------------------------------------------------------------
-- 2. SILVER: types, one row per natural key, quality rules, quarantine
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW SILVER.RATES_TYPED AS
WITH typed AS (
  SELECT REGEXP_SUBSTR(_source_file, '^(.+)/[^/]+$', 1, 1, 'e', 1)  AS silver_folder,   -- e.g. uhc/cp8
         _source_row, _ingest_ts, _batch_id,
         TRIM(provider_group_id)                                    AS provider_group_id,
         UPPER(TRIM(billing_code_type))                             AS billing_code_type,
         TRIM(billing_code)                                         AS billing_code,
         LOWER(TRIM(negotiation_arrangement))                       AS negotiation_arrangement,
         LOWER(TRIM(negotiated_type))                               AS negotiated_type,
         TRY_TO_NUMBER(negotiated_rate, 14, 4)                      AS negotiated_rate,
         negotiated_rate                                            AS negotiated_rate_raw,
         LOWER(TRIM(billing_class))                                 AS billing_class,
         NULLIF(TRIM(service_code), '')                             AS service_code,
         NULLIF(TRIM(billing_code_modifier), '')                    AS billing_code_modifier,
         TRY_TO_DATE(expiration_date)                               AS expiration_date
  FROM BRONZE.RATES_RAW
)
SELECT * FROM typed
QUALIFY ROW_NUMBER() OVER (PARTITION BY silver_folder, _source_row ORDER BY _ingest_ts DESC) = 1;

CREATE OR REPLACE VIEW SILVER.PROVIDER_GROUPS_TYPED AS
SELECT REGEXP_SUBSTR(_source_file, '^(.+)/[^/]+$', 1, 1, 'e', 1)    AS silver_folder,
       TRIM(provider_group_id)                                      AS provider_group_id,
       LOWER(TRIM(tin_type))                                        AS tin_type,
       REGEXP_REPLACE(TRIM(tin), '[^0-9]', '')                      AS tin,          -- 01-0636277 -> 010636277
       TRIM(npi)                                                    AS npi,
       MAX(_ingest_ts)                                              AS _ingest_ts
FROM BRONZE.PROVIDER_GROUPS_RAW
GROUP BY 1, 2, 3, 4, 5;                                                            -- one row per natural key

CREATE OR REPLACE TABLE SILVER.RATES_QUARANTINE AS
SELECT r.*,
       CASE WHEN r.negotiated_rate IS NULL                            THEN 'rate is not a number'
            WHEN r.negotiated_rate < 0                                THEN 'negative rate'
            WHEN COALESCE(r.billing_class, '') NOT IN ('professional', 'institutional') THEN 'unknown billing_class'
            WHEN COALESCE(r.billing_code_type, '') NOT IN ('CPT', 'HCPCS') THEN 'unknown billing_code_type'
            WHEN g.provider_group_id IS NULL                          THEN 'provider group not in file'
       END AS reason
FROM SILVER.RATES_TYPED r
LEFT JOIN (SELECT DISTINCT silver_folder, provider_group_id FROM SILVER.PROVIDER_GROUPS_TYPED) g
  ON g.silver_folder = r.silver_folder AND g.provider_group_id = r.provider_group_id
WHERE r.negotiated_rate IS NULL OR r.negotiated_rate < 0
   OR COALESCE(r.billing_class, '') NOT IN ('professional', 'institutional')
   OR COALESCE(r.billing_code_type, '') NOT IN ('CPT', 'HCPCS')
   OR g.provider_group_id IS NULL;

CREATE OR REPLACE TABLE SILVER.RATES AS
SELECT r.* EXCLUDE (negotiated_rate_raw),
       r.negotiated_type IN ('negotiated', 'fee schedule', 'derived') AS is_comparable
FROM SILVER.RATES_TYPED r
WHERE NOT EXISTS (SELECT 1 FROM SILVER.RATES_QUARANTINE q
                  WHERE q.silver_folder = r.silver_folder AND q._source_row = r._source_row);

CREATE OR REPLACE TABLE SILVER.PROVIDER_GROUPS_QUARANTINE AS
SELECT *, CASE WHEN npi IS NOT NULL AND NOT REGEXP_LIKE(npi, '[0-9]{10}') THEN 'invalid NPI'
               WHEN tin = '' THEN 'missing TIN' END AS reason
FROM SILVER.PROVIDER_GROUPS_TYPED
WHERE (npi IS NOT NULL AND NOT REGEXP_LIKE(npi, '[0-9]{10}')) OR tin = '';

CREATE OR REPLACE TABLE SILVER.PROVIDER_GROUPS AS
SELECT p.* FROM SILVER.PROVIDER_GROUPS_TYPED p
WHERE NOT ((p.npi IS NOT NULL AND NOT REGEXP_LIKE(p.npi, '[0-9]{10}')) OR p.tin = '');

-- -----------------------------------------------------------------------------
-- 3. SILVER_ENRICHED: provider groups resolved across files (the Gold join key)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE TABLE SILVER_ENRICHED.PROVIDER_GROUP_MAP AS
SELECT silver_folder, provider_group_id, tin_type, tin,
       SHA2(tin_type || ':' || tin || '|' || LISTAGG(DISTINCT npi, ',') WITHIN GROUP (ORDER BY npi), 256)
         AS provider_group_sk,
       COUNT(DISTINCT npi) AS npi_count
FROM SILVER.PROVIDER_GROUPS
WHERE npi IS NOT NULL
GROUP BY silver_folder, provider_group_id, tin_type, tin;

-- Provider history (SCD2) lives in MART.DIM_PROVIDER; expose it in this layer by name.
CREATE OR REPLACE VIEW SILVER_ENRICHED.PROVIDER_HISTORY AS
SELECT npi, provider_name, entity_type, primary_taxonomy, practice_city, practice_state, practice_zip,
       is_chicago, mapping_status, mapping_version, valid_from, valid_to, is_current
FROM MART.DIM_PROVIDER;

-- -----------------------------------------------------------------------------
-- 4. GOLD: the date dimension (one row per day, plus the 'no expiration' sentinel)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE TABLE MART.DIM_DATE AS
WITH d AS (
  SELECT DATEADD(day, ROW_NUMBER() OVER (ORDER BY SEQ4()) - 1, '2025-01-01'::DATE) AS full_date
  FROM TABLE(GENERATOR(ROWCOUNT => 1096))                                            -- 2025-2027
)
SELECT TO_NUMBER(TO_CHAR(full_date, 'YYYYMMDD')) AS date_key, full_date,
       YEAR(full_date) AS year, QUARTER(full_date) AS quarter, MONTH(full_date) AS month,
       TO_CHAR(full_date, 'YYYY-MM') AS year_month, MONTHNAME(full_date) AS month_name,
       DAYOFWEEKISO(full_date) AS day_of_week, full_date = LAST_DAY(full_date) AS is_month_end,
       FALSE AS is_sentinel
FROM d
UNION ALL
SELECT 99991231, '9999-12-31'::DATE, 9999, 4, 12, '9999-12', 'Dec', 5, TRUE, TRUE;   -- published as "no expiration"

ALTER TABLE MART.DIM_RELEASE ADD COLUMN IF NOT EXISTS filename_date_key INTEGER;
ALTER TABLE MART.DIM_RELEASE ADD COLUMN IF NOT EXISTS last_updated_on_key INTEGER;
UPDATE MART.DIM_RELEASE
SET filename_date_key   = TO_NUMBER(TO_CHAR(filename_date, 'YYYYMMDD')),
    last_updated_on_key = TO_NUMBER(TO_CHAR(last_updated_on, 'YYYYMMDD'));

-- -----------------------------------------------------------------------------
-- 5. OLTP copy (from ops_sql/export_oltp.sh, folder oltp_export/<date>/)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE TABLE OLTP.SOURCE_FILE (
  source_file_id NUMBER, payer VARCHAR, file_key VARCHAR, file_name VARCHAR, object_uri VARCHAR,
  filename_date VARCHAR, internal_last_updated_on VARCHAR, date_mismatch BOOLEAN,
  reported_bytes NUMBER, bytes NUMBER, sha256 VARCHAR, first_run_id VARCHAR,
  landed_at VARCHAR, created_at VARCHAR, plan_id NUMBER, silver_uri VARCHAR);
CREATE OR REPLACE TABLE OLTP.PLAN (plan_id NUMBER, payer VARCHAR, plan_name VARCHAR, network_name VARCHAR);
CREATE OR REPLACE TABLE OLTP.BILLING_CODE (billing_code_type VARCHAR, billing_code VARCHAR, description VARCHAR);
CREATE OR REPLACE TABLE OLTP.PROVIDER_GROUP (source_file_id NUMBER, provider_group_id VARCHAR);
CREATE OR REPLACE TABLE OLTP.PROVIDER_GROUP_MEMBER (
  source_file_id NUMBER, provider_group_id VARCHAR, tin_type VARCHAR, tin VARCHAR, npi VARCHAR);
CREATE OR REPLACE TABLE OLTP.NEGOTIATED_RATE (
  rate_id NUMBER, source_file_id NUMBER, source_row NUMBER, provider_group_id VARCHAR,
  billing_code_type VARCHAR, billing_code VARCHAR, negotiation_arrangement VARCHAR,
  negotiated_type VARCHAR, negotiated_rate NUMBER(14, 4), billing_class VARCHAR, expiration_date DATE);
CREATE OR REPLACE TABLE OLTP.NEGOTIATED_RATE_POS (rate_id NUMBER, pos_code VARCHAR);
CREATE OR REPLACE TABLE OLTP.NEGOTIATED_RATE_MODIFIER (rate_id NUMBER, modifier VARCHAR);

-- If export_oltp.sh printed a different date, replace 2026-12-11 below.
COPY INTO OLTP.SOURCE_FILE FROM @OLTP.EXPORT_FILES/2026-12-11/source_file.csv FILE_FORMAT = (FORMAT_NAME = 'OLTP.CSV_NOHEADER') FORCE = TRUE;
COPY INTO OLTP.PLAN FROM @OLTP.EXPORT_FILES/2026-12-11/plan.csv FILE_FORMAT = (FORMAT_NAME = 'OLTP.CSV_NOHEADER') FORCE = TRUE;
COPY INTO OLTP.BILLING_CODE FROM @OLTP.EXPORT_FILES/2026-12-11/billing_code.csv FILE_FORMAT = (FORMAT_NAME = 'OLTP.CSV_NOHEADER') FORCE = TRUE;
COPY INTO OLTP.PROVIDER_GROUP FROM @OLTP.EXPORT_FILES/2026-12-11/provider_group.csv FILE_FORMAT = (FORMAT_NAME = 'OLTP.CSV_NOHEADER') FORCE = TRUE;
COPY INTO OLTP.PROVIDER_GROUP_MEMBER FROM @OLTP.EXPORT_FILES/2026-12-11/provider_group_member.csv FILE_FORMAT = (FORMAT_NAME = 'OLTP.CSV_NOHEADER') FORCE = TRUE;
COPY INTO OLTP.NEGOTIATED_RATE FROM @OLTP.EXPORT_FILES/2026-12-11/negotiated_rate.csv FILE_FORMAT = (FORMAT_NAME = 'OLTP.CSV_NOHEADER') FORCE = TRUE;
COPY INTO OLTP.NEGOTIATED_RATE_POS FROM @OLTP.EXPORT_FILES/2026-12-11/negotiated_rate_pos.csv FILE_FORMAT = (FORMAT_NAME = 'OLTP.CSV_NOHEADER') FORCE = TRUE;
COPY INTO OLTP.NEGOTIATED_RATE_MODIFIER FROM @OLTP.EXPORT_FILES/2026-12-11/negotiated_rate_modifier.csv FILE_FORMAT = (FORMAT_NAME = 'OLTP.CSV_NOHEADER') FORCE = TRUE;

-- -----------------------------------------------------------------------------
-- 6. Prove it: the same numbers from the OLTP copy and from the warehouse, per file
--    (rows, total dollars, rows after the POS explode, lowest price per service x class)
-- -----------------------------------------------------------------------------
WITH files AS (
  SELECT f.source_file_id, REGEXP_SUBSTR(f.silver_uri, 'silver/(.+)/$', 1, 1, 'e', 1) AS silver_folder,
         p.network_name || ' ' || f.filename_date AS label
  FROM OLTP.SOURCE_FILE f JOIN OLTP.PLAN p ON p.plan_id = f.plan_id
  WHERE EXISTS (SELECT 1 FROM OLTP.NEGOTIATED_RATE r WHERE r.source_file_id = f.source_file_id)
),
oltp AS (
  SELECT r.source_file_id, COUNT(*) AS rate_rows, SUM(r.negotiated_rate) AS dollars
  FROM OLTP.NEGOTIATED_RATE r GROUP BY 1
),
oltp_pos AS (
  SELECT r.source_file_id, COUNT(*) AS pos_rows
  FROM OLTP.NEGOTIATED_RATE r JOIN OLTP.NEGOTIATED_RATE_POS p ON p.rate_id = r.rate_id GROUP BY 1
),
silver AS (
  SELECT silver_folder, COUNT(*) AS rate_rows, SUM(negotiated_rate) AS dollars FROM SILVER.RATES_TYPED GROUP BY 1
),
silver_pos AS (
  SELECT r.silver_folder, COUNT(DISTINCT r._source_row, TRIM(p.value::VARCHAR)) AS pos_rows
  FROM SILVER.RATES_TYPED r,
       LATERAL SPLIT_TO_TABLE(REGEXP_REPLACE(COALESCE(r.service_code, ''), '[;,| ]+', '|'), '|') p
  WHERE TRIM(p.value::VARCHAR) <> ''
  GROUP BY 1
),
oltp_min AS (
  SELECT source_file_id, billing_code, billing_class, MIN(negotiated_rate) AS lowest
  FROM OLTP.NEGOTIATED_RATE
  WHERE negotiated_type IN ('negotiated', 'fee schedule', 'derived') GROUP BY 1, 2, 3
),
gold_min AS (
  SELECT f.first_seen_file_sk AS source_file_id, s.billing_code, f.billing_class, MIN(f.negotiated_rate) AS lowest
  FROM MART.FACT_NEGOTIATED_RATE f JOIN MART.DIM_SERVICE s ON s.service_sk = f.service_sk
  WHERE f.is_comparable GROUP BY 1, 2, 3
)
SELECT x.label, 'rate rows'                     AS check_name, o.rate_rows AS oltp, s.rate_rows AS warehouse,
       IFF(o.rate_rows = s.rate_rows, 'MATCH', 'DIFF') AS result
FROM files x JOIN oltp o USING (source_file_id) LEFT JOIN silver s USING (silver_folder)
UNION ALL
SELECT x.label, 'total dollars', ROUND(o.dollars, 2), ROUND(s.dollars, 2),
       IFF(ROUND(o.dollars, 2) = ROUND(s.dollars, 2), 'MATCH', 'DIFF')
FROM files x JOIN oltp o USING (source_file_id) LEFT JOIN silver s USING (silver_folder)
UNION ALL
SELECT x.label, 'rows after POS explode', o.pos_rows, s.pos_rows, IFF(o.pos_rows = s.pos_rows, 'MATCH', 'DIFF')
FROM files x JOIN oltp_pos o USING (source_file_id) LEFT JOIN silver_pos s USING (silver_folder)
UNION ALL
SELECT x.label, 'service x class: lowest price equal in Gold',
       COUNT(*), COUNT_IF(g.lowest IS NOT NULL AND g.lowest = o.lowest),
       IFF(COUNT(*) = COUNT_IF(g.lowest = o.lowest), 'MATCH', 'DIFF')
FROM files x JOIN oltp_min o USING (source_file_id)
LEFT JOIN gold_min g ON g.source_file_id = o.source_file_id AND g.billing_code = o.billing_code
                    AND g.billing_class = o.billing_class
GROUP BY x.label
ORDER BY 1, 2;

-- Layer row counts (one screenshot for the slides)
SELECT 'BRONZE.RATES_RAW' AS layer_table, COUNT(*) AS n FROM BRONZE.RATES_RAW
UNION ALL SELECT 'SILVER.RATES', COUNT(*) FROM SILVER.RATES
UNION ALL SELECT 'SILVER.RATES_QUARANTINE', COUNT(*) FROM SILVER.RATES_QUARANTINE
UNION ALL SELECT 'SILVER.PROVIDER_GROUPS', COUNT(*) FROM SILVER.PROVIDER_GROUPS
UNION ALL SELECT 'SILVER.PROVIDER_GROUPS_QUARANTINE', COUNT(*) FROM SILVER.PROVIDER_GROUPS_QUARANTINE
UNION ALL SELECT 'SILVER_ENRICHED.PROVIDER_GROUP_MAP', COUNT(*) FROM SILVER_ENRICHED.PROVIDER_GROUP_MAP
UNION ALL SELECT 'SILVER_ENRICHED.PROVIDER_HISTORY (SCD2 rows)', COUNT(*) FROM SILVER_ENRICHED.PROVIDER_HISTORY
UNION ALL SELECT 'MART.FACT_NEGOTIATED_RATE', COUNT(*) FROM MART.FACT_NEGOTIATED_RATE
UNION ALL SELECT 'MART.DIM_DATE', COUNT(*) FROM MART.DIM_DATE
UNION ALL SELECT 'OLTP.NEGOTIATED_RATE', COUNT(*) FROM OLTP.NEGOTIATED_RATE
ORDER BY 1;
