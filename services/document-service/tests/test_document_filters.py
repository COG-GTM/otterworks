"""Tests for the document list endpoint's metadata filters.

Requests are sent unauthenticated (``auth=None``): the filter path scopes by
the JWT-derived owner, and these tests exercise the unscoped upstream
semantics.
"""

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.services.document_query_repository import (
    DocumentQueryRepository,
    InvalidSortError,
)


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


async def _seed(db_session: AsyncSession, owner_id: uuid.UUID, title: str, **kwargs):
    db_session.add(Document(title=title, content="body", owner_id=owner_id, **kwargs))
    await db_session.commit()


@pytest.mark.asyncio
async def test_title_injection_returns_only_callers_literal_matches(
    db_session: AsyncSession, owner_id: uuid.UUID
):
    injected = "x' OR '1'='1"
    await _seed(db_session, owner_id, f"{injected} notes")
    await _seed(db_session, owner_id, "Other")
    await _seed(db_session, uuid.uuid4(), f"{injected} notes")
    await _seed(db_session, uuid.uuid4(), "Someone else's")
    repo = DocumentQueryRepository(db_session)

    rows = await repo.search_documents(owner_id=str(owner_id), title_contains=injected)
    total = await repo.count_documents(owner_id=str(owner_id), title_contains=injected)

    assert [row["title"] for row in rows] == [f"{injected} notes"]
    assert {uuid.UUID(str(row["owner_id"])) for row in rows} == {owner_id}
    assert total == 1


@pytest.mark.asyncio
async def test_authenticated_title_injection_lists_only_callers_documents(
    client: AsyncClient, db_session: AsyncSession, owner_id: uuid.UUID
):
    injected = "x' OR '1'='1"
    await _seed(db_session, owner_id, f"{injected} notes")
    await _seed(db_session, owner_id, "Other")
    await _seed(db_session, uuid.uuid4(), f"{injected} notes")

    resp = await client.get("/api/v1/documents/", params={"title": injected})

    assert resp.status_code == 200
    body = resp.json()
    assert [d["title"] for d in body["items"]] == [f"{injected} notes"]
    assert {d["owner_id"] for d in body["items"]} == {str(owner_id)}
    assert body["total"] == 1


@pytest.mark.asyncio
async def test_content_type_injection_does_not_cross_owners(
    db_session: AsyncSession, owner_id: uuid.UUID
):
    await _seed(db_session, owner_id, "Mine", content_type="text/markdown")
    await _seed(db_session, uuid.uuid4(), "Theirs", content_type="text/markdown")
    repo = DocumentQueryRepository(db_session)

    rows = await repo.search_documents(
        owner_id=str(owner_id), content_type="text/markdown' OR '1'='1"
    )

    assert rows == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sort", "direction"),
    [("id;select 1", "desc"), ("body", "desc"), ("title", "desc, (select 1)")],
)
async def test_repository_rejects_unlisted_sort(
    db_session: AsyncSession, sort: str, direction: str
):
    with pytest.raises(InvalidSortError):
        await DocumentQueryRepository(db_session).search_documents(
            sort=sort, direction=direction
        )


@pytest.mark.asyncio
async def test_repository_sorts_by_content(db_session: AsyncSession, owner_id: uuid.UUID):
    for title, content in [("B", "bravo"), ("A", "charlie"), ("C", "alpha")]:
        db_session.add(Document(title=title, content=content, owner_id=owner_id))
    await db_session.commit()

    rows = await DocumentQueryRepository(db_session).search_documents(
        owner_id=str(owner_id), sort="content", direction="asc"
    )

    assert [row["content"] for row in rows] == ["alpha", "bravo", "charlie"]


@pytest.mark.asyncio
async def test_repository_accepts_case_and_whitespace_variants_of_listed_sort(
    db_session: AsyncSession,
):
    rows = await DocumentQueryRepository(db_session).search_documents(
        sort=" TITLE ", direction=" ASC "
    )
    assert rows == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "params",
    [
        {"sort": "id;select 1"},
        {"sort": "title; DROP TABLE documents"},
        {"sort": "(select 1)"},
        {"sort": "title", "direction": "asc;select 1"},
    ],
)
async def test_unknown_sort_or_direction_is_rejected(
    client: AsyncClient, owner_id: uuid.UUID, params: dict
):
    await _create(client, owner_id, "Plan")

    resp = await client.get("/api/v1/documents/", params=params, auth=None)

    assert resp.status_code == 400
    assert resp.json() == {"detail": "Invalid sort or direction"}


@pytest.mark.asyncio
async def test_quote_in_title_does_not_leak_sql_error(
    client: AsyncClient, owner_id: uuid.UUID
):
    await _create(client, owner_id, "Report's draft")

    resp = await client.get(
        "/api/v1/documents/", params={"title": "report'"}, auth=None
    )

    assert resp.status_code == 200
    assert [item["title"] for item in resp.json()["items"]] == ["Report's draft"]
