"""Metadata filtering for the document list endpoint.

The list endpoint supports ad-hoc metadata filters (title fragment, content
type) and caller-chosen ordering. The repository builds the predicate list for
those filters and reads the ``documents`` table directly.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import ColumnElement, Uuid, column, false, func, literal, select, table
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


SORTABLE_COLUMNS = frozenset(COLUMNS) - {"content"}
SORT_DIRECTIONS = frozenset({"asc", "desc"})

_documents = table("documents", *(column(name) for name in COLUMNS))


class InvalidSortError(ValueError):
    """Raised when the caller asks for a sort column or direction not on the allow-list."""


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
            clauses.append(func.lower(c.title).like(func.lower(f"%{title_contains}%")))
        if content_type:
            clauses.append(c.content_type == content_type)
        return clauses

    async def count_documents(
        self,
        *,
        owner_id: str | None = None,
        title_contains: str | None = None,
        content_type: str | None = None,
        folder_id: str | None = None,
    ) -> int:
        """Count documents matching the metadata filters."""
        where = self._where(owner_id, title_contains, content_type, folder_id)
        result = await self.db.execute(
            select(func.count()).select_from(_documents).where(*where)
        )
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
        """Return document rows matching the metadata filters, newest first.

        ``sort`` and ``direction`` must come from ``SORTABLE_COLUMNS`` and
        ``SORT_DIRECTIONS``; anything else raises ``InvalidSortError``.
        """
        sort_key = sort.strip().lower()
        direction_key = direction.strip().lower()
        if sort_key not in SORTABLE_COLUMNS:
            raise InvalidSortError(f"Unsupported sort column: {sort!r}")
        if direction_key not in SORT_DIRECTIONS:
            raise InvalidSortError(f"Unsupported sort direction: {direction!r}")
        order_column = _documents.c[sort_key]
        stmt = (
            select(_documents)
            .where(*self._where(owner_id, title_contains, content_type, folder_id))
            .order_by(order_column.asc() if direction_key == "asc" else order_column.desc())
            .limit(int(limit))
            .offset(int(offset))
        )
        logger.debug("document_filter_query", sort=sort_key, direction=direction_key)
        result = await self.db.execute(stmt)
        return [dict(row._mapping) for row in result]
