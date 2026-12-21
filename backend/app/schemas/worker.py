from typing import Annotated, Literal

from pydantic import BaseModel, Field, FiniteFloat

BoundedDurationSec = Annotated[FiniteFloat, Field(ge=0.0, le=86400.0)]


class WorkerFrameCallbackRequest(BaseModel):
    status: Literal["PENDING", "RENDERED", "FAILED"]
    is_sample: bool = False
    r2_clean_key: str | None = Field(default=None, max_length=512)
    r2_watermarked_key: str | None = Field(default=None, max_length=512)
    pure_render_sec: BoundedDurationSec | None = None
    overhead_sec: BoundedDurationSec | None = None


class WorkerStageCallbackRequest(BaseModel):
    stage: Literal["RENDERING", "PACKAGING"]


class WorkerCompleteCallbackRequest(BaseModel):
    mode: Literal["preview", "full"]
    outcome: Literal["COMPLETED", "PAUSED_BUDGET_CAP", "FAILED"]
    pure_render_sec_list: list[BoundedDurationSec] = Field(default_factory=list, max_length=2000)
    per_frame_overhead_sec_list: list[BoundedDurationSec] = Field(
        default_factory=list, max_length=2000
    )
    output_zip_key: str | None = Field(default=None, max_length=512)
    device_used: str | None = Field(default=None, max_length=32)
    error_message: str | None = Field(default=None, max_length=2000)
