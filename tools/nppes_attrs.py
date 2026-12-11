#!/usr/bin/env python3
"""Stream the NPPES monthly file and write provider attributes for the NPIs we use.

Reads the NPPES "npidata_pfile" CSV from stdin (or a path), keeps only the NPIs listed
in --npis, and writes STG_PROVIDER_ATTRS.csv with the columns of
HEALTH_PRICE.STAGING.STG_PROVIDER_ATTRS (warehouse/ddl.sql):

  npi, provider_name, entity_type, primary_taxonomy, practice_city, practice_state,
  practice_zip, is_chicago, mapping_status, mapping_version

Chicago rule (documented in docs/data_dictionary/warehouse.md):
  practice-location state = IL and ZIP5 in 60601-60699 (all City of Chicago ZIP codes,
  including PO-box and unique ZIPs), plus 60707 and 60827 (they straddle the city line)
  only when the practice city is CHICAGO.

Never loads the NPPES file into memory: one row at a time.

Usage:
  unzip -p NPPES_Data_Dissemination_*.zip 'npidata_pfile_*[0-9].csv' \
    | python tools/nppes_attrs.py --npis data/npis.txt --out data/stg_provider_attrs.csv
"""
from __future__ import annotations

import argparse
import csv
import io
import re
import sys

csv.field_size_limit(sys.maxsize)

OUT_COLS = ["npi", "provider_name", "entity_type", "primary_taxonomy", "practice_city",
            "practice_state", "practice_zip", "is_chicago", "mapping_status", "mapping_version"]
CHICAGO_EXTRA = {"60707", "60827"}


def find(header: list[str], *patterns: str) -> int:
    """Index of the first column whose lower-cased name contains all patterns."""
    low = [h.lower() for h in header]
    for i, h in enumerate(low):
        if all(p in h for p in patterns):
            return i
    raise SystemExit(f"column not found: {patterns}\nheader starts: {header[:12]}")


def is_chicago(state: str, zip5: str, city: str) -> bool:
    if state != "IL" or len(zip5) != 5:
        return False
    # 606xx is entirely inside the city; 60707 / 60827 count only when the city is Chicago
    return zip5.startswith("606") or (zip5 in CHICAGO_EXTRA and city == "CHICAGO")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("nppes", nargs="?", default="-", help="NPPES npidata CSV (default: stdin)")
    ap.add_argument("--npis", required=True, help="text file, one NPI per line")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    wanted = {line.strip() for line in open(a.npis) if re.fullmatch(r"\d{10}", line.strip())}
    print(f"NPIs wanted: {len(wanted):,}", file=sys.stderr)

    src = sys.stdin if a.nppes == "-" else open(a.nppes, newline="", encoding="utf-8", errors="replace")
    if a.nppes == "-":
        src = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace", newline="")
    rd = csv.reader(src)
    h = next(rd)
    i_npi = h.index("NPI") if "NPI" in h else find(h, "npi")
    i_ent = find(h, "entity type")
    i_org = find(h, "organization name", "legal")
    i_last = find(h, "last name", "legal")
    i_first = find(h, "first name")
    i_city = find(h, "practice location address", "city")
    i_state = find(h, "practice location address", "state")
    i_zip = find(h, "practice location address", "postal")
    tax = [(find(h, f"taxonomy code_{k}"), find(h, f"primary taxonomy switch_{k}")) for k in range(1, 16)]

    seen = chi = 0
    with open(a.out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(OUT_COLS)
        for n, row in enumerate(rd, 1):
            if n % 1_000_000 == 0:
                print(f"  {n:,} NPPES rows scanned, {seen:,} matched, {chi:,} Chicago", file=sys.stderr)
            npi = row[i_npi].strip()
            if npi not in wanted:
                continue
            ent = row[i_ent].strip()
            name = (row[i_org].strip() if ent == "2"
                    else ", ".join(p for p in (row[i_last].strip(), row[i_first].strip()) if p))
            primary = next((row[c].strip() for c, s in tax if row[s].strip() == "Y" and row[c].strip()),
                           row[tax[0][0]].strip())
            state = row[i_state].strip().upper()
            zip5 = re.sub(r"\D", "", row[i_zip])[:5]
            city = row[i_city].strip().upper()
            c = is_chicago(state, zip5, city)
            seen += 1
            chi += c
            w.writerow([npi, name, {"1": "individual", "2": "organization"}.get(ent, ""), primary,
                        city, state, zip5, "true" if c else "false", "nppes", 1])

    print(f"done: {seen:,} of {len(wanted):,} NPIs found in NPPES, {chi:,} in Chicago "
          f"({len(wanted) - seen:,} not found, e.g. deactivated)", file=sys.stderr)


if __name__ == "__main__":
    main()
