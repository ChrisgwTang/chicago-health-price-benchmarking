-- =============================================================================
-- Release-over-release price changes for one plan (README §8.6).
-- Read-only: changes nothing in MART or SERVE, so the SERVE layer and every number
-- built on it stay as they are.
--
-- Old release = the plan's rows already in MART (gold).
-- New release = the newer file uploaded to STAGING (STG_RATES + STG_PROVIDER_GROUPS),
--               taken to the same grain with the SAME rules as load_release.sql
--               (POS explode, sorted modifier set, TIN digits + sorted NPIs -> group hash,
--               lowest rate per grain row), without loading anything into MART.
-- Compared at the fact grain minus the release: service x provider group x place of
-- service x negotiated_type x billing_class x modifier set. Comparable (dollar) rows only.
--
-- SELF-TEST FIRST: with the November file itself in staging (silver/uhc/cp8, 489,566
-- rows), every row must show changed = 0, only_old = 0, only_new = 0.
-- Then TRUNCATE staging, upload the December file
-- (silver/uhc/2026_12_01_umr_third_party_administrator_choice_plus_8_in_network_rates,
-- 487,165 rows) and re-run. The staged_rows column shows which file was compared.
--
-- Run All in one Snowsight worksheet (warehouse HP_XS). Result: one row per service + ALL.
-- =============================================================================
USE WAREHOUSE HP_XS;
USE DATABASE HEALTH_PRICE;

SET old_file_sk = 1;                  -- Choice-Plus_8, Nov 2026 (DIM_SOURCE_FILE.file_sk)

SET plan_sk        = (SELECT plan_sk    FROM HEALTH_PRICE.MART.DIM_SOURCE_FILE WHERE file_sk = $old_file_sk);
SET old_release_sk = (SELECT release_sk FROM HEALTH_PRICE.MART.DIM_SOURCE_FILE WHERE file_sk = $old_file_sk);

WITH
new_rates AS (
  SELECT provider_group_id, billing_code_type, billing_code, negotiated_type,
         negotiated_rate, billing_class, service_code, billing_code_modifier
  FROM HEALTH_PRICE.STAGING.STG_RATES
),
new_groups AS (
  SELECT provider_group_id, tin_type, tin, npi
  FROM HEALTH_PRICE.STAGING.STG_PROVIDER_GROUPS
),

new_map AS (                          -- = load_release.sql step 3
  SELECT provider_group_id,
         SHA2(LOWER(tin_type) || ':' || REGEXP_REPLACE(tin, '[^0-9]', '') || '|' ||
              LISTAGG(DISTINCT npi, ',') WITHIN GROUP (ORDER BY npi), 256) AS provider_group_sk
  FROM new_groups
  WHERE npi IS NOT NULL
  GROUP BY provider_group_id, LOWER(tin_type), REGEXP_REPLACE(tin, '[^0-9]', '')
),

new_exploded AS (                     -- = load_release.sql step 2
  SELECT r.provider_group_id, r.billing_code_type, r.billing_code,
         LOWER(r.negotiated_type) AS negotiated_type, r.negotiated_rate,
         LOWER(r.billing_class) AS billing_class,
         TRIM(pos.value::VARCHAR) AS pos_code,
         COALESCE(ARRAY_TO_STRING(ARRAY_SORT(SPLIT(
           NULLIF(REGEXP_REPLACE(TRIM(r.billing_code_modifier), '[;,| ]+', '|'), ''), '|')), '|'), '')
           AS modifier_set
  FROM new_rates r,
       LATERAL SPLIT_TO_TABLE(
         COALESCE(NULLIF(REGEXP_REPLACE(TRIM(r.service_code), '[;,| ]+', '|'), ''), 'UNSPECIFIED'),
         '|') pos
  WHERE TRIM(pos.value::VARCHAR) <> ''
),

new_grain AS (                        -- = load_release.sql step 4, comparable rows only
  SELECT s.service_sk, m.provider_group_sk, e.pos_code, e.negotiated_type,
         e.billing_class, e.modifier_set, MIN(e.negotiated_rate) AS rate
  FROM new_exploded e
  JOIN new_map m ON m.provider_group_id = e.provider_group_id
  JOIN HEALTH_PRICE.MART.DIM_SERVICE s
    ON s.billing_code_type = e.billing_code_type AND s.billing_code = e.billing_code
  WHERE e.negotiated_type IN ('negotiated', 'fee schedule', 'derived')
  GROUP BY 1, 2, 3, 4, 5, 6
),

old_grain AS (
  SELECT service_sk, provider_group_sk, pos_code, LOWER(negotiated_type) AS negotiated_type,
         LOWER(billing_class) AS billing_class, modifier_set, negotiated_rate AS rate
  FROM HEALTH_PRICE.MART.FACT_NEGOTIATED_RATE
  WHERE plan_sk = $plan_sk AND release_sk = $old_release_sk AND is_comparable
),

j AS (
  SELECT COALESCE(o.service_sk, n.service_sk) AS service_sk,
         o.rate AS old_rate, n.rate AS new_rate
  FROM old_grain o
  FULL OUTER JOIN new_grain n
    ON  n.service_sk        = o.service_sk
    AND n.provider_group_sk = o.provider_group_sk
    AND n.pos_code          = o.pos_code
    AND n.negotiated_type   = o.negotiated_type
    AND n.billing_class     = o.billing_class
    AND n.modifier_set      = o.modifier_set
)

SELECT COALESCE(s.billing_code, 'ALL')                                    AS billing_code,
       MAX(st.n)                                                          AS staged_rows,
       COUNT_IF(old_rate IS NOT NULL)                                     AS old_rows,
       COUNT_IF(new_rate IS NOT NULL)                                     AS new_rows,
       COUNT_IF(old_rate IS NOT NULL AND new_rate IS NOT NULL)            AS in_both,
       COUNT_IF(old_rate <> new_rate)                                     AS changed,
       ROUND(100 * COUNT_IF(old_rate <> new_rate)
             / NULLIF(COUNT_IF(old_rate IS NOT NULL AND new_rate IS NOT NULL), 0), 2) AS pct_changed,
       COUNT_IF(new_rate > old_rate)                                      AS went_up,
       COUNT_IF(new_rate < old_rate)                                      AS went_down,
       ROUND(MEDIAN(IFF(old_rate <> new_rate, new_rate / NULLIF(old_rate, 0), NULL)), 3)
                                                                          AS median_ratio_if_changed,
       COUNT_IF(new_rate IS NULL)                                         AS only_old,
       COUNT_IF(old_rate IS NULL)                                         AS only_new,
       MEDIAN(old_rate)                                                   AS old_median,
       MEDIAN(new_rate)                                                   AS new_median
FROM j
JOIN HEALTH_PRICE.MART.DIM_SERVICE s ON s.service_sk = j.service_sk
CROSS JOIN (SELECT COUNT(*) AS n FROM HEALTH_PRICE.STAGING.STG_RATES) st
GROUP BY ROLLUP (s.billing_code)
ORDER BY 1;                           -- '45378' ... '99213', then 'ALL'
