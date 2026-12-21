"""3D Viewport sidebar panel (N > RenderFarm)."""

from __future__ import annotations

import bpy  # type: ignore[import-not-found]
from bpy.types import Panel  # type: ignore[import-not-found]

from .preferences import get_preferences

_PHASE_ICONS = {
    "IDLE": "INFO",
    "DONE": "CHECKMARK",
    "ERROR": "ERROR",
    "CANCELLED": "CANCEL",
}


class VIEW3D_PT_renderfarm(Panel):
    bl_label = "RenderFarm"
    bl_idname = "VIEW3D_PT_renderfarm"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "RenderFarm"

    def draw(self, context: bpy.types.Context) -> None:
        layout = self.layout
        state = context.scene.render_farm_state
        prefs = get_preferences(context)

        if not prefs.customer_email.strip():
            box = layout.box()
            box.label(text="Set your e-mail in the add-on preferences.", icon="ERROR")

        col = layout.column(align=True)
        col.enabled = not state.is_running
        col.operator("renderfarm.preflight", icon="VIEWZOOM")
        col.operator("renderfarm.pack_resources", icon="PACKAGE")

        row = layout.row()
        row.scale_y = 1.5
        row.enabled = not state.is_running
        row.operator("renderfarm.submit", icon="EXPORT")

        if state.phase == "IDLE":
            return

        box = layout.box()
        if state.is_running:
            box.label(text=f"{state.phase.title()}: {state.percent:.0f}%", icon="TIME")
            box.prop(state, "percent", text="", slider=True)
            box.label(text="Press ESC to cancel.")
        else:
            box.label(text=state.phase.title(), icon=_PHASE_ICONS.get(state.phase, "INFO"))
        if state.message:
            for line in _wrap(state.message, 48):
                box.label(text=line)

        if state.job_url:
            layout.operator("renderfarm.open_job", icon="URL")


def _wrap(text: str, width: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) > width and current:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines[:6]


def register() -> None:
    bpy.utils.register_class(VIEW3D_PT_renderfarm)


def unregister() -> None:
    bpy.utils.unregister_class(VIEW3D_PT_renderfarm)
