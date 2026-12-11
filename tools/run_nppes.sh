#!/usr/bin/env bash
# =============================================================================
# Build STG_PROVIDER_ATTRS.csv (NPPES practice address + Chicago flag) for every
# NPI that appears in the parsed silver provider groups, and upload it to the
# bucket. Runs in Cloud Shell or any VM with gcloud + python3; streams NPPES,
# never loads it into memory.
#
# Usage:
#   bash tools/run_nppes.sh <NPPES zip: local path or https URL>
#
# Output:
#   $WORK/npis.txt                       distinct NPIs in silver
#   $WORK/stg_provider_attrs.csv         columns of STAGING.STG_PROVIDER_ATTRS
#   gs://.../silver/nppes/<zip name>/stg_provider_attrs.csv  (+ npis.txt, log)
# =============================================================================
set -euo pipefail

BUCKET=${BUCKET:-gs://health-price-benchmarking-raw}
SRC=${1:?usage: run_nppes.sh <NPPES zip path or URL>}
WORK=${WORK:-$HOME/nppes}
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$WORK"

# 1. Distinct NPIs across every parsed file (column 4 of provider_groups.csv)
echo "[1/4] collecting NPIs from $BUCKET/silver/uhc/*/provider_groups.csv"
gcloud storage cat "$BUCKET/silver/uhc/*/provider_groups.csv" \
  | awk -F, '{gsub(/[\r"]/, "", $4)} $4 ~ /^[0-9]{10}$/ {print $4}' \
  | sort -u > "$WORK/npis.txt"
echo "      distinct NPIs: $(wc -l < "$WORK/npis.txt")"

# 2. NPPES monthly zip (download if a URL was given)
if [[ "$SRC" =~ ^https?:// ]]; then
  ZIP="$WORK/$(basename "$SRC")"
  [[ -s "$ZIP" ]] || { echo "[2/4] downloading $SRC"; curl -fL --retry 3 -o "$ZIP" "$SRC"; }
else
  ZIP="$SRC"
fi
echo "[2/4] NPPES zip: $ZIP ($(du -h "$ZIP" | cut -f1))"
TAG=$(basename "$ZIP" .zip)

# 3. Stream the main npidata file through the team's filter (Chicago rule lives there)
echo "[3/4] filtering NPPES to our NPIs"
# V.2 zips may name the file npidata_pfile_<dates>.csv or ..._V2.csv; skip the header-only file
MAIN=$(unzip -Z1 "$ZIP" | grep -Ei '^npidata_pfile_.*\.csv$' | grep -vi 'fileheader' | head -n1)
[[ -n "$MAIN" ]] || { echo "no npidata_pfile CSV in $ZIP:"; unzip -Z1 "$ZIP"; exit 1; }
echo "      main file: $MAIN"
unzip -p "$ZIP" "$MAIN" \
  | python3 "$HERE/nppes_attrs.py" --npis "$WORK/npis.txt" --out "$WORK/stg_provider_attrs.csv" \
  2>&1 | tee "$WORK/nppes_attrs.log"

# 4. Lineage: keep inputs + output next to the other silver data
DEST="$BUCKET/silver/nppes/$TAG"
echo "[4/4] uploading to $DEST/"
sha256sum "$ZIP" | awk '{print $1}' > "$WORK/nppes_zip.sha256"
gcloud storage cp "$WORK/stg_provider_attrs.csv" "$WORK/npis.txt" \
  "$WORK/nppes_attrs.log" "$WORK/nppes_zip.sha256" "$DEST/"
echo "done. rows: $(($(wc -l < "$WORK/stg_provider_attrs.csv") - 1)), Chicago: $(grep -c ',true,' "$WORK/stg_provider_attrs.csv" || true)"
