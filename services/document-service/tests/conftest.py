"""Shared test fixtures."""

import os
import secrets
import time
import uuid
from collections.abc import AsyncGenerator, Callable

import pytest
from httpx import ASGITransport, AsyncClient, Request
from joserfc import jwt
from joserfc.jwk import OctKey
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.document import Comment, Document, DocumentVersion, Template  # noqa: F401

TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"

# app.api.documents reads the OIDC settings at request time. Set them here, before any
# test module is imported, so token validation does not depend on collection order.
TEST_OIDC_ISSUER = "http://auth-service.test"
TEST_OIDC_CLIENT_ID = "otterworks-test"
TEST_OIDC_CLIENT_SECRET = secrets.token_hex(32)
os.environ["OIDC_ISSUER"] = TEST_OIDC_ISSUER
os.environ["OIDC_CLIENT_ID"] = TEST_OIDC_CLIENT_ID
os.environ["OIDC_CLIENT_SECRET"] = TEST_OIDC_CLIENT_SECRET


def make_access_token(
    user_id: uuid.UUID | str, secret: str = TEST_OIDC_CLIENT_SECRET, **claims: object
) -> str:
    """Sign an OIDC access token the way auth-service issues them."""
    payload = {
        "iss": TEST_OIDC_ISSUER,
        "aud": [TEST_OIDC_CLIENT_ID],
        "sub": str(user_id),
        "iat": int(time.time()),
        "exp": int(time.time()) + 3600,
        "type": "access",
        **claims,
    }
    return jwt.encode({"alg": "HS256"}, payload, OctKey.import_key(secret))

engine = create_async_engine(TEST_DATABASE_URL, echo=False)
TestingSessionLocal = async_sessionmaker(
    engine, class_=AsyncSession, expire_on_commit=False
)


@pytest.fixture(autouse=True)
async def setup_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    async with TestingSessionLocal() as session:
        yield session


def bearer_auth(user_id: uuid.UUID) -> Callable[[Request], Request]:
    """httpx auth flow signing every request as ``user_id``.

    A request that sets its own ``Authorization`` header keeps it; one passing
    ``auth=None`` is sent unauthenticated.
    """
    token = make_access_token(user_id)

    def _apply(request: Request) -> Request:
        request.headers.setdefault("Authorization", f"Bearer {token}")
        return request

    return _apply


@pytest.fixture
async def client(
    db_session: AsyncSession, owner_id: uuid.UUID
) -> AsyncGenerator[AsyncClient, None]:
    async def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test", auth=bearer_auth(owner_id)
    ) as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest.fixture
def owner_id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def folder_id() -> uuid.UUID:
    return uuid.uuid4()
