# Ingest runbook: landing TiC files in GCS

The ingest stage does three things, each a subcommand of `python -m ingest`:

1. **inventory**: snapshot what a payer publishes today and write a manifest (one row per file).
2. **select**: choose a bounded batch from the manifest (by name pattern, size, count, total GB).
3. **download**: stream each file into GCS, recording bytes, sha256, timing and status.

Raw files never touch local disk and are never loaded into memory. HTTP requests are
spaced at least `REQUEST_DELAY_SECONDS` apart, with retries and exponential backoff.

## GCS layout

```
gs://$GCS_RAW_BUCKET/
  inventory/<snapshot>/uhc_blobs.json         publisher inventory as fetched (kept)
  inventory/<snapshot>/bcbsil_index.json
  inventory/<snapshot>/bcbsil_toc/*.json      employer TOC files (kept)
  manifests/<payer>_<snapshot>.csv            parsed manifest (kept)
  raw/<payer>/<release>/<file>.json.gz        landed files (deleted after 45 days)
  logs/download_<batch>.jsonl                 one line per file per run (kept)
```

`<release>` is the date prefix of the file name (`2026-11-01` for UHC, `2026-11` for
BCBSIL). If a file name has no date, it is the snapshot date. The publisher's internal
`last_updated_on` date is read later by the parser, and both dates are kept.

## One-time setup (about an hour)

1. **Project and budget.** Use a dedicated GCP project for the team. In the console,
   go to Billing → Budgets & alerts and create alerts at about $50 and $150.
2. **Bucket and service account.**
   ```bash
   GCP_PROJECT_ID=<project> GCS_RAW_BUCKET=<bucket> bash infra/setup_gcp.sh
   ```
   This creates a Standard bucket in `us-central1` with public access blocked, soft
   delete off, a lifecycle rule that deletes `raw/` after 45 days, and a service account
   that can write to this bucket only.
3. **VM** (in the same region as the bucket; downloads into GCP are free):
   ```bash
   GCP_PROJECT_ID=<project> bash infra/create_vm.sh
   gcloud compute ssh tic-ingest-vm --zone us-central1-a --project <project>
   ```
4. **On the VM** (Debian 12 ships Python 3.11):
   ```bash
   sudo apt-get update && sudo apt-get install -y git python3-venv tmux
   git clone https://github.com/ChrisgwTang/chicago-health-price-benchmarking.git
   cd chicago-health-price-benchmarking
   python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
   cp .env.example .env    # set GCP_PROJECT_ID and GCS_RAW_BUCKET
   ```
   The VM authenticates as its attached service account, so you don't need a key file
   there.

## Overnight pilot

Run inside `tmux` so it survives disconnecting (`tmux new -s ingest`, then detach with
Ctrl-b d and reattach with `tmux attach -t ingest`).

```bash
# 1. Snapshot inventories (UHC: one 40 MB request; BCBSIL: 1 request per employer TOC)
python -m ingest inventory --payer uhc
python -m ingest inventory --payer bcbsil --states IL --max-tocs 50 --head-sizes

# 2. Choose a bounded pilot batch (check the printed list before downloading)
python -m ingest select --manifest data/manifests/uhc_$(date +%F).csv \
  --include 'UMR.*choice.?plus' --max-files 12 --max-total-gb 200 \
  --out data/batches/pilot_uhc.csv

# 3. Download (re-running is safe: files already landed with the right size are skipped)
python -m ingest download --batch data/batches/pilot_uhc.csv --max-hours 10
```

Add `--local-root /tmp/landing` to any command for a dry run without GCS.

## Next morning

```bash
gcloud storage ls -l gs://$GCS_RAW_BUCKET/raw/uhc/** | tail -3           # files + total bytes
gcloud storage cat gs://$GCS_RAW_BUCKET/logs/download_pilot_uhc.jsonl \
  | python3 -c "import sys,json;[print(r['status'],round(r['bytes_written']/1e9,2),'GB',r['mb_per_s'],'MB/s',r['file_name'][:60]) for r in map(json.loads,sys.stdin)]"
# Decoded size of one file (run on the VM; streams, nothing stored):
gcloud storage cat gs://$GCS_RAW_BUCKET/raw/uhc/2026-11-01/<file>.json.gz | gunzip | wc -c
```

Then **stop the VM**:
`gcloud compute instances stop tic-ingest-vm --zone us-central1-a --project <project>`.

## Cost guardrails

- Only download selected batches. All of UMR's in-network files add up to ~92 TB, and
  the Choice Plus subset alone is ~10.9 TB (Nov 2026 inventory).
- `raw/` is deleted after 45 days. Re-download from the inventory if needed.
- Stop the VM between runs. A stopped VM bills only for its 20 GB disk.
- Never copy `raw/` out of GCP (internet egress costs ~$0.08–0.12/GB).
