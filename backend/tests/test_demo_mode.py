"""Public demo: a visitor goes from the home page to a finished zip with nothing but a browser."""

from __future__ import annotations

import asyncio
import io
import json
import socket
import threading
import time
import zipfile
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import uvicorn
from PIL import Image

from app.core.config import Settings, get_settings
from app.db import session as db_session_module
from app.db.base import Base
from app.main import create_app
from app.services.maintenance import cleanup_once, reconcile_once

FRAMES = 4


def _write_scene(root: Path) -> None:
    folder = root / "mini"
    (folder / "frames").mkdir(parents=True)
    (folder / "scene.blend").write_bytes(b"BLENDER17-01v0503" + b"\0" * 64)
    (folder / "scene.json").write_text(
        json.dumps(
            {"order": 1, "title": "Mini", "description": "Teste", "filename": "mini.blend"}
        )
    )
    (folder / "timings.json").write_text(json.dumps({str(n): 10.0 for n in range(1, FRAMES + 1)}))
    (folder / "inspection.json").write_text(
        json.dumps(
            {
                "blender_version": "5.3.1",
                "file_blender_version": "5.3.31",
                "render_engine": "CYCLES",
                "has_camera": True,
                "frame_start": 1,
                "frame_end": FRAMES,
                "frame_step": 1,
                "total_frames": FRAMES,
                "resolution_x": 64,
                "resolution_y": 36,
                "resolution_percentage": 100,
                "samples": 16,
                "file_format": "PNG",
                "missing_files": [],
                "unbaked_physics_warnings": [],
            }
        )
    )
    for number in range(1, FRAMES + 1):
        Image.new("RGB", (64, 36), (number * 40, 80, 20)).save(
            folder / "frames" / f"frame_{number:06d}.png"
        )


def demo_settings(tmp_path: Path, port: int = 8000, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "app_env": "demo",
        "app_base_url": f"http://127.0.0.1:{port}",
        "frontend_base_url": f"http://127.0.0.1:{port}",
        "cors_origins": f"http://127.0.0.1:{port}",
        "demo_internal_base_url": f"http://127.0.0.1:{port}",
        "demo_scenes_dir": str(tmp_path / "scenes"),
        "demo_replay_frame_seconds": 0.0,
        "database_url": f"sqlite+aiosqlite:///{(tmp_path / 'demo.db').as_posix()}",
        "local_storage_dir": str(tmp_path / "storage"),
        "secret_key": "demo-mode-secret-key-with-32-characters",
        "internal_cleanup_token": "demo-mode-cleanup-token-24",
        "render_provider": "replay",
        "email_provider": "none",
    }
    return Settings(_env_file=None, **(values | overrides))


@pytest.fixture
def demo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[httpx.Client, Settings]]:
    """A real server on a real port, because the replay worker talks to the API over HTTP."""
    _write_scene(tmp_path / "scenes")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    settings = demo_settings(tmp_path, port)
    settings.validate_runtime_security()
    monkeypatch.setattr(db_session_module, "get_settings", lambda: settings)
    monkeypatch.setattr("app.main.get_settings", lambda: settings)

    async def create_schema() -> None:
        engine = db_session_module.get_engine()
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        await db_session_module.dispose_engine()

    asyncio.run(create_schema())
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    origin = {"Origin": f"http://127.0.0.1:{port}"}
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", headers=origin, timeout=20) as client:
        yield client, settings
    server.should_exit = True
    thread.join(timeout=10)


def wait_for(client: httpx.Client, order: dict[str, str], status: str) -> dict[str, object]:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        job = get_job(client, order)
        if job["status"] == status:
            return job
        assert job["status"] != "FAILED", job["error_message"]
        time.sleep(0.05)
    raise AssertionError(f"job stayed in {job['status']}, expected {status}")


def get_job(client: httpx.Client, order: dict[str, str]) -> dict[str, object]:
    return client.get(
        f"/api/v1/jobs/{order['job_id']}", headers={"X-Job-Token": order["access_token"]}
    ).json()


def order_until_quoted(client: httpx.Client) -> dict[str, str]:
    order = client.post("/api/v1/demo/scenes/mini/order")
    assert order.status_code == 201, order.text
    data = order.json()
    assert data["status"] == "INSPECTED"
    token = {"X-Job-Token": data["access_token"]}
    assert client.post(f"/api/v1/jobs/{data['job_id']}/preview", headers=token).status_code == 202
    return data


def test_guest_orders_a_sample_pays_simulated_pix_and_downloads_the_zip(
    demo: tuple[httpx.Client, Settings],
) -> None:
    client, _ = demo
    config = client.get("/api/v1/config").json()
    assert config["demo"] is True
    assert config["uploads_enabled"] is False
    assert [scene["id"] for scene in client.get("/api/v1/demo/scenes").json()] == ["mini"]

    order = order_until_quoted(client)
    token = {"X-Job-Token": order["access_token"]}
    quoted = wait_for(client, order, "AWAITING_PAYMENT")
    assert quoted["pure_render_sec_per_frame"] == 10.0
    assert quoted["is_sample"] is True
    previews = [f for f in quoted["frames"] if f["watermarked_url"]]  # type: ignore[index]
    assert len(previews) == 3
    # Clean frames stay private until the job is paid and finished.
    assert all(frame["image_url"] is None for frame in quoted["frames"])  # type: ignore[index]

    client.post(f"/api/v1/jobs/{order['job_id']}/payments/pix", headers=token)
    paid = client.post(f"/api/v1/jobs/{order['job_id']}/payments/mock-approve", headers=token)
    assert paid.json()["dispatched"] is True

    done = wait_for(client, order, "DONE")
    assert all(frame["image_url"] for frame in done["frames"])  # type: ignore[index]
    archive = client.get(str(done["output_download_url"]))
    names = zipfile.ZipFile(io.BytesIO(archive.content)).namelist()
    assert names == [f"frame_{n:06d}.png" for n in range(1, FRAMES + 1)]


def test_demo_account_pays_with_credits_and_can_only_look_at_the_admin_panel(
    demo: tuple[httpx.Client, Settings],
) -> None:
    client, settings = demo
    assert client.get("/api/v1/admin/overview").status_code == 404
    assert client.post("/api/v1/demo/session").status_code == 204
    me = client.get("/api/v1/auth/me").json()
    assert me["credit_balance_centavos"] == settings.demo_welcome_credits_centavos

    order = order_until_quoted(client)
    quoted = wait_for(client, order, "AWAITING_PAYMENT")
    paid = client.post(f"/api/v1/jobs/{order['job_id']}/pay-with-credits")
    assert paid.status_code == 200, paid.text
    wait_for(client, order, "DONE")
    balance = client.get("/api/v1/credits/balance").json()["credit_balance_centavos"]
    assert balance == me["credit_balance_centavos"] - quoted["quoted_price_cents"]  # type: ignore[operator]

    assert client.get("/api/v1/admin/overview").json()["total_jobs"] == 1
    assert client.post("/api/v1/admin/maintenance/cleanup").status_code == 403


def test_many_visitors_at_once_all_finish(demo: tuple[httpx.Client, Settings]) -> None:
    client, _ = demo
    orders = [order_until_quoted(client) for _ in range(5)]
    for order in orders:
        wait_for(client, order, "AWAITING_PAYMENT")
        token = {"X-Job-Token": order["access_token"]}
        client.post(f"/api/v1/jobs/{order['job_id']}/payments/pix", headers=token)
        client.post(f"/api/v1/jobs/{order['job_id']}/payments/mock-approve", headers=token)
    for order in orders:
        wait_for(client, order, "DONE")


def test_uploads_and_email_login_are_refused_with_an_explanation(
    demo: tuple[httpx.Client, Settings],
) -> None:
    client, _ = demo
    upload = client.post(
        "/api/v1/jobs",
        json={
            "customer_email": "a@b.com",
            "original_filename": "x.blend",
            "file_size_bytes": 10,
        },
    )
    assert upload.status_code == 403
    assert "cenas de exemplo" in upload.json()["detail"]
    otp = client.post("/api/v1/auth/request-otp", json={"email": "a@b.com"})
    assert otp.status_code == 403


def test_demo_endpoints_do_not_exist_outside_the_demo(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    settings = Settings(_env_file=None, app_env="test", local_storage_dir=str(tmp_path))
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    client = TestClient(app)
    assert client.get("/api/v1/demo/scenes").status_code == 404
    assert client.post("/api/v1/demo/session").status_code == 404
    assert client.get("/api/v1/config").json()["demo"] is False


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"payment_gateway": "mercadopago"}, "PAYMENT_GATEWAY"),
        ({"render_provider": "local"}, "RENDER_PROVIDER"),
        ({"demo_upload_render_provider": "local"}, "DEMO_UPLOAD_RENDER_PROVIDER"),
        ({"email_provider": "dev"}, "EMAIL_PROVIDER"),
        ({"secret_key": "curta"}, "SECRET_KEY"),
        ({"rate_limit_enabled": False}, "Rate limit"),
    ],
)
def test_demo_refuses_to_start_with_unsafe_settings(
    tmp_path: Path, override: dict[str, object], message: str
) -> None:
    with pytest.raises(RuntimeError, match=message):
        demo_settings(tmp_path, **override).validate_runtime_security()


def test_public_url_comes_from_the_hosting_platform(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, render_external_url="https://demo.onrender.com/")
    assert settings.app_base_url == "https://demo.onrender.com"
    assert settings.cors_origins_list == ["https://demo.onrender.com"]
    explicit = Settings(
        _env_file=None,
        render_external_url="https://demo.onrender.com",
        app_base_url="https://renderfarm.example",
    )
    assert explicit.app_base_url == "https://renderfarm.example"
    assert demo_settings(tmp_path, app_base_url="https://x.example").cookie_secure is True


async def test_maintenance_functions_run_against_an_empty_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = demo_settings(tmp_path)
    monkeypatch.setattr(db_session_module, "get_settings", lambda: settings)
    async with db_session_module.get_engine().begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        assert (await reconcile_once(settings)).actions == []
        assert (await cleanup_once(settings)).expired_jobs_count == 0
    finally:
        await db_session_module.dispose_engine()


def test_website_is_served_by_the_api(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<title>RenderFarm</title>")
    (dist / "assets" / "app-abc.js").write_text("1")
    (tmp_path / "secret.txt").write_text("segredo")
    settings = Settings(
        _env_file=None, app_env="test", serve_frontend=True, frontend_dist_dir=str(dist)
    )
    client = TestClient(create_app(settings))
    for page in ("/", "/precos", "/jobs/123"):
        response = client.get(page)
        assert "RenderFarm" in response.text
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert "immutable" in client.get("/assets/app-abc.js").headers["cache-control"]
    assert client.get("/api/v1/nope").status_code == 404
    assert "segredo" not in client.get("/..%2Fsecret.txt").text
    assert client.get("/health").json()
