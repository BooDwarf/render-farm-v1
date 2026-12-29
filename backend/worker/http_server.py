"""Vendor-neutral authenticated HTTP worker server for Blender Cycles.

Deploy inside `worker/Dockerfile` on ANY GPU host (RunPod, Vast.ai, Fly.io,
AWS EC2, GCP, or bare-metal) to decouple the platform from Modal.com.

SECURITY INVARIANT:
This module NEVER imports `app.*`, SQLAlchemy, or boto3, and NEVER receives
DATABASE_URL, Pix keys, or R2 master credentials.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from worker.modal_app import execute_isolated_inspect, execute_modal_render

logger = logging.getLogger("worker.http_server")


class WorkerJobRegistry:
    """Thread-safe in-memory status store for jobs executing on this HTTP worker node."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}

    def register(self, provider_job_id: str) -> threading.Event:
        """Create the entry and return the event that `cancel` sets to stop Blender."""
        cancel_event = threading.Event()
        with self._lock:
            self._jobs[provider_job_id] = {
                "state": "QUEUED",
                "detail": None,
                "cancel_event": cancel_event,
            }
        return cancel_event

    def set_state(self, provider_job_id: str, state: str, detail: str | None = None) -> None:
        with self._lock:
            entry = self._jobs.setdefault(provider_job_id, {})
            if entry.get("state") == "CANCELLED":
                return
            entry["state"] = state
            entry["detail"] = detail

    def get(self, provider_job_id: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self._jobs.get(provider_job_id)
            return dict(entry) if entry is not None else None

    def cancel(self, provider_job_id: str) -> bool:
        with self._lock:
            entry = self._jobs.get(provider_job_id)
            if entry is None:
                return False
            if entry.get("state") in {"QUEUED", "RUNNING"}:
                entry["state"] = "CANCELLED"
                entry["cancel_event"].set()
            return True


def create_worker_handler(
    *,
    auth_token: str,
    blender_bin: str = "/usr/local/bin/blender",
    registry: WorkerJobRegistry | None = None,
) -> type[BaseHTTPRequestHandler]:
    job_registry = registry or WorkerJobRegistry()

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            logger.info("%s - " + format, self.address_string(), *args)

        def _send_json(self, status_code: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _check_auth(self) -> bool:
            header = self.headers.get("Authorization", "")
            if not header.lower().startswith("bearer "):
                self._send_json(401, {"detail": "Missing bearer token."})
                return False
            provided = header[7:].strip()
            if not auth_token or not hmac.compare_digest(provided, auth_token):
                self._send_json(403, {"detail": "Invalid bearer token."})
                return False
            return True

        def _read_json(self) -> dict[str, Any] | None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                parsed = json.loads(raw.decode("utf-8"))
                return parsed if isinstance(parsed, dict) else None
            except Exception:
                self._send_json(400, {"detail": "Invalid JSON body."})
                return None

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/health":
                self._send_json(200, {"status": "ok"})
                return
            if not self._check_auth():
                return
            if self.path.startswith("/jobs/"):
                pid = self.path[len("/jobs/") :].strip("/")
                entry = job_registry.get(pid)
                if entry is None:
                    self._send_json(404, {"detail": "Job not found."})
                    return
                self._send_json(
                    200,
                    {
                        "provider_job_id": pid,
                        "state": entry["state"],
                        "detail": entry.get("detail"),
                    },
                )
                return
            self._send_json(404, {"detail": "Not found."})

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_auth():
                return

            if self.path == "/jobs":
                payload = self._read_json()
                if payload is None:
                    return
                provider_job_id = f"http-{uuid.uuid4().hex[:16]}"
                cancel_event = job_registry.register(provider_job_id)

                def _run() -> None:
                    job_registry.set_state(provider_job_id, "RUNNING")
                    try:
                        res = execute_modal_render(
                            payload, blender_bin=blender_bin, cancel_event=cancel_event
                        )
                        outcome = str(res.get("outcome", "FAILED"))
                        if outcome == "COMPLETED":
                            job_registry.set_state(provider_job_id, "COMPLETED")
                        elif outcome == "PAUSED_BUDGET_CAP":
                            job_registry.set_state(
                                provider_job_id,
                                "COMPLETED",
                                "PAUSED_BUDGET_CAP",
                            )
                        else:
                            job_registry.set_state(provider_job_id, "FAILED", outcome)
                    except Exception as exc:
                        job_registry.set_state(provider_job_id, "FAILED", str(exc))

                thread = threading.Thread(target=_run, daemon=True)
                thread.start()
                self._send_json(202, {"provider_job_id": provider_job_id, "state": "QUEUED"})
                return

            if self.path == "/inspect":
                payload = self._read_json()
                if payload is None:
                    return
                try:
                    report = execute_isolated_inspect(payload, blender_bin=blender_bin)
                    self._send_json(200, report)
                except Exception as exc:
                    self._send_json(422, {"detail": str(exc)})
                return

            if self.path.startswith("/jobs/") and self.path.endswith("/cancel"):
                pid = self.path[len("/jobs/") : -len("/cancel")].strip("/")
                if job_registry.cancel(pid):
                    self._send_json(200, {"provider_job_id": pid, "cancelled": True})
                else:
                    self._send_json(404, {"detail": "Job not found."})
                return

            self._send_json(404, {"detail": "Not found."})

    return _Handler


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )
    host = os.environ.get("WORKER_HOST", "0.0.0.0")
    port = int(os.environ.get("WORKER_PORT", "9000"))
    auth_token = os.environ.get("WORKER_AUTH_TOKEN", "").strip()
    blender_bin = os.environ.get("BLENDER_BIN", "/usr/local/bin/blender")
    if not auth_token:
        raise RuntimeError("WORKER_AUTH_TOKEN must be set before starting worker.http_server.")

    handler = create_worker_handler(auth_token=auth_token, blender_bin=blender_bin)
    server = ThreadingHTTPServer((host, port), handler)
    logger.info("Starting vendor-neutral Cycles HTTP worker on %s:%s", host, port)
    server.serve_forever()


if __name__ == "__main__":
    main()
