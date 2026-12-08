"""Regression tests: list, search, filter and comment routes are scoped to the caller.

Before the fix, the list routes trusted a caller-supplied ``owner_id`` (and fell back
to every user's documents without one), search had no owner predicate, and the
comment routes had no authentication or ownership check at all.
"""

import uuid

import pytest
from httpx import AsyncClient

from tests.conftest import bearer_auth

LIST_ROUTES = ["/api/v1/documents/", "/api/v1/documents"]


async def _create(client: AsyncClient, title: str, content: str = "body") -> dict:
    resp = await client.post(
        "/api/v1/documents/", json={"title": title, "content": content}
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.fixture
def victim_id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
async def victim_doc(client: AsyncClient, victim_id: uuid.UUID) -> dict:
    """A document owned by another user, holding a secret the attacker probes for."""
    resp = await client.post(
        "/api/v1/documents/",
        json={"title": "Victim payroll", "content": "victim-secret-marker"},
        auth=bearer_auth(victim_id),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.mark.asyncio
@pytest.mark.parametrize("path", LIST_ROUTES)
async def test_list_requires_authentication(
    client: AsyncClient, victim_doc: dict, path: str
):
    resp = await client.get(path, params={"size": 100}, auth=None)
    assert resp.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("path", LIST_ROUTES)
async def test_list_ignores_caller_supplied_owner_id(
    client: AsyncClient, owner_id: uuid.UUID, victim_id: uuid.UUID, victim_doc: dict, path: str
):
    own = await _create(client, "Attacker notes")

    for params in ({}, {"owner_id": str(victim_id)}):
        resp = await client.get(path, params=params)
        assert resp.status_code == 200
        body = resp.json()
        assert [item["id"] for item in body["items"]] == [own["id"]]
        assert body["total"] == 1


@pytest.mark.asyncio
async def test_filtered_list_is_scoped_to_caller(
    client: AsyncClient, victim_id: uuid.UUID, victim_doc: dict
):
    resp = await client.get(
        "/api/v1/documents/", params={"owner_id": str(victim_id), "title": "payroll"}
    )
    assert resp.status_code == 200
    assert resp.json()["total"] == 0


@pytest.mark.asyncio
async def test_search_requires_authentication(client: AsyncClient, victim_doc: dict):
    resp = await client.get(
        "/api/v1/documents/search", params={"q": "victim-secret"}, auth=None
    )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_search_is_scoped_to_caller(
    client: AsyncClient, victim_id: uuid.UUID, victim_doc: dict
):
    resp = await client.get("/api/v1/documents/search", params={"q": "victim-secret"})
    assert resp.status_code == 200
    assert resp.json()["total"] == 0

    victim_resp = await client.get(
        "/api/v1/documents/search",
        params={"q": "victim-secret"},
        auth=bearer_auth(victim_id),
    )
    assert [item["id"] for item in victim_resp.json()["items"]] == [victim_doc["id"]]


@pytest.mark.asyncio
async def test_comment_routes_require_authentication(
    client: AsyncClient, victim_doc: dict
):
    path = f"/api/v1/documents/{victim_doc['id']}/comments"
    assert (await client.get(path, auth=None)).status_code == 401
    assert (
        await client.post(path, json={"content": "hi"}, auth=None)
    ).status_code == 401
    assert (
        await client.delete(f"{path}/{uuid.uuid4()}", auth=None)
    ).status_code == 401


@pytest.mark.asyncio
async def test_comment_routes_reject_non_owner(
    client: AsyncClient, victim_id: uuid.UUID, victim_doc: dict
):
    path = f"/api/v1/documents/{victim_doc['id']}/comments"
    victim_auth = bearer_auth(victim_id)
    created = await client.post(path, json={"content": "private"}, auth=victim_auth)
    assert created.status_code == 201
    comment_id = created.json()["id"]

    assert (await client.get(path)).status_code == 403
    assert (await client.post(path, json={"content": "spam"})).status_code == 403
    assert (await client.delete(f"{path}/{comment_id}")).status_code == 403

    remaining = await client.get(path, auth=victim_auth)
    assert [c["id"] for c in remaining.json()] == [comment_id]


@pytest.mark.asyncio
async def test_comment_author_is_the_caller(client: AsyncClient, owner_id: uuid.UUID):
    doc = await _create(client, "Commented")
    resp = await client.post(
        f"/api/v1/documents/{doc['id']}/comments",
        json={"author_id": str(uuid.uuid4()), "content": "mine"},
    )
    assert resp.status_code == 201
    assert resp.json()["author_id"] == str(owner_id)
