-- =============================================================================
-- NPPES -> STG_PROVIDER_ATTRS -> DIM_PROVIDER (SCD2) -> Chicago checks
-- Input: stg_provider_attrs.csv from tools/run_nppes.sh
--        (gs://health-price-benchmarking-raw/silver/nppes/<release>/)
-- Re-runnable: staging is truncated, scd2_provider.sql only versions changes.
--
-- Order:
--   A. this file, section A (prepare staging)
--   B. load the CSV, either
--        B1 Snowsight: Data > Databases > HEALTH_PRICE > STAGING > STG_PROVIDER_ATTRS
--           > Load Data > upload stg_provider_attrs.csv, file format HP_CSV_HEADER
--        B2 or COPY INTO from the GCS stage (section B2, needs the storage integration)
--   C. run warehouse/scd2_provider.sql
--   D. this file, section D (checks; screenshot for the video)
-- =============================================================================
USE WAREHOUSE HP_XS;
USE DATABASE HEALTH_PRICE;

-- ---------------------------------------------------------------- A. prepare
CREATE FILE FORMAT IF NOT EXISTS STAGING.HP_CSV_HEADER
  TYPE = CSV SKIP_HEADER = 1 FIELD_OPTIONALLY_ENCLOSED_BY = '"'
  NULL_IF = ('') EMPTY_FIELD_AS_NULL = TRUE;

TRUNCATE TABLE STAGING.STG_PROVIDER_ATTRS;

-- ---------------------------------------------------------------- B2. optional GCS load
-- Replace <STAGE> with the external stage on gs://health-price-benchmarking-raw/
-- and <release> with the NPPES folder name, then uncomment.
-- COPY INTO STAGING.STG_PROVIDER_ATTRS
--   FROM @STAGING.<STAGE>/silver/nppes/<release>/stg_provider_attrs.csv
--   FILE_FORMAT = (FORMAT_NAME = 'STAGING.HP_CSV_HEADER')
--   ON_ERROR = ABORT_STATEMENT;

-- ---------------------------------------------------------------- staging sanity
-- Run after the load, before scd2_provider.sql
SELECT COUNT(*)                         AS staged_rows,
       COUNT(DISTINCT npi)              AS distinct_npis,      -- expect = staged_rows
       COUNT_IF(is_chicago)             AS chicago_npis,
       COUNT_IF(practice_zip IS NULL)   AS missing_zip,
       COUNT_IF(entity_type = 'organization') AS organizations
FROM STAGING.STG_PROVIDER_ATTRS;

-- ---------------------------------------------------------------- C. run scd2_provider.sql now

-- ---------------------------------------------------------------- D. checks
-- D1. Coverage: every bridged NPI should have a current version with attributes
SELECT COUNT(*)                                  AS current_npis,
       COUNT_IF(is_chicago IS NOT NULL)          AS with_nppes_attrs,
       COUNT_IF(is_chicago)                      AS chicago_npis,
       COUNT_IF(is_chicago IS NULL)              AS not_found_in_nppes,  -- deactivated / bad NPI
       ROUND(100 * COUNT_IF(is_chicago IS NOT NULL) / NULLIF(COUNT(*), 0), 2) AS pct_matched
FROM MART.DIM_PROVIDER WHERE is_current;

-- D2. SCD2 integrity: exactly one current version per NPI (expect 0 rows)
SELECT npi, COUNT_IF(is_current) AS current_versions
FROM MART.DIM_PROVIDER GROUP BY npi HAVING COUNT_IF(is_current) <> 1;

-- D3. Chicago rule spot check: Chicago NPIs outside the rule (expect 0)
SELECT COUNT(*) AS rule_violations
FROM MART.DIM_PROVIDER
WHERE is_current AND is_chicago
  AND NOT (practice_state = 'IL'
           AND (practice_zip LIKE '606%'
                OR (practice_zip IN ('60707', '60827') AND practice_city = 'CHICAGO')));

-- D4. Chicago NPIs by ZIP (top 15) and by entity type
SELECT practice_zip, COUNT(*) AS npis
FROM MART.DIM_PROVIDER WHERE is_current AND is_chicago
GROUP BY practice_zip ORDER BY npis DESC LIMIT 15;

SELECT entity_type, COUNT(*) AS npis
FROM MART.DIM_PROVIDER WHERE is_current AND is_chicago
GROUP BY entity_type ORDER BY npis DESC;

-- D5. Payoff: comparable Chicago prices per service
--     A provider group counts as Chicago if any of its current NPIs is in Chicago.
WITH chicago_groups AS (
  SELECT DISTINCT b.provider_group_sk
  FROM MART.BRIDGE_PROVIDER_GROUP b
  JOIN MART.DIM_PROVIDER p ON p.npi = b.npi AND p.is_current
  WHERE p.is_chicago
)
SELECT s.billing_code, s.service_label, f.billing_class,
       COUNT(*)                                             AS chicago_rate_rows,
       COUNT(DISTINCT f.provider_group_sk)                  AS provider_groups,
       MIN(f.negotiated_rate)                               AS min_rate,
       MEDIAN(f.negotiated_rate)                            AS median_rate,
       MAX(f.negotiated_rate)                               AS max_rate,
       ROUND(MAX(f.negotiated_rate) / NULLIF(MIN(f.negotiated_rate), 0), 1) AS max_to_min
FROM MART.FACT_NEGOTIATED_RATE f
JOIN chicago_groups g ON g.provider_group_sk = f.provider_group_sk
JOIN MART.DIM_SERVICE s ON s.service_sk = f.service_sk
WHERE f.is_comparable AND f.negotiated_rate > 0
GROUP BY 1, 2, 3
ORDER BY 1, 3;

-- D6. Filter ratio for the slides: national fact rows vs Chicago fact rows
WITH chicago_groups AS (
  SELECT DISTINCT b.provider_group_sk
  FROM MART.BRIDGE_PROVIDER_GROUP b
  JOIN MART.DIM_PROVIDER p ON p.npi = b.npi AND p.is_current
  WHERE p.is_chicago
)
SELECT COUNT(*)                                          AS all_fact_rows,
       COUNT_IF(g.provider_group_sk IS NOT NULL)          AS chicago_fact_rows,
       ROUND(100 * COUNT_IF(g.provider_group_sk IS NOT NULL) / NULLIF(COUNT(*), 0), 2) AS pct_chicago
FROM MART.FACT_NEGOTIATED_RATE f
LEFT JOIN chicago_groups g ON g.provider_group_sk = f.provider_group_sk;
