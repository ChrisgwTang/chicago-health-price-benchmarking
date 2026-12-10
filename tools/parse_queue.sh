#!/usr/bin/env bash
# Parse a queue of TiC files in parallel, straight from the publisher's HTTPS URL
# (nothing is stored except the small parsed output), and upload each finished
# result to the shared bucket.
#
# Usage:  bash tools/parse_queue.sh <queue.tsv> [workers] [payer]
#   queue.tsv : one file per line, "url<TAB>compressed_bytes" (bytes optional)
#   workers   : parallel parsers (e2-standard-8 -> 6, e2-standard-4 -> 3)
#   payer     : folder under silver/ (default: uhc)
#
# Re-runnable: a file whose summary.json is already in the bucket is skipped.
# Env overrides: BUCKET, CODES
set -uo pipefail

QUEUE=${1:?usage: parse_queue.sh <queue.tsv> [workers] [payer]}
WORKERS=${2:-6}
PAYER=${3:-uhc}
BUCKET=${BUCKET:-gs://health-price-benchmarking-raw}
CODES=${CODES:-70553,73721,45378,80053,99213}

QUEUE=$(readlink -f "$QUEUE")
cd "$(dirname "$0")/.." || exit 1
mkdir -p logs data/silver
export BUCKET CODES PAYER

run_one() {
  local url=$1 name slug out
  name=$(basename "${url%%\?*}" .json.gz)
  slug=$(printf '%s' "$name" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9]+/_/g' | cut -c1-120)
  out=data/silver/$slug

  if gcloud storage ls "$BUCKET/silver/$PAYER/$slug/summary.json" >/dev/null 2>&1; then
    echo "SKIP   $slug (already in bucket)"
    return 0
  fi

  rm -rf "$out"
  echo "START  $slug $(date -u +%FT%TZ)"
  # hash_tee records the exact streamed bytes + sha256 (bronze lineage) without storing the file
  if curl -sSfL --retry 5 --retry-delay 10 "$url" \
       | python tools/hash_tee.py "logs/$slug.source.json" \
       | python -m parse.tic_stream --codes "$CODES" --out "$out" > "logs/$slug.log" 2>&1 \
     && grep -q '"status": *"complete"' "$out/summary.json" 2>/dev/null; then
    python - "$url" "logs/$slug.source.json" "$out/source.json" <<'PY'
import json, sys
url, src, dst = sys.argv[1:4]
d = json.load(open(src))
d.update(url=url, file_name=url.split("?")[0].rsplit("/", 1)[-1], stored=False)
json.dump(d, open(dst, "w"), indent=2)
PY
    if gcloud storage cp "$out/rates.csv" "$out/provider_groups.csv" "$out/summary.json" \
         "$out/source.json" "$BUCKET/silver/$PAYER/$slug/" >/dev/null 2>&1; then
      echo "DONE   $slug $(date -u +%FT%TZ)"
      rm -f "$out/rates.csv" "$out/provider_groups.csv"   # keep summary.json locally
    else
      echo "UPLOAD_FAIL $slug (output kept in $out)"
    fi
  else
    echo "FAIL   $slug (see logs/$slug.log)"
  fi
}
export -f run_one

grep -v '^[[:space:]]*#' "$QUEUE" | cut -f1 | sed '/^[[:space:]]*$/d' \
  | xargs -P "$WORKERS" -I{} bash -c 'run_one "$1"' _ {}

echo "QUEUE FINISHED $(date -u +%FT%TZ)"
