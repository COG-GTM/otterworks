"""Tests for scripts/search_backfill.py (resume, retry, verify, dry run)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Self

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "search_backfill.py"
spec = importlib.util.spec_from_file_location("search_backfill", SCRIPT)
backfill = importlib.util.module_from_spec(spec)
sys.modules["search_backfill"] = backfill
spec.loader.exec_module(backfill)

OWNER_A = "owner-a"
OWNER_B = "owner-b"


class ListSource:
    """In-memory source ordered by id."""

    def __init__(self, items: list[dict[str, Any]]) -> None:
        self.items = sorted(items, key=lambda item: item["id"])
        self.fail_reads = 0

    def ids_by_owner(self) -> dict[str, set[str]]:
        owners: dict[str, set[str]] = {}
        for item in self.items:
            owners.setdefault(item["owner_id"], set()).add(item["id"])
        return owners

    def fetch_batch(self, after_id: str | None, batch_size: int) -> list[dict[str, Any]]:
        if self.fail_reads:
            self.fail_reads -= 1
            raise ConnectionError("source unavailable")
        rest = [i for i in self.items if after_id is None or i["id"] > after_id]
        return [dict(item) for item in rest[:batch_size]]


class FakeBackend:
    """Stores the last payload per id; can fail chosen calls."""

    name = "fake"

    def __init__(self) -> None:
        self.store: dict[str, dict[str, dict[str, Any]]] = {"document": {}, "file": {}}
        self.calls: list[tuple[str, str]] = []
        self.failures: dict[str, list[Exception]] = {}
        self.crash_after: int | None = None
        self.ready = 0

    def ensure_ready(self) -> None:
        self.ready += 1

    def _upsert(self, kind: str, payload: dict[str, Any]) -> None:
        if self.crash_after is not None and len(self.calls) >= self.crash_after:
            raise KeyboardInterrupt
        self.calls.append((kind, payload["id"]))
        pending = self.failures.get(payload["id"])
        if pending:
            raise pending.pop(0)
        self.store[kind][payload["id"]] = payload

    def index_document(self, document: dict[str, Any]) -> None:
        self._upsert("document", document)

    def index_file(self, file_data: dict[str, Any]) -> None:
        self._upsert("file", file_data)

    def parent_ids(self, doc_type: str, owner_id: str | None = None) -> set[str]:
        return {
            item_id
            for item_id, payload in self.store[doc_type].items()
            if owner_id is None or payload["owner_id"] == owner_id
        }


def _doc(n: int, owner: str) -> dict[str, Any]:
    return {
        "id": f"doc-{n:03d}", "title": f"Doc {n}", "content": f"body {n}", "owner_id": owner,
        "tags": [], "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }


def _file(n: int, owner: str) -> dict[str, Any]:
    return {
        "id": f"file-{n:03d}", "name": f"f{n}.txt", "mime_type": "text/plain", "owner_id": owner,
        "folder_id": None, "tags": [], "size": 10, "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }


@pytest.fixture()
def sources() -> dict[str, ListSource]:
    return {
        "document": ListSource([_doc(n, OWNER_A if n % 2 else OWNER_B) for n in range(10)]),
        "file": ListSource([_file(n, OWNER_A if n < 3 else OWNER_B) for n in range(5)]),
    }


@pytest.fixture()
def opts() -> Any:
    # workers=1 keeps call order deterministic; sleeps are recorded, not slept.
    sleeps: list[float] = []
    options = backfill.Options(
        batch_size=4, workers=1, rate=0, max_retries=3, sleep=sleeps.append
    )
    options.sleeps = sleeps
    return options


def _checkpoint(tmp_path: Path, restart: bool = False) -> Any:
    return backfill.Checkpoint.load(tmp_path / "checkpoint.json", "fake", restart=restart)


def test_full_run_indexes_everything_and_counts_per_owner(tmp_path, sources, opts):
    backend = FakeBackend()
    checkpoint = _checkpoint(tmp_path)

    stats = backfill.run_backfill(backend, sources, checkpoint, opts)

    assert stats.indexed == {"document": 10, "file": 5}
    assert len(backend.store["document"]) == 10
    assert len(backend.store["file"]) == 5
    saved = json.loads(checkpoint.path.read_text())
    assert saved["kinds"]["document"] == {
        "last_id": "doc-009", "indexed": 10, "complete": True,
        "per_owner": {OWNER_A: 5, OWNER_B: 5},
    }
    assert saved["kinds"]["file"]["per_owner"] == {OWNER_A: 3, OWNER_B: 2}


def test_resume_after_crash_skips_checkpointed_batches(tmp_path, sources, opts):
    backend = FakeBackend()
    backend.crash_after = 6  # dies in the second batch of documents

    with pytest.raises(KeyboardInterrupt):
        backfill.run_backfill(backend, sources, _checkpoint(tmp_path), opts)

    saved = json.loads((tmp_path / "checkpoint.json").read_text())
    assert saved["kinds"]["document"]["last_id"] == "doc-003"
    assert saved["kinds"]["document"]["indexed"] == 4
    assert saved["kinds"]["document"]["complete"] is False

    backend.crash_after = None
    backend.calls.clear()
    checkpoint = _checkpoint(tmp_path)
    assert checkpoint.resumed
    stats = backfill.run_backfill(backend, sources, checkpoint, opts)

    # Only the unfinished batch onward is replayed; the first batch is not re-sent.
    assert backend.calls[0] == ("document", "doc-004")
    assert ("document", "doc-003") not in backend.calls
    assert stats.indexed == {"document": 6, "file": 5}
    assert checkpoint.kinds["document"]["indexed"] == 10
    assert checkpoint.kinds["document"]["per_owner"] == {OWNER_A: 5, OWNER_B: 5}
    assert backend.parent_ids("document") == {f"doc-{n:03d}" for n in range(10)}
    assert backend.parent_ids("file") == {f"file-{n:03d}" for n in range(5)}


def test_rerun_after_completion_writes_nothing(tmp_path, sources, opts):
    backend = FakeBackend()
    backfill.run_backfill(backend, sources, _checkpoint(tmp_path), opts)
    backend.calls.clear()

    stats = backfill.run_backfill(backend, sources, _checkpoint(tmp_path), opts)

    assert backend.calls == []
    assert stats.indexed == {"document": 0, "file": 0}


def test_restart_reindexes_idempotently(tmp_path, sources, opts):
    backend = FakeBackend()
    backfill.run_backfill(backend, sources, _checkpoint(tmp_path), opts)
    before = {kind: dict(rows) for kind, rows in backend.store.items()}

    checkpoint = _checkpoint(tmp_path, restart=True)
    stats = backfill.run_backfill(backend, sources, checkpoint, opts)

    assert stats.indexed == {"document": 10, "file": 5}
    assert backend.store == before
    assert checkpoint.kinds["document"]["indexed"] == 10


def test_transient_failure_is_retried_with_backoff(tmp_path, sources, opts):
    backend = FakeBackend()
    backend.failures["doc-002"] = [TimeoutError("slow"), ConnectionError("reset")]

    stats = backfill.run_backfill(backend, sources, _checkpoint(tmp_path), opts)

    assert stats.retries == 2
    assert backend.calls.count(("document", "doc-002")) == 3
    assert "doc-002" in backend.store["document"]
    assert len(opts.sleeps) == 2
    assert 0.25 <= opts.sleeps[0] <= 0.5
    assert 0.5 <= opts.sleeps[1] <= 1.0


def test_transient_source_read_failure_is_retried(tmp_path, sources, opts):
    backend = FakeBackend()
    sources["document"].fail_reads = 2

    stats = backfill.run_backfill(backend, sources, _checkpoint(tmp_path), opts)

    assert stats.retries == 2
    assert len(backend.store["document"]) == 10


def test_retries_exhausted_fails_and_keeps_checkpoint_before_the_batch(tmp_path, sources, opts):
    backend = FakeBackend()
    backend.failures["doc-005"] = [ConnectionError("down")] * 10

    with pytest.raises(backfill.BackfillError, match="doc-005"):
        backfill.run_backfill(backend, sources, _checkpoint(tmp_path), opts)

    assert backend.calls.count(("document", "doc-005")) == opts.max_retries + 1
    saved = json.loads((tmp_path / "checkpoint.json").read_text())
    assert saved["kinds"]["document"]["last_id"] == "doc-003"


def test_non_retryable_error_is_not_retried(tmp_path, sources, opts):
    backend = FakeBackend()
    backend.failures["doc-000"] = [ValueError("bad payload")]

    with pytest.raises(ValueError):
        backfill.run_backfill(backend, sources, _checkpoint(tmp_path), opts)

    assert backend.calls.count(("document", "doc-000")) == 1
    assert opts.sleeps == []


def test_file_text_is_attached_to_file_payloads_only(tmp_path, sources, opts):
    backend = FakeBackend()
    seen: list[tuple[str, str, str]] = []

    def file_text(owner_id: str, file_id: str, mime_type: str | None) -> str:
        seen.append((owner_id, file_id, mime_type))
        return "" if file_id == "file-001" else f"text of {file_id}"

    stats = backfill.run_backfill(
        backend, sources, _checkpoint(tmp_path), opts, file_text=file_text
    )

    assert len(seen) == 5
    assert seen[0] == (OWNER_A, "file-000", "text/plain")
    assert backend.store["file"]["file-000"]["content_text"] == "text of file-000"
    assert "content_text" not in backend.store["file"]["file-001"]
    assert all("content_text" not in doc for doc in backend.store["document"].values())
    assert stats.files_with_text == 4


def test_verify_passes_when_backend_matches_source(tmp_path, sources, opts, capsys):
    backend = FakeBackend()
    backfill.run_backfill(backend, sources, _checkpoint(tmp_path), opts)

    report = backfill.verify(backend, backfill.source_ids(sources, opts), opts)

    assert report["ok"] is True
    assert report["kinds"]["document"]["total"] == {
        "source": 10, "backend": 10, "missing": [], "extra": [],
    }
    assert "VERIFY OK" in capsys.readouterr().out


def test_verify_lists_missing_and_extra_ids(tmp_path, sources, opts, capsys):
    backend = FakeBackend()
    backfill.run_backfill(backend, sources, _checkpoint(tmp_path), opts)
    del backend.store["document"]["doc-003"]
    backend.store["file"]["file-999"] = _file(999, "owner-gone")

    report = backfill.verify(backend, backfill.source_ids(sources, opts), opts)

    assert report["ok"] is False
    documents = report["kinds"]["document"]
    assert documents["total"]["missing"] == ["doc-003"]
    assert documents["owners"][OWNER_A]["missing"] == ["doc-003"]
    assert documents["owners"][OWNER_B]["missing"] == []
    # An id under an owner the source no longer has only shows in the total.
    assert report["kinds"]["file"]["total"]["extra"] == ["file-999"]
    out = capsys.readouterr().out
    assert "document ids missing in backend (1): doc-003" in out
    assert "file ids extra in backend (1): file-999" in out
    assert "VERIFY FAILED" in out


def test_verify_detects_id_indexed_under_wrong_owner(tmp_path, sources, opts):
    backend = FakeBackend()
    backfill.run_backfill(backend, sources, _checkpoint(tmp_path), opts)
    backend.store["document"]["doc-001"]["owner_id"] = OWNER_B

    report = backfill.verify(backend, backfill.source_ids(sources, opts), opts)

    assert report["ok"] is False
    assert report["kinds"]["document"]["total"]["missing"] == []
    assert report["kinds"]["document"]["owners"][OWNER_A]["missing"] == ["doc-001"]
    assert report["kinds"]["document"]["owners"][OWNER_B]["extra"] == ["doc-001"]


def _main(tmp_path: Path, backend: FakeBackend, sources: dict, *args: str) -> int:
    return backfill.main(
        ["--checkpoint", str(tmp_path / "cp.json"), "--rate", "0", "--workers", "1", *args],
        backend=backend, sources=sources, target="fake",
    )


def test_main_dry_run_reports_counts_without_writing(tmp_path, sources, capsys):
    backend = FakeBackend()

    assert _main(tmp_path, backend, sources, "--dry-run") == 0

    assert backend.calls == []
    assert backend.ready == 0
    assert not (tmp_path / "cp.json").exists()
    lines = capsys.readouterr().out.splitlines()
    assert any(line.split() == [OWNER_A, "5", "3"] for line in lines)
    assert any(line.split() == [OWNER_B, "5", "2"] for line in lines)
    assert any(line.split() == ["TOTAL", "10", "5"] for line in lines)


def test_main_run_then_verify_exit_codes(tmp_path, sources, capsys):
    backend = FakeBackend()

    assert _main(tmp_path, backend, sources) == 0
    assert backend.ready == 1
    lines = capsys.readouterr().out.splitlines()
    assert any(line.split() == ["TOTAL", "10", "10", "5", "5"] for line in lines)
    assert _main(tmp_path, backend, sources, "--verify") == 0

    del backend.store["file"]["file-004"]
    report_path = tmp_path / "verify.json"
    assert _main(tmp_path, backend, sources, "--verify", "--report", str(report_path)) == 1
    assert json.loads(report_path.read_text())["kinds"]["file"]["total"]["missing"] == ["file-004"]


def test_main_interrupted_run_resumes(tmp_path, sources, capsys):
    backend = FakeBackend()

    assert _main(tmp_path, backend, sources, "--batch-size", "4", "--max-items", "6") == 0
    assert len(backend.store["document"]) == 6
    assert "Stopped at --max-items" in capsys.readouterr().out

    assert _main(tmp_path, backend, sources, "--batch-size", "4") == 0
    assert "Resuming from the checkpoint" in capsys.readouterr().out
    assert len(backend.store["document"]) == 10
    assert len(backend.store["file"]) == 5
    # 6 in the first run, then the remaining 4 documents and 5 files: nothing sent twice.
    assert len(backend.calls) == 15


def test_main_fails_when_retries_are_exhausted(tmp_path, sources, capsys, monkeypatch):
    monkeypatch.setattr(backfill.time, "sleep", lambda _s: None)
    backend = FakeBackend()
    backend.failures["doc-000"] = [ConnectionError("down")] * 5

    assert _main(tmp_path, backend, sources, "--max-retries", "1") == 1
    assert "rerun to resume" in capsys.readouterr().err


def test_checkpoint_rejects_other_target_and_repo_paths(tmp_path):
    checkpoint = backfill.Checkpoint(tmp_path / "cp.json", "meili:a")
    checkpoint.save()

    with pytest.raises(SystemExit, match="belongs to target"):
        backfill.Checkpoint.load(tmp_path / "cp.json", "pinecone:b")
    with pytest.raises(SystemExit, match="inside the repository"):
        backfill._checkpoint_path(str(backfill.REPO_ROOT / "cp.json"), "meili:a")


def test_default_checkpoint_lives_under_search_demo_state(tmp_path, monkeypatch):
    monkeypatch.setenv("SEARCH_DEMO_STATE", str(tmp_path))

    path = backfill._checkpoint_path(None, "pinecone:ow-search/dev-backfill")

    assert path == (tmp_path / "backfill-checkpoint-pinecone-ow-search-dev-backfill.json").resolve()


def test_rate_limiter_spaces_calls():
    now = [0.0]
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    limiter = backfill.RateLimiter(10, clock=lambda: now[0], sleep=sleep)
    for _ in range(3):
        limiter.wait()

    assert sleeps == pytest.approx([0.1, 0.1])


class _Cursor:
    def __init__(self, rows: list[tuple]) -> None:
        self.rows = rows
        self.executed: list[tuple[str, tuple]] = []

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def execute(self, sql: str, params: tuple = ()) -> None:
        self.executed.append((sql, params))

    def fetchall(self) -> list[tuple]:
        return self.rows


class _Conn:
    def __init__(self, cursor: _Cursor) -> None:
        self._cursor = cursor

    def cursor(self) -> _Cursor:
        return self._cursor

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        return None


def test_postgres_source_maps_rows_and_pages_by_id():
    from datetime import UTC, datetime

    created = datetime(2026, 1, 2, 3, 4, 5, 678900, tzinfo=UTC)
    cursor = _Cursor([("d1", "Title", "Body", "o1", created, created)])
    source = backfill.PostgresDocumentSource("dsn", connect=lambda _dsn: _Conn(cursor))

    batch = source.fetch_batch("d0", 25)

    assert batch == [{
        "id": "d1", "title": "Title", "content": "Body", "owner_id": "o1", "tags": [],
        "created_at": "2026-01-02T03:04:05.678900+00:00",
        "updated_at": "2026-01-02T03:04:05.678900+00:00",
    }]
    sql, params = cursor.executed[0]
    assert "is_deleted = false" in sql and "ORDER BY documents.id" in sql
    assert params == ("d0", "d0", 25)


def test_dynamo_source_scans_all_pages_and_skips_trashed():
    def item(file_id: str, owner: str, trashed: bool = False) -> dict[str, Any]:
        return {
            "id": {"S": file_id}, "name": {"S": f"{file_id}.pdf"},
            "mime_type": {"S": "application/pdf"}, "owner_id": {"S": owner},
            "size_bytes": {"N": "184"}, "is_trashed": {"BOOL": trashed},
            "created_at": {"S": "2026-01-01T00:00:00+00:00"},
            "updated_at": {"S": "2026-01-02T00:00:00+00:00"},
        }

    class Client:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def scan(self, **kwargs: Any) -> dict[str, Any]:
            self.calls.append(kwargs)
            if "ExclusiveStartKey" not in kwargs:
                return {
                    "Items": [item("f2", "o1"), item("f9", "o1", trashed=True)],
                    "LastEvaluatedKey": {"id": {"S": "f9"}},
                }
            return {"Items": [item("f1", "o2")]}

    client = Client()
    source = backfill.DynamoFileSource("files-table", client=client)

    assert source.ids_by_owner() == {"o1": {"f2"}, "o2": {"f1"}}
    assert len(client.calls) == 2
    assert source.fetch_batch(None, 10)[0] == {
        "id": "f1", "name": "f1.pdf", "mime_type": "application/pdf", "owner_id": "o2",
        "folder_id": None, "tags": [], "size": 184,
        "created_at": "2026-01-01T00:00:00+00:00", "updated_at": "2026-01-02T00:00:00+00:00",
    }
    assert [f["id"] for f in source.fetch_batch("f1", 10)] == ["f2"]


def test_postgres_source_skips_templates():
    cursor = _Cursor([])
    source = backfill.PostgresDocumentSource("dsn", connect=lambda _dsn: _Conn(cursor))

    source.ids_by_owner()
    source.fetch_batch(None, 5)

    assert all("is_template = false" in sql for sql, _ in cursor.executed)


def test_dynamo_source_rescans_a_stale_snapshot():
    now = [0.0]
    trashed = [False]

    class Client:
        def scan(self, **_kwargs: Any) -> dict[str, Any]:
            return {"Items": [{
                "id": {"S": "f1"}, "owner_id": {"S": "o1"}, "is_trashed": {"BOOL": trashed[0]},
            }]}

    source = backfill.DynamoFileSource(
        "files-table", client=Client(), max_age=30, clock=lambda: now[0]
    )
    assert [item["id"] for item in source.fetch_batch(None, 10)] == ["f1"]

    trashed[0] = True
    now[0] = 10.0
    assert len(source.fetch_batch(None, 10)) == 1
    now[0] = 31.0
    assert source.fetch_batch(None, 10) == []


def test_interrupted_restart_does_not_resume_the_old_run(tmp_path, sources, opts):
    checkpoint = _checkpoint(tmp_path)
    backfill.run_backfill(FakeBackend(), sources, checkpoint, opts)
    assert checkpoint.kinds["document"]["complete"]

    _checkpoint(tmp_path, restart=True)  # stops before indexing anything

    resumed = _checkpoint(tmp_path)
    assert resumed.kinds["document"] == backfill._empty_kind()
    assert resumed.kinds["file"] == backfill._empty_kind()


def test_checkpoint_rejects_other_sources_and_is_private(tmp_path):
    path = tmp_path / "cp.json"
    backfill.Checkpoint.load(path, "fake", source="postgres:a").save()

    assert path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(SystemExit, match="written for sources"):
        backfill.Checkpoint.load(path, "fake", source="postgres:b")
    backfill.Checkpoint.load(path, "fake", restart=True, source="postgres:b")


def test_checkpoint_is_not_resumed_after_file_content_is_enabled(tmp_path, sources):
    backend = FakeBackend()

    def run(file_text: Any) -> int:
        return backfill.main(
            ["--checkpoint", str(tmp_path / "cp.json"), "--rate", "0"],
            backend=backend, sources=sources, target="fake", file_text=file_text,
        )

    assert run(None) == 0
    with pytest.raises(SystemExit, match="written for sources"):
        run(lambda *_: "body")


def test_env_dsn_quotes_values_with_spaces_and_quotes(monkeypatch):
    monkeypatch.delenv("BACKFILL_POSTGRES_DSN", raising=False)
    for key, value in {
        "POSTGRES_HOST": "db", "POSTGRES_PORT": "5432", "POSTGRES_USER": "ow",
        "POSTGRES_DB": "ow", "POSTGRES_PASSWORD": "pa ss'w\\rd dbname=x",
    }.items():
        monkeypatch.setenv(key, value)

    dsn = backfill._postgres_dsn(None)

    assert dsn == (
        "host='db' port='5432' dbname='ow' user='ow' password='pa ss\\'w\\\\rd dbname=x'"
    )
    conninfo = pytest.importorskip("psycopg.conninfo")
    parsed = conninfo.conninfo_to_dict(dsn)
    assert parsed["password"] == "pa ss'w\\rd dbname=x"
    assert parsed["dbname"] == "ow"


def test_urls_in_labels_lose_their_credentials():
    assert backfill._without_userinfo("https://ops:s3cr@t@meili.example:7700/x?y=1") == (
        "https://meili.example:7700/x?y=1"
    )
    assert backfill._without_userinfo("http://localhost:7700") == "http://localhost:7700"
    label = backfill._source_label(
        "dsn", "files", "http://key:secret@localstack:4566", parse=lambda _d: {}, region="r"
    )
    assert label == "postgres:|dynamodb:files@http://localstack:4566/r"


def test_transient_file_text_failure_is_retried(tmp_path, sources, opts):
    backend = FakeBackend()
    failures = [ConnectionError("s3 reset")]

    def file_text(_owner: str, file_id: str, _mime: str | None) -> str:
        if failures:
            raise failures.pop()
        return f"body of {file_id}"

    stats = backfill.run_backfill(
        backend, sources, _checkpoint(tmp_path), opts, file_text=file_text
    )

    assert stats.retries == 1
    assert all(
        payload["content_text"] == f"body of {file_id}"
        for file_id, payload in backend.store["file"].items()
    )


def test_private_write_refuses_symlinks_and_tightens_existing_files(tmp_path):
    existing = tmp_path / "report.json"
    existing.write_text("old contents, longer than the new ones")
    existing.chmod(0o644)

    backfill._write_private(existing, "new")

    assert existing.read_text() == "new"
    assert existing.stat().st_mode & 0o777 == 0o600

    target = tmp_path / "elsewhere"
    link = tmp_path / "link.json"
    link.symlink_to(target)
    with pytest.raises(OSError):
        backfill._write_private(link, "secret")
    assert not target.exists()


def test_source_label_omits_the_password():
    parsed = {
        "host": "db", "dbname": "ow", "user": "ow", "password": "hunter2",
        "sslpassword": "hunter3", "passfile": "/p", "hostaddr": "10.0.0.2", "port": None,
    }

    label = backfill._source_label(
        "dsn", "files", "http://localhost:4566", parse=lambda _d: parsed, region="us-east-1"
    )

    assert label == (
        "postgres:dbname=ow host=db hostaddr=10.0.0.2 user=ow"
        "|dynamodb:files@http://localhost:4566/us-east-1"
    )


@pytest.mark.parametrize(
    "dsn",
    [
        "host=db password='hun\\'ter2 x' dbname=ow user=ow",
        "postgresql://ow:hunter2@db/ow",
        "postgresql://db/?user=ow&password=hunter2&dbname=ow",
    ],
)
def test_source_label_parses_quoted_and_uri_dsns(dsn):
    pytest.importorskip("psycopg")

    assert backfill._source_label(dsn, "files", "", region="eu-west-1") == (
        "postgres:dbname=ow host=db user=ow|dynamodb:files@aws/eu-west-1"
    )


def test_files_table_defaults_to_the_file_service_setting(monkeypatch):
    monkeypatch.delenv("FILE_METADATA_TABLE", raising=False)
    monkeypatch.setenv("DYNAMODB_TABLE", "tenant-files")

    assert backfill.parse_args([]).files_table == "tenant-files"


class _Dual:
    name = "dual"

    def __init__(self, primary: FakeBackend, secondary: FakeBackend) -> None:
        self.primary = primary
        self.secondary = secondary

    def parent_ids(self, doc_type: str, owner_id: str | None = None) -> set[str]:
        return self.primary.parent_ids(doc_type, owner_id)

    def close(self) -> None:
        return None


def test_dual_backfill_fails_when_the_secondary_rejects_a_write(tmp_path, sources, monkeypatch):
    monkeypatch.setattr(backfill.time, "sleep", lambda _s: None)
    primary, secondary = FakeBackend(), FakeBackend()
    secondary.failures["doc-001"] = [ConnectionError("down")] * 5

    assert _main(tmp_path, _Dual(primary, secondary), sources, "--max-retries", "1") == 1
    assert "doc-001" not in secondary.store["document"]


def test_dual_verify_checks_both_stores(tmp_path, sources, capsys):
    primary, secondary = FakeBackend(), FakeBackend()
    dual = _Dual(primary, secondary)
    assert _main(tmp_path, dual, sources) == 0
    assert _main(tmp_path, dual, sources, "--verify") == 0

    secondary.store["file"].pop(next(iter(secondary.store["file"])))

    assert _main(tmp_path, dual, sources, "--verify") == 1
