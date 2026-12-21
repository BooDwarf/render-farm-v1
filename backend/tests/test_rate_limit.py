from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import RateLimitExceededError
from app.core.security import generate_access_token, hash_client_ip, hash_token
from app.db.models import JobStatus, RenderJob
from app.services.rate_limit_service import PreviewRateLimitService


def _settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "app_env": "production",
        "secret_key": "rate-limit-test-secret",
        "rate_limit_enabled": True,
        "preview_rate_limit_max": 5,
        "preview_rate_limit_window_hours": 24,
    }
    defaults.update(overrides)
    return Settings(**defaults)  # type: ignore[arg-type]


async def _add_preview_job(
    db_session: AsyncSession,
    *,
    email: str,
    ip_hash: str | None,
    requested_at: datetime | None,
) -> RenderJob:
    job = RenderJob(
        customer_email=email.lower(),
        client_ip_hash=ip_hash,
        access_token_hash=hash_token(generate_access_token()),
        status=JobStatus.PREVIEWING.value if requested_at else JobStatus.INSPECTED.value,
        original_filename="cena.blend",
        file_size_bytes=1024,
        preview_requested_at=requested_at,
    )
    db_session.add(job)
    await db_session.commit()
    return job


async def test_rate_limit_blocks_sixth_preview_for_same_email_within_24h(
    db_session: AsyncSession,
) -> None:
    settings = _settings()
    limiter = PreviewRateLimitService(db_session, settings)
    now = datetime.now(UTC)

    # Default limit is 5 previews / 24h
    rem0 = await limiter.check_allowed(customer_email="u@test.com", client_ip_hash=None, now=now)
    assert rem0 == 5

    for idx in range(5):
        await _add_preview_job(
            db_session,
            email="u@test.com",
            ip_hash=hash_client_ip(f"10.0.0.{idx + 1}", settings.secret_key),
            requested_at=now - timedelta(hours=idx + 1),
        )

    with pytest.raises(RateLimitExceededError, match="5 prévias"):
        await limiter.check_allowed(customer_email="u@test.com", client_ip_hash=None, now=now)


async def test_rate_limit_blocks_same_ip_across_different_emails(
    db_session: AsyncSession,
) -> None:
    settings = _settings()
    limiter = PreviewRateLimitService(db_session, settings)
    now = datetime.now(UTC)
    shared_ip_hash = hash_client_ip("187.45.10.99", settings.secret_key)

    for idx in range(5):
        await _add_preview_job(
            db_session,
            email=f"conta{idx}@test.com",
            ip_hash=shared_ip_hash,
            requested_at=now - timedelta(minutes=20 * (idx + 1)),
        )

    with pytest.raises(RateLimitExceededError, match="24 horas"):
        await limiter.check_allowed(
            customer_email="conta_extra@test.com",
            client_ip_hash=shared_ip_hash,
            now=now,
        )


async def test_rate_limit_allows_again_after_24h_window_expires(
    db_session: AsyncSession,
) -> None:
    settings = _settings()
    limiter = PreviewRateLimitService(db_session, settings)
    now = datetime.now(UTC)
    ip_hash = hash_client_ip("200.10.20.30", settings.secret_key)

    for idx in range(5):
        await _add_preview_job(
            db_session,
            email="veterano@test.com",
            ip_hash=ip_hash,
            requested_at=now - timedelta(hours=25 + idx),
        )

    remaining = await limiter.check_allowed(
        customer_email="veterano@test.com",
        client_ip_hash=ip_hash,
        now=now,
    )
    assert remaining == 5


async def test_rate_limit_auto_disabled_in_development_or_explicit_flag(
    db_session: AsyncSession,
) -> None:
    now = datetime.now(UTC)
    dev_settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        app_env="development",
        rate_limit_enabled=None,
        secret_key="dev-sec",
    )
    assert dev_settings.preview_rate_limit_max == 5
    assert dev_settings.is_rate_limit_active is False

    ip_hash = hash_client_ip("127.0.0.1", dev_settings.secret_key)
    for idx in range(7):
        await _add_preview_job(
            db_session,
            email="dev@local.test",
            ip_hash=ip_hash,
            requested_at=now - timedelta(minutes=idx + 1),
        )

    # In development mode, bypasses rate limit automatically
    dev_limiter = PreviewRateLimitService(db_session, dev_settings)
    assert (
        await dev_limiter.check_allowed(
            customer_email="dev@local.test",
            client_ip_hash=ip_hash,
            now=now,
        )
        == 5
    )

    # Explicit RATE_LIMIT_ENABLED=false disables it even outside development
    off_settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        app_env="production",
        rate_limit_enabled=False,
        secret_key="dev-sec",
    )
    off_limiter = PreviewRateLimitService(db_session, off_settings)
    assert (
        await off_limiter.check_allowed(
            customer_email="dev@local.test",
            client_ip_hash=ip_hash,
            now=now,
        )
        == 5
    )
