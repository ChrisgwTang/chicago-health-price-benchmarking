-- =============================================================================
-- Anomaly investigation: the Snowsight queries behind docs/anomalies_log.md.
-- Read-only. Run one at a time (cursor inside, Cmd/Ctrl+Enter); results are saved
-- in eda/anomalies/snapshot.json under the same id, so the figures rebuild offline
-- (python eda/anomalies/make_figures.py).
--
-- Common filters: latest release; UHC-CHOICE-PLUS_P4 (UMR Choice Plus) vs
-- PPO-Participating-Provider-Options (BCBSIL PPO); professional; is_comparable.
-- "Chicago" = DIM_PROVIDER.is_current AND is_chicago (NPPES practice location).
-- =============================================================================
USE WAREHOUSE HP_XS;
USE DATABASE HEALTH_PRICE;

-- Q1. MRI brain: how each payer publishes it, by modifier (national)
SELECT pa.payer_code, f.billing_class, f.modifier_set,
       COUNT(DISTINCT f.provider_group_sk) AS groups,
       APPROX_PERCENTILE(f.negotiated_rate, 0.1) AS p10,
       MEDIAN(f.negotiated_rate) AS median,
       APPROX_PERCENTILE(f.negotiated_rate, 0.9) AS p90
FROM MART.FACT_NEGOTIATED_RATE f
JOIN MART.DIM_SERVICE s ON s.service_sk = f.service_sk
JOIN MART.DIM_PAYER pa ON pa.payer_sk = f.payer_sk
JOIN MART.DIM_PLAN pl ON pl.plan_sk = f.plan_sk
WHERE s.billing_code = '70553' AND f.is_comparable
  AND pl.plan_name IN ('UHC-CHOICE-PLUS_P4', 'PPO-Participating-Provider-Options')
GROUP BY ALL ORDER BY 1, 2, 3;

-- Q2. Naive comparison: BCBSIL's unmodified price vs each UMR modifier, same Chicago NPI
WITH npi_rate AS (
  SELECT pa.payer_code, f.modifier_set, b.npi, MEDIAN(f.negotiated_rate) AS rate
  FROM MART.FACT_NEGOTIATED_RATE f
  JOIN MART.DIM_SERVICE s ON s.service_sk = f.service_sk
  JOIN MART.DIM_PAYER pa ON pa.payer_sk = f.payer_sk
  JOIN MART.DIM_PLAN pl ON pl.plan_sk = f.plan_sk
  JOIN MART.BRIDGE_PROVIDER_GROUP b ON b.provider_group_sk = f.provider_group_sk
  JOIN MART.DIM_PROVIDER p ON p.npi = b.npi AND p.is_current AND p.is_chicago
  WHERE s.billing_code = '70553' AND f.billing_class = 'professional' AND f.is_comparable
    AND pl.plan_name IN ('UHC-CHOICE-PLUS_P4', 'PPO-Participating-Provider-Options')
  GROUP BY 1, 2, 3
)
SELECT u.modifier_set AS umr_modifier, COUNT(*) AS chicago_npis,
       MEDIAN(c.rate) AS bcbsil_median, MEDIAN(u.rate) AS umr_median,
       MEDIAN(c.rate / u.rate) AS bcbsil_over_umr
FROM npi_rate c
JOIN npi_rate u ON u.npi = c.npi AND u.payer_code = 'uhc'
WHERE c.payer_code = 'bcbsil' AND c.modifier_set = ''
GROUP BY 1 ORDER BY 1;

-- Q3. First attempt: label each NPI by which UMR price BCBSIL's is closest to.
--     Rejected as evidence: it classifies with the UMR price it is then compared to.
WITH npi_rate AS (
  SELECT pa.payer_code, f.modifier_set, b.npi, MEDIAN(f.negotiated_rate) AS rate
  FROM MART.FACT_NEGOTIATED_RATE f
  JOIN MART.DIM_SERVICE s ON s.service_sk = f.service_sk
  JOIN MART.DIM_PAYER pa ON pa.payer_sk = f.payer_sk
  JOIN MART.DIM_PLAN pl ON pl.plan_sk = f.plan_sk
  JOIN MART.BRIDGE_PROVIDER_GROUP b ON b.provider_group_sk = f.provider_group_sk
  JOIN MART.DIM_PROVIDER p ON p.npi = b.npi AND p.is_current AND p.is_chicago
  WHERE s.billing_code = '70553' AND f.billing_class = 'professional' AND f.is_comparable
    AND f.negotiated_rate > 0
    AND pl.plan_name IN ('UHC-CHOICE-PLUS_P4', 'PPO-Participating-Provider-Options')
  GROUP BY 1, 2, 3
),
pair AS (
  SELECT c.npi, c.rate AS b, g.rate AS u_global, t.rate AS u_26
  FROM npi_rate c
  JOIN npi_rate g ON g.npi = c.npi AND g.payer_code = 'uhc' AND g.modifier_set = ''
  JOIN npi_rate t ON t.npi = c.npi AND t.payer_code = 'uhc' AND t.modifier_set = '26'
  WHERE c.payer_code = 'bcbsil' AND c.modifier_set = ''
)
SELECT CASE WHEN ABS(LN(b / u_26)) < ABS(LN(b / u_global))
            THEN 'looks_like_26' ELSE 'looks_like_global' END AS bcbsil_type,
       COUNT(*) AS npis, MEDIAN(b) AS bcbsil_median,
       MEDIAN(b / u_26) AS over_umr_26, MEDIAN(b / u_global) AS over_umr_global
FROM pair GROUP BY 1 ORDER BY 1;

-- Q4. Second attempt: does the provider type (NPPES) tell BCBSIL's component?
SELECT pa.payer_code, f.modifier_set, p.entity_type,
       CASE WHEN p.primary_taxonomy LIKE '2085R%' THEN 'radiologist'
            WHEN p.primary_taxonomy LIKE '261QR%' THEN 'imaging_center'
            ELSE 'other' END AS provider_type,
       COUNT(DISTINCT b.npi) AS npis, MEDIAN(f.negotiated_rate) AS median_rate
FROM MART.FACT_NEGOTIATED_RATE f
JOIN MART.DIM_SERVICE s ON s.service_sk = f.service_sk
JOIN MART.DIM_PAYER pa ON pa.payer_sk = f.payer_sk
JOIN MART.DIM_PLAN pl ON pl.plan_sk = f.plan_sk
JOIN MART.BRIDGE_PROVIDER_GROUP b ON b.provider_group_sk = f.provider_group_sk
JOIN MART.DIM_PROVIDER p ON p.npi = b.npi AND p.is_current AND p.is_chicago
WHERE s.billing_code = '70553' AND f.billing_class = 'professional' AND f.is_comparable
  AND pl.plan_name IN ('UHC-CHOICE-PLUS_P4', 'PPO-Participating-Provider-Options')
GROUP BY ALL ORDER BY 1, 2, 3, 4;

-- Q5. Third attempt: does the place of service tell it? (decisive)
SELECT pa.payer_code, f.modifier_set,
       CASE WHEN f.pos_code = '11' THEN 'office'
            WHEN f.pos_code IN ('19','21','22') THEN 'hospital'
            WHEN f.pos_code = 'UNSPECIFIED' THEN 'unspecified'
            ELSE 'other' END AS setting,
       COUNT(DISTINCT b.npi) AS npis, COUNT(*) AS fact_rows,
       MEDIAN(f.negotiated_rate) AS median_rate
FROM MART.FACT_NEGOTIATED_RATE f
JOIN MART.DIM_SERVICE s ON s.service_sk = f.service_sk
JOIN MART.DIM_PAYER pa ON pa.payer_sk = f.payer_sk
JOIN MART.DIM_PLAN pl ON pl.plan_sk = f.plan_sk
JOIN MART.BRIDGE_PROVIDER_GROUP b ON b.provider_group_sk = f.provider_group_sk
JOIN MART.DIM_PROVIDER p ON p.npi = b.npi AND p.is_current AND p.is_chicago
WHERE s.billing_code = '70553' AND f.billing_class = 'professional' AND f.is_comparable
  AND pl.plan_name IN ('UHC-CHOICE-PLUS_P4', 'PPO-Participating-Provider-Options')
GROUP BY ALL ORDER BY 1, 2, 3;

-- Q6. MRI brain, aligned and paired per NPI:
--     BCBSIL office (POS 11) vs UMR no modifier = global; BCBSIL hospital vs UMR 26 = read
WITH base AS (
  SELECT pa.payer_code, f.modifier_set, f.pos_code, b.npi, f.negotiated_rate
  FROM MART.FACT_NEGOTIATED_RATE f
  JOIN MART.DIM_SERVICE s ON s.service_sk = f.service_sk
  JOIN MART.DIM_PAYER pa ON pa.payer_sk = f.payer_sk
  JOIN MART.DIM_PLAN pl ON pl.plan_sk = f.plan_sk
  JOIN MART.BRIDGE_PROVIDER_GROUP b ON b.provider_group_sk = f.provider_group_sk
  JOIN MART.DIM_PROVIDER p ON p.npi = b.npi AND p.is_current AND p.is_chicago
  WHERE s.billing_code = '70553' AND f.billing_class = 'professional' AND f.is_comparable
    AND f.negotiated_rate > 0
    AND pl.plan_name IN ('UHC-CHOICE-PLUS_P4', 'PPO-Participating-Provider-Options')
),
bcbs AS (
  SELECT npi, CASE WHEN pos_code = '11' THEN 'global' ELSE 'read_fee' END AS basis,
         MEDIAN(negotiated_rate) AS rate
  FROM base
  WHERE payer_code = 'bcbsil' AND modifier_set = '' AND pos_code IN ('11', '19', '21', '22')
  GROUP BY 1, 2
),
umr AS (
  SELECT npi, CASE WHEN modifier_set = '' THEN 'global' ELSE 'read_fee' END AS basis,
         MEDIAN(negotiated_rate) AS rate
  FROM base WHERE payer_code = 'uhc' AND modifier_set IN ('', '26')
  GROUP BY 1, 2
)
SELECT c.basis, COUNT(*) AS chicago_npis,
       MEDIAN(c.rate) AS bcbsil_median, MEDIAN(u.rate) AS umr_median,
       MEDIAN(c.rate / u.rate) AS bcbsil_over_umr,
       APPROX_PERCENTILE(c.rate / u.rate, 0.25) AS ratio_p25,
       APPROX_PERCENTILE(c.rate / u.rate, 0.75) AS ratio_p75
FROM bcbs c JOIN umr u ON u.npi = c.npi AND u.basis = c.basis
GROUP BY 1 ORDER BY 1;

-- Q7. Office visit and metabolic panel by place of service (both payers tier by setting?)
SELECT s.billing_code, pa.payer_code, f.modifier_set,
       CASE WHEN f.pos_code = '11' THEN 'office'
            WHEN f.pos_code IN ('19','21','22') THEN 'hospital'
            WHEN f.pos_code = '81' THEN 'independent_lab'
            WHEN f.pos_code = 'UNSPECIFIED' THEN 'unspecified'
            ELSE 'other' END AS setting,
       COUNT(DISTINCT b.npi) AS npis, COUNT(*) AS fact_rows,
       APPROX_PERCENTILE(f.negotiated_rate, 0.1) AS p10,
       MEDIAN(f.negotiated_rate) AS median_rate,
       APPROX_PERCENTILE(f.negotiated_rate, 0.9) AS p90
FROM MART.FACT_NEGOTIATED_RATE f
JOIN MART.DIM_SERVICE s ON s.service_sk = f.service_sk
JOIN MART.DIM_PAYER pa ON pa.payer_sk = f.payer_sk
JOIN MART.DIM_PLAN pl ON pl.plan_sk = f.plan_sk
JOIN MART.BRIDGE_PROVIDER_GROUP b ON b.provider_group_sk = f.provider_group_sk
JOIN MART.DIM_PROVIDER p ON p.npi = b.npi AND p.is_current AND p.is_chicago
WHERE s.billing_code IN ('99213', '80053')
  AND f.billing_class = 'professional' AND f.is_comparable
  AND pl.plan_name IN ('UHC-CHOICE-PLUS_P4', 'PPO-Participating-Provider-Options')
GROUP BY ALL ORDER BY 1, 2, 3, 4;

-- Q8. What is in "other"? Top place-of-service codes per payer (CSTM-00 found here)
SELECT s.billing_code, pa.payer_code, f.pos_code, d.pos_name, d.is_custom,
       COUNT(DISTINCT b.npi) AS npis, COUNT(*) AS fact_rows,
       MEDIAN(f.negotiated_rate) AS median_rate
FROM MART.FACT_NEGOTIATED_RATE f
JOIN MART.DIM_SERVICE s ON s.service_sk = f.service_sk
JOIN MART.DIM_PAYER pa ON pa.payer_sk = f.payer_sk
JOIN MART.DIM_PLAN pl ON pl.plan_sk = f.plan_sk
JOIN MART.BRIDGE_PROVIDER_GROUP b ON b.provider_group_sk = f.provider_group_sk
JOIN MART.DIM_PROVIDER p ON p.npi = b.npi AND p.is_current AND p.is_chicago
LEFT JOIN MART.DIM_PLACE_OF_SERVICE d ON d.pos_code = f.pos_code
WHERE s.billing_code IN ('99213', '80053')
  AND f.billing_class = 'professional' AND f.is_comparable AND f.modifier_set = ''
  AND f.pos_code NOT IN ('11', '19', '21', '22', '81')
  AND pl.plan_name IN ('UHC-CHOICE-PLUS_P4', 'PPO-Participating-Provider-Options')
GROUP BY ALL
QUALIFY ROW_NUMBER() OVER (PARTITION BY s.billing_code, pa.payer_code ORDER BY COUNT(*) DESC) <= 8
ORDER BY 1, 2, 7 DESC;

-- Q9. Office visit paired per NPI, office with office and hospital with hospital
WITH base AS (
  SELECT pa.payer_code, b.npi,
         CASE WHEN f.pos_code = '11' THEN 'office' ELSE 'hospital' END AS setting,
         f.negotiated_rate
  FROM MART.FACT_NEGOTIATED_RATE f
  JOIN MART.DIM_SERVICE s ON s.service_sk = f.service_sk
  JOIN MART.DIM_PAYER pa ON pa.payer_sk = f.payer_sk
  JOIN MART.DIM_PLAN pl ON pl.plan_sk = f.plan_sk
  JOIN MART.BRIDGE_PROVIDER_GROUP b ON b.provider_group_sk = f.provider_group_sk
  JOIN MART.DIM_PROVIDER p ON p.npi = b.npi AND p.is_current AND p.is_chicago
  WHERE s.billing_code = '99213' AND f.billing_class = 'professional' AND f.is_comparable
    AND f.modifier_set = '' AND f.negotiated_rate > 0
    AND f.pos_code IN ('11', '19', '21', '22')
    AND pl.plan_name IN ('UHC-CHOICE-PLUS_P4', 'PPO-Participating-Provider-Options')
),
npi_rate AS (SELECT payer_code, npi, setting, MEDIAN(negotiated_rate) AS rate FROM base GROUP BY 1, 2, 3)
SELECT c.setting, COUNT(*) AS chicago_npis,
       MEDIAN(c.rate) AS bcbsil_median, MEDIAN(u.rate) AS umr_median,
       MEDIAN(c.rate / u.rate) AS bcbsil_over_umr,
       APPROX_PERCENTILE(c.rate / u.rate, 0.25) AS ratio_p25,
       APPROX_PERCENTILE(c.rate / u.rate, 0.75) AS ratio_p75
FROM npi_rate c
JOIN npi_rate u ON u.npi = c.npi AND u.setting = c.setting AND u.payer_code = 'uhc'
WHERE c.payer_code = 'bcbsil'
GROUP BY 1 ORDER BY 1;

-- Q10. (no query) SERVE CROSS_PAYER rows on setting 'other' before the fix, from
--      eda/figures/setting_split_snapshot.json on develop_kevinz (build 02:22).

-- Q11. Does POS 23 / 24 (ER, ASC) belong in "facility" for BCBSIL MRI?
SELECT f.pos_code, COUNT(DISTINCT b.npi) AS chicago_npis, COUNT(*) AS fact_rows,
       APPROX_PERCENTILE(f.negotiated_rate, 0.1) AS p10,
       MEDIAN(f.negotiated_rate) AS median_rate,
       APPROX_PERCENTILE(f.negotiated_rate, 0.9) AS p90
FROM MART.FACT_NEGOTIATED_RATE f
JOIN MART.DIM_SERVICE s ON s.service_sk = f.service_sk
JOIN MART.DIM_PAYER pa ON pa.payer_sk = f.payer_sk
JOIN MART.DIM_PLAN pl ON pl.plan_sk = f.plan_sk
JOIN MART.BRIDGE_PROVIDER_GROUP b ON b.provider_group_sk = f.provider_group_sk
JOIN MART.DIM_PROVIDER p ON p.npi = b.npi AND p.is_current AND p.is_chicago
WHERE s.billing_code IN ('70553', '73721') AND pa.payer_code = 'bcbsil'
  AND f.billing_class = 'professional' AND f.is_comparable AND f.modifier_set = ''
  AND f.pos_code IN ('11', '19', '21', '22', '23', '24')
  AND pl.plan_name = 'PPO-Participating-Provider-Options'
GROUP BY f.pos_code ORDER BY f.pos_code;

-- Q12. Final like-for-like comparison from the SERVE layer (price_component + setting)
SELECT billing_code, service_label, billing_class, price_component, setting,
       plan_b_name, shared_npis, median_a AS bcbsil_median, median_b AS umr_median,
       median_of_ratios, a_over_b, share_a_cheaper, small_sample
FROM SERVE.CROSS_PAYER
WHERE geography = 'chicago'
  AND plan_a_name = 'PPO-Participating-Provider-Options'
  AND plan_b_name = 'UHC-CHOICE-PLUS_P4'
ORDER BY billing_code, billing_class, price_component, setting;

-- Q13. SERVE benchmark per component x setting (provider-group medians)
SELECT billing_code, payer_code, price_component, setting, component_source,
       provider_groups, median
FROM SERVE.SERVICE_BENCHMARK
WHERE geography = 'chicago' AND billing_class = 'professional'
  AND plan_name IN ('PPO-Participating-Provider-Options', 'UHC-CHOICE-PLUS_P4')
ORDER BY billing_code, price_component, setting, payer_code;

-- Q14. warehouse/verify_serve.sql (all checks) and SELECT * FROM SERVE.SERVE_BUILD.
--      Q12-Q14 in the snapshot come from a test build in schema SERVE_TEST
--      (2026-12-11 14:46) of develop_kevinz 5fdefe8 + serve_review_fixes.patch.
