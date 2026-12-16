"""Tests for the shadow-read comparator."""

from __future__ import annotations

import threading
from unittest.mock import MagicMock, patch

import pytest
from prometheus_client import REGISTRY

from app.config import AppConfig, AuthConfig, SearchConfig, SQSConfig
from app.main import create_app
from app.models.search_result import SearchHit, SearchResponse
from app.services.backends import shadow as shadow_module
from app.services.backends.base import SearchBackend
from app.services.backends.dual_backend import DualBackend
from app.services.backends.shadow import ShadowHook, make_shadow_hook, overlap_at_k

from .conftest import PINECONE_BACKEND_MODULE, FakePineconeBackend

KWARGS = {"query": "budget", "doc_type": None, "owner_id": "u1", "page": 1, "page_size": 10}


def _response(ids: list[str], total: int | None = None) -> SearchResponse:
    hits = [SearchHit(id=i, title=i, content_snippet="", type="document", owner_id="u1") for i in ids]
    return SearchResponse(
        results=hits, total=len(ids) if total is None else total, page=1, page_size=10, query="budget"
    )


def _backend(name: str, response: SearchResponse | Exception) -> MagicMock:
    backend = MagicMock(spec=SearchBackend)
    backend.name = name
    for operation in ("search", "advanced_search"):
        if isinstance(response, Exception):
            getattr(backend, operation).side_effect = response
        else:
            getattr(backend, operation).return_value = response
    return backend


def _sample(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


class _RecordingLogger:
    def __init__(self) -> None:
        self.events: list[dict] = []

    def _log(self, event: str, **fields: object) -> None:
        self.events.append({"event": event, **fields})

    info = warning = exception = _log


@pytest.fixture()
def events(monkeypatch):
    """Events the comparator logs, whatever structlog configuration is active."""
    recorder = _RecordingLogger()
    monkeypatch.setattr(shadow_module, "logger", recorder)
    return recorder.events


def _compare_events(captured: list[dict]) -> list[dict]:
    return [event for event in captured if event["event"] == "search_shadow_compare"]


class TestOverlap:
    def test_partial(self):
        assert overlap_at_k(["a", "b", "c", "d"], ["b", "a", "x"]) == 0.5

    def test_only_top_k_counts(self):
        primary = [str(i) for i in range(20)]
        assert overlap_at_k(primary, primary[10:] + primary[:10]) == 0.0

    def test_both_empty_is_full_overlap(self):
        assert overlap_at_k([], []) == 1.0

    def test_primary_empty_shadow_not(self):
        assert overlap_at_k([], ["a"]) == 0.0


class TestCompareEvent:
    def test_logs_one_event_with_the_comparison(self, events):
        shadow = _backend("pinecone", _response(["b", "c", "d"], total=7))
        hook = make_shadow_hook(shadow, run_async=False)

        hook("search", dict(KWARGS), _response(["a", "b", "c"], total=3))

        shadow.search.assert_called_once_with(**KWARGS)
        (event,) = _compare_events(events)
        assert event["outcome"] == "ok"
        assert event["operation"] == "search"
        assert event["shadow_backend"] == "pinecone"
        assert event["query"] == "budget"
        assert event["owner_id"] == "u1"
        assert event["overlap_at_10"] == pytest.approx(0.6667)
        assert event["primary_total"] == 3
        assert event["shadow_total"] == 7
        assert event["only_primary"] == ["a"]
        assert event["only_shadow"] == ["d"]
        assert event["shadow_latency_ms"] >= 0
        assert "primary_latency_ms" in event

    def test_identical_results(self, events):
        hook = make_shadow_hook(_backend("pinecone", _response(["a", "b"])), run_async=False)
        hook("search", dict(KWARGS), _response(["a", "b"]))
        (event,) = _compare_events(events)
        assert event["overlap_at_10"] == 1.0
        assert event["only_primary"] == [] and event["only_shadow"] == []

    def test_advanced_search_uses_the_same_kwargs(self, events):
        kwargs = {**KWARGS, "tags": ["finance"], "date_from": "2024-01-01", "date_to": None}
        shadow = _backend("pinecone", _response(["a"]))
        make_shadow_hook(shadow, run_async=False)("advanced_search", dict(kwargs), _response(["a"]))
        shadow.advanced_search.assert_called_once_with(**kwargs)
        assert _compare_events(events)[0]["operation"] == "advanced_search"

    def test_other_operations_are_ignored(self, events):
        shadow = _backend("pinecone", _response([]))
        make_shadow_hook(shadow, run_async=False)("suggest", {"prefix": "bu"}, _response([]))
        assert shadow.method_calls == []
        assert _compare_events(events) == []


class TestFailureIsolation:
    def test_shadow_error_is_logged_not_raised(self, events):
        hook = make_shadow_hook(_backend("pinecone", RuntimeError("pinecone down")), run_async=False)
        before = _sample("search_service_shadow_queries_total", operation="search", outcome="error")

        hook("search", dict(KWARGS), _response(["a"]))

        (event,) = _compare_events(events)
        assert event["outcome"] == "error"
        assert event["error"] == "RuntimeError"
        assert event["primary_total"] == 1
        after = _sample("search_service_shadow_queries_total", operation="search", outcome="error")
        assert after == before + 1

    def test_malformed_shadow_response_does_not_raise(self, events):
        hook = make_shadow_hook(_backend("pinecone", "not a response"), run_async=False)  # type: ignore[arg-type]
        hook("search", dict(KWARGS), _response(["a"]))
        assert _compare_events(events)[0]["outcome"] == "error"

    def test_dual_response_is_the_primary_response(self, events):
        primary_response = _response(["a", "b"])
        primary = _backend("meili", primary_response)
        for shadow_result in (_response(["x"]), RuntimeError("boom")):
            shadow = _backend("pinecone", shadow_result)
            dual = DualBackend(primary, shadow, shadow_hook=make_shadow_hook(shadow, run_async=False))
            result = dual.search("budget", owner_id="u1", page_size=10)
            assert result is primary_response
            assert [hit.id for hit in result.results] == ["a", "b"]
        assert [event["outcome"] for event in _compare_events(events)] == ["ok", "error"]


class TestAsync:
    def test_request_does_not_wait_for_the_shadow(self, events):
        release = threading.Event()
        shadow = _backend("pinecone", _response(["a"]))
        shadow.search.side_effect = lambda **_: release.wait(5) and _response(["a"])
        hook = make_shadow_hook(shadow)
        try:
            hook("search", dict(KWARGS), _response(["a"]))
            assert _compare_events(events) == []
            release.set()
            assert hook.wait(5)
            assert _compare_events(events)[0]["outcome"] == "ok"
        finally:
            release.set()
            hook.close()

    def test_backlog_is_bounded(self, events):
        release = threading.Event()
        shadow = _backend("pinecone", _response(["a"]))
        shadow.search.side_effect = lambda **_: release.wait(5) and _response(["a"])
        hook = ShadowHook(shadow, workers=1, max_pending=2)
        try:
            for _ in range(5):
                hook("search", dict(KWARGS), _response(["a"]))
            release.set()
            assert hook.wait(5)
            outcomes = [event["outcome"] for event in _compare_events(events)]
            assert outcomes.count("dropped") == 3
            assert outcomes.count("ok") == 2
        finally:
            release.set()
            hook.close()


class TestMetrics:
    def test_counters_and_histograms(self):
        def snapshot() -> dict[str, float]:
            return {
                "ok": _sample("search_service_shadow_queries_total", operation="search", outcome="ok"),
                "mismatch": _sample("search_service_shadow_mismatches_total", operation="search"),
                "overlap": _sample("search_service_shadow_overlap_at_10_count", operation="search"),
                "latency": _sample(
                    "search_service_shadow_query_duration_seconds_count", operation="search", side="shadow"
                ),
            }

        before = snapshot()
        hook = make_shadow_hook(_backend("pinecone", _response(["a", "x"])), run_async=False)
        hook("search", dict(KWARGS), _response(["a", "b"]))
        after = snapshot()
        assert {key: after[key] - before[key] for key in after} == {
            "ok": 1, "mismatch": 1, "overlap": 1, "latency": 1,
        }

    def test_failed_shadow_query_still_counts_its_latency(self):
        name = "search_service_shadow_query_duration_seconds_count"
        before = _sample(name, operation="search", side="shadow")
        shadow = _backend("pinecone", _response([]))
        shadow.search.side_effect = TimeoutError("slow")
        make_shadow_hook(shadow, run_async=False)("search", dict(KWARGS), _response(["a"]))
        assert _sample(name, operation="search", side="shadow") - before == 1


class TestShadowThroughTheApi:
    """SEARCH_BACKEND=dual with SEARCH_SHADOW=1, whatever mode the suite runs in."""

    @pytest.fixture()
    def shadow_client(self, mock_meilisearch_client):
        config = AppConfig(
            search=SearchConfig(backend="dual", shadow=True),
            sqs=SQSConfig(enabled=False),
            auth=AuthConfig(service_token="", require_auth=False),
        )
        with (
            patch("app.services.meilisearch_client.meilisearch.Client") as mock_cls,
            patch(f"{PINECONE_BACKEND_MODULE}.PineconeBackend", FakePineconeBackend),
        ):
            mock_cls.return_value = mock_meilisearch_client
            app = create_app(config)
            hook = app.config["SEARCH_SERVICE"].shadow_hook
            yield app.test_client(), hook
            hook.close()

    def test_search_is_compared_and_exposed_on_metrics(self, shadow_client, mock_meilisearch_client, events):
        client, hook = shadow_client
        mock_meilisearch_client.index.return_value.search.return_value = {
            "estimatedTotalHits": 1,
            "hits": [{"id": "doc-1", "title": "Test Document", "content": "x", "owner_id": "user-1"}],
        }

        response = client.get("/api/v1/search/?q=test&type=document", headers={"X-User-ID": "user-1"})

        assert response.status_code == 200
        assert [hit["id"] for hit in response.get_json()["results"]] == ["doc-1"]
        assert hook.wait(5)
        (event,) = _compare_events(events)
        assert event["outcome"] == "ok"
        assert event["owner_id"] == "user-1"
        assert event["overlap_at_10"] == 1.0
        assert event["primary_latency_ms"] is not None
        metrics = client.get("/metrics").get_data(as_text=True)
        assert 'search_service_shadow_queries_total{operation="search",outcome="ok"}' in metrics
        assert "search_service_shadow_overlap_at_10_bucket" in metrics
        assert "search_service_shadow_query_duration_seconds_bucket" in metrics

    def test_shadow_failure_leaves_the_response_alone(self, shadow_client, events):
        client, hook = shadow_client
        hook.shadow.search = MagicMock(side_effect=RuntimeError("pinecone down"))

        response = client.get("/api/v1/search/?q=test")

        assert response.status_code == 200
        assert hook.wait(5)
        assert _compare_events(events)[0]["outcome"] == "error"
