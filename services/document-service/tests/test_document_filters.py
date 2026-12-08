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
async def test_title_tautology_matches_only_callers_literal_title(
    client: AsyncClient, owner_id: uuid.UUID
):
    other_owner = uuid.uuid4()
    await _create(client, owner_id, "x' OR '1'='1 notes")
    await _create(client, owner_id, "Meeting Notes")
    await _create(client, other_owner, "Other owner secret")
    await _create(client, other_owner, "x' OR '1'='1 elsewhere")

    resp = await client.get("/api/v1/documents/", params={"title": "x' OR '1'='1"})

    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert [item["title"] for item in body["items"]] == ["x' OR '1'='1 notes"]
    assert {item["owner_id"] for item in body["items"]} == {str(owner_id)}


@pytest.mark.asyncio
async def test_title_with_quote_is_a_literal_match(client: AsyncClient, owner_id: uuid.UUID):
    await _create(client, owner_id, "Letter to O'Brien")
    await _create(client, owner_id, "Letter to OBrien")

    resp = await client.get("/api/v1/documents/", params={"title": "O'Brien"})

    assert resp.status_code == 200
    assert [item["title"] for item in resp.json()["items"]] == ["Letter to O'Brien"]


@pytest.mark.asyncio
async def test_content_type_tautology_does_not_cross_owners(
    client: AsyncClient, owner_id: uuid.UUID
):
    await _create(client, owner_id, "Mine", content_type="text/markdown")
    await _create(client, uuid.uuid4(), "Theirs", content_type="text/markdown")

    resp = await client.get(
        "/api/v1/documents/", params={"content_type": "text/markdown' OR '1'='1"}
    )

    assert resp.status_code == 200
    assert resp.json()["items"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "params",
    [
        {"sort": "id;select 1"},
        {"sort": "title; DROP TABLE documents"},
        {"sort": "password"},
        {"sort": "title", "direction": "sideways"},
        {"sort": "title", "direction": "asc, (select 1)"},
    ],
)
async def test_unlisted_sort_or_direction_is_rejected(
    client: AsyncClient, owner_id: uuid.UUID, params: dict
):
    await _create(client, owner_id, "Quarterly Report")

    resp = await client.get("/api/v1/documents/", params=params)

    assert resp.status_code == 400
    assert resp.json() == {"detail": "Invalid sort or direction"}


@pytest.mark.asyncio
async def test_no_slash_route_rejects_unlisted_sort(client: AsyncClient):
    resp = await client.get("/api/v1/documents", params={"sort": "id;select 1"})

    assert resp.status_code == 400
    assert resp.json() == {"detail": "Invalid sort or direction"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("direction", "expected"),
    [
        ("asc", ["Alpha plan", "Beta plan", "Gamma plan"]),
        ("desc", ["Gamma plan", "Beta plan", "Alpha plan"]),
        (" DESC ", ["Gamma plan", "Beta plan", "Alpha plan"]),
        ("Asc", ["Alpha plan", "Beta plan", "Gamma plan"]),
    ],
)
async def test_valid_sort_orders_owner_scoped_results(
    client: AsyncClient, owner_id: uuid.UUID, direction: str, expected: list[str]
):
    for title in ("Beta plan", "Gamma plan", "Alpha plan"):
        await _create(client, owner_id, title)

    resp = await client.get(
        "/api/v1/documents/", params={"title": "plan", "sort": "title", "direction": direction}
    )

    assert resp.status_code == 200
    assert [item["title"] for item in resp.json()["items"]] == expected


@pytest.mark.asyncio
async def test_database_error_is_not_echoed(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    from sqlalchemy.exc import OperationalError

    from app.services.document_query_repository import DocumentQueryRepository

    async def _boom(self, **_kwargs):
        raise OperationalError("SELECT secret FROM documents", {}, Exception("syntax error"))

    monkeypatch.setattr(DocumentQueryRepository, "count_documents", _boom)

    resp = await client.get("/api/v1/documents/", params={"title": "report"})

    assert resp.status_code == 400
    assert resp.json() == {"detail": "Invalid filter"}
