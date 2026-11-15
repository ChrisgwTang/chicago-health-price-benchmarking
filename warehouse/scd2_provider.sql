-- =============================================================================
-- SCD2 apply for DIM_PROVIDER from STAGING.STG_PROVIDER_ATTRS
-- (NPPES attributes + Cloud SQL provider_mapping export, one row per NPI).
-- A change in any tracked attribute closes the current version and opens a new
-- one. Rates are unaffected: the bridge joins on npi AND is_current.
-- Re-runnable: unchanged NPIs produce no new versions.
-- =============================================================================
USE WAREHOUSE HP_XS;
USE SCHEMA HEALTH_PRICE.MART;

SET ts = (SELECT CURRENT_TIMESTAMP()::TIMESTAMP_NTZ);

BEGIN TRANSACTION;

-- 1. Close current versions whose tracked attributes changed
UPDATE DIM_PROVIDER d
SET valid_to = $ts, is_current = FALSE
FROM HEALTH_PRICE.STAGING.STG_PROVIDER_ATTRS s
WHERE d.npi = s.npi
  AND d.is_current
  AND (   NOT EQUAL_NULL(d.provider_name,    s.provider_name)
       OR NOT EQUAL_NULL(d.entity_type,      s.entity_type)
       OR NOT EQUAL_NULL(d.primary_taxonomy, s.primary_taxonomy)
       OR NOT EQUAL_NULL(d.practice_city,    s.practice_city)
       OR NOT EQUAL_NULL(d.practice_state,   s.practice_state)
       OR NOT EQUAL_NULL(d.practice_zip,     s.practice_zip)
       OR NOT EQUAL_NULL(d.is_chicago,       s.is_chicago)
       OR NOT EQUAL_NULL(d.mapping_status,   s.mapping_status)
       OR NOT EQUAL_NULL(d.mapping_version,  s.mapping_version));

-- 2. Open a new current version for every staged NPI without one
INSERT INTO DIM_PROVIDER (npi, provider_name, entity_type, primary_taxonomy,
                          practice_city, practice_state, practice_zip, is_chicago,
                          mapping_status, mapping_version, valid_from, valid_to, is_current)
SELECT s.npi, s.provider_name, s.entity_type, s.primary_taxonomy,
       s.practice_city, s.practice_state, s.practice_zip, s.is_chicago,
       s.mapping_status, s.mapping_version, $ts, NULL, TRUE
FROM HEALTH_PRICE.STAGING.STG_PROVIDER_ATTRS s
WHERE NOT EXISTS (SELECT 1 FROM DIM_PROVIDER d WHERE d.npi = s.npi AND d.is_current);

COMMIT;

-- Check: exactly one current version per NPI (expect 0 rows)
SELECT npi, COUNT_IF(is_current) AS current_versions
FROM DIM_PROVIDER GROUP BY npi HAVING COUNT_IF(is_current) <> 1;
