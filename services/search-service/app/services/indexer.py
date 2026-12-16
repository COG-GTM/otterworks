"""Document and file indexing logic."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

import requests
import structlog

from app.services.backends.base import SearchBackend

if TYPE_CHECKING:
    from app.services.file_source import FileTextSource

logger = structlog.get_logger()

DOCUMENT_SERVICE_URL = os.getenv("DOCUMENT_SERVICE_URL", "http://document-service:8083")
FILE_SERVICE_URL = os.getenv("FILE_SERVICE_URL", "http://file-service:8082")
FETCH_TIMEOUT = 30
# Both source list APIs cap a page at 100 rows.
SOURCE_PAGE_SIZE = 100
FILE_TEXT_WORKERS = 8


class SourceFetchError(RuntimeError):
    """A source-of-truth service could not be read completely."""


class Indexer:
    """Routes every write to the backend selected by ``SEARCH_BACKEND``.

    ``file_text`` supplies the stored object's text, so each file payload
    reaches the backend with ``content_text``.
    """

    def __init__(
        self,
        search_service: SearchBackend,
        file_text: FileTextSource | None = None,
        confirm_source: bool = False,
    ) -> None:
        self.search = search_service
        self.file_text = file_text
        # Queue events are unordered and consumed by several workers, so an
        # update can be applied after the delete that followed it. When set,
        # an indexed event is undone if its source no longer exists.
        self.confirm_source = confirm_source

    @staticmethod
    def _document_listed(owner_id: str, doc_id: str, title: str | None) -> bool | None:
        """Whether document-service lists the document for its owner; None if unknown.

        Reading one document needs the owner's token, so the internal list
        endpoint (the one ``/reindex`` reads) is used instead.
        """
        page = 1
        while True:
            params: dict[str, Any] = {"owner_id": owner_id, "page": page, "size": SOURCE_PAGE_SIZE}
            if title:
                params["title"] = title
            try:
                resp = requests.get(
                    f"{DOCUMENT_SERVICE_URL}/api/v1/documents/",
                    params=params,
                    timeout=FETCH_TIMEOUT,
                )
                body = resp.json() if resp.status_code == 200 else None
            except (requests.RequestException, ValueError):
                return None
            if not isinstance(body, dict):
                return None
            items = next(
                (body[key] for key in ("documents", "items", "data") if key in body), None
            )
            if not isinstance(items, list):
                return None
            if any(str(item.get("id")) == doc_id for item in items):
                return True
            if len(items) < SOURCE_PAGE_SIZE:
                return False
            page += 1

    @classmethod
    def _source_gone(cls, doc_type: str, data: dict[str, Any]) -> bool:
        """True only when the source service says the item is deleted or trashed."""
        doc_id = str(data["id"])
        if doc_type == "document":
            owner_id = str(data.get("owner_id") or "")
            if not owner_id:
                return False
            # The title filter keeps the common case to one request; a miss is
            # confirmed against the owner's full list, since the title may be stale.
            if cls._document_listed(owner_id, doc_id, data.get("title")):
                return False
            return cls._document_listed(owner_id, doc_id, None) is False
        try:
            # Internal service-to-service call; plain HTTP like every other call in this module.
            # nosemgrep: python.lang.security.audit.insecure-transport.requests.request-with-http.request-with-http
            resp = requests.get(f"{FILE_SERVICE_URL}/api/v1/files/{doc_id}", timeout=FETCH_TIMEOUT)
        except requests.RequestException:
            logger.warning("indexer_source_check_failed", doc_id=doc_id, doc_type=doc_type)
            return False
        if resp.status_code == 404:
            return True
        if resp.status_code != 200:
            return False
        try:
            item = resp.json()
        except ValueError:
            return False
        return isinstance(item, dict) and bool(item.get("is_trashed") or item.get("isTrashed"))

    def _index_event(self, doc_type: str, data: dict[str, Any]) -> dict[str, Any]:
        result = self.index_file(data) if doc_type == "file" else self.index_document(data)
        if self.confirm_source and self._source_gone(doc_type, data):
            logger.info("indexer_stale_event_undone", doc_id=data["id"], doc_type=doc_type)
            self.search.delete(doc_type, str(data["id"]))
            return {"status": "skipped", "id": data["id"], "type": doc_type}
        return result

    def _content_text(self, payload: dict[str, Any]) -> str:
        """Text of the stored object: the caller's ``content_text`` or the S3 body."""
        supplied = payload.get("content_text")
        if isinstance(supplied, str) and supplied:
            return supplied
        if self.file_text is None:
            return ""
        return self.file_text.fetch_text(
            str(payload.get("owner_id") or ""),
            str(payload.get("id") or ""),
            payload.get("mime_type"),
        )

    def index_document(self, payload: dict[str, Any]) -> dict[str, str]:
        """Validate and index a document.

        Expected payload fields:
            id, title, content, owner_id, tags, created_at, updated_at
        """
        if not payload.get("id"):
            raise ValueError("Document 'id' is required")
        if not payload.get("title"):
            raise ValueError("Document 'title' is required")

        document = {
            "id": payload["id"],
            "title": payload["title"],
            "content": payload.get("content", ""),
            "owner_id": payload.get("owner_id", ""),
            "tags": payload.get("tags", []),
            "created_at": payload.get("created_at"),
            "updated_at": payload.get("updated_at"),
        }

        self.search.index_document(document)
        logger.info("indexer_document_indexed", document_id=document["id"])
        return {"status": "indexed", "id": document["id"], "type": "document"}

    def index_file(self, payload: dict[str, Any]) -> dict[str, str]:
        """Validate and index a file.

        Expected payload fields:
            id, name, mime_type, owner_id, folder_id, tags, size, created_at
        """
        if not payload.get("id"):
            raise ValueError("File 'id' is required")
        if not payload.get("name"):
            raise ValueError("File 'name' is required")

        file_data = {
            "id": payload["id"],
            "name": payload["name"],
            "mime_type": payload.get("mime_type", ""),
            "owner_id": payload.get("owner_id", ""),
            "folder_id": payload.get("folder_id", ""),
            "tags": payload.get("tags", []),
            "size": payload.get("size", 0),
            "created_at": payload.get("created_at"),
            "updated_at": payload.get("updated_at"),
        }
        file_data["content_text"] = self._content_text(payload)

        self.search.index_file(file_data)
        logger.info(
            "indexer_file_indexed",
            file_id=file_data["id"],
            content_chars=len(file_data["content_text"]),
        )
        return {"status": "indexed", "id": file_data["id"], "type": "file"}

    def remove(self, doc_type: str, doc_id: str) -> dict[str, Any]:
        """Remove a document or file from the index."""
        if doc_type not in ("document", "file"):
            raise ValueError(f"Invalid type '{doc_type}'. Must be 'document' or 'file'.")

        deleted = self.search.delete(doc_type, doc_id)
        status = "deleted" if deleted else "not_found"
        logger.info("indexer_document_removed", doc_id=doc_id, doc_type=doc_type, status=status)
        return {"status": status, "id": doc_id, "type": doc_type}

    def move_file(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Apply a ``file_moved`` event, which carries only id, owner and folder.

        The rest of the file's metadata is read from file-service and the file
        is re-indexed with the new ``folder_id``.
        """
        file_id = payload.get("id")
        if not file_id:
            raise ValueError("File 'id' is required")

        try:
            # Internal service-to-service call; plain HTTP like every other call in this module.
            resp = requests.get(
                # nosemgrep: python.lang.security.audit.insecure-transport.requests.request-with-http.request-with-http
                f"{FILE_SERVICE_URL}/api/v1/files/{file_id}", timeout=FETCH_TIMEOUT
            )
        except requests.RequestException as exc:
            raise SourceFetchError(f"file-service unreachable for file {file_id}") from exc
        if resp.status_code == 404:
            logger.info("indexer_file_move_skipped", file_id=file_id, reason="not_found")
            return {"status": "skipped", "id": file_id, "type": "file"}
        if resp.status_code != 200:
            raise SourceFetchError(
                f"file-service returned {resp.status_code} for file {file_id}"
            )

        try:
            item = resp.json()
        except ValueError as exc:
            raise SourceFetchError(
                f"file-service returned invalid JSON for file {file_id}"
            ) from exc
        if not isinstance(item, dict):
            raise SourceFetchError(f"file-service returned no metadata for file {file_id}")
        if item.get("is_trashed"):
            logger.info("indexer_file_move_skipped", file_id=file_id, reason="trashed")
            return {"status": "skipped", "id": file_id, "type": "file"}

        file_data = self._file_from_source(item)
        # file-service commits a move before publishing it and the queue is
        # unordered, so its folder wins over the event's; the event's is used
        # only when the response carries none.
        if "folder_id" not in item and "folderId" not in item and "folder_id" in payload:
            file_data["folder_id"] = payload["folder_id"]
        result = self.index_file(file_data)
        logger.info("indexer_file_moved", file_id=file_id, folder_id=file_data["folder_id"])
        return result

    def reindex(self) -> dict[str, Any]:
        """Rebuild the search backend from the source-of-truth services.

        Raises ``SourceFetchError`` without touching the backend when either
        source cannot be read completely, so a failed crawl never empties
        search or reports success.
        """
        documents = self._fetch_all_documents()
        files = self._fetch_all_files()
        self._attach_content_text(files)
        result = self.search.reindex(documents=documents, files=files)
        logger.info(
            "indexer_reindex_complete",
            documents=len(documents),
            files=len(files),
            files_with_text=sum(1 for f in files if f.get("content_text")),
        )
        return result

    def _attach_content_text(self, files: list[dict[str, Any]]) -> None:
        if not files:
            return
        with ThreadPoolExecutor(max_workers=FILE_TEXT_WORKERS) as pool:
            for file_data, text in zip(files, pool.map(self._content_text, files), strict=True):
                file_data["content_text"] = text

    @staticmethod
    def _fetch_pages(
        source: str, url: str, size_param: str, item_keys: tuple[str, ...]
    ) -> list[dict[str, Any]]:
        """Collect every row of a paginated source list, or raise SourceFetchError."""
        rows: dict[str, dict[str, Any]] = {}
        total: int | None = None
        page = 1
        while True:
            try:
                resp = requests.get(
                    url,
                    params={"page": page, size_param: SOURCE_PAGE_SIZE},
                    timeout=FETCH_TIMEOUT,
                )
            except requests.RequestException as exc:
                logger.exception("reindex_source_fetch_error", source=source, page=page)
                raise SourceFetchError(f"{source} unreachable on page {page}") from exc
            if resp.status_code != 200:
                logger.warning(
                    "reindex_source_fetch_failed",
                    source=source, page=page, status=resp.status_code,
                )
                raise SourceFetchError(
                    f"{source} returned {resp.status_code} on page {page}"
                )
            try:
                data = resp.json()
            except ValueError as exc:
                raise SourceFetchError(f"{source} returned invalid JSON on page {page}") from exc
            items: list[dict[str, Any]] = []
            for key in item_keys:
                if data.get(key):
                    items = data[key]
                    break
            if isinstance(data.get("total"), int):
                total = data["total"]
            if not items:
                break
            for item in items:
                rows[str(item.get("id", ""))] = item
            page += 1

        if total is not None and len(rows) < total:
            raise SourceFetchError(
                f"{source} returned {len(rows)} of {total} rows"
            )
        return list(rows.values())

    @staticmethod
    def _file_from_source(item: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": item.get("id", ""),
            "name": item.get("name", ""),
            "mime_type": item.get("mime_type", item.get("mimeType", "")),
            "owner_id": item.get("owner_id", item.get("ownerId", "")),
            "folder_id": item.get("folder_id", item.get("folderId", "")),
            "tags": item.get("tags", []),
            "size": item.get("size", item.get("size_bytes", item.get("sizeBytes", 0))),
            "created_at": item.get("created_at", item.get("createdAt")),
            "updated_at": item.get("updated_at", item.get("updatedAt")),
        }

    @classmethod
    def _fetch_all_documents(cls) -> list[dict[str, Any]]:
        """Paginate through the document-service to collect all documents."""
        items = cls._fetch_pages(
            "document-service",
            f"{DOCUMENT_SERVICE_URL}/api/v1/documents/",
            "size",
            ("documents", "items", "data"),
        )
        return [
            {
                "id": item.get("id", ""),
                "title": item.get("title", ""),
                "content": item.get("content", ""),
                "owner_id": item.get("owner_id", ""),
                "tags": item.get("tags", []),
                "created_at": item.get("created_at"),
                "updated_at": item.get("updated_at"),
                "type": "document",
            }
            for item in items
        ]

    @classmethod
    def _fetch_all_files(cls) -> list[dict[str, Any]]:
        """Paginate through the file-service to collect all file metadata."""
        items = cls._fetch_pages(
            "file-service",
            f"{FILE_SERVICE_URL}/api/v1/files",
            "page_size",
            ("files", "items", "data"),
        )
        return [{**cls._file_from_source(item), "type": "file"} for item in items]

    def process_event(self, event: dict[str, Any]) -> dict[str, Any] | None:
        """Process an SQS event message.

        Expected event format:
            {"action": "index_document"|"index_file"|"move_file"|"delete", "data": {...}}
        """
        action = event.get("action", "")
        data = event.get("data", {})

        if action == "index_document":
            return self._index_event("document", data)
        elif action == "index_file":
            return self._index_event("file", data)
        elif action == "move_file":
            return self.move_file(data)
        elif action == "delete":
            doc_type = data.get("type", "document")
            doc_id = data.get("id", "")
            return self.remove(doc_type, doc_id)
        else:
            logger.warning("indexer_unknown_action", action=action)
            return None
