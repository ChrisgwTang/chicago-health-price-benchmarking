#!/usr/bin/env python3
"""Pick TiC files to reach a decoded-size target and split them into balanced
per-VM queues for tools/parse_queue.sh.

Input: TSV manifest, one file per line: url<TAB>compressed_bytes

Example:
  python tools/make_queues.py data/manifest_uhc.tsv \
      --vms A:3,B:6,C:6,D:6 --target-decoded-tb 5.8 --outdir queues
"""
from __future__ import annotations

import argparse
import os
import re
from urllib.parse import urlparse

DONE_DEFAULT = "choice_plus_8,hca_richmond,childrens_of_mn"


def slug(url: str) -> str:
    """Same rule as parse_queue.sh: basename, drop .json.gz, lowercase, non-alnum -> _."""
    name = os.path.basename(urlparse(url).path)
    name = re.sub(r"\.json\.gz$", "", name)
    return re.sub(r"[^a-z0-9]+", "_", name.lower())[:120]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("manifest")
    ap.add_argument("--vms", default="A:3,B:6,C:6,D:6",
                    help="name:workers,... (one queue file per VM)")
    ap.add_argument("--target-decoded-tb", type=float, default=5.8,
                    help="decoded TB still needed (6.5 total minus what is done)")
    ap.add_argument("--ratio", type=float, default=19.0,
                    help="decoded / compressed (measured: CP8 20.0, HCA 19.0)")
    ap.add_argument("--min-gb", type=float, default=5.0)
    ap.add_argument("--max-gb", type=float, default=16.0,
                    help="cap so one file finishes in ~5.5 h")
    ap.add_argument("--contains", default="",
                    help="only keep URLs containing this text (case-insensitive)")
    ap.add_argument("--prefer", default="",
                    help="regex (case-insensitive); matching URLs are picked first, "
                         "e.g. 'chicago|illinois|[-_]il[-_]'")
    ap.add_argument("--exclude", default=DONE_DEFAULT,
                    help="comma list of slug fragments already parsed")
    ap.add_argument("--mbps", type=float, default=15.5,
                    help="decoded MB/s per worker, for the time estimate")
    ap.add_argument("--outdir", default="queues")
    a = ap.parse_args()

    vms = [(n, int(w)) for n, w in (x.split(":") for x in a.vms.split(","))]
    excl = [e.strip() for e in a.exclude.split(",") if e.strip()]

    files, seen = [], set()
    with open(a.manifest) as f:
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 2 or not parts[0].startswith("http"):
                continue
            url, size = parts[0].strip(), int(parts[1])
            s = slug(url)
            if s in seen or any(e in s for e in excl):
                continue
            if a.contains and a.contains.lower() not in url.lower():
                continue
            if not (a.min_gb * 1e9 <= size <= a.max_gb * 1e9):
                continue
            seen.add(s)
            files.append((url, size))

    pref = re.compile(a.prefer, re.I) if a.prefer else None
    files.sort(key=lambda x: (not (pref and pref.search(x[0])), -x[1]))
    need_compressed = a.target_decoded_tb * 1e12 / a.ratio
    picked, total = [], 0
    for url, size in files:
        if total >= need_compressed:
            break
        picked.append((url, size))
        total += size
    if total < need_compressed:
        print(f"WARNING: only {total / 1e9:.0f} GB compressed available in the size "
              f"range; widen --min-gb/--max-gb or --contains")

    # Longest-processing-time first: give each file to the VM that would finish earliest.
    load = {n: 0 for n, _ in vms}
    workers = dict(vms)
    queues = {n: [] for n, _ in vms}
    for url, size in picked:
        n = min(load, key=lambda k: (load[k] + size) / workers[k])
        queues[n].append((url, size))
        load[n] += size

    os.makedirs(a.outdir, exist_ok=True)
    n_pref = sum(1 for u, _ in picked if pref and pref.search(u))
    print(f"picked {len(picked)} files ({n_pref} matched --prefer), "
          f"{total / 1e9:.0f} GB compressed ~ {total * a.ratio / 1e12:.2f} TB decoded")
    for n, w in vms:
        path = os.path.join(a.outdir, f"queue_{n}.tsv")
        with open(path, "w") as out:
            for url, size in queues[n]:
                out.write(f"{url}\t{size}\n")
        dec = load[n] * a.ratio
        biggest = max((s for _, s in queues[n]), default=0) * a.ratio
        hours = max(dec / (w * a.mbps * 1e6), biggest / (a.mbps * 1e6)) / 3600
        print(f"  {path}: {len(queues[n])} files, {load[n] / 1e9:.0f} GB compressed, "
              f"~{dec / 1e12:.2f} TB decoded, {w} workers, ~{hours:.1f} h")


if __name__ == "__main__":
    main()
