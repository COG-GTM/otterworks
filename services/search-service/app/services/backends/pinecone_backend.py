"""Pinecone hybrid backend (stub; implemented in the pinecone-backend slice)."""

from __future__ import annotations

from typing import Any

from app.config import PineconeConfig
from app.models.search_result import SearchResponse
from app.services.backends.base import SearchBackend

_NOT_IMPLEMENTED = "PineconeBackend is not implemented yet"


class PineconeBackend(SearchBackend):
    """One Pinecone document index, namespace per tenant, owner filter on every query."""

    name = "pinecone"

    def __init__(self, config: PineconeConfig) -> None:
        self.config = config
        self.index_name = config.index_name
        self.namespace = config.namespace

    def ensure_ready(self) -> None:
        raise NotImplementedError(_NOT_IMPLEMENTED)

    def ping(self) -> bool:
        return False

    def search(
        self,
        query: str,
        doc_type: str | None = None,
        owner_id: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> SearchResponse:
        raise NotImplementedError(_NOT_IMPLEMENTED)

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
        raise NotImplementedError(_NOT_IMPLEMENTED)

    def suggest(self, prefix: str, size: int = 10, owner_id: str | None = None) -> list[str]:
        raise NotImplementedError(_NOT_IMPLEMENTED)

    def index_document(self, document: dict[str, Any]) -> None:
        raise NotImplementedError(_NOT_IMPLEMENTED)

    def index_file(self, file_data: dict[str, Any]) -> None:
        raise NotImplementedError(_NOT_IMPLEMENTED)

    def delete(self, doc_type: str, doc_id: str) -> bool:
        raise NotImplementedError(_NOT_IMPLEMENTED)

    def reindex(
        self,
        documents: list[dict[str, Any]] | None = None,
        files: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        raise NotImplementedError(_NOT_IMPLEMENTED)

    def stats(self) -> dict[str, Any]:
        raise NotImplementedError(_NOT_IMPLEMENTED)

    def parent_ids(self, doc_type: str, owner_id: str | None = None) -> set[str]:
        raise NotImplementedError(_NOT_IMPLEMENTED)
