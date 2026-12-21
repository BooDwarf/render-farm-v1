"""Comprehensive tests for all critical, medium, and provider-neutrality fixes
from `Revisão técnica — render-farm-v1.md` (C1-C8, M1-M11, Section 8).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import json
import threading
import time
import zipfile
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from PIL import Image
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_payment_gateway,
    get_render_provider,
    get_storage_provider,
)
from app.api.routes.jobs import extract_client_ip
from app.core.config import Settings, get_settings
from app.core.exceptions import DomainError, RateLimitExceededError
from app.core.security import (
    generate_access_token,
    hash_token,
)
from app.db.models import FrameStatus, JobFrame, JobStatus, Payment, PaymentStatus, RenderJob
from app.db.repositories import JobRepository
from app.db.session import get_db_session
from app.main import create_app
from app.providers.factory import (
    create_inspection_provider,
    create_render_provider,
)
from app.providers.inspect.http_provider import HttpInspectionProvider
from app.providers.inspect.modal_provider import ModalInspectionProvider
from app.providers.payment.mercadopago_pix import (
    MercadoPagoPixGateway,
    build_mercadopago_manifest,
)
from app.providers.payment.mock_pix import MockPixGateway
from app.providers.render.base import (
    ProviderCapabilities,
    ProviderJobStatus,
    RenderProvider,
    WorkerFrameSpec,
    WorkerRenderPayload,
)
from app.providers.render.http_provider import HttpRenderProvider
from app.providers.render.modal_provider import ModalRenderProvider
from app.providers.render.registry import (
    list_registered_render_providers,
    register_render_provider,
)
from app.providers.storage.local import LocalStorageProvider
from app.schemas.worker import WorkerCompleteCallbackRequest, WorkerFrameCallbackRequest
from app.services.inspection_service import (
    build_sanitized_inspect_env,
    evaluate_inspection_report,
)
from app.services.job_service import JobService
from app.services.payment_service import PaymentService
from app.services.pricing_service import calculate_price_quote
from app.services.rate_limit_service import verify_turnstile_token
from app.services.reconcile_service import ReconcileService
from worker import modal_app
from worker.http_server import create_worker_handler
from worker.render_worker import (
    BlenderFrameRunResult,
    device_fallback_chain,
    execute_worker_payload,
)


def _base_settings(tmp_path: Path, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "app_env": "test",
        "app_base_url": "http://test",
        "storage_provider": "local",
        "local_storage_dir": str(tmp_path / "storage"),
        "secret_key": "hardening-test-secret-key-32-chars-min",
        "internal_cleanup_token": "hardening-cleanup-token-24-chars",
        "payment_gateway": "mock",
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)  # type: ignore[call-arg]


# ---------------------------------------------------------------------------
# C6: Fail-fast configuration validation in staging/production
# ---------------------------------------------------------------------------
def test_c6_runtime_security_validation_blocks_insecure_production_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in (
        "SECRET_KEY",
        "INTERNAL_CLEANUP_TOKEN",
        "STORAGE_PROVIDER",
        "RENDER_PROVIDER",
        "PAYMENT_GATEWAY",
        "APP_BASE_URL",
        "MERCADOPAGO_ACCESS_TOKEN",
        "MERCADOPAGO_WEBHOOK_SECRET",
        "RATE_LIMIT_ENABLED",
        "EMAIL_PROVIDER",
        "RESEND_API_KEY",
        "SMTP_HOST",
    ):
        monkeypatch.delenv(var, raising=False)

    insecure = Settings(_env_file=None, app_env="production")  # type: ignore[call-arg]
    with pytest.raises(RuntimeError, match="Configuração insegura bloqueada") as exc_info:
        insecure.validate_runtime_security()
    msg = str(exc_info.value)
    assert "SECRET_KEY" in msg
    assert "STORAGE_PROVIDER=local" in msg
    assert "RENDER_PROVIDER=local" in msg
    assert "PAYMENT_GATEWAY=mock" in msg
    assert "EMAIL_PROVIDER=dev" in msg
    assert "APP_BASE_URL" in msg

    secure = Settings(
        _env_file=None,  # type: ignore[call-arg]
        app_env="production",
        app_base_url="https://api.renderfarm.com.br",
        secret_key="a" * 40,
        internal_cleanup_token="b" * 32,
        storage_provider="r2",
        render_provider="modal",
        payment_gateway="mercadopago",
        mercadopago_access_token="APP_USR-live",
        mercadopago_webhook_secret="wh-live-secret",
        email_provider="resend",
        resend_api_key="re_live_1234567890",
    )
    secure.validate_runtime_security()


# ---------------------------------------------------------------------------
# C4 & C5: Sanitized inspection env + frame / resolution / sample caps
# ---------------------------------------------------------------------------
def test_c4_sanitized_inspect_env_strips_backend_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://prod-secret")
    monkeypatch.setenv("SECRET_KEY", "prod-jwt-secret")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "r2-secret")
    monkeypatch.setenv("MERCADOPAGO_ACCESS_TOKEN", "mp-secret")

    env = build_sanitized_inspect_env()
    for secret in (
        "DATABASE_URL",
        "SECRET_KEY",
        "R2_SECRET_ACCESS_KEY",
        "MERCADOPAGO_ACCESS_TOKEN",
    ):
        assert secret not in env


def test_c5_inspection_rejects_excessive_frames_resolution_and_samples() -> None:
    raw = {
        "render_engine": "CYCLES",
        "has_camera": True,
        "frame_start": 1,
        "frame_end": 500000,
        "frame_step": 1,
        "total_frames": 500000,
        "resolution_x": 16384,
        "resolution_y": 16384,
        "resolution_percentage": 100,
        "samples": 20000,
        "file_format": "PNG",
        "missing_files": [],
        "unbaked_physics_warnings": [],
    }
    eval_res = evaluate_inspection_report(
        raw,
        worker_blender_version="5.3.0",
        max_frames=1000,
        max_resolution_width=8192,
        max_resolution_height=8192,
        max_samples=4096,
    )
    assert eval_res.accepted is False
    joined = " ".join(eval_res.rejection_reasons)
    assert "1000 frames" in joined
    assert "8192" in joined
    assert "4096 amostras" in joined


# ---------------------------------------------------------------------------
# C2 & M7: Per-frame measured overhead + GPU-tier aware pricing
# ---------------------------------------------------------------------------
def test_c2_and_m7_pricing_includes_measured_overhead_and_gpu_tier_tariff() -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        provider_hourly_usd=0.80,
        modal_gpu_hourly_usd_l4=0.80,
        modal_gpu_hourly_usd_l40s=1.95,
        usd_to_brl_rate=5.80,
        pricing_safety_margin=1.20,
        pricing_commercial_margin=2.5862,
        fixed_overhead_sec=25.0,
        budget_cap_multiplier=1.35,
    )
    # 25 total frames, 3 reused -> 22 remaining. Pure 10s/frame + 5s measured overhead = 15s/frame.
    q_l4 = calculate_price_quote(
        total_frames=25,
        sample_pure_render_secs=[10.0, 10.0, 10.0],
        sample_overhead_secs=[5.0, 5.0, 5.0],
        rendered_reusable_frames=3,
        is_still_image=False,
        settings=settings,
        provider_hourly_usd=settings.modal_hourly_usd_for_gpu("L4"),
    )
    # 22 * (10 + 5) + 25 = 355s (vs 245s without overhead — prevents budget-cap exhaustion!)
    assert q_l4.overhead_sec_per_frame == pytest.approx(5.0)
    assert q_l4.estimated_total_gpu_sec == pytest.approx(355.0)
    assert q_l4.max_budget_sec == pytest.approx(round(355.0 * 1.35, 2))

    # L40S is ~2.44x more expensive per GPU hour than L4 -> higher quote on larger job
    q_l4_big = calculate_price_quote(
        total_frames=203,
        sample_pure_render_secs=[20.0, 20.0, 20.0],
        sample_overhead_secs=[5.0, 5.0, 5.0],
        rendered_reusable_frames=3,
        is_still_image=False,
        settings=settings,
        provider_hourly_usd=settings.modal_hourly_usd_for_gpu("L4"),
    )
    q_l40s_big = calculate_price_quote(
        total_frames=203,
        sample_pure_render_secs=[20.0, 20.0, 20.0],
        sample_overhead_secs=[5.0, 5.0, 5.0],
        rendered_reusable_frames=3,
        is_still_image=False,
        settings=settings,
        provider_hourly_usd=settings.modal_hourly_usd_for_gpu("L40S"),
    )
    assert q_l40s_big.quoted_price_cents > q_l4_big.quoted_price_cents * 2


# ---------------------------------------------------------------------------
# C1: Reconciler (stuck PAID, stuck RENDERING, auto-refund, late Pix, fast webhook 503)
# ---------------------------------------------------------------------------
class _FlakyRenderProvider(RenderProvider):
    provider_name = "flaky"

    def __init__(self, *, fail_submit: bool = False) -> None:
        self.fail_submit = fail_submit
        self.submitted: list[WorkerRenderPayload] = []
        self.cancelled: list[str] = []

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_name="flaky",
            gpu_type="L4",
            hourly_usd=0.80,
            max_timeout_sec=3600,
            supports_cancel=True,
            strict_gpu=True,
        )

    async def submit_render(self, payload: WorkerRenderPayload) -> str:
        if self.fail_submit:
            raise DomainError("Transient GPU control plane failure")
        self.submitted.append(payload)
        return f"flaky-{len(self.submitted)}"

    async def get_status(self, provider_job_id: str) -> ProviderJobStatus:
        return ProviderJobStatus(provider_job_id=provider_job_id, state="RUNNING")

    async def cancel(self, provider_job_id: str) -> bool:
        self.cancelled.append(provider_job_id)
        return True


async def test_c1_reconciler_retries_paid_cancels_stuck_and_auto_refunds(
    tmp_path: Path,
    db_session: AsyncSession,
) -> None:
    MockPixGateway.reset_store()
    settings = _base_settings(
        tmp_path,
        stuck_paid_seconds=60,
        stuck_rendering_grace_seconds=60,
    )
    storage = LocalStorageProvider(settings)
    gateway = MockPixGateway(settings)
    now = datetime.now(UTC)

    # Job 1: PAID job whose initial dispatch failed -> reconciler retries when provider recovers
    paid_job = RenderJob(
        customer_email="paid@estudio.com.br",
        access_token_hash=hash_token(generate_access_token()),
        status=JobStatus.PAID.value,
        original_filename="paid.blend",
        file_size_bytes=1024,
        r2_input_key="jobs/paid/input.blend",
        max_budget_sec=120.0,
        quoted_price_cents=1500,
        inspection_json={"total_frames": 1, "effective_output_format": "PNG"},
        updated_at=now - timedelta(seconds=20),
    )
    # Job 2: Stuck RENDERING job past max_budget_sec + grace -> cancelled, FAILED & refunded
    stuck_job = RenderJob(
        customer_email="stuck@estudio.com.br",
        access_token_hash=hash_token(generate_access_token()),
        status=JobStatus.RENDERING.value,
        original_filename="stuck.blend",
        file_size_bytes=1024,
        r2_input_key="jobs/stuck/input.blend",
        provider_job_id="fc-stuck-999",
        max_budget_sec=120.0,
        quoted_price_cents=2500,
        updated_at=now - timedelta(seconds=500),
    )
    db_session.add_all([paid_job, stuck_job])
    await db_session.flush()
    db_session.add(JobFrame(job_id=paid_job.id, frame_number=1, status=FrameStatus.PENDING.value))
    db_session.add(
        Payment(
            job_id=stuck_job.id,
            gateway="mock",
            external_payment_id="mock_pix_stuck_1",
            amount_cents=2500,
            status=PaymentStatus.APPROVED.value,
        )
    )
    await db_session.commit()

    provider = _FlakyRenderProvider(fail_submit=False)
    job_svc = JobService(
        session=db_session,
        storage=storage,
        settings=settings,
        render_provider=provider,
    )
    pay_svc = PaymentService(
        session=db_session,
        gateway=gateway,
        job_service=job_svc,
        settings=settings,
    )
    reconciler = ReconcileService(
        session=db_session,
        settings=settings,
        job_service=job_svc,
        payment_service=pay_svc,
        render_provider=provider,
        payment_gateway=gateway,
    )

    res = await reconciler.reconcile(now=now)
    assert res.retried_paid_dispatches == 1
    assert res.cancelled_provider_jobs == 1
    assert res.failed_stuck_jobs == 1
    assert res.refunded_payments == 1
    assert provider.cancelled == ["fc-stuck-999"]

    repo = JobRepository(db_session)
    assert (await repo.get_by_id(paid_job.id)).status == JobStatus.QUEUED.value  # type: ignore[union-attr]
    assert (await repo.get_by_id(stuck_job.id)).status == JobStatus.FAILED.value  # type: ignore[union-attr]
    assert len(MockPixGateway.get_refunds("mock_pix_stuck_1")) == 1
    MockPixGateway.reset_store()


async def test_c1_fast_webhook_before_payment_returns_503_without_burning_event(
    tmp_path: Path,
    db_session: AsyncSession,
) -> None:
    MockPixGateway.reset_store()
    settings = _base_settings(tmp_path)
    storage = LocalStorageProvider(settings)
    gateway = MockPixGateway(settings)
    provider = _FlakyRenderProvider()

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_provider] = lambda: storage
    app.dependency_overrides[get_render_provider] = lambda: provider
    app.dependency_overrides[get_payment_gateway] = lambda: gateway

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db

    body = json.dumps(
        {"event_id": "fast-evt-1", "external_payment_id": "mock_pix_not_yet", "status": "APPROVED"}
    ).encode("utf-8")
    sig = gateway.sign_payload(body)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/webhooks/pix/mock",
            content=body,
            headers={"Content-Type": "application/json", "X-Mock-Signature": sig},
        )
        assert resp.status_code == 503

        # Now persist the job + payment and replay the EXACT SAME event_id -> must succeed!
        job = RenderJob(
            customer_email="fast@estudio.com.br",
            access_token_hash=hash_token(generate_access_token()),
            status=JobStatus.AWAITING_PAYMENT.value,
            original_filename="fast.blend",
            file_size_bytes=512,
            r2_input_key="jobs/fast/input.blend",
            max_budget_sec=120.0,
            quoted_price_cents=1000,
            inspection_json={"total_frames": 1, "effective_output_format": "PNG"},
        )
        db_session.add(job)
        await db_session.flush()
        db_session.add(JobFrame(job_id=job.id, frame_number=1, status=FrameStatus.PENDING.value))
        db_session.add(
            Payment(
                job_id=job.id,
                gateway="mock",
                external_payment_id="mock_pix_not_yet",
                amount_cents=1000,
                status=PaymentStatus.PENDING.value,
            )
        )
        await db_session.commit()

        replay = await client.post(
            "/api/v1/webhooks/pix/mock",
            content=body,
            headers={"Content-Type": "application/json", "X-Mock-Signature": sig},
        )
        assert replay.status_code == 200
        assert replay.json()["dispatched"] is True
    MockPixGateway.reset_store()


def test_c1_partial_zip_delivered_on_paused_budget_cap(tmp_path: Path) -> None:
    """When PAUSED_BUDGET_CAP triggers mid-render, completed frames are zipped & downloadable."""
    settings = _base_settings(tmp_path)
    storage = LocalStorageProvider(settings)
    provider = _FlakyRenderProvider()

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.db.base import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    async def _seed() -> tuple[Any, str]:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sf = async_sessionmaker(engine, expire_on_commit=False)
        async with sf() as session:
            token = generate_access_token()
            job = RenderJob(
                customer_email="cap@estudio.com.br",
                access_token_hash=hash_token(token),
                status=JobStatus.PAID.value,
                original_filename="cap.blend",
                file_size_bytes=512,
                r2_input_key="jobs/cap/input.blend",
                max_budget_sec=60.0,
                quoted_price_cents=1200,
                inspection_json={"total_frames": 2, "effective_output_format": "PNG"},
            )
            session.add(job)
            await session.flush()
            for fn in (1, 2):
                session.add(
                    JobFrame(job_id=job.id, frame_number=fn, status=FrameStatus.PENDING.value)
                )
            await session.commit()
            p = storage.resolve_safe_path("jobs/cap/input.blend")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"BLENDER17-01v0503")
            svc = JobService(
                session=session,
                storage=storage,
                settings=settings,
                render_provider=provider,
            )
            await svc.dispatch_full_render(job)
            return job.id, token

    job_id, access_token = asyncio.run(_seed())
    sf = async_sessionmaker(engine, expire_on_commit=False)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_provider] = lambda: storage
    app.dependency_overrides[get_render_provider] = lambda: provider

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with sf() as s:
            yield s

    app.dependency_overrides[get_db_session] = _override_db

    with TestClient(app) as client:
        def _runner(
            _cmd: list[str], _t: float, out_dir: Path, frame_num: int
        ) -> BlenderFrameRunResult:
            if frame_num == 1:
                out = out_dir / "frame_000001.png"
                Image.new("RGB", (64, 64), (10, 20, 30)).save(out, format="PNG")
                return BlenderFrameRunResult(0, "Time: 00:30.00\n", "", 32.0, False, out)
            return BlenderFrameRunResult(-9, "", "timeout", 28.0, True, None)

        res = execute_worker_payload(
            provider.submitted[0].to_dict(),
            http_client=client,
            blender_runner=_runner,
            http_backoff_sec=0.0,
        )
        assert res["outcome"] == "PAUSED_BUDGET_CAP"
        assert res["output_zip_key"] is not None

        detail = client.get(f"/api/v1/jobs/{job_id}", headers={"X-Job-Token": access_token}).json()
        assert detail["status"] == JobStatus.PAUSED_BUDGET_CAP.value
        assert detail["output_download_url"] is not None
        zresp = client.get(detail["output_download_url"])
        assert zresp.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zresp.content)) as zf:
            assert zf.namelist() == ["frame_000001.png"]

    asyncio.run(engine.dispose())


# ---------------------------------------------------------------------------
# C7: Proxy header safety, job-create cap, global daily preview cap, Turnstile
# ---------------------------------------------------------------------------
async def test_c7_proxy_ip_safety_turnstile_and_create_rate_limit(
    tmp_path: Path,
    db_session: AsyncSession,
) -> None:
    untrusted_settings = _base_settings(tmp_path, trust_proxy_headers=False)
    req = SimpleNamespace(
        client=SimpleNamespace(host="10.0.0.5"),
        headers={"x-forwarded-for": "1.2.3.4"},
    )
    # Spoofed X-Forwarded-For must be ignored when trust_proxy_headers=False
    assert extract_client_ip(req, untrusted_settings) == "10.0.0.5"  # type: ignore[arg-type]

    trusted_settings = _base_settings(
        tmp_path,
        trust_proxy_headers=True,
        trusted_proxy_ips="10.0.0.5",
    )
    assert extract_client_ip(req, trusted_settings) == "1.2.3.4"  # type: ignore[arg-type]

    # Turnstile validation when secret key is configured
    ts_settings = _base_settings(tmp_path, turnstile_secret_key="ts-secret")
    with pytest.raises(DomainError, match="anti-robô"):
        await verify_turnstile_token(token=None, remote_ip="1.2.3.4", settings=ts_settings)

    def _ts_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"success": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_ts_handler)) as hc:
        await verify_turnstile_token(
            token="valid-token",
            remote_ip="1.2.3.4",
            settings=ts_settings,
            http_client=hc,
        )

    # Job creation rate limit per IP
    rl_settings = _base_settings(tmp_path, rate_limit_enabled=True, job_create_rate_limit_max=1)
    svc = JobService(
        session=db_session,
        storage=LocalStorageProvider(rl_settings),
        settings=rl_settings,
    )
    await svc.create_job(
        customer_email="a@test.com",
        original_filename="a.blend",
        file_size_bytes=128,
        client_ip="9.9.9.9",
    )
    with pytest.raises(RateLimitExceededError):
        await svc.create_job(
            customer_email="b@test.com",
            original_filename="b.blend",
            file_size_bytes=128,
            client_ip="9.9.9.9",
        )


# ---------------------------------------------------------------------------
# C8 & M1 & M8: Provider timeout rejection, callback prefix/NaN/frame checks, Content-Length
# ---------------------------------------------------------------------------
async def test_c8_and_m1_callback_security_and_provider_timeout_rejection(
    tmp_path: Path,
    db_session: AsyncSession,
) -> None:
    settings = _base_settings(tmp_path, local_render_max_timeout_seconds=300)
    storage = LocalStorageProvider(settings)

    # FiniteFloat rejects NaN and Inf
    with pytest.raises(ValidationError):
        WorkerFrameCallbackRequest(status="RENDERED", pure_render_sec=float("inf"))
    with pytest.raises(ValidationError):
        WorkerCompleteCallbackRequest(
            mode="preview",
            outcome="COMPLETED",
            pure_render_sec_list=[float("nan")],
        )

    job = RenderJob(
        customer_email="sec@estudio.com.br",
        access_token_hash=hash_token(generate_access_token()),
        status=JobStatus.PREVIEWING.value,
        original_filename="sec.blend",
        file_size_bytes=1024,
        r2_input_key="jobs/sec/input.blend",
        inspection_json={"total_frames": 100, "effective_output_format": "PNG"},
    )
    db_session.add(job)
    await db_session.flush()
    db_session.add(
        JobFrame(job_id=job.id, frame_number=1, status=FrameStatus.PENDING.value, is_sample=True)
    )
    await db_session.commit()

    svc = JobService(session=db_session, storage=storage, settings=settings)

    # M1: Cross-job key rejected
    with pytest.raises(DomainError, match="fora do escopo"):
        await svc.handle_worker_frame_callback(
            job.id,
            1,
            WorkerFrameCallbackRequest(
                status="RENDERED",
                is_sample=True,
                r2_watermarked_key="jobs/OTHER-VICTIM-JOB/output/secret.zip",
            ),
        )

    # M1: Unseeded arbitrary frame_number rejected
    with pytest.raises(DomainError, match="não pertence"):
        await svc.handle_worker_frame_callback(
            job.id,
            99999,
            WorkerFrameCallbackRequest(status="RENDERED", is_sample=False),
        )

    # C8: Budget exceeding provider max_timeout_sec fails cleanly before payment
    completed = await svc.handle_worker_complete_callback(
        job.id,
        WorkerCompleteCallbackRequest(
            mode="preview",
            outcome="COMPLETED",
            pure_render_sec_list=[50.0],
        ),
    )
    assert completed.status == JobStatus.FAILED.value
    assert "limite máximo" in (completed.error_message or "")


async def test_m8_local_presigned_put_enforces_signed_content_length(
    tmp_path: Path,
    db_session: AsyncSession,
) -> None:
    settings = _base_settings(tmp_path)
    storage = LocalStorageProvider(settings)

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_provider] = lambda: storage

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        signed = await storage.generate_presigned_upload_url(
            "jobs/cl-test/input.blend",
            content_length=16,
        )
        # Uploading 32 bytes when signed for 16 bytes -> 413 Rejected
        oversized = await client.put(signed.url, content=b"x" * 32)
        assert oversized.status_code == 413

        # Uploading 8 bytes when signed for 16 bytes -> 400 Rejected
        undersized = await client.put(signed.url, content=b"x" * 8)
        assert undersized.status_code == 400

        # Exact 16 bytes -> 200 OK
        exact = await client.put(signed.url, content=b"x" * 16)
        assert exact.status_code == 200


# ---------------------------------------------------------------------------
# M2, M3, M4: Worker retries, strict_gpu=True (no CPU fallback), frame retry
# ---------------------------------------------------------------------------
def test_m2_m3_m4_worker_retries_strict_gpu_and_single_frame_retry(tmp_path: Path) -> None:
    assert device_fallback_chain("OPTIX", strict_gpu=True) == ["OPTIX", "CUDA"]
    assert device_fallback_chain("CUDA", strict_gpu=True) == ["CUDA"]

    # M3: strict_gpu=True fails fast on VRAM error without falling back to CPU
    calls: list[str] = []

    def _oom_runner(
        cmd: list[str], _t: float, _d: Path, _f: int
    ) -> BlenderFrameRunResult:
        dev = cmd[cmd.index("--device") + 1]
        calls.append(dev)
        return BlenderFrameRunResult(1, "", "CUDA_ERROR_OUT_OF_MEMORY", 1.0, False, None)

    callbacks_seen: list[dict[str, Any]] = []
    cb_attempts = {"count": 0}

    def _mock_api(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, content=b"BLENDER17-01v0503")
        if request.method == "POST":
            cb_attempts["count"] += 1
            # M2: First callback returns 503 (cold start) -> worker retries and succeeds!
            if cb_attempts["count"] == 1:
                return httpx.Response(503, text="Cold starting")
            callbacks_seen.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(200)

    payload = WorkerRenderPayload(
        job_id="job-strict-gpu",
        mode="preview",
        blend_download_url="http://test/input.blend",
        blender_executable="blender",
        cycles_device="OPTIX",
        effective_output_format="PNG",
        is_still_image=False,
        resolution_scale_factor=1.0,
        timeout_seconds=180.0,
        max_budget_sec=180.0,
        callback_base_url="http://test/cb",
        callback_token="tok",
        frames=[WorkerFrameSpec(frame_number=1)],
        strict_gpu=True,
    ).to_dict()

    with httpx.Client(transport=httpx.MockTransport(_mock_api)) as hc:
        res = execute_worker_payload(
            payload,
            http_client=hc,
            blender_runner=_oom_runner,
            http_retries=3,
            http_backoff_sec=0.0,
        )

    assert res["outcome"] == "FAILED"
    assert calls == ["OPTIX", "CUDA"]  # Never fell back to CPU!
    assert cb_attempts["count"] == 2  # Retried the 503 callback!
    assert "VRAM" in callbacks_seen[-1]["error_message"]

    # M4: Transient non-GPU frame failure retries once and succeeds!
    attempts = {"n": 0}

    def _transient_fail_once(
        _cmd: list[str], _t: float, out_dir: Path, frame_num: int
    ) -> BlenderFrameRunResult:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return BlenderFrameRunResult(1, "", "Transient segfault", 1.0, False, None)
        out = out_dir / f"frame_{frame_num:06d}.png"
        Image.new("RGB", (32, 32), (100, 100, 100)).save(out, format="PNG")
        return BlenderFrameRunResult(0, "Time: 00:02.00\n", "", 3.5, False, out)

    with httpx.Client(transport=httpx.MockTransport(_mock_api)) as hc:
        res_retry = execute_worker_payload(
            payload,
            http_client=hc,
            blender_runner=_transient_fail_once,
            http_retries=3,
            http_backoff_sec=0.0,
        )
    assert res_retry["outcome"] == "COMPLETED"
    assert attempts["n"] == 2
    assert res_retry["per_frame_overhead_sec_list"] == [1.5]


# ---------------------------------------------------------------------------
# M5: Atomic conditional transition prevents double-click inspect/preview race
# ---------------------------------------------------------------------------
async def test_m5_atomic_claim_blocks_duplicate_inspect_transition(
    db_session: AsyncSession,
) -> None:
    repo = JobRepository(db_session)

    job = RenderJob(
        customer_email="race@estudio.com.br",
        access_token_hash=hash_token(generate_access_token()),
        status=JobStatus.UPLOADED.value,
        original_filename="race.blend",
        file_size_bytes=512,
        r2_input_key="jobs/race/input.blend",
    )
    db_session.add(job)
    await db_session.commit()

    first = await repo.claim_transition(
        job_id=job.id,
        from_status=JobStatus.UPLOADED,
        to_status=JobStatus.INSPECTING,
    )
    second = await repo.claim_transition(
        job_id=job.id,
        from_status=JobStatus.UPLOADED,
        to_status=JobStatus.INSPECTING,
    )
    assert first is True
    assert second is False


# ---------------------------------------------------------------------------
# M6 & M11: Expired Pix rotation + date_of_expiration + webhook timestamp/body binding
# ---------------------------------------------------------------------------
async def test_m6_and_m11_pix_expiry_rotation_and_webhook_hardening(
    tmp_path: Path,
    db_session: AsyncSession,
) -> None:
    settings = _base_settings(
        tmp_path,
        payment_gateway="mercadopago",
        mercadopago_access_token="TEST-TOKEN",
        mercadopago_webhook_secret="wh-sec-123",
        pix_expiration_minutes=30,
        webhook_timestamp_tolerance_seconds=300,
    )
    seen_keys: list[str] = []
    seen_expirations: list[str | None] = []
    counter = {"n": 0}

    def _mp_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/payments":
            counter["n"] += 1
            seen_keys.append(request.headers.get("X-Idempotency-Key", ""))
            body = json.loads(request.content.decode("utf-8"))
            seen_expirations.append(body.get("date_of_expiration"))
            return httpx.Response(
                201,
                json={
                    "id": 1000 + counter["n"],
                    "status": "pending",
                    "point_of_interaction": {
                        "transaction_data": {"qr_code": "PIX", "qr_code_base64": "QQ=="}
                    },
                },
            )
        if request.method == "GET":
            return httpx.Response(200, json={"id": 1001, "status": "cancelled"})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_mp_handler)) as hc:
        gw = MercadoPagoPixGateway(settings, http_client=hc)

        # M11: Stale timestamp rejected
        stale_sig = hmac.new(
            b"wh-sec-123",
            build_mercadopago_manifest(data_id="1001", request_id="r1", ts="1700000000").encode(),
            hashlib.sha256,
        ).hexdigest()
        assert not gw.verify_webhook_signature(
            headers={"x-signature": f"ts=1700000000,v1={stale_sig}", "x-request-id": "r1"},
            query_params={"data.id": "1001"},
            raw_body=b'{"data":{"id":"1001"}}',
        )

        # M11: Mismatched body data.id vs signed query data.id rejected
        now_ts = str(int(time.time()))
        fresh_sig = hmac.new(
            b"wh-sec-123",
            build_mercadopago_manifest(data_id="1001", request_id="r2", ts=now_ts).encode(),
            hashlib.sha256,
        ).hexdigest()
        assert not gw.verify_webhook_signature(
            headers={"x-signature": f"ts={now_ts},v1={fresh_sig}", "x-request-id": "r2"},
            query_params={"data.id": "1001"},
            raw_body=b'{"data":{"id":"9999"}}',
        )
        assert gw.verify_webhook_signature(
            headers={"x-signature": f"ts={now_ts},v1={fresh_sig}", "x-request-id": "r2"},
            query_params={"data.id": "1001"},
            raw_body=b'{"data":{"id":"1001"}}',
        )

        # M6: Expired Pix charge rotates cleanly with a NEW idempotency key & date_of_expiration
        token = generate_access_token()
        job = RenderJob(
            customer_email="exp@estudio.com.br",
            access_token_hash=hash_token(token),
            status=JobStatus.AWAITING_PAYMENT.value,
            original_filename="pix.blend",
            file_size_bytes=512,
            quoted_price_cents=1500,
        )
        db_session.add(job)
        await db_session.commit()

        job_svc = JobService(
            session=db_session,
            storage=LocalStorageProvider(settings),
            settings=settings,
        )
        pay_svc = PaymentService(
            session=db_session,
            gateway=gw,
            job_service=job_svc,
            settings=settings,
        )

        p1 = await pay_svc.create_pix_payment(job.id, token)
        assert p1.external_payment_id == "1001"
        assert seen_expirations[0] is not None

        # Age payment past 30-minute expiration window -> creates fresh charge with new key!
        p1.created_at = datetime.now(UTC) - timedelta(minutes=45)
        await db_session.commit()

        p2 = await pay_svc.create_pix_payment(job.id, token)
        assert p2.external_payment_id == "1002"
        assert p1.status == PaymentStatus.EXPIRED.value
        assert seen_keys[0] != seen_keys[1]


# ---------------------------------------------------------------------------
# M9: Blender tarball SHA-256 verification command
# ---------------------------------------------------------------------------
def test_m9_blender_install_commands_include_sha256_verification() -> None:
    digest = "a" * 64
    cmds = modal_app.build_blender_install_commands("5.3.0", sha256=digest)
    assert any(f"echo '{digest}  /tmp/blender.tar.xz' | sha256sum -c -" in c for c in cmds)

    with pytest.raises(ValueError, match="Invalid SHA-256"):
        modal_app.build_blender_install_commands("5.3.0", sha256="not-a-sha")


# ---------------------------------------------------------------------------
# Section 8: Vendor-neutral provider registry, HTTP worker server, & remote inspection
# ---------------------------------------------------------------------------
async def test_section8_neutral_http_worker_registry_and_remote_inspection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Registry exposes local, modal, http and allows custom provider registration
    providers = list_registered_render_providers()
    assert {"local", "modal", "http"}.issubset(set(providers))

    # Spin up the vendor-neutral worker/http_server.py on an ephemeral localhost port
    monkeypatch.setattr(
        "worker.http_server.execute_modal_render",
        lambda _payload, **_kw: {"outcome": "COMPLETED"},
    )
    monkeypatch.setattr(
        "worker.http_server.execute_isolated_inspect",
        lambda _payload, **_kw: {"render_engine": "CYCLES", "total_frames": 5},
    )

    handler_cls = create_worker_handler(auth_token="node-secret-token")
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        settings = _base_settings(
            tmp_path,
            render_provider="http",
            inspection_provider="http",
            http_worker_url=f"http://127.0.0.1:{port}",
            http_worker_token="node-secret-token",
            http_worker_gpu_type="RTX4090",
            http_worker_hourly_usd=0.55,
            http_worker_max_timeout_seconds=7200,
        )
        rp = create_render_provider(settings)
        assert isinstance(rp, HttpRenderProvider)
        caps = rp.capabilities()
        assert caps.gpu_type == "RTX4090"
        assert caps.hourly_usd == pytest.approx(0.55)
        assert caps.max_timeout_sec == 7200

        payload = WorkerRenderPayload(
            job_id="job-http-1",
            mode="preview",
            blend_download_url="http://storage/input.blend",
            blender_executable="blender",
            cycles_device="OPTIX",
            effective_output_format="PNG",
            is_still_image=False,
            resolution_scale_factor=1.0,
            timeout_seconds=180.0,
            max_budget_sec=180.0,
            callback_base_url="http://api/cb",
            callback_token="tok",
        )
        pid = await rp.submit_render(payload)
        assert pid.startswith("http-")

        # Give background worker thread a moment to finish
        await asyncio.sleep(0.05)
        st = await rp.get_status(pid)
        assert st.state in {"RUNNING", "COMPLETED"}
        assert await rp.cancel(pid) is True

        # Remote HTTP inspection provider
        ip = create_inspection_provider(settings)
        assert isinstance(ip, HttpInspectionProvider)
        storage = LocalStorageProvider(settings)
        report = await ip.inspect_blend(
            job_id="job-http-1",
            blend_key="jobs/job-http-1/input.blend",
            storage=storage,
        )
        assert report["render_engine"] == "CYCLES"
        assert report["total_frames"] == 5

        # Modal inspection provider also offloads via presigned URL
        fake_fn = SimpleNamespace(
            remote=lambda p: {"render_engine": "CYCLES", "url": p["blend_download_url"]}
        )
        modal_ip = ModalInspectionProvider(settings, function_loader=lambda _a, _f: fake_fn)
        mreport = await modal_ip.inspect_blend(
            job_id="job-m-1",
            blend_key="jobs/job-m-1/input.blend",
            storage=storage,
        )
        assert mreport["render_engine"] == "CYCLES"
        assert "/storage/local/jobs/job-m-1/input.blend" in mreport["url"]

        # ModalRenderProvider exposes GPU-tier hourly tariff + cancel/status
        modal_l40s = ModalRenderProvider(
            _base_settings(tmp_path, render_provider="modal", modal_gpu_type="L40S")
        )
        assert modal_l40s.capabilities().hourly_usd == pytest.approx(1.95)
    finally:
        server.shutdown()
        server.server_close()

    # Verify custom registration works without touching core code
    register_render_provider("custom_gpu_test", lambda _s: _FlakyRenderProvider())
    assert "custom_gpu_test" in list_registered_render_providers()
    custom_rp = create_render_provider(_base_settings(tmp_path, render_provider="custom_gpu_test"))
    assert isinstance(custom_rp, _FlakyRenderProvider)
