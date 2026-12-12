#!/usr/bin/env python3
"""Add up every parsed file's summary.json in the bucket: how many files are
complete, rows kept, and total decoded bytes actually streamed and parsed.

Usage:  python tools/tally_silver.py [gs://bucket] [--csv out.csv]
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess


def gcloud(*args: str) -> str:
    return subprocess.run(["gcloud", "storage", *args], capture_output=True,
                          text=True, check=True).stdout


def decoded_bytes(d: dict) -> float | None:
    """Find the decoded-size field whatever it is called (bytes or GB)."""
    for k, v in d.items():
        kl = k.lower()
        if "decoded" in kl and isinstance(v, (int, float)):
            if "gb" in kl:
                return v * 1e9
            if "tb" in kl:
                return v * 1e12
            return float(v)
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("bucket", nargs="?", default="gs://health-price-benchmarking-raw")
    ap.add_argument("--csv", default="")
    a = ap.parse_args()

    paths = gcloud("ls", f"{a.bucket}/silver/**/summary.json").split()
    rows = []
    for p in paths:
        d = json.loads(gcloud("cat", p))
        rows.append({
            "file": p.split("/silver/")[1].rsplit("/", 1)[0],
            "status": d.get("status"),
            "rows_kept": d.get("rows_kept"),
            "decoded_gb": round((decoded_bytes(d) or 0) / 1e9, 1),
            "has_decoded_field": decoded_bytes(d) is not None,
        })

    complete = [r for r in rows if r["status"] == "complete"]
    print(f"{'file':70} {'status':9} {'rows_kept':>10} {'decoded_GB':>11}")
    for r in sorted(rows, key=lambda r: r["file"]):
        print(f"{r['file'][:70]:70} {str(r['status']):9} "
              f"{r['rows_kept'] or 0:>10,} {r['decoded_gb']:>11,.1f}")
    print("-" * 104)
    print(f"complete files : {len(complete)} of {len(rows)}")
    print(f"rows kept      : {sum(r['rows_kept'] or 0 for r in complete):,}")
    print(f"decoded total  : {sum(r['decoded_gb'] for r in complete) / 1000:.3f} TB "
          f"(complete files only)")
    if any(not r["has_decoded_field"] for r in complete):
        print("NOTE: some summary.json files have no field with 'decoded' in its name; "
              "check one with: gcloud storage cat <path>")

    if a.csv:
        os.makedirs(os.path.dirname(a.csv) or ".", exist_ok=True)
        with open(a.csv, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"wrote {a.csv}")


if __name__ == "__main__":
    main()
