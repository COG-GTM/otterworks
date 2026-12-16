"""Configuration for the Search Service."""

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class MeiliSearchConfig:
    """MeiliSearch connection configuration."""

    url: str = field(default_factory=lambda: os.getenv("MEILISEARCH_URL", "http://localhost:7700"))
    api_key: str = field(default_factory=lambda: os.getenv("MEILISEARCH_API_KEY", ""))
    documents_index: str = field(
        default_factory=lambda: os.getenv("MEILISEARCH_DOCUMENTS_INDEX", "documents")
    )
    files_index: str = field(
        default_factory=lambda: os.getenv("MEILISEARCH_FILES_INDEX", "files")
    )


@dataclass(frozen=True)
class SearchConfig:
    """Backend selection for the MeiliSearch -> Pinecone migration."""

    # meili | dual | pinecone. ``dual`` writes both and reads MeiliSearch.
    backend: str = field(
        default_factory=lambda: os.getenv("SEARCH_BACKEND", "meili").strip().lower() or "meili"
    )
    # With ``dual``: also query Pinecone and log overlap@10; responses are unchanged.
    shadow: bool = field(
        default_factory=lambda: os.getenv("SEARCH_SHADOW", "0").strip().lower() in ("1", "true")
    )


@dataclass(frozen=True)
class PineconeConfig:
    """Pinecone document-index configuration."""

    api_key: str = field(default_factory=lambda: os.getenv("PINECONE_API_KEY", ""), repr=False)
    index_name: str = field(default_factory=lambda: os.getenv("PINECONE_INDEX", "ow-search"))
    # One namespace per deployment tenant.
    namespace: str = field(default_factory=lambda: os.getenv("SEARCH_TENANT_ID", "local") or "local")
    cloud: str = field(default_factory=lambda: os.getenv("PINECONE_CLOUD", "aws"))
    region: str = field(default_factory=lambda: os.getenv("PINECONE_REGION", "us-east-1"))
    embed_model: str = field(
        default_factory=lambda: os.getenv("PINECONE_EMBED_MODEL", "llama-text-embed-v2")
    )


@dataclass(frozen=True)
class FileStoreConfig:
    """Where file-service keeps file bytes (read-only, for file-content indexing)."""

    bucket: str = field(default_factory=lambda: os.getenv("FILES_S3_BUCKET", "otterworks-files"))
    region: str = field(default_factory=lambda: os.getenv("AWS_REGION", "us-east-1"))
    endpoint_url: str = field(default_factory=lambda: os.getenv("AWS_ENDPOINT_URL", ""))
    max_bytes: int = field(
        default_factory=lambda: int(os.getenv("FILES_MAX_INDEX_BYTES", str(20 * 1024 * 1024)))
    )


@dataclass(frozen=True)
class SQSConfig:
    """SQS consumer configuration."""

    queue_url: str = field(default_factory=lambda: os.getenv("SQS_QUEUE_URL", ""))
    region: str = field(default_factory=lambda: os.getenv("AWS_REGION", "us-east-1"))
    endpoint_url: str = field(default_factory=lambda: os.getenv("AWS_ENDPOINT_URL", ""))
    max_messages: int = 10
    wait_time_seconds: int = 20
    visibility_timeout: int = 60
    enabled: bool = field(
        default_factory=lambda: os.getenv("SQS_ENABLED", "false").lower() == "true"
    )


@dataclass(frozen=True)
class AuthConfig:
    """Authentication configuration for the search service."""

    service_token: str = field(
        default_factory=lambda: os.getenv("SEARCH_SERVICE_TOKEN", "")
    )
    require_auth: bool = field(
        default_factory=lambda: os.getenv("REQUIRE_AUTH", "true").lower() == "true"
    )


@dataclass(frozen=True)
class AppConfig:
    """Top-level application configuration."""

    service_name: str = "search-service"
    host: str = field(default_factory=lambda: os.getenv("HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: int(os.getenv("PORT", "8087")))
    debug: bool = field(
        default_factory=lambda: os.getenv("FLASK_DEBUG", "false").lower() == "true"
    )
    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO"))
    meilisearch: MeiliSearchConfig = field(default_factory=MeiliSearchConfig)
    search: SearchConfig = field(default_factory=SearchConfig)
    pinecone: PineconeConfig = field(default_factory=PineconeConfig)
    sqs: SQSConfig = field(default_factory=SQSConfig)
    files: FileStoreConfig = field(default_factory=FileStoreConfig)
    auth: AuthConfig = field(default_factory=AuthConfig)
