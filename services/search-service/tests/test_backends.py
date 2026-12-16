"""Tests for backend selection and the dual-write backend."""

from unittest.mock import MagicMock, patch

import pytest

from app.config import AppConfig, PineconeConfig, SearchConfig
from app.models.search_result import SearchResponse
from app.services.backends import build_backend
from app.services.backends.base import SearchBackend
from app.services.backends.dual_backend import DualBackend
from app.services.backends.pinecone_backend import PineconeBackend
from app.services.backends.shadow import overlap_at_k
from app.services.meilisearch_client import MeiliSearchService


def _config(backend: str, shadow: bool = False) -> AppConfig:
    return AppConfig(search=SearchConfig(backend=backend, shadow=shadow))


class TestFlags:
    def test_defaults(self, monkeypatch):
        monkeypatch.delenv("SEARCH_BACKEND", raising=False)
        monkeypatch.delenv("SEARCH_SHADOW", raising=False)
        monkeypatch.delenv("SEARCH_TENANT_ID", raising=False)
        assert SearchConfig().backend == "meili"
        assert SearchConfig().shadow is False
        assert PineconeConfig().namespace == "local"

    def test_env(self, monkeypatch):
        monkeypatch.setenv("SEARCH_BACKEND", " Dual ")
        monkeypatch.setenv("SEARCH_SHADOW", "1")
        monkeypatch.setenv("SEARCH_TENANT_ID", "acme")
        assert SearchConfig().backend == "dual"
        assert SearchConfig().shadow is True
        assert PineconeConfig().namespace == "acme"

    def test_api_key_not_in_repr(self):
        assert "s3cret" not in repr(PineconeConfig(api_key="s3cret"))


class TestBuildBackend:
    @pytest.fixture(autouse=True)
    def _no_meili(self):
        with patch("app.services.meilisearch_client.meilisearch.Client"):
            yield

    def test_meili(self):
        backend = build_backend(_config("meili"))
        assert isinstance(backend, MeiliSearchService)
        assert isinstance(backend, SearchBackend)
        assert backend.name == "meili"

    def test_pinecone(self):
        assert isinstance(build_backend(_config("pinecone")), PineconeBackend)

    def test_dual(self):
        backend = build_backend(_config("dual"))
        assert isinstance(backend, DualBackend)
        assert isinstance(backend.primary, MeiliSearchService)
        assert isinstance(backend.secondary, PineconeBackend)
        assert backend.shadow_hook is None

    def test_dual_with_shadow(self):
        assert build_backend(_config("dual", shadow=True)).shadow_hook is not None

    def test_invalid(self):
        with pytest.raises(ValueError, match="SEARCH_BACKEND"):
            build_backend(_config("elastic"))


class TestDualBackend:
    @pytest.fixture()
    def pair(self):
        primary = MagicMock(spec=SearchBackend)
        secondary = MagicMock(spec=SearchBackend)
        secondary.name = "pinecone"
        return primary, secondary

    def test_writes_go_to_both(self, pair):
        primary, secondary = pair
        dual = DualBackend(primary, secondary)
        dual.index_document({"id": "d1"})
        dual.index_file({"id": "f1"})
        dual.delete("document", "d1")
        dual.reindex(documents=[], files=[])
        for backend in pair:
            backend.index_document.assert_called_once_with({"id": "d1"})
            backend.index_file.assert_called_once_with({"id": "f1"})
            backend.delete.assert_called_once_with("document", "d1")
            backend.reindex.assert_called_once_with(documents=[], files=[])

    def test_reads_only_primary(self, pair):
        primary, secondary = pair
        primary.search.return_value = SearchResponse(results=[], total=0, page=1, page_size=20, query="q")
        dual = DualBackend(primary, secondary)
        assert dual.search("q", owner_id="u1") is primary.search.return_value
        dual.suggest("pre", owner_id="u1")
        dual.advanced_search(query="q", owner_id="u1")
        secondary.search.assert_not_called()
        secondary.suggest.assert_not_called()
        secondary.advanced_search.assert_not_called()

    def test_secondary_failure_does_not_fail_write(self, pair):
        primary, secondary = pair
        secondary.index_document.side_effect = RuntimeError("pinecone down")
        secondary.delete.side_effect = RuntimeError("pinecone down")
        primary.delete.return_value = True
        dual = DualBackend(primary, secondary)
        dual.index_document({"id": "d1"})
        assert dual.delete("document", "d1") is True

    def test_primary_failure_propagates_and_skips_secondary(self, pair):
        primary, secondary = pair
        primary.index_document.side_effect = RuntimeError("meili down")
        with pytest.raises(RuntimeError):
            DualBackend(primary, secondary).index_document({"id": "d1"})
        secondary.index_document.assert_not_called()

    def test_shadow_hook_called_and_isolated(self, pair):
        primary, secondary = pair
        response = SearchResponse(results=[], total=0, page=1, page_size=20, query="q")
        primary.search.return_value = response
        hook = MagicMock(side_effect=RuntimeError("boom"))
        dual = DualBackend(primary, secondary, shadow_hook=hook)
        assert dual.search("q", owner_id="u1", page=2, page_size=5) is response
        operation, kwargs, seen = hook.call_args.args
        assert operation == "search"
        assert kwargs == {
            "query": "q", "doc_type": None, "owner_id": "u1", "page": 2, "page_size": 5,
        }
        assert seen is response

    def test_ping_follows_primary(self, pair):
        primary, secondary = pair
        primary.ping.return_value = True
        secondary.ping.return_value = False
        assert DualBackend(primary, secondary).ping() is True

    def test_stats_exposes_primary_counts(self, pair):
        primary, secondary = pair
        dual = DualBackend(primary, secondary)
        primary.stats.return_value = {"backend": "meili", "documents": 3, "files": 2}
        secondary.stats.return_value = {"backend": "pinecone", "documents": 3, "files": 1}
        stats = dual.stats()
        assert (stats["documents"], stats["files"]) == (3, 2)
        assert stats["secondary"]["files"] == 1


class TestMeiliAdapter:
    def test_stats(self, meilisearch_service, mock_meilisearch_client):
        service = meilisearch_service
        index = mock_meilisearch_client.index.return_value
        index.get_stats.return_value = {"numberOfDocuments": 7}
        assert service.stats() == {"backend": "meili", "documents": 7, "files": 7}

    def test_suggest_scopes_to_owner(self, meilisearch_service, mock_meilisearch_client):
        service = meilisearch_service
        index = mock_meilisearch_client.index.return_value
        index.search.return_value = {"hits": []}
        service.suggest("re", owner_id="user-1")
        assert index.search.call_args.args[1]["filter"] == 'owner_id = "user-1"'


@pytest.mark.parametrize(
    ("primary", "shadow", "expected"),
    [
        (["a", "b"], ["b", "a"], 1.0),
        (["a", "b", "c", "d"], ["a", "x"], 0.25),
        ([], [], 1.0),
        ([], ["a"], 0.0),
        (["a"], [], 0.0),
    ],
)
def test_overlap_at_k(primary, shadow, expected):
    assert overlap_at_k(primary, shadow) == expected


def test_meili_parent_ids_pages_and_filters(meilisearch_service, mock_meilisearch_client):
    index = mock_meilisearch_client.index.return_value
    index.get_documents.side_effect = [
        {"results": [{"id": str(i)} for i in range(1000)]},
        {"results": [{"id": "last"}]},
    ]
    ids = meilisearch_service.parent_ids("file", owner_id="user-1")
    assert len(ids) == 1001
    assert "last" in ids
    first_call = index.get_documents.call_args_list[0].args[0]
    assert first_call["filter"] == 'owner_id = "user-1"'
    mock_meilisearch_client.index.assert_any_call("test-otterworks-files")
