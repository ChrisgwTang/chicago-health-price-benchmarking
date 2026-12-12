#!/usr/bin/env bash
# Export the OLTP tables from Cloud SQL to Cloud Storage, so Snowflake can keep an
# OLTP copy next to the warehouse and every Gold number can be checked against it.
# Server-side (`gcloud sql export csv`); files have no header row.
#
# Usage (Cloud Shell, repo root):  bash ops_sql/export_oltp.sh
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] && set -a && . ./.env && set +a

PROJECT=${GCP_PROJECT_ID:?set GCP_PROJECT_ID}
BUCKET=${GCS_RAW_BUCKET:?set GCS_RAW_BUCKET}
CONN=${CLOUDSQL_INSTANCE_CONNECTION_NAME:-$PROJECT:us-central1:ops-pg}
INSTANCE=${CONN##*:}
DB=${CLOUDSQL_DB:-ops}
OUT="gs://$BUCKET/oltp_export/$(date -u +%Y-%m-%d)"

for t in public.source_file public.ingestion_job tic.plan tic.billing_code tic.provider_group \
         tic.provider_group_member tic.negotiated_rate tic.negotiated_rate_pos tic.negotiated_rate_modifier; do
  echo "== $t"
  gcloud sql export csv "$INSTANCE" "$OUT/${t#*.}.csv" --database="$DB" \
    --query="SELECT * FROM $t" --quiet
done
gcloud storage ls -l "$OUT/"
echo "exported to $OUT"
