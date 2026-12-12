#!/usr/bin/env python3
"""Turn an inventory / selection file (JSON, JSON Lines or CSV) into the
url<TAB>bytes TSV that make_queues.py reads. Field names are detected:
the URL is the first field whose value starts with http, the size is the
first integer field whose name contains 'size', 'bytes' or 'length'.

Usage:  python tools/manifest_to_tsv.py <input> > data/manifest_uhc.tsv
        python tools/manifest_to_tsv.py <input> --contains in-network > ...
"""
from __future__ import annotations

import argparse
import csv
import json
import sys


def records(path: str):
    with open(path) as f:
        text = f.read()
    if path.endswith(".csv"):
        yield from csv.DictReader(text.splitlines())
        return
    try:
        data = json.loads(text)
    except json.JSONDecodeError:                      # JSON Lines
        for line in text.splitlines():
            if line.strip():
                yield json.loads(line)
        return
    if isinstance(data, dict):                        # {"blobs": [...]} etc.
        lists = [v for v in data.values() if isinstance(v, list)]
        data = lists[0] if lists else [data]
    yield from data


def pick(rec: dict):
    url = next((v for v in rec.values() if isinstance(v, str) and v.startswith("http")), None)
    size = None
    for k, v in rec.items():
        if any(t in k.lower() for t in ("size", "bytes", "length")):
            try:
                size = int(v)
                break
            except (TypeError, ValueError):
                pass
    return url, size


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("--contains", default="", help="keep URLs containing this text")
    a = ap.parse_args()
    n = skipped = 0
    for rec in records(a.input):
        if not isinstance(rec, dict):
            skipped += 1
            continue
        url, size = pick(rec)
        if not url or size is None or (a.contains and a.contains.lower() not in url.lower()):
            skipped += 1
            continue
        print(f"{url}\t{size}")
        n += 1
    print(f"{n} files written, {skipped} records skipped", file=sys.stderr)


if __name__ == "__main__":
    main()
