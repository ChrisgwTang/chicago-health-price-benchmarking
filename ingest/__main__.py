"""Command line: python -m ingest {inventory,select,download} ...

  inventory  snapshot a payer's published inventory and write a manifest CSV
  select     choose a bounded batch of files from a manifest
  download   stream a batch into GCS (or a local folder with --local-root)
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import date

from . import manifest as mf
from .config import Settings
from .download import run_batch
from .http import PoliteSession
from .select import GB, Selection, select
from .storage import GCSSink, LocalSink, Sink

UHC_INVENTORY_URL = "https://transparency-in-coverage.uhc.com/api/v1/uhc/blobs/"
BCBSIL_INDEX_URL = "https://www.bcbsil.com/content/dam/bcbs/mrf/si-filelist.json"

log = logging.getLogger("ingest")


def make_sink(args: argparse.Namespace, settings: Settings) -> Sink:
    if args.local_root:
        return LocalSink(args.local_root)
    if not settings.bucket:
        sys.exit("Set GCS_RAW_BUCKET in .env, or pass --local-root for a local dry run.")
    return GCSSink(settings.bucket, project=settings.gcp_project)


def make_http(settings: Settings) -> PoliteSession:
    return PoliteSession(min_interval=settings.request_delay, max_retries=settings.max_retries,
                         user_agent=settings.user_agent)


def cmd_inventory(args: argparse.Namespace, settings: Settings) -> None:
    sink, http = make_sink(args, settings), make_http(settings)
    snap = args.snapshot_date or date.today().isoformat()
    os.makedirs(args.out_dir, exist_ok=True)

    if args.payer == "uhc":
        resp = http.get(UHC_INVENTORY_URL)
        raw = resp.content
        sink.write_bytes(f"inventory/{snap}/uhc_blobs.json", raw, "application/json")
        rows = mf.uhc_rows(json.loads(raw), snap, source=f"inventory/{snap}/uhc_blobs.json")
    else:
        resp = http.get(BCBSIL_INDEX_URL)
        raw = resp.content
        sink.write_bytes(f"inventory/{snap}/bcbsil_index.json", raw, "application/json")
        states = set(args.states.split(",")) if args.states else None
        entries = mf.bcbsil_toc_entries(json.loads(raw), states)
        if args.max_tocs:
            entries = entries[: args.max_tocs]
        log.info("fetching %d BCBSIL TOC files (1 request/%.1fs)", len(entries), settings.request_delay)
        rows = []
        for i, e in enumerate(entries, 1):
            try:
                toc_raw = http.get(e["url"]).content
            except Exception as exc:  # noqa: BLE001
                log.warning("TOC failed %s: %s", e["url"], exc)
                continue
            sink.write_bytes(f"inventory/{snap}/bcbsil_toc/{mf.file_name_from_url(e['url'])}", toc_raw,
                             "application/json")
            rows.extend(mf.bcbsil_rows_from_toc(json.loads(toc_raw), e["url"], snap))
            if i % 50 == 0:
                log.info("  %d/%d TOCs, %d distinct files so far", i, len(entries), len(mf.dedupe(list(rows))))
        rows = mf.dedupe(rows)
        if args.head_sizes:
            log.info("HEAD for %d files to get sizes", len(rows))
            for r in rows:
                try:
                    cl = http.head(r.url).headers.get("Content-Length")
                    r.reported_bytes = int(cl) if cl and cl.isdigit() else None
                except Exception as exc:  # noqa: BLE001
                    log.warning("HEAD failed %s: %s", r.file_name, exc)

    local = os.path.join(args.out_dir, f"{args.payer}_{snap}.csv")
    mf.write_csv(rows, local)
    with open(local, "rb") as fh:
        sink.write_bytes(f"manifests/{args.payer}_{snap}.csv", fh.read(), "text/csv")
    in_net = [r for r in rows if r.file_type == "in-network"]
    known = sum(r.reported_bytes or 0 for r in in_net)
    log.info("manifest %s: %d files, %d in-network (%.2f TB reported)", local, len(rows), len(in_net), known / 1e12)


def cmd_select(args: argparse.Namespace, settings: Settings) -> None:
    rows = mf.read_csv(args.manifest)
    sel = Selection(
        file_type=args.file_type or None,
        include=args.include, exclude=args.exclude,
        min_bytes=int(args.min_gb * GB) if args.min_gb is not None else None,
        max_bytes=int(args.max_gb * GB) if args.max_gb is not None else None,
        max_files=args.max_files,
        max_total_bytes=int(args.max_total_gb * GB) if args.max_total_gb is not None else None,
        order=args.order,
    )
    batch = select(rows, sel)
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    mf.write_csv(batch, args.out)
    total = sum(r.reported_bytes or 0 for r in batch)
    print(f"{len(batch)} files, {total / 1e9:.1f} GB -> {args.out}")
    for r in batch:
        size = f"{r.reported_bytes / 1e9:8.2f} GB" if r.reported_bytes else "     ? GB"
        print(f"  {size}  {r.file_name}")


def cmd_download(args: argparse.Namespace, settings: Settings) -> None:
    sink, http = make_sink(args, settings), make_http(settings)
    rows = mf.read_csv(args.batch)
    os.makedirs(args.log_dir, exist_ok=True)
    name = os.path.splitext(os.path.basename(args.batch))[0]
    log_path = os.path.join(args.log_dir, f"download_{name}.jsonl")
    records = run_batch(rows, http, sink, log_path, log_object=f"logs/download_{name}.jsonl",
                        max_hours=args.max_hours)
    ok = [r for r in records if r.status in ("ok", "skipped_exists")]
    print(f"{len(ok)}/{len(records)} files landed, {sum(r.bytes_written for r in ok) / 1e9:.1f} GB. Log: {log_path}")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m ingest", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--local-root", help="write to this local folder instead of GCS (dry runs)")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("inventory", help="snapshot a payer inventory into a manifest")
    pi.add_argument("--payer", choices=["uhc", "bcbsil"], required=True)
    pi.add_argument("--states", default="IL", help="BCBSIL only: comma-separated states (default IL)")
    pi.add_argument("--max-tocs", type=int, help="BCBSIL only: fetch at most N employer TOCs")
    pi.add_argument("--head-sizes", action="store_true", help="BCBSIL only: HEAD each file for its size")
    pi.add_argument("--snapshot-date", help="override snapshot date (YYYY-MM-DD)")
    pi.add_argument("--out-dir", default="data/manifests")

    ps = sub.add_parser("select", help="choose a bounded batch from a manifest")
    ps.add_argument("--manifest", required=True)
    ps.add_argument("--file-type", default="in-network")
    ps.add_argument("--include", help="regex on file name + description (case-insensitive)")
    ps.add_argument("--exclude", help="regex to drop")
    ps.add_argument("--min-gb", type=float)
    ps.add_argument("--max-gb", type=float)
    ps.add_argument("--max-files", type=int)
    ps.add_argument("--max-total-gb", type=float)
    ps.add_argument("--order", choices=["name", "size"], default="name")
    ps.add_argument("--out", required=True)

    pd = sub.add_parser("download", help="stream a batch into GCS")
    pd.add_argument("--batch", required=True)
    pd.add_argument("--log-dir", default="data/logs")
    pd.add_argument("--max-hours", type=float, help="stop starting new files after this many hours")

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    settings = Settings.from_env()
    {"inventory": cmd_inventory, "select": cmd_select, "download": cmd_download}[args.cmd](args, settings)


if __name__ == "__main__":
    main()
