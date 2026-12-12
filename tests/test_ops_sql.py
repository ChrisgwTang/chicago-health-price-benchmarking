"""Tests for ops_sql.

Unit tests always run. Database tests need a throwaway Postgres 16 and are skipped unless
OPS_TEST_PG_HOST is set (plus optional OPS_TEST_PG_PORT/USER/PASSWORD/DB). They drop and
recreate the `public` schema, so never point them at Cloud SQL.
"""
import json
import os
from pathlib import Path

import pytest

from ops_sql import load_log as ll
from ops_sql import mapping as mp
from ops_sql.db import SCHEMA_PATH, apply_schema, split_sql

FIXTURE = Path(__file__).parent / "fixtures" / "download_log_sample.jsonl"
NPI_A, NPI_B = "1000000001", "1000000002"


# ---------- unit tests (no database) ----------

def test_read_log_fixture():
    recs = ll.read_log(str(FIXTURE))
    assert len(recs) == 5
    assert [r["status"] for r in recs].count("ok") == 3
    assert {r["run_id"] for r in recs} == {"20261114T200000Z-aaaaaa", "20261115T010000Z-bbbbbb"}


def test_read_log_rejects_ok_without_sha(tmp_path):
    rec = json.loads(FIXTURE.read_text().splitlines()[0])
    rec["sha256"] = ""
    bad = tmp_path / "bad.jsonl"
    bad.write_text(json.dumps(rec) + "\n")
    with pytest.raises(ValueError, match="no sha256"):
        ll.read_log(str(bad))


def test_read_log_names_bad_line(tmp_path):
    bad = tmp_path / "bad.jsonl"
    bad.write_text(FIXTURE.read_text().splitlines()[0] + "\n{not json\n")
    with pytest.raises(ValueError, match=":2:"):
        ll.read_log(str(bad))


def test_split_schema_has_five_tables():
    stmts = split_sql(SCHEMA_PATH.read_text())
    tables = [s for s in stmts if s.upper().startswith("CREATE TABLE")]
    assert len(tables) == 5
    assert all("IF NOT EXISTS" in s for s in stmts)


def test_npis_from_provider_groups_dedupes(tmp_path):
    p = tmp_path / "provider_groups.csv"
    p.write_text("provider_group_id,tin_type,tin,npi\n1,ein,111,1000000001\n1,ein,111,1000000002\n"
                 "2,ein,222,1000000001\n")
    assert mp.npis_from_provider_groups(str(p)) == [NPI_A, NPI_B]
    assert mp.npis_from_provider_groups(str(p), limit=1) == [NPI_A]


def test_update_mapping_validates_before_touching_db():
    with pytest.raises(mp.MappingError, match="not editable"):
        mp.update_mapping(None, NPI_A, {"npi": "x"}, actor="t", reason="r")
    with pytest.raises(mp.MappingError, match="reason"):
        mp.update_mapping(None, NPI_A, {"is_chicago": True}, actor="t", reason="  ")
    with pytest.raises(mp.MappingError, match="10 digits"):
        mp.update_mapping(None, "123", {"is_chicago": True}, actor="t", reason="r")


# ---------- database tests ----------

@pytest.fixture
def conn():
    if not os.environ.get("OPS_TEST_PG_HOST"):
        pytest.skip("set OPS_TEST_PG_HOST to run database tests")
    import pg8000.dbapi
    c = pg8000.dbapi.connect(host=os.environ["OPS_TEST_PG_HOST"],
                             port=int(os.environ.get("OPS_TEST_PG_PORT", "5432")),
                             user=os.environ.get("OPS_TEST_PG_USER", "postgres"),
                             password=os.environ.get("OPS_TEST_PG_PASSWORD"),
                             database=os.environ.get("OPS_TEST_PG_DB", "postgres"))
    cur = c.cursor()
    cur.execute("DROP SCHEMA public CASCADE")
    cur.execute("CREATE SCHEMA public")
    c.commit()
    apply_schema(c)
    yield c
    c.close()


def q(conn, sql, params=()):
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = [list(r) for r in cur.fetchall()]
    conn.rollback()
    return rows


def test_schema_is_rerunnable(conn):
    apply_schema(conn)
    names = {r[0] for r in q(conn, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
    assert names == {"source_file", "ingestion_job", "provider_mapping", "mapping_audit_event",
                     "saved_comparison"}


def test_load_log_is_idempotent_and_reconciles(conn):
    recs = ll.read_log(str(FIXTURE))
    first = ll.load_records(conn, recs)
    assert (first.jobs_inserted, first.files_inserted, first.jobs_without_file) == (5, 3, 1)
    second = ll.load_records(conn, recs)
    assert (second.jobs_inserted, second.jobs_already_loaded, second.files_inserted) == (0, 5, 0)
    assert q(conn, "SELECT count(*) FROM source_file")[0][0] == 3
    assert q(conn, "SELECT count(*) FROM ingestion_job")[0][0] == 5
    rec = ll.reconcile(conn, recs)
    assert rec.ok and [r.log_ok_bytes for r in rec.runs] == [3_500_000, 4_000_000]


def test_skipped_download_links_to_earlier_file(conn):
    ll.load_records(conn, ll.read_log(str(FIXTURE)))
    rows = q(conn, """
        SELECT j.run_id, j.source_file_id = sf.source_file_id
        FROM ingestion_job j JOIN source_file sf ON sf.file_name LIKE '%%FIXTURE-A%%'
        WHERE j.file_name LIKE '%%FIXTURE-A%%' ORDER BY j.run_id
    """)
    assert rows == [["20261114T200000Z-aaaaaa", True], ["20261115T010000Z-bbbbbb", True]]


def test_reconcile_flags_missing_rows(conn):
    recs = ll.read_log(str(FIXTURE))
    ll.load_records(conn, recs[:2])
    rec = ll.reconcile(conn, recs)
    assert not rec.ok


def test_failed_load_leaves_nothing(conn):
    recs = ll.read_log(str(FIXTURE))
    broken = [*recs[:2], {**recs[2], "payer": None}]  # NOT NULL violation on the 3rd row
    with pytest.raises(Exception):
        ll.load_records(conn, broken)
    assert q(conn, "SELECT count(*) FROM ingestion_job")[0][0] == 0
    assert q(conn, "SELECT count(*) FROM source_file")[0][0] == 0


def test_internal_date_mismatch_is_flagged(conn):
    ll.load_records(conn, ll.read_log(str(FIXTURE)))
    a = "2026-11-01_FIXTURE-A_in-network-rates.json.gz"
    b = "2026-11-01_FIXTURE-B_in-network-rates.json.gz"
    assert ll.set_internal_date(conn, "uhc", a, "2026-11-01")[0][3] is False
    assert ll.set_internal_date(conn, "uhc", b, "2026-10-28")[0][3] is True


def test_seed_writes_create_events_once(conn):
    assert mp.seed_npis(conn, [NPI_A, NPI_B], actor="test") == 2
    assert mp.seed_npis(conn, [NPI_A], actor="test") == 0
    assert q(conn, "SELECT count(*) FROM mapping_audit_event WHERE action = 'create'")[0][0] == 2


def test_update_mapping_commits_with_audit(conn):
    mp.seed_npis(conn, [NPI_A], actor="test")
    v = mp.update_mapping(conn, NPI_A, {"practice_zip": "60612", "is_chicago": True},
                          actor="kevin", reason="NPPES address is Chicago")
    assert v == 2
    assert q(conn, "SELECT practice_zip, is_chicago, mapping_status, version FROM provider_mapping")[0] == \
        ["60612", True, "corrected", 2]
    ev = q(conn, "SELECT action, old_values, new_values, mapping_version FROM mapping_audit_event "
                 "WHERE action <> 'create'")
    assert len(ev) == 1
    action, old, new, ver = ev[0]
    assert (action, ver) == ("correct", 2)
    assert old["is_chicago"] is None and new["is_chicago"] is True


def test_forced_error_rolls_back_update(conn):
    mp.seed_npis(conn, [NPI_A], actor="test")
    with pytest.raises(mp.ForcedFailure):
        mp.update_mapping(conn, NPI_A, {"is_chicago": True}, actor="kevin", reason="demo",
                          force_error=True)
    assert q(conn, "SELECT is_chicago, version FROM provider_mapping")[0] == [None, 1]
    assert q(conn, "SELECT count(*) FROM mapping_audit_event")[0][0] == 1  # only the 'create'


def test_stale_version_is_rejected(conn):
    mp.seed_npis(conn, [NPI_A], actor="test")
    mp.update_mapping(conn, NPI_A, {"is_chicago": True}, actor="a", reason="first")
    with pytest.raises(mp.MappingError, match="version 2, expected 1"):
        mp.update_mapping(conn, NPI_A, {"is_chicago": False}, actor="b", reason="second",
                          expected_version=1)
    assert q(conn, "SELECT is_chicago, version FROM provider_mapping")[0] == [True, 2]


def test_blank_reason_violates_check_in_sql(conn):
    mp.seed_npis(conn, [NPI_A], actor="test")
    cur = conn.cursor()
    with pytest.raises(Exception, match="mapping_audit_event_reason_check"):
        cur.execute("INSERT INTO mapping_audit_event (npi, action, new_values, reason, actor, mapping_version) "
                    "VALUES (%s, 'exclude', '{}'::jsonb, '', 'x', 1)", (NPI_A,))
    conn.rollback()
