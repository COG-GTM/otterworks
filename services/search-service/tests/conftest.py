"""Pytest fixtures for Search Service tests.

The suite runs once per ``SEARCH_BACKEND`` mode (meili, dual, pinecone) with
no network and no secret. MeiliSearch is a mocked ``meilisearch.Client``.
Pinecone is faked at two levels:

* the SDK entry point ``pinecone.Pinecone`` is replaced by a ``MagicMock`` for
  every test, so nothing can open a connection;
* the ``app`` fixture swaps ``PineconeBackend`` for ``FakePineconeBackend``, an
  in-memory ``SearchBackend``, so the API tests exercise the real routes,
  ``build_backend`` and ``DualBackend`` without the Pinecone wire format.

Tests of the real ``PineconeBackend`` build it themselves with their own
faked client; these fixtures do not touch that path.
"""

from __future__ import annotations

import os
import sys
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from app.config import (
    AppConfig,
    AuthConfig,
    MeiliSearchConfig,
    PineconeConfig,
    SearchConfig,
    SQSConfig,
)
from app.main import create_app
from app.models.search_result import SearchHit, SearchResponse
from app.services.backends.pinecone_backend import PineconeBackend
from app.services.meilisearch_client import MeiliSearchService

# Unit tests never use a real key, even when the shell has one.
os.environ["PINECONE_API_KEY"] = "unit-test-key"

PINECONE_BACKEND_MODULE = "app.services.backends.pinecone_backend"

# These assert MeiliSearch client behaviour itself, so they only apply when
# MeiliSearch serves reads.
MEILI_READ_ONLY_TESTS = (
    "tests/test_health.py::TestReadinessEndpoint::test_not_ready_when_meilisearch_disconnected",
    "tests/test_search_api.py::TestSuggestEndpoint::test_suggest_scoped_to_caller",
)

# What the API tests expect an index to already hold.
FAKE_PINECONE_SEED = (
    {"id": "doc-1", "title": "Test Document", "content": "Some content here",
     "owner_id": "user-1", "tags": ["test"], "type": "document"},
    {"id": "doc-123", "title": "My Document", "content": "Document body text",
     "owner_id": "user-1", "tags": ["work"], "type": "document"},
)


def search_mode() -> str:
    return os.getenv("SEARCH_BACKEND", "meili").strip().lower() or "meili"


def pytest_report_header(config: pytest.Config) -> str:
    return f"SEARCH_BACKEND={search_mode()} SEARCH_SHADOW={os.getenv('SEARCH_SHADOW', '0')}"


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if search_mode() != "pinecone":
        return
    skip = pytest.mark.skip(reason="asserts MeiliSearch client behaviour; reads use Pinecone in this mode")
    for item in items:
        if item.nodeid.endswith(MEILI_READ_ONLY_TESTS):
            item.add_marker(skip)


class FakePineconeBackend(PineconeBackend):
    """In-memory stand-in for ``PineconeBackend`` with the same contract.

    Term matching over title/content/name, an owner filter on every read,
    tag and created_at filters, paging, and deletes by parent id.
    """

    def __init__(self, config: PineconeConfig) -> None:
        self.config = config
        self.index_name = config.index_name
        self.namespace = config.namespace
        self.items: dict[tuple[str, str], dict[str, Any]] = {}
        for row in FAKE_PINECONE_SEED:
            self.items[(row["type"], row["id"])] = dict(row)

    def ensure_ready(self) -> None:
        return None

    def ping(self) -> bool:
        return True

    def _match(
        self,
        query: str | None,
        doc_type: str | None,
        owner_id: str | None,
        tags: list[str] | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> list[dict[str, Any]]:
        if doc_type not in (None, "", "document", "file"):
            raise ValueError(f"Invalid type filter: {doc_type}")
        terms = (query or "").lower().split()
        rows = []
        for (kind, _), row in self.items.items():
            if doc_type and kind != doc_type:
                continue
            if owner_id and row.get("owner_id") != owner_id:
                continue
            if tags and not set(tags) & set(row.get("tags") or []):
                continue
            created = str(row.get("created_at") or "")
            if date_from and created < date_from:
                continue
            if date_to and created > date_to:
                continue
            text = " ".join(
                str(row.get(key) or "") for key in ("title", "name", "content", "content_text")
            ).lower()
            if all(term in text for term in terms):
                rows.append(row)
        return rows

    @staticmethod
    def _hit(row: dict[str, Any]) -> SearchHit:
        return SearchHit(
            id=str(row["id"]),
            title=row.get("title") or row.get("name") or "",
            content_snippet=str(row.get("content") or row.get("content_text") or "")[:200],
            type=row.get("type", "document"),
            owner_id=row.get("owner_id", ""),
            tags=list(row.get("tags") or []),
            score=1.0,
            created_at=row.get("created_at"),
            updated_at=row.get("updated_at"),
            mime_type=row.get("mime_type"),
            folder_id=row.get("folder_id") or None,
            size=row.get("size"),
        )

    def _page(self, rows: list[dict[str, Any]], query: str, page: int, page_size: int) -> SearchResponse:
        start = (page - 1) * page_size
        hits = [self._hit(row) for row in rows[start:start + page_size]]
        return SearchResponse(results=hits, total=len(rows), page=page, page_size=page_size, query=query)

    def search(self, query, doc_type=None, owner_id=None, page=1, page_size=20):  # type: ignore[no-untyped-def]
        return self._page(self._match(query, doc_type, owner_id), query, page, page_size)

    def advanced_search(  # type: ignore[no-untyped-def]
        self, query=None, doc_type=None, owner_id=None, tags=None,
        date_from=None, date_to=None, page=1, page_size=20,
    ):
        rows = self._match(query, doc_type, owner_id, tags, date_from, date_to)
        return self._page(rows, query or "", page, page_size)

    def suggest(self, prefix: str, size: int = 10, owner_id: str | None = None) -> list[str]:
        titles: list[str] = []
        for row in self._match(None, None, owner_id):
            title = row.get("title") or row.get("name") or ""
            words = title.lower().split()
            if title not in titles and any(word.startswith(prefix.lower()) for word in words):
                titles.append(title)
        return titles[:size]

    def index_document(self, document: dict[str, Any]) -> None:
        self.items[("document", str(document["id"]))] = {**document, "type": "document"}

    def index_file(self, file_data: dict[str, Any]) -> None:
        self.items[("file", str(file_data["id"]))] = {**file_data, "type": "file"}

    def delete(self, doc_type: str, doc_id: str) -> bool:
        return self.items.pop((doc_type, str(doc_id)), None) is not None

    def reindex(self, documents=None, files=None):  # type: ignore[no-untyped-def]
        self.items.clear()
        for document in documents or []:
            self.index_document(document)
        for file_data in files or []:
            self.index_file(file_data)
        return {
            "status": "reindexed",
            "indices": [self.index_name],
            "indexed_counts": {"documents": len(documents or []), "files": len(files or [])},
        }

    def stats(self) -> dict[str, Any]:
        kinds = [kind for kind, _ in self.items]
        return {
            "backend": self.name,
            "documents": kinds.count("document"),
            "files": kinds.count("file"),
        }

    def parent_ids(self, doc_type: str, owner_id: str | None = None) -> set[str]:
        return {
            doc_id for (kind, doc_id), row in self.items.items()
            if kind == doc_type and (owner_id is None or row.get("owner_id") == owner_id)
        }


@pytest.fixture(autouse=True)
def pinecone_sdk():
    """Replace the Pinecone SDK client class so no test can reach the network."""
    sdk = MagicMock(name="pinecone.Pinecone")
    patches = [patch("pinecone.Pinecone", sdk)]
    module = sys.modules.get(PINECONE_BACKEND_MODULE)
    if module is not None and hasattr(module, "Pinecone"):
        patches.append(patch(f"{PINECONE_BACKEND_MODULE}.Pinecone", sdk))
    for item in patches:
        item.start()
    try:
        yield sdk
    finally:
        for item in reversed(patches):
            item.stop()


@pytest.fixture()
def app_config() -> AppConfig:
    """Create a test AppConfig with auth disabled."""
    return AppConfig(
        service_name="search-service-test",
        port=8087,
        debug=True,
        log_level="DEBUG",
        meilisearch=MeiliSearchConfig(
            url="http://localhost:7700",
            api_key="",
            documents_index="test-otterworks-documents",
            files_index="test-otterworks-files",
        ),
        search=SearchConfig(),
        pinecone=PineconeConfig(
            api_key="unit-test-key", index_name="test-ow-search", namespace="unit-test"
        ),
        sqs=SQSConfig(enabled=False),
        auth=AuthConfig(service_token="", require_auth=False),
    )


@pytest.fixture()
def mock_meilisearch_client() -> MagicMock:
    """Create a mock meilisearch.Client."""
    mock = MagicMock()

    mock_health = {"status": "available"}
    mock.health.return_value = mock_health

    mock_task = MagicMock()
    mock_task.task_uid = 1
    mock_task_result = MagicMock()
    mock_task_result.status = "succeeded"
    mock.wait_for_task.return_value = mock_task_result

    mock_index = MagicMock()
    mock_index.add_documents.return_value = mock_task
    mock_index.delete_document.return_value = mock_task
    mock_index.search.return_value = {"hits": [], "estimatedTotalHits": 0}
    mock.index.return_value = mock_index

    mock.create_index.return_value = mock_task
    mock.delete_index.return_value = mock_task
    mock.get_index.side_effect = None

    return mock


@pytest.fixture()
def app(app_config: AppConfig, mock_meilisearch_client: MagicMock):
    """Create a Flask test app with mocked MeiliSearch and an in-memory Pinecone."""
    with (
        patch("app.services.meilisearch_client.meilisearch.Client") as mock_cls,
        patch(f"{PINECONE_BACKEND_MODULE}.PineconeBackend", FakePineconeBackend),
    ):
        mock_cls.return_value = mock_meilisearch_client
        flask_app = create_app(app_config)
        flask_app.config["TESTING"] = True
        try:
            yield flask_app
        finally:
            # Let queued shadow comparisons finish so none runs into the next test.
            hook = getattr(flask_app.config.get("SEARCH_SERVICE"), "shadow_hook", None)
            if hook is not None and hasattr(hook, "wait"):
                hook.wait()
                hook.close()


@pytest.fixture()
def client(app):
    """Create a Flask test client."""
    return app.test_client()


@pytest.fixture()
def meilisearch_service(app_config: AppConfig, mock_meilisearch_client: MagicMock) -> MeiliSearchService:
    """Create a MeiliSearchService with a mocked client."""
    with patch("app.services.meilisearch_client.meilisearch.Client") as mock_cls:
        mock_cls.return_value = mock_meilisearch_client
        service = MeiliSearchService(app_config.meilisearch)
        return service
