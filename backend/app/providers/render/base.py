from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, Literal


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

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class RenderProvider(ABC):
    """Abstract 1-GPU-per-job execution backend (LocalProvider, ModalProvider, etc.)."""

    provider_name: str

    @abstractmethod
    async def submit_render(self, payload: WorkerRenderPayload) -> str:
        """Dispatch a preview or full render job and return a provider_job_id."""
