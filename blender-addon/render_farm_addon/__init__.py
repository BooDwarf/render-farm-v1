"""RenderFarm Submit — send the current .blend to the RenderFarm Cycles service.

This package is a Blender *Extension* (Blender 4.2+ / 5.x): metadata lives in
``blender_manifest.toml`` and is intentionally NOT duplicated in a ``bl_info``
dict, which the extension system ignores. Install with
``Edit > Preferences > Get Extensions > Install from Disk...``.

For reference, the legacy equivalent of the manifest would be:

    bl_info = {
        "name": "RenderFarm Submit",
        "blender": (4, 2, 0),
        "version": (1, 0, 0),
        "category": "Render",
    }

Module layout:
    client.py     stdlib-only HTTP client (never imports bpy)
    preflight.py  pure scene validation rules (never imports bpy)
    bpy_adapter.py  the only bridge that reads bpy data into plain dataclasses
"""

from . import operators, panel, preferences, properties

_MODULES = (preferences, properties, operators, panel)


def register() -> None:
    for module in _MODULES:
        module.register()


def unregister() -> None:
    for module in reversed(_MODULES):
        module.unregister()
