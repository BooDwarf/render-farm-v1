from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import DomainError
from app.core.security import generate_access_token, hash_token
from app.db.models import JobStatus, RenderJob
from app.providers.factory import (
    ProviderConfigurationError,
    create_payment_gateway,
    create_render_provider,
    create_storage_provider,
)
from app.providers.payment.mercadopago_pix import MercadoPagoPixGateway
from app.providers.payment.mock_pix import MockPixGateway
from app.providers.render.base import WorkerFrameSpec, WorkerRenderPayload
from app.providers.render.local import LocalRenderProvider
from app.providers.render.modal_provider import ModalRenderProvider, sanitize_modal_payload
from app.providers.storage.local import LocalStorageProvider
from app.providers.storage.r2 import R2StorageProvider
from app.services.job_service import JobService
from worker import modal_app


def _sample_payload() -> WorkerRenderPayload:
    return WorkerRenderPayload(
        job_id="job-modal-123",
        mode="preview",
        blend_download_url="https://r2.example/jobs/123/input.blend?sig=abc",
        blender_executable=r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe",
        cycles_device="OPTIX",
        effective_output_format="PNG",
        is_still_image=False,
        resolution_scale_factor=1.0,
        timeout_seconds=180.0,
        max_budget_sec=180.0,
        callback_base_url="https://api.example/api/v1/internal/jobs/job-modal-123",
        callback_token="job-modal-123.9999999999.hmacsig",
        frames=[
            WorkerFrameSpec(
                frame_number=1,
                already_rendered=False,
                clean_key="jobs/123/frames/frame_000001.png",
                clean_upload_url="https://r2.example/put/frame1",
                watermarked_key="jobs/123/previews/frame_000001.jpg",
                watermarked_upload_url="https://r2.example/put/wm1",
            )
        ],
    )


def test_modal_app_blender_url_and_gpu_validation() -> None:
    assert modal_app.build_blender_download_url("4.2.9") == (
        "https://download.blender.org/release/Blender4.2/blender-4.2.9-linux-x64.tar.xz"
    )
    assert modal_app.build_blender_download_url("5.3.0") == (
        "https://download.blender.org/release/Blender5.3/blender-5.3.0-linux-x64.tar.xz"
    )
    with pytest.raises(ValueError, match="Invalid Blender version"):
        modal_app.build_blender_download_url("invalid")

    assert modal_app.validate_modal_gpu("l4") == "L4"
    assert modal_app.validate_modal_gpu("L40S") == "L40S"
    with pytest.raises(ValueError, match="Unsupported Modal GPU"):
        modal_app.validate_modal_gpu("A100")


def test_modal_app_execute_delegates_to_render_worker_and_blocks_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, Any]] = []

    def fake_execute(payload: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
        captured.append(payload)
        return {"outcome": "COMPLETED", "rendered_frames": 1}

    monkeypatch.setattr(modal_app, "execute_worker_payload", fake_execute)

    payload = _sample_payload().to_dict()
    result = modal_app.execute_modal_render(payload)
    assert result["outcome"] == "COMPLETED"
    assert len(captured) == 1
    # Windows path must be replaced by Linux container blender path
    assert captured[0]["blender_executable"] == "/usr/local/bin/blender"

    # Leaked secrets in payload must be rejected immediately
    bad_payload = dict(payload)
    bad_payload["DATABASE_URL"] = "postgresql://leaked"
    with pytest.raises(ValueError, match="Forbidden secret keys"):
        modal_app.execute_modal_render(bad_payload)


def test_sanitize_modal_payload_keeps_only_presigned_urls_and_callback_token() -> None:
    sanitized = sanitize_modal_payload(_sample_payload())
    assert sanitized["blender_executable"] == "/usr/local/bin/blender"
    assert sanitized["blend_download_url"].startswith("https://r2.example/")
    assert sanitized["callback_token"] == "job-modal-123.9999999999.hmacsig"

    serialized = str(sanitized).lower()
    for forbidden in (
        "database_url",
        "r2_secret_access_key",
        "mercadopago_access_token",
        "internal_cleanup_token",
        "c:\\program files",
    ):
        assert forbidden not in serialized


async def test_modal_render_provider_spawns_asynchronously() -> None:
    settings = Settings(
        render_provider="modal",
        modal_app_name="render-farm-cycles-worker",
        modal_function_name="run_cycles_render",
        modal_gpu_type="L40S",
    )
    spawned_payloads: list[dict[str, Any]] = []
    looked_up: list[tuple[str, str]] = []

    class FakeRemoteFn:
        def spawn(self, payload: dict[str, Any]) -> Any:
            spawned_payloads.append(payload)
            return SimpleNamespace(object_id="fc-01MODALTEST999")

    def fake_loader(app_name: str, fn_name: str) -> Any:
        looked_up.append((app_name, fn_name))
        return FakeRemoteFn()

    provider = ModalRenderProvider(settings, function_loader=fake_loader)
    call_id = await provider.submit_render(_sample_payload())

    assert call_id == "fc-01MODALTEST999"
    assert looked_up == [("render-farm-cycles-worker", "run_cycles_render")]
    assert len(spawned_payloads) == 1
    assert spawned_payloads[0]["blender_executable"] == "/usr/local/bin/blender"


async def test_modal_render_provider_handles_dispatch_errors_cleanly() -> None:
    settings = Settings(render_provider="modal")

    def failing_loader(_app: str, _fn: str) -> Any:
        raise RuntimeError("Modal control plane unreachable")

    provider = ModalRenderProvider(settings, function_loader=failing_loader)
    with pytest.raises(DomainError, match="Modal.com"):
        await provider.submit_render(_sample_payload())

    # Empty object_id must also raise DomainError
    class BadReturnFn:
        def spawn(self, _payload: dict[str, Any]) -> Any:
            return SimpleNamespace(object_id="")

    provider_bad = ModalRenderProvider(settings, function_loader=lambda _a, _f: BadReturnFn())
    with pytest.raises(DomainError, match="identificador"):
        await provider_bad.submit_render(_sample_payload())


def test_provider_factory_selection_and_validation(tmp_path: Path) -> None:
    # Storage: local vs r2
    local_settings = Settings(
        storage_provider="local",
        local_storage_dir=str(tmp_path / "storage"),
        render_provider="local",
        payment_gateway="mock",
    )
    assert isinstance(create_storage_provider(local_settings), LocalStorageProvider)
    assert isinstance(create_render_provider(local_settings), LocalRenderProvider)
    assert isinstance(create_payment_gateway(local_settings), MockPixGateway)

    r2_incomplete = Settings(storage_provider="r2")
    with pytest.raises(ProviderConfigurationError, match="R2_ACCESS_KEY_ID"):
        create_storage_provider(r2_incomplete)

    r2_valid = Settings(
        storage_provider="r2",
        r2_account_id="acct123",
        r2_access_key_id="key123",
        r2_secret_access_key="secret123",
        r2_bucket_name="my-bucket",
    )
    assert isinstance(create_storage_provider(r2_valid), R2StorageProvider)

    # Render: modal L4 / L40S; reject unsupported providers (e.g. runpod/vast)
    modal_l4 = Settings(render_provider="modal", modal_gpu_type="L4")
    modal_l40s = Settings(render_provider="modal", modal_gpu_type="L40S")
    assert isinstance(create_render_provider(modal_l4), ModalRenderProvider)
    assert isinstance(create_render_provider(modal_l40s), ModalRenderProvider)

    modal_missing_app = Settings(render_provider="modal", modal_app_name="")
    with pytest.raises(ProviderConfigurationError, match="MODAL_APP_NAME"):
        create_render_provider(modal_missing_app)

    unsupported_render = Settings.model_construct(render_provider="runpod")
    with pytest.raises(ProviderConfigurationError, match="não suportado"):
        create_render_provider(unsupported_render)

    # Payment: mock blocked in production; mercadopago requires token
    prod_mock = Settings(app_env="production", payment_gateway="mock")
    with pytest.raises(ProviderConfigurationError, match="produção"):
        create_payment_gateway(prod_mock)

    mp_missing = Settings(payment_gateway="mercadopago", mercadopago_access_token="")
    with pytest.raises(ProviderConfigurationError, match="MERCADOPAGO_ACCESS_TOKEN"):
        create_payment_gateway(mp_missing)

    mp_valid = Settings(payment_gateway="mercadopago", mercadopago_access_token="APP_USR-123")
    assert isinstance(create_payment_gateway(mp_valid), MercadoPagoPixGateway)


async def test_job_service_start_preview_works_identically_with_modal_provider(
    tmp_path: Path,
    db_session: AsyncSession,
) -> None:
    settings = Settings(
        app_env="test",
        app_base_url="https://api.renderfarm.example",
        storage_provider="local",
        local_storage_dir=str(tmp_path / "storage"),
        render_provider="modal",
        modal_gpu_type="L4",
        secret_key="modal-integration-secret",
    )
    storage = LocalStorageProvider(settings)
    spawned: list[dict[str, Any]] = []

    class FakeFn:
        def spawn(self, payload: dict[str, Any]) -> Any:
            spawned.append(payload)
            return SimpleNamespace(object_id="fc-modal-preview-01")

    modal_provider = ModalRenderProvider(settings, function_loader=lambda _a, _f: FakeFn())

    raw_token = generate_access_token()
    job = RenderJob(
        customer_email="cloud@estudio.com.br",
        access_token_hash=hash_token(raw_token),
        status=JobStatus.INSPECTED.value,
        original_filename="cena_cloud.blend",
        file_size_bytes=4096,
        r2_input_key="jobs/cloud/input.blend",
        frame_start=1,
        frame_end=10,
        inspection_json={
            "render_engine": "CYCLES",
            "frame_start": 1,
            "frame_end": 10,
            "frame_step": 1,
            "total_frames": 10,
            "effective_output_format": "PNG",
        },
    )
    db_session.add(job)
    await db_session.commit()

    service = JobService(
        session=db_session,
        storage=storage,
        settings=settings,
        render_provider=modal_provider,
    )
    dispatched = await service.start_preview(job.id, raw_token, client_ip="189.10.20.30")

    assert dispatched.status == JobStatus.PREVIEWING.value
    assert dispatched.provider_name == "modal"
    assert dispatched.provider_job_id == "fc-modal-preview-01"
    assert len(spawned) == 1
    assert spawned[0]["mode"] == "preview"
    assert [f["frame_number"] for f in spawned[0]["frames"]] == [1, 6, 10]
    assert spawned[0]["blender_executable"] == "/usr/local/bin/blender"


def test_modal_app_declares_both_remote_functions() -> None:
    """Modal rejects functions declared inside another function, which once broke every deploy."""
    pytest.importorskip("modal")
    assert modal_app.app is not None
    assert modal_app.run_cycles_render is not None
    assert modal_app.run_cycles_inspect is not None
