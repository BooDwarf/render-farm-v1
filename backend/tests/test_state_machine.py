import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import InvalidStateTransitionError
from app.core.security import (
    create_worker_callback_token,
    generate_access_token,
    hash_token,
    sign_local_storage_request,
    verify_local_storage_request,
    verify_token_hash,
    verify_worker_callback_token,
)
from app.db.models import FrameStatus, JobFrame, JobStatus, Payment, RenderJob, WebhookEvent
from app.db.repositories import JobRepository
from app.main import create_app
from app.services.state_machine import (
    ALLOWED_TRANSITIONS,
    can_transition,
    transition_job,
    validate_transition,
)


def _make_job(status: JobStatus = JobStatus.CREATED) -> RenderJob:
    return RenderJob(
        id=uuid.uuid4(),
        customer_email="cliente@exemplo.com.br",
        access_token_hash=hash_token(generate_access_token()),
        status=status.value,
        original_filename="cena_cycles.blend",
        file_size_bytes=1024 * 1024,
    )


def test_every_job_status_is_present_in_transition_table() -> None:
    assert set(ALLOWED_TRANSITIONS.keys()) == set(JobStatus)


def test_full_happy_path_transitions() -> None:
    job = _make_job(JobStatus.CREATED)
    happy_path = [
        JobStatus.UPLOADED,
        JobStatus.INSPECTING,
        JobStatus.INSPECTED,
        JobStatus.PREVIEWING,
        JobStatus.AWAITING_PAYMENT,
        JobStatus.PAID,
        JobStatus.QUEUED,
        JobStatus.RENDERING,
        JobStatus.PACKAGING,
        JobStatus.DONE,
        JobStatus.EXPIRED,
    ]
    for next_status in happy_path:
        assert can_transition(job.status, next_status)
        transition_job(job, next_status)
        assert job.status == next_status.value


@pytest.mark.parametrize(
    "path",
    [
        [JobStatus.UPLOADED, JobStatus.INSPECTING, JobStatus.REJECTED, JobStatus.EXPIRED],
        [
            JobStatus.UPLOADED,
            JobStatus.INSPECTING,
            JobStatus.INSPECTED,
            JobStatus.PREVIEWING,
            JobStatus.FAILED,
            JobStatus.EXPIRED,
        ],
        [
            JobStatus.UPLOADED,
            JobStatus.INSPECTING,
            JobStatus.INSPECTED,
            JobStatus.PREVIEWING,
            JobStatus.AWAITING_PAYMENT,
            JobStatus.EXPIRED,
        ],
        [
            JobStatus.UPLOADED,
            JobStatus.INSPECTING,
            JobStatus.INSPECTED,
            JobStatus.PREVIEWING,
            JobStatus.AWAITING_PAYMENT,
            JobStatus.PAID,
            JobStatus.QUEUED,
            JobStatus.RENDERING,
            JobStatus.PAUSED_BUDGET_CAP,
            JobStatus.EXPIRED,
        ],
        [
            JobStatus.UPLOADED,
            JobStatus.INSPECTING,
            JobStatus.INSPECTED,
            JobStatus.PREVIEWING,
            JobStatus.AWAITING_PAYMENT,
            JobStatus.PAID,
            JobStatus.QUEUED,
            JobStatus.RENDERING,
            JobStatus.PACKAGING,
            JobStatus.PAUSED_BUDGET_CAP,
            JobStatus.EXPIRED,
        ],
    ],
)
def test_alternative_valid_paths(path: list[JobStatus]) -> None:
    job = _make_job(JobStatus.CREATED)
    for target in path:
        transition_job(job, target)
    assert job.status == path[-1].value


@pytest.mark.parametrize(
    ("current", "target"),
    [
        # Skipping stages
        (JobStatus.CREATED, JobStatus.PAID),
        (JobStatus.CREATED, JobStatus.INSPECTING),
        (JobStatus.UPLOADED, JobStatus.PREVIEWING),
        (JobStatus.INSPECTING, JobStatus.AWAITING_PAYMENT),
        (JobStatus.AWAITING_PAYMENT, JobStatus.RENDERING),
        (JobStatus.PAID, JobStatus.RENDERING),
        # Going backwards
        (JobStatus.INSPECTED, JobStatus.UPLOADED),
        (JobStatus.PAID, JobStatus.AWAITING_PAYMENT),
        (JobStatus.DONE, JobStatus.RENDERING),
        (JobStatus.PACKAGING, JobStatus.QUEUED),
        # Self-transitions
        (JobStatus.CREATED, JobStatus.CREATED),
        (JobStatus.PAID, JobStatus.PAID),
        (JobStatus.DONE, JobStatus.DONE),
        # Re-opening rejected jobs
        (JobStatus.REJECTED, JobStatus.PREVIEWING),
        (JobStatus.REJECTED, JobStatus.PAID),
        (JobStatus.REJECTED, JobStatus.INSPECTED),
    ],
)
def test_invalid_transitions_raise_domain_error(current: JobStatus, target: JobStatus) -> None:
    job = _make_job(current)
    assert not can_transition(current, target)
    with pytest.raises(InvalidStateTransitionError) as exc_info:
        transition_job(job, target)

    assert exc_info.value.current_status == current.value
    assert exc_info.value.target_status == target.value
    # Job status must remain unchanged when transition fails
    assert job.status == current.value


def test_expired_is_strictly_terminal() -> None:
    for target in JobStatus:
        with pytest.raises(InvalidStateTransitionError):
            validate_transition(JobStatus.EXPIRED, target)


def test_transition_sets_error_message_when_provided() -> None:
    job = _make_job(JobStatus.INSPECTING)
    transition_job(
        job,
        JobStatus.REJECTED,
        error_message="Motor de renderização EEVEE não é suportado. Utilize Cycles.",
    )
    assert job.status == JobStatus.REJECTED.value
    assert "Cycles" in (job.error_message or "")


async def test_persist_state_transitions_and_db_constraints(db_session: AsyncSession) -> None:
    repo = JobRepository(db_session)
    job = _make_job(JobStatus.CREATED)
    job_id = job.id
    await repo.create(job)
    transition_job(job, JobStatus.UPLOADED)
    transition_job(job, JobStatus.INSPECTING)
    await db_session.commit()

    fetched = await repo.get_by_id(job_id)
    assert fetched is not None
    assert fetched.status == JobStatus.INSPECTING.value

    # Unique constraint on (job_id, frame_number) in job_frames
    db_session.add(JobFrame(job_id=job_id, frame_number=1, status=FrameStatus.RENDERED.value))
    await db_session.commit()

    db_session.add(JobFrame(job_id=job_id, frame_number=1, status=FrameStatus.PENDING.value))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    # Unique constraint on provider_event_id in webhook_events
    db_session.add(
        WebhookEvent(gateway="mercadopago", provider_event_id="evt_123", payload_hash="abc")
    )
    await db_session.commit()

    db_session.add(
        WebhookEvent(gateway="mercadopago", provider_event_id="evt_123", payload_hash="abc")
    )
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    # Unique constraint on external_payment_id in payments
    db_session.add(
        Payment(
            job_id=job_id,
            gateway="mock",
            external_payment_id="pay_999",
            amount_cents=1500,
        )
    )
    await db_session.commit()

    db_session.add(
        Payment(
            job_id=job_id,
            gateway="mock",
            external_payment_id="pay_999",
            amount_cents=1500,
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


def test_neon_database_url_normalization() -> None:
    settings = Settings(
        database_url=(
            "postgresql://user:pass@ep-cool.us-east-2.aws.neon.tech/neondb"
            "?sslmode=require&channel_binding=require"
        )
    )
    assert settings.database_url == (
        "postgresql+asyncpg://user:pass@ep-cool.us-east-2.aws.neon.tech/neondb?ssl=require"
    )


def test_security_tokens_and_local_storage_signatures() -> None:
    raw = generate_access_token()
    hashed = hash_token(raw)
    assert verify_token_hash(raw, hashed)
    assert not verify_token_hash("wrong-token", hashed)

    job_id = uuid.uuid4()
    secret = "test-secret-key"
    cb_token = create_worker_callback_token(job_id, secret, ttl_seconds=60)
    assert verify_worker_callback_token(cb_token, job_id, secret)
    assert not verify_worker_callback_token(cb_token, uuid.uuid4(), secret)
    assert not verify_worker_callback_token(cb_token, job_id, secret, now_ts=9_999_999_999)

    sig = sign_local_storage_request("PUT", "jobs/1/input.blend", 2_000_000_000, secret)
    assert verify_local_storage_request(
        "PUT", "jobs/1/input.blend", 2_000_000_000, sig, secret, now_ts=1_900_000_000
    )
    assert not verify_local_storage_request(
        "GET", "jobs/1/input.blend", 2_000_000_000, sig, secret, now_ts=1_900_000_000
    )


async def test_health_endpoint() -> None:
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["storage_provider"] in {"local", "r2"}
    assert body["render_provider"] in {"local", "modal"}
