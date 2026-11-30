"""Shared fixtures.

API tests run against PostgreSQL, like production: they use DATABASE_URL with `_test`
appended to the database name, create that database if needed and migrate it with Alembic.
Inside the stack: `docker compose exec backend pytest`.
"""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import httpx2
import pytest
from alembic import command
from alembic.config import Config
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import URL, make_url, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import Settings, get_settings
from app.main import create_app

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_MAX_CHANNELS = 3


async def create_database(url: URL) -> None:
    admin = create_async_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        exists = await conn.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": url.database}
        )
        if not exists:
            await conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    await admin.dispose()


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="session")
def test_settings() -> Settings:
    settings = get_settings()
    url = make_url(settings.database_url)
    url = url.set(database=f"{url.database}_test")
    asyncio.run(create_database(url))

    database_url = url.render_as_string(hide_password=False)
    alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    command.upgrade(alembic_cfg, "head")
    return settings.model_copy(
        update={
            "database_url": database_url,
            "max_channels": TEST_MAX_CHANNELS,
            # API tests run without ffmpeg workers; tests/test_supervisor.py covers those.
            "streaming_enabled": False,
        }
    )


@pytest.fixture
def clean_database(test_settings: Settings) -> None:
    """For synchronous tests (TestClient): start from empty tables."""

    async def truncate() -> None:
        engine = create_async_engine(test_settings.database_url)
        async with engine.begin() as conn:
            await conn.execute(
                text("TRUNCATE cameras, camera_status, camera_events RESTART IDENTITY CASCADE")
            )
        await engine.dispose()

    asyncio.run(truncate())


@pytest.fixture
async def app(test_settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(test_settings)
    async with LifespanManager(app):
        async with app.state.sessionmaker() as session:
            await session.execute(
                text("TRUNCATE cameras, camera_status, camera_events RESTART IDENTITY CASCADE")
            )
            await session.commit()
        yield app


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx2.AsyncClient]:
    transport = httpx2.ASGITransport(app=app)
    async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
