"""End-to-end checks for the MeiliSearch -> Pinecone search migration.

Runs against the gateway with the seeded demo corpus, for whatever
``SEARCH_BACKEND`` the stack runs (set the same value in the test
environment; default ``pinecone``, as in docker-compose.yml). Inputs live outside the repository:

* ``SEARCH_DEMO_KIT``: folder with ``golden_queries.json`` and ``golden_docs.json``
* ``SEARCH_DEMO_STATE``: folder with the seed ``manifest.json``
  (default ``/home/ubuntu/search-demo/state``)

Every test is skipped when ``SEARCH_DEMO_KIT`` is unset.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

KIT = os.getenv("SEARCH_DEMO_KIT", "").strip()
STATE = Path(os.getenv("SEARCH_DEMO_STATE", "").strip() or "/home/ubuntu/search-demo/state")
# Same default as docker-compose.yml.
BACKEND = os.getenv("SEARCH_BACKEND", "pinecone").strip().lower() or "pinecone"

pytestmark = [
    pytest.mark.api_flow,
    pytest.mark.skipif(not KIT, reason="SEARCH_DEMO_KIT is not set"),
]

pinecone_only = pytest.mark.skipif(
    BACKEND != "pinecone", reason=f"needs SEARCH_BACKEND=pinecone (stack runs {BACKEND})"
)

RESPONSE_KEYS = {"results", "total", "page", "page_size", "query"}
HIT_REQUIRED = {"id", "title", "content_snippet", "type", "owner_id", "tags", "score", "highlights"}
HIT_OPTIONAL = {"created_at", "updated_at", "mime_type", "folder_id", "size"}
TOP_K = 10


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _golden_queries() -> list[dict[str, Any]]:
    if not KIT:
        return []
    return _load(Path(KIT) / "golden_queries.json").get("queries", [])


QUERIES = _golden_queries()


def _of_kind(*kinds: str) -> list[Any]:
    return [pytest.param(q, id=q["id"]) for q in QUERIES if q["kind"] in kinds and q["expected"]]


class Demo:
    """The seeded corpus: manifest users logged in through the gateway."""

    def __init__(self, client: httpx.Client, manifest: dict[str, Any], golden: dict[str, Any]):
        self.client = client
        self.users: dict[str, dict[str, Any]] = manifest["users"]
        self.items: dict[str, dict[str, Any]] = manifest["items"]
        self.titles = {
            row["key"]: row.get("title") or row.get("name")
            for row in [*golden.get("documents", []), *golden.get("files", [])]
        }
        self._tokens: dict[str, str] = {}

    def headers(self, user_key: str) -> dict[str, str]:
        if user_key not in self._tokens:
            user = self.users[user_key]
            response = self.client.post(
                "/api/v1/auth/login", json={"email": user["email"], "password": user["password"]}
            )
            assert response.status_code == 200, f"login failed for {user_key}: {response.status_code}"
            body = response.json()
            self._tokens[user_key] = body.get("accessToken") or body["access_token"]
        return {"Authorization": f"Bearer {self._tokens[user_key]}"}

    def user_id(self, user_key: str) -> str:
        return str(self.users[user_key]["id"])

    def item_id(self, key: str) -> str:
        return str(self.items[key]["id"])

    def kind(self, key: str) -> str:
        return self.items[key]["kind"]

    def own_titles(self, user_key: str) -> set[str]:
        return {
            self.titles[key]
            for key, item in self.items.items()
            if item["owner"] == user_key and key in self.titles
        }

    def search(self, user_key: str, query: str, **params: Any) -> dict[str, Any]:
        response = self.client.get(
            "/api/v1/search/", headers=self.headers(user_key), params={"q": query, **params}
        )
        assert response.status_code == 200, response.text
        return response.json()

    def advanced(self, user_key: str, **body: Any) -> dict[str, Any]:
        response = self.client.post(
            "/api/v1/search/advanced", headers=self.headers(user_key), json=body
        )
        assert response.status_code == 200, response.text
        return response.json()

    def suggest(self, user_key: str, prefix: str) -> list[str]:
        response = self.client.get(
            "/api/v1/search/suggest", headers=self.headers(user_key), params={"q": prefix}
        )
        assert response.status_code == 200, response.text
        return response.json()["suggestions"]


@pytest.fixture(scope="module")
def demo(base_url: str) -> Iterator[Demo]:
    manifest_path = STATE / "manifest.json"
    if not manifest_path.is_file():
        pytest.skip(f"seed manifest not found: {manifest_path}")
    timeout = httpx.Timeout(30.0, connect=3.0)
    with httpx.Client(base_url=base_url, timeout=timeout, follow_redirects=False) as client:
        try:
            client.get("/health")
        except httpx.HTTPError as exc:
            pytest.skip(f"OtterWorks API gateway is not reachable: {exc}")
        yield Demo(client, _load(manifest_path), _load(Path(KIT) / "golden_docs.json"))


def _first_query(demo: Demo, item_kind: str) -> dict[str, Any]:
    for query in QUERIES:
        if query["kind"] == "exact" and demo.kind(query["expected"][0]) == item_kind:
            return query
    pytest.skip(f"no exact golden query targets a {item_kind}")


def _ids(payload: dict[str, Any]) -> list[str]:
    return [str(hit["id"]) for hit in payload["results"]]


def _assert_response_shape(payload: dict[str, Any], query: str, page: int, page_size: int) -> None:
    assert set(payload) == RESPONSE_KEYS
    assert payload["query"] == query
    assert payload["page"] == page
    assert payload["page_size"] == page_size
    assert isinstance(payload["total"], int)
    assert payload["total"] >= len(payload["results"])
    assert len(payload["results"]) <= page_size
    for hit in payload["results"]:
        assert HIT_REQUIRED <= set(hit) <= HIT_REQUIRED | HIT_OPTIONAL, sorted(hit)
        assert hit["type"] in ("document", "file")
        assert isinstance(hit["id"], str) and hit["id"]
        assert isinstance(hit["title"], str) and hit["title"]
        assert isinstance(hit["content_snippet"], str)
        assert isinstance(hit["owner_id"], str) and hit["owner_id"]
        assert isinstance(hit["tags"], list)
        assert isinstance(hit["score"], (int, float))
        assert isinstance(hit["highlights"], dict)
        for field, fragments in hit["highlights"].items():
            assert field in ("title", "content", "name"), field
            assert isinstance(fragments, list)
            assert all(isinstance(fragment, str) for fragment in fragments)
        assert hit["created_at"] and hit["updated_at"]
        if hit["type"] == "file":
            assert isinstance(hit["mime_type"], str) and hit["mime_type"]
            assert isinstance(hit["size"], int)
            assert "title" not in hit["highlights"]
        else:
            assert "name" not in hit["highlights"]


# --- response shape ---------------------------------------------------------


def test_search_response_shape_for_a_document(demo: Demo):
    query = _first_query(demo, "document")
    target = demo.item_id(query["expected"][0])

    payload = demo.search(query["user"], query["query"], size=TOP_K)

    _assert_response_shape(payload, query["query"], 1, TOP_K)
    hit = next(hit for hit in payload["results"] if hit["id"] == target)
    assert hit["type"] == "document"
    assert hit["title"] == demo.titles[query["expected"][0]]
    assert hit["owner_id"] == demo.user_id(query["user"])
    assert any("<em>" in fragment for fragment in hit["highlights"].get("title", []))


def test_search_response_shape_for_a_file(demo: Demo):
    query = _first_query(demo, "file")
    target = demo.item_id(query["expected"][0])

    payload = demo.search(query["user"], query["query"], type="file", size=TOP_K)

    _assert_response_shape(payload, query["query"], 1, TOP_K)
    assert {hit["type"] for hit in payload["results"]} == {"file"}
    hit = next(hit for hit in payload["results"] if hit["id"] == target)
    assert hit["title"] == demo.titles[query["expected"][0]]
    assert hit["owner_id"] == demo.user_id(query["user"])
    assert any("<em>" in fragment for fragment in hit["highlights"].get("name", []))


def test_advanced_search_response_shape(demo: Demo):
    query = _first_query(demo, "document")
    target = demo.item_id(query["expected"][0])

    payload = demo.advanced(query["user"], q=query["query"], type="document", page=1, size=TOP_K)

    _assert_response_shape(payload, query["query"], 1, TOP_K)
    assert target in _ids(payload)
    assert {hit["type"] for hit in payload["results"]} == {"document"}


def test_suggest_response_shape(demo: Demo):
    query = _first_query(demo, "document")
    title = demo.titles[query["expected"][0]]
    prefix = title.split()[0][:4]

    response = demo.client.get(
        "/api/v1/search/suggest", headers=demo.headers(query["user"]), params={"q": prefix}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"suggestions", "query"}
    assert body["query"] == prefix
    assert all(isinstance(item, str) for item in body["suggestions"])
    assert len(body["suggestions"]) <= 10
    assert len(set(body["suggestions"])) == len(body["suggestions"])
    assert title in demo.suggest(query["user"], title)
    assert demo.suggest(query["user"], prefix[:1]) == []


def test_search_errors_keep_their_shape(demo: Demo):
    headers = demo.headers(next(iter(demo.users)))
    missing = demo.client.get("/api/v1/search/", headers=headers)
    assert missing.status_code == 400
    assert "error" in missing.json()
    bad_page = demo.client.get("/api/v1/search/", headers=headers, params={"q": "x", "page": "one"})
    assert bad_page.status_code == 400
    assert "error" in bad_page.json()
    anonymous = demo.client.get("/api/v1/search/", params={"q": "x"})
    assert anonymous.status_code == 401


# --- exact queries ----------------------------------------------------------


@pytest.mark.parametrize("query", _of_kind("exact"))
def test_exact_query_finds_its_target(demo: Demo, query: dict[str, Any]):
    for key in query["expected"]:
        target = demo.item_id(key)
        if demo.kind(key) == "file":
            # File names must be findable among files on every backend.
            files = demo.search(query["user"], query["query"], type="file", size=TOP_K)
            assert target in _ids(files), f"{key} not in the top {TOP_K} files"
            if BACKEND != "pinecone":
                # MeiliSearch lists every document hit before any file hit, so a
                # file can fall outside the unfiltered top 10 (baseline recall 0.941).
                continue
        payload = demo.search(query["user"], query["query"], size=TOP_K)
        assert target in _ids(payload), f"{key} not in the top {TOP_K} for {query['query']!r}"


# --- tenant isolation -------------------------------------------------------


@pytest.mark.parametrize("query", [pytest.param(q, id=q["id"]) for q in QUERIES if q["forbidden"]])
def test_isolation_query_returns_nothing_forbidden(demo: Demo, query: dict[str, Any]):
    caller = demo.user_id(query["user"])
    forbidden = {demo.item_id(key) for key in query["forbidden"]}

    for payload in (
        demo.search(query["user"], query["query"], size=100),
        demo.advanced(query["user"], q=query["query"], size=100),
    ):
        assert not forbidden & set(_ids(payload))
        assert {hit["owner_id"] for hit in payload["results"]} <= {caller}

    for key in query["expected"]:
        assert demo.item_id(key) in _ids(demo.search(query["user"], query["query"], size=TOP_K))

    forbidden_titles = {demo.titles[key] for key in query["forbidden"]} - demo.own_titles(query["user"])
    for prefix in {query["query"], query["query"].split()[0], query["query"][:3]}:
        assert not forbidden_titles & set(demo.suggest(query["user"], prefix)), prefix


@pytest.mark.parametrize("query", [pytest.param(q, id=q["id"]) for q in QUERIES])
def test_every_golden_query_only_returns_the_callers_items(demo: Demo, query: dict[str, Any]):
    payload = demo.search(query["user"], query["query"], size=100)
    assert {hit["owner_id"] for hit in payload["results"]} <= {demo.user_id(query["user"])}


def test_cross_owner_probe_cannot_read_another_owner(demo: Demo):
    """A caller who names another owner in headers, params or body still sees only their own."""
    probe = next(q for q in QUERIES if q["kind"] == "isolation" and not q["expected"])
    attacker = probe["user"]
    victim_key = probe["forbidden"][0]
    victim = demo.user_id(demo.items[victim_key]["owner"])
    victim_ids = {demo.item_id(key) for key in probe["forbidden"]}
    victim_titles = {demo.titles[key] for key in probe["forbidden"]}
    spoofed = {
        **demo.headers(attacker),
        "X-User-ID": victim,
        "X-Owner-ID": victim,
        "X-Forwarded-User": victim,
    }
    queries = [probe["query"], *victim_titles]

    for query in queries:
        responses = [
            demo.client.get(
                "/api/v1/search/",
                headers=spoofed,
                params={"q": query, "owner_id": victim, "size": 100},
            ),
            demo.client.get(
                "/api/v1/search/",
                headers=spoofed,
                params={"q": query, "owner_id": victim, "type": "file", "size": 100},
            ),
            demo.client.post(
                "/api/v1/search/advanced",
                headers=spoofed,
                json={"q": query, "owner_id": victim, "size": 100},
            ),
            demo.client.post(
                "/api/v1/search/advanced", headers=spoofed, json={"owner_id": victim, "size": 100}
            ),
        ]
        for response in responses:
            assert response.status_code == 200, response.text
            payload = response.json()
            assert not victim_ids & set(_ids(payload))
            assert victim not in {hit["owner_id"] for hit in payload["results"]}

        suggest = demo.client.get(
            "/api/v1/search/suggest", headers=spoofed, params={"q": query, "owner_id": victim}
        )
        assert suggest.status_code == 200, suggest.text
        leaked = victim_titles - demo.own_titles(attacker)
        assert not leaked & set(suggest.json()["suggestions"])


# --- paging and size clamping -----------------------------------------------


@pytest.fixture(scope="module")
def broad(demo: Demo) -> tuple[str, str, int]:
    """A (user, query, total) with enough hits to page through."""
    user = QUERIES[0]["user"]
    for term in ("plan", "report", "review", "update", "notes", "a"):
        total = demo.search(user, term, type="document", size=1)["total"]
        if total >= 25:
            return user, term, total
    pytest.skip("no broad query with 25+ hits in the seeded corpus")


def test_paging_returns_disjoint_pages(demo: Demo, broad: tuple[str, str, int]):
    user, term, total = broad
    first = demo.search(user, term, type="document", page=1, size=5)
    second = demo.search(user, term, type="document", page=2, size=5)

    _assert_response_shape(first, term, 1, 5)
    _assert_response_shape(second, term, 2, 5)
    assert len(first["results"]) == 5 and len(second["results"]) == 5
    assert not set(_ids(first)) & set(_ids(second))
    assert first["total"] == second["total"] == total
    assert _ids(demo.search(user, term, type="document", page=1, size=10)) == _ids(first) + _ids(second)

    beyond = demo.search(user, term, type="document", page=total // 5 + 5, size=5)
    assert beyond["results"] == []


def test_page_and_size_are_clamped(demo: Demo, broad: tuple[str, str, int]):
    user, term, total = broad

    huge = demo.search(user, term, type="document", size=500)
    assert huge["page_size"] == 100
    assert len(huge["results"]) == min(total, 100)
    tiny = demo.search(user, term, type="document", size=0)
    assert tiny["page_size"] == 1 and len(tiny["results"]) == 1
    assert demo.search(user, term, page=0, size=5)["page"] == 1
    assert demo.search(user, term, page=-3, size=5)["page"] == 1

    advanced = demo.advanced(user, q=term, type="document", page=0, size=500)
    assert advanced["page"] == 1 and advanced["page_size"] == 100
    assert len(advanced["results"]) == min(total, 100)
    assert demo.advanced(user, q=term, size=-4)["page_size"] == 1

    for params in ({"page": "x"}, {"size": "many"}):
        response = demo.client.get(
            "/api/v1/search/", headers=demo.headers(user), params={"q": term, **params}
        )
        assert response.status_code == 400
    response = demo.client.post(
        "/api/v1/search/advanced", headers=demo.headers(user), json={"q": term, "size": "many"}
    )
    assert response.status_code == 400


# --- writes through the gateway become visible, then disappear ---------------


def _token(prefix: str) -> str:
    # Letters only: MeiliSearch splits words on digits-and-punctuation differently per field.
    letters = "".join(chr(ord("a") + int(ch, 16)) for ch in uuid.uuid4().hex[:12])
    return f"{prefix}{letters}"


def _find(api_client, headers: dict[str, str], query: str, item_id: str, **params: Any):
    response = api_client.client.get(
        "/api/v1/search/", headers=headers, params={"q": query, "size": TOP_K, **params}
    )
    assert response.status_code == 200, response.text
    return next((hit for hit in response.json()["results"] if hit["id"] == item_id), None)


def _suggestions(api_client, headers: dict[str, str], prefix: str) -> list[str]:
    response = api_client.client.get("/api/v1/search/suggest", headers=headers, params={"q": prefix})
    assert response.status_code == 200, response.text
    return response.json()["suggestions"]


@pytest.fixture()
def remove_leftovers(api_client) -> Iterator[list[tuple[str, dict[str, str]]]]:
    """Delete what a test created, as its owner, even when the test fails midway."""
    leftovers: list[tuple[str, dict[str, str]]] = []
    yield leftovers
    for path, headers in reversed(leftovers):
        api_client.client.delete(path, headers=headers)


def test_document_create_update_delete_through_the_gateway(api_client, demo: Demo, remove_leftovers):
    owner = api_client.register_user("search-migration-doc")
    stranger = api_client.register_user("search-migration-stranger")
    first, second = _token("mig"), _token("mig")
    title = f"{first} launch checklist"

    document = api_client.create_document(owner, title=title, content=f"Body mentions {first} twice.")
    doc_id = str(document["id"])
    remove_leftovers.append((f"/api/v1/documents/{doc_id}", owner.auth_headers))

    hit = api_client.poll_until(
        lambda: _find(api_client, owner.auth_headers, first, doc_id),
        description="created document to appear in search",
    )
    assert hit["type"] == "document"
    assert hit["title"] == title
    assert hit["owner_id"] == owner.id
    assert HIT_REQUIRED <= set(hit) <= HIT_REQUIRED | HIT_OPTIONAL
    api_client.poll_until(
        lambda: title in _suggestions(api_client, owner.auth_headers, first[:6]),
        description="created document title to appear in suggest",
    )
    assert _find(api_client, stranger.auth_headers, first, doc_id) is None
    assert title not in _suggestions(api_client, stranger.auth_headers, first[:6])

    new_title = f"{second} retired checklist"
    update = api_client.client.patch(
        f"/api/v1/documents/{doc_id}",
        headers=owner.auth_headers,
        json={"title": new_title, "content": f"Body now mentions {second} only."},
    )
    assert update.status_code == 200, update.text

    updated = api_client.poll_until(
        lambda: _find(api_client, owner.auth_headers, second, doc_id),
        lambda found: bool(found) and found["title"] == new_title,
        description="updated document to appear in search with its new title",
    )
    assert second in updated["content_snippet"] or second in json.dumps(updated["highlights"])
    api_client.poll_until(
        lambda: new_title in _suggestions(api_client, owner.auth_headers, second[:6]),
        description="updated document title to appear in suggest",
    )
    stale = _find(api_client, owner.auth_headers, first, doc_id)
    assert stale is None or stale["title"] == new_title

    delete = api_client.client.delete(f"/api/v1/documents/{doc_id}", headers=owner.auth_headers)
    assert delete.status_code == 204, delete.text
    api_client.created_documents.remove(doc_id)

    api_client.poll_until(
        lambda: _find(api_client, owner.auth_headers, second, doc_id) is None
        and _find(api_client, owner.auth_headers, first, doc_id) is None
        and new_title not in _suggestions(api_client, owner.auth_headers, second[:6]),
        description="deleted document to disappear from search and suggest",
    )


def test_file_upload_and_trash_through_the_gateway(api_client, demo: Demo, remove_leftovers):
    owner = api_client.register_user("search-migration-file")
    stranger = api_client.register_user("search-migration-stranger")
    stem, phrase = _token("mig"), _token("body")
    name = f"{stem}.txt"
    body = f"Quarterly maintenance summary. Reference phrase {phrase} appears only in the body.".encode()

    upload = api_client.client.post(
        "/api/v1/files/upload",
        headers=owner.auth_headers,
        files={"file": (name, body, "text/plain")},
    )
    assert upload.status_code == 201, upload.text
    file_id = str(upload.json()["file"]["id"])
    remove_leftovers.append((f"/api/v1/files/{file_id}", owner.auth_headers))

    hit = api_client.poll_until(
        lambda: _find(api_client, owner.auth_headers, stem, file_id),
        description="uploaded file to appear in search",
    )
    assert hit["type"] == "file"
    assert hit["title"] == name
    assert hit["owner_id"] == owner.id
    assert hit["mime_type"] == "text/plain"
    assert hit["size"] == len(body)
    assert HIT_REQUIRED <= set(hit) <= HIT_REQUIRED | HIT_OPTIONAL
    api_client.poll_until(
        lambda: name in _suggestions(api_client, owner.auth_headers, stem[:6]),
        description="uploaded file name to appear in suggest",
    )
    assert _find(api_client, owner.auth_headers, stem, file_id, type="file") is not None
    assert _find(api_client, owner.auth_headers, stem, file_id, type="document") is None
    assert _find(api_client, stranger.auth_headers, stem, file_id) is None
    assert name not in _suggestions(api_client, stranger.auth_headers, stem[:6])

    if BACKEND == "pinecone":
        api_client.poll_until(
            lambda: _find(api_client, owner.auth_headers, phrase, file_id),
            description="uploaded file to be found by its body text",
        )
        assert _find(api_client, stranger.auth_headers, phrase, file_id) is None

    trash = api_client.client.post(f"/api/v1/files/{file_id}/trash", headers=owner.auth_headers)
    assert trash.status_code in (200, 204), trash.text

    api_client.poll_until(
        lambda: _find(api_client, owner.auth_headers, stem, file_id) is None
        and _find(api_client, owner.auth_headers, phrase, file_id) is None
        and name not in _suggestions(api_client, owner.auth_headers, stem[:6]),
        description="trashed file to disappear from search and suggest",
    )


# --- what only the Pinecone backend can do ----------------------------------


# Paraphrase queries share no words with their target, so a few stay out of
# reach of the embedding model among near-duplicate filler. The gate is recall
# across the set (MeiliSearch scores 0 on it), not every single query.
SEMANTIC_MIN_RECALL = 0.8


@pinecone_only
def test_semantic_queries_find_their_targets(demo: Demo):
    queries = [param.values[0] for param in _of_kind("semantic")]
    missed = []
    for query in queries:
        ids = _ids(demo.search(query["user"], query["query"], size=TOP_K))
        if not all(demo.item_id(key) in ids for key in query["expected"]):
            missed.append(f"{query['id']} {query['query']!r}")
    recall = 1 - len(missed) / len(queries)
    assert recall >= SEMANTIC_MIN_RECALL, (
        f"semantic recall@{TOP_K} is {recall:.3f}, below {SEMANTIC_MIN_RECALL}; missed: {missed}"
    )


@pinecone_only
@pytest.mark.parametrize("query", _of_kind("file_content"))
def test_file_content_query_finds_its_target(demo: Demo, query: dict[str, Any]):
    ids = _ids(demo.search(query["user"], query["query"], size=TOP_K))
    for key in query["expected"]:
        assert demo.item_id(key) in ids, f"{key} not in the top {TOP_K} for {query['query']!r}"
