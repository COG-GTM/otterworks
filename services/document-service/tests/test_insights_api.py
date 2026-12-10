"""Tests for the writing insights endpoint."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document, DocumentVersion
from tests.conftest import bearer_auth

URL = "/api/v1/documents/insights"


async def _add_document(
    db: AsyncSession,
    owner_id: uuid.UUID,
    *,
    title: str = "Doc",
    word_count: int = 0,
    created_at: datetime | None = None,
    version_times: list[datetime] | None = None,
    is_deleted: bool = False,
) -> Document:
    created_at = created_at or datetime.now(UTC)
    version_times = version_times or [created_at]
    document = Document(
        title=title,
        content="",
        owner_id=owner_id,
        word_count=word_count,
        version=len(version_times),
        is_deleted=is_deleted,
        created_at=created_at,
        updated_at=max(version_times),
    )
    db.add(document)
    await db.flush()
    for number, created in enumerate(version_times, start=1):
        db.add(
            DocumentVersion(
                document_id=document.id,
                version_number=number,
                title=title,
                content="",
                created_by=owner_id,
                created_at=created,
            )
        )
    await db.commit()
    return document


@pytest.mark.asyncio
async def test_insights_requires_auth(client: AsyncClient):
    resp = await client.get(URL, auth=None)
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_insights_empty_user(client: AsyncClient):
    resp = await client.get(URL)
    assert resp.status_code == 200
    data = resp.json()
    assert data["totals"] == {"documents": 0, "words": 0, "versions": 0, "avgWordsPerDoc": 0}
    assert len(data["activity"]) == 30
    assert all(day["edits"] == 0 and day["created"] == 0 for day in data["activity"])
    assert data["wordBuckets"] == [
        {"label": "0-100", "count": 0},
        {"label": "101-500", "count": 0},
        {"label": "501-1000", "count": 0},
        {"label": "1000+", "count": 0},
    ]
    assert data["topDocuments"] == []


@pytest.mark.asyncio
async def test_insights_activity_zero_filled_oldest_first(
    client: AsyncClient, db_session: AsyncSession, owner_id: uuid.UUID
):
    now = datetime.now(UTC)
    two_days_ago = now - timedelta(days=2)
    await _add_document(
        db_session,
        owner_id,
        created_at=two_days_ago,
        version_times=[two_days_ago, two_days_ago, now, now - timedelta(days=20)],
    )

    resp = await client.get(URL, params={"days": 7})
    assert resp.status_code == 200
    activity = resp.json()["activity"]

    today = now.date()
    assert [day["date"] for day in activity] == [
        (today - timedelta(days=offset)).isoformat() for offset in range(6, -1, -1)
    ]
    by_date = {day["date"]: day for day in activity}
    assert by_date[two_days_ago.date().isoformat()] == {
        "date": two_days_ago.date().isoformat(),
        "edits": 2,
        "created": 1,
    }
    assert by_date[today.isoformat()]["edits"] == 1
    assert sum(day["edits"] for day in activity) == 3
    assert sum(day["created"] for day in activity) == 1


@pytest.mark.asyncio
async def test_insights_totals_buckets_and_top_documents(
    client: AsyncClient, db_session: AsyncSession, owner_id: uuid.UUID
):
    now = datetime.now(UTC)
    specs = [("Tiny", 50, 1), ("Short", 300, 3), ("Edge", 500, 2), ("Mid", 800, 7),
             ("Long", 1204, 9), ("Huge", 2000, 4)]
    for title, words, versions in specs:
        await _add_document(
            db_session,
            owner_id,
            title=title,
            word_count=words,
            version_times=[now - timedelta(hours=h) for h in range(versions)],
        )
    await _add_document(
        db_session, owner_id, title="Deleted", word_count=9999, is_deleted=True,
        version_times=[now] * 20,
    )

    resp = await client.get(URL)
    assert resp.status_code == 200
    data = resp.json()

    assert data["totals"] == {
        "documents": 6,
        "words": 4854,
        "versions": 26,
        "avgWordsPerDoc": 809,
    }
    assert data["wordBuckets"] == [
        {"label": "0-100", "count": 1},
        {"label": "101-500", "count": 2},
        {"label": "501-1000", "count": 1},
        {"label": "1000+", "count": 2},
    ]
    top = data["topDocuments"]
    assert [doc["title"] for doc in top] == ["Long", "Mid", "Huge", "Short", "Edge"]
    assert set(top[0]) == {"id", "title", "versions", "wordCount", "updatedAt"}
    assert top[0]["versions"] == 9
    assert top[0]["wordCount"] == 1204
    assert top[0]["updatedAt"].endswith("Z")


@pytest.mark.asyncio
async def test_insights_ownership_isolation(
    client: AsyncClient, db_session: AsyncSession, owner_id: uuid.UUID
):
    await _add_document(db_session, owner_id, title="A's doc", word_count=700)
    other_user = uuid.uuid4()
    await _add_document(db_session, other_user, title="B's doc", word_count=20)

    resp_b = await client.get(URL, auth=bearer_auth(other_user))
    data_b = resp_b.json()
    assert data_b["totals"]["documents"] == 1
    assert data_b["totals"]["words"] == 20
    assert [doc["title"] for doc in data_b["topDocuments"]] == ["B's doc"]

    resp_new = await client.get(URL, auth=bearer_auth(uuid.uuid4()))
    assert resp_new.json()["totals"]["documents"] == 0
    assert resp_new.json()["topDocuments"] == []

    data_a = (await client.get(URL)).json()
    assert [doc["title"] for doc in data_a["topDocuments"]] == ["A's doc"]


@pytest.mark.asyncio
@pytest.mark.parametrize("days", [6, 91, 0, -1])
async def test_insights_days_out_of_range(client: AsyncClient, days: int):
    resp = await client.get(URL, params={"days": days})
    assert resp.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("days", [7, 90])
async def test_insights_days_bounds_accepted(client: AsyncClient, days: int):
    resp = await client.get(URL, params={"days": days})
    assert resp.status_code == 200
    assert len(resp.json()["activity"]) == days
