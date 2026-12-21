"""Contract tests for client.py against a real local HTTP server."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from render_farm_addon.client import (
    ApiError,
    ClientConfig,
    RenderFarmClient,
    SubmitCancelled,
    build_job_url,
    parse_error_detail,
)

JOB_ID = "11111111-2222-3333-4444-555555555555"
TOKEN = "tok/en+with=chars"
KEY = "addon-test-key-at-least-24-characters"


class FakeApi:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.base = ""
        self.create_status = 201
        self.create_body: dict[str, Any] = {"detail": "Limite atingido."}
        self.accepted = True


@pytest.fixture
def api() -> Iterator[FakeApi]:
    state = FakeApi()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            del args

        def _send(self, status: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _record(self) -> bytes:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length)
            state.requests.append(
                {"method": self.command, "path": self.path,
                 "headers": dict(self.headers), "body": body}
            )
            return body

        def do_POST(self) -> None:  # noqa: N802
            self._record()
            if self.path == "/api/v1/jobs":
                if state.create_status != 201:
                    self._send(state.create_status, state.create_body)
                    return
                self._send(201, {
                    "job_id": JOB_ID, "access_token": TOKEN, "status": "CREATED",
                    "upload": {"url": f"{state.base}/upload/input.blend?cl=9",
                               "method": "PUT", "expires_in_seconds": 3600,
                               "headers": {"Content-Type": "application/octet-stream"}},
                })
            elif self.path.endswith("/confirm-upload"):
                self._send(200, {"job_id": JOB_ID, "status": "UPLOADED"})
            elif self.path.endswith("/inspect"):
                reasons = [] if state.accepted else ["Motor EEVEE não suportado."]
                self._send(200, {
                    "job_id": JOB_ID,
                    "status": "INSPECTED" if state.accepted else "REJECTED",
                    "accepted": state.accepted,
                    "inspection": {"rejection_reasons": reasons, "warnings": ["aviso"]},
                })

        def do_PUT(self) -> None:  # noqa: N802
            self._record()
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    state.base = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield state
    server.shutdown()
    server.server_close()


def _client(api: FakeApi, key: str = KEY) -> RenderFarmClient:
    return RenderFarmClient(ClientConfig(
        api_url=api.base, frontend_url="http://site.test/",
        customer_email="artist@example.com", addon_api_key=key,
    ))


def _blend(tmp_path: Path) -> Path:
    path = tmp_path / "scene.blend"
    path.write_bytes(b"BLENDER-v")  # 9 bytes
    return path


def test_submit_runs_full_contract_in_order(api: FakeApi, tmp_path: Path) -> None:
    events: list[tuple[str, float, str]] = []
    result = _client(api).submit(
        str(_blend(tmp_path)), "scene.blend", on_progress=lambda *e: events.append(e)
    )

    assert [(r["method"], r["path"].split("?")[0]) for r in api.requests] == [
        ("POST", "/api/v1/jobs"),
        ("PUT", "/upload/input.blend"),
        ("POST", f"/api/v1/jobs/{JOB_ID}/confirm-upload"),
        ("POST", f"/api/v1/jobs/{JOB_ID}/inspect"),
    ]
    create, put, confirm, inspect = api.requests
    assert json.loads(create["body"]) == {
        "customer_email": "artist@example.com", "original_filename": "scene.blend",
        "file_size_bytes": 9, "cf_turnstile_token": None,
    }
    assert create["headers"]["X-RenderFarm-Addon-Key"] == KEY
    assert put["body"] == b"BLENDER-v"
    assert put["headers"]["Content-Length"] == "9"
    assert put["headers"]["Content-Type"] == "application/octet-stream"
    assert "X-Job-Token" not in put["headers"]
    assert confirm["headers"]["X-Job-Token"] == TOKEN
    assert inspect["headers"]["X-Job-Token"] == TOKEN
    assert not any(r["path"].endswith("/preview") for r in api.requests)

    assert result.accepted is True
    assert result.warnings == ["aviso"]
    assert result.job_url == f"http://site.test/jobs/{JOB_ID}#token=tok%2Fen%2Bwith%3Dchars"
    percents = [e[1] for e in events]
    assert percents == sorted(percents)
    assert percents[-1] == 100.0


def test_no_key_configured_sends_no_key_header(api: FakeApi, tmp_path: Path) -> None:
    _client(api, key="").submit(str(_blend(tmp_path)), "scene.blend")
    assert "X-RenderFarm-Addon-Key" not in api.requests[0]["headers"]


def test_rejected_inspection_returns_reasons(api: FakeApi, tmp_path: Path) -> None:
    api.accepted = False
    result = _client(api).submit(str(_blend(tmp_path)), "scene.blend")
    assert result.accepted is False
    assert result.rejection_reasons == ["Motor EEVEE não suportado."]


def test_server_detail_is_surfaced_verbatim(api: FakeApi, tmp_path: Path) -> None:
    api.create_status = 429
    api.create_body = {"detail": "Limite de 20 envios atingido para este endereço IP."}
    with pytest.raises(ApiError) as exc_info:
        _client(api).submit(str(_blend(tmp_path)), "scene.blend")
    assert exc_info.value.status == 429
    assert exc_info.value.detail == "Limite de 20 envios atingido para este endereço IP."
    assert len(api.requests) == 1


def test_cancel_before_upload_stops_the_flow(api: FakeApi, tmp_path: Path) -> None:
    cancel = threading.Event()

    def on_progress(phase: str, percent: float, message: str) -> None:
        del percent, message
        if phase == "CREATING":
            cancel.set()

    with pytest.raises(SubmitCancelled):
        _client(api).submit(
            str(_blend(tmp_path)), "scene.blend", on_progress=on_progress, cancel_event=cancel
        )
    assert [r["method"] for r in api.requests] == ["POST"]


def test_parse_error_detail_variants() -> None:
    assert parse_error_detail(400, b'{"detail": "Erro."}') == "Erro."
    assert parse_error_detail(422, b'{"detail": [{"msg": "campo"}]}') == "campo"
    assert parse_error_detail(502, b"") == "Request failed (HTTP 502)."
    assert parse_error_detail(500, b"<html>oops") == "<html>oops"


def test_build_job_url_matches_encode_uri_component() -> None:
    url = build_job_url("https://renderfarm.com.br/", JOB_ID, "a b/c!~*'()")
    assert url == f"https://renderfarm.com.br/jobs/{JOB_ID}#token=a%20b%2Fc!~*'()"
