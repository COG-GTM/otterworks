"""Tests for Document Time Machine: version diffing and restoring by version number."""

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import DocumentVersion
from app.schemas.document import DocumentCreate, DocumentUpdate
from app.services.document_service import DocumentService, compute_line_diff
from tests.conftest import bearer_auth

# ---- Unit tests for compute_line_diff ----


def test_diff_both_empty():
    blocks, summary = compute_line_diff("", "")
    assert blocks == []
    assert summary.added == 0
    assert summary.removed == 0
    assert summary.unchanged == 0


def test_diff_empty_to_non_empty():
    blocks, summary = compute_line_diff("", "line 1\nline 2")
    assert len(blocks) == 1
    assert blocks[0].type == "added"
    assert blocks[0].lines == ["line 1", "line 2"]
    assert blocks[0].from_start is None
    assert blocks[0].to_start == 1
    assert summary.added == 2
    assert summary.removed == 0
    assert summary.unchanged == 0


def test_diff_non_empty_to_empty():
    blocks, summary = compute_line_diff("line 1\nline 2", "")
    assert len(blocks) == 1
    assert blocks[0].type == "removed"
    assert blocks[0].lines == ["line 1", "line 2"]
    assert blocks[0].from_start == 1
    assert blocks[0].to_start is None
    assert summary.added == 0
    assert summary.removed == 2
    assert summary.unchanged == 0


def test_diff_identical_content():
    content = "alpha\nbeta\ngamma"
    blocks, summary = compute_line_diff(content, content)
    assert len(blocks) == 1
    assert blocks[0].type == "unchanged"
    assert blocks[0].lines == ["alpha", "beta", "gamma"]
    assert blocks[0].from_start == 1
    assert blocks[0].to_start == 1
    assert summary.added == 0
    assert summary.removed == 0
    assert summary.unchanged == 3


def test_diff_mixed_added_removed_unchanged():
    old = "line 1\nline 2\nline 3\nline 4"
    new = "line 1\nline 2 edited\nline 3\nline 4\nline 5"
    blocks, summary = compute_line_diff(old, new)

    assert [(b.type, b.lines, b.from_start, b.to_start) for b in blocks] == [
        ("unchanged", ["line 1"], 1, 1),
        ("removed", ["line 2"], 2, None),
        ("added", ["line 2 edited"], None, 2),
        ("unchanged", ["line 3", "line 4"], 3, 3),
        ("added", ["line 5"], None, 5),
    ]
    assert summary.unchanged == 3
    assert summary.removed == 1
    assert summary.added == 2


def test_diff_large_documents():
    base_lines = [f"Line {i:05d}: the quick brown fox jumps over the lazy dog" for i in range(5000)]
    new_lines = list(base_lines)
    # Remove a block near the start
    del new_lines[100:110]
    # Replace a few lines in the middle
    new_lines[2500] = "MODIFIED MIDDLE LINE"
    new_lines[2501] = "ANOTHER MODIFIED LINE"
    # Append new lines near the end
    new_lines.extend(["TAIL ADDITION 1", "TAIL ADDITION 2", "TAIL ADDITION 3"])

    blocks, summary = compute_line_diff("\n".join(base_lines), "\n".join(new_lines))

    # Reconstructing from_lines and to_lines from blocks must match the inputs exactly
    reconstructed_from = [
        line for b in blocks if b.type in ("unchanged", "removed") for line in b.lines
    ]
    reconstructed_to = [
        line for b in blocks if b.type in ("unchanged", "added") for line in b.lines
    ]
    assert reconstructed_from == base_lines
    assert reconstructed_to == new_lines
    assert summary.removed == 12
    assert summary.added == 5
    assert summary.unchanged == 5000 - 12


# ---- Service-level tests ----


@pytest.mark.asyncio
async def test_service_diff_versions_and_validation(
    db_session: AsyncSession, owner_id: uuid.UUID
):
    service = DocumentService(db_session)
    doc = await service.create(
        DocumentCreate(title="V1 Title", content="a\nb", owner_id=owner_id)
    )
    await service.update(doc.id, DocumentUpdate(title="V2 Title", content="a\nc"))

    diff = await service.diff_versions(doc.id, 1, 2)
    assert diff is not None
    assert diff.from_version == 1
    assert diff.to_version == 2
    assert diff.title_changed is True
    assert diff.summary.unchanged == 1
    assert diff.summary.removed == 1
    assert diff.summary.added == 1

    with pytest.raises(ValueError, match="must differ"):
        await service.diff_versions(doc.id, 1, 1)

    assert await service.diff_versions(doc.id, 1, 99) is None
    assert await service.diff_versions(doc.id, 99, 1) is None


@pytest.mark.asyncio
async def test_service_restore_version_by_number_preserves_history(
    db_session: AsyncSession, owner_id: uuid.UUID
):
    service = DocumentService(db_session)
    restorer_id = uuid.uuid4()

    doc = await service.create(
        DocumentCreate(title="Initial", content="first draft", owner_id=owner_id)
    )
    await service.update(doc.id, DocumentUpdate(title="Second", content="second draft"))
    await service.update(doc.id, DocumentUpdate(title="Third", content="third draft"))

    restored = await service.restore_version_by_number(doc.id, 1, restored_by=restorer_id)
    assert restored is not None
    assert restored.version == 4
    assert restored.title == "Initial"
    assert restored.content == "first draft"
    assert restored.word_count == 2

    versions = await service.list_versions(doc.id)
    assert [v.version_number for v in versions] == [4, 3, 2, 1]
    assert versions[0].content == "first draft"
    assert versions[0].created_by == restorer_id
    # Prior history is untouched
    assert versions[1].content == "third draft"
    assert versions[2].content == "second draft"
    assert versions[3].content == "first draft"

    assert (
        await service.restore_version_by_number(doc.id, 999, restored_by=restorer_id)
        is None
    )


@pytest.mark.asyncio
async def test_service_handles_duplicate_version_numbers(
    db_session: AsyncSession, owner_id: uuid.UUID
):
    service = DocumentService(db_session)
    doc = await service.create(
        DocumentCreate(title="V1", content="v1 content", owner_id=owner_id)
    )
    await service.update(doc.id, DocumentUpdate(title="V2a", content="v2 first"))

    # Simulate concurrent write producing a duplicate version_number=2 row
    dup = DocumentVersion(
        document_id=doc.id,
        version_number=2,
        title="V2b",
        content="v2 second",
        created_by=owner_id,
    )
    db_session.add(dup)
    await db_session.commit()

    ver = await service.get_version_by_number(doc.id, 2)
    assert ver is not None
    diff = await service.diff_versions(doc.id, 1, 2)
    assert diff is not None
    restored = await service.restore_version_by_number(doc.id, 2, restored_by=owner_id)
    assert restored is not None


# ---- API tests: GET /api/v1/documents/{id}/diff ----


@pytest.mark.asyncio
async def test_api_diff_versions(client: AsyncClient, owner_id: uuid.UUID):
    create_resp = await client.post(
        "/api/v1/documents/",
        json={
            "title": "Spec",
            "content": "line 1\nline 2\nline 3",
            "owner_id": str(owner_id),
        },
    )
    doc_id = create_resp.json()["id"]

    await client.put(
        f"/api/v1/documents/{doc_id}",
        json={"title": "Spec v2", "content": "line 1\nline 2 updated\nline 3\nline 4"},
    )

    resp = await client.get(
        f"/api/v1/documents/{doc_id}/diff", params={"from": 1, "to": 2}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["document_id"] == doc_id
    assert data["from_version"] == 1
    assert data["to_version"] == 2
    assert data["from_title"] == "Spec"
    assert data["to_title"] == "Spec v2"
    assert data["title_changed"] is True
    assert data["summary"] == {"added": 2, "removed": 1, "unchanged": 2}
    assert data["blocks"] == [
        {"type": "unchanged", "lines": ["line 1"], "from_start": 1, "to_start": 1},
        {"type": "removed", "lines": ["line 2"], "from_start": 2, "to_start": None},
        {"type": "added", "lines": ["line 2 updated"], "from_start": None, "to_start": 2},
        {"type": "unchanged", "lines": ["line 3"], "from_start": 3, "to_start": 3},
        {"type": "added", "lines": ["line 4"], "from_start": None, "to_start": 4},
    ]

    # Reverse diff (from=2 to=1)
    rev_resp = await client.get(
        f"/api/v1/documents/{doc_id}/diff", params={"from": 2, "to": 1}
    )
    assert rev_resp.status_code == 200
    assert rev_resp.json()["summary"] == {"added": 1, "removed": 2, "unchanged": 2}


@pytest.mark.asyncio
async def test_api_diff_empty_and_identical_edge_cases(
    client: AsyncClient, owner_id: uuid.UUID
):
    create_resp = await client.post(
        "/api/v1/documents/",
        json={"title": "Empty", "content": "", "owner_id": str(owner_id)},
    )
    doc_id = create_resp.json()["id"]

    # v2: still empty content, title changed
    await client.put(
        f"/api/v1/documents/{doc_id}",
        json={"title": "Still Empty", "content": ""},
    )
    # v3: non-empty content
    await client.put(
        f"/api/v1/documents/{doc_id}",
        json={"title": "Populated", "content": "hello\nworld"},
    )
    # v4: identical content to v3, only title changed
    await client.put(
        f"/api/v1/documents/{doc_id}",
        json={"title": "Populated Renamed", "content": "hello\nworld"},
    )

    # Empty -> Empty
    r1 = await client.get(
        f"/api/v1/documents/{doc_id}/diff", params={"from": 1, "to": 2}
    )
    assert r1.status_code == 200
    assert r1.json()["blocks"] == []
    assert r1.json()["summary"] == {"added": 0, "removed": 0, "unchanged": 0}
    assert r1.json()["title_changed"] is True

    # Empty -> Non-empty
    r2 = await client.get(
        f"/api/v1/documents/{doc_id}/diff", params={"from": 2, "to": 3}
    )
    assert r2.status_code == 200
    assert r2.json()["blocks"] == [
        {"type": "added", "lines": ["hello", "world"], "from_start": None, "to_start": 1}
    ]
    assert r2.json()["summary"] == {"added": 2, "removed": 0, "unchanged": 0}

    # Identical non-empty content
    r3 = await client.get(
        f"/api/v1/documents/{doc_id}/diff", params={"from": 3, "to": 4}
    )
    assert r3.status_code == 200
    assert r3.json()["blocks"] == [
        {"type": "unchanged", "lines": ["hello", "world"], "from_start": 1, "to_start": 1}
    ]
    assert r3.json()["summary"] == {"added": 0, "removed": 0, "unchanged": 2}
    assert r3.json()["title_changed"] is True


@pytest.mark.asyncio
async def test_api_diff_large_document(client: AsyncClient, owner_id: uuid.UUID):
    v1_lines = [f"Paragraph line {i}" for i in range(2000)]
    v2_lines = list(v1_lines)
    v2_lines[500] = "Updated line 500"
    v2_lines.insert(1500, "Inserted line 1500")

    create_resp = await client.post(
        "/api/v1/documents/",
        json={
            "title": "Large Doc",
            "content": "\n".join(v1_lines),
            "owner_id": str(owner_id),
        },
    )
    doc_id = create_resp.json()["id"]

    await client.put(
        f"/api/v1/documents/{doc_id}",
        json={"title": "Large Doc", "content": "\n".join(v2_lines)},
    )

    resp = await client.get(
        f"/api/v1/documents/{doc_id}/diff", params={"from": 1, "to": 2}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["summary"] == {"added": 2, "removed": 1, "unchanged": 1999}
    assert data["title_changed"] is False


@pytest.mark.asyncio
async def test_api_diff_errors(client: AsyncClient, owner_id: uuid.UUID):
    create_resp = await client.post(
        "/api/v1/documents/",
        json={"title": "Doc", "content": "v1", "owner_id": str(owner_id)},
    )
    doc_id = create_resp.json()["id"]

    # 400 when from == to
    same_resp = await client.get(
        f"/api/v1/documents/{doc_id}/diff", params={"from": 1, "to": 1}
    )
    assert same_resp.status_code == 400

    # 404 for unknown version (including out-of-range int32 values)
    unknown_to = await client.get(
        f"/api/v1/documents/{doc_id}/diff", params={"from": 1, "to": 99}
    )
    assert unknown_to.status_code == 404

    overflow_to = await client.get(
        f"/api/v1/documents/{doc_id}/diff", params={"from": 1, "to": 2_147_483_648}
    )
    assert overflow_to.status_code == 404

    non_positive_from = await client.get(
        f"/api/v1/documents/{doc_id}/diff", params={"from": 0, "to": 1}
    )
    assert non_positive_from.status_code == 404

    unknown_from = await client.get(
        f"/api/v1/documents/{doc_id}/diff", params={"from": 99, "to": 1}
    )
    assert unknown_from.status_code == 404

    # 404 for unknown document
    unknown_doc = await client.get(
        f"/api/v1/documents/{uuid.uuid4()}/diff", params={"from": 1, "to": 2}
    )
    assert unknown_doc.status_code == 404

    # 401 unauthenticated
    unauth = await client.get(
        f"/api/v1/documents/{doc_id}/diff", params={"from": 1, "to": 2}, auth=None
    )
    assert unauth.status_code == 401

    # 403 non-owner
    other = await client.get(
        f"/api/v1/documents/{doc_id}/diff",
        params={"from": 1, "to": 2},
        auth=bearer_auth(uuid.uuid4()),
    )
    assert other.status_code == 403


# ---- API tests: POST /api/v1/documents/{id}/restore/{version} ----


@pytest.mark.asyncio
async def test_api_restore_version_by_number(client: AsyncClient, owner_id: uuid.UUID):
    create_resp = await client.post(
        "/api/v1/documents/",
        json={"title": "V1", "content": "original content", "owner_id": str(owner_id)},
    )
    doc_id = create_resp.json()["id"]

    await client.put(
        f"/api/v1/documents/{doc_id}",
        json={"title": "V2", "content": "second content"},
    )
    await client.put(
        f"/api/v1/documents/{doc_id}",
        json={"title": "V3", "content": "third content"},
    )

    resp = await client.post(f"/api/v1/documents/{doc_id}/restore/1")
    assert resp.status_code == 200
    data = resp.json()
    assert data["version"] == 4
    assert data["title"] == "V1"
    assert data["content"] == "original content"
    assert data["restored_from_version"] == 1
    assert data["restored_by"] == str(owner_id)

    # Verify history was never rewritten and new v4 records who restored it
    versions_resp = await client.get(f"/api/v1/documents/{doc_id}/versions")
    assert versions_resp.status_code == 200
    versions = versions_resp.json()
    assert [v["version_number"] for v in versions] == [4, 3, 2, 1]
    assert versions[0]["content"] == "original content"
    assert versions[0]["created_by"] == str(owner_id)
    assert versions[1]["content"] == "third content"
    assert versions[2]["content"] == "second content"
    assert versions[3]["content"] == "original content"


@pytest.mark.asyncio
async def test_api_restore_version_errors(client: AsyncClient, owner_id: uuid.UUID):
    create_resp = await client.post(
        "/api/v1/documents/",
        json={"title": "V1", "content": "body", "owner_id": str(owner_id)},
    )
    doc_id = create_resp.json()["id"]

    # 404 unknown version (including out-of-range int32)
    unknown_ver = await client.post(f"/api/v1/documents/{doc_id}/restore/42")
    assert unknown_ver.status_code == 404

    overflow_ver = await client.post(
        f"/api/v1/documents/{doc_id}/restore/2147483648"
    )
    assert overflow_ver.status_code == 404

    # 404 unknown document
    unknown_doc = await client.post(f"/api/v1/documents/{uuid.uuid4()}/restore/1")
    assert unknown_doc.status_code == 404

    # 401 unauthenticated
    unauth = await client.post(f"/api/v1/documents/{doc_id}/restore/1", auth=None)
    assert unauth.status_code == 401

    # 403 non-owner
    other = await client.post(
        f"/api/v1/documents/{doc_id}/restore/1",
        auth=bearer_auth(uuid.uuid4()),
    )
    assert other.status_code == 403
