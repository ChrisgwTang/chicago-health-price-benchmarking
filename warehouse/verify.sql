-- =============================================================================
-- Warehouse verification: 25 checks on MART (gold). Read-only: changes nothing.
-- Run All in one Snowsight worksheet (warehouse HP_XS). The result is ONE table,
-- one row per check:  PASS / FAIL = automatic (25 checks)  ·  INFO = number for
-- the slides and README §7  ·  TOTAL = how many of the 25 passed.
--
--   A  source counts     the file's rates.csv rows = summary.json (total + 5 codes)
--   B  duplicates        rate_nk, provider group key, bridge key
--                        (Snowflake records PK / UNIQUE but does not enforce them)
--   C  orphans           fact -> every dimension (FKs are not enforced either)
--   D  providers / SCD2  every bridge NPI has a current version; exactly one per NPI
--   E  group size        npi_count = bridge rows for every provider group
--   F  comparability     dollar-valued types comparable, other types not
--   G  price integrity   lowest price per service x class unchanged, silver -> gold
--   H  re-runnable       one load run inserted the file's rows (re-runs inserted 0)
--   I  sanity            no negative comparable price. $0.00 is a value payers do
--                        publish (BCBSIL PPO: 198 rows from 2-3 provider groups, all
--                        5 codes); it is reported as INFO9 and SERVE drops it
--                        (negotiated_rate > 0)
--   J  dates + lineage   no filename / internal date mismatch; sha256 = download log
--
-- A, G, H and J check ONE file (the parameters below; defaults = Choice-Plus_8,
-- Nov 2026, the release traced end to end in README §7). B-F and I check the
-- whole star schema, every payer, plan and release.
--
-- A and G read the file from STAGING.STG_RATES, so before running: TRUNCATE
-- STG_RATES + STG_PROVIDER_GROUPS and upload that file's rates.csv and
-- provider_groups.csv (same steps as before load_release.sql). Nothing else is
-- read from staging; MART is not changed.
-- =============================================================================
USE WAREHOUSE HP_XS;
USE DATABASE HEALTH_PRICE;

-- ---- Parameters: the file to trace (from its summary.json / source.json) ----
SET file_sk       = 1;                -- DIM_SOURCE_FILE.file_sk (silver/uhc/cp8 = Choice-Plus_8 Nov)
SET exp_total     = 489566;           -- summary.json rows_kept
SET exp_45378     = 60922;
SET exp_70553     = 174597;
SET exp_73721     = 174596;
SET exp_80053     = 21129;
SET exp_99213     = 58322;
SET sha_prefix    = 'bf6d4111aa1c';   -- first 12 hex chars of the download-log sha256

SET plan_sk    = (SELECT plan_sk    FROM HEALTH_PRICE.MART.DIM_SOURCE_FILE WHERE file_sk = $file_sk);
SET release_sk = (SELECT release_sk FROM HEALTH_PRICE.MART.DIM_SOURCE_FILE WHERE file_sk = $file_sk);

WITH
src AS (                              -- the file's rates.csv, uploaded to staging
  SELECT billing_code, billing_class, negotiated_type, negotiated_rate
  FROM HEALTH_PRICE.STAGING.STG_RATES
  -- If warehouse/medallion.sql has been run, the bucket copy can be read instead:
  --   FROM HEALTH_PRICE.SILVER.RATES_TYPED WHERE silver_folder = 'uhc/cp8'
),

file_fact AS (                        -- the gold rows of that file
  SELECT f.*, s.billing_code
  FROM HEALTH_PRICE.MART.FACT_NEGOTIATED_RATE f
  JOIN HEALTH_PRICE.MART.DIM_SERVICE s ON s.service_sk = f.service_sk
  WHERE f.plan_sk = $plan_sk AND f.release_sk = $release_sk
),

orphans AS (                          -- one pass over the fact for all six FK checks
  SELECT COUNT_IF(s.service_sk IS NULL)                                     AS c_service,
         COUNT_IF(g.provider_group_sk IS NULL)                              AS c_group,
         COUNT_IF(p.pos_code IS NULL)                                       AS c_pos,
         COUNT_IF(pl.plan_sk IS NULL)                                       AS c_plan,
         COUNT_IF(r.release_sk IS NULL)                                     AS c_release,
         COUNT_IF(f.first_seen_file_sk IS NOT NULL AND sf.file_sk IS NULL)  AS c_file
  FROM HEALTH_PRICE.MART.FACT_NEGOTIATED_RATE f
  LEFT JOIN HEALTH_PRICE.MART.DIM_SERVICE s          ON s.service_sk = f.service_sk
  LEFT JOIN HEALTH_PRICE.MART.DIM_PROVIDER_GROUP g   ON g.provider_group_sk = f.provider_group_sk
  LEFT JOIN HEALTH_PRICE.MART.DIM_PLACE_OF_SERVICE p ON p.pos_code = f.pos_code
  LEFT JOIN HEALTH_PRICE.MART.DIM_PLAN pl            ON pl.plan_sk = f.plan_sk
  LEFT JOIN HEALTH_PRICE.MART.DIM_RELEASE r          ON r.release_sk = f.release_sk
  LEFT JOIN HEALTH_PRICE.MART.DIM_SOURCE_FILE sf     ON sf.file_sk = f.first_seen_file_sk
),

g_silver AS (
  SELECT billing_code, LOWER(billing_class) AS billing_class, MIN(negotiated_rate) AS lowest
  FROM src
  WHERE LOWER(negotiated_type) IN ('negotiated', 'fee schedule', 'derived')
  GROUP BY 1, 2
),
g_gold AS (
  SELECT billing_code, LOWER(billing_class) AS billing_class, MIN(negotiated_rate) AS lowest
  FROM file_fact WHERE is_comparable
  GROUP BY 1, 2
),

checks AS (
  SELECT 'A1' AS id, 'rates.csv rows = summary.json rows_kept' AS check_name,
         $exp_total AS expected, (SELECT COUNT(*) FROM src) AS actual
  UNION ALL SELECT 'A2', 'rows for 45378 = summary.json', $exp_45378,
         (SELECT COUNT(*) FROM src WHERE billing_code = '45378')
  UNION ALL SELECT 'A3', 'rows for 70553 = summary.json', $exp_70553,
         (SELECT COUNT(*) FROM src WHERE billing_code = '70553')
  UNION ALL SELECT 'A4', 'rows for 73721 = summary.json', $exp_73721,
         (SELECT COUNT(*) FROM src WHERE billing_code = '73721')
  UNION ALL SELECT 'A5', 'rows for 80053 = summary.json', $exp_80053,
         (SELECT COUNT(*) FROM src WHERE billing_code = '80053')
  UNION ALL SELECT 'A6', 'rows for 99213 = summary.json', $exp_99213,
         (SELECT COUNT(*) FROM src WHERE billing_code = '99213')

  UNION ALL SELECT 'B1', 'duplicate rate_nk in FACT_NEGOTIATED_RATE', 0,
         (SELECT COUNT(*) - COUNT(DISTINCT rate_nk) FROM HEALTH_PRICE.MART.FACT_NEGOTIATED_RATE)
  UNION ALL SELECT 'B2', 'duplicate provider_group_sk in DIM_PROVIDER_GROUP', 0,
         (SELECT COUNT(*) - COUNT(DISTINCT provider_group_sk) FROM HEALTH_PRICE.MART.DIM_PROVIDER_GROUP)
  UNION ALL SELECT 'B3', 'duplicate (provider_group_sk, npi) in BRIDGE', 0,
         (SELECT COUNT(*) - COUNT(DISTINCT provider_group_sk, npi) FROM HEALTH_PRICE.MART.BRIDGE_PROVIDER_GROUP)

  UNION ALL SELECT 'C1', 'fact rows with no DIM_SERVICE',          0, (SELECT c_service FROM orphans)
  UNION ALL SELECT 'C2', 'fact rows with no DIM_PROVIDER_GROUP',   0, (SELECT c_group   FROM orphans)
  UNION ALL SELECT 'C3', 'fact rows with no DIM_PLACE_OF_SERVICE', 0, (SELECT c_pos     FROM orphans)
  UNION ALL SELECT 'C4', 'fact rows with no DIM_PLAN',             0, (SELECT c_plan    FROM orphans)
  UNION ALL SELECT 'C5', 'fact rows with no DIM_RELEASE',          0, (SELECT c_release FROM orphans)
  UNION ALL SELECT 'C6', 'fact rows with no DIM_SOURCE_FILE',      0, (SELECT c_file    FROM orphans)

  UNION ALL SELECT 'D1', 'bridge NPIs with no current DIM_PROVIDER version', 0,
         (SELECT COUNT(DISTINCT b.npi) FROM HEALTH_PRICE.MART.BRIDGE_PROVIDER_GROUP b
          WHERE NOT EXISTS (SELECT 1 FROM HEALTH_PRICE.MART.DIM_PROVIDER d
                            WHERE d.npi = b.npi AND d.is_current))
  UNION ALL SELECT 'D2', 'NPIs without exactly one current version (SCD2)', 0,
         (SELECT COUNT(*) FROM (SELECT npi FROM HEALTH_PRICE.MART.DIM_PROVIDER
                                GROUP BY npi HAVING COUNT_IF(is_current) <> 1))

  UNION ALL SELECT 'E1', 'provider groups with npi_count <> bridge rows', 0,
         (SELECT COUNT(*) FROM HEALTH_PRICE.MART.DIM_PROVIDER_GROUP g
          LEFT JOIN (SELECT provider_group_sk, COUNT(*) AS n
                     FROM HEALTH_PRICE.MART.BRIDGE_PROVIDER_GROUP GROUP BY 1) b
            ON b.provider_group_sk = g.provider_group_sk
          WHERE g.npi_count <> COALESCE(b.n, 0))

  UNION ALL SELECT 'F1', 'dollar-valued rows not marked comparable', 0,
         (SELECT COUNT_IF(negotiated_type IN ('negotiated', 'fee schedule', 'derived') AND NOT is_comparable)
          FROM HEALTH_PRICE.MART.FACT_NEGOTIATED_RATE)
  UNION ALL SELECT 'F2', 'percentage / other rows marked comparable', 0,
         (SELECT COUNT_IF(negotiated_type NOT IN ('negotiated', 'fee schedule', 'derived') AND is_comparable)
          FROM HEALTH_PRICE.MART.FACT_NEGOTIATED_RATE)

  UNION ALL SELECT 'G1', 'service x class: lowest price differs silver vs gold', 0,
         (SELECT COUNT(*) FROM g_silver x
          FULL OUTER JOIN g_gold y ON y.billing_code = x.billing_code AND y.billing_class = x.billing_class
          WHERE NOT EQUAL_NULL(x.lowest, y.lowest))

  UNION ALL SELECT 'H1', 'load runs that inserted this file''s rows', 1,
         (SELECT COUNT(DISTINCT load_run_id) FROM file_fact)

  UNION ALL SELECT 'I1', 'comparable prices < 0 (negative = corrupt load)', 0,
         (SELECT COUNT_IF(is_comparable AND negotiated_rate < 0) FROM HEALTH_PRICE.MART.FACT_NEGOTIATED_RATE)

  UNION ALL SELECT 'J1', 'filename date <> internal last_updated_on', 0,
         (SELECT COUNT_IF(date_mismatch) FROM HEALTH_PRICE.MART.DIM_RELEASE WHERE release_sk = $release_sk)
  UNION ALL SELECT 'J2', 'sha256 prefix = download log', 1,
         (SELECT COUNT(*) FROM HEALTH_PRICE.MART.DIM_SOURCE_FILE
          WHERE file_sk = $file_sk AND LEFT(sha256, 12) = $sha_prefix)

  -- INFO: numbers for the slides / README (no pass/fail)
  UNION ALL SELECT 'INFO1', 'fact rows, whole warehouse', NULL,
         (SELECT COUNT(*) FROM HEALTH_PRICE.MART.FACT_NEGOTIATED_RATE)
  UNION ALL SELECT 'INFO2', 'plans x releases loaded', NULL,
         (SELECT COUNT(*) FROM (SELECT DISTINCT plan_sk, release_sk FROM HEALTH_PRICE.MART.FACT_NEGOTIATED_RATE))
  UNION ALL SELECT 'INFO3', 'fact rows, this file', NULL, (SELECT COUNT(*) FROM file_fact)
  UNION ALL SELECT 'INFO4', 'source rows collapsed into them (after POS explode + TIN split)', NULL,
         (SELECT SUM(source_row_count) FROM file_fact)
  UNION ALL SELECT 'INFO5', 'grain rows published with conflicting rates (lowest kept), this file', NULL,
         (SELECT COUNT_IF(has_rate_conflict) FROM file_fact)
  UNION ALL SELECT 'INFO6', 'not-comparable rows, this file', NULL,
         (SELECT COUNT_IF(NOT is_comparable) FROM file_fact)
  UNION ALL SELECT 'INFO7', 'distinct NPIs in the bridge', NULL,
         (SELECT COUNT(DISTINCT npi) FROM HEALTH_PRICE.MART.BRIDGE_PROVIDER_GROUP)
  UNION ALL SELECT 'INFO8', 'current Chicago NPIs (DIM_PROVIDER)', NULL,
         (SELECT COUNT(*) FROM HEALTH_PRICE.MART.DIM_PROVIDER WHERE is_current AND is_chicago)
  UNION ALL SELECT 'INFO9', 'comparable $0.00 prices as published (SERVE excludes: negotiated_rate > 0)', NULL,
         (SELECT COUNT_IF(is_comparable AND negotiated_rate = 0) FROM HEALTH_PRICE.MART.FACT_NEGOTIATED_RATE)
),

scored AS (
  SELECT id, check_name, expected, actual,
         CASE WHEN expected IS NULL THEN 'INFO'
              WHEN actual = expected THEN 'PASS'
              ELSE 'FAIL' END AS status
  FROM checks
)

SELECT id, check_name, expected, actual, status
FROM (
  SELECT * FROM scored
  UNION ALL
  SELECT 'TOTAL', 'checks passed', COUNT(*), COUNT_IF(status = 'PASS'),
         IFF(COUNT_IF(status = 'PASS') = COUNT(*), 'PASS', 'FAIL')
  FROM scored WHERE status <> 'INFO'
)
ORDER BY CASE WHEN id = 'TOTAL' THEN 3 WHEN status = 'INFO' THEN 2 ELSE 1 END,
         LENGTH(id), id;

-- Not 25 / 25? A or G = staging holds another file (or was uploaded twice); B = a file was
-- loaded twice without TRUNCATE; D = re-run scd2_provider.sql (its last query must
-- return 0 rows); H = a re-run inserted rows; J = sha256 / dates in DIM_SOURCE_FILE.
