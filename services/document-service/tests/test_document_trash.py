"""Tests for document trash listing, restore, and permanent delete."""

import uuid
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Comment, Document, DocumentVersion
from tests.conftest import bearer_auth


@pytest.mark.asyncio
async def test_trash_listing_returns_only_owners_soft_deleted_non_templates(
    client: AsyncClient,
    db_session: AsyncSession,
    owner_id: uuid.UUID,
):
    other_owner = uuid.uuid4()

    live = await client.post(
        "/api/v1/documents/",
        json={"title": "Live Doc", "content": "alive", "owner_id": str(owner_id)},
    )
    first = await client.post(
        "/api/v1/documents/",
        json={"title": "First Trashed", "content": "one", "owner_id": str(owner_id)},
    )
    second = await client.post(
        "/api/v1/documents/",
        json={"title": "Second Trashed", "content": "two", "owner_id": str(owner_id)},
    )
    other = await client.post(
        "/api/v1/documents/",
        json={"title": "Other Owner Doc", "content": "secret", "owner_id": str(other_owner)},
        auth=bearer_auth(other_owner),
    )
    assert live.status_code == first.status_code == second.status_code == other.status_code == 201

    # Add a soft-deleted template row directly to verify templates are excluded
    deleted_template = Document(
        title="Deleted Template",
        content="tmpl",
        owner_id=owner_id,
        is_deleted=True,
        is_template=True,
    )
    db_session.add(deleted_template)
    await db_session.commit()

    # Soft-delete first, then second, plus other owner's doc
    assert (await client.delete(f"/api/v1/documents/{first.json()['id']}")).status_code == 204
    assert (await client.delete(f"/api/v1/documents/{second.json()['id']}")).status_code == 204
    assert (
        await client.delete(
            f"/api/v1/documents/{other.json()['id']}",
            auth=bearer_auth(other_owner),
        )
    ).status_code == 204

    resp = await client.get("/api/v1/documents/trash")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 2
    assert body["page"] == 1
    assert body["pages"] == 1
    ids = [item["id"] for item in body["items"]]
    assert ids == [second.json()["id"], first.json()["id"]]
    assert all(item["deleted_at"] is not None for item in body["items"])

    # Pagination works
    page1 = await client.get("/api/v1/documents/trash", params={"page": 1, "size": 1})
    assert page1.status_code == 200
    assert page1.json()["total"] == 2
    assert page1.json()["pages"] == 2
    assert len(page1.json()["items"]) == 1

    # Unauthenticated request rejected
    unauth = await client.get("/api/v1/documents/trash", auth=None)
    assert unauth.status_code == 401


@pytest.mark.asyncio
async def test_restore_document_preserves_content_and_versions_and_emits_event(
    client: AsyncClient,
    owner_id: uuid.UUID,
):
    create_resp = await client.post(
        "/api/v1/documents/",
        json={"title": "Versioned Doc", "content": "v1 body", "owner_id": str(owner_id)},
    )
    doc_id = create_resp.json()["id"]

    update_resp = await client.put(
        f"/api/v1/documents/{doc_id}",
        json={"title": "Versioned Doc", "content": "v2 body"},
    )
    assert update_resp.status_code == 200

    # Restoring a live (non-deleted) document returns 404
    live_restore = await client.post(f"/api/v1/documents/{doc_id}/restore")
    assert live_restore.status_code == 404

    # Soft-delete
    del_resp = await client.delete(f"/api/v1/documents/{doc_id}")
    assert del_resp.status_code == 204
    assert (await client.get(f"/api/v1/documents/{doc_id}")).status_code == 404

    # Restore and verify event_publisher emission
    with patch(
        "app.services.document_service.event_publisher.publish",
        new_callable=AsyncMock,
    ) as mock_publish:
        restore_resp = await client.post(f"/api/v1/documents/{doc_id}/restore")
        assert restore_resp.status_code == 200
        restored = restore_resp.json()
        assert restored["id"] == doc_id
        assert restored["is_deleted"] is False
        assert restored["content"] == "v2 body"
        assert restored["version"] == 2

        mock_publish.assert_awaited_once()
        event_type, payload = mock_publish.await_args.args
        assert event_type == "document_restored"
        assert str(payload["id"]) == doc_id

    # Document is readable again and versions survive
    get_resp = await client.get(f"/api/v1/documents/{doc_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["content"] == "v2 body"

    versions_resp = await client.get(f"/api/v1/documents/{doc_id}/versions")
    assert versions_resp.status_code == 200
    assert sorted(v["version_number"] for v in versions_resp.json()) == [1, 2]

    # Unknown id returns 404
    assert (await client.post(f"/api/v1/documents/{uuid.uuid4()}/restore")).status_code == 404


@pytest.mark.asyncio
async def test_permanent_delete_purges_document_versions_and_comments(
    client: AsyncClient,
    db_session: AsyncSession,
    owner_id: uuid.UUID,
):
    create_resp = await client.post(
        "/api/v1/documents/",
        json={"title": "Purge Me", "content": "temporary", "owner_id": str(owner_id)},
    )
    doc_id = create_resp.json()["id"]
    doc_uuid = uuid.UUID(doc_id)

    comment_resp = await client.post(
        f"/api/v1/documents/{doc_id}/comments",
        json={"author_id": str(owner_id), "content": "a comment"},
    )
    assert comment_resp.status_code == 201

    # Permanent delete on a live (non-deleted) document returns 404
    live_purge = await client.delete(
        f"/api/v1/documents/{doc_id}", params={"permanent": "true"}
    )
    assert live_purge.status_code == 404

    # Soft-delete first
    assert (await client.delete(f"/api/v1/documents/{doc_id}")).status_code == 204

    # Permanent delete removes document, versions, comments, and emits document_purged
    with patch(
        "app.services.document_service.event_publisher.publish",
        new_callable=AsyncMock,
    ) as mock_publish:
        purge_resp = await client.delete(
            f"/api/v1/documents/{doc_id}", params={"permanent": "true"}
        )
        assert purge_resp.status_code == 204
        mock_publish.assert_awaited_once_with(
            "document_purged", {"id": doc_uuid, "type": "document"}
        )

    doc_row = (
        await db_session.execute(select(Document).where(Document.id == doc_uuid))
    ).scalar_one_or_none()
    ver_rows = (
        await db_session.execute(
            select(DocumentVersion).where(DocumentVersion.document_id == doc_uuid)
        )
    ).scalars().all()
    comment_rows = (
        await db_session.execute(select(Comment).where(Comment.document_id == doc_uuid))
    ).scalars().all()
    assert doc_row is None
    assert ver_rows == []
    assert comment_rows == []

    # Already purged -> 404
    assert (
        await client.delete(f"/api/v1/documents/{doc_id}", params={"permanent": "true"})
    ).status_code == 404


@pytest.mark.asyncio
async def test_trash_cross_owner_access_denied(
    client: AsyncClient,
    owner_id: uuid.UUID,
):
    other_user = uuid.uuid4()

    create_resp = await client.post(
        "/api/v1/documents/",
        json={"title": "Private Trashed", "content": "secret", "owner_id": str(owner_id)},
    )
    doc_id = create_resp.json()["id"]
    assert (await client.delete(f"/api/v1/documents/{doc_id}")).status_code == 204

    # Other user's trash is empty
    other_trash = await client.get("/api/v1/documents/trash", auth=bearer_auth(other_user))
    assert other_trash.status_code == 200
    assert other_trash.json()["items"] == []

    # Other user cannot restore or permanently delete
    other_restore = await client.post(
        f"/api/v1/documents/{doc_id}/restore", auth=bearer_auth(other_user)
    )
    assert other_restore.status_code == 403

    other_purge = await client.delete(
        f"/api/v1/documents/{doc_id}",
        params={"permanent": "true"},
        auth=bearer_auth(other_user),
    )
    assert other_purge.status_code == 403
