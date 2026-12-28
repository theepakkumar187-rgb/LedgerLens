"""Object store: local filesystem and S3 implementations behind one interface."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from ledgerlens.core.config import REPO_ROOT
from ledgerlens.core.ids import new_id
from ledgerlens.core.storage import LocalObjectStore, ObjectNotFound, S3ObjectStore, check_key


@pytest.fixture
def local_root() -> Path:
    return REPO_ROOT / ".local" / "tmp" / f"store-{new_id()}"


def test_local_store_round_trip(local_root: Path) -> None:
    store = LocalObjectStore(local_root)
    store.put("documents/ab/abc.pdf", b"%PDF", content_type="application/pdf")
    assert store.exists("documents/ab/abc.pdf")
    assert store.get("documents/ab/abc.pdf") == b"%PDF"
    assert not store.exists("documents/ab/other.pdf")
    with pytest.raises(ObjectNotFound):
        store.get("documents/ab/other.pdf")


@pytest.mark.parametrize("key", ["../etc/passwd", "/abs/path", "a//b", "a/../b", ""])
def test_keys_cannot_escape_the_store(key: str) -> None:
    with pytest.raises(ValueError, match="invalid object key"):
        check_key(key)


class _FakeS3:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, ContentType: str) -> None:  # noqa: N803
        self.objects[f"{Bucket}/{Key}"] = Body

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803
        data = self.objects[f"{Bucket}/{Key}"]

        class Body:
            def read(self) -> bytes:
                return data

        return {"Body": Body()}

    def head_object(self, *, Bucket: str, Key: str) -> None:  # noqa: N803
        if f"{Bucket}/{Key}" not in self.objects:
            raise KeyError(Key)


def test_s3_store_uses_the_bucket() -> None:
    fake = _FakeS3()
    store = S3ObjectStore(
        "docs", endpoint=None, region="us-east-1", access_key=None, secret_key=None, client=fake
    )
    store.put("documents/x.pdf", b"data", content_type="application/pdf")
    assert fake.objects == {"docs/documents/x.pdf": b"data"}
    assert store.get("documents/x.pdf") == b"data"
    assert store.exists("documents/x.pdf")
    assert not store.exists("documents/y.pdf")
