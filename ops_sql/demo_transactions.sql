-- Commit and rollback demo for the check-in screenshots. Run inside psql:
--   \set npi '<a 10-digit NPI already in provider_mapping>'
--   \i ops_sql/demo_transactions.sql
-- Do not set ON_ERROR_STOP: demo 2 needs psql to keep going after the error.

\echo '=== Before ==='
SELECT npi, practice_zip, is_chicago, mapping_status, version FROM provider_mapping WHERE npi = :'npi';
SELECT count(*) AS audit_events FROM mapping_audit_event WHERE npi = :'npi';

\echo '=== Demo 1: correction + audit event commit together ==='
BEGIN;
INSERT INTO mapping_audit_event (npi, action, old_values, new_values, reason, actor, mapping_version)
SELECT npi, 'correct',
       jsonb_build_object('practice_zip', practice_zip, 'is_chicago', is_chicago, 'mapping_status', mapping_status),
       '{"practice_zip": "60612", "is_chicago": true, "mapping_status": "corrected"}'::jsonb,
       'Demo: practice address verified as Chicago', current_user, version + 1
FROM provider_mapping WHERE npi = :'npi';
UPDATE provider_mapping
SET practice_zip = '60612', is_chicago = true, mapping_status = 'corrected',
    version = version + 1, updated_at = now(), updated_by = current_user
WHERE npi = :'npi';
COMMIT;
SELECT npi, practice_zip, is_chicago, mapping_status, version FROM provider_mapping WHERE npi = :'npi';
SELECT event_id, action, new_values, mapping_version FROM mapping_audit_event WHERE npi = :'npi' ORDER BY event_id;

\echo '=== Demo 2: audit insert fails, so the UPDATE is rolled back too ==='
BEGIN;
UPDATE provider_mapping
SET is_chicago = false, mapping_status = 'excluded', version = version + 1, updated_at = now(),
    updated_by = current_user
WHERE npi = :'npi';
\echo 'Inside the transaction the row has changed:'
SELECT npi, is_chicago, mapping_status, version FROM provider_mapping WHERE npi = :'npi';
\echo 'Audit insert with an empty reason violates a CHECK constraint:'
INSERT INTO mapping_audit_event (npi, action, old_values, new_values, reason, actor, mapping_version)
VALUES (:'npi', 'exclude', NULL, '{"is_chicago": false}'::jsonb, '', current_user, 0);
COMMIT;
\echo 'After COMMIT (psql reports ROLLBACK): row and audit count are unchanged:'
SELECT npi, practice_zip, is_chicago, mapping_status, version FROM provider_mapping WHERE npi = :'npi';
SELECT count(*) AS audit_events FROM mapping_audit_event WHERE npi = :'npi';
