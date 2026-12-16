"""Tests for file text extraction."""

import io

from app.services.file_text import extract_text

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


def test_plain_text():
    assert extract_text(b"hello world", "text/plain") == "hello world"


def test_text_bytes_under_pdf_mime():
    assert extract_text(b"Invoice 4471 from Kestrel", "application/pdf") == "Invoice 4471 from Kestrel"


def test_unsupported_mime():
    assert extract_text(b"hello", "image/png") == ""


def test_binary_garbage():
    assert extract_text(b"\xff\xfe\x00\x01", "text/plain") == ""
    assert extract_text(b"%PDF-1.7 broken", "application/pdf") == ""


def test_docx():
    from docx import Document

    doc = Document()
    doc.add_paragraph("servo brackets shipment")
    buf = io.BytesIO()
    doc.save(buf)
    assert "servo brackets shipment" in extract_text(buf.getvalue(), DOCX)


def test_pptx():
    from pptx import Presentation

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[0])
    slide.shapes.title.text = "Roadmap review"
    buf = io.BytesIO()
    prs.save(buf)
    assert "Roadmap review" in extract_text(buf.getvalue(), PPTX)
