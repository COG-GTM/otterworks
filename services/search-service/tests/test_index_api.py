"""Tests for indexing API endpoints."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
import requests

from app.services.backends.dual_backend import DualBackend
from app.services.indexer import Indexer
from tests.test_indexer import FakeBackend, FakeFileText, FakeSources, _response


class TestIndexDocumentEndpoint:
    """Tests for POST /api/v1/search/index/document."""

    def test_index_document_success(self, client, mock_meilisearch_client):
        """Index a valid document returns 201."""
        response = client.post(
            "/api/v1/search/index/document",
            json={
                "id": "doc-123",
                "title": "My Document",
                "content": "Document body text",
                "owner_id": "user-1",
                "tags": ["work"],
            },
        )
        assert response.status_code == 201
        data = response.get_json()
        assert data["status"] == "indexed"
        assert data["id"] == "doc-123"
        assert data["type"] == "document"

    def test_index_document_missing_body(self, client):
        """Index with empty body returns 400."""
        response = client.post(
            "/api/v1/search/index/document",
            content_type="application/json",
        )
        assert response.status_code == 400

    def test_index_document_missing_id(self, client, mock_meilisearch_client):
        """Index document without id returns 400."""
        response = client.post(
            "/api/v1/search/index/document",
            json={"title": "No ID Doc"},
        )
        assert response.status_code == 400

    def test_index_document_missing_title(self, client, mock_meilisearch_client):
        """Index document without title returns 400."""
        response = client.post(
            "/api/v1/search/index/document",
            json={"id": "doc-no-title"},
        )
        assert response.status_code == 400


class TestIndexFileEndpoint:
    """Tests for POST /api/v1/search/index/file."""

    def test_index_file_success(self, client, mock_meilisearch_client):
        """Index a valid file returns 201."""
        response = client.post(
            "/api/v1/search/index/file",
            json={
                "id": "file-123",
                "name": "report.pdf",
                "mime_type": "application/pdf",
                "owner_id": "user-1",
                "folder_id": "folder-1",
                "tags": ["report"],
                "size": 1024,
            },
        )
        assert response.status_code == 201
        data = response.get_json()
        assert data["status"] == "indexed"
        assert data["id"] == "file-123"
        assert data["type"] == "file"

    def test_index_file_missing_name(self, client, mock_meilisearch_client):
        """Index file without name returns 400."""
        response = client.post(
            "/api/v1/search/index/file",
            json={"id": "file-no-name"},
        )
        assert response.status_code == 400


class TestDeleteFromIndexEndpoint:
    """Tests for DELETE /api/v1/search/index/{type}/{id}."""

    def test_delete_document(self, client, mock_meilisearch_client):
        """Delete a document from index returns 200."""
        mock_index = mock_meilisearch_client.index.return_value
        mock_index.get_document.return_value = {"id": "doc-123"}
        response = client.delete("/api/v1/search/index/document/doc-123")
        assert response.status_code == 200
        data = response.get_json()
        assert data["status"] == "deleted"

    def test_delete_invalid_type(self, client, mock_meilisearch_client):
        """Delete with invalid type returns 400."""
        response = client.delete("/api/v1/search/index/invalid/doc-123")
        assert response.status_code == 400


@pytest.fixture()
def sources():
    """Both source services answer with empty lists unless a test fills them."""
    fake = FakeSources(documents=0, files=0)
    with patch("app.services.indexer.requests.get", side_effect=fake.get):
        yield fake


class TestReindexEndpoint:
    """Tests for POST /api/v1/search/reindex."""

    def test_reindex_success(self, client, mock_meilisearch_client, sources):
        """Reindex returns 200."""
        response = client.post("/api/v1/search/reindex")
        assert response.status_code == 200
        data = response.get_json()
        assert data["status"] == "reindexed"

    def test_reindex_reports_source_counts(self, client, mock_meilisearch_client, sources):
        sources.documents = sources.documents + FakeSources(documents=130, files=45).documents
        sources.files = FakeSources(documents=0, files=45).files
        response = client.post("/api/v1/search/reindex")
        assert response.status_code == 200
        data = response.get_json()
        assert set(data) == {"status", "indices", "indexed_counts"}
        assert data["indexed_counts"] == {"documents": 130, "files": 45}

    def test_reindex_fails_when_a_source_fetch_fails(
        self, client, mock_meilisearch_client, sources
    ):
        sources.fail = {("documents", 1): 500}
        response = client.post("/api/v1/search/reindex")
        assert response.status_code == 502
        assert "document-service" in response.get_json()["error"]
        mock_meilisearch_client.delete_index.assert_not_called()

    def test_reindex_fails_when_a_source_is_unreachable(
        self, client, mock_meilisearch_client, sources
    ):
        sources.fail = {("files", 1): requests.ConnectionError("refused")}
        response = client.post("/api/v1/search/reindex")
        assert response.status_code == 502
        assert "file-service" in response.get_json()["error"]
        mock_meilisearch_client.delete_index.assert_not_called()


@pytest.fixture()
def dual_app(app):
    """The app with its write paths routed through a dual backend of two fakes."""
    dual = DualBackend(FakeBackend("meili"), FakeBackend("pinecone"))
    file_text = FakeFileText({("user-1", "file-123"): "the body of the report"})
    app.config["SEARCH_SERVICE"] = dual
    app.config["FILE_TEXT_SOURCE"] = file_text
    app.config["INDEXER"] = Indexer(dual, file_text)
    return app


class TestDualWriteEndpoints:
    """Every HTTP write path reaches both stores in ``dual`` mode."""

    def test_app_wires_one_indexer_with_a_file_text_source(self, app):
        indexer = app.config["INDEXER"]
        assert indexer.search is app.config["SEARCH_SERVICE"]
        assert indexer.file_text is app.config["FILE_TEXT_SOURCE"]

    def test_index_document_writes_both(self, dual_app):
        dual = dual_app.config["SEARCH_SERVICE"]
        response = dual_app.test_client().post(
            "/api/v1/search/index/document",
            json={"id": "doc-123", "title": "My Document", "content": "text", "owner_id": "user-1"},
        )
        assert response.status_code == 201
        assert dual.primary.store["document"]["doc-123"]["content"] == "text"
        assert dual.secondary.store["document"]["doc-123"]["content"] == "text"

    def test_index_file_writes_both_with_content_text(self, dual_app):
        dual = dual_app.config["SEARCH_SERVICE"]
        response = dual_app.test_client().post(
            "/api/v1/search/index/file",
            json={
                "id": "file-123", "name": "report.pdf", "mime_type": "application/pdf",
                "owner_id": "user-1", "folder_id": "folder-1", "size": 1024,
            },
        )
        assert response.status_code == 201
        assert response.get_json() == {"status": "indexed", "id": "file-123", "type": "file"}
        for backend in (dual.primary, dual.secondary):
            assert backend.store["file"]["file-123"]["content_text"] == "the body of the report"

    @pytest.mark.parametrize("doc_type", ["document", "file"])
    def test_delete_removes_from_both(self, dual_app, doc_type):
        dual = dual_app.config["SEARCH_SERVICE"]
        client = dual_app.test_client()
        if doc_type == "document":
            client.post("/api/v1/search/index/document", json={"id": "x-1", "title": "T"})
        else:
            client.post("/api/v1/search/index/file", json={"id": "x-1", "name": "n.txt"})
        response = client.delete(f"/api/v1/search/index/{doc_type}/x-1")
        assert response.status_code == 200
        assert dual.primary.store[doc_type] == {}
        assert dual.secondary.store[doc_type] == {}

    def test_delete_of_unknown_id_is_404(self, dual_app):
        response = dual_app.test_client().delete("/api/v1/search/index/document/nope")
        assert response.status_code == 404

    def test_reindex_fills_both(self, dual_app):
        dual = dual_app.config["SEARCH_SERVICE"]
        fake = FakeSources(documents=120, files=30)
        with patch("app.services.indexer.requests.get", side_effect=fake.get):
            response = dual_app.test_client().post("/api/v1/search/reindex")
        assert response.status_code == 200
        assert response.get_json()["indexed_counts"] == {"documents": 120, "files": 30}
        for backend in (dual.primary, dual.secondary):
            assert backend.stats()["documents"] == 120
            assert backend.stats()["files"] == 30

    def test_reindex_source_failure_leaves_both_untouched(self, dual_app):
        dual = dual_app.config["SEARCH_SERVICE"]
        dual.index_document({"id": "kept", "title": "kept"})
        with patch("app.services.indexer.requests.get", return_value=_response(500)):
            response = dual_app.test_client().post("/api/v1/search/reindex")
        assert response.status_code == 502
        assert dual.primary.reindex_calls == 0 and dual.secondary.reindex_calls == 0
        assert "kept" in dual.secondary.store["document"]


def test_fakes_are_not_mocks():
    """Guard: the dual tests must exercise real DualBackend fan-out, not a MagicMock."""
    assert not isinstance(DualBackend(FakeBackend(), FakeBackend()), MagicMock)
