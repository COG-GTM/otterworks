"""Extract searchable text from stored file bytes (pdf, docx, pptx, txt)."""

from __future__ import annotations

import io
import zipfile

import structlog

from app.services.record_mapper import is_text_extractable

logger = structlog.get_logger()

MAX_TEXT_CHARS = 400_000
MAX_ARCHIVE_BYTES = 50 * 1024 * 1024  # uncompressed size of a docx/pptx we will parse

_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


def _decode_plain(data: bytes) -> str | None:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return None if "\x00" in text else text


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    parts: list[str] = []
    size = 0
    for page in reader.pages:
        text = page.extract_text() or ""
        parts.append(text)
        size += len(text) + 1
        if size >= MAX_TEXT_CHARS:  # later pages would be cut off anyway
            break
    return "\n".join(parts)


def _check_archive(data: bytes) -> None:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if sum(info.file_size for info in archive.infolist()) > MAX_ARCHIVE_BYTES:
            raise ValueError("archive expands beyond the extraction limit")


def _docx(data: bytes) -> str:
    from docx import Document

    return "\n".join(p.text for p in Document(io.BytesIO(data)).paragraphs)


def _pptx(data: bytes) -> str:
    from pptx import Presentation

    parts = []
    for slide in Presentation(io.BytesIO(data)).slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                parts.append(shape.text_frame.text)
    return "\n".join(parts)


def extract_text(data: bytes, mime_type: str | None) -> str:
    """Return the text of a file, or "" when it is not text-extractable.

    Binary formats are parsed by magic bytes; anything else under an
    extractable mime type is treated as UTF-8 text when it decodes cleanly.
    """
    if not data or not is_text_extractable(mime_type):
        return ""
    mime = (mime_type or "").split(";")[0].strip().lower()
    try:
        if data.startswith(b"%PDF-"):
            text = _pdf(data)
        elif data.startswith(b"PK\x03\x04") and mime == _DOCX:
            _check_archive(data)
            text = _docx(data)
        elif data.startswith(b"PK\x03\x04") and mime == _PPTX:
            _check_archive(data)
            text = _pptx(data)
        else:
            text = _decode_plain(data) or ""
    except Exception:
        logger.warning("file_text_extraction_failed", mime_type=mime)
        return ""
    return text[:MAX_TEXT_CHARS]
