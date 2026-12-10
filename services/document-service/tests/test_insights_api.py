"""Tests for the writing-insights endpoint."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document, DocumentVersion
from tests.conftest import bearer_auth

URL = "/api/v1/documents/insights"
BUCKET_LABELS = ["0-100", "101-500", "501-1000", "1000+"]


async def _create(client: AsyncClient, title: str, words: int, **kwargs) -> str:
    resp = await client.post(
        "/api/v1/documents/",
        json={"title": title, "content": " ".join(["w"] * words)},
        **kwargs,
    )
    assert resp.status_code == 201
    return resp.json()["id"]


@pytest.mark.asyncio
async def test_insights_empty_user(client: AsyncClient):
    resp = await client.get(URL)
    assert resp.status_code == 200
    data = resp.json()
    assert data["totals"] == {"documents": 0, "words": 0, "versions": 0, "avgWordsPerDoc": 0}
    assert len(data["activity"]) == 30
    assert all(day["edits"] == 0 and day["created"] == 0 for day in data["activity"])
    assert data["wordBuckets"] == [{"label": label, "count": 0} for label in BUCKET_LABELS]
    assert data["topDocuments"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("days", [7, 14, 90])
async def test_insights_activity_zero_filled_to_days(client: AsyncClient, days: int):
    await _create(client, "Today", 3)
    resp = await client.get(URL, params={"days": days})
    assert resp.status_code == 200
    activity = resp.json()["activity"]
    assert len(activity) == days

    today = datetime.now(UTC).date()
    expected_dates = [(today - timedelta(days=days - 1 - i)).isoformat() for i in range(days)]
    assert [day["date"] for day in activity] == expected_dates
    assert activity[-1] == {"date": today.isoformat(), "edits": 1, "created": 1}
    assert all(day["edits"] == 0 and day["created"] == 0 for day in activity[:-1])


@pytest.mark.asyncio
async def test_insights_aggregates(
    client: AsyncClient, db_session: AsyncSession, owner_id: uuid.UUID
):
    small = await _create(client, "Small", 50)
    medium = await _create(client, "Medium", 300)
    large = await _create(client, "Large", 1200)
    for content in ("edit one", "edit two"):
        resp = await client.patch(f"/api/v1/documents/{large}", json={"content": content})
        assert resp.status_code == 200
    await client.patch(f"/api/v1/documents/{medium}", json={"content": " ".join(["w"] * 600)})

    deleted = await _create(client, "Deleted", 10)
    assert (await client.delete(f"/api/v1/documents/{deleted}")).status_code == 204

    old_day = datetime.now(UTC) - timedelta(days=10)
    old_doc = Document(
        title="Old",
        content="x",
        owner_id=owner_id,
        word_count=1,
        created_at=old_day,
        updated_at=old_day,
    )
    db_session.add(old_doc)
    await db_session.flush()
    db_session.add(
        DocumentVersion(
            document_id=old_doc.id,
            version_number=1,
            title="Old",
            content="x",
            created_by=owner_id,
            created_at=old_day,
        )
    )
    await db_session.commit()

    resp = await client.get(URL, params={"days": 7})
    assert resp.status_code == 200
    data = resp.json()

    # Large: 2 words after edits, Medium: 600, Small: 50, Old: 1
    assert data["totals"] == {
        "documents": 4,
        "words": 653,
        "versions": 7,
        "avgWordsPerDoc": 163,
    }
    assert data["wordBuckets"] == [
        {"label": "0-100", "count": 3},
        {"label": "101-500", "count": 0},
        {"label": "501-1000", "count": 1},
        {"label": "1000+", "count": 0},
    ]
    assert sum(day["created"] for day in data["activity"]) == 3
    assert sum(day["edits"] for day in data["activity"]) == 6

    top = data["topDocuments"]
    assert [doc["id"] for doc in top] == [large, medium, small, str(old_doc.id)]
    assert top[0]["versions"] == 3
    assert top[0]["title"] == "Large"
    assert top[0]["wordCount"] == 2
    assert set(top[0]) == {"id", "title", "versions", "wordCount", "updatedAt"}


@pytest.mark.asyncio
async def test_insights_top_documents_limited_to_five(client: AsyncClient):
    for i in range(7):
        await _create(client, f"Doc {i}", 5)
    resp = await client.get(URL)
    assert len(resp.json()["topDocuments"]) == 5
    assert resp.json()["totals"]["documents"] == 7


@pytest.mark.asyncio
async def test_insights_ownership_isolation(client: AsyncClient):
    other_user = uuid.uuid4()
    await _create(client, "Mine", 20)
    await _create(client, "Theirs", 2000, auth=bearer_auth(other_user))
    await _create(client, "Theirs too", 200, auth=bearer_auth(other_user))

    mine = (await client.get(URL)).json()
    assert mine["totals"] == {"documents": 1, "words": 20, "versions": 1, "avgWordsPerDoc": 20}
    assert [doc["title"] for doc in mine["topDocuments"]] == ["Mine"]
    assert sum(day["created"] for day in mine["activity"]) == 1

    theirs = (await client.get(URL, auth=bearer_auth(other_user))).json()
    assert theirs["totals"]["documents"] == 2
    assert theirs["totals"]["words"] == 2200
    assert {doc["title"] for doc in theirs["topDocuments"]} == {"Theirs", "Theirs too"}


@pytest.mark.asyncio
@pytest.mark.parametrize("days", [6, 91, 0, -1])
async def test_insights_days_out_of_range(client: AsyncClient, days: int):
    resp = await client.get(URL, params={"days": days})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_insights_days_defaults_to_30(client: AsyncClient):
    resp = await client.get(URL)
    assert resp.status_code == 200
    assert len(resp.json()["activity"]) == 30


@pytest.mark.asyncio
async def test_insights_requires_auth(client: AsyncClient):
    resp = await client.get(URL, auth=None)
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_insights_rejects_invalid_token(client: AsyncClient):
    resp = await client.get(URL, headers={"Authorization": "Bearer not-a-jwt"})
    assert resp.status_code == 401
