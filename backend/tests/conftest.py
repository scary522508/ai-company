"""Test configuration and shared fixtures.

Uses an in-memory SQLite database (via aiosqlite) for fast, isolated tests.
All database-dependent tests should use the `db_session` fixture.

Note: SQLite does not support PostgreSQL's ARRAY type. We replace it at the
SQLAlchemy Type level before table creation.
"""
import asyncio
import os
import pytest
import pytest_asyncio
from unittest.mock import AsyncMock, patch

# Ensure test mode environment variables are set BEFORE any app imports
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/1")

# Patch PostgreSQL ARRAY to JSON before any model imports
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

class _SQLiteArrayCompat:
    """Pretend to be ARRAY but compile as JSON for SQLite."""
    def __new__(cls, *args, **kwargs):
        from sqlalchemy import JSON, TypeDecorator
        class ArrayAsJSON(TypeDecorator):
            impl = JSON
            cache_ok = True
        return ArrayAsJSON()

ARRAY.__new__ = staticmethod(lambda *a, **kw: _SQLiteArrayCompat(*a, **kw))
ARRAY.__class_getitem__ = classmethod(lambda cls, item_type: _SQLiteArrayCompat(item_type))

# Patch JSONB to JSON for SQLite compatibility
_OriginalJSONB = JSONB.__new__

def _SQLiteJSONBCompat(*args, **kwargs):
    from sqlalchemy import JSON
    return JSON()

JSONB.__new__ = staticmethod(_SQLiteJSONBCompat)

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"


@pytest.fixture(scope="session")
def event_loop_policy():
    if os.name == "nt":
        return asyncio.WindowsSelectorEventLoopPolicy()
    return asyncio.DefaultEventLoopPolicy()


@pytest.fixture(scope="session")
def test_engine():
    engine = create_async_engine(TEST_DATABASE_URL, echo=False)
    yield engine
    engine.sync_engine.dispose()


@pytest.fixture(scope="session")
def test_tables(test_engine):
    from app.database import Base
    from app.models.company import Role, Company, CompanyRole, Agent, Document
    from app.models.task import Task, TaskDependency, CompanyVersion, WorkflowReview
    from app.models.log import AgentLog

    async def _create():
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    policy = asyncio.WindowsSelectorEventLoopPolicy() if os.name == "nt" else asyncio.DefaultEventLoopPolicy()
    loop = policy.new_event_loop()
    loop.run_until_complete(_create())
    loop.close()
    yield


@pytest_asyncio.fixture
async def db_session(test_engine, test_tables):
    connection = await test_engine.connect()
    transaction = await connection.begin()
    session = async_sessionmaker(
        bind=connection,
        class_=AsyncSession,
        expire_on_commit=False,
    )()

    yield session

    await session.close()
    await transaction.rollback()
    await connection.close()


@pytest.fixture
def app_client(db_session):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.database import get_db

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    with patch("app.main.ensure_preset_roles", new_callable=AsyncMock):
        with patch("app.main.load_config", return_value={}):
            with patch("app.core.tools.register_all_tools"):
                client = TestClient(app, raise_server_exceptions=False)
                yield client

    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def async_client(db_session):
    from httpx import AsyncClient, ASGITransport
    from app.main import app
    from app.database import get_db

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    with patch("app.main.ensure_preset_roles", new_callable=AsyncMock):
        with patch("app.main.load_config", return_value={}):
            with patch("app.core.tools.register_all_tools"):
                transport = ASGITransport(app=app)
                async with AsyncClient(transport=transport, base_url="http://test") as client:
                    yield client

    app.dependency_overrides.clear()


@pytest.fixture
def sample_company_data():
    return {
        "name": "TestProject",
        "description": "A test project",
        "workdir": "test_workspace",
        "requirement": "Build a simple API",
    }


@pytest.fixture
def sample_role_data():
    return {
        "role_key": "test_role",
        "display_name": "Test Role",
        "system_prompt": "You are a test role.",
        "model_provider": "anthropic",
        "model_name": "glm-5.1",
        "temperature": 0.5,
        "tools": ["file_tools"],
    }


@pytest.fixture
def sample_task_data():
    return [
        {
            "name": "Design DB Schema",
            "role_key": "backend_dev",
            "depends_on": [],
            "description": "Design the database schema",
        },
        {
            "name": "Implement API",
            "role_key": "backend_dev",
            "depends_on": ["Design DB Schema"],
            "description": "Implement REST API endpoints",
        },
        {
            "name": "Write Tests",
            "role_key": "qa_engineer",
            "depends_on": ["Implement API"],
            "description": "Write unit tests",
        },
    ]


@pytest.fixture
def sample_state():
    from app.core.state import create_initial_state
    return create_initial_state(
        company_id="12345",
        requirement="Build a todo app",
        workdir="",
    )
