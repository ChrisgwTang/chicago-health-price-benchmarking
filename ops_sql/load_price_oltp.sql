-- ops_sql/load_price_oltp.sql
-- Load one parsed release (silver rates.csv + provider_groups.csv) into the 3NF tables
-- from price_oltp_schema.sql, then print a reconciliation table.
--
-- Run from psql on the machine that holds the CSVs (e.g. Cloud Shell):
--   \set sfid <source_file_id of this file in source_file>
--   \i ops_sql/load_price_oltp.sql
-- Expects the CSVs at /tmp/silver/rates.csv and /tmp/silver/provider_groups.csv.
-- Re-runnable: everything for :sfid is deleted and reloaded in one transaction.

\set ON_ERROR_STOP on
\timing on

DROP TABLE IF EXISTS stg_rates;
DROP TABLE IF EXISTS stg_groups;
CREATE TEMP TABLE stg_rates (
    source_row               serial,
    provider_group_id        text, billing_code text, billing_code_type text,
    negotiation_arrangement  text, negotiated_type text, negotiated_rate text,
    billing_class            text, service_code text, billing_code_modifier text,
    expiration_date          text
);
CREATE TEMP TABLE stg_groups (provider_group_id text, tin_type text, tin text, npi text);

\copy stg_rates (provider_group_id, billing_code, billing_code_type, negotiation_arrangement, negotiated_type, negotiated_rate, billing_class, service_code, billing_code_modifier, expiration_date) FROM '/tmp/silver/rates.csv' WITH (FORMAT csv, HEADER true)
\copy stg_groups FROM '/tmp/silver/provider_groups.csv' WITH (FORMAT csv, HEADER true)

BEGIN;

-- reload this file from scratch (cascades to members, rates, POS, modifiers)
DELETE FROM provider_group WHERE source_file_id = :sfid;

INSERT INTO billing_code (billing_code_type, billing_code, description)
SELECT DISTINCT billing_code_type, billing_code,
       CASE billing_code
         WHEN '70553' THEN 'MRI brain without then with contrast'
         WHEN '73721' THEN 'MRI lower-extremity joint (knee) without contrast'
         WHEN '45378' THEN 'Colonoscopy, diagnostic'
         WHEN '80053' THEN 'Comprehensive metabolic panel'
         WHEN '99213' THEN 'Office visit, established patient, low complexity'
       END
FROM stg_rates
ON CONFLICT DO NOTHING;

INSERT INTO provider_group (source_file_id, provider_group_id)
SELECT :sfid, provider_group_id
FROM (SELECT provider_group_id FROM stg_groups
      UNION
      SELECT provider_group_id FROM stg_rates) u;

INSERT INTO provider_group_member (source_file_id, provider_group_id, tin_type, tin, npi)
SELECT DISTINCT :sfid, provider_group_id,
       COALESCE(tin_type, ''), COALESCE(tin, ''), COALESCE(NULLIF(npi, ''), '')
FROM stg_groups;

INSERT INTO negotiated_rate (source_file_id, source_row, provider_group_id, billing_code_type,
                             billing_code, negotiation_arrangement, negotiated_type,
                             negotiated_rate, billing_class, expiration_date)
SELECT :sfid, source_row, provider_group_id, billing_code_type, billing_code,
       negotiation_arrangement, negotiated_type, negotiated_rate::numeric, billing_class,
       NULLIF(expiration_date, '')::date
FROM stg_rates;

-- list fields → one row per value (handles |, ;, comma or space as separators)
INSERT INTO negotiated_rate_pos (rate_id, pos_code)
SELECT DISTINCT r.rate_id, btrim(p)
FROM stg_rates s
JOIN negotiated_rate r ON r.source_file_id = :sfid AND r.source_row = s.source_row
CROSS JOIN LATERAL regexp_split_to_table(COALESCE(s.service_code, ''), '[|;,[:space:]]+') AS p
WHERE btrim(p) <> '';

INSERT INTO negotiated_rate_modifier (rate_id, modifier)
SELECT DISTINCT r.rate_id, btrim(m)
FROM stg_rates s
JOIN negotiated_rate r ON r.source_file_id = :sfid AND r.source_row = s.source_row
CROSS JOIN LATERAL regexp_split_to_table(COALESCE(s.billing_code_modifier, ''), '[|;,[:space:]]+') AS m
WHERE btrim(m) <> '';

COMMIT;

ANALYZE billing_code; ANALYZE provider_group; ANALYZE provider_group_member;
ANALYZE negotiated_rate; ANALYZE negotiated_rate_pos; ANALYZE negotiated_rate_modifier;

-- reconciliation: CSV (staging) vs 3NF tables for this file
SELECT 'rates.csv rows'            AS check_name, (SELECT count(*) FROM stg_rates) AS source,
       (SELECT count(*) FROM negotiated_rate WHERE source_file_id = :sfid)     AS loaded
UNION ALL
SELECT 'provider_groups.csv rows', (SELECT count(*) FROM stg_groups),
       (SELECT count(*) FROM provider_group_member WHERE source_file_id = :sfid)
UNION ALL
SELECT 'distinct provider groups', (SELECT count(DISTINCT provider_group_id) FROM stg_groups),
       (SELECT count(*) FROM provider_group WHERE source_file_id = :sfid)
UNION ALL
SELECT 'distinct NPIs', (SELECT count(DISTINCT npi) FROM stg_groups WHERE COALESCE(npi, '') <> ''),
       (SELECT count(DISTINCT npi) FROM provider_group_member WHERE source_file_id = :sfid AND npi <> '')
UNION ALL
SELECT 'rate x POS rows', NULL,
       (SELECT count(*) FROM negotiated_rate_pos p JOIN negotiated_rate r USING (rate_id)
         WHERE r.source_file_id = :sfid)
UNION ALL
SELECT 'rates with a modifier', (SELECT count(*) FROM stg_rates WHERE COALESCE(billing_code_modifier, '') <> ''),
       (SELECT count(DISTINCT m.rate_id) FROM negotiated_rate_modifier m JOIN negotiated_rate r USING (rate_id)
         WHERE r.source_file_id = :sfid)
UNION ALL
SELECT 'sum of negotiated_rate', (SELECT round(sum(negotiated_rate::numeric), 2) FROM stg_rates),
       (SELECT round(sum(negotiated_rate), 2) FROM negotiated_rate WHERE source_file_id = :sfid);

\timing off
