"""Document list and search return only the caller's own documents."""

import uuid
from collections.abc import AsyncGenerator

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.main import app
from tests.conftest import TEST_JWT_SECRET, bearer_auth

LIST_PATHS = ["/api/v1/documents/", "/api/v1/documents"]


@pytest.fixture
def victim_id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def attacker_id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
async def anon(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    async def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest.fixture
async def seeded(anon: AsyncClient, victim_id: uuid.UUID, attacker_id: uuid.UUID) -> str:
    for owner, title in ((victim_id, "Alice secret plan"), (attacker_id, "Mallory notes")):
        resp = await anon.post(
            "/api/v1/documents/",
            json={"title": title, "content": "a private body"},
            auth=bearer_auth(owner),
        )
        assert resp.status_code == 201
    return "Alice secret plan"


def _titles(resp) -> set[str]:
    assert resp.status_code == 200, resp.text
    return {item["title"] for item in resp.json()["items"]}


@pytest.mark.asyncio
async def test_search_excludes_other_users_documents(anon, seeded, attacker_id):
    resp = await anon.get(
        "/api/v1/documents/search", params={"q": "a"}, auth=bearer_auth(attacker_id)
    )
    assert _titles(resp) == {"Mallory notes"}
    assert resp.json()["total"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("path", LIST_PATHS)
@pytest.mark.parametrize("extra", [{}, {"title": "a"}])
async def test_list_excludes_other_users_documents(anon, seeded, attacker_id, path, extra):
    resp = await anon.get(path, params=extra, auth=bearer_auth(attacker_id))
    assert _titles(resp) == {"Mallory notes"}


@pytest.mark.asyncio
@pytest.mark.parametrize("path", LIST_PATHS)
@pytest.mark.parametrize("extra", [{}, {"title": "Alice"}])
async def test_list_rejects_foreign_owner_id(anon, seeded, victim_id, attacker_id, path, extra):
    resp = await anon.get(
        path, params={"owner_id": str(victim_id), **extra}, auth=bearer_auth(attacker_id)
    )
    assert resp.status_code == 403
    assert seeded not in resp.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "params"),
    [("/api/v1/documents/search", {"q": "a"})] + [(p, {}) for p in LIST_PATHS],
)
async def test_unauthenticated_list_and_search_rejected(anon, seeded, path, params):
    resp = await anon.get(path, params=params)
    assert resp.status_code == 401
    assert seeded not in resp.text


@pytest.mark.asyncio
async def test_hs512_token_is_scoped_to_its_user(anon, seeded, attacker_id):
    token = jwt.encode({"sub": str(attacker_id)}, TEST_JWT_SECRET, algorithm="HS512")
    resp = await anon.get(
        "/api/v1/documents/", headers={"Authorization": f"Bearer {token}"}
    )
    assert _titles(resp) == {"Mallory notes"}
