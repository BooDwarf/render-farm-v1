from typing import Literal

from pydantic import BaseModel, Field


class WorkerFrameCallbackRequest(BaseModel):
    status: Literal["PENDING", "RENDERED", "FAILED"]
    is_sample: bool = False
    r2_clean_key: str | None = None
    r2_watermarked_key: str | None = None
    pure_render_sec: float | None = Field(default=None, ge=0.0)


class WorkerStageCallbackRequest(BaseModel):
    stage: Literal["RENDERING", "PACKAGING"]


class WorkerCompleteCallbackRequest(BaseModel):
    mode: Literal["preview", "full"]
    outcome: Literal["COMPLETED", "PAUSED_BUDGET_CAP", "FAILED"]
    pure_render_sec_list: list[float] = Field(default_factory=list)
    output_zip_key: str | None = None
    device_used: str | None = None
    error_message: str | None = None
