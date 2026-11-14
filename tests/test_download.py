import gzip
import hashlib
import json
import os

import requests

from ingest.download import download_one, run_batch
from ingest.manifest import ManifestRow
from ingest.storage import LocalSink

PAYLOAD = gzip.compress(b'{"reporting_entity_name":"fixture","in_network":[]}' * 1000)


class Resp:
    def __init__(self, body, status=200):
        self.body, self.status_code = body, status
        self.headers = {"Content-Length": str(len(body))}
        self.closed = False

    def iter_content(self, chunk_size):
        for i in range(0, len(self.body), 1000):  # small chunks to exercise streaming
            yield self.body[i:i + 1000]

    def close(self):
        self.closed = True


class FakeHttp:
    def __init__(self, responses):
        self.responses = list(responses)
        self.urls = []

    def get(self, url, **kw):
        self.urls.append(url)
        out = self.responses.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


def row(name="2026-11-01_test_in-network-rates.json.gz", size=len(PAYLOAD)):
    return ManifestRow("uhc", "in-network", name, f"https://x/{name}", f"x/{name}", "2026-11-01",
                       size, "", "s", 1, "2026-11-14")


def test_streams_file_hashes_and_writes_metadata(tmp_path):
    sink = LocalSink(str(tmp_path))
    rec = download_one(row(), FakeHttp([Resp(PAYLOAD)]), sink, "run1")
    assert rec.status == "ok"
    assert rec.bytes_written == len(PAYLOAD)
    assert rec.sha256 == hashlib.sha256(PAYLOAD).hexdigest()
    landed = tmp_path / "raw/uhc/2026-11-01/2026-11-01_test_in-network-rates.json.gz"
    assert landed.read_bytes() == PAYLOAD
    meta = json.loads(landed.with_name(landed.name + ".meta.json").read_text())
    assert meta["sha256"] == rec.sha256 and meta["filename_date"] == "2026-11-01"


def test_skips_file_already_landed_with_matching_size(tmp_path):
    sink = LocalSink(str(tmp_path))
    http = FakeHttp([Resp(PAYLOAD)])
    download_one(row(), http, sink, "run1")
    rec = download_one(row(), http, sink, "run2")
    assert rec.status == "skipped_exists"
    assert len(http.urls) == 1  # no second request


def test_size_mismatch_discards_partial_file(tmp_path):
    sink = LocalSink(str(tmp_path))
    rec = download_one(row(size=len(PAYLOAD) + 5), FakeHttp([Resp(PAYLOAD)]), sink, "run1")
    assert rec.status == "size_mismatch"
    files = [f for _, _, fs in os.walk(tmp_path) for f in fs]
    assert files == []  # no object, no .part left behind


def test_non_gzip_body_is_rejected(tmp_path):
    sink = LocalSink(str(tmp_path))
    html = b"<html>rate limited</html>"
    rec = download_one(row(size=len(html)), FakeHttp([Resp(html)]), sink, "run1")
    assert rec.status == "not_gzip"
    assert sink.size(row().object_path) is None


def test_batch_continues_after_a_failure_and_logs_every_file(tmp_path):
    sink = LocalSink(str(tmp_path / "landing"))
    rows = [row("2026-11-01_a_in-network-rates.json.gz"), row("2026-11-01_b_in-network-rates.json.gz")]
    http = FakeHttp([requests.ConnectionError("reset"), Resp(PAYLOAD)])
    log_path = tmp_path / "log.jsonl"
    recs = run_batch(rows, http, sink, str(log_path), log_object="logs/test.jsonl")
    assert [r.status for r in recs] == ["http_error", "ok"]
    lines = [json.loads(line) for line in log_path.read_text().splitlines()]
    assert [line["status"] for line in lines] == ["http_error", "ok"]
    assert (tmp_path / "landing/logs/test.jsonl").read_text() == log_path.read_text()
