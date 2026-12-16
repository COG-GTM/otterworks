"""Tests for the SQS consumer: event normalisation and dual-write routing."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from app.services.backends.dual_backend import DualBackend
from app.services.indexer import Indexer
from app.services.sqs_consumer import SQSConsumer
from tests.test_indexer import FakeBackend, FakeFileText, _response

QUEUE = "http://localstack:4566/000000000000/otterworks-search-events"
OWNER = "11111111-1111-1111-1111-111111111111"
FILE_ID = "22222222-2222-2222-2222-222222222222"
DOC_ID = "33333333-3333-3333-3333-333333333333"


def sns(event: dict[str, Any]) -> dict[str, Any]:
    """Wrap an event the way SNS delivers it to the queue."""
    body = {"Type": "Notification", "TopicArn": "arn:aws:sns:us-east-1:0:otterworks-events",
            "Message": json.dumps(event)}
    return {"MessageId": "m-1", "ReceiptHandle": "rh-1", "Body": json.dumps(body)}


def raw(event: dict[str, Any]) -> dict[str, Any]:
    return {"MessageId": "m-1", "ReceiptHandle": "rh-1", "Body": json.dumps(event)}


def document_event(event_type: str, **payload: Any) -> dict[str, Any]:
    return {"event_type": event_type, "timestamp": "2026-01-01T00:00:00Z", "payload": payload}


def file_event(event_type: str, **fields: Any) -> dict[str, Any]:
    return {"eventType": event_type, "fileId": FILE_ID, "ownerId": OWNER,
            "timestamp": "2026-01-01T00:00:00Z", **fields}


UPLOAD = {"folderId": None, "name": "census.txt", "mimeType": "text/plain", "sizeBytes": 22}


@pytest.fixture()
def dual() -> DualBackend:
    return DualBackend(FakeBackend("meili"), FakeBackend("pinecone"))


@pytest.fixture()
def consumer(dual: DualBackend) -> SQSConsumer:
    file_text = FakeFileText({(OWNER, FILE_ID): "quarterly otter census"})
    return SQSConsumer(indexer=Indexer(dual, file_text), queue_url=QUEUE)


@pytest.fixture()
def sqs() -> MagicMock:
    return MagicMock()


def stores(dual: DualBackend) -> tuple[FakeBackend, FakeBackend]:
    return dual.primary, dual.secondary  # type: ignore[return-value]


class TestDocumentEvents:
    def test_created_and_updated_write_both(self, consumer, dual, sqs):
        consumer._process_message(sqs, sns(document_event(
            "document_created", id=DOC_ID, title="Plan", content="v1", owner_id=OWNER,
            created_at="2026-01-01T00:00:00Z", updated_at="2026-01-01T00:00:00Z",
        )))
        consumer._process_message(sqs, sns(document_event(
            "document_updated", id=DOC_ID, title="Plan", content="v2", owner_id=OWNER,
            created_at="2026-01-01T00:00:00Z", updated_at="2026-01-02T00:00:00Z",
        )))
        for backend in stores(dual):
            assert list(backend.store["document"]) == [DOC_ID]
            assert backend.store["document"][DOC_ID]["content"] == "v2"
            assert backend.store["document"][DOC_ID]["owner_id"] == OWNER
        assert sqs.delete_message.call_count == 2

    def test_redelivery_is_idempotent(self, consumer, dual, sqs):
        message = sns(document_event("document_created", id=DOC_ID, title="Plan", content="v1"))
        consumer._process_message(sqs, message)
        snapshot = dict(dual.secondary.store["document"])
        consumer._process_message(sqs, message)
        assert dual.secondary.store["document"] == snapshot

    def test_deleted_removes_from_both(self, consumer, dual, sqs):
        consumer._process_message(sqs, sns(document_event(
            "document_created", id=DOC_ID, title="Plan", content="v1")))
        consumer._process_message(sqs, sns(document_event(
            "document_deleted", id=DOC_ID, type="document")))
        for backend in stores(dual):
            assert backend.store["document"] == {}


class TestFileEvents:
    def test_uploaded_writes_both_with_content_text(self, consumer, dual, sqs):
        consumer._process_message(sqs, raw(file_event("file_uploaded", **UPLOAD)))
        for backend in stores(dual):
            stored = backend.store["file"][FILE_ID]
            assert stored["name"] == "census.txt"
            assert stored["mime_type"] == "text/plain"
            assert stored["owner_id"] == OWNER
            assert stored["size"] == 22
            assert stored["content_text"] == "quarterly otter census"
        sqs.delete_message.assert_called_once_with(QueueUrl=QUEUE, ReceiptHandle="rh-1")

    def test_renamed_file_is_updated_in_both(self, consumer, dual, sqs):
        consumer._process_message(sqs, raw(file_event("file_uploaded", **UPLOAD)))
        consumer._process_message(sqs, raw(file_event(
            "file_updated", **{**UPLOAD, "name": "census-2026.txt"})))
        for backend in stores(dual):
            assert list(backend.store["file"]) == [FILE_ID]
            assert backend.store["file"][FILE_ID]["name"] == "census-2026.txt"
            assert backend.store["file"][FILE_ID]["content_text"] == "quarterly otter census"

    def test_trashed_removes_and_restored_reindexes_in_both(self, consumer, dual, sqs):
        consumer._process_message(sqs, raw(file_event("file_uploaded", **UPLOAD)))
        consumer._process_message(sqs, raw(file_event("file_trashed")))
        for backend in stores(dual):
            assert backend.store["file"] == {}
        consumer._process_message(sqs, raw(file_event("file_restored", **UPLOAD)))
        for backend in stores(dual):
            assert backend.store["file"][FILE_ID]["content_text"] == "quarterly otter census"

    def test_deleted_removes_from_both(self, consumer, dual, sqs):
        consumer._process_message(sqs, raw(file_event("file_uploaded", **UPLOAD)))
        consumer._process_message(sqs, raw(file_event("file_deleted")))
        for backend in stores(dual):
            assert backend.store["file"] == {}

    def test_moved_updates_folder_in_both(self, consumer, dual, sqs):
        consumer._process_message(sqs, raw(file_event("file_uploaded", **UPLOAD)))
        source = {
            "id": FILE_ID, "name": "census.txt", "mime_type": "text/plain", "size_bytes": 22,
            "folder_id": "folder-9", "owner_id": OWNER, "is_trashed": False,
            "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-03T00:00:00Z",
        }
        with patch("app.services.indexer.requests.get", return_value=_response(200, source)):
            consumer._process_message(sqs, raw({
                "eventType": "file_moved", "fileId": FILE_ID, "ownerId": OWNER,
                "folderId": "folder-9",
            }))
        for backend in stores(dual):
            stored = backend.store["file"][FILE_ID]
            assert stored["folder_id"] == "folder-9"
            assert stored["name"] == "census.txt"
            assert stored["content_text"] == "quarterly otter census"
        assert sqs.delete_message.call_count == 2

    def test_moved_is_retried_when_file_service_is_down(self, consumer, dual, sqs):
        with patch("app.services.indexer.requests.get", return_value=_response(503)):
            consumer._process_message(sqs, raw({
                "eventType": "file_moved", "fileId": FILE_ID, "ownerId": OWNER,
                "folderId": "folder-9",
            }))
        sqs.delete_message.assert_not_called()

    def test_moved_is_retried_when_file_service_returns_invalid_json(self, consumer, dual, sqs):
        bad = _response(200)
        bad.json.side_effect = ValueError("not json")
        with patch("app.services.indexer.requests.get", return_value=bad):
            consumer._process_message(sqs, raw({
                "eventType": "file_moved", "fileId": FILE_ID, "ownerId": OWNER,
                "folderId": "folder-9",
            }))
        sqs.delete_message.assert_not_called()

    def test_shared_is_ignored(self, consumer, dual, sqs):
        consumer._process_message(sqs, raw(file_event("file_shared", sharedWith="someone")))
        for backend in stores(dual):
            assert backend.store == {"document": {}, "file": {}}
        sqs.delete_message.assert_called_once()


class TestNormalizeEvent:
    def test_file_moved_camel_case(self):
        event = SQSConsumer._normalize_event({
            "eventType": "file_moved", "fileId": FILE_ID, "ownerId": OWNER, "folderId": None,
        })
        assert event == {
            "action": "move_file",
            "data": {"id": FILE_ID, "owner_id": OWNER, "folder_id": None},
        }

    def test_file_moved_snake_case(self):
        event = SQSConsumer._normalize_event({
            "event_type": "file_moved", "payload": {"id": FILE_ID, "folder_id": "f"},
        })
        assert event == {"action": "move_file", "data": {"id": FILE_ID, "folder_id": "f"}}

    def test_snake_case_file_delete_defaults_to_file_type(self):
        event = SQSConsumer._normalize_event({
            "event_type": "file_trashed", "payload": {"id": FILE_ID},
        })
        assert event == {"action": "delete", "data": {"id": FILE_ID, "type": "file"}}

    def test_indexer_format_passes_through(self):
        body = {"action": "index_document", "data": {"id": "d", "title": "t"}}
        assert SQSConsumer._normalize_event(body) == body


class TestFailureHandling:
    def test_invalid_json_is_dropped(self, consumer, sqs):
        consumer._process_message(sqs, {"MessageId": "m", "ReceiptHandle": "rh", "Body": "{"})
        sqs.delete_message.assert_called_once()

    def test_invalid_payload_is_dropped(self, consumer, dual, sqs):
        consumer._process_message(sqs, raw(file_event("file_uploaded", name="")))
        sqs.delete_message.assert_called_once()
        assert dual.primary.store["file"] == {}

    def test_primary_failure_keeps_the_message_for_retry(self, consumer, dual, sqs):
        dual.primary.index_file = MagicMock(side_effect=RuntimeError("meili down"))
        consumer._process_message(sqs, raw(file_event("file_uploaded", **UPLOAD)))
        sqs.delete_message.assert_not_called()

    def test_secondary_failure_does_not_block_the_primary(self, consumer, dual, sqs):
        dual.secondary.index_file = MagicMock(side_effect=RuntimeError("pinecone down"))
        consumer._process_message(sqs, raw(file_event("file_uploaded", **UPLOAD)))
        assert FILE_ID in dual.primary.store["file"]
        sqs.delete_message.assert_called_once()
