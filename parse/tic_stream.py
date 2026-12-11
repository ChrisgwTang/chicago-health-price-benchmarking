"""Stream a TiC in-network-rates JSON file and keep only the target billing codes.

One read pass over the input. A regex router finds where the top-level
`provider_references` and `in_network` arrays start and hands each byte to
exactly one C-level ijson coroutine, so it works in either order without
parsing the file twice.

Memory is bounded: in_network is parsed one `negotiated_rates` entry at a time
(never a whole in_network item, which can be GBs for common codes). The item's
billing_code / billing_code_type / negotiation_arrangement are picked up by a
byte regex; the byte stream is split at each of those keys so every
negotiated_rate is attributed to the item it belongs to. This relies on those
scalar keys preceding `negotiated_rates` inside each item, which is the CMS
schema order every payer we've seen uses.

Outputs (in --out):
  rates.csv            one row per negotiated price x provider_group_id
  provider_groups.csv  provider_group_id, tin_type, tin, npi (only groups referenced by kept rates)
  summary.json         run stats for the slides

Usage:
  gcloud storage cat "$F" | gunzip | python -m parse.tic_stream \
      --codes 70553,73721,45378,80053,99213 --out data/silver/cp8 --max-minutes 90
  python -m parse.tic_stream --input file.json.gz --codes ... --out ...
Gzip input is auto-detected, but piping through `gunzip` puts decompression on
its own core and is faster.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import os
import re
import shutil
import sys
import time
from collections import Counter

import ijson
csv.field_size_limit(sys.maxsize)
RATE_COLS = [
    "provider_group_id", "billing_code", "billing_code_type", "negotiation_arrangement",
    "negotiated_type", "negotiated_rate", "billing_class", "service_code",
    "billing_code_modifier", "expiration_date",
]
GROUP_COLS = ["provider_group_id", "tin_type", "tin", "npi"]
CHUNK = 1 << 20  # 1 MiB
OVERLAP = 256    # bytes held back so a section key split across chunks is still found
SECTION_RES = {
    "in_network": re.compile(rb'"in_network"\s*:\s*\['),
    "provider_references": re.compile(rb'"provider_references"\s*:\s*\[\s*\{'),
}
LUO_RE = re.compile(rb'"last_updated_on"\s*:\s*"([^"]*)"')
ITEM_KEY_RE = re.compile(rb'"(negotiation_arrangement|billing_code_type|billing_code)"\s*:\s*"((?:[^"\\]|\\.)*)"')
SECTION_PREFIX = {
    "in_network": "in_network.item.negotiated_rates.item",
    "provider_references": "provider_references.item",
}


def open_input(path: str | None):
    """Return a binary stream; transparently gunzip if the input is gzip."""
    raw = sys.stdin.buffer if path in (None, "-") else open(path, "rb")
    if raw.peek(2)[:2] == b"\x1f\x8b":
        return gzip.GzipFile(fileobj=raw)
    return raw


def _join(v) -> str:
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        return "|".join(str(x) for x in v)
    return str(v)


class TicStreamParser:
    def __init__(self, codes, out_dir, max_minutes=None, chunk_size=CHUNK,
                 progress_every_s=60, log=sys.stderr):
        self.codes = {c.strip() for c in codes if c.strip()}
        self.out_dir = out_dir
        self.max_minutes = max_minutes
        self.chunk_size = chunk_size
        self.progress_every_s = progress_every_s
        self.log = log

        self.bytes_read = 0
        self.items_scanned = 0
        self.items_kept = 0
        self.rows_kept = 0
        self.rows_by_code = Counter()
        self.rows_by_negotiated_type = Counter()
        self.rows_by_billing_class = Counter()
        self.referenced: set[str] = set()
        self.refs_seen = 0
        self.remote_refs = 0
        self.inline_seq = 0
        self.last_updated_on = None
        self.cur = {"billing_code": None, "billing_code_type": "", "negotiation_arrangement": ""}
        self.unattributed_rates = 0

    # ---- writers -------------------------------------------------------
    def _write_group(self, gid: str, pg: dict):
        tin = pg.get("tin") or {}
        # Compact temp format: one row per group, NPIs '|'-joined; expanded in _filter_groups.
        npis = pg.get("npi") or []
        self.groups_w.writerow([gid, tin.get("type", ""), tin.get("value", ""),
                                "|".join(str(n) for n in npis)])

    def _on_item_key(self, key: bytes, value: bytes):
        k = key.decode()
        v = value.decode("utf-8", "replace").strip()
        self.cur[k] = v
        if k == "billing_code":
            self.items_scanned += 1
            if v in self.codes:
                self.items_kept += 1

    def _on_negotiated_rate(self, nr: dict):
        code = self.cur["billing_code"]
        if code is None:
            self.unattributed_rates += 1
            return
        if code not in self.codes:
            return
        gids = [str(g) for g in (nr.get("provider_references") or [])]
        for pg in nr.get("provider_groups") or []:  # inline groups (allowed by schema)
            self.inline_seq += 1
            gid = f"inline-{self.inline_seq}"
            self._write_group(gid, pg)
            gids.append(gid)
        self.referenced.update(gids)
        for p in nr.get("negotiated_prices") or []:
            base = [
                code,
                self.cur["billing_code_type"],
                self.cur["negotiation_arrangement"],
                p.get("negotiated_type", ""),
                p.get("negotiated_rate", ""),
                p.get("billing_class", ""),
                _join(p.get("service_code")),
                _join(p.get("billing_code_modifier")),
                p.get("expiration_date", ""),
            ]
            for gid in gids:
                self.rates_w.writerow([gid] + base)
            n = len(gids)
            self.rows_kept += n
            self.rows_by_code[code] += n
            self.rows_by_negotiated_type[p.get("negotiated_type", "")] += n
            self.rows_by_billing_class[p.get("billing_class", "")] += n

    def _on_provider_ref(self, ref: dict):
        self.refs_seen += 1
        groups = ref.get("provider_groups")
        if not groups:
            if ref.get("location"):
                self.remote_refs += 1
            return
        gid = str(ref.get("provider_group_id"))
        for pg in groups:
            self._write_group(gid, pg)

    # ---- main loop -----------------------------------------------------
    def run(self, stream) -> dict:
        os.makedirs(self.out_dir, exist_ok=True)
        rates_path = os.path.join(self.out_dir, "rates.csv")
        groups_tmp = os.path.join(self.out_dir, "provider_groups_all.csv.gz.tmp")
        self._groups_tmp = groups_tmp
        groups_path = os.path.join(self.out_dir, "provider_groups.csv")

        # Byte router: each top-level section is parsed by exactly one C coroutine.
        # A section's coroutine is started at its key with a synthetic "{" so the
        # bytes it sees form a valid JSON object; it is stopped when the next
        # section begins. Inner `provider_references` are arrays of ints, so
        # SECTION_RES["provider_references"] (requires "[{") only matches the top-level one.
        handlers = {"in_network": self._on_negotiated_rate, "provider_references": self._on_provider_ref}
        st = {"name": None, "coro": None, "items": None}
        seen: set[str] = set()

        def drain():
            if st["items"]:
                h = handlers[st["name"]]
                for it in st["items"]:
                    h(it)
                del st["items"][:]

        def send(data: bytes):
            if data:
                st["coro"].send(data)
                drain()

        def feed(data: bytes):
            if st["coro"] is None or not data:
                return
            if st["name"] != "in_network":
                send(data)
                return
            # Split at item-level keys: all negotiated_rates of the previous item
            # are complete (and drained) before the next item's keys are applied.
            pos = 0
            for m in ITEM_KEY_RE.finditer(data):
                send(data[pos:m.start()])
                self._on_item_key(m.group(1), m.group(2))
                pos = m.start()
            send(data[pos:])

        def stop_active():
            if st["coro"] is not None:
                try:
                    st["coro"].close()  # mid-document: incomplete by design
                except Exception:
                    pass
                drain()
            st.update(name=None, coro=None, items=None)

        def start(name: str):
            stop_active()
            items = ijson.sendable_list()
            coro = ijson.items_coro(items, SECTION_PREFIX[name], use_float=True)
            coro.send(b"{")
            st.update(name=name, coro=coro, items=items)

        def route(buf: bytes, final: bool) -> bytes:
            if self.last_updated_on is None:
                m = LUO_RE.search(buf)
                if m:
                    self.last_updated_on = m.group(1).decode("utf-8", "replace")
            while True:
                best = None
                for name, rx in SECTION_RES.items():
                    if name in seen:
                        continue
                    m = rx.search(buf)
                    if m and (best is None or m.start() < best[1]):
                        best = (name, m.start())
                if best is None:
                    break
                name, pos = best
                feed(buf[:pos])
                seen.add(name)
                start(name)
                buf = buf[pos:]
            if final:
                feed(buf)
                return b""
            cut = len(buf) - OVERLAP
            if cut <= 0:
                return buf
            if st["name"] == "in_network":  # never split an item key across feeds
                for m in ITEM_KEY_RE.finditer(buf, max(0, cut - OVERLAP)):
                    if m.start() >= cut:
                        break
                    if m.end() > cut:
                        cut = m.start()
                        break
            feed(buf[:cut])
            return buf[cut:]

        t0 = time.monotonic()
        deadline = t0 + self.max_minutes * 60 if self.max_minutes is not None else None
        next_progress = t0 + self.progress_every_s
        complete = False
        pending = b""

        with open(rates_path, "w", newline="") as rf, gzip.open(groups_tmp, "wt", newline="", compresslevel=1) as gf:
            self.rates_w = csv.writer(rf)
            self.groups_w = csv.writer(gf)
            self.rates_w.writerow(RATE_COLS)

            while True:
                chunk = stream.read(self.chunk_size)
                if not chunk:
                    complete = True
                    break
                self.bytes_read += len(chunk)
                pending = route(pending + chunk, final=False)

                now = time.monotonic()
                if now >= next_progress:
                    self._progress(now - t0)
                    next_progress = now + self.progress_every_s
                if deadline is not None and now >= deadline:
                    break

            if complete:
                route(pending, final=True)
                if st["coro"] is not None:
                    st["coro"].close()  # raises if the JSON is truncated -- we want to know
                    drain()
                if "in_network" not in seen:
                    raise ValueError("no top-level in_network array found -- not an in-network-rates file?")

        elapsed = time.monotonic() - t0
        groups_resolved, npis = self._filter_groups(groups_tmp, groups_path)
        os.remove(groups_tmp)

        summary = {
            "status": "complete" if complete else f"PARTIAL (hit --max-minutes={self.max_minutes})",
            "codes": sorted(self.codes),
            "last_updated_on": self.last_updated_on,
            "bytes_read_decoded": self.bytes_read,
            "gb_read_decoded": round(self.bytes_read / 1e9, 3),
            "elapsed_s": round(elapsed, 1),
            "mb_per_s_decoded": round(self.bytes_read / 1e6 / elapsed, 2) if elapsed else None,
            "in_network_items_scanned": self.items_scanned,
            "in_network_items_kept": self.items_kept,
            "rows_kept": self.rows_kept,
            "rows_by_code": dict(self.rows_by_code),
            "rows_by_negotiated_type": dict(self.rows_by_negotiated_type),
            "rows_by_billing_class": dict(self.rows_by_billing_class),
            "unattributed_rates": self.unattributed_rates,
            "provider_references_seen": self.refs_seen,
            "provider_references_remote": self.remote_refs,
            "provider_groups_referenced": len(self.referenced),
            "provider_groups_resolved": groups_resolved,
            "distinct_npis": npis,
        }
        with open(os.path.join(self.out_dir, "summary.json"), "w") as f:
            json.dump(summary, f, indent=2)
        return summary

    def _filter_groups(self, src, dst):
        resolved, npis = set(), set()
        with gzip.open(src, "rt", newline="") as fi, open(dst, "w", newline="") as fo:
            w = csv.writer(fo)
            w.writerow(GROUP_COLS)
            for gid, tin_type, tin, npi_list in csv.reader(fi):
                if gid not in self.referenced:
                    continue
                resolved.add(gid)
                for npi in (npi_list.split("|") if npi_list else [""]):
                    w.writerow([gid, tin_type, tin, npi])
                    if npi:
                        npis.add(npi)
        return len(resolved), len(npis)

    def _progress(self, elapsed):
        try:
            tmp_gb = os.path.getsize(self._groups_tmp) / 1e9
        except OSError:
            tmp_gb = 0.0
        try:
            free_gb = shutil.disk_usage(self.out_dir).free / 1e9
        except OSError:
            free_gb = float("nan")
        print(f"[{elapsed/60:6.1f} min] {self.bytes_read/1e9:8.2f} GB decoded | "
              f"{self.bytes_read/1e6/elapsed:6.1f} MB/s | refs {self.refs_seen:,} | "
              f"items {self.items_scanned:,} | kept {self.items_kept:,} | rows {self.rows_kept:,} | "
              f"tmp {tmp_gb:.2f} GB | disk free {free_gb:.1f} GB", file=self.log, flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", default="-", help="path to .json or .json.gz, or '-' for stdin (default)")
    ap.add_argument("--codes", default=os.environ.get("SERVICE_CODES", ""),
                    help="comma-separated billing codes (default: $SERVICE_CODES)")
    ap.add_argument("--out", required=True, help="output directory")
    ap.add_argument("--max-minutes", type=float, default=None,
                    help="stop after N minutes and write a labeled partial sample")
    ap.add_argument("--chunk-mb", type=float, default=1.0)
    args = ap.parse_args(argv)

    codes = [c for c in args.codes.split(",") if c.strip()]
    if not codes:
        ap.error("no billing codes: pass --codes or set SERVICE_CODES")
    if ijson.backend != "yajl2_c":
        print(f"WARNING: ijson backend is {ijson.backend!r}, not 'yajl2_c' (~10x slower)",
              file=sys.stderr)

    parser = TicStreamParser(codes, args.out, args.max_minutes, int(args.chunk_mb * (1 << 20)))
    summary = parser.run(open_input(args.input))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
