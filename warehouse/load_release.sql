-- =============================================================================
-- Load one parsed file (STAGING.STG_RATES + STG_PROVIDER_GROUPS) into the mart.
-- Re-runnable: every step MERGEs / inserts-if-missing on natural keys, so a
-- second run inserts 0 rows. Ends with a source-to-warehouse reconciliation.
--
-- Before running: TRUNCATE both staging tables, then upload rates.csv and
-- provider_groups.csv for ONE file, then edit the variables below.
-- =============================================================================
USE WAREHOUSE HP_XS;
USE DATABASE HEALTH_PRICE;

-- File context (the parser CSVs do not carry payer / plan / release)
SET payer_code      = 'uhc';
SET payer_name      = 'UnitedHealthcare';
SET plan_name       = 'Choice-Plus_8';
SET network_name    = 'Choice Plus';
SET administrator   = 'UMR';
SET filename_date   = '2026-11-01';
SET last_updated_on = '2026-11-01';        -- summary.json last_updated_on
SET source_file_id  = 1;                   -- Cloud SQL source_file.source_file_id
SET file_name       = '2026-11-01_UMR_Third-Party-Administrator_Choice-Plus_8_in-network-rates.json.gz';
SET sha256          = 'bf6d4111aa1c5885b9c46955e390e6fa7c64afceb2e6152bd9845f58483e35cf';
SET load_run_id     = (SELECT $payer_code || '-' || $plan_name || '-' || TO_VARCHAR(CURRENT_TIMESTAMP(), 'YYYYMMDD"T"HH24MISS'));

-- -----------------------------------------------------------------------------
-- 1. Small dimensions
-- -----------------------------------------------------------------------------
MERGE INTO MART.DIM_PAYER t
USING (SELECT $payer_code AS payer_code, $payer_name AS payer_name) s
ON t.payer_code = s.payer_code
WHEN NOT MATCHED THEN INSERT (payer_code, payer_name) VALUES (s.payer_code, s.payer_name);

SET payer_sk = (SELECT payer_sk FROM MART.DIM_PAYER WHERE payer_code = $payer_code);

MERGE INTO MART.DIM_PLAN t
USING (SELECT $payer_sk AS payer_sk, $plan_name AS plan_name,
              $network_name AS network_name, $administrator AS administrator) s
ON t.payer_sk = s.payer_sk AND t.plan_name = s.plan_name
WHEN NOT MATCHED THEN INSERT (payer_sk, plan_name, network_name, administrator)
  VALUES (s.payer_sk, s.plan_name, s.network_name, s.administrator);

SET plan_sk = (SELECT plan_sk FROM MART.DIM_PLAN
               WHERE payer_sk = $payer_sk AND plan_name = $plan_name);

MERGE INTO MART.DIM_RELEASE t
USING (SELECT $payer_sk AS payer_sk,
              TO_DATE($filename_date) AS filename_date,
              TO_DATE($last_updated_on) AS last_updated_on) s
ON t.payer_sk = s.payer_sk AND t.filename_date = s.filename_date
   AND t.last_updated_on = s.last_updated_on
WHEN NOT MATCHED THEN INSERT (payer_sk, filename_date, last_updated_on, date_mismatch)
  VALUES (s.payer_sk, s.filename_date, s.last_updated_on, s.filename_date <> s.last_updated_on);

SET release_sk = (SELECT release_sk FROM MART.DIM_RELEASE
                  WHERE payer_sk = $payer_sk
                    AND filename_date = TO_DATE($filename_date)
                    AND last_updated_on = TO_DATE($last_updated_on));

MERGE INTO MART.DIM_SOURCE_FILE t
USING (SELECT $source_file_id AS file_sk) s
ON t.file_sk = s.file_sk
WHEN NOT MATCHED THEN INSERT (file_sk, payer_sk, plan_sk, release_sk, file_name, sha256)
  VALUES ($source_file_id, $payer_sk, $plan_sk, $release_sk, $file_name, $sha256);

MERGE INTO MART.DIM_SERVICE t
USING (SELECT DISTINCT billing_code_type, billing_code FROM STAGING.STG_RATES) s
ON t.billing_code_type = s.billing_code_type AND t.billing_code = s.billing_code
WHEN NOT MATCHED THEN INSERT (billing_code_type, billing_code)
  VALUES (s.billing_code_type, s.billing_code);

-- -----------------------------------------------------------------------------
-- 2. Explode place of service, normalise modifiers
-- -----------------------------------------------------------------------------
CREATE OR REPLACE TEMPORARY TABLE STAGING.TMP_RATES_EXPLODED AS
SELECT r.provider_group_id, r.billing_code_type, r.billing_code,
       r.negotiation_arrangement, r.negotiated_type, r.negotiated_rate, r.billing_class,
       TRIM(pos.value::VARCHAR) AS pos_code,
       COALESCE(ARRAY_TO_STRING(ARRAY_SORT(SPLIT(
         NULLIF(REGEXP_REPLACE(TRIM(r.billing_code_modifier), '[;,| ]+', '|'), ''), '|')), '|'), '')
         AS modifier_set,
       TRY_TO_DATE(r.expiration_date) AS expiration_date
FROM STAGING.STG_RATES r,
     LATERAL SPLIT_TO_TABLE(
       COALESCE(NULLIF(REGEXP_REPLACE(TRIM(r.service_code), '[;,| ]+', '|'), ''), 'UNSPECIFIED'),
       '|') pos
WHERE TRIM(pos.value::VARCHAR) <> '';

MERGE INTO MART.DIM_PLACE_OF_SERVICE t
USING (SELECT DISTINCT pos_code FROM STAGING.TMP_RATES_EXPLODED) s
ON t.pos_code = s.pos_code
WHEN NOT MATCHED THEN INSERT (pos_code, is_custom)
  VALUES (s.pos_code, NOT REGEXP_LIKE(s.pos_code, '[0-9]{2}'));

-- -----------------------------------------------------------------------------
-- 3. Provider groups: file-local id -> hash(TIN + sorted NPIs)
--    One file-local id can contain several TINs, so the map can be 1:many.
--    TINs are normalised to digits only: BCBSIL writes EINs as '27-3338307',
--    UHC as '273338307'. Without this the same group hashes differently per payer.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE TEMPORARY TABLE STAGING.TMP_GROUP_MAP AS
SELECT provider_group_id,
       LOWER(tin_type) AS tin_type,
       REGEXP_REPLACE(tin, '[^0-9]', '') AS tin,
       SHA2(LOWER(tin_type) || ':' || REGEXP_REPLACE(tin, '[^0-9]', '') || '|' ||
            LISTAGG(DISTINCT npi, ',') WITHIN GROUP (ORDER BY npi), 256) AS provider_group_sk,
       COUNT(DISTINCT npi) AS npi_count
FROM STAGING.STG_PROVIDER_GROUPS
WHERE npi IS NOT NULL
GROUP BY provider_group_id, LOWER(tin_type), REGEXP_REPLACE(tin, '[^0-9]', '');

MERGE INTO MART.DIM_PROVIDER_GROUP t
USING (SELECT DISTINCT provider_group_sk, tin_type, tin, npi_count FROM STAGING.TMP_GROUP_MAP) s
ON t.provider_group_sk = s.provider_group_sk
WHEN NOT MATCHED THEN INSERT (provider_group_sk, tin_type, tin, npi_count)
  VALUES (s.provider_group_sk, s.tin_type, s.tin, s.npi_count);

MERGE INTO MART.BRIDGE_PROVIDER_GROUP t
USING (SELECT DISTINCT m.provider_group_sk, g.npi
       FROM STAGING.TMP_GROUP_MAP m
       JOIN STAGING.STG_PROVIDER_GROUPS g
         ON g.provider_group_id = m.provider_group_id
        AND LOWER(g.tin_type) = m.tin_type AND REGEXP_REPLACE(g.tin, '[^0-9]', '') = m.tin
       WHERE g.npi IS NOT NULL) s
ON t.provider_group_sk = s.provider_group_sk AND t.npi = s.npi
WHEN NOT MATCHED THEN INSERT (provider_group_sk, npi) VALUES (s.provider_group_sk, s.npi);

-- Placeholder current version for NPIs not seen before; attributes arrive via
-- scd2_provider.sql (NPPES + Cloud SQL mapping), which versions them.
INSERT INTO MART.DIM_PROVIDER (npi, mapping_status, valid_from, valid_to, is_current)
SELECT DISTINCT b.npi, 'unreviewed', CURRENT_TIMESTAMP()::TIMESTAMP_NTZ, NULL, TRUE
FROM MART.BRIDGE_PROVIDER_GROUP b
WHERE NOT EXISTS (SELECT 1 FROM MART.DIM_PROVIDER d WHERE d.npi = b.npi);

-- -----------------------------------------------------------------------------
-- 4. Fact: collapse to the grain, then insert only new natural keys
-- -----------------------------------------------------------------------------
CREATE OR REPLACE TEMPORARY TABLE STAGING.TMP_FACT AS
SELECT
  SHA2(CONCAT_WS('|', $payer_code, $plan_name, $filename_date, $last_updated_on,
                 e.billing_code_type, e.billing_code, m.provider_group_sk,
                 e.negotiated_type, e.billing_class, e.pos_code, e.modifier_set), 256) AS rate_nk,
  s.service_sk,
  m.provider_group_sk,
  e.pos_code,
  e.negotiated_type,
  e.billing_class,
  e.modifier_set,
  ANY_VALUE(e.negotiation_arrangement)    AS negotiation_arrangement,
  MIN(e.negotiated_rate)                  AS negotiated_rate,
  MIN(e.negotiated_rate) <> MAX(e.negotiated_rate) AS has_rate_conflict,
  COUNT(*)                                AS source_row_count,
  MAX(e.expiration_date)                  AS expiration_date
FROM STAGING.TMP_RATES_EXPLODED e
JOIN STAGING.TMP_GROUP_MAP m ON m.provider_group_id = e.provider_group_id
JOIN MART.DIM_SERVICE s
  ON s.billing_code_type = e.billing_code_type AND s.billing_code = e.billing_code
GROUP BY 1, 2, 3, 4, 5, 6, 7;

MERGE INTO MART.FACT_NEGOTIATED_RATE t
USING STAGING.TMP_FACT s
ON t.rate_nk = s.rate_nk
WHEN NOT MATCHED THEN INSERT (
  rate_nk, payer_sk, plan_sk, release_sk, service_sk, provider_group_sk, pos_code,
  negotiated_type, billing_class, modifier_set, negotiation_arrangement, negotiated_rate,
  is_comparable, has_rate_conflict, source_row_count, expiration_date,
  first_seen_file_sk, load_run_id)
VALUES (
  s.rate_nk, $payer_sk, $plan_sk, $release_sk, s.service_sk, s.provider_group_sk, s.pos_code,
  s.negotiated_type, s.billing_class, s.modifier_set, s.negotiation_arrangement, s.negotiated_rate,
  s.negotiated_type IN ('negotiated', 'fee schedule', 'derived'), s.has_rate_conflict, s.source_row_count, s.expiration_date,
  $source_file_id, $load_run_id);

-- -----------------------------------------------------------------------------
-- 5. Reconciliation: source -> warehouse (screenshot for slides 3/7)
--    Expected from summary.json: 489,566 staged rate rows, 0 unresolved.
-- -----------------------------------------------------------------------------
SELECT '1 staged rate rows (= summary.json rows_kept)' AS check_name, COUNT(*) AS n FROM STAGING.STG_RATES
UNION ALL SELECT '2 rows after POS explode', COUNT(*) FROM STAGING.TMP_RATES_EXPLODED
UNION ALL SELECT '3 rate rows with no provider group (expect 0)', COUNT(*)
  FROM STAGING.STG_RATES r
  WHERE NOT EXISTS (SELECT 1 FROM STAGING.TMP_GROUP_MAP m WHERE m.provider_group_id = r.provider_group_id)
UNION ALL SELECT '4 rows after group resolution (TIN split)', SUM(source_row_count) FROM STAGING.TMP_FACT
UNION ALL SELECT '5 distinct grain rows (dedup)', COUNT(*) FROM STAGING.TMP_FACT
UNION ALL SELECT '6 fact rows for this plan + release', COUNT(*)
  FROM MART.FACT_NEGOTIATED_RATE WHERE plan_sk = $plan_sk AND release_sk = $release_sk
UNION ALL SELECT '7 grain rows with conflicting rates', COUNT_IF(has_rate_conflict) FROM STAGING.TMP_FACT
UNION ALL SELECT '8 distinct provider groups (TIN + NPI set)', COUNT(DISTINCT provider_group_sk) FROM STAGING.TMP_GROUP_MAP
UNION ALL SELECT '9 distinct NPIs in bridge', COUNT(DISTINCT npi) FROM MART.BRIDGE_PROVIDER_GROUP
ORDER BY check_name;

-- Per-code check against summary.json rows_by_code
SELECT billing_code, COUNT(*) AS staged_rows
FROM STAGING.STG_RATES GROUP BY billing_code ORDER BY billing_code;
