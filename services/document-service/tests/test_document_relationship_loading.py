"""Document.versions / Document.comments must never be loaded implicitly.

DocumentResponse exposes neither, so loading them on every Document select
fetched every version and comment of each listed document.
"""

import uuid

import pytest
from sqlalchemy import event
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.document import CommentCreate, DocumentCreate, DocumentUpdate
from app.services.document_service import DocumentService


@pytest.fixture
def statements(db_session: AsyncSession):
    seen: list[str] = []

    def _record(_conn, _cursor, statement, *_args):
        seen.append(statement)

    sync_engine = db_session.bind.sync_engine
    event.listen(sync_engine, "before_cursor_execute", _record)
    yield seen
    event.remove(sync_engine, "before_cursor_execute", _record)


async def _doc_with_history(service: DocumentService, owner_id: uuid.UUID):
    doc = await service.create(DocumentCreate(title="V1", content="a", owner_id=owner_id))
    await service.update(doc.id, DocumentUpdate(title="V2", content="b"))
    await service.add_comment(doc.id, CommentCreate(author_id=owner_id, content="hi"))
    return doc


@pytest.mark.asyncio
async def test_get_does_not_load_versions_or_comments(
    db_session: AsyncSession, owner_id: uuid.UUID, statements: list[str]
):
    service = DocumentService(db_session)
    doc = await _doc_with_history(service, owner_id)
    db_session.expunge_all()
    statements.clear()

    fetched = await service.get(doc.id)

    assert fetched is not None
    assert len(statements) == 1
    assert "comments" not in statements[0]
    assert "document_versions" not in statements[0]
    with pytest.raises(InvalidRequestError):
        _ = fetched.versions
    with pytest.raises(InvalidRequestError):
        _ = fetched.comments


@pytest.mark.asyncio
async def test_list_documents_does_not_load_comments_or_all_versions(
    db_session: AsyncSession, owner_id: uuid.UUID, statements: list[str]
):
    service = DocumentService(db_session)
    await _doc_with_history(service, owner_id)
    await _doc_with_history(service, owner_id)
    db_session.expunge_all()
    statements.clear()

    documents, total = await service.list_documents(owner_id=owner_id)

    assert total == 2
    assert not any("FROM comments" in s for s in statements)
    version_reads = [s for s in statements if "FROM document_versions" in s]
    assert version_reads
    assert all("LIMIT" in s or "row_number" in s.lower() for s in version_reads)
    for doc in documents:
        with pytest.raises(InvalidRequestError):
            _ = doc.versions
