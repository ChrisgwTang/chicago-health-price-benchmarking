-- =============================================================================
-- SERVE layer (platinum): pre-aggregated benchmarks for the Streamlit app and the
-- MCP server. Reads HEALTH_PRICE.MART only; writes HEALTH_PRICE.SERVE only.
--
-- First time only: an admin runs warehouse/serve_role.sql, which creates the SERVE
-- schema, hands it to HP_TEAM and creates the read-only role for the app / MCP.
-- Then, as HP_TEAM, Run All in one Snowsight worksheet after any MART load or
-- scd2_provider.sql run, followed by warehouse/verify_serve.sql. Every table is
-- rebuilt from MART with CREATE OR REPLACE ... AS SELECT, so re-running gives the
-- same result (idempotent).
--
-- Benchmark price ("comparable price") used everywhere below:
--   is_comparable (dollar-valued) AND fee-for-service AND negotiated_rate > 0, from
--   the LATEST release of each plan, modifier_set in ('', '26', 'TC') (other
--   modifiers such as U1 / 27 / QW / GT are left out). billing_class is never mixed.
--
-- Price component (what the price pays for) and setting (where):
--   Payers encode the professional / technical split of imaging differently.
--   UHC/UMR uses modifiers; BCBSIL publishes no 26/TC rows and instead prices the
--   same code differently by place of service. Every price is tagged so the app and
--   MCP only ever compare like with like:
--     setting          office (POS 11) | facility (19, 21, 22, 23, 24) |
--                      independent_lab (81) | other (everything else)
--     price_component  professional_component  modifier 26, or (payer without 26/TC
--                                              for a split code) professional claim
--                                              in a facility setting
--                      technical_component     modifier TC
--                      global                  no modifier, and the code is never split,
--                                              or the payer splits it with modifiers,
--                                              or (payer without 26/TC) office setting
--                      facility_fee            institutional claim (facility's bill)
--                      unresolved              payer without 26/TC for a split code,
--                                              professional claim in independent_lab /
--                                              other: left out of every benchmark and
--                                              counted in COVERAGE
--   A code is "split" if any payer publishes 26/TC rows for at least 10 % of its
--   prices for that code (data-driven, no hard-coded CPT list). Cross-payer pairs require the same component AND setting.
--   setting = 'other' is never paired: it mixes payer-specific codes (UHC CSTM-00,
--   UNSPECIFIED, ...) whose price tier cannot be matched across payers. Pairs with fewer
--   than 30 shared NPIs are kept but flagged small_sample.
-- Benchmark unit: one provider group (TIN + NPI set) per plan x service x class x
--   component x setting; its price is the median over its POS rows in that setting.
--   Counting groups, not fact rows, stops the POS explode (~8x) from weighting prices.
-- Chicago: a provider group is Chicago if any NPI in it has a current DIM_PROVIDER
--   version with is_chicago = TRUE (same rule as employer_query.sql). An NPI is
--   Chicago if its own current version is. Until NPPES attributes are loaded
--   (scd2_provider.sql) there are no Chicago rows; SERVE_BUILD.chicago_available
--   tells the app and MCP server to fall back to national and say so.
-- =============================================================================
USE WAREHOUSE HP_XS;
USE DATABASE HEALTH_PRICE;
USE SCHEMA HEALTH_PRICE.SERVE;      -- created by warehouse/serve_role.sql (admin, once)

-- -----------------------------------------------------------------------------
-- 0. Working sets (temporary tables: this session only, never visible to readers)
-- -----------------------------------------------------------------------------

-- Release order per plan: recency = 1 is the latest release of that plan
CREATE OR REPLACE TEMPORARY TABLE TMP_RELEASE_ORDER AS
SELECT x.plan_sk, x.release_sk, r.filename_date, r.last_updated_on, r.date_mismatch,
       ROW_NUMBER() OVER (PARTITION BY x.plan_sk
                          ORDER BY r.filename_date DESC, r.last_updated_on DESC NULLS LAST,
                                   x.release_sk DESC) AS recency
FROM (SELECT DISTINCT plan_sk, release_sk FROM MART.FACT_NEGOTIATED_RATE) x
JOIN MART.DIM_RELEASE r ON r.release_sk = x.release_sk;

-- Current provider attributes (one row per NPI)
CREATE OR REPLACE TEMPORARY TABLE TMP_NPI AS
SELECT npi, provider_name, entity_type, primary_taxonomy,
       practice_city, practice_state, practice_zip,
       COALESCE(is_chicago, FALSE) AS is_chicago,
       practice_zip IS NOT NULL    AS has_attrs
FROM MART.DIM_PROVIDER
WHERE is_current;

-- Provider group -> has at least one Chicago NPI
CREATE OR REPLACE TEMPORARY TABLE TMP_GROUP_GEO AS
SELECT b.provider_group_sk, BOOLOR_AGG(n.is_chicago) AS has_chicago_npi
FROM MART.BRIDGE_PROVIDER_GROUP b
JOIN TMP_NPI n ON n.npi = b.npi
GROUP BY b.provider_group_sk;

-- Latest-release, comparable, FFS, positive rows with modifier '', 26 or TC, plus setting
CREATE OR REPLACE TEMPORARY TABLE TMP_ELIGIBLE AS
SELECT f.payer_sk, f.plan_sk, f.release_sk, f.service_sk, f.billing_class,
       f.provider_group_sk, f.pos_code, f.modifier_set, f.negotiated_rate,
       CASE WHEN f.pos_code = '11' THEN 'office'
            WHEN f.pos_code IN ('19', '21', '22', '23', '24') THEN 'facility'
            WHEN f.pos_code = '81' THEN 'independent_lab'
            ELSE 'other' END AS setting
FROM MART.FACT_NEGOTIATED_RATE f
JOIN TMP_RELEASE_ORDER ro
  ON ro.plan_sk = f.plan_sk AND ro.release_sk = f.release_sk AND ro.recency = 1
WHERE f.is_comparable
  AND f.modifier_set IN ('', '26', 'TC')
  AND LOWER(COALESCE(f.negotiation_arrangement, 'ffs')) = 'ffs'
  AND f.negotiated_rate > 0;

-- Which payer splits which service with 26 / TC modifiers. A payer counts as splitting
-- a code only if 26/TC rows are at least 10 % of its eligible rows for that code, so a
-- handful of stray 26 rows cannot turn a code such as a colonoscopy into a "split" code.
CREATE OR REPLACE TEMPORARY TABLE TMP_PAYER_SPLIT AS
SELECT payer_sk, service_sk
FROM TMP_ELIGIBLE
GROUP BY payer_sk, service_sk
HAVING COUNT_IF(modifier_set IN ('26', 'TC')) >= 0.10 * COUNT(*);

CREATE OR REPLACE TEMPORARY TABLE TMP_SPLIT_SERVICE AS
SELECT DISTINCT service_sk FROM TMP_PAYER_SPLIT;

-- Every eligible row tagged with its price component (rules in the header)
CREATE OR REPLACE TEMPORARY TABLE TMP_TAGGED AS
SELECT e.*,
       CASE
         WHEN e.modifier_set = '26'             THEN 'professional_component'
         WHEN e.modifier_set = 'TC'             THEN 'technical_component'
         WHEN e.billing_class = 'institutional' THEN 'facility_fee'
         WHEN ss.service_sk IS NULL             THEN 'global'
         WHEN ps.payer_sk IS NOT NULL           THEN 'global'
         WHEN e.setting = 'facility'            THEN 'professional_component'
         WHEN e.setting = 'office'              THEN 'global'
         ELSE 'unresolved'
       END AS price_component,
       CASE
         WHEN e.modifier_set IN ('26', 'TC')    THEN 'modifier'
         WHEN e.billing_class = 'institutional' THEN 'institutional_claim'
         WHEN ss.service_sk IS NULL             THEN 'not_split'
         WHEN ps.payer_sk IS NOT NULL           THEN 'modifier'
         ELSE 'place_of_service'
       END AS component_source
FROM TMP_ELIGIBLE e
LEFT JOIN TMP_SPLIT_SERVICE ss ON ss.service_sk = e.service_sk
LEFT JOIN TMP_PAYER_SPLIT ps   ON ps.service_sk = e.service_sk AND ps.payer_sk = e.payer_sk;

-- Benchmark price per provider group x component x setting
CREATE OR REPLACE TEMPORARY TABLE TMP_GROUP_PRICE AS
SELECT payer_sk, plan_sk, release_sk, service_sk, billing_class, price_component, setting,
       provider_group_sk,
       ANY_VALUE(component_source) AS component_source,
       MEDIAN(negotiated_rate)     AS rate,
       MIN(negotiated_rate)        AS rate_min,
       MAX(negotiated_rate)        AS rate_max,
       COUNT(*)                    AS fact_rows
FROM TMP_TAGGED
WHERE price_component <> 'unresolved'
GROUP BY payer_sk, plan_sk, release_sk, service_sk, billing_class, price_component, setting,
         provider_group_sk;

-- NPIs worth pricing one by one: Chicago NPIs (employee lookup) and NPIs priced by
-- two or more payers (matched cross-payer comparison). Keeps TMP_NPI_PRICE small.
CREATE OR REPLACE TEMPORARY TABLE TMP_NEEDED_NPI AS
SELECT b.npi
FROM (SELECT DISTINCT payer_sk, provider_group_sk FROM TMP_GROUP_PRICE) g
JOIN MART.BRIDGE_PROVIDER_GROUP b ON b.provider_group_sk = g.provider_group_sk
GROUP BY b.npi
HAVING COUNT(DISTINCT g.payer_sk) >= 2
UNION
SELECT npi FROM TMP_NPI WHERE is_chicago;

-- Benchmark price per NPI: median over the provider groups (TINs) the NPI bills under
CREATE OR REPLACE TEMPORARY TABLE TMP_NPI_PRICE AS
SELECT gp.payer_sk, gp.plan_sk, gp.release_sk, gp.service_sk, gp.billing_class,
       gp.price_component, gp.setting, b.npi,
       MEDIAN(gp.rate)                       AS rate,
       MIN(gp.rate_min)                      AS rate_min,
       MAX(gp.rate_max)                      AS rate_max,
       COUNT(DISTINCT gp.provider_group_sk)  AS provider_groups,
       ANY_VALUE(COALESCE(n.is_chicago, FALSE)) AS is_chicago
FROM TMP_GROUP_PRICE gp
JOIN MART.BRIDGE_PROVIDER_GROUP b ON b.provider_group_sk = gp.provider_group_sk
JOIN TMP_NEEDED_NPI nn            ON nn.npi = b.npi
LEFT JOIN TMP_NPI n               ON n.npi = b.npi
GROUP BY gp.payer_sk, gp.plan_sk, gp.release_sk, gp.service_sk, gp.billing_class,
         gp.price_component, gp.setting, b.npi;

-- -----------------------------------------------------------------------------
-- 1. SERVICE_BENCHMARK: percentiles per geography x plan x service x class x
--    component x setting. Employer page, MCP benchmark_service / list_services
-- -----------------------------------------------------------------------------
CREATE OR REPLACE TABLE SERVICE_BENCHMARK COPY GRANTS AS
WITH units AS (
  SELECT gp.*, 'national' AS geography FROM TMP_GROUP_PRICE gp
  UNION ALL
  SELECT gp.*, 'chicago' AS geography
  FROM TMP_GROUP_PRICE gp
  JOIN TMP_GROUP_GEO g ON g.provider_group_sk = gp.provider_group_sk
  WHERE g.has_chicago_npi
),
agg AS (
  SELECT geography, payer_sk, plan_sk, release_sk, service_sk, billing_class,
         price_component, setting,
         ANY_VALUE(component_source)                         AS component_source,
         COUNT(*)                                            AS provider_groups,
         SUM(fact_rows)                                      AS fact_rows,
         MIN(rate)                                           AS rate_min,
         PERCENTILE_CONT(0.10) WITHIN GROUP (ORDER BY rate)  AS p10,
         PERCENTILE_CONT(0.25) WITHIN GROUP (ORDER BY rate)  AS p25,
         MEDIAN(rate)                                        AS median,
         PERCENTILE_CONT(0.75) WITHIN GROUP (ORDER BY rate)  AS p75,
         PERCENTILE_CONT(0.90) WITHIN GROUP (ORDER BY rate)  AS p90,
         MAX(rate)                                           AS rate_max,
         AVG(rate)                                           AS mean
  FROM units
  GROUP BY geography, payer_sk, plan_sk, release_sk, service_sk, billing_class,
           price_component, setting
)
SELECT a.geography,
       py.payer_code, py.payer_name,
       pl.plan_sk, pl.plan_name, pl.network_name, pl.administrator,
       r.filename_date AS release_date, r.last_updated_on, r.date_mismatch,
       s.billing_code, s.service_label, a.billing_class,
       a.price_component, a.setting, a.component_source,
       a.provider_groups, a.fact_rows,
       ROUND(a.rate_min, 2) AS rate_min, ROUND(a.p10, 2) AS p10, ROUND(a.p25, 2) AS p25,
       ROUND(a.median, 2) AS median, ROUND(a.p75, 2) AS p75, ROUND(a.p90, 2) AS p90,
       ROUND(a.rate_max, 2) AS rate_max, ROUND(a.mean, 2) AS mean,
       ROUND(a.p90 / NULLIF(a.p10, 0), 2) AS p90_over_p10,
       CURRENT_TIMESTAMP()::TIMESTAMP_NTZ AS built_at
FROM agg a
JOIN MART.DIM_PAYER py   ON py.payer_sk = a.payer_sk
JOIN MART.DIM_PLAN pl    ON pl.plan_sk = a.plan_sk
JOIN MART.DIM_RELEASE r  ON r.release_sk = a.release_sk
JOIN MART.DIM_SERVICE s  ON s.service_sk = a.service_sk;

-- -----------------------------------------------------------------------------
-- 2. PROVIDER_LOOKUP: Chicago NPIs with their price and rank, per component x
--    setting. Employee page, MCP lookup_provider_rates. Empty until NPPES is loaded.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE TABLE PROVIDER_LOOKUP COPY GRANTS AS
WITH chi AS (
  SELECT np.*, n.provider_name, n.entity_type, n.primary_taxonomy,
         n.practice_city, n.practice_state, n.practice_zip
  FROM TMP_NPI_PRICE np
  JOIN TMP_NPI n ON n.npi = np.npi
  WHERE np.is_chicago AND n.practice_zip IS NOT NULL
),
ranked AS (
  SELECT c.*,
         MEDIAN(c.rate) OVER (PARTITION BY c.plan_sk, c.service_sk, c.billing_class,
                                           c.price_component, c.setting)
           AS chicago_npi_median,
         PERCENT_RANK() OVER (PARTITION BY c.plan_sk, c.service_sk, c.billing_class,
                                           c.price_component, c.setting
                              ORDER BY c.rate) AS chicago_percentile,
         RANK() OVER (PARTITION BY c.plan_sk, c.service_sk, c.billing_class,
                                   c.price_component, c.setting, c.practice_zip
                      ORDER BY c.rate) AS rank_in_zip,
         COUNT(*) OVER (PARTITION BY c.plan_sk, c.service_sk, c.billing_class,
                                     c.price_component, c.setting, c.practice_zip)
           AS providers_in_zip
  FROM chi c
)
SELECT py.payer_code, py.payer_name, pl.plan_sk, pl.plan_name, pl.network_name,
       r.filename_date AS release_date,
       s.billing_code, s.service_label, k.billing_class, k.price_component, k.setting,
       k.npi, k.provider_name, k.entity_type, k.primary_taxonomy,
       k.practice_city, k.practice_zip,
       k.provider_groups,
       ROUND(k.rate, 2) AS rate, ROUND(k.rate_min, 2) AS rate_min, ROUND(k.rate_max, 2) AS rate_max,
       ROUND(k.chicago_npi_median, 2) AS chicago_npi_median,
       ROUND(k.rate / NULLIF(k.chicago_npi_median, 0) - 1, 4) AS pct_vs_chicago_median,
       ROUND(k.chicago_percentile, 4) AS chicago_percentile,
       k.rank_in_zip, k.providers_in_zip,
       CURRENT_TIMESTAMP()::TIMESTAMP_NTZ AS built_at
FROM ranked k
JOIN MART.DIM_PAYER py  ON py.payer_sk = k.payer_sk
JOIN MART.DIM_PLAN pl   ON pl.plan_sk = k.plan_sk
JOIN MART.DIM_RELEASE r ON r.release_sk = k.release_sk
JOIN MART.DIM_SERVICE s ON s.service_sk = k.service_sk;

-- -----------------------------------------------------------------------------
-- 3. CROSS_PAYER: the same NPIs priced by two payers, same component AND setting
--    (matched-provider, like-for-like comparison). Plan A is the payer that sorts
--    first by payer_code ('bcbsil' < 'uhc'), so a_over_b reads "BCBSIL / UMR".
--    setting 'other' is left out (see header); small_sample = fewer than 30 shared NPIs.
--    MCP compare_payers, employer page.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE TABLE CROSS_PAYER COPY GRANTS AS
WITH p AS (
  SELECT np.*, py.payer_code FROM TMP_NPI_PRICE np
  JOIN MART.DIM_PAYER py ON py.payer_sk = np.payer_sk
),
pairs AS (
  SELECT a.plan_sk AS plan_a_sk, b.plan_sk AS plan_b_sk, a.service_sk, a.billing_class,
         a.price_component, a.setting,
         a.npi, a.rate AS rate_a, b.rate AS rate_b, a.is_chicago
  FROM p a
  JOIN p b
    ON b.service_sk = a.service_sk AND b.billing_class = a.billing_class
   AND b.price_component = a.price_component AND b.setting = a.setting
   AND b.npi = a.npi AND a.payer_code < b.payer_code
  WHERE a.setting <> 'other'
),
geo AS (
  SELECT pairs.*, 'national' AS geography FROM pairs
  UNION ALL
  SELECT pairs.*, 'chicago' AS geography FROM pairs WHERE is_chicago
),
plan_npis AS (                       -- NPIs priced by each plan (all NPIs), for overlap shares
  SELECT gp.plan_sk, gp.service_sk, gp.billing_class, gp.price_component, gp.setting,
         'national' AS geography, COUNT(DISTINCT b.npi) AS npis
  FROM TMP_GROUP_PRICE gp
  JOIN MART.BRIDGE_PROVIDER_GROUP b ON b.provider_group_sk = gp.provider_group_sk
  GROUP BY gp.plan_sk, gp.service_sk, gp.billing_class, gp.price_component, gp.setting
  UNION ALL
  SELECT plan_sk, service_sk, billing_class, price_component, setting, 'chicago', COUNT(*)
  FROM TMP_NPI_PRICE WHERE is_chicago
  GROUP BY plan_sk, service_sk, billing_class, price_component, setting
),
agg AS (
  SELECT geography, plan_a_sk, plan_b_sk, service_sk, billing_class, price_component, setting,
         COUNT(*)                       AS shared_npis,
         MEDIAN(rate_a)                 AS median_a,
         MEDIAN(rate_b)                 AS median_b,
         MEDIAN(rate_a / rate_b)        AS median_of_ratios,
         COUNT_IF(rate_a < rate_b)      AS a_cheaper,
         COUNT_IF(rate_a > rate_b)      AS b_cheaper,
         COUNT_IF(rate_a = rate_b)      AS same_price
  FROM geo
  GROUP BY geography, plan_a_sk, plan_b_sk, service_sk, billing_class, price_component, setting
)
SELECT g.geography, s.billing_code, s.service_label, g.billing_class,
       g.price_component, g.setting,
       pya.payer_code AS payer_a_code, pya.payer_name AS payer_a_name,
       pla.plan_name AS plan_a_name, pla.network_name AS network_a,
       pyb.payer_code AS payer_b_code, pyb.payer_name AS payer_b_name,
       plb.plan_name AS plan_b_name, plb.network_name AS network_b,
       g.shared_npis, na.npis AS npis_a, nb.npis AS npis_b,
       ROUND(g.shared_npis / NULLIF(na.npis, 0), 4) AS share_of_a_shared,
       ROUND(g.median_a, 2) AS median_a, ROUND(g.median_b, 2) AS median_b,
       ROUND(g.median_a / NULLIF(g.median_b, 0), 3) AS a_over_b,
       ROUND(g.median_of_ratios, 3) AS median_of_ratios,
       ROUND(g.a_cheaper / g.shared_npis, 4)  AS share_a_cheaper,
       ROUND(g.b_cheaper / g.shared_npis, 4)  AS share_b_cheaper,
       ROUND(g.same_price / g.shared_npis, 4) AS share_same_price,
       g.shared_npis < 30                      AS small_sample,
       CURRENT_TIMESTAMP()::TIMESTAMP_NTZ AS built_at
FROM agg g
JOIN MART.DIM_SERVICE s ON s.service_sk = g.service_sk
JOIN MART.DIM_PLAN pla  ON pla.plan_sk = g.plan_a_sk
JOIN MART.DIM_PLAN plb  ON plb.plan_sk = g.plan_b_sk
JOIN MART.DIM_PAYER pya ON pya.payer_sk = pla.payer_sk
JOIN MART.DIM_PAYER pyb ON pyb.payer_sk = plb.payer_sk
LEFT JOIN plan_npis na
  ON na.plan_sk = g.plan_a_sk AND na.service_sk = g.service_sk
 AND na.billing_class = g.billing_class AND na.price_component = g.price_component
 AND na.setting = g.setting AND na.geography = g.geography
LEFT JOIN plan_npis nb
  ON nb.plan_sk = g.plan_b_sk AND nb.service_sk = g.service_sk
 AND nb.billing_class = g.billing_class AND nb.price_component = g.price_component
 AND nb.setting = g.setting AND nb.geography = g.geography;

-- -----------------------------------------------------------------------------
-- 4. COVERAGE: how much of each loaded file supports a valid comparison
--    One row per plan x release (all releases). Coverage page, MCP data_coverage.
--    benchmark_rows / unresolved_component_rows / other_modifier_rows describe the
--    latest release only (NULL for older releases).
-- -----------------------------------------------------------------------------
CREATE OR REPLACE TABLE COVERAGE COPY GRANTS AS
WITH f AS (
  SELECT plan_sk, release_sk,
         COUNT(*)                                       AS fact_rows,
         SUM(source_row_count)                          AS source_rows,
         COUNT_IF(is_comparable)                        AS comparable_rows,
         COUNT_IF(is_comparable AND modifier_set = '')  AS global_comparable_rows,
         COUNT_IF(is_comparable AND modifier_set NOT IN ('', '26', 'TC')) AS other_modifier_rows,
         COUNT_IF(has_rate_conflict)                    AS conflict_rows,
         COUNT(DISTINCT provider_group_sk)              AS provider_groups
  FROM MART.FACT_NEGOTIATED_RATE
  GROUP BY plan_sk, release_sk
),
tagged AS (
  SELECT plan_sk, release_sk,
         COUNT_IF(price_component <> 'unresolved') AS benchmark_rows,
         COUNT_IF(price_component = 'unresolved')  AS unresolved_component_rows
  FROM TMP_TAGGED
  GROUP BY plan_sk, release_sk
),
grp AS (
  SELECT DISTINCT plan_sk, release_sk, provider_group_sk FROM MART.FACT_NEGOTIATED_RATE
),
npis AS (
  SELECT g.plan_sk, g.release_sk,
         COUNT(DISTINCT b.npi)                               AS npis,
         COUNT(DISTINCT IFF(n.has_attrs, b.npi, NULL))       AS npis_with_attrs,
         COUNT(DISTINCT IFF(n.is_chicago, b.npi, NULL))      AS chicago_npis
  FROM grp g
  JOIN MART.BRIDGE_PROVIDER_GROUP b ON b.provider_group_sk = g.provider_group_sk
  LEFT JOIN TMP_NPI n ON n.npi = b.npi
  GROUP BY g.plan_sk, g.release_sk
),
chi AS (
  SELECT f.plan_sk, f.release_sk, COUNT(*) AS chicago_fact_rows
  FROM MART.FACT_NEGOTIATED_RATE f
  JOIN TMP_GROUP_GEO g ON g.provider_group_sk = f.provider_group_sk
  WHERE g.has_chicago_npi
  GROUP BY f.plan_sk, f.release_sk
),
files AS (
  SELECT plan_sk, release_sk, COUNT(*) AS source_files,
         LISTAGG(file_name, ' | ') WITHIN GROUP (ORDER BY file_sk) AS file_names
  FROM MART.DIM_SOURCE_FILE GROUP BY plan_sk, release_sk
)
SELECT py.payer_code, py.payer_name, pl.plan_sk, pl.plan_name, pl.network_name, pl.administrator,
       r.filename_date AS release_date, r.last_updated_on, r.date_mismatch,
       ro.recency = 1 AS is_latest_release,
       COALESCE(fl.source_files, 0) AS source_files, fl.file_names,
       f.fact_rows, f.source_rows, f.comparable_rows, f.global_comparable_rows, f.conflict_rows,
       ROUND(f.comparable_rows / NULLIF(f.fact_rows, 0), 4)        AS share_comparable,
       ROUND(f.global_comparable_rows / NULLIF(f.fact_rows, 0), 4) AS share_global_comparable,
       ROUND(f.conflict_rows / NULLIF(f.fact_rows, 0), 4)          AS share_conflict,
       t.benchmark_rows,
       t.unresolved_component_rows,
       IFF(ro.recency = 1, f.other_modifier_rows, NULL) AS other_modifier_rows,
       f.provider_groups,
       COALESCE(n.npis, 0) AS npis, COALESCE(n.npis_with_attrs, 0) AS npis_with_attrs,
       COALESCE(n.chicago_npis, 0) AS chicago_npis,
       COALESCE(c.chicago_fact_rows, 0) AS chicago_fact_rows,
       CURRENT_TIMESTAMP()::TIMESTAMP_NTZ AS built_at
FROM f
JOIN MART.DIM_PLAN pl    ON pl.plan_sk = f.plan_sk
JOIN MART.DIM_PAYER py   ON py.payer_sk = pl.payer_sk
JOIN MART.DIM_RELEASE r  ON r.release_sk = f.release_sk
JOIN TMP_RELEASE_ORDER ro ON ro.plan_sk = f.plan_sk AND ro.release_sk = f.release_sk
LEFT JOIN tagged t ON t.plan_sk = f.plan_sk AND t.release_sk = f.release_sk
LEFT JOIN npis n   ON n.plan_sk = f.plan_sk AND n.release_sk = f.release_sk
LEFT JOIN chi c    ON c.plan_sk = f.plan_sk AND c.release_sk = f.release_sk
LEFT JOIN files fl ON fl.plan_sk = f.plan_sk AND fl.release_sk = f.release_sk;

-- -----------------------------------------------------------------------------
-- 5. RELEASE_CHANGE: what changed between consecutive releases of the same plan
--    Matches comparable fact rows on the grain without the release (provider group,
--    service, class, POS, negotiated_type, modifiers), so components and settings
--    are already kept apart. Empty until a plan has 2 releases.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE TABLE RELEASE_CHANGE COPY GRANTS AS
WITH pairs AS (
  SELECT cur.plan_sk, prev.release_sk AS prev_release_sk, cur.release_sk AS cur_release_sk
  FROM TMP_RELEASE_ORDER cur
  JOIN TMP_RELEASE_ORDER prev ON prev.plan_sk = cur.plan_sk AND prev.recency = cur.recency + 1
),
prev_rows AS (
  SELECT pr.plan_sk, pr.prev_release_sk, pr.cur_release_sk, f.service_sk, f.billing_class,
         f.provider_group_sk, f.pos_code, f.negotiated_type, f.modifier_set, f.negotiated_rate
  FROM pairs pr
  JOIN MART.FACT_NEGOTIATED_RATE f ON f.plan_sk = pr.plan_sk AND f.release_sk = pr.prev_release_sk
  WHERE f.is_comparable
),
cur_rows AS (
  SELECT pr.plan_sk, pr.prev_release_sk, pr.cur_release_sk, f.service_sk, f.billing_class,
         f.provider_group_sk, f.pos_code, f.negotiated_type, f.modifier_set, f.negotiated_rate
  FROM pairs pr
  JOIN MART.FACT_NEGOTIATED_RATE f ON f.plan_sk = pr.plan_sk AND f.release_sk = pr.cur_release_sk
  WHERE f.is_comparable
),
j AS (
  SELECT COALESCE(p.plan_sk, c.plan_sk)                 AS plan_sk,
         COALESCE(p.prev_release_sk, c.prev_release_sk) AS prev_release_sk,
         COALESCE(p.cur_release_sk, c.cur_release_sk)   AS cur_release_sk,
         COALESCE(p.service_sk, c.service_sk)           AS service_sk,
         COALESCE(p.billing_class, c.billing_class)     AS billing_class,
         p.negotiated_rate AS old_rate, c.negotiated_rate AS new_rate
  FROM prev_rows p
  FULL OUTER JOIN cur_rows c
    ON  c.plan_sk = p.plan_sk AND c.prev_release_sk = p.prev_release_sk
    AND c.service_sk = p.service_sk AND c.billing_class = p.billing_class
    AND c.provider_group_sk = p.provider_group_sk AND c.pos_code = p.pos_code
    AND c.negotiated_type = p.negotiated_type AND c.modifier_set = p.modifier_set
),
agg AS (
  SELECT plan_sk, prev_release_sk, cur_release_sk, service_sk, billing_class,
         COUNT_IF(old_rate IS NOT NULL)                         AS prev_rows,
         COUNT_IF(new_rate IS NOT NULL)                         AS cur_rows,
         COUNT_IF(old_rate IS NOT NULL AND new_rate IS NOT NULL) AS matched_rows,
         COUNT_IF(old_rate = new_rate)                          AS unchanged_rows,
         COUNT_IF(new_rate > old_rate)                          AS increased_rows,
         COUNT_IF(new_rate < old_rate)                          AS decreased_rows,
         COUNT_IF(old_rate IS NULL)                             AS added_rows,
         COUNT_IF(new_rate IS NULL)                             AS dropped_rows,
         MEDIAN(IFF(old_rate <> new_rate AND old_rate > 0, new_rate / old_rate - 1, NULL))
                                                                AS median_change_when_changed,
         MEDIAN(old_rate)                                       AS prev_median,
         MEDIAN(new_rate)                                       AS cur_median
  FROM j
  GROUP BY plan_sk, prev_release_sk, cur_release_sk, service_sk, billing_class
)
SELECT py.payer_code, pl.plan_sk, pl.plan_name, pl.network_name,
       a.prev_release_sk, a.cur_release_sk,
       rp.filename_date AS prev_release_date, rc.filename_date AS cur_release_date,
       s.billing_code, s.service_label, a.billing_class,
       a.prev_rows, a.cur_rows, a.matched_rows, a.unchanged_rows, a.increased_rows,
       a.decreased_rows, a.added_rows, a.dropped_rows,
       ROUND(a.unchanged_rows / NULLIF(a.matched_rows, 0), 4) AS share_unchanged,
       ROUND(a.median_change_when_changed, 4) AS median_change_when_changed,
       ROUND(a.prev_median, 2) AS prev_median, ROUND(a.cur_median, 2) AS cur_median,
       CURRENT_TIMESTAMP()::TIMESTAMP_NTZ AS built_at
FROM agg a
JOIN MART.DIM_PLAN pl    ON pl.plan_sk = a.plan_sk
JOIN MART.DIM_PAYER py   ON py.payer_sk = pl.payer_sk
JOIN MART.DIM_RELEASE rp ON rp.release_sk = a.prev_release_sk
JOIN MART.DIM_RELEASE rc ON rc.release_sk = a.cur_release_sk
JOIN MART.DIM_SERVICE s  ON s.service_sk = a.service_sk;

-- -----------------------------------------------------------------------------
-- 6. SERVE_BUILD: one row describing this build (read by the app and MCP server)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE TABLE SERVE_BUILD COPY GRANTS AS
SELECT CURRENT_TIMESTAMP()::TIMESTAMP_NTZ                              AS built_at,
       (SELECT COUNT(*) FROM MART.FACT_NEGOTIATED_RATE)                AS fact_rows,
       (SELECT COUNT(DISTINCT payer_sk) FROM MART.FACT_NEGOTIATED_RATE) AS payers,
       (SELECT COUNT(DISTINCT plan_sk) FROM MART.FACT_NEGOTIATED_RATE)  AS plans,
       (SELECT COUNT(*) FROM TMP_RELEASE_ORDER)                        AS plan_releases,
       (SELECT COUNT(*) FROM TMP_NPI WHERE has_attrs)                  AS npis_with_attrs,
       (SELECT COUNT(*) FROM TMP_NPI WHERE is_chicago)                 AS chicago_npis,
       (SELECT COUNT(*) FROM TMP_NPI WHERE is_chicago) > 0             AS chicago_available,
       (SELECT COUNT(*) FROM CROSS_PAYER) > 0                          AS cross_payer_available,
       (SELECT COUNT(*) FROM RELEASE_CHANGE) > 0                       AS release_change_available,
       (SELECT COUNT(*) FROM TMP_SPLIT_SERVICE)                        AS split_services,
       (SELECT COUNT_IF(price_component = 'unresolved') FROM TMP_TAGGED) AS unresolved_component_rows;

-- -----------------------------------------------------------------------------
-- 7. What was built (screenshot for the slides)
-- -----------------------------------------------------------------------------
SELECT 'SERVICE_BENCHMARK' AS table_name, COUNT(*) AS row_count FROM SERVICE_BENCHMARK
UNION ALL SELECT 'PROVIDER_LOOKUP', COUNT(*) FROM PROVIDER_LOOKUP
UNION ALL SELECT 'CROSS_PAYER',     COUNT(*) FROM CROSS_PAYER
UNION ALL SELECT 'COVERAGE',        COUNT(*) FROM COVERAGE
UNION ALL SELECT 'RELEASE_CHANGE',  COUNT(*) FROM RELEASE_CHANGE
UNION ALL SELECT 'SERVE_BUILD',     COUNT(*) FROM SERVE_BUILD;

-- How each payer's prices were tagged (check the component rule per service)
SELECT payer_code, billing_code, billing_class, price_component, setting, component_source,
       SUM(provider_groups) AS provider_groups, ROUND(MEDIAN(median), 2) AS median_of_plan_medians
FROM SERVICE_BENCHMARK
WHERE geography = 'chicago'
GROUP BY 1, 2, 3, 4, 5, 6
ORDER BY billing_code, billing_class, price_component, setting, payer_code;

SELECT * FROM SERVE_BUILD;
