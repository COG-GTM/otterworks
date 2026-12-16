"""Search backends selected by ``SEARCH_BACKEND`` (meili | dual | pinecone)."""

from __future__ import annotations

from app.config import AppConfig
from app.services.backends.base import SearchBackend

VALID_BACKENDS = ("meili", "dual", "pinecone")


def build_backend(config: AppConfig) -> SearchBackend:
    """Build the backend for ``config.search.backend``."""
    from app.services.meilisearch_client import MeiliSearchService

    mode = config.search.backend
    if mode not in VALID_BACKENDS:
        raise ValueError(f"SEARCH_BACKEND must be one of {VALID_BACKENDS}, got {mode!r}")
    if mode == "meili":
        return MeiliSearchService(config.meilisearch)

    from app.services.backends.pinecone_backend import PineconeBackend

    pinecone = PineconeBackend(config.pinecone)
    if mode == "pinecone":
        return pinecone

    from app.services.backends.dual_backend import DualBackend
    from app.services.backends.shadow import make_shadow_hook

    hook = make_shadow_hook(pinecone) if config.search.shadow else None
    return DualBackend(MeiliSearchService(config.meilisearch), pinecone, shadow_hook=hook)


__all__ = ["VALID_BACKENDS", "SearchBackend", "build_backend"]
