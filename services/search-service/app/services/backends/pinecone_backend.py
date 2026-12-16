"""Pinecone hybrid backend: one document index, namespace per tenant.

Every parent (document or file) is stored as chunk records
``<parent_id>#<chunk_index>`` built by ``record_mapper``. A search runs one
full-text (BM25) request and one semantic (integrated embedding) request,
fuses them with reciprocal rank fusion and collapses chunks to parents.
Every query carries an ``owner_id`` filter; a query without an owner returns
nothing.
"""

from __future__ import annotations

import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import structlog

from app.config import PineconeConfig
from app.models.search_result import SearchHit, SearchResponse
from app.services import record_mapper
from app.services.backends.base import SearchBackend
from app.services.backends.pinecone_text import (
    highlight,
    query_terms,
    rrf_fuse,
    snippet,
    suggest_query,
    term_coverage,
    tokens,
)

logger = structlog.get_logger()

TEXT_FIELD = "text"
TITLE_FIELD = "title"
MAX_RESULTS = 100  # deepest fused position that can be paged to
CHUNK_OVERFETCH = 3  # chunks fetched per wanted parent, before collapsing
UPSERT_BATCH = 90  # integrated embedding accepts at most 96 documents per request
DELETE_BATCH = 1000
FETCH_BATCH = 1000
MAX_QUERY_CHARS = 2000
SECONDS_PER_DAY = 86400
_DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")
# A semantic search always returns its nearest chunks, however unrelated.
# Chunks scoring below this cosine similarity are dropped so a query with no
# real match returns nothing, as it does on MeiliSearch.
DEFAULT_MIN_SEMANTIC_SCORE = 0.2
# The full-text search matches a record on any one query word, so a multi-word
# query pulls in records that share a single common word. A lexical match only
# counts when the record contains at least this share of the query's terms;
# looser matches are left to the semantic search.
LEXICAL_MIN_COVERAGE = 0.75
# Records whose title carries the query terms form a third ranking, weighted
# above the body rankings, as MeiliSearch ranks ``title`` before ``content``.
TITLE_WEIGHT = 2.0
# Pinecone applies writes asynchronously. A single-item write waits up to this
# many seconds for the record to be searchable, so a caller can search right
# after indexing, as on MeiliSearch. Bulk jobs set PINECONE_WRITE_WAIT_SECONDS=0.
DEFAULT_WRITE_WAIT_SECONDS = 5.0
WRITE_WAIT_INTERVAL = 0.25
# Stand-in query for a filter-only advanced search (a search needs a ranking clause).
BROWSE_QUERY = "document"

_HIT_FIELDS = [
    "parent_id", "kind", "chunk_index", TITLE_FIELD, TEXT_FIELD, "owner_id", "tags",
    "created_at", "updated_at", "created_at_ts", "mime_type", "folder_id", "size",
]


def _get(match: Any, field: str, default: Any = None) -> Any:
    getter = getattr(match, "get", None)
    value = getter(field) if callable(getter) else getattr(match, field, None)
    return default if value is None else value


def _and(*clauses: dict[str, Any] | None) -> dict[str, Any]:
    present: list[dict[str, Any]] = []
    for clause in clauses:
        if clause:
            present.extend(clause["$and"] if set(clause) == {"$and"} else [clause])
    return present[0] if len(present) == 1 else {"$and": present}


class PineconeBackend(SearchBackend):
    """One Pinecone document index, namespace per tenant, owner filter on every query."""

    name = "pinecone"

    def __init__(self, config: PineconeConfig, client: Any | None = None) -> None:
        self.config = config
        self.index_name = config.index_name
        self.namespace = config.namespace
        try:
            self.min_semantic_score = float(os.environ["PINECONE_MIN_SEMANTIC_SCORE"])
        except (KeyError, ValueError):
            self.min_semantic_score = DEFAULT_MIN_SEMANTIC_SCORE
        try:
            self.write_wait_seconds = float(os.environ["PINECONE_WRITE_WAIT_SECONDS"])
        except (KeyError, ValueError):
            self.write_wait_seconds = DEFAULT_WRITE_WAIT_SECONDS
        self._client = client
        self._index: Any | None = None
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="pinecone-search")

    # -- connection -------------------------------------------------------

    @property
    def client(self) -> Any:
        if self._client is None:
            if not self.config.api_key:
                raise RuntimeError("PINECONE_API_KEY is not set")
            from pinecone import Pinecone

            self._client = Pinecone(api_key=self.config.api_key)
        return self._client

    @property
    def index(self) -> Any:
        if self._index is None:
            self._index = self.client.index(name=self.index_name)
        return self._index

    @property
    def _docs(self) -> Any:
        return self.index.documents

    @staticmethod
    def index_schema(embed_model: str) -> dict[str, Any]:
        """Schema of the document index. Metadata fields are indexed automatically."""
        return {
            "fields": {
                TITLE_FIELD: {"type": "string", "full_text_search": {"language": "en"}},
                TEXT_FIELD: {
                    "type": "string",
                    "full_text_search": {"language": "en", "stemming": True},
                    "embed": {"model": embed_model},
                },
            }
        }

    def ensure_ready(self) -> None:
        existing = {getattr(item, "name", None) for item in self.client.indexes.list()}
        if self.index_name not in existing:
            from pinecone import SchemaBuilder

            fields = self.index_schema(self.config.embed_model)["fields"]
            schema = (
                SchemaBuilder()
                .add_string_field(
                    TITLE_FIELD, full_text_search=fields[TITLE_FIELD]["full_text_search"]
                )
                .add_string_field(
                    TEXT_FIELD,
                    full_text_search=fields[TEXT_FIELD]["full_text_search"],
                    embed=fields[TEXT_FIELD]["embed"],
                )
                .build()
            )
            self.client.indexes.create(
                name=self.index_name,
                schema=schema,
                deployment={
                    "deployment_type": "managed",
                    "cloud": self.config.cloud,
                    "region": self.config.region,
                },
            )
            logger.info("pinecone_index_created", index=self.index_name)
        self._index = self.client.index(name=self.index_name)

    def ping(self) -> bool:
        try:
            status = getattr(self.client.indexes.describe(self.index_name), "status", None)
            ready = getattr(status, "ready", None)
            if ready is not None:
                return bool(ready)
            return status is None or str(status).lower() == "ready"
        except Exception:  # noqa: BLE001 - any failure means not ready
            return False

    # -- reads ------------------------------------------------------------

    def _scope(
        self,
        owner_id: str,
        doc_type: str | None = None,
        tags: list[str] | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> dict[str, Any]:
        clauses: list[dict[str, Any]] = [{"owner_id": {"$eq": owner_id}}]
        if doc_type:
            clauses.append({"kind": {"$eq": doc_type}})
        if tags:
            clauses.append({"tags": {"$in": [str(tag) for tag in tags]}})
        for label, value, operator in (
            ("date_from", date_from, "$gte"),
            ("date_to", date_to, "$lte"),
        ):
            if not value:
                continue
            epoch = record_mapper.to_epoch(value)
            if epoch is None:
                raise ValueError(f"Invalid search filter: {label} is not a date: {value!r}")
            if operator == "$lte" and _DATE_ONLY.fullmatch(str(value).strip()):
                epoch += SECONDS_PER_DAY - 1  # a date-only upper bound includes that day
            clauses.append({"created_at_ts": {operator: epoch}})
        return _and(*clauses)

    def _query(
        self, score_by: dict[str, Any], flt: dict[str, Any], top_k: int, fields: list[str]
    ) -> list[Any]:
        if "owner_id" not in str(flt):
            raise RuntimeError("refusing to query Pinecone without an owner_id filter")
        response = self._docs.search(
            namespace=self.namespace,
            top_k=top_k,
            score_by=[score_by],
            filter=flt,
            include_fields=fields,
        )
        return list(response.matches or [])

    @staticmethod
    def _parent_key(match: Any) -> str:
        parent = str(_get(match, "parent_id") or record_mapper.parent_id_of(str(match.id)))
        return f"{_get(match, 'kind', '')}:{parent}"

    def _hybrid(self, query: str, flt: dict[str, Any], want: int) -> list[tuple[Any, float]]:
        """Fused parents as ``(best chunk, fused score)``, best first."""
        top_k = min(MAX_RESULTS, want * CHUNK_OVERFETCH)
        jobs = []
        if tokens(query):
            lexical = {"type": "text", "fields": [TITLE_FIELD, TEXT_FIELD], "query": query}
            jobs.append(self._pool.submit(self._query, lexical, flt, top_k, _HIT_FIELDS))
        semantic = {"type": "embed", "fields": [TEXT_FIELD], "query": query}
        jobs.append(self._pool.submit(self._query, semantic, flt, top_k, _HIT_FIELDS))
        result_lists = [job.result() for job in jobs]
        semantic_matches = [
            match for match in result_lists[-1]
            if float(match.score or 0.0) >= self.min_semantic_score
        ]
        terms = query_terms(query)
        # Coverage is judged per parent, over all of its matched chunks, so a long
        # document with the query words in different chunks still counts.
        matched_text: dict[str, list[str]] = {}
        for match in result_lists[0] if len(result_lists) > 1 else []:
            matched_text.setdefault(self._parent_key(match), []).extend(
                (str(_get(match, TITLE_FIELD, "")), str(_get(match, TEXT_FIELD, "")))
            )
        covered = {
            key for key, texts in matched_text.items()
            if term_coverage(" ".join(texts), terms) >= LEXICAL_MIN_COVERAGE
        }
        lexical_matches = [
            match for match in (result_lists[0] if len(result_lists) > 1 else [])
            if self._parent_key(match) in covered
        ]
        title_matches = [
            match for match in lexical_matches
            if term_coverage(str(_get(match, TITLE_FIELD, "")), terms) >= LEXICAL_MIN_COVERAGE
        ]

        best_chunk: dict[str, Any] = {}
        rankings: list[list[str]] = []
        for matches in (lexical_matches, semantic_matches, title_matches):
            ranking: list[str] = []
            for match in matches:
                key = self._parent_key(match)
                if key in ranking:
                    continue
                ranking.append(key)
                # Lexical results come first, so their chunk supplies the snippet.
                best_chunk.setdefault(key, match)
            rankings.append(ranking)
        fused = rrf_fuse(rankings, weights=(1.0, 1.0, TITLE_WEIGHT))
        return [(best_chunk[key], score) for key, score in fused]

    def _browse(self, flt: dict[str, Any]) -> list[tuple[Any, float]]:
        """Filter-only listing (no query): newest first, one record per parent."""
        flt = _and(flt, {"chunk_index": {"$eq": 0}})
        ranking = {"type": "embed", "fields": [TEXT_FIELD], "query": BROWSE_QUERY}
        matches = self._query(ranking, flt, MAX_RESULTS, _HIT_FIELDS)
        matches.sort(key=lambda m: (-float(_get(m, "created_at_ts", 0)), str(m.id)))
        return [(match, 0.0) for match in matches]

    def _to_hit(self, match: Any, score: float, terms: set[str]) -> SearchHit:
        kind = str(_get(match, "kind", record_mapper.KIND_DOCUMENT))
        is_doc = kind == record_mapper.KIND_DOCUMENT
        title = str(_get(match, TITLE_FIELD, ""))
        text = str(_get(match, TEXT_FIELD, ""))
        body = text[len(title):].lstrip("\n") if text.startswith(title) else text
        # A file's chunk 0 body is its tags and mime type, not content.
        if not is_doc and int(_get(match, "chunk_index", 0)) == 0:
            body = ""
        content_snippet, matched = snippet(body, terms)

        highlights: dict[str, list[str]] = {}
        highlighted_title = highlight(title, terms)
        if highlighted_title:
            highlights["title" if is_doc else "name"] = [highlighted_title]
        if matched:
            highlights["content"] = [content_snippet]

        size = _get(match, "size")
        return SearchHit(
            id=str(_get(match, "parent_id") or record_mapper.parent_id_of(str(match.id))),
            title=title,
            content_snippet=content_snippet if (is_doc or matched) else "",
            type=kind,
            owner_id=str(_get(match, "owner_id", "")),
            tags=list(_get(match, "tags", [])),
            score=round(score, 6),
            highlights=highlights,
            created_at=_get(match, "created_at"),
            updated_at=_get(match, "updated_at"),
            mime_type=_get(match, "mime_type"),
            folder_id=_get(match, "folder_id"),
            size=int(size) if size is not None else None,
        )

    def _respond(
        self, query: str, flt: dict[str, Any] | None, page: int, page_size: int, label: str
    ) -> SearchResponse:
        from app.services.meilisearch_client import record_search_analytics

        page = max(1, int(page))
        page_size = max(1, int(page_size))
        query = (query or "").strip()[:MAX_QUERY_CHARS]
        fused: list[tuple[Any, float]] = []
        if flt is not None:
            want = min(MAX_RESULTS, page * page_size)
            fused = self._hybrid(query, flt, want) if query else self._browse(flt)
        fused = fused[:MAX_RESULTS]
        terms = query_terms(query)
        start = (page - 1) * page_size
        hits = [self._to_hit(match, score, terms) for match, score in fused[start : start + page_size]]
        record_search_analytics(label, len(fused))
        return SearchResponse(
            results=hits, total=len(fused), page=page, page_size=page_size, query=label
        )

    def search(
        self,
        query: str,
        doc_type: str | None = None,
        owner_id: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> SearchResponse:
        flt = self._scope(owner_id, doc_type) if owner_id else None
        return self._respond(query, flt, page, page_size, query)

    def advanced_search(
        self,
        query: str | None = None,
        doc_type: str | None = None,
        owner_id: str | None = None,
        tags: list[str] | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> SearchResponse:
        flt = self._scope(owner_id, doc_type, tags, date_from, date_to) if owner_id else None
        return self._respond(query or "", flt, page, page_size, query or "*")

    def suggest(self, prefix: str, size: int = 10, owner_id: str | None = None) -> list[str]:
        expression = suggest_query(prefix)
        if not owner_id or not expression or size < 1:
            return []
        flt = _and({"owner_id": {"$eq": owner_id}}, {"chunk_index": {"$eq": 0}})
        ranking = {"type": "query_string", "query": expression}
        matches = self._query(ranking, flt, min(MAX_RESULTS, size * 2), [TITLE_FIELD, "kind"])
        # Documents first, then files, as on MeiliSearch.
        matches.sort(key=lambda m: _get(m, "kind", "") != record_mapper.KIND_DOCUMENT)
        suggestions: list[str] = []
        for match in matches:
            title = str(_get(match, TITLE_FIELD, ""))
            if title and title not in suggestions:
                suggestions.append(title)
        return suggestions[:size]

    # -- writes -----------------------------------------------------------

    def _upsert(self, records: list[dict[str, Any]]) -> None:
        for start in range(0, len(records), UPSERT_BATCH):
            self._docs.upsert(
                namespace=self.namespace, documents=records[start : start + UPSERT_BATCH]
            )

    def _index_parent(self, records: list[dict[str, Any]]) -> None:
        first = records[0]
        self._upsert(records)
        # Drop chunks left over from a longer previous version of this parent.
        self._docs.delete(
            namespace=self.namespace,
            filter=_and(
                {"parent_id": {"$eq": first["parent_id"]}},
                {"kind": {"$eq": first["kind"]}},
                {"chunk_index": {"$gte": len(records)}},
            ),
        )
        self._wait_until_searchable(first)

    def _wait_until_searchable(self, record: dict[str, Any]) -> None:
        """Block until this version of a parent's first record is returned by search."""
        owner_id = record.get("owner_id")
        if self.write_wait_seconds <= 0 or not owner_id:
            return
        flt = _and(
            {"owner_id": {"$eq": owner_id}},
            {"parent_id": {"$eq": record["parent_id"]}},
            {"kind": {"$eq": record["kind"]}},
            {"chunk_index": {"$eq": 0}},
        )
        ranking = {"type": "embed", "fields": [TEXT_FIELD], "query": BROWSE_QUERY}
        deadline = time.monotonic() + self.write_wait_seconds
        while True:
            try:
                matches = self._query(ranking, flt, 1, ["updated_at", TEXT_FIELD])
            except Exception:  # noqa: BLE001 - the write succeeded; only the wait failed
                logger.warning("pinecone_write_wait_failed", parent_id=record["parent_id"])
                return
            if matches and all(
                _get(matches[0], field) == record.get(field)
                for field in ("updated_at", TEXT_FIELD)
            ):
                return
            if time.monotonic() >= deadline:
                logger.warning("pinecone_write_not_yet_searchable", parent_id=record["parent_id"])
                return
            time.sleep(WRITE_WAIT_INTERVAL)

    def index_document(self, document: dict[str, Any]) -> None:
        self._index_parent(record_mapper.document_to_records(document))
        logger.info("pinecone_document_indexed", document_id=document.get("id"))

    def index_file(self, file_data: dict[str, Any]) -> None:
        self._index_parent(record_mapper.file_to_records(file_data))
        logger.info("pinecone_file_indexed", file_id=file_data.get("id"))

    def delete(self, doc_type: str, doc_id: str) -> bool:
        kind = record_mapper.KIND_FILE if doc_type == "file" else record_mapper.KIND_DOCUMENT
        response = self._docs.delete(
            namespace=self.namespace,
            filter=_and({"parent_id": {"$eq": str(doc_id)}}, {"kind": {"$eq": kind}}),
        )
        removed = int(getattr(response, "matched_records", 0) or 0)
        logger.info("pinecone_parent_deleted", doc_id=doc_id, kind=kind, records=removed)
        return removed > 0

    def reindex(
        self,
        documents: list[dict[str, Any]] | None = None,
        files: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Upsert the given rows, then delete records they no longer cover.

        The namespace is never emptied first, so search keeps answering. A kind
        whose list is ``None`` or empty is left untouched: an empty source is
        treated as a failed fetch, not as an instruction to wipe that kind.
        """
        records: list[dict[str, Any]] = []
        kinds: set[str] = set()
        for rows, kind, mapper in (
            (documents, record_mapper.KIND_DOCUMENT, record_mapper.document_to_records),
            (files, record_mapper.KIND_FILE, record_mapper.file_to_records),
        ):
            if rows:
                kinds.add(kind)
                for row in rows:
                    records.extend(mapper(row))
        self._upsert(records)

        deleted = 0
        if kinds:
            keep = {record["_id"] for record in records}
            stale = [
                rec_id
                for rec_id, kind in self._record_kinds().items()
                if kind in kinds and rec_id not in keep
            ]
            for start in range(0, len(stale), DELETE_BATCH):
                self._docs.delete(
                    namespace=self.namespace, ids=stale[start : start + DELETE_BATCH]
                )
            deleted = len(stale)
        logger.info(
            "pinecone_reindexed", namespace=self.namespace, records=len(records), deleted=deleted
        )
        return {
            "status": "reindexed",
            "indices": [self.index_name],
            "indexed_counts": {"documents": len(documents or []), "files": len(files or [])},
        }

    # -- inventory --------------------------------------------------------

    def _fetch_fields(self, ids: list[str], fields: list[str]) -> dict[str, Any]:
        found: dict[str, Any] = {}
        for start in range(0, len(ids), FETCH_BATCH):
            response = self._docs.fetch(
                namespace=self.namespace,
                ids=ids[start : start + FETCH_BATCH],
                include_fields=fields,
            )
            found.update(response.documents or {})
        return found

    def _record_ids(self) -> list[str]:
        return [str(item.id) for item in self._docs.list(namespace=self.namespace, limit=100)]

    def _record_kinds(self) -> dict[str, str]:
        """Kind of every record in the namespace, by record id."""
        ids = self._record_ids()
        fetched = self._fetch_fields(ids, ["kind"])
        return {rec_id: str(_get(doc, "kind", "")) for rec_id, doc in fetched.items()}

    def _parents(self) -> list[Any]:
        """Chunk 0 of every parent in the namespace."""
        heads = [rec_id for rec_id in self._record_ids() if rec_id.endswith("#0")]
        fetched = self._fetch_fields(heads, ["kind", "owner_id", "parent_id"])
        return list(fetched.values())

    def stats(self) -> dict[str, Any]:
        counts = {record_mapper.KIND_DOCUMENT: 0, record_mapper.KIND_FILE: 0}
        for parent in self._parents():
            kind = str(_get(parent, "kind", ""))
            if kind in counts:
                counts[kind] += 1
        return {
            "backend": self.name,
            "documents": counts[record_mapper.KIND_DOCUMENT],
            "files": counts[record_mapper.KIND_FILE],
            "index": self.index_name,
            "namespace": self.namespace,
        }

    def parent_ids(self, doc_type: str, owner_id: str | None = None) -> set[str]:
        kind = record_mapper.KIND_FILE if doc_type == "file" else record_mapper.KIND_DOCUMENT
        return {
            str(_get(parent, "parent_id"))
            for parent in self._parents()
            if _get(parent, "kind") == kind
            and (not owner_id or _get(parent, "owner_id") == owner_id)
        }
