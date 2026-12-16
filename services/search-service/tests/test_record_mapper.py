"""Tests for the Pinecone record mapper."""

from datetime import UTC, datetime

import pytest

from app.services.record_mapper import (
    MAX_CHUNKS,
    all_record_ids,
    chunk_text,
    document_to_records,
    file_to_records,
    is_text_extractable,
    parent_id_of,
    record_id,
    to_epoch,
)


class TestToEpoch:
    @pytest.mark.parametrize(
        "value",
        [
            "2024-01-15T10:30:00Z",
            "2024-01-15T10:30:00+00:00",
            "2024-01-15T10:30:00",
            "2024-01-15T05:30:00-05:00",
            "2024-01-15T10:30:00.123456789Z",
            "2024-01-15T10:30:00.5Z",
            1705314600,
            1705314600000,
            "1705314600",
            datetime(2024, 1, 15, 10, 30, tzinfo=UTC),
        ],
    )
    def test_formats_agree(self, value):
        assert to_epoch(value) == 1705314600

    @pytest.mark.parametrize("value", [None, "", "not-a-date", True])
    def test_unparseable_is_none(self, value):
        assert to_epoch(value) is None


class TestChunkText:
    def test_empty(self):
        assert chunk_text("") == []
        assert chunk_text("   \n ") == []

    def test_short_text_is_one_chunk(self):
        assert chunk_text("one two three") == ["one two three"]

    def test_windows_overlap(self):
        words = [f"w{i}" for i in range(700)]
        chunks = chunk_text(" ".join(words))
        assert [len(c.split()) for c in chunks] == [300, 300, 200]
        assert chunks[1].split()[0] == "w250"
        assert chunks[0].split()[-50:] == chunks[1].split()[:50]
        assert chunks[-1].split()[-1] == "w699"

    def test_exact_window_has_no_trailing_chunk(self):
        assert len(chunk_text(" ".join(["w"] * 300))) == 1

    def test_overlap_must_be_smaller(self):
        with pytest.raises(ValueError):
            chunk_text("a b", chunk_tokens=5, overlap=5)


class TestIds:
    def test_round_trip(self):
        assert record_id("abc", 3) == "abc#3"
        assert parent_id_of("abc#3") == "abc"
        assert parent_id_of("a#b#12") == "a#b"

    def test_all_record_ids(self):
        ids = all_record_ids("abc")
        assert len(ids) == MAX_CHUNKS
        assert ids[0] == "abc#0"


class TestDocumentToRecords:
    DOC = {  # noqa: RUF012
        "id": "doc-1",
        "title": "Quarterly Report",
        "content": "Revenue grew this quarter.",
        "owner_id": "user-1",
        "tags": ["finance", "q1"],
        "created_at": "2024-01-15T10:30:00Z",
        "updated_at": "2024-01-16T10:30:00Z",
    }

    def test_single_chunk(self):
        (record,) = document_to_records(self.DOC)
        assert record == {
            "_id": "doc-1#0",
            "title": "Quarterly Report",
            "text": "Quarterly Report\nRevenue grew this quarter.",
            "chunk_index": 0,
            "kind": "document",
            "parent_id": "doc-1",
            "owner_id": "user-1",
            "tags": ["finance", "q1"],
            "created_at_ts": 1705314600,
            "created_at": "2024-01-15T10:30:00Z",
            "updated_at_ts": 1705401000,
            "updated_at": "2024-01-16T10:30:00Z",
        }

    def test_long_content_chunks(self):
        doc = {**self.DOC, "content": " ".join(f"w{i}" for i in range(700))}
        records = document_to_records(doc)
        assert [r["_id"] for r in records] == ["doc-1#0", "doc-1#1", "doc-1#2"]
        assert all(r["title"] == "Quarterly Report" and r["owner_id"] == "user-1" for r in records)
        assert all(r["text"].startswith("Quarterly Report\n") for r in records)

    def test_empty_content_still_indexed_by_title(self):
        (record,) = document_to_records({"id": "d", "title": "Only title"})
        assert record["text"] == "Only title"
        assert record["tags"] == []
        assert "created_at_ts" not in record
        assert None not in record.values()

    def test_chunks_capped(self):
        doc = {**self.DOC, "content": "w " * (250 * (MAX_CHUNKS + 5))}
        assert len(document_to_records(doc)) == MAX_CHUNKS


class TestFileToRecords:
    FILE = {  # noqa: RUF012
        "id": "file-1",
        "name": "invoice-4471.pdf",
        "mime_type": "application/pdf",
        "owner_id": "user-1",
        "folder_id": "folder-9",
        "tags": ["invoices"],
        "size": 2048,
        "created_at": "2024-01-15T10:30:00Z",
        "updated_at": "2024-01-15T10:30:00Z",
    }

    def test_metadata_only(self):
        (record,) = file_to_records(self.FILE)
        assert record["_id"] == "file-1#0"
        assert record["kind"] == "file"
        assert record["title"] == "invoice-4471.pdf"
        assert record["text"] == "invoice-4471.pdf\ninvoices application/pdf"
        assert record["mime_type"] == "application/pdf"
        assert record["folder_id"] == "folder-9"
        assert record["size"] == 2048

    def test_content_text_adds_chunks(self):
        records = file_to_records({**self.FILE, "content_text": "400 servo brackets"})
        assert [r["_id"] for r in records] == ["file-1#0", "file-1#1"]
        assert records[1]["text"] == "invoice-4471.pdf\n400 servo brackets"
        assert records[1]["chunk_index"] == 1

    def test_missing_optional_fields(self):
        (record,) = file_to_records({"id": "f", "name": "a.bin"})
        assert "folder_id" not in record
        assert record["size"] == 0
        assert record["text"] == "a.bin"


@pytest.mark.parametrize(
    ("mime", "expected"),
    [
        ("application/pdf", True),
        ("text/plain; charset=utf-8", True),
        ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", True),
        ("application/vnd.openxmlformats-officedocument.presentationml.presentation", True),
        ("text/csv", True),
        ("text/markdown", True),
        ("application/json", True),
        ("image/png", False),
        (None, False),
    ],
)
def test_is_text_extractable(mime, expected):
    assert is_text_extractable(mime) is expected
