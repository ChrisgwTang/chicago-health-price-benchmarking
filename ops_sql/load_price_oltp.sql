-- ops_sql/load_price_oltp.sql
-- Normalize one release from the landing tables (public.stg_rates, public.stg_provider_groups,
-- filled by `gcloud sql import csv`) into the 3NF tic schema, then reconcile.
-- Called by ops_sql/load_price_oltp.sh with:  psql -v sfid=<source_file_id> -f ops_sql/load_price_oltp.sql
-- Re-runnable: everything for :sfid is deleted and reloaded in one transaction.

\set ON_ERROR_STOP on

BEGIN;

-- `gcloud sql import csv` cannot skip the header row: drop it here.
DELETE FROM public.stg_rates           WHERE provider_group_id = 'provider_group_id';
DELETE FROM public.stg_provider_groups WHERE provider_group_id = 'provider_group_id';

DELETE FROM tic.provider_group WHERE source_file_id = :sfid;   -- cascades to members, rates, POS, modifiers

INSERT INTO tic.billing_code (billing_code_type, billing_code, description)
SELECT DISTINCT upper(billing_code_type), billing_code,
       CASE billing_code
         WHEN '70553' THEN 'MRI brain without then with contrast'
         WHEN '73721' THEN 'MRI lower-extremity joint (knee) without contrast'
         WHEN '45378' THEN 'Colonoscopy, diagnostic'
         WHEN '80053' THEN 'Comprehensive metabolic panel'
         WHEN '99213' THEN 'Office visit, established patient, low complexity'
       END
FROM public.stg_rates
ON CONFLICT DO NOTHING;

INSERT INTO tic.provider_group (source_file_id, provider_group_id)
SELECT :sfid, provider_group_id
FROM (SELECT provider_group_id FROM public.stg_provider_groups
      UNION
      SELECT provider_group_id FROM public.stg_rates) u;

INSERT INTO tic.provider_group_member (source_file_id, provider_group_id, tin_type, tin, npi)
SELECT DISTINCT :sfid, provider_group_id, lower(COALESCE(tin_type, '')),
       regexp_replace(COALESCE(tin, ''), '[^0-9]', '', 'g'),        -- 01-0636277 -> 010636277
       COALESCE(NULLIF(npi, ''), '')
FROM public.stg_provider_groups;

INSERT INTO tic.negotiated_rate (source_file_id, source_row, provider_group_id, billing_code_type,
                                 billing_code, negotiation_arrangement, negotiated_type,
                                 negotiated_rate, billing_class, expiration_date)
SELECT :sfid, source_row, provider_group_id, upper(billing_code_type), billing_code,
       negotiation_arrangement, negotiated_type, negotiated_rate::numeric, billing_class,
       NULLIF(expiration_date, '')::date
FROM public.stg_rates;

INSERT INTO tic.negotiated_rate_pos (rate_id, pos_code)
SELECT DISTINCT r.rate_id, btrim(p)
FROM public.stg_rates s
JOIN tic.negotiated_rate r ON r.source_file_id = :sfid AND r.source_row = s.source_row
CROSS JOIN LATERAL regexp_split_to_table(COALESCE(s.service_code, ''), '[|;,[:space:]]+') AS p
WHERE btrim(p) <> '';

INSERT INTO tic.negotiated_rate_modifier (rate_id, modifier)
SELECT DISTINCT r.rate_id, btrim(m)
FROM public.stg_rates s
JOIN tic.negotiated_rate r ON r.source_file_id = :sfid AND r.source_row = s.source_row
CROSS JOIN LATERAL regexp_split_to_table(COALESCE(s.billing_code_modifier, ''), '[|;,[:space:]]+') AS m
WHERE btrim(m) <> '';

COMMIT;

-- Reconciliation for this file: landing CSV vs 3NF tables (must match)
SELECT 'rates.csv rows'            AS check_name,
       (SELECT count(*) FROM public.stg_rates)                                AS source,
       (SELECT count(*) FROM tic.negotiated_rate WHERE source_file_id = :sfid) AS loaded
UNION ALL
SELECT 'provider_groups.csv rows (distinct)',
       (SELECT count(*) FROM (SELECT DISTINCT * FROM public.stg_provider_groups) d),
       (SELECT count(*) FROM tic.provider_group_member WHERE source_file_id = :sfid)
UNION ALL
SELECT 'distinct NPIs',
       (SELECT count(DISTINCT npi) FROM public.stg_provider_groups WHERE COALESCE(npi, '') <> ''),
       (SELECT count(DISTINCT npi) FROM tic.provider_group_member WHERE source_file_id = :sfid AND npi <> '')
UNION ALL
SELECT 'sum of negotiated_rate (cents)',
       (SELECT round(sum(negotiated_rate::numeric) * 100) FROM public.stg_rates),
       (SELECT round(sum(negotiated_rate) * 100) FROM tic.negotiated_rate WHERE source_file_id = :sfid)
UNION ALL
SELECT 'rate x POS rows', NULL,
       (SELECT count(*) FROM tic.negotiated_rate_pos p JOIN tic.negotiated_rate r USING (rate_id)
         WHERE r.source_file_id = :sfid);
