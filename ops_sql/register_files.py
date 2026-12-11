#!/usr/bin/env python3
"""Register every parsed file in the OLTP state DB (Cloud SQL), as SQL on stdout.

For each gs://<bucket>/silver/<payer>/<folder>/ it reads summary.json (+ source.json when
present) and emits re-runnable SQL that
  - upserts the plan and its network into tic.plan
  - inserts the file into source_file (bytes, sha256, both dates) if it is not there yet
  - links source_file -> plan and records its silver folder (silver_uri)
  - logs one 'download' and one 'parse' row per file in ingestion_job

Usage (Cloud Shell, repo root):
  python3 ops_sql/register_files.py > /tmp/registry.sql
  psql "host=127.0.0.1 port=5433 dbname=ops user=ops_app" -v ON_ERROR_STOP=1 -f /tmp/registry.sql
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

BUCKET = os.environ.get("GCS_RAW_BUCKET", "health-price-benchmarking-raw")
RUN_ID = "parallel-2026-12"

# Files landed in November before source.json existed (already in source_file)
NOV_FILES = {
    "uhc/cp8": "2026-11-01_UMR_Third-Party-Administrator_Choice-Plus_8_in-network-rates.json.gz",
    "uhc/hca_richmond": "2026-11-01_UMR--Inc-_Third-Party-Administrator_UHC-HCA-RICHMOND-CSP_HERITAGE-CHOICE-WITH-UHC-CHOICE-PLUS-TRAVEL_-GNX_RV_in-network-rates.json.gz",
    "uhc/childrens_mn": "2026-11-01_UMR--Inc-_Third-Party-Administrator_CHILDRENS-OF-MN-NBR-DCI_HERITAGE-CHOICE-WITH-UHC-CHOICE-PLUS-TRAVEL_-PSP_RV_in-network-rates.json.gz",
}


def gs(*args: str) -> str:
    return subprocess.run(["gcloud", "storage", *args], capture_output=True, text=True).stdout


def q(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


def plan_name(file_name: str) -> str:
    n = re.sub(r"^\d{4}-\d{2}(-\d{2})?_", "", file_name)
    n = re.sub(r"^(UMR--Inc-_Third-Party-Administrator_|UMR_Third-Party-Administrator_|Blue-Cross-and-Blue-Shield-of-Illinois_)", "", n)
    return re.sub(r"_?in-network-rates.*$", "", n)


def network_name(payer: str, file_name: str) -> str:
    n = file_name.upper()
    if payer == "bcbsil":
        for key, name in [("PPO-PARTICIPATING", "BCBSIL PPO"), ("BLUE-OPTIONS", "BCBSIL Blue Options"),
                          ("TRADITIONALBLUE", "BCBSIL TraditionalBlue"), ("BLUE-HIGH-PERFORMANCE", "BCBSIL Blue High Performance"),
                          ("BLUE-ADVANTAGE-HMO", "BCBSIL Blue Advantage HMO")]:
            if key in n:
                return name
        return "BCBSIL other"
    nexus = re.search(r"_(NX[0-9A-Z]{2})_IN-NETWORK", n)
    rules = [("CHOICE-PLUS_8_IN", "Choice Plus 8"), ("HERITAGE-CHOICE", "Heritage Choice + Choice Plus travel"),
             ("CHOICE-PLUS", "Choice Plus"), ("CHOICE PLUS", "Choice Plus"), ("WITH-UHC-OPTIONS", "Options POS"),
             ("OPTIONS-PPO", "Options PPO"), ("CHOICE-EPO", "Choice EPO"), ("CORE-NETWORK", "Core"),
             ("SELECT-PLUS", "Select Plus"), ("HARVARD-PILGRIM", "Harvard Pilgrim")]
    if nexus:
        return f"Nexus ACO {nexus.group(1)}" + (" (Advocate, IL)" if "ADVOCATE" in n else "")
    for key, name in rules:
        if key in n:
            return name
    return "Other UHC network"


def main() -> None:
    paths = gs("ls", f"gs://{BUCKET}/silver/*/*/summary.json").split()
    out = ["BEGIN;"]
    n = 0
    for p in paths:
        folder_uri = p.rsplit("/", 1)[0] + "/"
        key = folder_uri.split("/silver/")[1].rstrip("/")            # e.g. uhc/cp8
        payer = key.split("/")[0]
        summary = json.loads(gs("cat", p) or "{}")
        src_raw = gs("cat", folder_uri + "source.json")
        src = json.loads(src_raw) if src_raw.strip() else {}
        file_name = src.get("file_name") or NOV_FILES.get(key)
        if not file_name:
            print(f"-- SKIP {key}: no source.json and not a known November file", file=sys.stderr)
            continue
        fdate = (re.match(r"^(\d{4}-\d{2}(-\d{2})?)", file_name) or [None, ""])[1]
        pname, net = plan_name(file_name), network_name(payer, file_name)
        out.append(f"INSERT INTO tic.plan (payer, plan_name, network_name) VALUES ({q(payer)}, {q(pname)}, {q(net)}) "
                   f"ON CONFLICT (payer, plan_name) DO UPDATE SET network_name = EXCLUDED.network_name;")
        if src.get("sha256"):
            raw_uri = src.get("raw_uri") or f"gs://{BUCKET}/raw/{payer}/{fdate}/{file_name}"
            file_key = raw_uri.split(f"gs://{BUCKET}/", 1)[-1]
            out.append(
                "INSERT INTO source_file (payer, file_key, file_name, object_uri, filename_date, internal_last_updated_on, "
                "reported_bytes, bytes, sha256, first_run_id, landed_at) "
                f"SELECT {q(payer)}, {q(file_key)}, {q(file_name)}, {q(raw_uri)}, {q(fdate)}, {q(summary.get('last_updated_on'))}, "
                f"{q(src.get('bytes'))}, {q(src.get('bytes'))}, {q(src['sha256'])}, {q(RUN_ID)}, now() "
                f"WHERE NOT EXISTS (SELECT 1 FROM source_file WHERE payer = {q(payer)} AND file_name = {q(file_name)});")
            secs = src.get("seconds") or 0
            out.append(
                "INSERT INTO ingestion_job (run_id, stage, payer, file_key, file_name, source_file_id, status, "
                "reported_bytes, bytes_written, mb_per_s, seconds) "
                f"SELECT {q(RUN_ID)}, 'download', payer, file_key, file_name, source_file_id, 'ok', bytes, bytes, "
                f"{round(src['bytes'] / 1e6 / secs, 2) if secs else 'NULL'}, {q(secs)} "
                f"FROM source_file WHERE payer = {q(payer)} AND file_name = {q(file_name)} ON CONFLICT DO NOTHING;")
        out.append(
            f"UPDATE source_file SET plan_id = (SELECT plan_id FROM tic.plan WHERE payer = {q(payer)} AND plan_name = {q(pname)}), "
            f"silver_uri = {q(folder_uri)}, "
            f"internal_last_updated_on = COALESCE(internal_last_updated_on, {q(summary.get('last_updated_on'))}) "
            f"WHERE payer = {q(payer)} AND file_name = {q(file_name)};")
        out.append(
            "INSERT INTO ingestion_job (run_id, stage, payer, file_key, file_name, source_file_id, status, "
            "bytes_written, mb_per_s, seconds) "
            f"SELECT {q(RUN_ID)}, 'parse', payer, file_key, file_name, source_file_id, {q(summary.get('status', 'unknown'))}, "
            f"{q(summary.get('bytes_read_decoded', 0))}, {q(summary.get('mb_per_s_decoded'))}, {q(summary.get('elapsed_s'))} "
            f"FROM source_file WHERE payer = {q(payer)} AND file_name = {q(file_name)} ON CONFLICT DO NOTHING;")
        n += 1
    out.append("COMMIT;")
    out.append("SELECT p.payer, p.network_name, count(*) AS files, sum(f.bytes) AS bytes "
               "FROM source_file f LEFT JOIN tic.plan p USING (plan_id) GROUP BY 1, 2 ORDER BY 1, 2;")
    print("\n".join(out))
    print(f"-- {n} files registered", file=sys.stderr)


if __name__ == "__main__":
    main()
