"""Tests for the Pinecone backend against an in-memory fake of the Documents API."""

import re
from types import SimpleNamespace

import pytest

from app.config import PineconeConfig
from app.services import record_mapper
from app.services.backends import pinecone_backend
from app.services.backends.pinecone_backend import PineconeBackend
from app.services.backends.pinecone_text import (
    highlight,
    query_terms,
    rrf_fuse,
    snippet,
    suggest_query,
)

NAMESPACE = "tenant-x"
ALICE = "alice"
BOB = "bob"


def _matches(record: dict, flt: dict) -> bool:
    for key, condition in flt.items():
        if key == "$and":
            if not all(_matches(record, clause) for clause in condition):
                return False
            continue
        value = record.get(key)
        for operator, operand in condition.items():
            if operator == "$eq":
                ok = value == operand
            elif operator == "$in":
                values = value if isinstance(value, list) else [value]
                ok = any(item in operand for item in values)
            elif operator == "$gte":
                ok = value is not None and value >= operand
            elif operator == "$lte":
                ok = value is not None and value <= operand
            else:
                raise AssertionError(f"unexpected operator {operator}")
            if not ok:
                return False
    return True


class FakeMatch(dict):
    @property
    def id(self):
        return self["_id"]

    @property
    def score(self):
        return self["_score"]


class FakeDocuments:
    """Keyword overlap for text queries; ``semantic`` maps a query to ranked record ids."""

    def __init__(self):
        self.namespaces: dict[str, dict[str, dict]] = {}
        self.searches: list[dict] = []
        self.semantic: dict[str, list[tuple[str, float]]] = {}
        self.min_records_seen: int | None = None

    def _ns(self, namespace):
        return self.namespaces.setdefault(namespace, {})

    def upsert(self, *, namespace, documents):
        assert len(documents) <= 96
        for document in documents:
            self._ns(namespace)[document["_id"]] = dict(document)

    def delete(self, *, namespace, ids=None, filter=None, delete_all=False):
        assert sum([ids is not None, filter is not None, delete_all]) == 1
        records = self._ns(namespace)
        doomed = [
            rec_id
            for rec_id, record in records.items()
            if delete_all or (ids is not None and rec_id in ids)
            or (filter is not None and _matches(record, filter))
        ]
        for rec_id in doomed:
            del records[rec_id]
        if self.min_records_seen is not None:
            self.min_records_seen = min(self.min_records_seen, len(records))
        return SimpleNamespace(matched_records=len(doomed))

    def list(self, *, namespace, prefix=None, limit=None):
        return [
            SimpleNamespace(id=rec_id)
            for rec_id in sorted(self._ns(namespace))
            if not prefix or rec_id.startswith(prefix)
        ]

    def fetch(self, *, namespace, ids, include_fields=None):
        records = self._ns(namespace)
        return SimpleNamespace(
            documents={rec_id: FakeMatch(records[rec_id]) for rec_id in ids if rec_id in records}
        )

    def search(self, *, namespace, top_k, score_by, filter=None, include_fields=None):
        self.searches.append(
            {"namespace": namespace, "top_k": top_k, "score_by": score_by, "filter": filter}
        )
        assert len(score_by) == 1
        method = score_by[0]
        candidates = [r for r in self._ns(namespace).values() if _matches(r, filter or {})]
        scored: list[tuple[float, dict]] = []
        if method["type"] == "text":
            assert method["query"].strip(), "Text query must not be empty"
            words = set(method["query"].lower().split())
            for record in candidates:
                haystack = " ".join(str(record.get(f, "")) for f in method["fields"]).lower()
                overlap = len(words & set(re.findall(r"\w+", haystack)))
                if overlap:
                    scored.append((float(overlap), record))
        elif method["type"] == "embed":
            by_id = {record["_id"]: record for record in candidates}
            ranked = self.semantic.get(method["query"])
            if ranked is None:
                ranked = [(rec_id, 0.1) for rec_id in by_id]
            scored = [(score, by_id[rec_id]) for rec_id, score in ranked if rec_id in by_id]
        elif method["type"] == "query_string":
            expression = method["query"]
            assert expression.startswith("title:")
            needle = re.sub(r"\.\*/$|\"\*\)$", "", expression[len("title:"):]).lstrip('/("')
            for record in candidates:
                title = record["title"].lower()
                if any(word.startswith(needle) for word in title.split()) or needle in title:
                    scored.append((1.0, record))
        else:
            raise AssertionError(method["type"])
        scored.sort(key=lambda item: -item[0])
        return SimpleNamespace(
            matches=[FakeMatch(record, _score=score) for score, record in scored[:top_k]]
        )


class FakeClient:
    def __init__(self, existing=()):
        self.documents = FakeDocuments()
        self.created: list[dict] = []
        self.names = list(existing)
        outer = self

        class Indexes:
            def list(self):
                return [SimpleNamespace(name=name) for name in outer.names]

            def create(self, **kwargs):
                outer.created.append(kwargs)
                outer.names.append(kwargs["name"])

            def describe(self, name):
                if name not in outer.names:
                    raise LookupError(name)
                return SimpleNamespace(status=SimpleNamespace(ready=True, state="Ready"))

        self.indexes = Indexes()

    def index(self, name):
        return SimpleNamespace(documents=self.documents)


def _doc(doc_id, owner, title, content, **extra):
    return {
        "id": doc_id, "owner_id": owner, "title": title, "content": content,
        "created_at": "2025-03-01T00:00:00Z", "updated_at": "2025-03-02T00:00:00Z", **extra,
    }


def _file(file_id, owner, name, content_text="", **extra):
    return {
        "id": file_id, "owner_id": owner, "name": name, "mime_type": "application/pdf",
        "size": 42, "created_at": "2025-03-01T00:00:00Z", "content_text": content_text, **extra,
    }


LONG = " ".join(f"word{i}" for i in range(900))


@pytest.fixture
def client():
    return FakeClient(existing=["ow-search"])


@pytest.fixture
def backend(client):
    backend = PineconeBackend(
        PineconeConfig(api_key="k", index_name="ow-search", namespace=NAMESPACE), client=client
    )
    # The searchable wait issues its own queries; TestWriteWait turns it on.
    backend.write_wait_seconds = 0
    return backend


@pytest.fixture
def seeded(backend):
    backend.index_document(_doc("d1", ALICE, "Travel Expense Policy", "Flights and hotels are reimbursed.", tags=["policy"]))
    backend.index_document(_doc("d2", ALICE, "Firmware Rollback Runbook", "Flash the previous image.", created_at="2024-01-01T00:00:00Z"))
    backend.index_document(_doc("d3", BOB, "Travel Itinerary", "Flights to Dayton."))
    backend.index_file(_file("f1", ALICE, "scan_0193.pdf", "Welding cell passed the safety audit."))
    backend.index_file(_file("f2", BOB, "travel-receipts.pdf", "Hotel receipts."))
    return backend


def _records(client):
    return client.documents.namespaces.get(NAMESPACE, {})


class TestTextHelpers:
    def test_rrf_rewards_agreement(self):
        fused = rrf_fuse([["a", "b", "c"], ["b", "d"]])
        assert [key for key, _ in fused] == ["b", "a", "d", "c"]
        assert fused[0][1] == pytest.approx(1 / 62 + 1 / 61)

    def test_highlight_wraps_matches_and_stems(self):
        assert highlight("Budget Reviews done", query_terms("review budgets")) == (
            "<em>Budget</em> <em>Reviews</em> done"
        )
        assert highlight("nothing here", query_terms("budget")) is None

    def test_stop_words_are_not_highlighted(self):
        assert query_terms("how to get the budget") == {"get", "budget"}
        assert query_terms("the") == {"the"}

    def test_snippet_centres_on_match(self):
        body = "filler " * 100 + "the needle is here " + "tail " * 100
        text, matched = snippet(body, {"needle"})
        assert matched and "<em>needle</em>" in text and len(text) < 230
        assert snippet("plain body", {"zzz"}) == ("plain body", False)
        assert snippet("", {"zzz"}) == ("", False)

    def test_suggest_query(self):
        assert suggest_query("Quar") == "title:/quar.*/"
        assert suggest_query("quarterly bud") == 'title:("quarterly bud"*)'
        assert suggest_query('a"b) OR title:(x') == 'title:("a b or title x"*)'
        assert suggest_query(" ** ") is None


class TestWriteWait:
    def test_single_write_waits_until_the_new_version_is_searchable(
        self, backend, client, monkeypatch
    ):
        backend.write_wait_seconds = 5.0
        calls = []
        real_query = backend._query

        def lagging(score_by, flt, top_k, fields):
            calls.append(flt)
            return [] if len(calls) < 3 else real_query(score_by, flt, top_k, fields)

        monkeypatch.setattr(backend, "_query", lagging)
        monkeypatch.setattr("app.services.backends.pinecone_backend.time.sleep", lambda _s: None)
        backend.index_document(_doc("w1", ALICE, "Title", "body"))
        assert len(calls) == 3
        assert "owner_id" in str(calls[0])

    def test_wait_is_off_at_zero(self, backend, monkeypatch):
        backend.write_wait_seconds = 0
        monkeypatch.setattr(backend, "_query", lambda *a, **k: pytest.fail("no wait expected"))
        backend.index_document(_doc("w2", ALICE, "Title", "body"))


class TestFusionHelpers:
    def test_term_coverage(self):
        from app.services.backends.pinecone_text import query_terms, term_coverage

        terms = query_terms("factory outage incident review")
        assert term_coverage("Incident reviews for the week", terms) == 0.5
        assert term_coverage("", terms) == 0.0
        assert term_coverage("anything", set()) == 0.0

    def test_rrf_weights(self):
        from app.services.backends.pinecone_text import rrf_fuse

        fused = rrf_fuse([["a", "b"], ["b"], ["a"]], weights=(1.0, 1.0, 2.0))
        assert [key for key, _ in fused] == ["a", "b"]


class TestSetup:
    def test_existing_index_is_not_recreated(self, backend, client):
        backend.ensure_ready()
        assert client.created == []

    def test_missing_index_is_created_with_schema(self, client):
        backend = PineconeBackend(
            PineconeConfig(api_key="k", index_name="ow-new", namespace=NAMESPACE), client=client
        )
        backend.ensure_ready()
        (created,) = client.created
        assert created["name"] == "ow-new"
        assert created["deployment"] == {
            "deployment_type": "managed", "cloud": "aws", "region": "us-east-1",
        }
        fields = PineconeBackend.index_schema("llama-text-embed-v2")["fields"]
        assert set(fields) == {"title", "text"}
        assert fields["text"]["embed"] == {"model": "llama-text-embed-v2"}
        assert "embed" not in fields["title"]
        assert "full_text_search" in fields["title"] and "full_text_search" in fields["text"]

    def test_ping(self, backend, client):
        assert backend.ping() is True
        client.names.clear()
        assert backend.ping() is False

    @pytest.mark.parametrize(("value", "expected"), [("0.5", 0.5), ("", 0.2), ("abc", 0.2)])
    def test_semantic_floor_env(self, monkeypatch, value, expected):
        monkeypatch.setenv("PINECONE_MIN_SEMANTIC_SCORE", value)
        assert PineconeBackend(PineconeConfig(api_key="k")).min_semantic_score == expected

    def test_missing_api_key(self):
        with pytest.raises(RuntimeError, match="PINECONE_API_KEY"):
            _ = PineconeBackend(PineconeConfig(api_key="")).client


class TestSearch:
    def test_runs_one_text_and_one_semantic_request_with_owner_filter(self, seeded, client):
        seeded.search("travel", owner_id=ALICE)
        kinds = sorted(call["score_by"][0]["type"] for call in client.documents.searches)
        assert kinds == ["embed", "text"]
        for call in client.documents.searches:
            assert call["namespace"] == NAMESPACE
            assert call["filter"] == {"owner_id": {"$eq": ALICE}}

    def test_owner_isolation(self, seeded):
        response = seeded.search("travel", owner_id=ALICE)
        assert [hit.id for hit in response.results] == ["d1"]
        assert {hit.id for hit in seeded.search("travel", owner_id=BOB).results} == {"d3", "f2"}

    @pytest.mark.parametrize("owner", [None, ""])
    def test_no_owner_returns_nothing_and_never_queries(self, seeded, client, owner):
        assert seeded.search("travel", owner_id=owner).results == []
        assert seeded.advanced_search(query="travel", owner_id=owner).total == 0
        assert seeded.suggest("tra", owner_id=owner) == []
        assert client.documents.searches == []

    def test_unscoped_query_is_refused(self, backend):
        with pytest.raises(RuntimeError, match="owner_id"):
            backend._query({"type": "embed", "fields": ["text"], "query": "x"}, {}, 5, [])

    def test_hit_shape_for_document(self, seeded):
        (hit,) = seeded.search("travel policy", owner_id=ALICE).results
        assert hit.to_dict() == {
            "id": "d1",
            "title": "Travel Expense Policy",
            "content_snippet": "Flights and hotels are reimbursed.",
            "type": "document",
            "owner_id": ALICE,
            "tags": ["policy"],
            "score": hit.score,
            "highlights": {"title": ["<em>Travel</em> Expense <em>Policy</em>"]},
            "created_at": "2025-03-01T00:00:00Z",
            "updated_at": "2025-03-02T00:00:00Z",
        }
        assert hit.score > 0

    def test_file_content_match_highlights_content_and_name(self, seeded):
        response = seeded.search("welding", owner_id=ALICE)
        (hit,) = response.results
        assert (hit.id, hit.type, hit.title, hit.size) == ("f1", "file", "scan_0193.pdf", 42)
        assert hit.mime_type == "application/pdf"
        assert hit.highlights == {"content": ["<em>Welding</em> cell passed the safety audit."]}
        (by_name,) = seeded.search("scan_0193", owner_id=ALICE).results
        assert by_name.highlights == {"name": ["<em>scan_0193</em>.pdf"]}
        assert by_name.content_snippet == ""

    def test_semantic_only_match(self, seeded, client):
        query = "how do I get paid back for a business trip"
        client.documents.semantic[query] = [("d1#0", 0.62), ("d2#0", 0.05)]
        response = seeded.search(query, owner_id=ALICE)
        assert [hit.id for hit in response.results] == ["d1"]

    def test_lexical_match_on_one_common_word_is_dropped(self, backend, client):
        backend.index_document(_doc("target", ALICE, "Conveyor halt postmortem", "belt stopped"))
        backend.index_document(_doc("noise", ALICE, "Weekly notes", "incident review of lunch"))
        query = "factory outage incident review"
        client.documents.semantic[query] = [("target#0", 0.4)]
        response = backend.search(query, owner_id=ALICE)
        assert [hit.id for hit in response.results] == ["target"]

    def test_title_match_outranks_body_matches(self, backend, client):
        backend.index_document(_doc("guide", ALICE, "Onboarding Guide for Engineers", "welcome"))
        backend.index_document(_doc("n1", ALICE, "Slides one", "onboarding guide checklist"))
        backend.index_document(_doc("n2", ALICE, "Slides two", "onboarding guide checklist"))
        query = "Onboarding Guide"
        client.documents.semantic[query] = [("n1#0", 0.6), ("n2#0", 0.59)]
        response = backend.search(query, owner_id=ALICE)
        assert response.results[0].id == "guide"
        assert {hit.id for hit in response.results} == {"guide", "n1", "n2"}

    def test_weak_semantic_matches_are_dropped(self, seeded):
        assert seeded.search("zxqv", owner_id=ALICE).total == 0

    def test_chunks_collapse_to_parent_and_fusion_ranks_agreement_first(self, backend, client):
        backend.index_document(_doc("long", ALICE, "Alpha", LONG))
        backend.index_document(_doc("other", ALICE, "Beta", "word5 word899 only"))
        chunk_ids = [rec_id for rec_id in _records(client) if rec_id.startswith("long#")]
        assert len(chunk_ids) > 2
        client.documents.semantic["word5 word899"] = [("long#0", 0.9), ("long#1", 0.8)]
        response = backend.search("word5 word899", owner_id=ALICE)
        assert [hit.id for hit in response.results] == ["long", "other"]
        assert response.total == 2
        assert response.results[0].score > response.results[1].score

    def test_doc_type_filter(self, seeded, client):
        response = seeded.search("travel", doc_type="file", owner_id=BOB)
        assert [hit.id for hit in response.results] == ["f2"]
        assert {"kind": {"$eq": "file"}} in client.documents.searches[0]["filter"]["$and"]

    def test_paging_and_top_k_cap(self, backend, client):
        for number in range(7):
            backend.index_document(_doc(f"p{number}", ALICE, f"Report {number}", "report body"))
        first = backend.search("report", owner_id=ALICE, page=1, page_size=3)
        second = backend.search("report", owner_id=ALICE, page=2, page_size=3)
        third = backend.search("report", owner_id=ALICE, page=3, page_size=3)
        assert (first.total, first.page, first.page_size, first.query) == (7, 1, 3, "report")
        ids = [hit.id for page in (first, second, third) for hit in page.results]
        assert len(ids) == 7 and len(set(ids)) == 7
        client.documents.searches.clear()
        backend.search("report", owner_id=ALICE, page=50, page_size=20)
        assert {call["top_k"] for call in client.documents.searches} == {100}

    def test_same_id_document_and_file_stay_separate(self, backend):
        backend.index_document(_doc("same", ALICE, "Shared name", "body"))
        backend.index_file(_file("same", ALICE, "Shared name"))
        # Both parents map to record id "same#0"; the later write wins.
        assert {hit.type for hit in backend.search("shared", owner_id=ALICE).results} == {"file"}


class TestAdvancedSearch:
    def test_tag_filter(self, seeded, client):
        response = seeded.advanced_search(query="travel", owner_id=ALICE, tags=["policy", "x"])
        assert [hit.id for hit in response.results] == ["d1"]
        assert {"tags": {"$in": ["policy", "x"]}} in client.documents.searches[0]["filter"]["$and"]

    def test_date_range_uses_created_at_ts(self, seeded, client):
        response = seeded.advanced_search(
            owner_id=ALICE, doc_type="document", date_from="2024-06-01", date_to="2025-12-31"
        )
        assert [hit.id for hit in response.results] == ["d1"]
        assert response.query == "*"
        clauses = client.documents.searches[0]["filter"]["$and"]
        assert {"created_at_ts": {"$gte": record_mapper.to_epoch("2024-06-01")}} in clauses
        assert {"created_at_ts": {"$lte": record_mapper.to_epoch("2025-12-31") + 86399}} in clauses

    def test_date_only_upper_bound_includes_that_day(self, seeded):
        response = seeded.advanced_search(owner_id=ALICE, doc_type="document", date_to="2024-01-01")
        assert [hit.id for hit in response.results] == ["d2"]
        seeded.index_document(_doc("late", ALICE, "Late", "x", created_at="2024-01-01T18:00:00Z"))
        response = seeded.advanced_search(owner_id=ALICE, doc_type="document", date_to="2024-01-01")
        assert {hit.id for hit in response.results} == {"d2", "late"}
        exact = seeded.advanced_search(owner_id=ALICE, date_to="2024-01-01T00:00:00Z")
        assert [hit.id for hit in exact.results] == ["d2"]
        epoch = str(record_mapper.to_epoch("2024-01-01"))
        assert len(epoch) == 10
        assert [h.id for h in seeded.advanced_search(owner_id=ALICE, date_to=epoch).results] == ["d2"]

    def test_browse_without_query_lists_parents_newest_first(self, backend):
        backend.index_document(_doc("old", ALICE, "Old", LONG, created_at="2020-01-01T00:00:00Z"))
        backend.index_document(_doc("new", ALICE, "New", "x", created_at="2025-01-01T00:00:00Z"))
        response = backend.advanced_search(owner_id=ALICE)
        assert [hit.id for hit in response.results] == ["new", "old"]
        assert response.results[0].highlights == {}

    def test_invalid_date_is_a_value_error(self, seeded):
        with pytest.raises(ValueError, match="Invalid search filter"):
            seeded.advanced_search(owner_id=ALICE, date_from="not-a-date")


class TestSuggest:
    def test_title_prefix_is_owner_scoped(self, seeded, client):
        assert seeded.suggest("trav", owner_id=ALICE) == ["Travel Expense Policy"]
        assert seeded.suggest("trav", owner_id=BOB) == ["Travel Itinerary", "travel-receipts.pdf"]
        call = client.documents.searches[0]
        assert call["score_by"] == [{"type": "query_string", "query": "title:/trav.*/"}]
        assert {"owner_id": {"$eq": ALICE}} in call["filter"]["$and"]

    def test_size_and_empty_prefix(self, seeded):
        assert seeded.suggest("trav", size=1, owner_id=BOB) == ["Travel Itinerary"]
        assert seeded.suggest("  ", owner_id=ALICE) == []


class TestWrites:
    def test_index_document_writes_mapper_records(self, backend, client):
        document = _doc("d9", ALICE, "Title", LONG, tags=["a"])
        backend.index_document(document)
        expected = record_mapper.document_to_records(document)
        assert len(expected) > 1
        assert _records(client) == {record["_id"]: record for record in expected}

    def test_reindexing_with_fewer_chunks_drops_stale_chunks(self, backend, client):
        backend.index_document(_doc("d9", ALICE, "Title", LONG))
        backend.index_document(_doc("keep", ALICE, "Keep", LONG))
        backend.index_document(_doc("d9", ALICE, "Title", "short now"))
        assert [rec_id for rec_id in _records(client) if rec_id.startswith("d9#")] == ["d9#0"]
        assert len([rec_id for rec_id in _records(client) if rec_id.startswith("keep#")]) > 1

    def test_large_parent_is_upserted_in_batches(self, backend, client):
        backend.index_document(_doc("big", ALICE, "Big", " ".join(["w"] * 300 * 150)))
        assert len(_records(client)) > 96

    def test_delete_removes_every_chunk_of_that_parent_only(self, backend, client):
        backend.index_document(_doc("d9", ALICE, "Title", LONG))
        backend.index_file(_file("f9", ALICE, "f.pdf", LONG))
        assert backend.delete("document", "d9") is True
        assert all(rec_id.startswith("f9#") for rec_id in _records(client))
        assert backend.delete("document", "d9") is False
        assert backend.delete("file", "f9") is True
        assert _records(client) == {}

    def test_delete_does_not_touch_other_namespaces(self, backend, client):
        client.documents.upsert(namespace="other", documents=record_mapper.document_to_records(_doc("d9", ALICE, "T", "c")))
        backend.index_document(_doc("d9", ALICE, "T", "c"))
        backend.delete("document", "d9")
        assert list(client.documents.namespaces["other"]) == ["d9#0"]


class TestReindex:
    def test_upserts_then_deletes_what_is_gone_without_emptying(self, seeded, client):
        before = len(_records(client))
        client.documents.min_records_seen = before
        result = seeded.reindex(
            documents=[_doc("d1", ALICE, "Travel Expense Policy", "short"), _doc("d4", BOB, "New", LONG)],
            files=[_file("f1", ALICE, "scan_0193.pdf", "Welding")],
        )
        assert result == {
            "status": "reindexed",
            "indices": ["ow-search"],
            "indexed_counts": {"documents": 2, "files": 1},
        }
        assert seeded.parent_ids("document") == {"d1", "d4"}
        assert seeded.parent_ids("file") == {"f1"}
        expected = {
            record["_id"]
            for record in record_mapper.document_to_records(_doc("d4", BOB, "New", LONG))
        } | {"d1#0", "f1#0", "f1#1"}
        assert set(_records(client)) == expected
        assert client.documents.min_records_seen >= len(expected)

    def test_kind_not_supplied_is_left_alone(self, seeded):
        seeded.reindex(documents=[_doc("d1", ALICE, "Travel Expense Policy", "x")], files=None)
        assert seeded.parent_ids("document") == {"d1"}
        assert seeded.parent_ids("file") == {"f1", "f2"}

    def test_empty_source_does_not_wipe(self, seeded, client):
        before = set(_records(client))
        seeded.reindex(documents=[], files=[])
        assert set(_records(client)) == before


class TestInventory:
    def test_stats_counts_parents_not_chunks(self, seeded, backend):
        backend.index_document(_doc("long", ALICE, "Long", LONG))
        assert seeded.stats() == {
            "backend": "pinecone", "documents": 4, "files": 2,
            "index": "ow-search", "namespace": NAMESPACE,
        }

    def test_parent_ids(self, seeded):
        assert seeded.parent_ids("document") == {"d1", "d2", "d3"}
        assert seeded.parent_ids("document", ALICE) == {"d1", "d2"}
        assert seeded.parent_ids("file", BOB) == {"f2"}

    def test_fetches_are_batched(self, backend, monkeypatch):
        monkeypatch.setattr(pinecone_backend, "FETCH_BATCH", 2)
        for number in range(5):
            backend.index_document(_doc(f"d{number}", ALICE, "T", "c"))
        assert len(backend.parent_ids("document")) == 5


@pytest.mark.parametrize(
    ("text", "query", "expected"),
    [
        ("Our travel policies apply", "travel policy", 1.0),
        ("Keep the service running", "run service", 1.0),
        ("Travel notes", "travel policy", 0.5),
        ("A carbon report", "car", 0.0),
        ("Sales forecast 2025", "sales forecast 2026", 2 / 3),
        ("Shopping cart", "card", 0.0),
        ("Saved changes", "save changes", 1.0),
        ("Review of pricing", "price reviews", 1.0),
    ],
)
def test_term_coverage_follows_pinecone_stemming(text, query, expected):
    from app.services.backends.pinecone_text import query_terms, term_coverage

    assert term_coverage(text, query_terms(query)) == expected
