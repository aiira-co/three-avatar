"""Addon preferences and workspace path resolution (Engine Repo mode vs Standalone Creator mode)."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy.types import AddonPreferences

from .constants import ADDON_PACKAGE_ID


def detect_default_engine_root() -> str:
    """Auto-detect the interverse-engine repository root if present nearby."""
    env_root = os.environ.get("INTERVERSE_ENGINE_ROOT", "").strip()
    if env_root and (Path(env_root) / "public/assets/avatar-prototype").is_dir():
        return str(Path(env_root).resolve())

    here = Path(__file__).resolve()
    # Walk ancestors looking for `interverse-engine/public/assets/avatar-prototype`
    for parent in here.parents:
        cand = parent / "interverse-engine"
        if (cand / "public/assets/avatar-prototype").is_dir():
            return str(cand.resolve())
        if (parent / "public/assets/avatar-prototype").is_dir():
            return str(parent.resolve())

    # Common local checkout fallback
    fallback = Path.home() / "Interverse" / "interverse-engine"
    if (fallback / "public/assets/avatar-prototype").is_dir():
        return str(fallback.resolve())
    return ""


def detect_pnpm_executable() -> str:
    """Locate pnpm executable on PATH or common macOS/Linux/Windows locations."""
    found = shutil.which("pnpm")
    if found:
        return found
    for cand in (
        "/opt/homebrew/bin/pnpm",
        "/usr/local/bin/pnpm",
        str(Path.home() / ".local/share/pnpm/pnpm"),
        str(Path.home() / ".volta/bin/pnpm"),
    ):
        if Path(cand).is_file():
            return cand
    return "pnpm"


class INTERVERSE_AddonPreferences(AddonPreferences):
    bl_idname = __package__ or ADDON_PACKAGE_ID

    workspace_mode: EnumProperty(
        name="Workspace Mode",
        description="Engine Repo mode connects directly to interverse-engine assets and pnpm avatar:onboard; Standalone mode exports self-contained GLBs anywhere",
        items=[
            ("ENGINE_REPO", "Engine Repo", "Auto-connect to interverse-engine catalog, packs, and onboarding CLI"),
            ("STANDALONE", "Standalone Creator", "Export self-describing GLB bundles to any custom directory"),
        ],
        default="ENGINE_REPO",
    )

    engine_repo_root: StringProperty(
        name="Interverse Engine Repo",
        description="Path to interverse-engine repository root containing public/assets/avatar-prototype",
        subtype="DIR_PATH",
        default=detect_default_engine_root(),
    )

    standalone_export_dir: StringProperty(
        name="Standalone Export Folder",
        description="Default output folder when working in Standalone Creator mode",
        subtype="DIR_PATH",
        default="",
    )

    default_pack_id: StringProperty(
        name="Default Pack ID",
        description="Target pack folder under public/assets/avatar-prototype/packs/<pack-id>/",
        default="creator-pack",
    )

    pnpm_executable: StringProperty(
        name="pnpm Executable",
        description="Path to pnpm CLI used for 1-click Export & Register (avatar:onboard)",
        subtype="FILE_PATH",
        default=detect_pnpm_executable(),
    )

    auto_embed_thumbnail: BoolProperty(
        name="Embed Thumbnail Data URI in GLB",
        description="Render 256x256 transparent WebP thumbnail and embed thumbnailDataUri in extras.interverseAsset",
        default=True,
    )

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "workspace_mode", expand=True)
        if self.workspace_mode == "ENGINE_REPO":
            box = layout.box()
            box.label(text="Interverse Engine Repository", icon="FILE_FOLDER")
            box.prop(self, "engine_repo_root")
            box.prop(self, "default_pack_id")
            box.prop(self, "pnpm_executable")
            root = resolve_engine_root(context)
            if root is not None:
                box.label(text=f"Connected: {root}", icon="CHECKMARK")
            else:
                box.label(text="Engine repo not found — set path or switch to Standalone mode.", icon="ERROR")
        else:
            box = layout.box()
            box.label(text="Standalone Creator Mode", icon="EXPORT")
            box.prop(self, "standalone_export_dir")
        layout.prop(self, "auto_embed_thumbnail")


def get_prefs(context=None) -> INTERVERSE_AddonPreferences | None:
    """Safely retrieve addon preferences in both GUI and headless runs."""
    ctx = context or bpy.context
    if ctx is None or not hasattr(ctx, "preferences"):
        return None
    addons = ctx.preferences.addons
    for key in (__package__, ADDON_PACKAGE_ID, f"bl_ext.user_default.{ADDON_PACKAGE_ID}"):
        if key and key in addons:
            return addons[key].preferences
    for key, addon in addons.items():
        if key.endswith(ADDON_PACKAGE_ID):
            return addon.preferences
    return None


def resolve_engine_root(context=None) -> Path | None:
    """Return resolved interverse-engine root Path if in ENGINE_REPO mode and valid; None in STANDALONE mode."""
    prefs = get_prefs(context)
    if prefs is not None:
        if prefs.workspace_mode == "STANDALONE":
            return None
        if prefs.engine_repo_root:
            p = Path(bpy.path.abspath(prefs.engine_repo_root)).expanduser().resolve()
            if (p / "public/assets/avatar-prototype").is_dir():
                return p
    detected = detect_default_engine_root()
    if detected:
        p = Path(detected).resolve()
        if (p / "public/assets/avatar-prototype").is_dir():
            return p
    return None


def resolve_avatar_assets_dir(context=None) -> Path | None:
    root = resolve_engine_root(context)
    if root is None:
        return None
    assets = root / "public/assets/avatar-prototype"
    return assets if assets.is_dir() else None


def resolve_catalog_path(context=None) -> Path | None:
    assets = resolve_avatar_assets_dir(context)
    if assets is None:
        return None
    cat = assets / "rigged/catalog.json"
    return cat if cat.is_file() else None


def resolve_packs_dir(context=None) -> Path | None:
    assets = resolve_avatar_assets_dir(context)
    if assets is None:
        return None
    return assets / "packs"


def resolve_body_blend_path(slug: str, blendshapes: bool = False, context=None) -> Path | None:
    root = resolve_engine_root(context)
    if root is None:
        return None
    suffix = "blendshapes" if blendshapes else "avatar"
    cand = root / f"art/avatar-prototype/studio-{slug}-{suffix}.blend"
    return cand if cand.is_file() else None


def resolve_body_glb_path(slug: str, context=None) -> Path | None:
    assets = resolve_avatar_assets_dir(context)
    if assets is None:
        return None
    direct = assets / f"rigged/studio-{slug}-body-v1.glb"
    if direct.is_file():
        return direct
    # Search catalog.json & packs/
    cat = resolve_catalog_path(context)
    if cat is not None:
        import json

        try:
            data = json.loads(cat.read_text(encoding="utf-8"))
            for body in data.get("bodies", []):
                if body.get("slug") == slug and body.get("file"):
                    cand = assets / body["file"]
                    if cand.is_file():
                        return cand
        except Exception:
            pass
    return None


def register() -> None:
    INTERVERSE_AddonPreferences.bl_idname = __package__ or ADDON_PACKAGE_ID
    bpy.utils.register_class(INTERVERSE_AddonPreferences)


def unregister() -> None:
    bpy.utils.unregister_class(INTERVERSE_AddonPreferences)
