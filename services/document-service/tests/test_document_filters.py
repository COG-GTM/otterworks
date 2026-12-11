"""Tests for the document list endpoint's metadata filters.

Requests are sent unauthenticated (``auth=None``): the filter path scopes by
the JWT-derived owner, and these tests exercise the unscoped upstream
semantics.
"""

import uuid

import pytest
from httpx import AsyncClient


async def _create(client: AsyncClient, owner_id: uuid.UUID, title: str, **kwargs):
    payload = {"title": title, "content": "body", "owner_id": str(owner_id)}
    payload.update(kwargs)
    resp = await client.post("/api/v1/documents/", json=payload, auth=None)
    assert resp.status_code == 201
    return resp.json()


@pytest.mark.asyncio
async def test_filter_by_title_fragment(client: AsyncClient, owner_id: uuid.UUID):
    await _create(client, owner_id, "Quarterly Report")
    await _create(client, owner_id, "Meeting Notes")

    resp = await client.get("/api/v1/documents/", params={"title": "report"}, auth=None)

    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert [item["title"] for item in body["items"]] == ["Quarterly Report"]


@pytest.mark.asyncio
async def test_filter_by_content_type(client: AsyncClient, owner_id: uuid.UUID):
    await _create(client, owner_id, "Plan", content_type="text/markdown")
    await _create(client, owner_id, "Page", content_type="text/html")

    resp = await client.get(
        "/api/v1/documents/", params={"content_type": "text/html"}, auth=None
    )

    assert resp.status_code == 200
    assert [item["title"] for item in resp.json()["items"]] == ["Page"]


@pytest.mark.asyncio
async def test_filter_orders_by_title_ascending(client: AsyncClient, owner_id: uuid.UUID):
    await _create(client, owner_id, "Beta plan")
    await _create(client, owner_id, "Alpha plan")

    resp = await client.get(
        "/api/v1/documents/",
        params={"title": "plan", "sort": "title", "direction": "asc"},
        auth=None,
    )

    assert resp.status_code == 200
    assert [item["title"] for item in resp.json()["items"]] == ["Alpha plan", "Beta plan"]


@pytest.mark.asyncio
async def test_filter_paginates(client: AsyncClient, owner_id: uuid.UUID):
    for index in range(3):
        await _create(client, owner_id, f"Plan {index}")

    resp = await client.get(
        "/api/v1/documents/", params={"title": "plan", "size": 2, "page": 2}, auth=None
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 3
    assert body["pages"] == 2
    assert len(body["items"]) == 1


@pytest.mark.asyncio
async def test_filter_no_match_returns_empty(client: AsyncClient, owner_id: uuid.UUID):
    await _create(client, owner_id, "Quarterly Report")

    resp = await client.get("/api/v1/documents/", params={"title": "nothing"}, auth=None)

    assert resp.status_code == 200
    assert resp.json() == {"items": [], "total": 0, "page": 1, "size": 20, "pages": 1}


@pytest.mark.asyncio
async def test_unfiltered_list_is_unchanged(client: AsyncClient, owner_id: uuid.UUID):
    await _create(client, owner_id, "Quarterly Report")

    resp = await client.get(
        "/api/v1/documents/", params={"owner_id": str(owner_id)}, auth=None
    )

    assert resp.status_code == 200
    assert resp.json()["total"] == 1


@pytest.mark.asyncio
async def test_title_tautology_does_not_cross_owners(client: AsyncClient, owner_id: uuid.UUID):
    await _create(client, owner_id, "My plan")
    await _create(client, uuid.uuid4(), "Victim secret")

    for title in ("x' OR '1'='1", "x%') OR 1=1 --"):
        resp = await client.get("/api/v1/documents/", params={"title": title})

        assert resp.status_code == 200, resp.text
        assert resp.json()["total"] == 0
        assert resp.json()["items"] == []


@pytest.mark.asyncio
async def test_content_type_tautology_does_not_cross_owners(
    client: AsyncClient, owner_id: uuid.UUID
):
    await _create(client, owner_id, "Mine", content_type="text/markdown")
    await _create(client, uuid.uuid4(), "Theirs", content_type="text/markdown")

    resp = await client.get(
        "/api/v1/documents/", params={"content_type": "text/markdown' OR '1'='1"}
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["items"] == []


@pytest.mark.asyncio
async def test_title_with_quote_matches_literally(client: AsyncClient, owner_id: uuid.UUID):
    await _create(client, owner_id, "O'Brien plan")
    await _create(client, uuid.uuid4(), "O'Brien other")

    resp = await client.get("/api/v1/documents/", params={"title": "o'brien"})

    assert resp.status_code == 200, resp.text
    assert [item["title"] for item in resp.json()["items"]] == ["O'Brien plan"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "params",
    [
        {"sort": "id;select 1"},
        {"sort": "(SELECT 1)"},
        {"sort": "title", "direction": "desc; DROP TABLE documents"},
    ],
)
async def test_unlisted_sort_or_direction_is_rejected(
    client: AsyncClient, owner_id: uuid.UUID, params: dict
):
    await _create(client, owner_id, "Plan")

    resp = await client.get("/api/v1/documents/", params=params)

    assert resp.status_code == 400
    detail = resp.json()["detail"].lower()
    assert "select" not in detail
    assert "syntax" not in detail
    assert "documents" not in detail


@pytest.mark.asyncio
@pytest.mark.parametrize("params", [{"sort": "TITLE", "direction": "ASC"}, {"sort": "id"}])
async def test_listed_sort_spellings_are_accepted(
    client: AsyncClient, owner_id: uuid.UUID, params: dict
):
    await _create(client, owner_id, "Beta")
    await _create(client, owner_id, "Alpha")

    resp = await client.get("/api/v1/documents/", params={"title": "a", **params})

    assert resp.status_code == 200, resp.text
    assert resp.json()["total"] == 2
