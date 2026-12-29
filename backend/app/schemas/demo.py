from uuid import UUID

from pydantic import BaseModel


class DemoScene(BaseModel):
    id: str
    title: str
    description: str
    filename: str
    total_frames: int
    resolution_x: int
    resolution_y: int
    samples: int
    average_frame_seconds: float


class DemoJobResponse(BaseModel):
    job_id: UUID
    access_token: str
    original_filename: str
    status: str
