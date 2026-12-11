#!/usr/bin/env bash
# Cloud SQL for PostgreSQL 16: the OLTP layer, as code (scripts over clicks).
# Idempotent: creates what is missing, otherwise resizes the tier and starts the instance.
# Also lets the instance's own service account read/write the bucket, which
# `gcloud sql import csv` / `export csv` need.
#
# Usage (Cloud Shell, from the repo root; values come from .env or the environment):
#   bash infra/deploy_cloudsql.sh                     # load day: db-custom-2-7680
#   bash infra/deploy_cloudsql.sh db-f1-micro         # back to the small tier afterwards
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] && set -a && . ./.env && set +a

PROJECT=${GCP_PROJECT_ID:?set GCP_PROJECT_ID}
BUCKET=${GCS_RAW_BUCKET:?set GCS_RAW_BUCKET}
REGION=${GCP_REGION:-us-central1}
CONN=${CLOUDSQL_INSTANCE_CONNECTION_NAME:-$PROJECT:$REGION:ops-pg}
INSTANCE=${CONN##*:}
DB=${CLOUDSQL_DB:-ops}
DBUSER=${CLOUDSQL_USER:-ops_app}
TIER=${1:-db-custom-2-7680}

gcloud config set project "$PROJECT" >/dev/null
gcloud services enable sqladmin.googleapis.com >/dev/null

if gcloud sql instances describe "$INSTANCE" >/dev/null 2>&1; then
  echo "instance $INSTANCE exists: setting tier $TIER and starting it"
  gcloud sql instances patch "$INSTANCE" --tier="$TIER" --activation-policy=ALWAYS \
    --storage-auto-increase --quiet
else
  echo "creating instance $INSTANCE ($TIER)"
  gcloud sql instances create "$INSTANCE" --database-version=POSTGRES_16 --edition=ENTERPRISE \
    --tier="$TIER" --region="$REGION" --storage-size=20GB --storage-auto-increase
fi

gcloud sql databases describe "$DB" --instance="$INSTANCE" >/dev/null 2>&1 \
  || gcloud sql databases create "$DB" --instance="$INSTANCE"

if ! gcloud sql users list --instance="$INSTANCE" --format="value(name)" | grep -qx "$DBUSER"; then
  gcloud sql users create "$DBUSER" --instance="$INSTANCE" \
    --password="${CLOUDSQL_PASSWORD:?set CLOUDSQL_PASSWORD to create the app user}"
fi

SA=$(gcloud sql instances describe "$INSTANCE" --format="value(serviceAccountEmailAddress)")
gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" \
  --member="serviceAccount:$SA" --role=roles/storage.objectAdmin --format=none

echo "ready: $INSTANCE  tier=$TIER  database=$DB  user=$DBUSER"
echo "stop it when idle:  gcloud sql instances patch $INSTANCE --activation-policy=NEVER"
