"""Where landed files go: Google Cloud Storage, or a local folder for dry runs and tests.

open_write() returns a context manager. If the body raises, the partial object is
discarded (GCS resumable upload is cancelled; local .part file is deleted).
"""
from __future__ import annotations

import contextlib
import json
import os
from typing import IO, Iterator, Protocol


class Sink(Protocol):
    def size(self, path: str) -> int | None: ...
    def open_write(self, path: str, content_type: str) -> contextlib.AbstractContextManager[IO[bytes]]: ...
    def write_bytes(self, path: str, data: bytes, content_type: str) -> None: ...
    def set_metadata(self, path: str, metadata: dict[str, str]) -> None: ...
    def uri(self, path: str) -> str: ...


class LocalSink:
    def __init__(self, root: str) -> None:
        self.root = root

    def _full(self, path: str) -> str:
        return os.path.join(self.root, path)

    def size(self, path: str) -> int | None:
        full = self._full(path)
        return os.path.getsize(full) if os.path.exists(full) else None

    @contextlib.contextmanager
    def open_write(self, path: str, content_type: str) -> Iterator[IO[bytes]]:
        full = self._full(path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        part = full + ".part"
        fh = open(part, "wb")
        try:
            yield fh
        except BaseException:
            fh.close()
            os.remove(part)
            raise
        fh.close()
        os.replace(part, full)

    def write_bytes(self, path: str, data: bytes, content_type: str) -> None:
        with self.open_write(path, content_type) as fh:
            fh.write(data)

    def set_metadata(self, path: str, metadata: dict[str, str]) -> None:
        with open(self._full(path) + ".meta.json", "w", encoding="utf-8") as fh:
            json.dump(metadata, fh, indent=2)

    def uri(self, path: str) -> str:
        return os.path.abspath(self._full(path))


class GCSSink:
    def __init__(self, bucket: str, project: str | None = None, chunk_size: int = 32 * 1024 * 1024) -> None:
        from google.cloud import storage  # imported lazily so tests don't need GCP

        self.client = storage.Client(project=project)
        self.bucket = self.client.bucket(bucket)
        self.chunk_size = chunk_size

    def size(self, path: str) -> int | None:
        blob = self.bucket.get_blob(path)
        return blob.size if blob is not None else None

    def open_write(self, path: str, content_type: str):
        blob = self.bucket.blob(path)
        # BlobWriter: resumable upload; on exception inside `with`, the upload is terminated.
        return blob.open("wb", chunk_size=self.chunk_size, content_type=content_type, ignore_flush=True)

    def write_bytes(self, path: str, data: bytes, content_type: str) -> None:
        self.bucket.blob(path).upload_from_string(data, content_type=content_type)

    def set_metadata(self, path: str, metadata: dict[str, str]) -> None:
        blob = self.bucket.blob(path)
        blob.metadata = metadata
        blob.patch()

    def uri(self, path: str) -> str:
        return f"gs://{self.bucket.name}/{path}"


def content_type_for(name: str) -> str:
    if name.endswith(".gz"):
        return "application/gzip"
    if name.endswith(".json"):
        return "application/json"
    if name.endswith(".csv"):
        return "text/csv"
    return "application/octet-stream"
