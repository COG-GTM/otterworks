"""Tests for read-only share-link tokens."""

import hashlib
import uuid

import pytest
from sqlalchemy import select

from app.models.document import Document, ShareLink
from app.services.share_link import ShareLinkService

DOC_ID = "11111111-1111-4111-8111-111111111111"
OTHER_DOC_ID = "22222222-2222-4222-8222-222222222222"
# The salt the service used to fall back to; it shipped in the source.
LEGACY_PUBLIC_SALT = "otterworks-share"


def _offline_forged_token(document_id: str) -> str:
    digest = hashlib.md5(
        f"{document_id}:{LEGACY_PUBLIC_SALT}".encode(), usedforsecurity=False
    )
    return digest.hexdigest()[:16]


@pytest.fixture
async def service(db_session):
    for doc_id in (DOC_ID, OTHER_DOC_ID):
        db_session.add(
            Document(id=uuid.UUID(doc_id), title="Doc", content="", owner_id=uuid.uuid4())
        )
    await db_session.commit()
    return ShareLinkService(db_session)


@pytest.fixture
def no_jwt_secret(monkeypatch):
    # tests/test_documents_api.py sets JWT_SECRET at import time, which switches the
    # app off the X-User-ID fallback for the whole session. Drop it here so the
    # identity path these tests exercise is the same whichever tests ran first.
    monkeypatch.delenv("JWT_SECRET", raising=False)


async def test_minted_token_verifies(service):
    assert await service.verify_token(DOC_ID, await service.mint_token(DOC_ID)) is True


async def test_token_is_stable_across_calls(service):
    """A link keeps working after the owner mints another one."""
    first = await service.mint_token(DOC_ID)
    await service.mint_token(DOC_ID)
    assert await service.verify_token(DOC_ID, first) is True


async def test_token_of_another_document_is_rejected(service):
    assert await service.verify_token(DOC_ID, await service.mint_token(OTHER_DOC_ID)) is False


async def test_garbage_token_is_rejected(service):
    assert await service.verify_token(DOC_ID, "not-a-token") is False


async def test_tokens_are_random_and_long(service):
    tokens = {await service.mint_token(DOC_ID) for _ in range(5)}
    assert len(tokens) == 5
    assert all(len(token) >= 43 for token in tokens)


async def test_only_token_digest_is_stored(service, db_session):
    token = await service.mint_token(DOC_ID)
    stored = (await db_session.scalars(select(ShareLink.token_hash))).all()
    assert stored == [hashlib.sha256(token.encode()).hexdigest()]


async def test_offline_derived_token_is_rejected(service):
    assert await service.verify_token(DOC_ID, _offline_forged_token(DOC_ID)) is False


async def test_revoke_tokens_invalidates_links(service):
    token = await service.mint_token(DOC_ID)
    other = await service.mint_token(OTHER_DOC_ID)
    assert await service.revoke_tokens(DOC_ID) == 1
    assert await service.verify_token(DOC_ID, token) is False
    assert await service.verify_token(OTHER_DOC_ID, other) is True


async def _create_document(client, owner_id: uuid.UUID) -> str:
    created = await client.post(
        "/api/v1/documents/",
        json={"title": "Shared", "content": "body", "owner_id": str(owner_id)},
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


@pytest.mark.asyncio
async def test_share_endpoint_round_trip(client, owner_id: uuid.UUID, no_jwt_secret):
    doc_id = await _create_document(client, owner_id)
    headers = {"Authorization": "Bearer token", "X-User-ID": str(owner_id)}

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


async def test_offline_forged_token_cannot_open_unshared_document(
    client, owner_id: uuid.UUID, no_jwt_secret
):
    """A token computed from the document id alone must not open the document."""
    doc_id = await _create_document(client, owner_id)

    forged = await client.get(
        "/api/v1/documents/shared",
        params={"document_id": doc_id, "token": _offline_forged_token(doc_id)},
    )
    assert forged.status_code == 403


async def test_revoked_share_link_is_rejected(client, owner_id: uuid.UUID, no_jwt_secret):
    doc_id = await _create_document(client, owner_id)
    headers = {"Authorization": "Bearer token", "X-User-ID": str(owner_id)}
    token = (
        await client.post(f"/api/v1/documents/{doc_id}/share", headers=headers)
    ).json()["token"]

    revoked = await client.delete(f"/api/v1/documents/{doc_id}/share", headers=headers)
    assert revoked.status_code == 200
    assert revoked.json()["revoked"] == 1

    shared = await client.get(
        "/api/v1/documents/shared", params={"document_id": doc_id, "token": token}
    )
    assert shared.status_code == 403


async def test_only_owner_can_revoke_share_links(
    client, owner_id: uuid.UUID, no_jwt_secret
):
    doc_id = await _create_document(client, owner_id)
    headers = {"Authorization": "Bearer token", "X-User-ID": str(uuid.uuid4())}

    response = await client.delete(f"/api/v1/documents/{doc_id}/share", headers=headers)
    assert response.status_code == 403
