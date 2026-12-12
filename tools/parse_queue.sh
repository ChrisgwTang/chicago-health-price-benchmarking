#!/usr/bin/env bash
# Land each TiC file in the bucket (bronze), then stream-parse it from there.
#
# Why two steps: the publisher closes long HTTP connections (~30 min), but a
# file takes ~5 h to parse. So we download at full speed first (~5-10 min per
# 15 GB file, one download at a time per VM), recording bytes + sha256, and
# then parse from Cloud Storage, which is reliable for hours.
#
# Usage:  bash tools/parse_queue.sh <queue.tsv> [workers] [payer]
#   queue.tsv : one file per line, "url<TAB>compressed_bytes" (bytes optional)
#   workers   : parallel parsers (e2-standard-8 -> 6, e2-standard-4 -> 3)
#   payer     : folder under raw/ and silver/ (default: uhc)
#
# Re-runnable: a file whose summary.json is already in silver/ is skipped;
# a file already landed with the expected size is not downloaded again.
# Env overrides: BUCKET, CODES
set -uo pipefail

QUEUE=${1:?usage: parse_queue.sh <queue.tsv> [workers] [payer]}
WORKERS=${2:-6}
PAYER=${3:-uhc}
BUCKET=${BUCKET:-gs://health-price-benchmarking-raw}
CODES=${CODES:-70553,73721,45378,80053,99213}
LOCK=${LOCK:-/tmp/tic_download.lock}

QUEUE=$(readlink -f "$QUEUE")
cd "$(dirname "$0")/.." || exit 1
mkdir -p logs data/silver
export BUCKET CODES PAYER LOCK

object_size() {   # prints size in bytes of a GCS object, or nothing
  gcloud storage ls -l "$1" 2>/dev/null | awk 'NR==1 && $1 ~ /^[0-9]+$/ {print $1}'
}
export -f object_size

run_one() {
  local line=$1 url expected name slug out day raw size ok attempt
  url=${line%%$'\t'*}
  expected=""
  [[ "$line" == *$'\t'* ]] && expected=$(printf '%s' "${line#*$'\t'}" | tr -dc '0-9')
  name=$(basename "${url%%\?*}")
  slug=$(printf '%s' "${name%.json.gz}" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9]+/_/g' | cut -c1-120)
  out=data/silver/$slug
  day=$(printf '%s' "$name" | grep -oE '^[0-9]{4}-[0-9]{2}-[0-9]{2}' || echo undated)
  raw="$BUCKET/raw/$PAYER/$day/$name"

  if gcloud storage ls "$BUCKET/silver/$PAYER/$slug/summary.json" >/dev/null 2>&1; then
    echo "SKIP   $slug (already parsed)"
    return 0
  fi

  # ---- 1. land in bronze (one download at a time on this VM) ----
  size=$(object_size "$raw")
  if [[ -n "$size" && ( -z "$expected" || "$size" == "$expected" ) && -s "logs/$slug.source.json" ]]; then
    echo "LANDED $slug (already in bucket, $size bytes)"
  else
    ok=0
    for attempt in 1 2 3; do
      echo "DL     $slug attempt $attempt $(date -u +%FT%TZ)"
      flock -x "$LOCK" bash -c '
        curl -sSfL --retry 5 --retry-delay 10 "$1" \
          | python tools/hash_tee.py "$2" \
          | gcloud storage cp - "$3" >/dev/null 2>&1' _ "$url" "logs/$slug.source.json" "$raw"
      size=$(object_size "$raw")
      if [[ -n "$size" && ( -z "$expected" || "$size" == "$expected" ) ]] \
         && grep -q '"complete": true' "logs/$slug.source.json" 2>/dev/null; then
        ok=1; break
      fi
      echo "DL_BAD $slug got ${size:-0} bytes, expected ${expected:-?}"
      sleep 30
    done
    if [[ $ok -ne 1 ]]; then
      echo "FAIL   $slug (download incomplete after 3 attempts)"
      return 1
    fi
    echo "LANDED $slug $size bytes $(date -u +%FT%TZ)"
  fi

  # ---- 2. parse from the bucket ----
  rm -rf "$out"
  echo "START  $slug $(date -u +%FT%TZ)"
  if gcloud storage cat "$raw" \
       | python -m parse.tic_stream --codes "$CODES" --out "$out" > "logs/$slug.log" 2>&1 \
     && grep -q '"status": *"complete"' "$out/summary.json" 2>/dev/null; then
    python - "$url" "$raw" "logs/$slug.source.json" "$out/source.json" <<'PY'
import json, sys
url, raw, src, dst = sys.argv[1:5]
d = json.load(open(src))
d.update(url=url, raw_uri=raw, file_name=url.split("?")[0].rsplit("/", 1)[-1], stored=True)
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
    echo "FAIL   $slug (parse; see logs/$slug.log)"
  fi
}
export -f run_one

grep -v '^[[:space:]]*#' "$QUEUE" | sed '/^[[:space:]]*$/d' \
  | xargs -d '\n' -P "$WORKERS" -I{} bash -c 'run_one "$1"' _ {}

echo "QUEUE FINISHED $(date -u +%FT%TZ)"
