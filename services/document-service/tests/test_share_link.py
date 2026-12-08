"""Tests for read-only share-link tokens."""

import hashlib
import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.services.share_link import ShareLinkService

LEGACY_SALT = "otterworks-share"


@pytest.fixture
async def documents(db_session: AsyncSession, owner_id: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    first = Document(title="First", content="one", owner_id=owner_id)
    second = Document(title="Second", content="two", owner_id=owner_id)
    db_session.add_all([first, second])
    await db_session.commit()
    return first.id, second.id


@pytest.fixture
def service(db_session: AsyncSession) -> ShareLinkService:
    return ShareLinkService(db_session)


async def test_minted_token_verifies(service, documents, owner_id):
    doc_id, _ = documents
    token = await service.mint_token(doc_id, owner_id)
    assert await service.verify_token(doc_id, token) is True


async def test_token_is_stable_across_calls(service, documents, owner_id):
    doc_id, _ = documents
    token = await service.mint_token(doc_id, owner_id)
    assert await service.verify_token(doc_id, token) is True
    assert await service.verify_token(doc_id, token) is True


async def test_each_mint_returns_a_new_random_token(service, documents, owner_id):
    doc_id, _ = documents
    first = await service.mint_token(doc_id, owner_id)
    second = await service.mint_token(doc_id, owner_id)
    assert first != second
    assert len(first) >= 43
    assert await service.verify_token(doc_id, first) is True
    assert await service.verify_token(doc_id, second) is True


async def test_token_of_another_document_is_rejected(service, documents, owner_id):
    doc_id, other_id = documents
    other_token = await service.mint_token(other_id, owner_id)
    assert await service.verify_token(doc_id, other_token) is False


async def test_garbage_token_is_rejected(service, documents):
    doc_id, _ = documents
    assert await service.verify_token(doc_id, "not-a-token") is False


async def test_token_is_not_stored_in_plaintext(service, documents, owner_id, db_session):
    doc_id, _ = documents
    token = await service.mint_token(doc_id, owner_id)
    from sqlalchemy import select

    from app.models.document import ShareLink

    stored = (await db_session.scalars(select(ShareLink.token_hash))).all()
    assert stored == [hashlib.sha256(token.encode()).hexdigest()]


async def test_revoked_token_is_rejected(service, documents, owner_id):
    doc_id, _ = documents
    token = await service.mint_token(doc_id, owner_id)
    assert await service.revoke_tokens(doc_id) == 1
    assert await service.verify_token(doc_id, token) is False


async def _create_shared_document(client, owner_id: uuid.UUID) -> tuple[str, dict[str, str]]:
    created = await client.post(
        "/api/v1/documents/",
        json={"title": "Shared", "content": "body", "owner_id": str(owner_id)},
    )
    return created.json()["id"], {"Authorization": "Bearer token", "X-User-ID": str(owner_id)}


@pytest.mark.asyncio
async def test_share_endpoint_round_trip(client, owner_id: uuid.UUID, monkeypatch):
    # tests/test_documents_api.py sets JWT_SECRET at import time, which switches the
    # app off the X-User-ID fallback for the whole session. Drop it here so the
    # identity path this test exercises is the same whichever tests ran first.
    monkeypatch.delenv("JWT_SECRET", raising=False)
    doc_id, headers = await _create_shared_document(client, owner_id)

    minted = await client.post(f"/api/v1/documents/{doc_id}/share", headers=headers)
    assert minted.status_code == 200
    token = minted.json()["token"]

    shared = await client.get(
        "/api/v1/documents/shared", params={"document_id": doc_id, "token": token}
    )
    assert shared.status_code == 200
    assert shared.json()["id"] == doc_id

    denied = await client.get(
        "/api/v1/documents/shared", params={"document_id": doc_id, "token": "wrong"}
    )
    assert denied.status_code == 403


@pytest.mark.asyncio
async def test_offline_derived_md5_token_is_rejected(client, owner_id: uuid.UUID, monkeypatch):
    """Regression: md5("<id>:otterworks-share")[:16] must not open a document."""
    monkeypatch.delenv("JWT_SECRET", raising=False)
    doc_id, _ = await _create_shared_document(client, owner_id)
    forged = hashlib.md5(f"{doc_id}:{LEGACY_SALT}".encode(), usedforsecurity=False).hexdigest()[:16]

    response = await client.get(
        "/api/v1/documents/shared", params={"document_id": doc_id, "token": forged}
    )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_revoked_share_link_stops_working(client, owner_id: uuid.UUID, monkeypatch):
    monkeypatch.delenv("JWT_SECRET", raising=False)
    doc_id, headers = await _create_shared_document(client, owner_id)
    token = (await client.post(f"/api/v1/documents/{doc_id}/share", headers=headers)).json()[
        "token"
    ]

    revoked = await client.delete(f"/api/v1/documents/{doc_id}/share", headers=headers)
    assert revoked.status_code == 200
    assert revoked.json() == {"document_id": doc_id, "revoked": 1}

    response = await client.get(
        "/api/v1/documents/shared", params={"document_id": doc_id, "token": token}
    )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_only_the_owner_can_revoke_share_links(client, owner_id: uuid.UUID, monkeypatch):
    monkeypatch.delenv("JWT_SECRET", raising=False)
    doc_id, _ = await _create_shared_document(client, owner_id)
    stranger = {"Authorization": "Bearer token", "X-User-ID": str(uuid.uuid4())}

    response = await client.delete(f"/api/v1/documents/{doc_id}/share", headers=stranger)
    assert response.status_code == 403
