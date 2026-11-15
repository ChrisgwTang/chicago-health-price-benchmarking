import csv
import gzip
import json
from pathlib import Path

import pytest

from parse.tic_stream import TicStreamParser, open_input

FIXTURE = Path(__file__).parent / "fixtures" / "tic_in_network_sample.json"
CODES = ["70553", "73721", "45378", "80053", "99213"]


def _run(path, out, **kw):
    return TicStreamParser(CODES, str(out), **kw).run(open_input(str(path)))


def _rows(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def _assert_full_result(s, out):
    assert s["status"] == "complete"
    assert s["last_updated_on"] == "2026-11-01"
    assert s["in_network_items_scanned"] == 3
    assert s["in_network_items_kept"] == 2          # 12345 dropped
    assert s["rows_kept"] == 5                      # 70553: 2 prices x 2 groups; 99213: 1 x 1
    assert s["rows_by_code"] == {"70553": 4, "99213": 1}
    assert s["rows_by_negotiated_type"] == {"negotiated": 4, "percentage": 1}
    assert s["provider_groups_referenced"] == 2
    assert s["provider_groups_resolved"] == 2
    assert s["distinct_npis"] == 3
    assert s["unattributed_rates"] == 0

    rates = _rows(out / "rates.csv")
    assert len(rates) == 5
    assert "12345" not in {r["billing_code"] for r in rates}
    pct = [r for r in rates if r["negotiated_type"] == "percentage"]
    assert len(pct) == 1
    assert pct[0]["billing_code"] == "99213"
    assert float(pct[0]["negotiated_rate"]) == 85.0
    assert pct[0]["billing_code_modifier"] == "25"
    prof = [r for r in rates if r["billing_code"] == "70553" and r["billing_class"] == "professional"]
    assert {r["provider_group_id"] for r in prof} == {"1", "2"}
    assert prof[0]["service_code"] == "11|22"

    groups = _rows(out / "provider_groups.csv")
    assert len(groups) == 3
    assert {(g["provider_group_id"], g["tin"], g["npi"]) for g in groups} == {
        ("1", "111111111", "1000000001"),
        ("1", "111111111", "1000000002"),
        ("2", "222222222", "1000000003"),
    }
    assert json.loads((out / "summary.json").read_text())["rows_kept"] == 5


def test_fixture_exact_counts(tmp_path):
    out = tmp_path / "out"
    _assert_full_result(_run(FIXTURE, out, chunk_size=64), out)


def test_provider_references_after_in_network(tmp_path):
    doc = json.loads(FIXTURE.read_text())
    reordered = {k: doc[k] for k in ["reporting_entity_name", "in_network", "provider_references", "last_updated_on"]}
    src = tmp_path / "reordered.json"
    src.write_text(json.dumps(reordered))
    out = tmp_path / "out"
    _assert_full_result(_run(src, out, chunk_size=64), out)


@pytest.mark.parametrize("chunk_size", [7, 64, 1 << 20])
@pytest.mark.parametrize("indent", [None, 4])
def test_minified_and_pretty_any_chunking(tmp_path, chunk_size, indent):
    src = tmp_path / "x.json"
    src.write_text(json.dumps(json.loads(FIXTURE.read_text()), indent=indent))
    out = tmp_path / "out"
    _assert_full_result(_run(src, out, chunk_size=chunk_size), out)


def test_gzip_input(tmp_path):
    src = tmp_path / "sample.json.gz"
    src.write_bytes(gzip.compress(FIXTURE.read_bytes()))
    out = tmp_path / "out"
    _assert_full_result(_run(src, out), out)


def test_max_minutes_writes_labeled_partial(tmp_path):
    out = tmp_path / "out"
    s = _run(FIXTURE, out, max_minutes=0, chunk_size=64)
    assert s["status"].startswith("PARTIAL")
    assert (out / "rates.csv").exists() and (out / "provider_groups.csv").exists()
    assert s["bytes_read_decoded"] == 64


def test_truncated_json_raises(tmp_path):
    src = tmp_path / "trunc.json"
    src.write_bytes(FIXTURE.read_bytes()[:-50])
    with pytest.raises(Exception):
        _run(src, tmp_path / "out")
