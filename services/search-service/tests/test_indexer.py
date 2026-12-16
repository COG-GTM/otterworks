"""Tests for the Indexer service."""

from __future__ import annotations

from typing import Any, ClassVar
from unittest.mock import MagicMock, patch

import pytest
import requests

from app.config import MeiliSearchConfig
from app.services.backends.base import SearchBackend
from app.services.backends.dual_backend import DualBackend
from app.services.indexer import Indexer, SourceFetchError
from app.services.meilisearch_client import MeiliSearchService


class FakeBackend(SearchBackend):
    """In-memory SearchBackend keyed by parent id, standing in for either store."""

    def __init__(self, name: str = "fake") -> None:
        self.name = name
        self.store: dict[str, dict[str, dict[str, Any]]] = {"document": {}, "file": {}}
        self.reindex_calls = 0

    def ensure_ready(self) -> None:
        pass

    def ping(self) -> bool:
        return True

    def search(self, *args: Any, **kwargs: Any):  # type: ignore[no-untyped-def]
        raise NotImplementedError

    def advanced_search(self, *args: Any, **kwargs: Any):  # type: ignore[no-untyped-def]
        raise NotImplementedError

    def suggest(self, prefix: str, size: int = 10, owner_id: str | None = None) -> list[str]:
        return []

    def index_document(self, document: dict[str, Any]) -> None:
        self.store["document"][document["id"]] = dict(document)

    def index_file(self, file_data: dict[str, Any]) -> None:
        self.store["file"][file_data["id"]] = dict(file_data)

    def delete(self, doc_type: str, doc_id: str) -> bool:
        return self.store[doc_type].pop(doc_id, None) is not None

    def reindex(
        self,
        documents: list[dict[str, Any]] | None = None,
        files: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        self.reindex_calls += 1
        self.store = {
            "document": {d["id"]: dict(d) for d in documents or []},
            "file": {f["id"]: dict(f) for f in files or []},
        }
        return {
            "status": "reindexed",
            "indices": ["documents", "files"],
            "indexed_counts": {"documents": len(documents or []), "files": len(files or [])},
        }

    def stats(self) -> dict[str, Any]:
        return {
            "backend": self.name,
            "documents": len(self.store["document"]),
            "files": len(self.store["file"]),
        }

    def parent_ids(self, doc_type: str, owner_id: str | None = None) -> set[str]:
        return set(self.store[doc_type])


class FakeFileText:
    """FileTextSource stand-in: returns the body stored for (owner_id, file_id)."""

    def __init__(self, bodies: dict[tuple[str, str], str] | None = None) -> None:
        self.bodies = bodies or {}
        self.calls: list[tuple[str, str, str | None]] = []

    def fetch_text(self, owner_id: str, file_id: str, mime_type: str | None) -> str:
        self.calls.append((owner_id, file_id, mime_type))
        return self.bodies.get((owner_id, file_id), "")


def _response(status: int = 200, body: dict[str, Any] | None = None) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = body or {}
    return resp


@pytest.fixture()
def dual() -> DualBackend:
    return DualBackend(FakeBackend("meili"), FakeBackend("pinecone"))


@pytest.fixture()
def file_text() -> FakeFileText:
    return FakeFileText({("user-1", "file-1"): "quarterly otter census"})


@pytest.fixture()
def dual_indexer(dual: DualBackend, file_text: FakeFileText) -> Indexer:
    return Indexer(dual, file_text)


@pytest.fixture()
def mock_ms_service() -> MeiliSearchService:
    """Create a MeiliSearchService with mocked client."""
    with patch("app.services.meilisearch_client.meilisearch.Client") as mock_cls:
        mock_client = MagicMock()

        mock_task = MagicMock()
        mock_task.task_uid = 1
        mock_task_result = MagicMock()
        mock_task_result.status = "succeeded"
        mock_client.wait_for_task.return_value = mock_task_result

        mock_index = MagicMock()
        mock_index.add_documents.return_value = mock_task
        mock_index.delete_document.return_value = mock_task
        mock_index.get_document.return_value = {"id": "doc-1"}
        mock_client.index.return_value = mock_index

        mock_client.create_index.return_value = mock_task
        mock_client.delete_index.return_value = mock_task
        mock_client.get_index.side_effect = None
        mock_client.health.return_value = {"status": "available"}

        mock_cls.return_value = mock_client
        service = MeiliSearchService(MeiliSearchConfig(
            documents_index="test-docs",
            files_index="test-files",
        ))
        yield service


@pytest.fixture()
def indexer(mock_ms_service: MeiliSearchService) -> Indexer:
    return Indexer(mock_ms_service)


class TestIndexer:
    """Tests for Indexer logic."""

    def test_index_document_success(self, indexer: Indexer):
        result = indexer.index_document({
            "id": "doc-1",
            "title": "Test Doc",
            "content": "Hello world",
            "owner_id": "user-1",
        })
        assert result["status"] == "indexed"
        assert result["type"] == "document"

    def test_index_document_missing_id(self, indexer: Indexer):
        with pytest.raises(ValueError, match="id"):
            indexer.index_document({"title": "No ID"})

    def test_index_document_missing_title(self, indexer: Indexer):
        with pytest.raises(ValueError, match="title"):
            indexer.index_document({"id": "doc-1"})

    def test_index_file_success(self, indexer: Indexer):
        result = indexer.index_file({
            "id": "file-1",
            "name": "report.pdf",
            "mime_type": "application/pdf",
            "owner_id": "user-1",
        })
        assert result["status"] == "indexed"
        assert result["type"] == "file"

    def test_index_file_missing_id(self, indexer: Indexer):
        with pytest.raises(ValueError, match="id"):
            indexer.index_file({"name": "report.pdf"})

    def test_index_file_missing_name(self, indexer: Indexer):
        with pytest.raises(ValueError, match="name"):
            indexer.index_file({"id": "file-1"})

    def test_remove_document(self, indexer: Indexer):
        result = indexer.remove("document", "doc-1")
        assert result["status"] == "deleted"
        assert result["type"] == "document"

    def test_remove_invalid_type(self, indexer: Indexer):
        with pytest.raises(ValueError, match="Invalid type"):
            indexer.remove("invalid", "id-1")

    def test_process_event_index_document(self, indexer: Indexer):
        result = indexer.process_event({
            "action": "index_document",
            "data": {"id": "doc-1", "title": "Test"},
        })
        assert result is not None
        assert result["status"] == "indexed"

    def test_process_event_index_file(self, indexer: Indexer):
        result = indexer.process_event({
            "action": "index_file",
            "data": {"id": "file-1", "name": "test.pdf"},
        })
        assert result is not None
        assert result["status"] == "indexed"

    def test_process_event_delete(self, indexer: Indexer):
        result = indexer.process_event({
            "action": "delete",
            "data": {"id": "doc-1", "type": "document"},
        })
        assert result is not None
        assert result["status"] == "deleted"

    def test_process_event_unknown_action(self, indexer: Indexer):
        result = indexer.process_event({"action": "unknown", "data": {}})
        assert result is None


FILE_PAYLOAD = {
    "id": "file-1",
    "name": "census.txt",
    "mime_type": "text/plain",
    "owner_id": "user-1",
    "folder_id": "folder-1",
    "size": 22,
}


class TestDualWrite:
    """Every write reaches both stores when the backend is ``dual``."""

    def test_index_document_writes_both(self, dual_indexer: Indexer, dual: DualBackend):
        dual_indexer.index_document({"id": "doc-1", "title": "T", "content": "body"})
        assert dual.primary.store["document"]["doc-1"]["content"] == "body"
        assert dual.secondary.store["document"]["doc-1"] == dual.primary.store["document"]["doc-1"]

    def test_index_document_is_idempotent(self, dual_indexer: Indexer, dual: DualBackend):
        payload = {"id": "doc-1", "title": "T", "content": "body"}
        dual_indexer.index_document(payload)
        first = dict(dual.secondary.store["document"])
        dual_indexer.index_document(payload)
        assert dual.secondary.store["document"] == first
        assert dual.primary.stats()["documents"] == 1

    def test_update_replaces_in_both(self, dual_indexer: Indexer, dual: DualBackend):
        dual_indexer.index_document({"id": "doc-1", "title": "T", "content": "old"})
        dual_indexer.index_document({"id": "doc-1", "title": "T2", "content": "new"})
        for backend in (dual.primary, dual.secondary):
            assert backend.store["document"]["doc-1"]["title"] == "T2"
            assert backend.store["document"]["doc-1"]["content"] == "new"

    def test_index_file_carries_content_text_to_both(
        self, dual_indexer: Indexer, dual: DualBackend, file_text: FakeFileText
    ):
        dual_indexer.index_file(FILE_PAYLOAD)
        assert file_text.calls == [("user-1", "file-1", "text/plain")]
        for backend in (dual.primary, dual.secondary):
            assert backend.store["file"]["file-1"]["content_text"] == "quarterly otter census"
            assert backend.store["file"]["file-1"]["folder_id"] == "folder-1"

    def test_index_file_is_idempotent(self, dual_indexer: Indexer, dual: DualBackend):
        dual_indexer.index_file(FILE_PAYLOAD)
        first = dict(dual.secondary.store["file"])
        dual_indexer.index_file(FILE_PAYLOAD)
        assert dual.secondary.store["file"] == first

    def test_supplied_content_text_wins(
        self, dual_indexer: Indexer, dual: DualBackend, file_text: FakeFileText
    ):
        dual_indexer.index_file({**FILE_PAYLOAD, "content_text": "from the caller"})
        assert file_text.calls == []
        assert dual.secondary.store["file"]["file-1"]["content_text"] == "from the caller"

    def test_file_without_text_source_gets_empty_content_text(self):
        backend = FakeBackend()
        Indexer(backend).index_file(FILE_PAYLOAD)
        assert backend.store["file"]["file-1"]["content_text"] == ""

    def test_delete_removes_parent_from_both(self, dual_indexer: Indexer, dual: DualBackend):
        dual_indexer.index_document({"id": "doc-1", "title": "T"})
        dual_indexer.index_file(FILE_PAYLOAD)
        assert dual_indexer.remove("document", "doc-1")["status"] == "deleted"
        assert dual_indexer.remove("file", "file-1")["status"] == "deleted"
        for backend in (dual.primary, dual.secondary):
            assert backend.store == {"document": {}, "file": {}}

    def test_delete_reaches_secondary_when_primary_has_no_copy(
        self, dual_indexer: Indexer, dual: DualBackend
    ):
        dual.secondary.index_document({"id": "doc-1", "title": "T"})
        assert dual_indexer.remove("document", "doc-1")["status"] == "not_found"
        assert dual.secondary.store["document"] == {}

    def test_secondary_failure_does_not_fail_the_write(self, file_text: FakeFileText):
        secondary = FakeBackend("pinecone")
        secondary.index_document = MagicMock(side_effect=RuntimeError("down"))  # type: ignore[method-assign]
        dual = DualBackend(FakeBackend("meili"), secondary)
        result = Indexer(dual, file_text).index_document({"id": "doc-1", "title": "T"})
        assert result["status"] == "indexed"
        assert "doc-1" in dual.primary.store["document"]


class TestMoveFile:
    """``file_moved`` re-indexes the file with its new folder."""

    SOURCE: ClassVar[dict[str, Any]] = {
        "id": "file-1",
        "name": "census.txt",
        "mime_type": "text/plain",
        "size_bytes": 22,
        "folder_id": "folder-2",
        "owner_id": "user-1",
        "is_trashed": False,
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-02T00:00:00Z",
        "shared_with": [],
    }

    def test_move_updates_folder_in_both(self, dual_indexer: Indexer, dual: DualBackend):
        dual_indexer.index_file(FILE_PAYLOAD)
        with patch("app.services.indexer.requests.get", return_value=_response(200, self.SOURCE)) as get:
            result = dual_indexer.move_file(
                {"id": "file-1", "owner_id": "user-1", "folder_id": "folder-2"}
            )
        assert get.call_args.args[0].endswith("/api/v1/files/file-1")
        assert result == {"status": "indexed", "id": "file-1", "type": "file"}
        for backend in (dual.primary, dual.secondary):
            stored = backend.store["file"]["file-1"]
            assert stored["folder_id"] == "folder-2"
            assert stored["name"] == "census.txt"
            assert stored["size"] == 22
            assert stored["content_text"] == "quarterly otter census"

    def test_move_to_root_clears_folder(self, dual_indexer: Indexer, dual: DualBackend):
        dual_indexer.index_file({**FILE_PAYLOAD, "folder_id": "folder-1"})
        source = {**self.SOURCE, "folder_id": None}
        with patch("app.services.indexer.requests.get", return_value=_response(200, source)):
            dual_indexer.move_file({"id": "file-1", "owner_id": "user-1", "folder_id": None})
        assert dual.secondary.store["file"]["file-1"]["folder_id"] is None

    def test_stale_move_event_keeps_the_source_folder(
        self, dual_indexer: Indexer, dual: DualBackend
    ):
        with patch("app.services.indexer.requests.get", return_value=_response(200, self.SOURCE)):
            dual_indexer.move_file({"id": "file-1", "owner_id": "user-1", "folder_id": "folder-1"})
        for backend in (dual.primary, dual.secondary):
            assert backend.store["file"]["file-1"]["folder_id"] == "folder-2"

    def test_move_uses_event_folder_when_source_has_none(
        self, dual_indexer: Indexer, dual: DualBackend
    ):
        source = {k: v for k, v in self.SOURCE.items() if k != "folder_id"}
        with patch("app.services.indexer.requests.get", return_value=_response(200, source)):
            dual_indexer.move_file({"id": "file-1", "folder_id": "folder-7"})
        assert dual.primary.store["file"]["file-1"]["folder_id"] == "folder-7"

    def test_move_raises_when_file_service_returns_invalid_json(self, dual_indexer: Indexer):
        bad = _response(200)
        bad.json.side_effect = ValueError("not json")
        with patch("app.services.indexer.requests.get", return_value=bad), pytest.raises(SourceFetchError):
            dual_indexer.move_file({"id": "file-1"})

    def test_move_of_trashed_file_is_skipped(self, dual_indexer: Indexer, dual: DualBackend):
        source = {**self.SOURCE, "is_trashed": True}
        with patch("app.services.indexer.requests.get", return_value=_response(200, source)):
            result = dual_indexer.move_file({"id": "file-1", "folder_id": "folder-2"})
        assert result["status"] == "skipped"
        assert dual.primary.store["file"] == {}

    def test_move_of_unknown_file_is_skipped(self, dual_indexer: Indexer):
        with patch("app.services.indexer.requests.get", return_value=_response(404)):
            assert dual_indexer.move_file({"id": "file-9"})["status"] == "skipped"

    def test_move_raises_when_file_service_fails(self, dual_indexer: Indexer):
        with patch("app.services.indexer.requests.get", return_value=_response(503)), pytest.raises(SourceFetchError):
            dual_indexer.move_file({"id": "file-1"})
        with patch(
            "app.services.indexer.requests.get",
            side_effect=requests.ConnectionError("refused"),
        ), pytest.raises(SourceFetchError):
            dual_indexer.move_file({"id": "file-1"})

    def test_move_requires_id(self, dual_indexer: Indexer):
        with pytest.raises(ValueError, match="id"):
            dual_indexer.move_file({"folder_id": "folder-2"})

    def test_process_event_move_file(self, dual_indexer: Indexer, dual: DualBackend):
        with patch("app.services.indexer.requests.get", return_value=_response(200, self.SOURCE)):
            result = dual_indexer.process_event(
                {"action": "move_file", "data": {"id": "file-1", "folder_id": "folder-2"}}
            )
        assert result is not None and result["status"] == "indexed"


def _doc(i: int) -> dict[str, Any]:
    return {
        "id": f"doc-{i}", "title": f"Doc {i}", "content": f"body {i}", "owner_id": "user-1",
        "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z",
    }


def _file(i: int) -> dict[str, Any]:
    return {
        "id": f"file-{i}", "name": f"f{i}.txt", "mime_type": "text/plain", "size_bytes": i,
        "folder_id": None, "owner_id": "user-1", "is_trashed": False,
        "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z",
    }


class FakeSources:
    """Serves the document-service and file-service list endpoints."""

    def __init__(self, documents: int, files: int) -> None:
        self.documents = [_doc(i) for i in range(documents)]
        self.files = [_file(i) for i in range(files)]
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail: dict[tuple[str, int], Any] = {}

    def get(self, url: str, params: dict[str, Any] | None = None, timeout: int = 0) -> MagicMock:
        params = params or {}
        self.calls.append((url, params))
        is_docs = "/documents" in url
        kind = "documents" if is_docs else "files"
        page = params["page"]
        failure = self.fail.get((kind, page))
        if isinstance(failure, Exception):
            raise failure
        if failure:
            return _response(failure)
        # Each service honours only its own page-size parameter.
        size = params.get("size", 20) if is_docs else params.get("page_size", 50)
        rows = self.documents if is_docs else self.files
        chunk = rows[(page - 1) * size : page * size]
        if is_docs:
            return _response(200, {"items": chunk, "total": len(rows), "page": page, "size": size})
        return _response(200, {"files": chunk, "total": len(rows), "page": page, "page_size": size})


class TestReindex:
    """``/reindex`` crawls both sources completely or fails without writing."""

    def test_reindex_counts_match_sources_in_both(self, dual: DualBackend):
        sources = FakeSources(documents=250, files=120)
        bodies = FakeFileText({("user-1", "file-7"): "seven"})
        with patch("app.services.indexer.requests.get", side_effect=sources.get):
            result = Indexer(dual, bodies).reindex()
        assert result["status"] == "reindexed"
        assert result["indexed_counts"] == {"documents": 250, "files": 120}
        for backend in (dual.primary, dual.secondary):
            assert backend.stats()["documents"] == 250
            assert backend.stats()["files"] == 120
            assert backend.store["file"]["file-7"]["content_text"] == "seven"
            assert backend.store["file"]["file-8"]["content_text"] == ""
        assert len(bodies.calls) == 120

    def test_reindex_uses_each_sources_page_size_parameter(self, dual: DualBackend):
        sources = FakeSources(documents=250, files=120)
        with patch("app.services.indexer.requests.get", side_effect=sources.get):
            Indexer(dual).reindex()
        doc_calls = [p for url, p in sources.calls if "/documents" in url]
        file_calls = [p for url, p in sources.calls if "/files" in url]
        assert all(p == {"page": p["page"], "size": 100} for p in doc_calls)
        assert all(p == {"page": p["page"], "page_size": 100} for p in file_calls)
        # 250 rows at 100 per page: three pages plus the empty one that ends the crawl.
        assert [p["page"] for p in doc_calls] == [1, 2, 3, 4]
        assert [p["page"] for p in file_calls] == [1, 2, 3]

    def test_reindex_is_idempotent(self, dual: DualBackend):
        sources = FakeSources(documents=30, files=10)
        indexer = Indexer(dual)
        with patch("app.services.indexer.requests.get", side_effect=sources.get):
            first = indexer.reindex()
            snapshot = {k: dict(v) for k, v in dual.secondary.store.items()}
            second = indexer.reindex()
        assert first == second
        assert dual.secondary.store == snapshot

    @pytest.mark.parametrize(
        "failure",
        [
            {("documents", 1): 500},
            {("documents", 2): 503},
            {("files", 1): 500},
            {("files", 2): requests.ConnectionError("refused")},
            {("documents", 1): requests.Timeout("slow")},
        ],
    )
    def test_reindex_fails_and_keeps_the_index_when_a_source_fails(
        self, dual: DualBackend, failure: dict[tuple[str, int], Any]
    ):
        dual.index_document({"id": "existing", "title": "kept"})
        sources = FakeSources(documents=150, files=150)
        sources.fail = failure
        with patch("app.services.indexer.requests.get", side_effect=sources.get), pytest.raises(SourceFetchError):
            Indexer(dual).reindex()
        for backend in (dual.primary, dual.secondary):
            assert backend.reindex_calls == 0
            assert set(backend.store["document"]) == {"existing"}

    def test_reindex_fails_when_a_source_returns_fewer_rows_than_its_total(
        self, dual: DualBackend
    ):
        sources = FakeSources(documents=150, files=0)

        def short(url: str, params: dict[str, Any] | None = None, timeout: int = 0) -> MagicMock:
            resp = sources.get(url, params, timeout)
            if "/documents" in url and (params or {}).get("page") == 2:
                resp.json.return_value = {"items": [], "total": 150}
            return resp

        with patch("app.services.indexer.requests.get", side_effect=short), pytest.raises(SourceFetchError, match="100 of 150"):
            Indexer(dual).reindex()
        assert dual.primary.reindex_calls == 0

    def test_reindex_of_empty_sources_succeeds(self, dual: DualBackend):
        sources = FakeSources(documents=0, files=0)
        with patch("app.services.indexer.requests.get", side_effect=sources.get):
            result = Indexer(dual).reindex()
        assert result["indexed_counts"] == {"documents": 0, "files": 0}


class TestStaleQueueEvents:
    """An update consumed after its delete must not bring the item back."""

    EVENT: ClassVar[dict[str, Any]] = {
        "action": "index_document",
        "data": {"id": "doc-9", "title": "Gone", "content": "x", "owner_id": "user-1"},
    }

    def _indexer(self) -> tuple[Indexer, MagicMock]:
        backend = MagicMock()
        return Indexer(backend, confirm_source=True), backend

    def test_update_for_deleted_document_is_undone(self):
        indexer, backend = self._indexer()
        empty = _response(200, {"items": []})
        with patch("app.services.indexer.requests.get", return_value=empty) as get:
            result = indexer.process_event(self.EVENT)
        assert result["status"] == "skipped"
        backend.delete.assert_called_once_with("document", "doc-9")
        assert get.call_count == 2
        assert get.call_args_list[0].kwargs["params"]["title"] == "Gone"
        assert "title" not in get.call_args_list[1].kwargs["params"]
        assert get.call_args.kwargs["params"]["owner_id"] == "user-1"

    def test_source_error_keeps_the_write(self):
        indexer, backend = self._indexer()
        with patch("app.services.indexer.requests.get", return_value=_response(500)):
            assert indexer.process_event(self.EVENT)["status"] == "indexed"
        backend.delete.assert_not_called()

    def test_live_document_stays_indexed(self):
        indexer, backend = self._indexer()
        listed = _response(200, {"items": [{"id": "doc-9"}]})
        with patch("app.services.indexer.requests.get", return_value=listed):
            result = indexer.process_event(self.EVENT)
        assert result["status"] == "indexed"
        backend.delete.assert_not_called()

    def test_trashed_file_is_undone(self):
        indexer, backend = self._indexer()
        event = {"action": "index_file", "data": {"id": "f-9", "name": "a.txt", "owner_id": "u"}}
        source = _response(200, {"id": "f-9", "is_trashed": True})
        with patch("app.services.indexer.requests.get", return_value=source):
            assert indexer.process_event(event)["status"] == "skipped"
        backend.delete.assert_called_once_with("file", "f-9")

    def test_unreachable_source_keeps_the_write(self):
        indexer, backend = self._indexer()
        with patch(
            "app.services.indexer.requests.get", side_effect=requests.ConnectionError("down")
        ):
            assert indexer.process_event(self.EVENT)["status"] == "indexed"
        backend.delete.assert_not_called()
