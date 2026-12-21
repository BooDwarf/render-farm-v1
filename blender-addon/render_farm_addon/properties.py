"""Scene-level state written by the modal submit operator and read by the panel."""

from __future__ import annotations

import bpy  # type: ignore[import-not-found]
from bpy.props import (  # type: ignore[import-not-found]
    EnumProperty,
    FloatProperty,
    PointerProperty,
    StringProperty,
)
from bpy.types import PropertyGroup, Scene  # type: ignore[import-not-found]

PHASE_ITEMS = [
    ("IDLE", "Idle", "No submission running"),
    ("SAVING", "Saving", "Writing a temporary copy of the scene"),
    ("CREATING", "Creating job", "Registering the job on the server"),
    ("UPLOADING", "Uploading", "Transferring the .blend file"),
    ("CONFIRMING", "Confirming", "Validating the uploaded file"),
    ("INSPECTING", "Inspecting", "Running the server-side scene inspection"),
    ("DONE", "Done", "Submission finished"),
    ("ERROR", "Error", "Submission failed"),
    ("CANCELLED", "Cancelled", "Submission cancelled by the user"),
]


class RenderFarmState(PropertyGroup):
    phase: EnumProperty(  # type: ignore[valid-type]
        name="Phase",
        items=PHASE_ITEMS,
        default="IDLE",
    )
    percent: FloatProperty(  # type: ignore[valid-type]
        name="Progress",
        default=0.0,
        min=0.0,
        max=100.0,
        subtype="PERCENTAGE",
    )
    message: StringProperty(name="Message", default="")  # type: ignore[valid-type]
    job_id: StringProperty(name="Job ID", default="")  # type: ignore[valid-type]
    job_url: StringProperty(name="Job URL", default="")  # type: ignore[valid-type]
    last_error: StringProperty(name="Last error", default="")  # type: ignore[valid-type]

    @property
    def is_running(self) -> bool:
        return self.phase in {"SAVING", "CREATING", "UPLOADING", "CONFIRMING", "INSPECTING"}

    def reset(self) -> None:
        self.phase = "IDLE"
        self.percent = 0.0
        self.message = ""
        self.job_id = ""
        self.job_url = ""
        self.last_error = ""


def register() -> None:
    bpy.utils.register_class(RenderFarmState)
    Scene.render_farm_state = PointerProperty(type=RenderFarmState)


def unregister() -> None:
    del Scene.render_farm_state
    bpy.utils.unregister_class(RenderFarmState)
