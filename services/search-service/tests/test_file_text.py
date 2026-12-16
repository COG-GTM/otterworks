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


def _minimal_pdf(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>"
        ),
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, obj in enumerate(objs):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % (i + 1) + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n"
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref
    return out


def test_pdf_text_is_extracted():
    text = extract_text(_minimal_pdf("quarterly churn forecast"), "application/pdf")
    assert "quarterly churn forecast" in text


def test_office_archive_that_expands_too_far_is_not_parsed(monkeypatch):
    import io
    import zipfile

    from app.services import file_text

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", b"0" * 4096)
    monkeypatch.setattr(file_text, "MAX_ARCHIVE_BYTES", 1024)
    parsed = []
    monkeypatch.setattr(file_text, "_docx", lambda data: parsed.append(data) or "text")
    assert file_text.extract_text(buffer.getvalue(), file_text._DOCX) == ""
    assert parsed == []
