-- Undo the demo correction from demo_transactions.sql, through the same audited path.
-- Run in the same psql session right after the demo (\set npi is still set):
--   \i ops_sql/demo_revert.sql
-- Restores the values recorded in the FIRST 'Demo:' audit event for this NPI (so it also
-- works after a rehearsal + a recording), and writes its own audit event. Nothing is
-- deleted: the audit trail keeps the demo and its reversal.
\set ON_ERROR_STOP on

BEGIN;
WITH demo AS (
  SELECT old_values FROM mapping_audit_event
  WHERE npi = :'npi' AND reason LIKE 'Demo:%'
  ORDER BY event_id LIMIT 1
)
INSERT INTO mapping_audit_event (npi, action, old_values, new_values, reason, actor, mapping_version)
SELECT p.npi, 'correct',
       jsonb_build_object('practice_zip', p.practice_zip, 'is_chicago', p.is_chicago,
                          'mapping_status', p.mapping_status),
       d.old_values, 'Revert demo correction (recording for the final video)',
       current_user, p.version + 1
FROM provider_mapping p, demo d
WHERE p.npi = :'npi';

UPDATE provider_mapping p
SET practice_zip   = d.old_values->>'practice_zip',
    is_chicago     = (d.old_values->>'is_chicago')::boolean,
    mapping_status = d.old_values->>'mapping_status',
    version        = p.version + 1,
    updated_at     = now(),
    updated_by     = current_user
FROM (SELECT old_values FROM mapping_audit_event
      WHERE npi = :'npi' AND reason LIKE 'Demo:%'
      ORDER BY event_id LIMIT 1) d
WHERE p.npi = :'npi';
COMMIT;

\unset ON_ERROR_STOP
\echo '=== Restored row and full audit trail ==='
SELECT npi, practice_zip, is_chicago, mapping_status, version FROM provider_mapping WHERE npi = :'npi';
SELECT event_id, action, reason, mapping_version, created_at::timestamp(0) AS at
FROM mapping_audit_event WHERE npi = :'npi' ORDER BY event_id;
