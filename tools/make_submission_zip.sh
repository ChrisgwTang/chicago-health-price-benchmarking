#!/usr/bin/env bash
# Build the course submission zip: Scripts / Docs / BI / Video / README.md
#
#   bash tools/make_submission_zip.sh path/to/deck.pptx path/to/video.mp4 [ref]
#
# Code comes from `git archive <ref>` (default: main), so only committed files go in:
# no .env, no data/, no local junk. Run it after develop -> main is merged and pushed.
set -euo pipefail

DECK=${1:?usage: make_submission_zip.sh deck.pptx video.mp4 [ref]}
VIDEO=${2:?usage: make_submission_zip.sh deck.pptx video.mp4 [ref]}
REF=${3:-main}
cd "$(git rev-parse --show-toplevel)"

[[ -f "$DECK" ]]  || { echo "deck not found: $DECK" >&2; exit 1; }
[[ -f "$VIDEO" ]] || { echo "video not found: $VIDEO" >&2; exit 1; }
git rev-parse --verify -q "$REF" >/dev/null || { echo "unknown git ref: $REF" >&2; exit 1; }

NAME=chicago-health-price-benchmarking
STAGE=$(mktemp -d)
OUT="$STAGE/$NAME"
mkdir -p "$OUT"/{Scripts,Docs,BI,Video}

# Scripts: the whole committed repo at REF
git archive "$REF" | tar -x -C "$OUT/Scripts"

# README at the root of the zip
cp "$OUT/Scripts/README.md" "$OUT/README.md"

# Docs: deck, written docs, data dictionaries, ERDs and schema snapshots
cp "$DECK" "$OUT/Docs/"
cp -R "$OUT/Scripts/docs/." "$OUT/Docs/"
rm -f "$OUT"/Docs/figures/app_*.png 2>/dev/null || true     # those go to BI/

# BI: Streamlit / MCP screenshots and the EDA figures
cp "$OUT"/Scripts/docs/figures/app_*.png "$OUT/BI/" 2>/dev/null || echo "WARN: no docs/figures/app_*.png yet"
cp "$OUT"/Scripts/eda/figures/*.png "$OUT/BI/" 2>/dev/null || true

# Video
cp "$VIDEO" "$OUT/Video/"

# Last guard: nothing that looks like a secret
# (placeholders such as PASSWORD=<...> or ${...} are fine; this script itself is skipped)
if grep -rIlE "(BEGIN [A-Z ]*PRIVATE KEY|_PASSWORD=[^<\$[:space:]\"']|[a-z0-9-]+\.snowflakecomputing\.com)" "$OUT" \
     --exclude='*.example' --exclude=make_submission_zip.sh 2>/dev/null; then
  echo "STOP: possible secret or account URL in the files above" >&2
  exit 1
fi
find "$OUT" -name ".env" -o -name "*.p8" -o -name "*service-account*.json" | grep . && {
  echo "STOP: credential file in the zip" >&2; exit 1; } || true

ZIP="$(dirname "$PWD")/${NAME}_submission.zip"     # next to the repo, never inside it
rm -f "$ZIP"
(cd "$STAGE" && zip -qr "$ZIP" "$NAME")
rm -rf "$STAGE"
echo "wrote $ZIP ($(du -h "$ZIP" | cut -f1)) from $REF @ $(git rev-parse --short "$REF")"
unzip -l "$ZIP" | awk 'NR>3 {print $4}' | cut -d/ -f2 | sort | uniq -c
