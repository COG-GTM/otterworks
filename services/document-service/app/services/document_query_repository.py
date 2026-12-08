"""Metadata filtering for the document list endpoint.

The list endpoint supports ad-hoc metadata filters (title fragment, content
type) and caller-chosen ordering. The repository builds the predicate list for
those filters and reads the ``documents`` table directly.

Every caller-supplied value is bound as a query parameter, and ORDER BY is
resolved from an allow-list of column names and directions.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import Uuid, bindparam, column, false, func, select, table
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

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

DIRECTIONS = ("asc", "desc")

_documents = table("documents", *(column(name) for name in COLUMNS))


class InvalidSortError(ValueError):
    """The requested sort column or direction is not on the allow-list."""

    def __init__(self) -> None:
        super().__init__("Invalid sort or direction")


def normalize_sort(sort: str, direction: str) -> tuple[str, str]:
    """Resolve ``sort``/``direction`` against the allow-lists or raise ``InvalidSortError``."""
    sort_key = sort.strip().lower()
    direction_key = direction.strip().lower()
    if sort_key not in COLUMNS or direction_key not in DIRECTIONS:
        raise InvalidSortError()
    return sort_key, direction_key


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
        clauses: list[ColumnElement[bool]] = [c.is_deleted == false(), c.is_template == false()]
        if owner_id:
            clauses.append(c.owner_id == bindparam("owner_id", UUID(str(owner_id)), type_=Uuid))
        if folder_id:
            clauses.append(
                c.folder_id == bindparam("folder_id", UUID(str(folder_id)), type_=Uuid)
            )
        if title_contains:
            pattern = bindparam("title_pattern", f"%{title_contains}%")
            clauses.append(func.lower(c.title).like(func.lower(pattern)))
        if content_type:
            clauses.append(c.content_type == bindparam("content_type", content_type))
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
        sort_key, direction_key = normalize_sort(sort, direction)
        order_column = _documents.c[sort_key]
        stmt = (
            select(*(_documents.c[name] for name in COLUMNS))
            .where(*self._where(owner_id, title_contains, content_type, folder_id))
            .order_by(order_column.asc() if direction_key == "asc" else order_column.desc())
            .limit(bindparam("limit", int(limit)))
            .offset(bindparam("offset", int(offset)))
        )
        logger.debug("document_filter_query", sort=sort_key, direction=direction_key)
        result = await self.db.execute(stmt)
        return [dict(row._mapping) for row in result]
