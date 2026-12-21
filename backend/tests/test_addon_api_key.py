"""Blender add-on API key: skips Turnstile on job creation, keeps per-IP rate limiting.

All HTTP tests override get_db_session with the in-memory SQLite fixture. Overriding
get_settings alone is NOT enough: app.db.session.get_engine() reads get_settings()
directly and would otherwise connect to the DATABASE_URL from .env.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_storage_provider
from app.api.routes.jobs import is_trusted_addon_key
from app.core.config import Settings, get_settings
from app.db.session import get_db_session
from app.main import create_app
from app.providers.storage.local import LocalStorageProvider

VALID_KEY = "addon-test-key-at-least-24-characters"
OTHER_KEY = "another-addon-key-at-least-24-chars"
WRONG_KEY = "wrong-addon-key-at-least-24-chars"


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "app_env": "test",
        "app_base_url": "http://test",
        "database_url": "sqlite+aiosqlite:///:memory:",
        "storage_provider": "local",
        "local_storage_dir": str(tmp_path / "storage"),
        "secret_key": "addon-test-secret-key-at-least-32-chars",
        "internal_cleanup_token": "addon-cleanup-token-24-chars-min",
        "payment_gateway": "mock",
        "turnstile_secret_key": "turnstile-is-required",
        "addon_api_keys": VALID_KEY,
        "rate_limit_enabled": False,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def _app(settings: Settings, db_session: AsyncSession) -> FastAPI:
    app = create_app(settings)
    storage = LocalStorageProvider(settings)

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_provider] = lambda: storage
    return app


def _job_body(email: str = "artist@example.com", filename: str = "scene.blend") -> dict[str, Any]:
    return {"customer_email": email, "original_filename": filename, "file_size_bytes": 128}


def test_addon_api_keys_are_normalized_and_matched(tmp_path: Path) -> None:
    settings = _settings(tmp_path, addon_api_keys=f" short, {VALID_KEY} ,, {OTHER_KEY} ")

    # Entries under 24 chars and blanks are dropped
    assert settings.addon_api_keys_set == frozenset({VALID_KEY, OTHER_KEY})
    assert is_trusted_addon_key(VALID_KEY, settings) is True
    assert is_trusted_addon_key(OTHER_KEY, settings) is True
    assert is_trusted_addon_key(WRONG_KEY, settings) is False
    assert is_trusted_addon_key("short", settings) is False
    assert is_trusted_addon_key(None, settings) is False
    assert is_trusted_addon_key("", settings) is False


def test_no_configured_keys_trusts_nothing(tmp_path: Path) -> None:
    settings = _settings(tmp_path, addon_api_keys="")
    assert settings.addon_api_keys_set == frozenset()
    assert is_trusted_addon_key(VALID_KEY, settings) is False


async def test_create_job_valid_addon_key_skips_turnstile(
    tmp_path: Path, db_session: AsyncSession
) -> None:
    app = _app(_settings(tmp_path), db_session)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/v1/jobs",
            headers={"X-RenderFarm-Addon-Key": VALID_KEY},
            json=_job_body(),
        )

    assert response.status_code == 201, response.text
    data = response.json()
    assert data["original_filename"] == "scene.blend"
    assert data["upload"]["method"] == "PUT"
    assert data["access_token"]


async def test_create_job_missing_or_wrong_key_still_requires_turnstile(
    tmp_path: Path, db_session: AsyncSession
) -> None:
    app = _app(_settings(tmp_path), db_session)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for headers in ({}, {"X-RenderFarm-Addon-Key": WRONG_KEY}):
            response = await client.post("/api/v1/jobs", headers=headers, json=_job_body())
            assert response.status_code == 400, response.text
            assert "anti-robô" in response.json()["detail"]


async def test_create_job_accepts_turnstile_token_alias(
    tmp_path: Path, db_session: AsyncSession
) -> None:
    # No Turnstile secret configured: both field names must validate without error
    app = _app(_settings(tmp_path, turnstile_secret_key=""), db_session)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for field in ("cf_turnstile_token", "turnstile_token"):
            body = _job_body(filename=f"{field}.blend")
            body[field] = "irrelevant-when-turnstile-disabled"
            response = await client.post("/api/v1/jobs", json=body)
            assert response.status_code == 201, response.text


async def test_trusted_addon_still_hits_per_ip_create_rate_limit(
    tmp_path: Path, db_session: AsyncSession
) -> None:
    settings = _settings(
        tmp_path,
        rate_limit_enabled=True,
        job_create_rate_limit_max=1,
        job_create_rate_limit_window_hours=24,
    )
    app = _app(settings, db_session)
    headers = {"X-RenderFarm-Addon-Key": VALID_KEY}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first = await client.post(
            "/api/v1/jobs", headers=headers, json=_job_body("first@example.com", "first.blend")
        )
        second = await client.post(
            "/api/v1/jobs", headers=headers, json=_job_body("second@example.com", "second.blend")
        )

    assert first.status_code == 201, first.text
    assert second.status_code == 429, second.text
