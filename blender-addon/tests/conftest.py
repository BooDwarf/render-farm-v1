"""Injects a fake ``bpy`` so the add-on package imports under plain CPython.

Only client.py and preflight.py are exercised by the tests; they never touch
bpy themselves, but importing the package would otherwise fail.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

ADDON_ROOT = Path(__file__).resolve().parents[1]
if str(ADDON_ROOT) not in sys.path:
    sys.path.insert(0, str(ADDON_ROOT))


def _make_fake_bpy() -> types.ModuleType:
    bpy = types.ModuleType("bpy")

    class _Stub:
        def __init__(self, *args: object, **kwargs: object) -> None:
            del args, kwargs

        def __call__(self, *args: object, **kwargs: object) -> None:
            del args, kwargs
            return None

    def _prop(*args: object, **kwargs: object) -> object:
        del args, kwargs
        return None

    props = types.ModuleType("bpy.props")
    for name in (
        "StringProperty",
        "BoolProperty",
        "EnumProperty",
        "FloatProperty",
        "IntProperty",
        "PointerProperty",
    ):
        setattr(props, name, _prop)

    bpy_types = types.ModuleType("bpy.types")
    for name in (
        "AddonPreferences",
        "Operator",
        "Panel",
        "PropertyGroup",
        "Scene",
        "Context",
        "Event",
    ):
        setattr(bpy_types, name, type(name, (_Stub,), {}))

    utils = types.ModuleType("bpy.utils")
    utils.register_class = _prop
    utils.unregister_class = _prop

    bpy.props = props
    bpy.types = bpy_types
    bpy.utils = utils
    bpy.data = _Stub()
    bpy.ops = _Stub()
    bpy.context = _Stub()
    bpy.app = types.SimpleNamespace(version=(5, 3, 0))
    bpy.path = _Stub()
    return bpy


if "bpy" not in sys.modules:
    fake = _make_fake_bpy()
    sys.modules["bpy"] = fake
    sys.modules["bpy.props"] = fake.props
    sys.modules["bpy.types"] = fake.types
    sys.modules["bpy.utils"] = fake.utils
