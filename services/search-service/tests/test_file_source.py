"""Tests for reading file text from the file-service bucket."""

import io
from unittest.mock import MagicMock

from app.config import FileStoreConfig
from app.services.file_source import FileTextSource, object_key


def _source(body: bytes = b"", size: int | None = None) -> tuple[FileTextSource, MagicMock]:
    client = MagicMock()
    client.get_object.return_value = {
        "Body": io.BytesIO(body),
        "ContentLength": len(body) if size is None else size,
    }
    return FileTextSource(FileStoreConfig(), client=client), client


def test_object_key():
    assert object_key("u1", "f1") == "files/u1/f1"


def test_fetch_text_reads_the_owner_scoped_key():
    source, client = _source(b"vendor renewal terms")
    assert source.fetch_text("u1", "f1", "text/plain") == "vendor renewal terms"
    client.get_object.assert_called_once_with(Bucket="otterworks-files", Key="files/u1/f1")


def test_non_extractable_mime_is_not_fetched():
    source, client = _source(b"\x89PNG")
    assert source.fetch_text("u1", "f1", "image/png") == ""
    client.get_object.assert_not_called()


def test_oversized_object_is_skipped():
    source, _ = _source(b"x", size=10**12)
    assert source.fetch_text("u1", "f1", "text/plain") == ""


def test_s3_error_returns_empty():
    source, client = _source()
    client.get_object.side_effect = RuntimeError("NoSuchKey")
    assert source.fetch_text("u1", "f1", "text/plain") == ""


def test_strict_raises_on_read_error_but_not_on_missing_object():
    import pytest

    source, client = _source()
    client.get_object.side_effect = RuntimeError("timeout")
    with pytest.raises(RuntimeError):
        source.fetch_text("u1", "f1", "text/plain", strict=True)

    missing = RuntimeError("missing")
    missing.response = {"Error": {"Code": "NoSuchKey"}}
    client.get_object.side_effect = missing
    assert source.fetch_text("u1", "f1", "text/plain", strict=True) == ""
