"""Tests for SQS consumer event normalization."""

from app.services.sqs_consumer import SQSConsumer


def test_normalize_document_restored_event():
    payload = {"id": "doc-1", "title": "Restored", "content": "Hello"}
    normalized = SQSConsumer._normalize_event(
        {"event_type": "document_restored", "payload": payload}
    )
    assert normalized == {"action": "index_document", "data": payload}


def test_normalize_document_purged_event():
    payload = {"id": "doc-1", "type": "document"}
    normalized = SQSConsumer._normalize_event(
        {"event_type": "document_purged", "payload": payload}
    )
    assert normalized == {"action": "delete", "data": payload}
