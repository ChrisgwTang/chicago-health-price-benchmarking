#!/usr/bin/env python3
"""Pass stdin through to stdout unchanged while counting bytes and computing
sha256, then write {"bytes": N, "sha256": "..."} to the given JSON file.

Used in parse_queue.sh so a file that is streamed (never stored) still gets
the same bronze-layer lineage as a landed file: exact bytes and checksum.

  curl -sSfL URL | python tools/hash_tee.py logs/x.source.json | python -m parse.tic_stream ...
"""
import hashlib
import json
import sys
import time

CHUNK = 1 << 20


def main() -> None:
    out_path = sys.argv[1]
    sha = hashlib.sha256()
    n = 0
    t0 = time.time()
    src, dst = sys.stdin.buffer, sys.stdout.buffer
    complete = True
    try:
        while True:
            buf = src.read(CHUNK)
            if not buf:
                break
            sha.update(buf)
            n += len(buf)
            dst.write(buf)
        dst.flush()
    except BrokenPipeError:          # parser stopped early: record it as incomplete
        complete = False
    with open(out_path, "w") as f:
        json.dump({"bytes": n, "sha256": sha.hexdigest(), "complete": complete,
                   "seconds": round(time.time() - t0, 1)}, f)


if __name__ == "__main__":
    main()
