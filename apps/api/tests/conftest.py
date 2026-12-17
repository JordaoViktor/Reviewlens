from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

TEST_DATABASE_URL = os.environ.get(
    "REVIEWLENS_TEST_DATABASE_URL",
    "postgresql+psycopg://localhost:5432/reviewlens_test",
)

os.environ["APP_ENV"] = "test"
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["APP_SESSION_SECRET"] = "reviewlens-test-session-secret-0123456789"
os.environ["DEMO_MODE"] = "true"
os.environ["GITHUB_ENABLED"] = "false"
os.environ["LLM_PROVIDER"] = "fake"

import httpx
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from reviewlens.api.app import create_app
from reviewlens.config import Settings, get_settings
from reviewlens.infrastructure.db import Database, set_db
from reviewlens.infrastructure.models import Base

API_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session", autouse=True)
def migrate_test_database() -> None:
    get_settings.cache_clear()
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(API_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", TEST_DATABASE_URL.replace("%", "%%"))
    command.upgrade(cfg, "head")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        app_env="test",
        demo_mode=True,
        database_url=TEST_DATABASE_URL,
        app_session_secret="reviewlens-test-session-secret-0123456789",
        preview_signing_key="reviewlens-test-preview-key-0123456789",
        artifact_dir=str(tmp_path / "artifacts"),
        scanner_scratch_dir=str(tmp_path / "scratch"),
        embedded_worker=False,
        github_enabled=False,
        publishing_enabled=False,
        llm_provider="fake",
        demo_admin_email="demo@reviewlens.local",
        demo_admin_password="DemoTestPass!12345",
        scanner_timeout_seconds=30,
        login_rate_limit_per_minute=5,
    )


@pytest.fixture
def github_settings(tmp_path: Path) -> Settings:
    return Settings(
        app_env="test",
        demo_mode=False,
        database_url=TEST_DATABASE_URL,
        app_session_secret="reviewlens-test-session-secret-0123456789",
        preview_signing_key="reviewlens-test-preview-key-0123456789",
        artifact_dir=str(tmp_path / "artifacts"),
        scanner_scratch_dir=str(tmp_path / "scratch"),
        embedded_worker=False,
        github_enabled=True,
        github_app_id="12345",
        github_private_key_path=str(tmp_path / "app.pem"),
        github_webhook_secret="test-webhook-secret-0123456789",
        publishing_enabled=True,
        llm_provider="fake",
        scanner_timeout_seconds=30,
    )


@pytest.fixture(autouse=True)
def _reset_login_limits() -> Iterator[None]:
    from reviewlens.api.deps import reset_login_rate_limits

    reset_login_rate_limits()
    yield
    reset_login_rate_limits()


@pytest_asyncio.fixture(autouse=True)
async def clean_database() -> AsyncIterator[None]:
    db = Database(Settings(app_env="test", database_url=TEST_DATABASE_URL))
    table_names = [
        table.name for table in reversed(Base.metadata.sorted_tables) if table.name != "alembic_version"
    ]
    async with db.engine.begin() as conn:
        if table_names:
            await conn.execute(
                text(f"TRUNCATE TABLE {', '.join(table_names)} RESTART IDENTITY CASCADE")
            )
    await db.dispose()
    yield


@pytest_asyncio.fixture()
async def api_client(
    settings: Settings, clean_database: None
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        client.app = app  # type: ignore[attr-defined]
        yield client
    await app.state.db.dispose()


async def login(
    client: httpx.AsyncClient, email: str = "demo@reviewlens.local", password: str = "DemoTestPass!12345"
) -> str:
    response = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    payload = response.json()
    csrf = str(payload["csrf_token"])
    client.headers["X-CSRF-Token"] = csrf
    return csrf


def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def sign_webhook(secret: str, body: bytes) -> str:
    import hashlib
    import hmac

    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def seed_demo(settings: Settings) -> dict[str, Any]:
    from reviewlens.application.seed import seed_demo as seed

    db = Database(settings)
    try:
        async with db.session_factory() as session:
            return await seed(session, settings)
    finally:
        await db.dispose()


async def db_session(settings: Settings) -> Any:
    db = Database(settings)
    return db


__all__ = [
    "TEST_DATABASE_URL",
    "api_client",
    "auth_headers",
    "clean_database",
    "db_session",
    "github_settings",
    "login",
    "seed_demo",
    "set_db",
    "sign_webhook",
]
