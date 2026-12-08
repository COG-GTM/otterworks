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
        "../secret.txt",
        "reports/../../secret.txt",
        "../../../../etc/passwd",
        "/etc/passwd",
        "/proc/self/environ",
    ],
)
def test_rejects_paths_outside_archive(tmp_path, name):
    archive_dir = tmp_path / "exports"
    archive_dir.mkdir()
    (tmp_path / "secret.txt").write_text("JWT_SECRET=[REDACTED]\n", encoding="utf-8")

    with pytest.raises(FileNotFoundError):
        ExportArchive(base_dir=str(archive_dir)).read_export(name)


def test_rejects_symlink_escaping_archive(tmp_path):
    archive_dir = tmp_path / "exports"
    archive_dir.mkdir()
    (tmp_path / "secret.txt").write_text("JWT_SECRET=[REDACTED]\n", encoding="utf-8")
    (archive_dir / "link.txt").symlink_to(tmp_path / "secret.txt")

    with pytest.raises(FileNotFoundError):
        ExportArchive(base_dir=str(archive_dir)).read_export("link.txt")


def test_rejects_archive_root_and_sibling_prefix(tmp_path):
    archive_dir = tmp_path / "exports"
    archive_dir.mkdir()
    sibling = tmp_path / "exports-private"
    sibling.mkdir()
    (sibling / "secret.txt").write_text("JWT_SECRET=[REDACTED]\n", encoding="utf-8")
    archive = ExportArchive(base_dir=str(archive_dir))

    with pytest.raises(FileNotFoundError):
        archive.read_export("../exports-private/secret.txt")
    with pytest.raises(FileNotFoundError):
        archive.read_export(".")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name",
    ["../secret.txt", "../../../../etc/passwd", "/etc/passwd", "/proc/self/environ", "a\x00b"],
)
async def test_export_endpoint_404s_for_traversal(client, monkeypatch, tmp_path, name):
    archive_dir = tmp_path / "exports"
    archive_dir.mkdir()
    (archive_dir / "dast-control.txt").write_text("control\n", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("JWT_SECRET=[REDACTED]\n", encoding="utf-8")
    monkeypatch.setenv("EXPORT_ARCHIVE_DIR", str(archive_dir))

    resp = await client.get("/api/v1/documents/exports", params={"name": name})

    assert resp.status_code == 404
    assert "JWT_SECRET" not in resp.text

    control = await client.get(
        "/api/v1/documents/exports", params={"name": "dast-control.txt"}
    )
    assert control.status_code == 200
    assert control.text == "control\n"


@pytest.mark.asyncio
async def test_export_endpoint_rejects_overlong_name(client, monkeypatch, tmp_path):
    monkeypatch.setenv("EXPORT_ARCHIVE_DIR", str(tmp_path))

    resp = await client.get("/api/v1/documents/exports", params={"name": "a/" * 4000})

    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_export_endpoint_requires_auth(client, monkeypatch, tmp_path):
    (tmp_path / "report.md").write_text("# Q3\n", encoding="utf-8")
    monkeypatch.setenv("EXPORT_ARCHIVE_DIR", str(tmp_path))

    resp = await client.get(
        "/api/v1/documents/exports", params={"name": "report.md"}, auth=None
    )

    assert resp.status_code == 401
