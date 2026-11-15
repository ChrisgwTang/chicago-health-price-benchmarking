"""Command line: python -m ops_sql {init,load-log,reconcile,set-internal-date,seed-npis,update-mapping}

  init               create the 5 tables (safe to re-run)
  load-log           load a download log (JSONL) into source_file + ingestion_job, then reconcile
  reconcile          compare a download log with the database (exit 1 on mismatch)
  set-internal-date  record a file's internal last_updated_on and show the mismatch flag
  seed-npis          add unreviewed provider mappings (from provider_groups.csv or --npi)
  update-mapping     change one mapping + write its audit event in one transaction
"""
from __future__ import annotations

import argparse
import getpass
import sys

from . import load_log as ll
from . import mapping as mp
from .db import apply_schema, connect


def _print_reconciliation(rec: ll.Reconciliation) -> None:
    print(f"{'run_id':<28} {'log jobs':>8} {'db jobs':>8} {'log ok GB':>10} {'db ok GB':>10}  check")
    for r in rec.runs:
        print(f"{r.run_id:<28} {r.log_jobs:>8} {r.db_jobs:>8} {r.log_ok_bytes / 1e9:>10.3f} "
              f"{r.db_ok_bytes / 1e9:>10.3f}  {'OK' if r.ok else 'MISMATCH'}")


def _parse_changes(pairs: list[str]) -> dict:
    out = {}
    for pair in pairs:
        if "=" not in pair:
            raise SystemExit(f"--set expects column=value, got {pair!r}")
        key, value = pair.split("=", 1)
        if key == "is_chicago":
            value = {"true": True, "false": False}.get(value.lower(), value)
        elif key == "entity_type":
            value = int(value)
        out[key] = value
    return out


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m ops_sql", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    for name in ("load-log", "reconcile"):
        sp = sub.add_parser(name)
        sp.add_argument("--log", required=True, help="e.g. data/logs/download_pilot_uhc.jsonl")
    sd = sub.add_parser("set-internal-date")
    sd.add_argument("--payer", required=True, choices=["uhc", "bcbsil"])
    sd.add_argument("--file-name", required=True)
    sd.add_argument("--date", required=True, help="last_updated_on from the file, YYYY-MM-DD")
    ss = sub.add_parser("seed-npis")
    ss.add_argument("--provider-groups", help="parser output provider_groups.csv")
    ss.add_argument("--npi", action="append", default=[], help="add one NPI (repeatable)")
    ss.add_argument("--limit", type=int, default=20)
    su = sub.add_parser("update-mapping")
    su.add_argument("--npi", required=True)
    su.add_argument("--set", action="append", default=[], metavar="COLUMN=VALUE", required=True)
    su.add_argument("--reason", required=True)
    su.add_argument("--expected-version", type=int)
    su.add_argument("--force-error", action="store_true", help="fail before the audit insert (rollback demo)")
    p.add_argument("--actor", default=getpass.getuser(), help="who is making the change (default: OS user)")
    args = p.parse_args(argv)

    conn = connect()
    try:
        if args.cmd == "init":
            n = apply_schema(conn)
            print(f"schema applied ({n} statements)")
        elif args.cmd == "load-log":
            records = ll.read_log(args.log)
            s = ll.load_records(conn, records)
            print(f"{s.lines} log lines: {s.jobs_inserted} jobs inserted, {s.jobs_already_loaded} already loaded, "
                  f"{s.files_inserted} new source_file rows, {s.jobs_without_file} jobs with no landed file")
            rec = ll.reconcile(conn, records)
            _print_reconciliation(rec)
            sys.exit(0 if rec.ok else 1)
        elif args.cmd == "reconcile":
            rec = ll.reconcile(conn, ll.read_log(args.log))
            _print_reconciliation(rec)
            sys.exit(0 if rec.ok else 1)
        elif args.cmd == "set-internal-date":
            rows = ll.set_internal_date(conn, args.payer, args.file_name, args.date)
            if not rows:
                sys.exit(f"no source_file row for {args.payer} {args.file_name}")
            for sf_id, fdate, idate, mismatch in rows:
                print(f"source_file {sf_id}: filename_date={fdate} internal={idate} "
                      f"{'MISMATCH' if mismatch else 'match'}")
        elif args.cmd == "seed-npis":
            npis = list(args.npi)
            if args.provider_groups:
                npis += mp.npis_from_provider_groups(args.provider_groups, args.limit)
            if not npis:
                sys.exit("give --provider-groups and/or --npi")
            print(f"{mp.seed_npis(conn, npis, actor=args.actor)} of {len(npis)} NPIs created")
        elif args.cmd == "update-mapping":
            try:
                v = mp.update_mapping(conn, args.npi, _parse_changes(args.set), actor=args.actor,
                                      reason=args.reason, expected_version=args.expected_version,
                                      force_error=args.force_error)
            except (mp.MappingError, mp.ForcedFailure) as exc:
                sys.exit(f"rolled back, nothing saved: {exc}")
            print(f"NPI {args.npi} committed at version {v} with its audit event")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
