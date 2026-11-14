#!/usr/bin/env bash
# One-time GCP setup for the ingest stage. Safe to re-run: existing resources are kept.
# Usage: GCP_PROJECT_ID=my-project GCS_RAW_BUCKET=my-bucket bash infra/setup_gcp.sh
set -euo pipefail

: "${GCP_PROJECT_ID:?set GCP_PROJECT_ID}"
: "${GCS_RAW_BUCKET:?set GCS_RAW_BUCKET}"
REGION="${GCP_REGION:-us-central1}"
SA_NAME="${SA_NAME:-tic-ingest}"
SA="${SA_NAME}@${GCP_PROJECT_ID}.iam.gserviceaccount.com"
P=(--project "$GCP_PROJECT_ID")
HERE="$(cd "$(dirname "$0")" && pwd)"

echo "== enabling APIs"
gcloud services enable storage.googleapis.com compute.googleapis.com iam.googleapis.com "${P[@]}"

echo "== bucket gs://$GCS_RAW_BUCKET ($REGION)"
if ! gcloud storage buckets describe "gs://$GCS_RAW_BUCKET" "${P[@]}" >/dev/null 2>&1; then
  gcloud storage buckets create "gs://$GCS_RAW_BUCKET" "${P[@]}" \
    --location="$REGION" --default-storage-class=STANDARD \
    --uniform-bucket-level-access --public-access-prevention \
    --soft-delete-duration=0
fi
# raw/ objects are deleted 45 days after upload; inventory/, manifests/, logs/ are kept.
# Soft delete off: otherwise deleted raw files keep billing for 7 more days.
gcloud storage buckets update "gs://$GCS_RAW_BUCKET" "${P[@]}" \
  --lifecycle-file="$HERE/lifecycle.json" --clear-soft-delete

echo "== service account $SA"
if ! gcloud iam service-accounts describe "$SA" "${P[@]}" >/dev/null 2>&1; then
  gcloud iam service-accounts create "$SA_NAME" "${P[@]}" --display-name="TiC ingest (bucket writer)"
fi
# Access to this one bucket only, not project-wide storage.
gcloud storage buckets add-iam-policy-binding "gs://$GCS_RAW_BUCKET" "${P[@]}" \
  --member="serviceAccount:$SA" --role="roles/storage.objectAdmin" >/dev/null

echo "== done. Next: set a billing budget alert in the console, then run infra/create_vm.sh"
