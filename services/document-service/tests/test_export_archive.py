"""Tests for the export archive reader."""

import uuid

import jwt
import pytest

from app.services import export_archive
from app.services.export_archive import ExportArchive
from tests.conftest import TEST_JWT_SECRET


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


OUTSIDE_SECRET = "JWT_SECRET=outside-the-archive\n"


@pytest.fixture
def archive_dir(tmp_path):
    """An archive with a shared export, two owners' exports and a file beside it."""
    root = tmp_path / "exports"
    root.mkdir()
    (root / "dast-control.txt").write_text("control\n", encoding="utf-8")
    (tmp_path / "secret.txt").write_text(OUTSIDE_SECRET, encoding="utf-8")
    sibling = tmp_path / "exports-private"
    sibling.mkdir()
    (sibling / "secret.txt").write_text(OUTSIDE_SECRET, encoding="utf-8")
    return root


def _write_owned(root, owner, name, body):
    target = root / "users" / str(owner) / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body, encoding="utf-8")


TRAVERSAL_NAMES = [
    "../secret.txt",
    "reports/../../secret.txt",
    "../exports-private/secret.txt",
    "../../../../etc/passwd",
    "/etc/passwd",
    "/proc/self/environ",
    ".",
    "a\x00b",
]


@pytest.mark.parametrize("name", TRAVERSAL_NAMES)
def test_read_export_rejects_paths_outside_archive(archive_dir, name):
    with pytest.raises(FileNotFoundError):
        ExportArchive(base_dir=str(archive_dir)).read_export(name)


@pytest.mark.parametrize("name", TRAVERSAL_NAMES)
def test_read_owned_export_rejects_paths_outside_archive(archive_dir, name):
    with pytest.raises(FileNotFoundError):
        ExportArchive(base_dir=str(archive_dir)).read_owned_export(name, uuid.uuid4())


def test_rejects_symlink_escaping_archive(archive_dir):
    (archive_dir / "link.txt").symlink_to(archive_dir.parent / "secret.txt")
    archive = ExportArchive(base_dir=str(archive_dir))

    with pytest.raises(FileNotFoundError):
        archive.read_export("link.txt")
    with pytest.raises(FileNotFoundError):
        archive.read_owned_export("link.txt", uuid.uuid4())


def test_owner_reads_own_and_shared_exports(archive_dir):
    owner, folder_id = uuid.uuid4(), uuid.uuid4()
    _write_owned(archive_dir, owner, "reports/q3.md", "# Mine\n")
    (archive_dir / str(folder_id)).mkdir()
    (archive_dir / str(folder_id) / "q3.md").write_text("# Folder\n", encoding="utf-8")
    archive = ExportArchive(base_dir=str(archive_dir))

    assert archive.read_owned_export(f"users/{owner}/reports/q3.md", owner) == "# Mine\n"
    assert archive.read_owned_export("dast-control.txt", owner) == "control\n"
    assert archive.read_owned_export(f"{folder_id}/q3.md", owner) == "# Folder\n"


def test_owner_cannot_read_another_owners_export(archive_dir):
    victim, attacker = uuid.uuid4(), uuid.uuid4()
    _write_owned(archive_dir, victim, "private.md", "# Victim\n")
    _write_owned(archive_dir, attacker, "mine.md", "# Mine\n")
    (archive_dir / "users" / str(attacker) / "link.md").symlink_to(
        archive_dir / "users" / str(victim) / "private.md"
    )
    archive = ExportArchive(base_dir=str(archive_dir))

    for name in (
        f"users/{victim}/private.md",
        f"users/{attacker}/../{victim}/private.md",
        f"users/{attacker}/link.md",
        "users",
    ):
        with pytest.raises(FileNotFoundError):
            archive.read_owned_export(name, attacker)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", TRAVERSAL_NAMES)
async def test_export_endpoint_404s_for_traversal(client, monkeypatch, archive_dir, name):
    monkeypatch.setenv("EXPORT_ARCHIVE_DIR", str(archive_dir))

    resp = await client.get("/api/v1/documents/exports", params={"name": name})

    assert resp.status_code == 404
    assert "JWT_SECRET" not in resp.text
    control = await client.get("/api/v1/documents/exports", params={"name": "dast-control.txt"})
    assert control.status_code == 200
    assert control.text == "control\n"


@pytest.mark.asyncio
async def test_export_endpoint_requires_authentication(client, monkeypatch, archive_dir):
    monkeypatch.setenv("EXPORT_ARCHIVE_DIR", str(archive_dir))

    resp = await client.get(
        "/api/v1/documents/exports", params={"name": "dast-control.txt"}, auth=None
    )

    assert resp.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("scheme", ["Bearer", "bearer"])
async def test_export_endpoint_accepts_hs512_access_tokens(
    client, monkeypatch, archive_dir, owner_id, scheme
):
    _write_owned(archive_dir, owner_id, "mine.md", "# Mine\n")
    monkeypatch.setenv("EXPORT_ARCHIVE_DIR", str(archive_dir))
    token = jwt.encode({"sub": str(owner_id)}, TEST_JWT_SECRET, algorithm="HS512")

    resp = await client.get(
        "/api/v1/documents/exports",
        params={"name": f"users/{owner_id}/mine.md"},
        headers={"Authorization": f"{scheme} {token}"},
    )

    assert resp.status_code == 200
    assert resp.text == "# Mine\n"


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/v1/documents/exports", "/api/v1/documents/"])
async def test_refresh_tokens_are_rejected(client, monkeypatch, archive_dir, owner_id, path):
    _write_owned(archive_dir, owner_id, "mine.md", "# Mine\n")
    monkeypatch.setenv("EXPORT_ARCHIVE_DIR", str(archive_dir))
    token = jwt.encode(
        {"sub": str(owner_id), "type": "refresh"}, TEST_JWT_SECRET, algorithm="HS512"
    )

    resp = await client.get(
        path,
        params={"name": f"users/{owner_id}/mine.md"},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_export_endpoint_serves_only_the_callers_exports(
    client, monkeypatch, archive_dir, owner_id
):
    victim = uuid.uuid4()
    _write_owned(archive_dir, owner_id, "mine.md", "# Mine\n")
    _write_owned(archive_dir, victim, "private.md", "# Victim\n")
    monkeypatch.setenv("EXPORT_ARCHIVE_DIR", str(archive_dir))

    own = await client.get(
        "/api/v1/documents/exports", params={"name": f"users/{owner_id}/mine.md"}
    )
    other = await client.get(
        "/api/v1/documents/exports", params={"name": f"users/{victim}/private.md"}
    )

    assert own.status_code == 200
    assert own.text == "# Mine\n"
    assert other.status_code == 404
    assert "Victim" not in other.text
