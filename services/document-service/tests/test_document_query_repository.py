"""Repository-level tests for the parameterised document filter query."""

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.services.document_query_repository import (
    DocumentQueryRepository,
    InvalidSortError,
    normalize_sort,
)


async def _seed(db: AsyncSession, owner_id: uuid.UUID, *titles: str, **kwargs) -> None:
    for title in titles:
        db.add(Document(title=title, content="body", owner_id=owner_id, **kwargs))
    await db.commit()


@pytest.mark.asyncio
async def test_title_injection_is_treated_as_literal_text(db_session: AsyncSession):
    owner, other = uuid.uuid4(), uuid.uuid4()
    await _seed(db_session, owner, "Plan", "x' OR '1'='1")
    await _seed(db_session, other, "Other")
    repo = DocumentQueryRepository(db_session)

    rows = await repo.search_documents(owner_id=str(owner), title_contains="x' OR '1'='1")

    assert [row["title"] for row in rows] == ["x' OR '1'='1"]
    assert await repo.count_documents(owner_id=str(owner), title_contains="x' OR '1'='1") == 1


@pytest.mark.asyncio
async def test_title_with_quote_matches_literally(db_session: AsyncSession):
    owner = uuid.uuid4()
    await _seed(db_session, owner, "O'Brien file", "OBrien file")
    repo = DocumentQueryRepository(db_session)

    rows = await repo.search_documents(owner_id=str(owner), title_contains="o'brien")

    assert [row["title"] for row in rows] == ["O'Brien file"]


@pytest.mark.asyncio
async def test_like_wildcards_keep_their_meaning(db_session: AsyncSession):
    owner = uuid.uuid4()
    await _seed(db_session, owner, "Q1 report", "Q2 report", "Notes")
    repo = DocumentQueryRepository(db_session)

    rows = await repo.search_documents(
        owner_id=str(owner), title_contains="q_ report", sort="title", direction="asc"
    )

    assert [row["title"] for row in rows] == ["Q1 report", "Q2 report"]


@pytest.mark.asyncio
async def test_owner_and_folder_are_bound_as_uuids(db_session: AsyncSession):
    owner, folder = uuid.uuid4(), uuid.uuid4()
    await _seed(db_session, owner, "In folder", folder_id=folder)
    await _seed(db_session, owner, "Loose")
    repo = DocumentQueryRepository(db_session)

    rows = await repo.search_documents(owner_id=str(owner), folder_id=str(folder))

    assert [row["title"] for row in rows] == ["In folder"]


@pytest.mark.asyncio
async def test_limit_and_offset_are_applied(db_session: AsyncSession):
    owner = uuid.uuid4()
    await _seed(db_session, owner, "A", "B", "C")
    repo = DocumentQueryRepository(db_session)

    rows = await repo.search_documents(
        owner_id=str(owner), sort="title", direction="asc", limit=1, offset=1
    )

    assert [row["title"] for row in rows] == ["B"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sort", "direction"),
    [("id;select 1", "asc"), ("title", "sideways"), ("title", "desc; drop table documents")],
)
async def test_unlisted_sort_raises(db_session: AsyncSession, sort: str, direction: str):
    repo = DocumentQueryRepository(db_session)

    with pytest.raises(InvalidSortError):
        await repo.search_documents(sort=sort, direction=direction)


def test_normalize_sort_is_case_and_whitespace_insensitive():
    assert normalize_sort(" Title ", " DESC ") == ("title", "desc")
