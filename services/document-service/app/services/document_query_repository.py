"""Metadata filtering for the document list endpoint.

The list endpoint supports ad-hoc metadata filters (title fragment, content
type) and caller-chosen ordering. The repository builds the predicate list for
those filters and reads the ``documents`` table directly.

Every caller-supplied value is a bound parameter, and ``ORDER BY`` is resolved
from an allow-list of column names and directions.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import (
    ColumnElement,
    Select,
    Uuid,
    column,
    false,
    func,
    literal,
    select,
    table,
)
from sqlalchemy.ext.asyncio import AsyncSession

logger = structlog.get_logger()

COLUMNS = (
    "id",
    "title",
    "content",
    "content_type",
    "owner_id",
    "folder_id",
    "is_deleted",
    "is_template",
    "word_count",
    "version",
    "created_at",
    "updated_at",
)

SORTABLE_COLUMNS = frozenset(COLUMNS)
SORT_DIRECTIONS = frozenset({"asc", "desc"})

_documents = table("documents", *(column(name) for name in COLUMNS))


class InvalidSortError(ValueError):
    """The requested sort column or direction is not allowed."""


class DocumentQueryRepository:
    """Reads the document table for the list endpoint's metadata filters."""

    def __init__(self, db: AsyncSession):
        self.db = db

    def _where(
        self,
        owner_id: str | None,
        title_contains: str | None,
        content_type: str | None,
        folder_id: str | None = None,
    ) -> list[ColumnElement[bool]]:
        c = _documents.c
        clauses = [c.is_deleted == false(), c.is_template == false()]
        if owner_id:
            clauses.append(c.owner_id == literal(UUID(str(owner_id)), Uuid()))
        if folder_id:
            clauses.append(c.folder_id == literal(UUID(str(folder_id)), Uuid()))
        if title_contains:
            pattern = literal(f"%{title_contains}%")
            clauses.append(func.lower(c.title).like(func.lower(pattern)))
        if content_type:
            clauses.append(c.content_type == literal(content_type))
        return clauses

    @staticmethod
    def _order_by(sort: str, direction: str) -> ColumnElement[Any]:
        sort_key = sort.strip().lower()
        direction_key = direction.strip().lower()
        if sort_key not in SORTABLE_COLUMNS or direction_key not in SORT_DIRECTIONS:
            raise InvalidSortError("Unsupported sort column or direction")
        sort_column = _documents.c[sort_key]
        return sort_column.asc() if direction_key == "asc" else sort_column.desc()

    async def count_documents(
        self,
        *,
        owner_id: str | None = None,
        title_contains: str | None = None,
        content_type: str | None = None,
        folder_id: str | None = None,
    ) -> int:
        """Count documents matching the metadata filters."""
        stmt = (
            select(func.count())
            .select_from(_documents)
            .where(*self._where(owner_id, title_contains, content_type, folder_id))
        )
        result = await self.db.execute(stmt)
        return int(result.scalar_one())

    async def search_documents(
        self,
        *,
        owner_id: str | None = None,
        title_contains: str | None = None,
        content_type: str | None = None,
        folder_id: str | None = None,
        sort: str = "updated_at",
        direction: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Return document rows matching the metadata filters, newest first."""
        order_by = self._order_by(sort, direction)
        stmt: Select[Any] = (
            select(*_documents.c)
            .where(*self._where(owner_id, title_contains, content_type, folder_id))
            .order_by(order_by)
            .limit(int(limit))
            .offset(int(offset))
        )
        logger.debug("document_filter_query", sort=sort, direction=direction)
        result = await self.db.execute(stmt)
        return [dict(row._mapping) for row in result]
