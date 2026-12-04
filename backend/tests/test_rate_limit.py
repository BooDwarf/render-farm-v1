from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import RateLimitExceededError
from app.core.security import generate_access_token, hash_client_ip, hash_token
from app.db.models import JobStatus, RenderJob
from app.services.rate_limit_service import PreviewRateLimitService


def _settings() -> Settings:
    return Settings(
        secret_key="rate-limit-test-secret",
        preview_rate_limit_max=2,
        preview_rate_limit_window_hours=24,
    )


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


async def test_rate_limit_blocks_third_preview_for_same_email_within_24h(
    db_session: AsyncSession,
) -> None:
    settings = _settings()
    limiter = PreviewRateLimitService(db_session, settings)
    now = datetime.now(UTC)

    # 0 previews -> allowed (2 remaining)
    rem0 = await limiter.check_allowed(customer_email="u@test.com", client_ip_hash=None, now=now)
    assert rem0 == 2

    await _add_preview_job(
        db_session,
        email="u@test.com",
        ip_hash=hash_client_ip("10.0.0.1", settings.secret_key),
        requested_at=now - timedelta(hours=2),
    )
    rem1 = await limiter.check_allowed(customer_email="u@test.com", client_ip_hash=None, now=now)
    assert rem1 == 1

    await _add_preview_job(
        db_session,
        email="u@test.com",
        ip_hash=hash_client_ip("10.0.0.2", settings.secret_key),
        requested_at=now - timedelta(minutes=30),
    )
    with pytest.raises(RateLimitExceededError, match="2 prévias"):
        await limiter.check_allowed(customer_email="u@test.com", client_ip_hash=None, now=now)


async def test_rate_limit_blocks_same_ip_across_different_emails(
    db_session: AsyncSession,
) -> None:
    settings = _settings()
    limiter = PreviewRateLimitService(db_session, settings)
    now = datetime.now(UTC)
    shared_ip_hash = hash_client_ip("187.45.10.99", settings.secret_key)

    await _add_preview_job(
        db_session,
        email="conta1@test.com",
        ip_hash=shared_ip_hash,
        requested_at=now - timedelta(hours=3),
    )
    await _add_preview_job(
        db_session,
        email="conta2@test.com",
        ip_hash=shared_ip_hash,
        requested_at=now - timedelta(hours=1),
    )

    with pytest.raises(RateLimitExceededError, match="24 horas"):
        await limiter.check_allowed(
            customer_email="conta3@test.com",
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

    # Two previews older than 24h should NOT count against the current window
    await _add_preview_job(
        db_session,
        email="veterano@test.com",
        ip_hash=ip_hash,
        requested_at=now - timedelta(hours=26),
    )
    await _add_preview_job(
        db_session,
        email="veterano@test.com",
        ip_hash=ip_hash,
        requested_at=now - timedelta(hours=25),
    )

    remaining = await limiter.check_allowed(
        customer_email="veterano@test.com",
        client_ip_hash=ip_hash,
        now=now,
    )
    assert remaining == 2
