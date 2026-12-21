"""Demo render provider: replays frames that Blender rendered ahead of time.

The free demo host has no GPU and no Blender. The sample scenes in backend/demo/scenes were
rendered once with Cycles (backend/demo/build_samples.py), with the real time of every frame saved.
This provider runs the real worker code (download, watermark, callbacks, zip, upload) and replaces
only the "run Blender" step with "copy the frame that Blender already made".

Uploaded files never come here. They go to DEMO_UPLOAD_RENDER_PROVIDER, when one is configured.
"""

from __future__ import annotations

import logging
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from PIL import Image

from app.core.config import Settings
from app.core.exceptions import DomainError
from app.demo.scenes import SampleScene, get_scene
from app.providers.render.base import (
    ProviderCapabilities,
    ProviderJobStatus,
    RenderProvider,
    WorkerRenderPayload,
)
from worker.render_worker import BlenderFrameRunResult, BlenderRunner, execute_worker_payload

logger = logging.getLogger(__name__)

ID_PREFIX = "replay-"


def _format_clock(seconds: float) -> str:
    minutes, rest = divmod(max(0.0, seconds), 60)
    return f"{int(minutes):02d}:{rest:05.2f}"


def make_replay_runner(
    scene: SampleScene,
    *,
    scale: float,
    pause_sec: float,
    cancelled: threading.Event,
) -> BlenderRunner:
    """Build a stand-in for "run Blender on one frame" with the same inputs and outputs."""

    def run(
        cmd: list[str], timeout_sec: float, output_dir: Path, frame_number: int
    ) -> BlenderFrameRunResult:
        del cmd, timeout_sec
        if cancelled.is_set():
            raise RuntimeError("Render cancelado.")
        time.sleep(pause_sec)
        target = output_dir / f"frame_{frame_number:06d}.png"
        source = scene.frame_path(frame_number)
        if scale < 1.0:
            with Image.open(source) as frame:
                size = (round(frame.width * scale), round(frame.height * scale))
                frame.resize(size, Image.Resampling.LANCZOS).save(target)
        else:
            # Copying the file as it is saves the demo server from compressing every PNG again.
            shutil.copyfile(source, target)
        # Cycles time grows with the pixel count, so a 25% preview costs 1/16 of the full frame.
        seconds = scene.frame_seconds(frame_number) * scale**2
        return BlenderFrameRunResult(
            returncode=0,
            stdout=f"Time: {_format_clock(seconds)} (Saving: 00:00.00)",
            stderr="",
            wall_sec=seconds,
            timed_out=False,
            output_file=target,
        )

    return run


class ReplayRenderProvider(RenderProvider):
    provider_name = "replay"

    # Shared by every request: at most two replays at a time on the small demo server.
    _pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="replay")
    _running: dict[str, threading.Event] = {}

    def __init__(self, settings: Settings, upload_provider: RenderProvider | None = None) -> None:
        self._settings = settings
        self._upload_provider = upload_provider

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_name=self.provider_name,
            hourly_usd=self._settings.provider_hourly_usd,
            supports_cancel=True,
        )

    async def submit_render(self, payload: WorkerRenderPayload) -> str:
        if payload.sample_scene_id is None:
            if self._upload_provider is None:
                raise DomainError("Esta demonstração renderiza apenas as cenas de exemplo.")
            return await self._upload_provider.submit_render(payload)

        scene = get_scene(self._settings, payload.sample_scene_id)
        provider_job_id = f"{ID_PREFIX}{uuid.uuid4().hex[:12]}"
        cancelled = threading.Event()
        self._running[provider_job_id] = cancelled
        self._pool.submit(
            self._run, provider_job_id, self._to_internal_urls(payload.to_dict()), scene, cancelled
        )
        return provider_job_id

    def _to_internal_urls(self, value: Any) -> Any:
        """Point the payload's URLs at this process instead of going out through the internet."""
        public = self._settings.app_base_url.rstrip("/")
        internal = self._settings.demo_internal_base_url.rstrip("/")
        if isinstance(value, dict):
            return {key: self._to_internal_urls(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self._to_internal_urls(item) for item in value]
        if isinstance(value, str) and value.startswith(f"{public}/"):
            return internal + value[len(public) :]
        return value

    def _run(
        self,
        provider_job_id: str,
        payload: dict[str, Any],
        scene: SampleScene,
        cancelled: threading.Event,
    ) -> None:
        try:
            execute_worker_payload(
                payload,
                blender_runner=make_replay_runner(
                    scene,
                    scale=float(payload["resolution_scale_factor"]),
                    pause_sec=self._settings.demo_replay_frame_seconds,
                    cancelled=cancelled,
                ),
            )
        except Exception:
            logger.exception("Replay %s crashed", provider_job_id)
        finally:
            self._running.pop(provider_job_id, None)

    async def get_status(self, provider_job_id: str) -> ProviderJobStatus:
        if not provider_job_id.startswith(ID_PREFIX) and self._upload_provider is not None:
            return await self._upload_provider.get_status(provider_job_id)
        state = "RUNNING" if provider_job_id in self._running else "UNKNOWN"
        return ProviderJobStatus(provider_job_id=provider_job_id, state=state)

    async def cancel(self, provider_job_id: str) -> bool:
        if not provider_job_id.startswith(ID_PREFIX) and self._upload_provider is not None:
            return await self._upload_provider.cancel(provider_job_id)
        event = self._running.get(provider_job_id)
        if event is None:
            return False
        event.set()
        return True
