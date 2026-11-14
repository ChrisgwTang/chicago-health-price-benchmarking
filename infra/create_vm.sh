#!/usr/bin/env bash
# Small VM next to the bucket that runs overnight downloads. It uses the attached
# service account, so no key file is needed on the VM.
# Usage: GCP_PROJECT_ID=my-project bash infra/create_vm.sh
set -euo pipefail

: "${GCP_PROJECT_ID:?set GCP_PROJECT_ID}"
ZONE="${GCP_ZONE:-us-central1-a}"
VM="${VM_NAME:-tic-ingest-vm}"
MACHINE="${VM_MACHINE_TYPE:-e2-standard-2}"
SA="${SA_NAME:-tic-ingest}@${GCP_PROJECT_ID}.iam.gserviceaccount.com"

gcloud compute instances create "$VM" --project "$GCP_PROJECT_ID" --zone "$ZONE" \
  --machine-type "$MACHINE" \
  --image-family debian-12 --image-project debian-cloud \
  --boot-disk-size 20GB \
  --service-account "$SA" --scopes cloud-platform \
  --labels purpose=tic-ingest

echo "VM $VM created. Stop it when a run finishes:"
echo "  gcloud compute instances stop $VM --zone $ZONE --project $GCP_PROJECT_ID"
