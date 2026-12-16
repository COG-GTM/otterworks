"""Map indexer payloads (documents, files) to Pinecone records.

One parent (a document or a file) becomes one or more records with id
``<parent_id>#<chunk_index>``. Chunk 0 always exists and carries the title, so
a parent with no body is still findable by name.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

CHUNK_TOKENS = 300
CHUNK_OVERLAP = 50
# Upper bound on chunks per parent; lets a delete address every id without a listing call.
MAX_CHUNKS = 200

KIND_DOCUMENT = "document"
KIND_FILE = "file"

TEXT_EXTRACTABLE_MIME_TYPES = frozenset({
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/json",
})

_TOKEN_RE = re.compile(r"\S+")


def record_id(parent_id: str, chunk_index: int) -> str:
    return f"{parent_id}#{chunk_index}"


def parent_id_of(rec_id: str) -> str:
    return rec_id.rsplit("#", 1)[0]


def all_record_ids(parent_id: str, max_chunks: int = MAX_CHUNKS) -> list[str]:
    """Every record id a parent can own, for delete-by-id."""
    return [record_id(parent_id, i) for i in range(max_chunks)]


def to_epoch(value: Any) -> int | None:
    """Convert an ISO-8601 string, datetime or epoch number to epoch seconds (UTC)."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        # Millisecond epochs are 13 digits.
        return int(value / 1000) if value > 10**11 else int(value)
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if re.fullmatch(r"-?\d+(\.\d+)?", text):
            return to_epoch(float(text))
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        # Python < 3.11 only parses 3 or 6 fractional digits.
        text = re.sub(
            r"\.(\d+)", lambda m: "." + m.group(1)[:6].ljust(6, "0"), text, count=1
        )
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return int(dt.timestamp())


def chunk_text(
    text: str, chunk_tokens: int = CHUNK_TOKENS, overlap: int = CHUNK_OVERLAP
) -> list[str]:
    """Split text into whitespace-token windows of ``chunk_tokens`` with ``overlap``."""
    if overlap >= chunk_tokens:
        raise ValueError("overlap must be smaller than chunk_tokens")
    tokens = _TOKEN_RE.findall(text or "")
    if not tokens:
        return []
    step = chunk_tokens - overlap
    chunks: list[str] = []
    for start in range(0, len(tokens), step):
        chunks.append(" ".join(tokens[start : start + chunk_tokens]))
        if start + chunk_tokens >= len(tokens):
            break
    return chunks


def _tags(value: Any) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        return [value]
    return [str(tag) for tag in value if tag not in (None, "")]


def _metadata(payload: dict[str, Any], kind: str, parent_id: str) -> dict[str, Any]:
    """Filterable fields. Pinecone rejects nulls, so absent values are omitted."""
    meta: dict[str, Any] = {
        "kind": kind,
        "parent_id": parent_id,
        "owner_id": str(payload.get("owner_id") or ""),
        "tags": _tags(payload.get("tags")),
    }
    for field in ("created_at", "updated_at"):
        raw = payload.get(field)
        epoch = to_epoch(raw)
        if epoch is not None:
            meta[f"{field}_ts"] = epoch
            # The original string is kept so responses echo it unchanged.
            meta[field] = raw if isinstance(raw, str) else str(raw)
    if kind == KIND_FILE:
        meta["mime_type"] = str(payload.get("mime_type") or "")
        if payload.get("folder_id"):
            meta["folder_id"] = str(payload["folder_id"])
        meta["size"] = int(payload.get("size") or 0)
    return meta


def _records(title: str, bodies: list[str], meta: dict[str, Any]) -> list[dict[str, Any]]:
    parent_id = meta["parent_id"]
    records = []
    for index, body in enumerate((bodies or [""])[:MAX_CHUNKS]):
        records.append({
            "_id": record_id(parent_id, index),
            "title": title,
            # The title leads every chunk so BM25 and the embedding both see it.
            "text": f"{title}\n{body}".strip() if body else title,
            "chunk_index": index,
            **meta,
        })
    return records


def document_to_records(document: dict[str, Any]) -> list[dict[str, Any]]:
    """Map a document payload (id, title, content, owner_id, tags, created_at, updated_at)."""
    parent_id = str(document["id"])
    title = str(document.get("title") or "")
    meta = _metadata(document, KIND_DOCUMENT, parent_id)
    return _records(title, chunk_text(str(document.get("content") or "")), meta)


def file_to_records(file_data: dict[str, Any]) -> list[dict[str, Any]]:
    """Map a file payload (id, name, mime_type, owner_id, folder_id, tags, size, timestamps).

    Chunk 0 is built from name/tags/mime type. ``content_text``, when present,
    adds the extracted object text as further chunks.
    """
    parent_id = str(file_data["id"])
    name = str(file_data.get("name") or "")
    meta = _metadata(file_data, KIND_FILE, parent_id)
    summary = " ".join([*meta["tags"], meta["mime_type"]]).strip()
    bodies = [summary, *chunk_text(str(file_data.get("content_text") or ""))]
    return _records(name, bodies, meta)


def is_text_extractable(mime_type: str | None) -> bool:
    mime = (mime_type or "").split(";")[0].strip().lower()
    return mime.startswith("text/") or mime in TEXT_EXTRACTABLE_MIME_TYPES
