"""Tests for comment API endpoints."""

import uuid

import pytest
from httpx import AsyncClient

from tests.conftest import bearer_auth


@pytest.mark.asyncio
async def test_add_comment(client: AsyncClient, owner_id: uuid.UUID):
    create_resp = await client.post(
        "/api/v1/documents/",
        json={"title": "Commented Doc", "content": "", "owner_id": str(owner_id)},
    )
    doc_id = create_resp.json()["id"]

    resp = await client.post(
        f"/api/v1/documents/{doc_id}/comments",
        json={"content": "Great document!"},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["content"] == "Great document!"
    assert data["author_id"] == str(owner_id)
    assert data["document_id"] == doc_id


@pytest.mark.asyncio
async def test_add_comment_document_not_found(client: AsyncClient):
    resp = await client.post(
        f"/api/v1/documents/{uuid.uuid4()}/comments",
        json={"content": "Orphan comment"},
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_list_comments(client: AsyncClient, owner_id: uuid.UUID):
    create_resp = await client.post(
        "/api/v1/documents/",
        json={"title": "Doc", "content": "", "owner_id": str(owner_id)},
    )
    doc_id = create_resp.json()["id"]

    for i in range(3):
        await client.post(
            f"/api/v1/documents/{doc_id}/comments",
            json={"content": f"Comment {i}"},
        )

    resp = await client.get(f"/api/v1/documents/{doc_id}/comments")
    assert resp.status_code == 200
    assert len(resp.json()) == 3


@pytest.mark.asyncio
async def test_delete_comment(client: AsyncClient, owner_id: uuid.UUID):
    create_resp = await client.post(
        "/api/v1/documents/",
        json={"title": "Doc", "content": "", "owner_id": str(owner_id)},
    )
    doc_id = create_resp.json()["id"]

    comment_resp = await client.post(
        f"/api/v1/documents/{doc_id}/comments",
        json={"content": "To delete"},
    )
    comment_id = comment_resp.json()["id"]

    resp = await client.delete(f"/api/v1/documents/{doc_id}/comments/{comment_id}")
    assert resp.status_code == 204

    list_resp = await client.get(f"/api/v1/documents/{doc_id}/comments")
    assert len(list_resp.json()) == 0


@pytest.mark.asyncio
async def test_delete_comment_not_found(client: AsyncClient, owner_id: uuid.UUID):
    create_resp = await client.post(
        "/api/v1/documents/",
        json={"title": "Doc", "content": "", "owner_id": str(owner_id)},
    )
    doc_id = create_resp.json()["id"]

    resp = await client.delete(
        f"/api/v1/documents/{doc_id}/comments/{uuid.uuid4()}"
    )
    assert resp.status_code == 404


async def _create_doc_with_comment(client: AsyncClient, owner_id: uuid.UUID):
    create_resp = await client.post(
        "/api/v1/documents/",
        json={"title": "Private Doc", "content": "", "owner_id": str(owner_id)},
    )
    doc_id = create_resp.json()["id"]
    comment_resp = await client.post(
        f"/api/v1/documents/{doc_id}/comments", json={"content": "Owner review"}
    )
    assert comment_resp.status_code == 201
    return doc_id, comment_resp.json()["id"]


@pytest.mark.asyncio
async def test_add_comment_ignores_author_id_in_body(
    client: AsyncClient, owner_id: uuid.UUID
):
    create_resp = await client.post(
        "/api/v1/documents/",
        json={"title": "Doc", "content": "", "owner_id": str(owner_id)},
    )
    doc_id = create_resp.json()["id"]

    resp = await client.post(
        f"/api/v1/documents/{doc_id}/comments",
        json={"author_id": str(uuid.uuid4()), "content": "Forged?"},
    )
    assert resp.status_code == 201
    assert resp.json()["author_id"] == str(owner_id)


@pytest.mark.asyncio
async def test_other_user_cannot_list_comments(client: AsyncClient, owner_id: uuid.UUID):
    doc_id, _ = await _create_doc_with_comment(client, owner_id)

    resp = await client.get(
        f"/api/v1/documents/{doc_id}/comments", auth=bearer_auth(uuid.uuid4())
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_other_user_cannot_add_comment(client: AsyncClient, owner_id: uuid.UUID):
    doc_id, _ = await _create_doc_with_comment(client, owner_id)

    resp = await client.post(
        f"/api/v1/documents/{doc_id}/comments",
        json={"author_id": str(owner_id), "content": "Posing as the owner"},
        auth=bearer_auth(uuid.uuid4()),
    )
    assert resp.status_code == 403
    list_resp = await client.get(f"/api/v1/documents/{doc_id}/comments")
    assert len(list_resp.json()) == 1


@pytest.mark.asyncio
async def test_other_user_cannot_delete_comment(client: AsyncClient, owner_id: uuid.UUID):
    doc_id, comment_id = await _create_doc_with_comment(client, owner_id)

    resp = await client.delete(
        f"/api/v1/documents/{doc_id}/comments/{comment_id}",
        auth=bearer_auth(uuid.uuid4()),
    )
    assert resp.status_code == 403
    list_resp = await client.get(f"/api/v1/documents/{doc_id}/comments")
    assert [c["id"] for c in list_resp.json()] == [comment_id]


@pytest.mark.asyncio
async def test_comment_routes_require_authentication(
    client: AsyncClient, owner_id: uuid.UUID
):
    doc_id, comment_id = await _create_doc_with_comment(client, owner_id)
    url = f"/api/v1/documents/{doc_id}/comments"

    assert (await client.get(url, auth=None)).status_code == 401
    assert (await client.post(url, json={"content": "x"}, auth=None)).status_code == 401
    assert (await client.delete(f"{url}/{comment_id}", auth=None)).status_code == 401
