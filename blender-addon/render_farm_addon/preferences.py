"""Add-on preferences: endpoints, artist e-mail and the optional API key.

The API key is stored in Blender preferences (userpref.blend), never inside the
shipped ZIP. A key embedded in a public add-on would be trivially extractable.
"""

from __future__ import annotations

import bpy  # type: ignore[import-not-found]
from bpy.props import BoolProperty, StringProperty  # type: ignore[import-not-found]
from bpy.types import AddonPreferences  # type: ignore[import-not-found]

DEFAULT_API_URL = "http://localhost:8000"
DEFAULT_FRONTEND_URL = "http://localhost:5173"


class RenderFarmPreferences(AddonPreferences):
    # Extensions must use __package__; a hardcoded string silently breaks lookup
    bl_idname = __package__

    api_url: StringProperty(  # type: ignore[valid-type]
        name="API URL",
        description="Base URL of the RenderFarm backend, without a trailing slash",
        default=DEFAULT_API_URL,
    )
    frontend_url: StringProperty(  # type: ignore[valid-type]
        name="Site URL",
        description="Base URL of the RenderFarm website used to open the job page",
        default=DEFAULT_FRONTEND_URL,
    )
    customer_email: StringProperty(  # type: ignore[valid-type]
        name="E-mail",
        description="E-mail that will receive the job notifications",
        default="",
    )
    addon_api_key: StringProperty(  # type: ignore[valid-type]
        name="API Key",
        description=(
            "Optional key provided by RenderFarm. When set, it is sent as the "
            "X-RenderFarm-Addon-Key header so the add-on can skip the website's "
            "anti-robot check. Keep it private"
        ),
        default="",
        subtype="PASSWORD",
    )
    verify_tls: BoolProperty(  # type: ignore[valid-type]
        name="Verify HTTPS certificates",
        description=(
            "Disable only to test against a local server with a self-signed "
            "certificate. Leave enabled in production"
        ),
        default=True,
    )

    def draw(self, context: bpy.types.Context) -> None:
        del context
        layout = self.layout

        col = layout.column(align=True)
        col.prop(self, "api_url")
        col.prop(self, "frontend_url")

        col = layout.column(align=True)
        col.prop(self, "customer_email")
        col.prop(self, "addon_api_key")

        box = layout.box()
        box.label(text="The API key is stored in your Blender preferences only.", icon="LOCKED")
        box.prop(self, "verify_tls")


def get_preferences(context: bpy.types.Context) -> RenderFarmPreferences:
    """Return this add-on's preferences for the given context."""
    return context.preferences.addons[__package__].preferences


def register() -> None:
    bpy.utils.register_class(RenderFarmPreferences)


def unregister() -> None:
    bpy.utils.unregister_class(RenderFarmPreferences)
