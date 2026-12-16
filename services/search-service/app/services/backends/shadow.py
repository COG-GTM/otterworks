"""Shadow-read comparator for ``SEARCH_BACKEND=dual`` with ``SEARCH_SHADOW=1``.

After each primary read, the same query runs on the shadow backend on a
worker thread. The request never waits for it, never sees its errors and
its response is never changed. Each query logs one ``search_shadow_compare``
event and updates the ``search_service_shadow_*`` metrics on ``/metrics``.
"""

from __future__ import annotations

import contextlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import structlog
from flask import g, has_request_context
from prometheus_client import Counter, Histogram

from app.models.search_result import SearchResponse
from app.services.backends.base import SearchBackend

logger = structlog.get_logger()

SHADOW_K = 10
SHADOW_OPERATIONS = ("search", "advanced_search")

SHADOW_QUERIES = Counter(
    "search_service_shadow_queries_total",
    "Shadow comparisons by outcome (ok, error, dropped)",
    ["operation", "outcome"],
)
SHADOW_MISMATCHES = Counter(
    "search_service_shadow_mismatches_total",
    "Shadow comparisons whose top-10 ids differed from the primary's",
    ["operation"],
)
SHADOW_OVERLAP = Histogram(
    "search_service_shadow_overlap_at_10",
    "Share of the primary's top-10 ids that the shadow backend also returned",
    ["operation"],
    buckets=(0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0),
)
SHADOW_LATENCY = Histogram(
    "search_service_shadow_query_duration_seconds",
    "Query latency seen by the shadow comparator, per side (primary, shadow)",
    ["operation", "side"],
)


def overlap_at_k(primary_ids: list[str], shadow_ids: list[str], k: int = 10) -> float:
    """Share of the primary's top-k ids that the shadow's top-k also returned."""
    top = primary_ids[:k]
    if not top:
        return 1.0 if not shadow_ids[:k] else 0.0
    return len(set(top) & set(shadow_ids[:k])) / len(top)


def _request_elapsed_seconds() -> float | None:
    """Seconds since the current Flask request started, or None outside a request.

    The shadow hook is called right after the primary read, so this is the
    primary's latency plus the request's small pre-handler overhead.
    """
    if not has_request_context():
        return None
    start = g.get("start_time")
    return None if start is None else max(0.0, time.monotonic() - start)


def _ms(seconds: float | None) -> float | None:
    return None if seconds is None else round(seconds * 1000, 2)


def compare(
    shadow: SearchBackend,
    operation: str,
    kwargs: dict[str, Any],
    response: SearchResponse,
    primary_seconds: float | None = None,
) -> dict[str, Any]:
    """Run ``operation`` on ``shadow``, log and count the comparison. Never raises."""
    event: dict[str, Any] = {
        "operation": operation,
        "shadow_backend": getattr(shadow, "name", "unknown"),
        "query": kwargs.get("query"),
        "owner_id": kwargs.get("owner_id"),
        "doc_type": kwargs.get("doc_type"),
        "page": kwargs.get("page"),
        "page_size": kwargs.get("page_size"),
        "primary_latency_ms": _ms(primary_seconds),
    }
    try:
        primary_ids = [str(hit.id) for hit in response.results]
        event["primary_total"] = response.total
        if primary_seconds is not None:
            SHADOW_LATENCY.labels(operation=operation, side="primary").observe(primary_seconds)

        started = time.monotonic()
        try:
            shadow_response = getattr(shadow, operation)(**kwargs)
        except Exception as exc:  # noqa: BLE001 - any shadow failure is an outcome, not an error
            shadow_seconds = time.monotonic() - started
            event.update(
                outcome="error",
                error=type(exc).__name__,
                shadow_latency_ms=_ms(shadow_seconds),
            )
            SHADOW_LATENCY.labels(operation=operation, side="shadow").observe(shadow_seconds)
            SHADOW_QUERIES.labels(operation=operation, outcome="error").inc()
            logger.warning("search_shadow_compare", **event)
            return event
        shadow_seconds = time.monotonic() - started

        shadow_ids = [str(hit.id) for hit in shadow_response.results]
        top_primary, top_shadow = primary_ids[:SHADOW_K], shadow_ids[:SHADOW_K]
        overlap = overlap_at_k(primary_ids, shadow_ids, SHADOW_K)
        event.update(
            outcome="ok",
            overlap_at_10=round(overlap, 4),
            shadow_total=shadow_response.total,
            shadow_latency_ms=_ms(shadow_seconds),
            only_primary=[i for i in top_primary if i not in set(top_shadow)],
            only_shadow=[i for i in top_shadow if i not in set(top_primary)],
        )
        SHADOW_QUERIES.labels(operation=operation, outcome="ok").inc()
        SHADOW_OVERLAP.labels(operation=operation).observe(overlap)
        SHADOW_LATENCY.labels(operation=operation, side="shadow").observe(shadow_seconds)
        if event["only_primary"] or event["only_shadow"]:
            SHADOW_MISMATCHES.labels(operation=operation).inc()
        logger.info("search_shadow_compare", **event)
    except Exception as exc:  # noqa: BLE001 - the comparator must never raise
        event.update(outcome="error", error=type(exc).__name__)
        with contextlib.suppress(Exception):
            SHADOW_QUERIES.labels(operation=operation, outcome="error").inc()
            logger.warning("search_shadow_compare", **event)
    return event


class ShadowHook:
    """The ``DualBackend`` shadow hook: ``hook(operation, kwargs, primary_response)``.

    ``run_async=False`` compares inline (tests, scripts). Otherwise at most
    ``max_pending`` comparisons wait for the ``workers`` threads; beyond that
    a query is counted as ``dropped`` instead of queueing without bound.
    """

    def __init__(
        self,
        shadow: SearchBackend,
        run_async: bool = True,
        workers: int = 2,
        max_pending: int = 100,
    ) -> None:
        self.shadow = shadow
        self.run_async = run_async
        self.workers = workers
        self.max_pending = max_pending
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self._pending = 0
        self._executor: ThreadPoolExecutor | None = None

    def __call__(self, operation: str, kwargs: dict[str, Any], response: SearchResponse) -> None:
        try:
            if operation not in SHADOW_OPERATIONS:
                return
            primary_seconds = _request_elapsed_seconds()
            if not self.run_async:
                compare(self.shadow, operation, dict(kwargs), response, primary_seconds)
                return
            with self._lock:
                if self._pending >= self.max_pending:
                    dropped = True
                else:
                    dropped = False
                    self._pending += 1
                    if self._executor is None:
                        # Created on first use so each forked worker owns its threads.
                        self._executor = ThreadPoolExecutor(
                            max_workers=self.workers, thread_name_prefix="search-shadow"
                        )
                    executor = self._executor
            if dropped:
                SHADOW_QUERIES.labels(operation=operation, outcome="dropped").inc()
                logger.warning(
                    "search_shadow_compare",
                    operation=operation,
                    outcome="dropped",
                    query=kwargs.get("query"),
                    owner_id=kwargs.get("owner_id"),
                )
                return
            try:
                executor.submit(self._run, operation, dict(kwargs), response, primary_seconds)
            except Exception:
                self._done()
                raise
        except Exception:  # the hook must never raise into the request
            with contextlib.suppress(Exception):
                logger.exception("search_shadow_hook_failed", operation=operation)

    def _run(
        self,
        operation: str,
        kwargs: dict[str, Any],
        response: SearchResponse,
        primary_seconds: float | None,
    ) -> None:
        try:
            compare(self.shadow, operation, kwargs, response, primary_seconds)
        finally:
            self._done()

    def _done(self) -> None:
        with self._idle:
            self._pending -= 1
            self._idle.notify_all()

    def wait(self, timeout: float = 5.0) -> bool:
        """Block until queued comparisons finish. Returns False on timeout."""
        with self._idle:
            return self._idle.wait_for(lambda: self._pending == 0, timeout=timeout)

    def close(self) -> None:
        with self._lock:
            executor, self._executor = self._executor, None
        if executor is not None:
            executor.shutdown(wait=False)


def make_shadow_hook(shadow: SearchBackend, run_async: bool = True) -> ShadowHook:
    """Return a DualBackend ``shadow_hook`` that queries ``shadow`` and logs overlap@10."""
    return ShadowHook(shadow, run_async=run_async)
