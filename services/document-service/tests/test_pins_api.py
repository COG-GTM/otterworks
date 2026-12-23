"""Tests for document pinning endpoints."""

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.pin_service import DocumentPinService, PinLimitExceededError


async def _create_doc(client: AsyncClient, owner_id: uuid.UUID, title: str = "Spec") -> str:
    resp = await client.post(
        "/api/v1/documents/",
        json={
            "title": title,
            "content": "Initial document body content",
            "owner_id": str(owner_id),
        },
    )
    assert resp.status_code == 201
    return resp.json()["id"]


async def test_pin_and_list_pinned_documents(client: AsyncClient, owner_id: uuid.UUID):
    doc_id = await _create_doc(client, owner_id, title="Q4 Roadmap")

    # Add a comment and a second version to verify summary counts
    comment_resp = await client.post(
        f"/api/v1/documents/{doc_id}/comments",
        json={"author_id": str(owner_id), "content": "Looks good"},
    )
    assert comment_resp.status_code == 201

    update_resp = await client.put(
        f"/api/v1/documents/{doc_id}",
        json={"title": "Q4 Roadmap (Final)", "content": "Updated body content here"},
    )
    assert update_resp.status_code == 200

    pin_resp = await client.post(
        f"/api/v1/documents/{doc_id}/pin",
        json={"label": "important"},
    )
    assert pin_resp.status_code == 201
    pin_data = pin_resp.json()
    assert pin_data["document_id"] == doc_id
    assert pin_data["label"] == "important"
    assert pin_data["position"] == 1

    list_resp = await client.get("/api/v1/documents/pinned")
    assert list_resp.status_code == 200
    body = list_resp.json()
    assert body["total"] == 1
    assert body["page"] == 1
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert item["document_id"] == doc_id
    assert item["title"] == "Q4 Roadmap (Final)"
    assert item["version"] == 2
    assert item["version_count"] == 2
    assert item["comment_count"] == 1
    assert item["label"] == "important"


async def test_pin_document_is_idempotent(client: AsyncClient, owner_id: uuid.UUID):
    doc_id = await _create_doc(client, owner_id, title="Runbook")

    first = await client.post(f"/api/v1/documents/{doc_id}/pin", json={"label": "ops"})
    assert first.status_code == 201

    second = await client.post(f"/api/v1/documents/{doc_id}/pin", json={"label": "oncall"})
    assert second.status_code == 201
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["label"] == "oncall"


async def test_unpin_document(client: AsyncClient, owner_id: uuid.UUID):
    doc_id = await _create_doc(client, owner_id, title="Draft")

    pin_resp = await client.post(f"/api/v1/documents/{doc_id}/pin")
    assert pin_resp.status_code == 201

    del_resp = await client.delete(f"/api/v1/documents/{doc_id}/pin")
    assert del_resp.status_code == 204

    missing_resp = await client.delete(f"/api/v1/documents/{doc_id}/pin")
    assert missing_resp.status_code == 404

    list_resp = await client.get("/api/v1/documents/pinned")
    assert list_resp.status_code == 200
    assert list_resp.json()["items"] == []


async def test_pin_nonexistent_document_returns_404(client: AsyncClient):
    resp = await client.post(f"/api/v1/documents/{uuid.uuid4()}/pin")
    assert resp.status_code == 404


async def test_pin_endpoints_require_authentication(client: AsyncClient, owner_id: uuid.UUID):
    doc_id = await _create_doc(client, owner_id, title="Private")

    assert (await client.get("/api/v1/documents/pinned", auth=None)).status_code == 401
    assert (await client.post(f"/api/v1/documents/{doc_id}/pin", auth=None)).status_code == 401
    assert (await client.delete(f"/api/v1/documents/{doc_id}/pin", auth=None)).status_code == 401


async def test_pin_limit_enforced(
    client: AsyncClient, db_session: AsyncSession, owner_id: uuid.UUID
):
    doc1 = uuid.UUID(await _create_doc(client, owner_id, title="Doc 1"))
    doc2 = uuid.UUID(await _create_doc(client, owner_id, title="Doc 2"))
    doc3 = uuid.UUID(await _create_doc(client, owner_id, title="Doc 3"))

    service = DocumentPinService(db_session)
    await service.pin_document(owner_id, doc1, max_pins=2)
    await service.pin_document(owner_id, doc2, max_pins=2)

    with pytest.raises(PinLimitExceededError):
        await service.pin_document(owner_id, doc3, max_pins=2)
