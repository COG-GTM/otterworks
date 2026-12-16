#!/usr/bin/env python3
"""Backfill the search backend from the sources of truth (RP-106).

Reads every document from document-service's Postgres table ``documents`` and
every file from file-service's DynamoDB table ``otterworks-file-metadata``
(file body text via ``FileTextSource``), for all owners, and upserts them
through a ``SearchBackend``.

The stores are read directly rather than through the list APIs because those
are scoped to the calling user (``X-User-ID``), so they cannot enumerate
owners, and they page at 100 rows per request.

Modes:
  (default)   upsert everything; resumable from the checkpoint file
  --dry-run   read the sources and print counts; nothing is written
  --verify    compare source ids with ``backend.parent_ids`` per owner and in
              total; exit 1 on any missing or extra id

Run with the search-service requirements installed plus a Postgres driver
(``psycopg`` or ``psycopg2``). ``--help`` lists the options and the
environment variables they default to.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import random
import signal
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit, urlunsplit

REPO_ROOT = Path(__file__).resolve().parent.parent
SEARCH_SERVICE_DIR = Path(
    os.getenv("SEARCH_SERVICE_DIR") or REPO_ROOT / "services" / "search-service"
)
if str(SEARCH_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(SEARCH_SERVICE_DIR))

KINDS = ("document", "file")
BACKENDS = ("pinecone", "meili", "dual")
CHECKPOINT_VERSION = 1
DEFAULT_STATE_DIR = "~/search-demo/state"
# Programming or validation errors: retrying cannot help.
NON_RETRYABLE = (ValueError, TypeError, KeyError, AttributeError, NotImplementedError)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130


class BackfillError(RuntimeError):
    """An item could not be indexed after all retries."""


class Source(Protocol):
    """A source of truth for one kind of parent (documents or files)."""

    def ids_by_owner(self) -> dict[str, set[str]]:
        """Every live id, grouped by owner."""

    def fetch_batch(self, after_id: str | None, batch_size: int) -> list[dict[str, Any]]:
        """Return up to ``batch_size`` indexer payloads with id > ``after_id``, in id order."""


# --------------------------------------------------------------------------- sources


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


NO_DRIVER = (
    "search_backfill needs a Postgres driver: pip install 'psycopg[binary]' "
    "(or psycopg2-binary)"
)


def _pg_connect(dsn: str) -> Any:
    try:
        import psycopg

        return psycopg.connect(dsn)
    except ImportError:
        pass
    try:
        import psycopg2
    except ImportError as exc:
        raise SystemExit(NO_DRIVER) from exc
    return psycopg2.connect(dsn)


class PostgresDocumentSource:
    """Rows of document-service's ``documents`` table that its list API returns."""

    LIVE = "is_deleted = false AND is_template = false"

    def __init__(self, dsn: str, connect: Callable[[str], Any] = _pg_connect) -> None:
        self._dsn = dsn
        self._connect = connect
        self._conn: Any = None

    def _query(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        if self._conn is None:
            self._conn = self._connect(self._dsn)
        try:
            with self._conn.cursor() as cursor:
                cursor.execute(sql, params)
                rows = cursor.fetchall()
            self._conn.rollback()
            return rows
        except Exception:
            # Drop the connection so a retry reconnects.
            try:
                self._conn.close()
            finally:
                self._conn = None
            raise

    def ids_by_owner(self) -> dict[str, set[str]]:
        owners: dict[str, set[str]] = {}
        for doc_id, owner_id in self._query(
            f"SELECT id::text, owner_id::text FROM documents WHERE {self.LIVE}"
        ):
            owners.setdefault(owner_id, set()).add(doc_id)
        return owners

    def fetch_batch(self, after_id: str | None, batch_size: int) -> list[dict[str, Any]]:
        rows = self._query(
            "SELECT id::text, title, content, owner_id::text, created_at, updated_at "
            f"FROM documents WHERE {self.LIVE} "
            "AND (%s::uuid IS NULL OR id > %s::uuid) ORDER BY documents.id LIMIT %s",
            (after_id, after_id, batch_size),
        )
        return [
            {
                "id": row[0],
                "title": row[1],
                "content": row[2] or "",
                "owner_id": row[3],
                "tags": [],
                "created_at": _iso(row[4]),
                "updated_at": _iso(row[5]),
            }
            for row in rows
        ]


class DynamoFileSource:
    """Live items (``is_trashed`` not true) of file-service's metadata table.

    The table is keyed by ``id`` only, so a scan is the one way to see every
    owner. Metadata items are small; they are held in memory and sorted by id
    to give the checkpoint a stable order. The scan is repeated once it is
    older than ``max_age`` seconds, so a file trashed during a long run is not
    re-indexed from a stale snapshot.
    """

    def __init__(
        self,
        table: str,
        region: str = "us-east-1",
        endpoint_url: str = "",
        client: Any | None = None,
        max_age: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.table = table
        self._max_age = max_age
        self._clock = clock
        self._loaded_at = 0.0
        self._region = region
        self._endpoint_url = endpoint_url
        self._client = client
        self._items: list[dict[str, Any]] | None = None

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3

            kwargs: dict[str, Any] = {"region_name": self._region}
            if self._endpoint_url:
                kwargs["endpoint_url"] = self._endpoint_url
            self._client = boto3.client("dynamodb", **kwargs)
        return self._client

    @staticmethod
    def _plain(item: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, typed in item.items():
            if "S" in typed:
                out[key] = typed["S"]
            elif "N" in typed:
                out[key] = int(float(typed["N"]))
            elif "BOOL" in typed:
                out[key] = typed["BOOL"]
            elif "L" in typed:
                out[key] = [v.get("S") for v in typed["L"] if "S" in v]
            elif "SS" in typed:
                out[key] = list(typed["SS"])
        return out

    def _load(self) -> list[dict[str, Any]]:
        if self._items is None or self._clock() - self._loaded_at > self._max_age:
            items: list[dict[str, Any]] = []
            kwargs: dict[str, Any] = {"TableName": self.table, "ConsistentRead": True}
            while True:
                page = self.client.scan(**kwargs)
                for raw in page.get("Items", []):
                    item = self._plain(raw)
                    if item.get("id") and not item.get("is_trashed"):
                        items.append(item)
                if not page.get("LastEvaluatedKey"):
                    break
                kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
            self._items = sorted(items, key=lambda item: item["id"])
            self._loaded_at = self._clock()
        return self._items

    def ids_by_owner(self) -> dict[str, set[str]]:
        owners: dict[str, set[str]] = {}
        for item in self._load():
            owners.setdefault(str(item.get("owner_id") or ""), set()).add(item["id"])
        return owners

    def fetch_batch(self, after_id: str | None, batch_size: int) -> list[dict[str, Any]]:
        items = [i for i in self._load() if after_id is None or i["id"] > after_id]
        return [
            {
                "id": item["id"],
                "name": item.get("name", ""),
                "mime_type": item.get("mime_type", ""),
                "owner_id": str(item.get("owner_id") or ""),
                "folder_id": item.get("folder_id"),
                "tags": item.get("tags") or [],
                "size": item.get("size_bytes", 0),
                "created_at": item.get("created_at"),
                "updated_at": item.get("updated_at"),
            }
            for item in items[:batch_size]
        ]


# ------------------------------------------------------------------------ checkpoint


def _write_private(path: Path, text: str) -> None:
    """Write a file only its owner can read (ids and owner ids are in it)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as handle:
        os.fchmod(fd, 0o600)
        handle.truncate()
        handle.write(text)


def _empty_kind() -> dict[str, Any]:
    return {"last_id": None, "indexed": 0, "complete": False, "per_owner": {}}


class Checkpoint:
    """Progress per kind, rewritten atomically after every batch."""

    def __init__(self, path: Path, target: str, source: str = "") -> None:
        self.path = path
        self.target = target
        self.source = source
        self.kinds: dict[str, dict[str, Any]] = {kind: _empty_kind() for kind in KINDS}
        self.started_at = datetime.now(UTC).isoformat()

    @classmethod
    def load(
        cls, path: Path, target: str, restart: bool = False, source: str = ""
    ) -> Checkpoint:
        checkpoint = cls(path, target, source)
        if restart:
            # Persist the reset now, so an interrupted restart cannot resume the old run.
            checkpoint.save()
            return checkpoint
        if not path.exists():
            return checkpoint
        data = json.loads(path.read_text())
        if data.get("version") != CHECKPOINT_VERSION:
            raise SystemExit(f"{path}: unsupported checkpoint version; rerun with --restart")
        if data.get("target") != target:
            raise SystemExit(
                f"{path} belongs to target {data.get('target')!r}, not {target!r}; "
                "pass --checkpoint for a different file or --restart to overwrite it"
            )
        if data.get("source", "") != source:
            raise SystemExit(
                f"{path} was written for sources {data.get('source')!r}, not {source!r}; "
                "pass --checkpoint for a different file or --restart to overwrite it"
            )
        checkpoint.started_at = data.get("started_at", checkpoint.started_at)
        for kind in KINDS:
            checkpoint.kinds[kind] = {**_empty_kind(), **data.get("kinds", {}).get(kind, {})}
        return checkpoint

    @property
    def resumed(self) -> bool:
        return any(state["last_id"] or state["complete"] for state in self.kinds.values())

    def advance(self, kind: str, batch: list[dict[str, Any]]) -> None:
        state = self.kinds[kind]
        state["last_id"] = batch[-1]["id"]
        state["indexed"] += len(batch)
        for item in batch:
            owner = str(item.get("owner_id") or "")
            state["per_owner"][owner] = state["per_owner"].get(owner, 0) + 1
        self.save()

    def complete(self, kind: str) -> None:
        self.kinds[kind]["complete"] = True
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        _write_private(
            tmp,
            json.dumps(
                {
                    "version": CHECKPOINT_VERSION,
                    "target": self.target,
                    "source": self.source,
                    "started_at": self.started_at,
                    "updated_at": datetime.now(UTC).isoformat(),
                    "kinds": self.kinds,
                },
                indent=2,
            ),
        )
        os.replace(tmp, self.path)


# ---------------------------------------------------------------- rate limit + retry


class RateLimiter:
    """Spaces calls ``1/rate`` seconds apart across threads. ``rate <= 0`` disables it."""

    def __init__(
        self,
        rate: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.interval = 1.0 / rate if rate > 0 else 0.0
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        if not self.interval:
            return
        with self._lock:
            now = self._clock()
            slot = max(now, self._next)
            self._next = slot + self.interval
        if slot > now:
            self._sleep(slot - now)


@dataclass
class Options:
    batch_size: int = 50
    workers: int = 4
    rate: float = 20.0
    max_retries: int = 5
    backoff_base: float = 0.5
    backoff_max: float = 30.0
    max_items: int | None = None
    sleep: Callable[[float], None] = time.sleep


@dataclass
class RunStats:
    indexed: dict[str, int] = field(default_factory=lambda: dict.fromkeys(KINDS, 0))
    retries: int = 0
    files_with_text: int = 0
    stopped_early: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add_retry(self) -> None:
        with self._lock:
            self.retries += 1

    def add_file_text(self) -> None:
        with self._lock:
            self.files_with_text += 1


def call_with_retry(
    fn: Callable[[], Any], opts: Options, label: str, stats: RunStats | None = None
) -> Any:
    """Call ``fn``; retry transient failures with capped exponential backoff and jitter."""
    attempt = 0
    while True:
        try:
            return fn()
        except NON_RETRYABLE:
            raise
        except Exception as exc:
            attempt += 1
            if attempt > opts.max_retries:
                raise BackfillError(
                    f"{label} failed after {opts.max_retries} retries: {exc!r}"
                ) from exc
            if stats is not None:
                stats.add_retry()
            delay = min(opts.backoff_max, opts.backoff_base * 2 ** (attempt - 1))
            delay *= 0.5 + random.random() / 2
            print(f"  retry {attempt}/{opts.max_retries} for {label} in {delay:.1f}s: {exc!r}")
            opts.sleep(delay)


# -------------------------------------------------------------------------- backfill


FileText = Callable[[str, str, str | None], str]


def run_backfill(
    backend: Any,
    sources: dict[str, Source],
    checkpoint: Checkpoint,
    opts: Options,
    file_text: FileText | None = None,
) -> RunStats:
    """Upsert every source row. The checkpoint advances only after a whole batch succeeded."""
    stats = RunStats()
    limiter = RateLimiter(opts.rate, sleep=opts.sleep)

    def index_one(kind: str, item: dict[str, Any]) -> None:
        payload = dict(item)
        if kind == "file" and file_text is not None:
            text = call_with_retry(
                lambda: file_text(payload["owner_id"], payload["id"], payload.get("mime_type")),
                opts,
                f"read file text {payload['id']}",
                stats,
            )
            if text:
                payload["content_text"] = text
                stats.add_file_text()
        upsert = backend.index_document if kind == "document" else backend.index_file

        def attempt() -> None:
            limiter.wait()
            upsert(payload)

        call_with_retry(attempt, opts, f"{kind} {payload['id']}", stats)

    done = 0
    with ThreadPoolExecutor(max_workers=max(1, opts.workers)) as pool:
        for kind in KINDS:
            state = checkpoint.kinds[kind]
            if state["complete"]:
                print(f"{kind}s: already complete in checkpoint ({state['indexed']} indexed)")
                continue
            if state["last_id"]:
                print(f"{kind}s: resuming after id {state['last_id']} ({state['indexed']} done)")
            source = sources[kind]
            while True:
                batch = call_with_retry(
                    lambda s=source, c=state["last_id"]: s.fetch_batch(c, opts.batch_size),
                    opts, f"read {kind} batch", stats,
                )
                if not batch:
                    break
                if opts.max_items is not None:
                    batch = batch[: max(0, opts.max_items - done)]
                    if not batch:
                        stats.stopped_early = True
                        return stats
                for future in [pool.submit(index_one, kind, item) for item in batch]:
                    future.result()
                checkpoint.advance(kind, batch)
                stats.indexed[kind] += len(batch)
                done += len(batch)
                print(f"{kind}s: {state['indexed']} indexed (last id {state['last_id']})")
            checkpoint.complete(kind)
    return stats


class StrictWrites:
    """Write to every store and raise if any of them fails.

    ``DualBackend`` logs and swallows secondary failures, which suits live
    traffic but would let a backfill checkpoint rows the secondary never got.
    """

    def __init__(self, stores: list[Any]) -> None:
        self.stores = stores

    def ensure_ready(self) -> None:
        for store in self.stores:
            store.ensure_ready()

    def index_document(self, document: dict[str, Any]) -> None:
        for store in self.stores:
            store.index_document(document)

    def index_file(self, file_data: dict[str, Any]) -> None:
        for store in self.stores:
            store.index_file(file_data)


def stores_of(backend: Any) -> list[Any]:
    """The concrete stores behind ``backend``: both sides of a dual backend."""
    primary = getattr(backend, "primary", None)
    secondary = getattr(backend, "secondary", None)
    if primary is not None and secondary is not None:
        return [*stores_of(primary), *stores_of(secondary)]
    return [backend]


# --------------------------------------------------------------------- report/verify


def _fmt_table(header: list[str], rows: list[list[Any]]) -> str:
    table = [header, *[[str(cell) for cell in row] for row in rows]]
    widths = [max(len(row[i]) for row in table) for i in range(len(header))]
    return "\n".join("  ".join(cell.ljust(w) for cell, w in zip(row, widths)) for row in table)


def source_ids(sources: dict[str, Source], opts: Options) -> dict[str, dict[str, set[str]]]:
    return {
        kind: call_with_retry(sources[kind].ids_by_owner, opts, f"read {kind} ids")
        for kind in KINDS
    }


def print_counts(
    ids: dict[str, dict[str, set[str]]], checkpoint: Checkpoint | None = None
) -> bool:
    """Print per-owner and total counts. Returns False when indexed != source anywhere."""
    owners = sorted({owner for kind in KINDS for owner in ids[kind]})
    header = ["owner_id", "documents", "files"]
    if checkpoint is not None:
        header = ["owner_id", "docs_source", "docs_indexed", "files_source", "files_indexed"]
        owners = sorted(
            set(owners) | {o for kind in KINDS for o in checkpoint.kinds[kind]["per_owner"]}
        )
    rows: list[list[Any]] = []
    totals = [0] * (len(header) - 1)
    for owner in owners:
        cells: list[int] = []
        for kind in KINDS:
            cells.append(len(ids[kind].get(owner, ())))
            if checkpoint is not None:
                cells.append(checkpoint.kinds[kind]["per_owner"].get(owner, 0))
        rows.append([owner or "(none)", *cells])
        totals = [total + cell for total, cell in zip(totals, cells)]
    rows.append(["TOTAL", *totals])
    print(_fmt_table(header, rows))
    if checkpoint is None:
        return True
    return all(row[1] == row[2] and row[3] == row[4] for row in rows)


def verify(
    backend: Any, ids: dict[str, dict[str, set[str]]], opts: Options, max_list: int = 50
) -> dict[str, Any]:
    """Compare source ids with the backend's, per owner and in total."""
    report: dict[str, Any] = {"ok": True, "kinds": {}}
    rows: list[list[Any]] = []

    def diff(kind: str, owner: str | None, expected: set[str]) -> dict[str, Any]:
        label = f"parent_ids({kind}, {owner or 'all owners'})"
        actual = {
            str(i)
            for i in call_with_retry(lambda: backend.parent_ids(kind, owner_id=owner), opts, label)
        }
        entry = {
            "source": len(expected),
            "backend": len(actual),
            "missing": sorted(expected - actual),
            "extra": sorted(actual - expected),
        }
        ok = not entry["missing"] and not entry["extra"]
        rows.append([
            kind, owner or "TOTAL", entry["source"], entry["backend"],
            len(entry["missing"]), len(entry["extra"]), "ok" if ok else "MISMATCH",
        ])
        report["ok"] = report["ok"] and ok
        return entry

    for kind in KINDS:
        by_owner = ids[kind]
        report["kinds"][kind] = {
            "owners": {owner: diff(kind, owner, by_owner[owner]) for owner in sorted(by_owner)},
            "total": diff(kind, None, set().union(*by_owner.values())),
        }
    print(_fmt_table(["kind", "owner_id", "source", "backend", "missing", "extra", "status"], rows))
    for kind in KINDS:
        total = report["kinds"][kind]["total"]
        for name in ("missing", "extra"):
            found = total[name]
            if found:
                shown = ", ".join(found[:max_list])
                more = f" ... and {len(found) - max_list} more" if len(found) > max_list else ""
                print(f"{kind} ids {name} in backend ({len(found)}): {shown}{more}")
    print("VERIFY OK" if report["ok"] else "VERIFY FAILED")
    return report


# ------------------------------------------------------------------------------- cli


def _postgres_dsn(explicit: str | None) -> str:
    if explicit:
        return explicit
    env = os.getenv("BACKFILL_POSTGRES_DSN")
    if env:
        return env
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    user = os.getenv("POSTGRES_USER", "otterworks")
    name = os.getenv("POSTGRES_DB", "otterworks")
    settings = {"host": host, "port": port, "dbname": name, "user": user}
    password = os.getenv("POSTGRES_PASSWORD")
    if password:
        settings["password"] = password
    return " ".join(f"{key}={_dsn_quote(value)}" for key, value in settings.items())


def _dsn_quote(value: str) -> str:
    """Quote a libpq keyword value so spaces, quotes and backslashes survive."""
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def _parse_dsn(dsn: str) -> dict[str, Any]:
    """Split a keyword or URI connection string with the driver's own parser."""
    try:
        from psycopg.conninfo import conninfo_to_dict

        return conninfo_to_dict(dsn)
    except ImportError:
        pass
    try:
        from psycopg2.extensions import parse_dsn
    except ImportError as exc:
        raise SystemExit(NO_DRIVER) from exc
    return parse_dsn(dsn)


def _source_label(
    dsn: str,
    table: str,
    endpoint_url: str,
    parse: Callable[[str], dict[str, Any]] = _parse_dsn,
    region: str = "",
) -> str:
    """Identify the sources in the checkpoint by every connection setting but secrets."""
    database = " ".join(
        f"{key}={value}"
        for key, value in sorted(parse(dsn).items())
        if value not in (None, "") and "pass" not in key
    )
    endpoint = _without_userinfo(endpoint_url) or "aws"
    return f"postgres:{database}|dynamodb:{table}@{endpoint}/{region}"


def _without_userinfo(url: str) -> str:
    """Drop ``user:password@`` from a URL before it is printed or checkpointed."""
    parts = urlsplit(url)
    if "@" not in parts.netloc:
        return url
    return urlunsplit(parts._replace(netloc=parts.netloc.rsplit("@", 1)[1]))


def _build_backend(name: str) -> tuple[Any, str, Any]:
    """Return ``(backend, checkpoint target, AppConfig)`` for ``--backend``."""
    from app.config import AppConfig, SearchConfig
    from app.services.backends import build_backend

    config = AppConfig(search=SearchConfig(backend=name, shadow=False))
    meili = (
        f"meili:{_without_userinfo(config.meilisearch.url)}"
        f"/{config.meilisearch.documents_index}"
        f"+{config.meilisearch.files_index}"
    )
    pinecone = f"pinecone:{config.pinecone.index_name}/{config.pinecone.namespace}"
    target = {"meili": meili, "pinecone": pinecone, "dual": f"{meili}|{pinecone}"}[name]
    return build_backend(config), target, config


def _checkpoint_path(explicit: str | None, target: str) -> Path:
    if explicit:
        path = Path(explicit).expanduser()
    else:
        state = Path(os.getenv("SEARCH_DEMO_STATE") or DEFAULT_STATE_DIR).expanduser()
        slug = "".join(c if c.isalnum() else "-" for c in target).strip("-")
        path = state / f"backfill-checkpoint-{slug}.json"
    path = path.resolve()
    if path.is_relative_to(REPO_ROOT):
        raise SystemExit(f"checkpoint {path} is inside the repository; choose a path outside it")
    return path


def _quiet_logs() -> None:
    try:
        import structlog

        structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(logging.WARNING))
    except ImportError:
        pass


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument(
        "--backend", choices=BACKENDS, default="pinecone",
        help="backend built by build_backend (default: pinecone)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="report source counts only")
    mode.add_argument("--verify", action="store_true", help="compare source ids with the backend")
    parser.add_argument(
        "--checkpoint",
        help="checkpoint file (default: $SEARCH_DEMO_STATE/backfill-checkpoint-<target>.json)",
    )
    parser.add_argument("--restart", action="store_true", help="ignore an existing checkpoint")
    parser.add_argument("--batch-size", type=int, default=50, help="items per checkpointed batch")
    parser.add_argument("--workers", type=int, default=4, help="concurrent upserts in a batch")
    parser.add_argument("--rate", type=float, default=20.0, help="max upserts per second (0 = off)")
    parser.add_argument("--max-retries", type=int, default=5, help="retries per item")
    parser.add_argument("--max-items", type=int, help="stop after this many items (for testing)")
    parser.add_argument(
        "--file-content", choices=("auto", "on", "off"), default="auto",
        help="index file body text from S3; auto = on unless the backend is meili",
    )
    parser.add_argument("--postgres-dsn", help="default: $BACKFILL_POSTGRES_DSN or POSTGRES_* env")
    parser.add_argument(
        "--files-table",
        default=os.getenv("FILE_METADATA_TABLE")
        or os.getenv("DYNAMODB_TABLE")
        or "otterworks-file-metadata",
        help="default: $FILE_METADATA_TABLE, then file-service's $DYNAMODB_TABLE",
    )
    parser.add_argument("--report", help="write the --verify report as JSON to this path")
    parser.add_argument("--max-list", type=int, default=50, help="ids to print per mismatch list")
    args = parser.parse_args(argv)
    if args.batch_size < 1 or args.workers < 1 or args.max_retries < 0:
        parser.error("--batch-size and --workers must be >= 1, --max-retries >= 0")
    return args


# A bulk load does not need each write to be searchable before the next one.
os.environ.setdefault("PINECONE_WRITE_WAIT_SECONDS", "0")

def main(
    argv: list[str] | None = None,
    *,
    backend: Any | None = None,
    sources: dict[str, Source] | None = None,
    file_text: FileText | None = None,
    target: str | None = None,
) -> int:
    """Entry point. ``backend``, ``sources``, ``file_text`` and ``target`` are test seams."""
    args = parse_args(argv)
    opts = Options(
        batch_size=args.batch_size, workers=args.workers, rate=args.rate,
        max_retries=args.max_retries, max_items=args.max_items,
    )
    _quiet_logs()

    source_label = ""
    if sources is None:
        dsn = _postgres_dsn(args.postgres_dsn)
        endpoint_url = os.getenv("AWS_ENDPOINT_URL", "")
        region = os.getenv("AWS_REGION", "us-east-1")
        source_label = _source_label(dsn, args.files_table, endpoint_url, region=region)
        sources = {
            "document": PostgresDocumentSource(dsn),
            "file": DynamoFileSource(
                args.files_table,
                region=region,
                endpoint_url=endpoint_url,
            ),
        }

    try:
        ids = source_ids(sources, opts)
        if args.dry_run:
            print("Source counts (dry run, nothing written):")
            print_counts(ids)
            return EXIT_OK

        if backend is None:
            backend, target, config = _build_backend(args.backend)
            use_text = args.file_content == "on" or (
                args.file_content == "auto" and args.backend != "meili"
            )
            if use_text and file_text is None:
                from app.services.file_source import FileTextSource

                _source = FileTextSource(config.files)

                def file_text(owner_id: str, file_id: str, mime_type: str | None) -> str:
                    return _source.fetch_text(owner_id, file_id, mime_type, strict=True)
            elif not use_text:
                file_text = None
        target = target or getattr(backend, "name", "backend")

        if args.verify:
            stores = stores_of(backend)
            reports = []
            for store in stores:
                label = target if len(stores) == 1 else f"{target} [{store.name}]"
                print(f"Verifying {label} against the sources:")
                reports.append(verify(store, ids, opts, max_list=args.max_list))
            report = reports[0] if len(stores) == 1 else {
                "ok": all(r["ok"] for r in reports),
                "stores": {store.name: r for store, r in zip(stores, reports)},
            }
            if args.report:
                _write_private(Path(args.report).expanduser(), json.dumps(report, indent=2))
            return EXIT_OK if report["ok"] else EXIT_FAILED

        checkpoint = Checkpoint.load(
            _checkpoint_path(args.checkpoint, target), target,
            restart=args.restart,
            source=f"{source_label}|file-content:{'on' if file_text else 'off'}",
        )
        print(f"Backfilling {target}; checkpoint {checkpoint.path}")
        if checkpoint.resumed:
            print("Resuming from the checkpoint (--restart starts over).")
        writer = StrictWrites(stores_of(backend))
        call_with_retry(writer.ensure_ready, opts, "ensure_ready")
        stats = run_backfill(writer, sources, checkpoint, opts, file_text=file_text)
        print(
            f"This run: {stats.indexed['document']} documents, {stats.indexed['file']} files "
            f"upserted, {stats.files_with_text} files with body text, {stats.retries} retries."
        )
        print("Indexed (all runs of this checkpoint) against the source:")
        matched = print_counts(ids, checkpoint)
        if stats.stopped_early:
            print("Stopped at --max-items; rerun to continue.")
            return EXIT_OK
        if not matched:
            print(
                "Indexed counts differ from the source (rows changed since the checkpoint "
                "started). Run --verify, then --restart if ids are missing."
            )
            return EXIT_FAILED
        print("Backfill complete. Run --verify to compare ids with the backend.")
        return EXIT_OK
    except BackfillError as exc:
        print(f"FAILED: {exc}\nProgress is checkpointed; rerun to resume.", file=sys.stderr)
        return EXIT_FAILED
    except KeyboardInterrupt:
        print("Interrupted. Progress is checkpointed; rerun to resume.", file=sys.stderr)
        return EXIT_INTERRUPTED


def _raise_interrupt(*_: Any) -> None:
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _raise_interrupt)
    sys.exit(main())
