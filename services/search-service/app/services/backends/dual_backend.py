"""Dual-write backend: writes go to both stores, reads come from the primary."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import structlog

from app.models.search_result import SearchResponse
from app.services.backends.base import SearchBackend

logger = structlog.get_logger()

ShadowHook = Callable[[str, dict[str, Any], SearchResponse], None]


class DualBackend(SearchBackend):
    """Reads ``primary``; mirrors every write to ``secondary``.

    A secondary failure is logged and never fails the request. When
    ``shadow_hook`` is set it is called after each primary read with
    ``(operation, kwargs, primary_response)`` and must not raise.
    """

    name = "dual"

    def __init__(
        self,
        primary: SearchBackend,
        secondary: SearchBackend,
        shadow_hook: ShadowHook | None = None,
    ) -> None:
        self.primary = primary
        self.secondary = secondary
        self.shadow_hook = shadow_hook

    def _mirror(self, operation: str, *args: Any, **kwargs: Any) -> Any:
        try:
            return getattr(self.secondary, operation)(*args, **kwargs)
        except Exception:
            logger.exception("dual_secondary_failed", operation=operation, backend=self.secondary.name)
            return None

    def _shadow(self, operation: str, kwargs: dict[str, Any], response: SearchResponse) -> None:
        if self.shadow_hook is None:
            return
        try:
            self.shadow_hook(operation, kwargs, response)
        except Exception:
            logger.exception("shadow_hook_failed", operation=operation)

    def ensure_ready(self) -> None:
        self.primary.ensure_ready()
        self._mirror("ensure_ready")

    def ping(self) -> bool:
        return self.primary.ping()

    def search(
        self,
        query: str,
        doc_type: str | None = None,
        owner_id: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> SearchResponse:
        kwargs = {
            "query": query, "doc_type": doc_type, "owner_id": owner_id,
            "page": page, "page_size": page_size,
        }
        response = self.primary.search(**kwargs)
        self._shadow("search", kwargs, response)
        return response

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
        kwargs = {
            "query": query, "doc_type": doc_type, "owner_id": owner_id, "tags": tags,
            "date_from": date_from, "date_to": date_to, "page": page, "page_size": page_size,
        }
        response = self.primary.advanced_search(**kwargs)
        self._shadow("advanced_search", kwargs, response)
        return response

    def suggest(self, prefix: str, size: int = 10, owner_id: str | None = None) -> list[str]:
        return self.primary.suggest(prefix, size=size, owner_id=owner_id)

    def index_document(self, document: dict[str, Any]) -> None:
        self.primary.index_document(document)
        self._mirror("index_document", document)

    def index_file(self, file_data: dict[str, Any]) -> None:
        self.primary.index_file(file_data)
        self._mirror("index_file", file_data)

    def delete(self, doc_type: str, doc_id: str) -> bool:
        deleted = self.primary.delete(doc_type, doc_id)
        self._mirror("delete", doc_type, doc_id)
        return deleted

    def reindex(
        self,
        documents: list[dict[str, Any]] | None = None,
        files: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        result = self.primary.reindex(documents=documents, files=files)
        self._mirror("reindex", documents=documents, files=files)
        return result

    def stats(self) -> dict[str, Any]:
        primary = self.primary.stats()
        return {
            "backend": self.name,
            "documents": primary.get("documents", 0),
            "files": primary.get("files", 0),
            "primary": primary,
            "secondary": self._mirror("stats"),
        }

    def parent_ids(self, doc_type: str, owner_id: str | None = None) -> set[str]:
        return self.primary.parent_ids(doc_type, owner_id=owner_id)
