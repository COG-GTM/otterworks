"""Tests for the writing insights endpoint."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document, DocumentVersion
from tests.conftest import bearer_auth

URL = "/api/v1/documents/insights"


async def _create(client: AsyncClient, title: str, words: int) -> str:
    resp = await client.post(
        "/api/v1/documents/", json={"title": title, "content": " ".join(["w"] * words)}
    )
    assert resp.status_code == 201
    return resp.json()["id"]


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
@pytest.mark.parametrize("days", [7, 30, 90])
async def test_insights_activity_zero_filled_oldest_first(client: AsyncClient, days: int):
    resp = await client.get(URL, params={"days": days})
    assert resp.status_code == 200
    dates = [day["date"] for day in resp.json()["activity"]]
    today = datetime.now(UTC).date()
    expected = [(today - timedelta(days=days - 1 - i)).isoformat() for i in range(days)]
    assert dates == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("days", [0, 6, 91, 365])
async def test_insights_days_out_of_bounds(client: AsyncClient, days: int):
    resp = await client.get(URL, params={"days": days})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_insights_aggregates_totals_buckets_and_top_documents(client: AsyncClient):
    small = await _create(client, "Small", 50)
    medium = await _create(client, "Medium", 300)
    large = await _create(client, "Large", 800)
    huge = await _create(client, "Huge", 1500)
    for i in range(3):
        resp = await client.patch(f"/api/v1/documents/{medium}", json={"content": f"edit {i}"})
        assert resp.status_code == 200
    resp = await client.patch(f"/api/v1/documents/{large}", json={"title": "Large v2"})
    assert resp.status_code == 200

    data = (await client.get(URL)).json()

    # medium was rewritten to 2 words: word counts are 50, 2, 800, 1500
    assert data["totals"] == {
        "documents": 4,
        "words": 2352,
        "versions": 8,
        "avgWordsPerDoc": 588,
    }
    assert data["wordBuckets"] == [
        {"label": "0-100", "count": 2},
        {"label": "101-500", "count": 0},
        {"label": "501-1000", "count": 1},
        {"label": "1000+", "count": 1},
    ]
    top = data["topDocuments"]
    assert [d["id"] for d in top[:2]] == [medium, large]
    assert {d["id"] for d in top[2:]} == {small, huge}
    assert top[0] == {
        "id": medium,
        "title": "Medium",
        "versions": 4,
        "wordCount": 2,
        "updatedAt": top[0]["updatedAt"],
    }
    assert top[0]["updatedAt"].endswith("Z")
    today = data["activity"][-1]
    assert today["date"] == datetime.now(UTC).date().isoformat()
    assert today == {"date": today["date"], "edits": 8, "created": 4}


@pytest.mark.asyncio
async def test_insights_top_documents_capped_at_five(client: AsyncClient):
    for i in range(7):
        await _create(client, f"Doc {i}", 10)
    data = (await client.get(URL)).json()
    assert len(data["topDocuments"]) == 5
    assert data["totals"]["documents"] == 7


@pytest.mark.asyncio
async def test_insights_excludes_deleted_documents(client: AsyncClient):
    keep = await _create(client, "Keep", 10)
    gone = await _create(client, "Gone", 600)
    assert (await client.delete(f"/api/v1/documents/{gone}")).status_code == 204

    data = (await client.get(URL)).json()
    assert data["totals"] == {"documents": 1, "words": 10, "versions": 1, "avgWordsPerDoc": 10}
    assert [d["id"] for d in data["topDocuments"]] == [keep]
    assert data["activity"][-1]["edits"] == 1
    assert data["activity"][-1]["created"] == 1


@pytest.mark.asyncio
async def test_insights_ownership_isolation(client: AsyncClient):
    mine = await _create(client, "Mine", 20)
    other_user = uuid.uuid4()
    other_auth = bearer_auth(other_user)
    for i in range(3):
        resp = await client.post(
            "/api/v1/documents/",
            json={"title": f"Theirs {i}", "content": "x " * 700},
            auth=other_auth,
        )
        assert resp.status_code == 201

    mine_data = (await client.get(URL)).json()
    assert mine_data["totals"]["documents"] == 1
    assert [d["id"] for d in mine_data["topDocuments"]] == [mine]
    assert mine_data["activity"][-1] == {
        "date": mine_data["activity"][-1]["date"],
        "edits": 1,
        "created": 1,
    }

    theirs = (await client.get(URL, auth=other_auth)).json()
    assert theirs["totals"]["documents"] == 3
    assert mine not in {d["id"] for d in theirs["topDocuments"]}


@pytest.mark.asyncio
async def test_insights_activity_buckets_by_day_and_window(
    client: AsyncClient, db_session: AsyncSession, owner_id: uuid.UUID
):
    now = datetime.now(UTC)
    three_days_ago = now - timedelta(days=3)
    doc = Document(
        title="Backdated",
        content="a b c",
        owner_id=owner_id,
        word_count=3,
        version=3,
        created_at=three_days_ago,
        updated_at=now,
    )
    db_session.add(doc)
    await db_session.flush()
    db_session.add_all(
        [
            DocumentVersion(
                document_id=doc.id,
                version_number=n,
                title="Backdated",
                content="a b c",
                created_by=owner_id,
                created_at=ts,
            )
            for n, ts in [
                (1, three_days_ago),
                (2, three_days_ago),
                (3, now - timedelta(days=40)),
            ]
        ]
    )
    await db_session.commit()

    data = (await client.get(URL, params={"days": 7})).json()
    by_date = {day["date"]: day for day in data["activity"]}
    target = three_days_ago.date().isoformat()
    assert by_date[target] == {"date": target, "edits": 2, "created": 1}
    assert sum(day["edits"] for day in data["activity"]) == 2
    assert data["totals"]["versions"] == 3

    wide = (await client.get(URL, params={"days": 90})).json()
    assert sum(day["edits"] for day in wide["activity"]) == 3
