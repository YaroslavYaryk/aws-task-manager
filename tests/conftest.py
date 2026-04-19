import os
from unittest.mock import patch

import fakeredis.aioredis
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.pool import NullPool
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.deps import get_db
from app.db.base import Base
from app.main import app

TEST_DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+asyncpg://postgres:password@localhost:5433/taskmanager_test",
)

test_engine = create_async_engine(TEST_DATABASE_URL, echo=False, poolclass=NullPool)
TestSessionLocal = async_sessionmaker(test_engine, expire_on_commit=False)


# ── Database setup/teardown ───────────────────────────────────────────────────

@pytest_asyncio.fixture(scope="session", autouse=True)
async def setup_database():
    """Create all tables once for the entire test session, drop them after."""
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


# ── Per-test fixtures ─────────────────────────────────────────────────────────

@pytest_asyncio.fixture
async def db() -> AsyncSession:
    """Provide a session for the test, then delete all rows after it closes."""
    async with TestSessionLocal() as session:
        yield session
    # Session is now fully closed — safe to truncate without conflicts
    async with test_engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            await conn.execute(table.delete())


@pytest_asyncio.fixture
async def fake_redis():
    """In-memory Redis — no real Redis required in CI."""
    return fakeredis.aioredis.FakeRedis(decode_responses=True)


@pytest_asyncio.fixture
async def client(db, fake_redis):
    """HTTP test client with DB and Redis dependencies overridden."""
    async def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db

    with patch("app.services.redis_client.get_client", return_value=fake_redis):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as ac:
            yield ac

    app.dependency_overrides.clear()


# ── Reusable helpers ──────────────────────────────────────────────────────────

DEFAULT_USER = {
    "email": "test@example.com",
    "username": "testuser",
    "password": "testpass1",
    "full_name": "Test User",
}


@pytest_asyncio.fixture
async def registered_user(client):
    resp = await client.post("/api/v1/auth/register", json=DEFAULT_USER)
    assert resp.status_code == 201
    return resp.json()


@pytest_asyncio.fixture
async def auth_headers(client, registered_user):
    resp = await client.post(
        "/api/v1/auth/login",
        data={"username": DEFAULT_USER["email"], "password": DEFAULT_USER["password"]},
    )
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest_asyncio.fixture
async def project(client, auth_headers):
    resp = await client.post(
        "/api/v1/projects/",
        json={"name": "Test Project", "description": "A test project"},
        headers=auth_headers,
    )
    assert resp.status_code == 201
    return resp.json()
