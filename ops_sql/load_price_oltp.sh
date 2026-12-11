#!/usr/bin/env bash
# Rebuild the OLTP layer in Cloud SQL and load representative releases into the 3NF model.
# Everything moves Cloud Storage -> Cloud SQL on the server side (`gcloud sql import csv`);
# psql runs through the Cloud SQL Auth Proxy only to execute SQL.
#
# Usage (Cloud Shell, repo root, after infra/deploy_cloudsql.sh):
#   bash ops_sql/load_price_oltp.sh uhc/cp8 uhc/<folder> bcbsil/<folder> ...
#   (folders are the ones under gs://$GCS_RAW_BUCKET/silver/)
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] && set -a && . ./.env && set +a

PROJECT=${GCP_PROJECT_ID:?set GCP_PROJECT_ID}
BUCKET=${GCS_RAW_BUCKET:?set GCS_RAW_BUCKET}
CONN=${CLOUDSQL_INSTANCE_CONNECTION_NAME:-$PROJECT:us-central1:ops-pg}
INSTANCE=${CONN##*:}
DB=${CLOUDSQL_DB:-ops}
DBUSER=${CLOUDSQL_USER:-ops_app}
export PGPASSWORD=${CLOUDSQL_PASSWORD:?set CLOUDSQL_PASSWORD}
PORT=5433

if ! pgrep -f "cloud-sql-proxy.*$CONN" >/dev/null; then
  cloud-sql-proxy --port "$PORT" "$CONN" > /tmp/cloud-sql-proxy.log 2>&1 &
  sleep 5
fi
PSQL=(psql "host=127.0.0.1 port=$PORT dbname=$DB user=$DBUSER" -X -v ON_ERROR_STOP=1)

echo "== 1. schema (state DB + 3NF price model)"
"${PSQL[@]}" -q -f ops_sql/schema.sql
"${PSQL[@]}" -q -f ops_sql/price_oltp_schema.sql

echo "== 2. register every parsed file (source_file, ingestion_job, tic.plan)"
python3 ops_sql/register_files.py > /tmp/registry.sql
"${PSQL[@]}" -q -f /tmp/registry.sql

RATE_COLS=provider_group_id,billing_code,billing_code_type,negotiation_arrangement,negotiated_type,negotiated_rate,billing_class,service_code,billing_code_modifier,expiration_date
for item in "$@"; do
  silver="gs://$BUCKET/silver/${item%/}/"
  sfid=$("${PSQL[@]}" -tA -c "SELECT source_file_id FROM source_file WHERE silver_uri = '$silver'")
  if [ -z "$sfid" ]; then echo "SKIP $item: not registered"; continue; fi
  echo "== 3. $item  (source_file_id $sfid)"
  "${PSQL[@]}" -q -c "TRUNCATE public.stg_rates RESTART IDENTITY; TRUNCATE public.stg_provider_groups;"
  gcloud sql import csv "$INSTANCE" "${silver}rates.csv" --database="$DB" --user="$DBUSER" \
    --table=stg_rates --columns="$RATE_COLS" --quiet
  gcloud sql import csv "$INSTANCE" "${silver}provider_groups.csv" --database="$DB" --user="$DBUSER" \
    --table=stg_provider_groups --quiet
  "${PSQL[@]}" -v sfid="$sfid" -f ops_sql/load_price_oltp.sql
done

echo "== 4. OLTP totals"
"${PSQL[@]}" -c "
SELECT p.payer, p.network_name, f.filename_date, f.source_file_id,
       (SELECT count(*) FROM tic.negotiated_rate r WHERE r.source_file_id = f.source_file_id) AS rates,
       (SELECT count(DISTINCT npi) FROM tic.provider_group_member m WHERE m.source_file_id = f.source_file_id) AS npis
FROM source_file f JOIN tic.plan p USING (plan_id)
WHERE EXISTS (SELECT 1 FROM tic.provider_group g WHERE g.source_file_id = f.source_file_id)
ORDER BY 1, 2, 3;"
