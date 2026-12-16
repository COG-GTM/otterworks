"""Read stored file bytes from file-service's S3 bucket and extract their text."""

from __future__ import annotations

from typing import Any

import structlog

from app.config import FileStoreConfig
from app.services.file_text import extract_text
from app.services.record_mapper import is_text_extractable

logger = structlog.get_logger()


def object_key(owner_id: str, file_id: str) -> str:
    """file-service stores every object at ``files/{owner_id}/{file_id}``."""
    return f"files/{owner_id}/{file_id}"


def _is_missing(exc: Exception) -> bool:
    code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
    return code in ("NoSuchKey", "404", "NotFound")


class FileTextSource:
    """Fetches a file's text for indexing.

    By default a miss or read error returns ``""``. With ``strict=True`` a read error
    raises (a missing object still returns ``""``) so a batch job can retry it.
    """

    def __init__(self, config: FileStoreConfig, client: Any | None = None) -> None:
        self.config = config
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3

            kwargs: dict[str, Any] = {"region_name": self.config.region}
            if self.config.endpoint_url:
                kwargs["endpoint_url"] = self.config.endpoint_url
            self._client = boto3.client("s3", **kwargs)
        return self._client

    def fetch_text(
        self,
        owner_id: str,
        file_id: str,
        mime_type: str | None,
        strict: bool = False,
    ) -> str:
        if not owner_id or not file_id or not is_text_extractable(mime_type):
            return ""
        key = object_key(owner_id, file_id)
        try:
            obj = self.client.get_object(Bucket=self.config.bucket, Key=key)
            size = int(obj.get("ContentLength") or 0)
            if size > self.config.max_bytes:
                logger.info("file_text_skipped_too_large", key=key, size=size)
                return ""
            return extract_text(obj["Body"].read(), mime_type)
        except Exception as exc:
            logger.warning("file_text_fetch_failed", key=key, exc_info=True)
            if strict and not _is_missing(exc):
                raise
            return ""
