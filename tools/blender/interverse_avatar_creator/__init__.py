"""Interverse Avatar Creator — Blender 5.3+ Extension for Avatar Studio."""

from __future__ import annotations

import importlib

bl_info = {
    "name": "Interverse Avatar Creator",
    "author": "Interverse",
    "version": (1, 0, 0),
    "blender": (5, 0, 0),
    "location": "View3D > Sidebar > Interverse",
    "description": "Author, validate, and export Avatar Studio wearables, armour, cloth, hair, accessories, and custom bodies.",
    "category": "Import-Export",
}

_MODULE_NAMES = (
    "constants",
    "glb_utils",
    "addon_prefs",
    "properties",
    "scene_setup",
    "validator",
    "exporter",
    "tools_armour",
    "tools_clothing",
    "tools_accessories",
    "tools_hair",
    "tools_dye_pbr",
    "tools_body",
    "ui_panel",
)

_LOADED_MODULES = []


def _load_or_reload_modules():
    global _LOADED_MODULES
    if _LOADED_MODULES:
        reloaded = []
        for mod in _LOADED_MODULES:
            reloaded.append(importlib.reload(mod))
        _LOADED_MODULES = reloaded
    else:
        _LOADED_MODULES = [importlib.import_module(f".{name}", package=__name__) for name in _MODULE_NAMES]
    return _LOADED_MODULES


def register() -> None:
    modules = _load_or_reload_modules()
    for mod in modules:
        if hasattr(mod, "register"):
            mod.register()


def unregister() -> None:
    for mod in reversed(_LOADED_MODULES):
        if hasattr(mod, "unregister"):
            mod.unregister()
