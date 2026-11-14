import json
from pathlib import Path

from ingest import manifest as mf

FIX = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIX / name).read_text())


def test_uhc_rows_classify_and_dedupe():
    rows = mf.uhc_rows(load("uhc_blobs_sample.json"), "2026-11-14")
    # 6 blobs in fixture, one is a duplicate entry
    assert len(rows) == 5
    types = sorted(r.file_type for r in rows)
    assert types == ["allowed-amounts", "in-network", "in-network", "in-network", "index"]
    dup = max(rows, key=lambda r: r.ref_count)
    assert dup.ref_count == 2
    assert all(r.payer == "uhc" for r in rows)


def test_uhc_row_fields_and_object_path():
    rows = mf.uhc_rows(load("uhc_blobs_sample.json"), "2026-11-14")
    r = next(r for r in rows if r.file_type == "in-network")
    assert r.filename_date == "2026-11-01"
    assert r.reported_bytes > 1_000_000_000
    assert r.file_key.startswith("transparency-in-coverage.uhc.com/api/v1/uhc/blobs/download/")
    assert r.object_path == f"raw/uhc/2026-11-01/{r.file_name}"


def test_bcbsil_toc_entries_filter_by_state():
    idx = load("bcbsil_index_sample.json")
    assert len(mf.bcbsil_toc_entries(idx, {"IL"})) == 2
    assert len(mf.bcbsil_toc_entries(idx, None)) == 3


def test_bcbsil_rows_strip_signature_and_dedupe():
    toc_url = "https://example.blob.core.windows.net/toc/sample_index.json"
    rows = mf.bcbsil_rows_from_toc(load("bcbsil_toc_sample.json"), toc_url, "2026-11-14")
    assert len(rows) == 7
    for r in rows:
        assert "?" not in r.file_name and "Signature" not in r.file_key
        assert "Signature" in r.url or "blob.core.windows.net" in r.url
        assert r.reported_bytes is None
    deduped = mf.dedupe(rows)
    assert len(deduped) == 6
    shared = next(r for r in deduped if r.ref_count == 2)
    assert shared.filename_date == "2026-11"
    assert shared.object_path == f"raw/bcbsil/2026-11/{shared.file_name}"


def test_parse_filename_date_variants():
    assert mf.parse_filename_date("2026-11-01_UMR_x.json.gz") == "2026-11-01"
    assert mf.parse_filename_date("2026-11_131_17B0_in-network-rates_1_of_3.json.gz") == "2026-11"
    assert mf.parse_filename_date("Oxford_evidence.pdf") == ""


def test_row_without_date_falls_back_to_snapshot():
    r = mf.ManifestRow("uhc", "other", "Oxford_x.pdf", "u", "k", "", None, "", "s", 1, "2026-11-14")
    assert r.object_path == "raw/uhc/2026-11-14/Oxford_x.pdf"


def test_csv_roundtrip(tmp_path):
    rows = mf.uhc_rows(load("uhc_blobs_sample.json"), "2026-11-14")
    rows[0].reported_bytes = None
    path = tmp_path / "m.csv"
    mf.write_csv(rows, str(path))
    assert mf.read_csv(str(path)) == rows
