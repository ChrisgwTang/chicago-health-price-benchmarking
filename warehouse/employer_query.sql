-- =============================================================================
-- Slide 5: the employer question
--   "For a self-funded employer on a given UMR plan, what are the published
--    negotiated rates for each selected service, and how do they compare with
--    the same services across all other loaded plans and payers?"
--
-- Comparable prices only: is_comparable (dollar-valued types); billing_class kept apart.
-- One fact row = one price per provider group x POS x billing class x modifiers,
-- so prices repeated across employer files are counted once (no file key).
-- Chicago filter: a provider group counts as Chicago if any of its NPIs has a
-- current DIM_PROVIDER version with is_chicago = TRUE. Leave chicago_only FALSE
-- until NPPES attributes are loaded (scd2_provider.sql); then set it TRUE.
-- =============================================================================
USE WAREHOUSE HP_XS;
USE SCHEMA HEALTH_PRICE.MART;

SET plan_name    = 'Choice-Plus_8';
SET chicago_only = FALSE;

WITH latest_release AS (           -- most recent release per plan
  SELECT plan_sk, MAX(release_sk) AS release_sk
  FROM FACT_NEGOTIATED_RATE GROUP BY plan_sk
),
group_location AS (                -- bridge -> current provider version (fix 1)
  SELECT b.provider_group_sk,
         BOOLOR_AGG(COALESCE(p.is_chicago, FALSE)) AS has_chicago_npi
  FROM BRIDGE_PROVIDER_GROUP b
  JOIN DIM_PROVIDER p ON p.npi = b.npi AND p.is_current
  GROUP BY b.provider_group_sk
),
rates AS (
  SELECT f.negotiated_rate, f.billing_class, f.provider_group_sk,
         pl.plan_name, py.payer_name, s.billing_code, s.service_label
  FROM FACT_NEGOTIATED_RATE f
  JOIN latest_release lr ON lr.plan_sk = f.plan_sk AND lr.release_sk = f.release_sk
  JOIN DIM_PLAN pl       ON pl.plan_sk = f.plan_sk
  JOIN DIM_PAYER py      ON py.payer_sk = f.payer_sk
  JOIN DIM_SERVICE s     ON s.service_sk = f.service_sk
  JOIN group_location gl ON gl.provider_group_sk = f.provider_group_sk
  WHERE f.is_comparable
    AND (NOT $chicago_only OR gl.has_chicago_npi)
)
SELECT
  billing_code,
  service_label,
  billing_class,
  COUNT_IF(plan_name = $plan_name)                                   AS plan_prices,
  COUNT(DISTINCT IFF(plan_name = $plan_name, provider_group_sk, NULL)) AS plan_provider_groups,
  PERCENTILE_CONT(0.25) WITHIN GROUP (ORDER BY IFF(plan_name = $plan_name, negotiated_rate, NULL)) AS plan_p25,
  MEDIAN(IFF(plan_name = $plan_name, negotiated_rate, NULL))         AS plan_median,
  PERCENTILE_CONT(0.75) WITHIN GROUP (ORDER BY IFF(plan_name = $plan_name, negotiated_rate, NULL)) AS plan_p75,
  COUNT_IF(plan_name <> $plan_name)                                  AS other_plan_prices,
  MEDIAN(IFF(plan_name <> $plan_name, negotiated_rate, NULL))        AS other_plans_median,
  ROUND(MEDIAN(IFF(plan_name = $plan_name, negotiated_rate, NULL))
        / NULLIF(MEDIAN(IFF(plan_name <> $plan_name, negotiated_rate, NULL)), 0), 2) AS plan_vs_others
FROM rates
GROUP BY billing_code, service_label, billing_class
ORDER BY billing_code, billing_class;
