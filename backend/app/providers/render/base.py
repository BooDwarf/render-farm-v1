from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, Literal


@dataclass(frozen=True, slots=True)
class ProviderCapabilities:
    """Declares execution limits and pricing characteristics for a RenderProvider."""

    provider_name: str
    gpu_type: str = "L4"
    hourly_usd: float = 0.80
    max_timeout_sec: int = 3600
    supports_cancel: bool = False
    strict_gpu: bool = False


@dataclass(frozen=True, slots=True)
class ProviderJobStatus:
    """Live provider-side execution status returned by get_status()."""

    provider_job_id: str
    state: Literal["QUEUED", "RUNNING", "COMPLETED", "FAILED", "CANCELLED", "UNKNOWN"]
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class WorkerFrameSpec:
    frame_number: int
    already_rendered: bool = False
    clean_key: str | None = None
    clean_upload_url: str | None = None
    clean_download_url: str | None = None
    watermarked_key: str | None = None
    watermarked_upload_url: str | None = None


@dataclass(frozen=True, slots=True)
class WorkerRenderPayload:
    """Strictly isolated job payload: presigned URLs + ephemeral callback token only."""

    job_id: str
    mode: Literal["preview", "full"]
    blend_download_url: str
    blender_executable: str
    cycles_device: str
    effective_output_format: str
    is_still_image: bool
    resolution_scale_factor: float
    timeout_seconds: float
    max_budget_sec: float
    callback_base_url: str
    callback_token: str
    frames: list[WorkerFrameSpec] = field(default_factory=list)
    output_zip_key: str | None = None
    output_zip_upload_url: str | None = None
    strict_gpu: bool = False
    max_output_zip_bytes: int = 4_800_000_000
    # Only the demo's replay provider reads this; other workers ignore it.
    sample_scene_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class RenderProvider(ABC):
    """Abstract 1-GPU-per-job execution backend (Local, Modal, vendor-neutral HTTP, etc.)."""

    provider_name: str

    @abstractmethod
    async def submit_render(self, payload: WorkerRenderPayload) -> str:
        """Dispatch a preview or full render job and return a provider_job_id."""

    def capabilities(self) -> ProviderCapabilities:
        """Return provider execution limits and hourly GPU cost."""
        return ProviderCapabilities(provider_name=self.provider_name)

    async def get_status(self, provider_job_id: str) -> ProviderJobStatus:
        """Query the execution backend for current status of a dispatched job."""
        return ProviderJobStatus(provider_job_id=provider_job_id, state="UNKNOWN")

    async def cancel(self, provider_job_id: str) -> bool:
        """Attempt to terminate a running or queued render job."""
        del provider_job_id
        return False
