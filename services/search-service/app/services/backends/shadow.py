"""Shadow-read comparator (stub; implemented in the validation slice)."""

from __future__ import annotations

from typing import Any

from app.models.search_result import SearchResponse
from app.services.backends.base import SearchBackend


def overlap_at_k(primary_ids: list[str], shadow_ids: list[str], k: int = 10) -> float:
    """Share of the primary's top-k ids that the shadow's top-k also returned."""
    top = primary_ids[:k]
    if not top:
        return 1.0 if not shadow_ids[:k] else 0.0
    return len(set(top) & set(shadow_ids[:k])) / len(top)


def make_shadow_hook(shadow: SearchBackend):  # type: ignore[no-untyped-def]
    """Return a DualBackend ``shadow_hook`` that queries ``shadow`` and logs overlap@10."""

    def _hook(operation: str, kwargs: dict[str, Any], response: SearchResponse) -> None:
        raise NotImplementedError("shadow comparator is not implemented yet")

    return _hook
