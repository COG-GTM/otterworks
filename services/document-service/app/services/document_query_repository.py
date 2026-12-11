"""Metadata filtering for the document list endpoint.

The list endpoint supports ad-hoc metadata filters (title fragment, content
type) and caller-chosen ordering. The repository builds the predicate list for
those filters and reads the ``documents`` table directly.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document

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

SORT_COLUMNS = frozenset(
    {"id", "title", "content_type", "word_count", "version", "created_at", "updated_at"}
)
SORT_DIRECTIONS = frozenset({"asc", "desc"})

_UUID_TYPE = Document.__table__.c.owner_id.type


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
    ) -> tuple[str, list]:
        """Build the predicate and its bound parameters; no caller value enters the SQL text."""
        clauses = ["is_deleted = false", "is_template = false"]
        params = []
        if owner_id:
            clauses.append("owner_id = :owner_id")
            params.append(bindparam("owner_id", UUID(owner_id), type_=_UUID_TYPE))
        if folder_id:
            clauses.append("folder_id = :folder_id")
            params.append(bindparam("folder_id", UUID(folder_id), type_=_UUID_TYPE))
        if title_contains:
            clauses.append("lower(title) LIKE lower(:title_pattern)")
            params.append(bindparam("title_pattern", f"%{title_contains}%"))
        if content_type:
            clauses.append("content_type = :content_type")
            params.append(bindparam("content_type", content_type))
        return " AND ".join(clauses), params

    async def count_documents(
        self,
        *,
        owner_id: str | None = None,
        title_contains: str | None = None,
        content_type: str | None = None,
        folder_id: str | None = None,
    ) -> int:
        """Count documents matching the metadata filters."""
        where, params = self._where(owner_id, title_contains, content_type, folder_id)
        # Every caller value is a bound parameter; the SQL text holds only constants.
        # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
        stmt = text("SELECT count(*) FROM documents WHERE " + where).bindparams(*params)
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
        """Return document rows matching the metadata filters, newest first.

        Raises ``ValueError`` when ``sort`` or ``direction`` is not allow-listed.
        """
        sort, direction = sort.lower(), direction.lower()
        if sort not in SORT_COLUMNS:
            raise ValueError(f"Unsupported sort column; expected one of {sorted(SORT_COLUMNS)}")
        if direction not in SORT_DIRECTIONS:
            raise ValueError("Unsupported sort direction; expected 'asc' or 'desc'")
        where, params = self._where(owner_id, title_contains, content_type, folder_id)
        logger.debug("document_filter_query", sort=sort, direction=direction)
        # Every caller value is a bound parameter; the ORDER BY identifiers come from
        # the allow-lists above, so the SQL text holds only constants.
        # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
        stmt = text(
            f"SELECT {', '.join(COLUMNS)} FROM documents WHERE {where}"
            f" ORDER BY {sort} {direction} LIMIT :limit OFFSET :offset"
        ).bindparams(*params, bindparam("limit", int(limit)), bindparam("offset", int(offset)))
        result = await self.db.execute(stmt)
        return [dict(row._mapping) for row in result]
