"""Tests for the export archive reader."""

import pytest

from app.services import export_archive
from app.services.export_archive import ExportArchive


@pytest.fixture
def archive(tmp_path):
    (tmp_path / "report.md").write_text("# Report\n", encoding="utf-8")
    nested = tmp_path / "reports"
    nested.mkdir()
    (nested / "q3.md").write_text("# Q3\n", encoding="utf-8")
    return ExportArchive(base_dir=str(tmp_path))


def test_reads_export(archive):
    assert archive.read_export("report.md") == "# Report\n"


def test_reads_export_in_subdirectory(archive):
    assert archive.read_export("reports/q3.md") == "# Q3\n"


def test_missing_export_raises(archive):
    with pytest.raises(FileNotFoundError):
        archive.read_export("absent.md")


@pytest.mark.asyncio
async def test_export_endpoint_serves_archived_file(client, monkeypatch, tmp_path):
    (tmp_path / "report.md").write_text("# Report\n", encoding="utf-8")
    monkeypatch.setenv("EXPORT_ARCHIVE_DIR", str(tmp_path))

    resp = await client.get("/api/v1/documents/exports", params={"name": "report.md"})

    assert resp.status_code == 200
    assert resp.text == "# Report\n"


@pytest.mark.asyncio
async def test_export_endpoint_404s_for_unknown_name(client, monkeypatch, tmp_path):
    monkeypatch.setenv("EXPORT_ARCHIVE_DIR", str(tmp_path))

    resp = await client.get("/api/v1/documents/exports", params={"name": "absent.md"})

    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_export_endpoint_404s_for_undecodable_file(client, monkeypatch, tmp_path):
    (tmp_path / "report.bin").write_bytes(b"\xff\xfe\x00binary")
    monkeypatch.setenv("EXPORT_ARCHIVE_DIR", str(tmp_path))

    resp = await client.get("/api/v1/documents/exports", params={"name": "report.bin"})

    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_export_endpoint_404s_for_unreadable_file(client, monkeypatch, tmp_path):
    (tmp_path / "locked.md").write_text("# Locked\n", encoding="utf-8")
    monkeypatch.setenv("EXPORT_ARCHIVE_DIR", str(tmp_path))

    def refuse(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(export_archive, "open", refuse, raising=False)

    resp = await client.get("/api/v1/documents/exports", params={"name": "locked.md"})

    assert resp.status_code == 404


@pytest.mark.parametrize(
    "name",
    [
        "../outside.md",
        "reports/../../outside.md",
        "../../../../etc/passwd",
        "/etc/passwd",
        "/proc/self/environ",
    ],
)
def test_rejects_paths_outside_archive(tmp_path, name):
    base = tmp_path / "exports"
    base.mkdir()
    (tmp_path / "outside.md").write_text("secret\n", encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        ExportArchive(base_dir=str(base)).read_export(name)


def test_rejects_sibling_directory_sharing_prefix(tmp_path):
    base = tmp_path / "exports"
    base.mkdir()
    sibling = tmp_path / "exports-private"
    sibling.mkdir()
    (sibling / "leak.md").write_text("secret\n", encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        ExportArchive(base_dir=str(base)).read_export("../exports-private/leak.md")


def test_rejects_symlink_escaping_archive(tmp_path):
    base = tmp_path / "exports"
    base.mkdir()
    (tmp_path / "outside.md").write_text("secret\n", encoding="utf-8")
    (base / "link.md").symlink_to(tmp_path / "outside.md")
    with pytest.raises(FileNotFoundError):
        ExportArchive(base_dir=str(base)).read_export("link.md")


def test_rejects_archive_root_itself(archive):
    with pytest.raises(FileNotFoundError):
        archive.read_export(".")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name", ["../../etc/passwd", "/etc/passwd", "/proc/self/environ"]
)
async def test_export_endpoint_404s_for_traversal(client, monkeypatch, tmp_path, name):
    (tmp_path / "dast-control.txt").write_text("ok\n", encoding="utf-8")
    monkeypatch.setenv("EXPORT_ARCHIVE_DIR", str(tmp_path))

    resp = await client.get("/api/v1/documents/exports", params={"name": name})

    assert resp.status_code == 404
    assert "root:" not in resp.text


@pytest.mark.asyncio
async def test_export_endpoint_requires_authentication(client, monkeypatch, tmp_path):
    (tmp_path / "report.md").write_text("# Report\n", encoding="utf-8")
    monkeypatch.setenv("EXPORT_ARCHIVE_DIR", str(tmp_path))

    resp = await client.get(
        "/api/v1/documents/exports", params={"name": "report.md"}, auth=None
    )

    assert resp.status_code == 401


@pytest.mark.parametrize("name", ["report.md/", "absent/../report.md"])
def test_does_not_normalise_invalid_names_onto_existing_exports(archive, name):
    with pytest.raises(OSError):
        archive.read_export(name)


@pytest.mark.asyncio
async def test_export_endpoint_rejects_oversized_name(client, monkeypatch, tmp_path):
    monkeypatch.setenv("EXPORT_ARCHIVE_DIR", str(tmp_path))

    resp = await client.get("/api/v1/documents/exports", params={"name": "a/" * 1024})

    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_export_endpoint_accepts_hs512_session(client, monkeypatch, tmp_path):
    import uuid

    import jwt

    from tests.conftest import TEST_JWT_SECRET

    (tmp_path / "report.md").write_text("# Report\n", encoding="utf-8")
    monkeypatch.setenv("EXPORT_ARCHIVE_DIR", str(tmp_path))
    token = jwt.encode({"sub": str(uuid.uuid4())}, TEST_JWT_SECRET, algorithm="HS512")

    resp = await client.get(
        "/api/v1/documents/exports",
        params={"name": "report.md"},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_export_endpoint_rejects_refresh_token(client, monkeypatch, tmp_path):
    import uuid

    import jwt

    from tests.conftest import TEST_JWT_SECRET

    (tmp_path / "report.md").write_text("# Report\n", encoding="utf-8")
    monkeypatch.setenv("EXPORT_ARCHIVE_DIR", str(tmp_path))
    token = jwt.encode(
        {"sub": str(uuid.uuid4()), "type": "refresh"}, TEST_JWT_SECRET, algorithm="HS512"
    )

    resp = await client.get(
        "/api/v1/documents/exports",
        params={"name": "report.md"},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_export_endpoint_accepts_lowercase_bearer_scheme(client, monkeypatch, tmp_path):
    import uuid

    import jwt

    from tests.conftest import TEST_JWT_SECRET

    (tmp_path / "report.md").write_text("# Report\n", encoding="utf-8")
    monkeypatch.setenv("EXPORT_ARCHIVE_DIR", str(tmp_path))
    token = jwt.encode({"sub": str(uuid.uuid4())}, TEST_JWT_SECRET, algorithm="HS256")

    resp = await client.get(
        "/api/v1/documents/exports",
        params={"name": "report.md"},
        headers={"Authorization": f"bearer {token}"},
    )

    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_document_list_rejects_refresh_token(client):
    import uuid

    import jwt

    from tests.conftest import TEST_JWT_SECRET

    token = jwt.encode(
        {"sub": str(uuid.uuid4()), "type": "refresh"}, TEST_JWT_SECRET, algorithm="HS512"
    )

    resp = await client.get(
        "/api/v1/documents/", headers={"Authorization": f"Bearer {token}"}
    )

    assert resp.status_code == 401



@pytest.mark.asyncio
async def test_export_endpoint_returns_404_for_nul_in_name(client, monkeypatch, tmp_path):
    import uuid

    import jwt

    from tests.conftest import TEST_JWT_SECRET

    (tmp_path / "report.md").write_text("# Report\n", encoding="utf-8")
    monkeypatch.setenv("EXPORT_ARCHIVE_DIR", str(tmp_path))
    token = jwt.encode({"sub": str(uuid.uuid4())}, TEST_JWT_SECRET, algorithm="HS256")

    resp = await client.get(
        "/api/v1/documents/exports",
        params={"name": "report.md\x00"},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert resp.status_code == 404
