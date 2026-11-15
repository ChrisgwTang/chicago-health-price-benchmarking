# Runbook: Cloud SQL operational store (Stream B)

Run everything from **Cloud Shell**, not `tic-ingest-vm`; the VM is busy parsing.
Project `health-price-benchmarking`, region `us-central1`.

## 1. Create the instance (one time, ~10 min)

```bash
gcloud config set project health-price-benchmarking   # "no active account"? run: gcloud auth login
gcloud services enable sqladmin.googleapis.com

gcloud sql instances create ops-pg \
  --database-version=POSTGRES_16 --edition=ENTERPRISE --tier=db-f1-micro \
  --region=us-central1 --storage-size=10GB

gcloud sql databases create ops --instance=ops-pg
gcloud sql users set-password postgres --instance=ops-pg --prompt-for-password
gcloud sql users create ops_app --instance=ops-pg --prompt-for-password   # app login
gcloud sql instances describe ops-pg --format='value(connectionName)'
# -> health-price-benchmarking:us-central1:ops-pg
```

Passwords go in `.env` only, never in a command line or in git.

## 2. Get the code and the download log into Cloud Shell

```bash
gh auth login && gh repo clone ChrisgwTang/chicago-health-price-benchmarking
cd chicago-health-price-benchmarking && git checkout <your branch>
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
cp .env.example .env
mkdir -p data/logs
gcloud storage cp gs://health-price-benchmarking-raw/logs/download_pilot_uhc.jsonl data/logs/
head -1 data/logs/download_pilot_uhc.jsonl    # check the fields
```

In `.env` set:

```
CLOUDSQL_INSTANCE_CONNECTION_NAME=health-price-benchmarking:us-central1:ops-pg
CLOUDSQL_DB=ops
CLOUDSQL_USER=ops_app
CLOUDSQL_PASSWORD=<ops_app password>
```

Leave `CLOUDSQL_HOST` blank to use the Cloud SQL Python Connector. It uses your gcloud
credentials. If it says it cannot find default credentials, run
`gcloud auth application-default login`.

## 3. Create tables and load the pilot log

```bash
python -m ops_sql init
python -m ops_sql load-log --log data/logs/download_pilot_uhc.jsonl
```

`load-log` runs in one transaction and prints a reconciliation table (log vs database,
jobs and GB per run). It exits 1 on any mismatch. Run it twice to show it is
re-runnable: the second run inserts 0 rows.

When the parser finishes, record the internal date from `summary.json` (or the file header):

```bash
python -m ops_sql set-internal-date --payer uhc \
  --file-name <Choice-Plus_8 file name> --date <last_updated_on>
```

## 4. Seed provider mappings

Once Christopher copies the parser output to the bucket:

```bash
gcloud storage cp gs://health-price-benchmarking-raw/<path>/provider_groups.csv data/
python -m ops_sql --actor <you> seed-npis --provider-groups data/provider_groups.csv --limit 20
```

Before that, you can seed one real NPI by hand: `seed-npis --npi <10 digits>`.

## 5. Commit and rollback demo (screenshots for slide 7)

From Python:

```bash
python -m ops_sql --actor <you> update-mapping --npi <NPI> \
  --set practice_zip=60612 --set is_chicago=true --reason "NPPES address is Chicago"
python -m ops_sql --actor <you> update-mapping --npi <NPI> \
  --set is_chicago=false --reason "demo" --force-error      # rolled back, nothing saved
```

Or in psql, which looks better on a slide:

```bash
gcloud sql connect ops-pg --user=ops_app --database=ops
```
```sql
\dt
SELECT source_file_id, file_name, bytes, left(sha256, 12) AS sha256, date_mismatch FROM source_file;
\set npi '<NPI>'
\i ops_sql/demo_transactions.sql
```

Demo 2 in that script updates the row, then fails on the audit insert (blank reason
violates a CHECK). `COMMIT` turns into `ROLLBACK`, and the final SELECTs show the row and
the audit count unchanged.

## 6. Stop the instance when done

```bash
gcloud sql instances patch ops-pg --activation-policy=NEVER    # stop (storage still billed)
gcloud sql instances patch ops-pg --activation-policy=ALWAYS   # start again
```

## Tests

`pytest -q` runs the unit tests. The database tests need a throwaway local Postgres 16
and are skipped unless `OPS_TEST_PG_HOST` is set. They drop the `public` schema, so never
point them at Cloud SQL.
