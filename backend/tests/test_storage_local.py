from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
import zstandard as zstd
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_inspect_runner, get_storage_provider
from app.core.config import Settings, get_settings
from app.db.models import JobStatus
from app.db.session import get_db_session
from app.main import create_app
from app.providers.storage.local import LocalStorageProvider


def _make_local_settings(tmp_path: Path) -> Settings:
    return Settings(
        app_env="test",
        app_base_url="http://test",
        storage_provider="local",
        local_storage_dir=str(tmp_path / "storage"),
        secret_key="test-secret-key-for-hmac-signing",
        modal_blender_version="5.3.0",
    )


def test_local_storage_blocks_path_traversal(tmp_path: Path) -> None:
    provider = LocalStorageProvider(_make_local_settings(tmp_path))
    with pytest.raises(ValueError, match="Invalid storage object key"):
        provider.resolve_safe_path("../outside.blend")
    with pytest.raises(ValueError, match="Invalid storage object key"):
        provider.resolve_safe_path("jobs/../../secret.txt")


async def test_local_storage_signed_upload_download_and_delete(
    tmp_path: Path,
    db_session: AsyncSession,
) -> None:
    settings = _make_local_settings(tmp_path)
    storage = LocalStorageProvider(settings)

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_provider] = lambda: storage

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db

    put_signed = await storage.generate_presigned_upload_url("jobs/demo/input.blend")
    put_path = f"{urlsplit(put_signed.url).path}?{urlsplit(put_signed.url).query}"

    payload = zstd.ZstdCompressor().compress(b"BLENDER17-01v0503" + b"\x00" * 256)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Tampered signature must be rejected
        bad_resp = await client.put(f"{put_path}tampered", content=payload)
        assert bad_resp.status_code == 403

        # Valid signed PUT succeeds
        ok_resp = await client.put(put_path, content=payload)
        assert ok_resp.status_code == 200
        assert await storage.get_object_size("jobs/demo/input.blend") == len(payload)

        # Prefix read returns exact start bytes
        prefix = await storage.read_bytes_prefix("jobs/demo/input.blend", max_bytes=16)
        assert prefix == payload[:16]

        # Valid signed GET returns identical bytes
        get_signed = await storage.generate_presigned_download_url(
            "jobs/demo/input.blend",
            download_filename="input.blend",
        )
        get_path = f"{urlsplit(get_signed.url).path}?{urlsplit(get_signed.url).query}"
        dl_resp = await client.get(get_path)
        assert dl_resp.status_code == 200
        assert dl_resp.content == payload

        # GET using PUT signature must fail
        wrong_method = await client.get(put_path)
        assert wrong_method.status_code == 403

    deleted = await storage.delete_objects(["jobs/demo/input.blend", "jobs/demo/missing.blend"])
    assert deleted == 1
    assert await storage.get_object_size("jobs/demo/input.blend") is None


async def test_jobs_e2e_upload_confirm_inspect_and_auth(
    tmp_path: Path,
    db_session: AsyncSession,
) -> None:
    settings = _make_local_settings(tmp_path)
    storage = LocalStorageProvider(settings)

    async def fake_inspect_runner(**_kwargs: Any) -> dict[str, Any]:
        return {
            "blender_version": "5.3.0",
            "file_blender_version": "5.3.0",
            "scene_name": "MainScene",
            "render_engine": "CYCLES",
            "has_camera": True,
            "frame_start": 1,
            "frame_end": 50,
            "frame_step": 1,
            "total_frames": 50,
            "resolution_x": 1920,
            "resolution_y": 1080,
            "resolution_percentage": 100,
            "samples": 64,
            "file_format": "PNG",
            "missing_files": [],
            "unbaked_physics_warnings": [],
        }

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_provider] = lambda: storage
    app.dependency_overrides[get_inspect_runner] = lambda: fake_inspect_runner

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db

    blend_payload = zstd.ZstdCompressor().compress(b"BLENDER17-01v0503" + b"\x00" * 512)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Reject .zip upfront
        zip_resp = await client.post(
            "/jobs",
            json={
                "customer_email": "artista@estudio.com.br",
                "original_filename": "projeto.zip",
                "file_size_bytes": 1024,
            },
        )
        assert zip_resp.status_code == 422
        assert ".zip" in zip_resp.json()["detail"]

        # 2. Create valid .blend job
        create_resp = await client.post(
            "/jobs",
            json={
                "customer_email": "artista@estudio.com.br",
                "original_filename": "animacao_produto.blend",
                "file_size_bytes": len(blend_payload),
            },
        )
        assert create_resp.status_code == 201
        created = create_resp.json()
        job_id = created["job_id"]
        token = created["access_token"]
        assert created["status"] == JobStatus.CREATED.value

        # 3. Direct upload to signed local storage URL
        upload_url = created["upload"]["url"]
        upload_path = f"{urlsplit(upload_url).path}?{urlsplit(upload_url).query}"
        put_resp = await client.put(upload_path, content=blend_payload)
        assert put_resp.status_code == 200

        # 4. Confirm upload (fails without token, succeeds with X-Job-Token)
        no_auth = await client.post(f"/jobs/{job_id}/confirm-upload")
        assert no_auth.status_code == 403

        confirm_resp = await client.post(
            f"/jobs/{job_id}/confirm-upload",
            headers={"X-Job-Token": token},
        )
        assert confirm_resp.status_code == 200
        assert confirm_resp.json()["status"] == JobStatus.UPLOADED.value
        assert confirm_resp.json()["compression"] == "zstd"

        # 5. Inspect job
        inspect_resp = await client.post(
            f"/jobs/{job_id}/inspect",
            headers={"X-Job-Token": token},
        )
        assert inspect_resp.status_code == 200
        inspected = inspect_resp.json()
        assert inspected["status"] == JobStatus.INSPECTED.value
        assert inspected["accepted"] is True
        assert inspected["inspection"]["total_frames"] == 50

        # 6. Fetch job via query token
        detail_resp = await client.get(f"/jobs/{job_id}", params={"token": token})
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert detail["status"] == JobStatus.INSPECTED.value
        assert detail["frame_start"] == 1
        assert detail["frame_end"] == 50


async def test_confirm_upload_rejects_fake_blend_and_cleans_object(
    tmp_path: Path,
    db_session: AsyncSession,
) -> None:
    settings = _make_local_settings(tmp_path)
    storage = LocalStorageProvider(settings)

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_provider] = lambda: storage

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db

    fake_payload = b"PK\x03\x04this is actually a zip renamed to .blend"

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        create_resp = await client.post(
            "/jobs",
            json={
                "customer_email": "teste@exemplo.com.br",
                "original_filename": "disfarcado.blend",
                "file_size_bytes": len(fake_payload),
            },
        )
        created = create_resp.json()
        job_id = created["job_id"]
        token = created["access_token"]

        upload_url = created["upload"]["url"]
        upload_path = f"{urlsplit(upload_url).path}?{urlsplit(upload_url).query}"
        await client.put(upload_path, content=fake_payload)

        confirm_resp = await client.post(
            f"/jobs/{job_id}/confirm-upload",
            headers={"X-Job-Token": token},
        )
        assert confirm_resp.status_code == 422

        # File was deleted and job transitioned to FAILED
        assert await storage.get_object_size(f"jobs/{job_id}/input.blend") is None
        detail_resp = await client.get(f"/jobs/{job_id}", headers={"X-Job-Token": token})
        assert detail_resp.json()["status"] == JobStatus.FAILED.value
