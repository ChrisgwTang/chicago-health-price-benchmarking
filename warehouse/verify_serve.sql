-- =============================================================================
-- Verify the SERVE layer against MART. Read-only: changes nothing.
-- Run All in one Snowsight worksheet right after build_serve.sql. The result is
-- ONE table, one row per check: PASS / FAIL = automatic, REVIEW = look at it,
-- INFO = number for the slides / README §7 ("Gold -> Platinum").
--
-- MART numbers are recomputed here from FACT_NEGOTIATED_RATE with the same rules
-- as build_serve.sql (latest release per plan, comparable, FFS, rate > 0, modifier
-- '' / 26 / TC, price component + setting tagging), so a mistake in build_serve.sql
-- shows up as a FAIL instead of being copied.
-- =============================================================================
USE WAREHOUSE HP_XS;
USE DATABASE HEALTH_PRICE;

WITH
latest AS (
  SELECT plan_sk, release_sk
  FROM (SELECT x.plan_sk, x.release_sk,
               ROW_NUMBER() OVER (PARTITION BY x.plan_sk
                                  ORDER BY r.filename_date DESC, r.last_updated_on DESC NULLS LAST,
                                           x.release_sk DESC) AS recency
        FROM (SELECT DISTINCT plan_sk, release_sk FROM MART.FACT_NEGOTIATED_RATE) x
        JOIN MART.DIM_RELEASE r ON r.release_sk = x.release_sk)
  WHERE recency = 1
),

eligible AS (
  SELECT f.payer_sk, f.plan_sk, f.service_sk, f.billing_class, f.provider_group_sk, f.modifier_set,
         CASE WHEN f.pos_code = '11' THEN 'office'
              WHEN f.pos_code IN ('19', '21', '22', '23', '24') THEN 'facility'
              WHEN f.pos_code = '81' THEN 'independent_lab'
              ELSE 'other' END AS setting
  FROM MART.FACT_NEGOTIATED_RATE f
  JOIN latest l ON l.plan_sk = f.plan_sk AND l.release_sk = f.release_sk
  WHERE f.is_comparable AND f.modifier_set IN ('', '26', 'TC')
    AND LOWER(COALESCE(f.negotiation_arrangement, 'ffs')) = 'ffs'
    AND f.negotiated_rate > 0
),

payer_split AS (                    -- 26/TC rows >= 10 % of the payer's rows for the code
  SELECT payer_sk, service_sk FROM eligible GROUP BY payer_sk, service_sk
  HAVING COUNT_IF(modifier_set IN ('26', 'TC')) >= 0.10 * COUNT(*)
),
split_service AS (SELECT DISTINCT service_sk FROM payer_split),

bench_src AS (                       -- benchmark-eligible fact rows with their component, from MART
  SELECT e.plan_sk, e.service_sk, e.billing_class, e.setting, e.provider_group_sk,
         CASE
           WHEN e.modifier_set = '26'             THEN 'professional_component'
           WHEN e.modifier_set = 'TC'             THEN 'technical_component'
           WHEN e.billing_class = 'institutional' THEN 'facility_fee'
           WHEN ss.service_sk IS NULL             THEN 'global'
           WHEN ps.payer_sk IS NOT NULL           THEN 'global'
           WHEN e.setting = 'facility'            THEN 'professional_component'
           WHEN e.setting = 'office'              THEN 'global'
           ELSE 'unresolved'
         END AS price_component
  FROM eligible e
  LEFT JOIN split_service ss ON ss.service_sk = e.service_sk
  LEFT JOIN payer_split ps   ON ps.service_sk = e.service_sk AND ps.payer_sk = e.payer_sk
),

mart AS (
  SELECT (SELECT COUNT_IF(price_component <> 'unresolved') FROM bench_src)      AS bench_rows,
         (SELECT COUNT(*) FROM (SELECT DISTINCT plan_sk, service_sk, billing_class, price_component,
                                       setting, provider_group_sk
                                FROM bench_src WHERE price_component <> 'unresolved')) AS bench_units,
         (SELECT COUNT_IF(price_component = 'unresolved') FROM bench_src)        AS unresolved_rows,
         (SELECT COUNT(*) FROM MART.FACT_NEGOTIATED_RATE)                       AS fact_rows,
         (SELECT COUNT_IF(is_comparable) FROM MART.FACT_NEGOTIATED_RATE)        AS comparable_rows,
         (SELECT COUNT(DISTINCT plan_sk) FROM MART.FACT_NEGOTIATED_RATE)        AS plans,
         (SELECT COUNT(*) FROM MART.DIM_PROVIDER WHERE is_current AND is_chicago) AS chicago_npis
),

sb AS (
  SELECT COALESCE(SUM(IFF(geography = 'national', provider_groups, 0)), 0) AS national_units,
         COALESCE(SUM(IFF(geography = 'national', fact_rows, 0)), 0)       AS national_rows,
         COUNT_IF(geography = 'chicago')                                    AS chicago_rows,
         COUNT_IF(NOT (rate_min <= p10 AND p10 <= p25 AND p25 <= median
                       AND median <= p75 AND p75 <= p90 AND p90 <= rate_max)) AS bad_order,
         COUNT(*)                                                           AS n
  FROM SERVE.SERVICE_BENCHMARK
),

sb_dup AS (
  SELECT COUNT(*) AS n FROM (
    SELECT geography, plan_sk, billing_code, billing_class, price_component, setting
    FROM SERVE.SERVICE_BENCHMARK
    GROUP BY 1, 2, 3, 4, 5, 6 HAVING COUNT(*) > 1)
),

bad_component AS (                   -- only known components, never 'unresolved', in any SERVE table
  SELECT (SELECT COUNT(*) FROM SERVE.SERVICE_BENCHMARK WHERE price_component NOT IN
            ('global', 'professional_component', 'technical_component', 'facility_fee'))
       + (SELECT COUNT(*) FROM SERVE.PROVIDER_LOOKUP WHERE price_component NOT IN
            ('global', 'professional_component', 'technical_component', 'facility_fee'))
       + (SELECT COUNT(*) FROM SERVE.CROSS_PAYER WHERE price_component NOT IN
            ('global', 'professional_component', 'technical_component', 'facility_fee')) AS n
),

mixed_rule AS (                      -- a payer that splits a code by modifier is never tagged by POS
  SELECT COUNT(*) AS n FROM (
    SELECT payer_code, billing_code FROM SERVE.SERVICE_BENCHMARK
    GROUP BY 1, 2
    HAVING COUNT_IF(component_source = 'modifier') > 0
       AND COUNT_IF(component_source = 'place_of_service') > 0)
),

chicago_not_subset AS (              -- Chicago row must have a national row with >= groups
  SELECT COUNT(*) AS n
  FROM SERVE.SERVICE_BENCHMARK c
  LEFT JOIN SERVE.SERVICE_BENCHMARK n
    ON n.geography = 'national' AND n.plan_sk = c.plan_sk
   AND n.billing_code = c.billing_code AND n.billing_class = c.billing_class
   AND n.price_component = c.price_component AND n.setting = c.setting
  WHERE c.geography = 'chicago'
    AND (n.plan_sk IS NULL OR c.provider_groups > n.provider_groups OR c.fact_rows > n.fact_rows)
),

pl AS (
  SELECT COUNT(*) AS n,
         COUNT(DISTINCT npi) AS npis,
         COALESCE(COUNT_IF(rate <= 0 OR rate < rate_min OR rate > rate_max), 0) AS bad_rate,
         COALESCE(COUNT_IF(chicago_percentile < 0 OR chicago_percentile > 1), 0) AS bad_pct
  FROM SERVE.PROVIDER_LOOKUP
),

pl_not_chicago AS (
  SELECT COUNT(*) AS n
  FROM SERVE.PROVIDER_LOOKUP l
  LEFT JOIN MART.DIM_PROVIDER p ON p.npi = l.npi AND p.is_current
  WHERE p.npi IS NULL OR NOT COALESCE(p.is_chicago, FALSE)
),

pl_dup AS (
  SELECT COUNT(*) AS n FROM (
    SELECT plan_sk, billing_code, billing_class, price_component, setting, npi
    FROM SERVE.PROVIDER_LOOKUP
    GROUP BY 1, 2, 3, 4, 5, 6 HAVING COUNT(*) > 1)
),

pl_rank AS (                         -- every ZIP partition starts at rank 1
  SELECT COUNT(*) AS n FROM (
    SELECT plan_sk, billing_code, billing_class, price_component, setting, practice_zip
    FROM SERVE.PROVIDER_LOOKUP
    GROUP BY 1, 2, 3, 4, 5, 6 HAVING MIN(rank_in_zip) <> 1 OR MAX(providers_in_zip) <> COUNT(*))
),

cp AS (
  SELECT COUNT(*) AS n,
         COALESCE(COUNT_IF(shared_npis > npis_a OR shared_npis > npis_b OR npis_a IS NULL OR npis_b IS NULL), 0)
           AS bad_overlap,
         COALESCE(COUNT_IF(ABS(share_a_cheaper + share_b_cheaper + share_same_price - 1) > 0.001), 0) AS bad_shares,
         COALESCE(COUNT_IF(payer_a_code >= payer_b_code), 0) AS bad_order,
         COALESCE(COUNT_IF(setting = 'other' OR price_component = 'unresolved'), 0) AS bad_setting,
         COALESCE(COUNT_IF(small_sample IS DISTINCT FROM (shared_npis < 30)), 0) AS bad_small,
         COALESCE(COUNT_IF(small_sample), 0) AS small_pairs
  FROM SERVE.CROSS_PAYER
),

cov AS (
  SELECT COALESCE(SUM(fact_rows), 0)       AS fact_rows,
         COALESCE(SUM(comparable_rows), 0) AS comparable_rows,
         COUNT(*)                          AS n
  FROM SERVE.COVERAGE
),

cov_latest AS (
  SELECT COUNT(*) AS n FROM (
    SELECT plan_sk FROM SERVE.COVERAGE GROUP BY plan_sk HAVING COUNT_IF(is_latest_release) <> 1)
),

rc AS (
  SELECT COUNT(*) AS n,
         COALESCE(COUNT_IF(prev_rows <> matched_rows + dropped_rows
                  OR cur_rows <> matched_rows + added_rows
                  OR matched_rows <> unchanged_rows + increased_rows + decreased_rows), 0) AS bad_balance
  FROM SERVE.RELEASE_CHANGE
),

rc_tie AS (                          -- cur_rows = comparable MART rows of that release
  SELECT COUNT(*) AS n
  FROM SERVE.RELEASE_CHANGE c
  JOIN MART.DIM_SERVICE s ON s.billing_code = c.billing_code
  LEFT JOIN (SELECT plan_sk, release_sk, service_sk, billing_class, COUNT(*) AS k
             FROM MART.FACT_NEGOTIATED_RATE WHERE is_comparable
             GROUP BY 1, 2, 3, 4) m
    ON m.plan_sk = c.plan_sk AND m.release_sk = c.cur_release_sk
   AND m.service_sk = s.service_sk AND m.billing_class = c.billing_class
  WHERE COALESCE(m.k, 0) <> c.cur_rows
),

build AS (
  SELECT COUNT(*) AS n, MAX(fact_rows) AS fact_rows, BOOLOR_AGG(chicago_available) AS chicago_available,
         BOOLOR_AGG(cross_payer_available) AS cross_payer_available,
         MAX(unresolved_component_rows) AS unresolved_rows, MAX(split_services) AS split_services
  FROM SERVE.SERVE_BUILD
),

checks AS (
            SELECT 'S1' AS id, 'SERVICE_BENCHMARK national groups = distinct eligible groups in MART' AS check_name,
                   TO_VARCHAR(m.bench_units) AS expected, TO_VARCHAR(s.national_units) AS actual,
                   IFF(m.bench_units = s.national_units, 'PASS', 'FAIL') AS result FROM mart m, sb s
  UNION ALL SELECT 'S2', 'SERVICE_BENCHMARK national fact rows = eligible MART fact rows',
                   TO_VARCHAR(m.bench_rows), TO_VARCHAR(s.national_rows),
                   IFF(m.bench_rows = s.national_rows, 'PASS', 'FAIL') FROM mart m, sb s
  UNION ALL SELECT 'S3', 'Percentiles out of order (min<=p10<=p25<=median<=p75<=p90<=max)', '0',
                   TO_VARCHAR(bad_order), IFF(bad_order = 0, 'PASS', 'FAIL') FROM sb
  UNION ALL SELECT 'S4', 'Duplicate SERVICE_BENCHMARK keys', '0', TO_VARCHAR(n),
                   IFF(n = 0, 'PASS', 'FAIL') FROM sb_dup
  UNION ALL SELECT 'S5', 'Chicago rows not a subset of national', '0', TO_VARCHAR(n),
                   IFF(n = 0, 'PASS', 'FAIL') FROM chicago_not_subset
  UNION ALL SELECT 'S6', 'Chicago benchmark rows exist when Chicago NPIs exist',
                   IFF(m.chicago_npis > 0, '> 0', '0 (NPPES not loaded)'), TO_VARCHAR(s.chicago_rows),
                   CASE WHEN m.chicago_npis = 0 AND s.chicago_rows = 0 THEN 'REVIEW'
                        WHEN (m.chicago_npis > 0) = (s.chicago_rows > 0) THEN 'PASS'
                        ELSE 'FAIL' END FROM mart m, sb s
  UNION ALL SELECT 'P1', 'PROVIDER_LOOKUP NPIs that are not current Chicago NPIs', '0', TO_VARCHAR(n),
                   IFF(n = 0, 'PASS', 'FAIL') FROM pl_not_chicago
  UNION ALL SELECT 'T1', 'SERVE rows with an unknown or unresolved price component', '0', TO_VARCHAR(n),
                   IFF(n = 0, 'PASS', 'FAIL') FROM bad_component
  UNION ALL SELECT 'T2', 'Payer x code tagged both by modifier and by place of service', '0', TO_VARCHAR(n),
                   IFF(n = 0, 'PASS', 'FAIL') FROM mixed_rule
  UNION ALL SELECT 'T3', 'Unresolved-component rows = SERVE_BUILD count', TO_VARCHAR(m.unresolved_rows),
                   COALESCE(TO_VARCHAR(b.unresolved_rows), '-'),
                   IFF(m.unresolved_rows = b.unresolved_rows, 'PASS', 'FAIL') FROM mart m, build b
  UNION ALL SELECT 'P2', 'Duplicate PROVIDER_LOOKUP keys (plan, code, class, component, setting, npi)', '0', TO_VARCHAR(n),
                   IFF(n = 0, 'PASS', 'FAIL') FROM pl_dup
  UNION ALL SELECT 'P3', 'ZIP partitions whose rank does not start at 1', '0', TO_VARCHAR(n),
                   IFF(n = 0, 'PASS', 'FAIL') FROM pl_rank
  UNION ALL SELECT 'P4', 'Provider rates <= 0 or outside their min/max, bad percentiles', '0',
                   TO_VARCHAR(bad_rate + bad_pct), IFF(bad_rate + bad_pct = 0, 'PASS', 'FAIL') FROM pl
  UNION ALL SELECT 'X1', 'CROSS_PAYER shared NPIs > NPIs priced by either plan', '0', TO_VARCHAR(bad_overlap),
                   IFF(bad_overlap = 0, 'PASS', 'FAIL') FROM cp
  UNION ALL SELECT 'X2', 'CROSS_PAYER cheaper/cheaper/same shares do not sum to 1', '0', TO_VARCHAR(bad_shares),
                   IFF(bad_shares = 0, 'PASS', 'FAIL') FROM cp
  UNION ALL SELECT 'X3', 'CROSS_PAYER rows where plan A does not sort before plan B', '0', TO_VARCHAR(bad_order),
                   IFF(bad_order = 0, 'PASS', 'FAIL') FROM cp
  UNION ALL SELECT 'X4', 'CROSS_PAYER rows on setting other or an unresolved component', '0',
                   TO_VARCHAR(bad_setting), IFF(bad_setting = 0, 'PASS', 'FAIL') FROM cp
  UNION ALL SELECT 'X5', 'CROSS_PAYER small_sample <> (shared_npis < 30)', '0',
                   TO_VARCHAR(bad_small), IFF(bad_small = 0, 'PASS', 'FAIL') FROM cp
  UNION ALL SELECT 'C1', 'COVERAGE fact rows = MART fact rows', TO_VARCHAR(m.fact_rows), TO_VARCHAR(c.fact_rows),
                   IFF(m.fact_rows = c.fact_rows, 'PASS', 'FAIL') FROM mart m, cov c
  UNION ALL SELECT 'C2', 'COVERAGE comparable rows = MART comparable rows',
                   TO_VARCHAR(m.comparable_rows), TO_VARCHAR(c.comparable_rows),
                   IFF(m.comparable_rows = c.comparable_rows, 'PASS', 'FAIL') FROM mart m, cov c
  UNION ALL SELECT 'C3', 'Plans without exactly one latest release in COVERAGE', '0', TO_VARCHAR(n),
                   IFF(n = 0, 'PASS', 'FAIL') FROM cov_latest
  UNION ALL SELECT 'R1', 'RELEASE_CHANGE rows whose counts do not balance', '0', TO_VARCHAR(bad_balance),
                   IFF(bad_balance = 0, 'PASS', 'FAIL') FROM rc
  UNION ALL SELECT 'R2', 'RELEASE_CHANGE cur_rows <> comparable MART rows of that release', '0', TO_VARCHAR(n),
                   IFF(n = 0, 'PASS', 'FAIL') FROM rc_tie
  UNION ALL SELECT 'B1', 'SERVE_BUILD has one row and its fact_rows = MART',
                   '1 row, ' || TO_VARCHAR(m.fact_rows), TO_VARCHAR(b.n) || ' row, ' || COALESCE(TO_VARCHAR(b.fact_rows), '-'),
                   IFF(b.n = 1 AND b.fact_rows = m.fact_rows, 'PASS', 'FAIL') FROM mart m, build b
  UNION ALL SELECT 'K1', 'Plans in MART', '', TO_VARCHAR(plans), 'INFO' FROM mart
  UNION ALL SELECT 'K2', 'SERVICE_BENCHMARK rows', '', TO_VARCHAR(n), 'INFO' FROM sb
  UNION ALL SELECT 'K3', 'PROVIDER_LOOKUP rows / distinct Chicago NPIs', '',
                   TO_VARCHAR(n) || ' / ' || TO_VARCHAR(npis), 'INFO' FROM pl
  UNION ALL SELECT 'K4', 'CROSS_PAYER rows (0 until a second payer is loaded)', '', TO_VARCHAR(n), 'INFO' FROM cp
  UNION ALL SELECT 'K4b', 'CROSS_PAYER rows flagged small_sample (< 30 shared NPIs)', '',
                   TO_VARCHAR(small_pairs), 'INFO' FROM cp
  UNION ALL SELECT 'K5', 'RELEASE_CHANGE rows (0 until a plan has two releases)', '', TO_VARCHAR(n), 'INFO' FROM rc
  UNION ALL SELECT 'K6', 'Chicago data available to app / MCP', '',
                   TO_VARCHAR(chicago_available), 'INFO' FROM build
  UNION ALL SELECT 'K7', 'Services split into 26/TC by at least one payer / unresolved rows left out', '',
                   TO_VARCHAR(split_services) || ' / ' || TO_VARCHAR(unresolved_rows), 'INFO' FROM build
)
SELECT id, check_name, expected, actual, result
FROM checks
ORDER BY CASE result WHEN 'FAIL' THEN 0 WHEN 'REVIEW' THEN 1 WHEN 'PASS' THEN 2 ELSE 3 END, id;
