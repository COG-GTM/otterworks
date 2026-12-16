"""The storage-agnostic contract every search backend implements."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from app.models.search_result import SearchResponse


class SearchBackend(ABC):
    """Search, suggest and indexing operations behind ``SEARCH_BACKEND``.

    ``owner_id`` scopes every read to one user. Payloads passed to
    ``index_document`` / ``index_file`` are the indexer's snake_case dicts
    (see ``app.services.indexer``); a file payload may carry ``content_text``
    with the text extracted from the stored object.
    """

    name: str = "base"

    @abstractmethod
    def ensure_ready(self) -> None:
        """Create indexes/schemas if missing. Safe to call repeatedly."""

    @abstractmethod
    def ping(self) -> bool:
        """Return True when the backing store is reachable."""

    @abstractmethod
    def search(
        self,
        query: str,
        doc_type: str | None = None,
        owner_id: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> SearchResponse:
        """Search documents and files. Raises ValueError on an invalid filter."""

    @abstractmethod
    def advanced_search(
        self,
        query: str | None = None,
        doc_type: str | None = None,
        owner_id: str | None = None,
        tags: list[str] | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> SearchResponse:
        """Search with tag and created_at range filters."""

    @abstractmethod
    def suggest(self, prefix: str, size: int = 10, owner_id: str | None = None) -> list[str]:
        """Return up to ``size`` distinct titles/names matching ``prefix``."""

    @abstractmethod
    def index_document(self, document: dict[str, Any]) -> None:
        """Upsert a document. Must be idempotent."""

    @abstractmethod
    def index_file(self, file_data: dict[str, Any]) -> None:
        """Upsert a file. Must be idempotent."""

    @abstractmethod
    def delete(self, doc_type: str, doc_id: str) -> bool:
        """Remove a document or file. Returns False when it was not indexed."""

    @abstractmethod
    def reindex(
        self,
        documents: list[dict[str, Any]] | None = None,
        files: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Rebuild from the given source rows.

        Returns ``{"status": "reindexed", "indices": [...], "indexed_counts":
        {"documents": n, "files": n}}``.
        """

    @abstractmethod
    def stats(self) -> dict[str, Any]:
        """Return ``{"backend": name, "documents": n, "files": n, ...}``."""

    @abstractmethod
    def parent_ids(self, doc_type: str, owner_id: str | None = None) -> set[str]:
        """Return the ids of every indexed ``document`` or ``file``, optionally for one owner."""
