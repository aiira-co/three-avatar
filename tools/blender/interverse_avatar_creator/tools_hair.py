"""Phase 2: Hair Studio — Scalp-Cap Alignment, `fit.hatCrown` Morph Generator, Root-to-Tip Gradient Baker, and 8-Sector Spring-Chain Visualizer."""

from __future__ import annotations

import math
from typing import Any

import bmesh
import bpy
from bpy.types import Operator
from mathutils import Vector

from .constants import DEFAULT_STUDIO_BODY_PROFILES


def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if v < lo else (hi if v > hi else v)


def _skull_center_blender(slug: str) -> tuple[Vector, Vector]:
    prof = DEFAULT_STUDIO_BODY_PROFILES.get(slug, DEFAULT_STUDIO_BODY_PROFILES["female"])
    sk = prof["skull"]
    sc = prof["scalp"]["center"]
    # Convert glTF Y-up (x, y, z) -> Blender Z-up (x, -z, y)
    center = Vector((float(sc[0]), -float(sc[2]), float(sk["centerY"])))
    radius = Vector((float(sk["width"]) * 0.5, float(sk["depth"]) * 0.5, float(sk["height"]) * 0.5))
    return center, radius


def align_hair_to_scalp(
    hair_obj: bpy.types.Object,
    target_slug: str = "female",
) -> dict[str, Any]:
    """Align a rigid hair mesh cleanly to the canonical Studio male/female skull crown & `scalp` socket."""
    if hair_obj is None or hair_obj.type != "MESH":
        raise ValueError("Select a hair MESH object.")

    skull_center, skull_radius = _skull_center_blender(target_slug)
    me = hair_obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    if not bm.verts:
        bm.free()
        raise ValueError("Hair mesh has 0 vertices.")

    xs = [v.co.x for v in bm.verts]
    ys = [v.co.y for v in bm.verts]
    zs = [v.co.z for v in bm.verts]
    zmax = max(zs)
    # Use upper crown (top 35% of hair height) to find scalp cap width & center
    crown_verts = [v.co for v in bm.verts if v.co.z >= zmax - (zmax - min(zs)) * 0.35]
    if not crown_verts:
        crown_verts = [v.co for v in bm.verts]

    c_cx = sum(p.x for p in crown_verts) / len(crown_verts)
    c_cy = sum(p.y for p in crown_verts) / len(crown_verts)
    c_half_x = max((max(p.x for p in crown_verts) - min(p.x for p in crown_verts)) * 0.5, 1e-4)

    target_half_x = skull_radius.x * 1.09  # slight hair volume outside bare skull
    scale = _clamp(target_half_x / c_half_x, 0.4, 2.5)

    # Crown top sits ~12mm above skull top
    target_top_z = skull_center.z + skull_radius.z + 0.012
    for v in bm.verts:
        v.co.x = (v.co.x - c_cx) * scale + skull_center.x
        v.co.y = (v.co.y - c_cy) * scale + skull_center.y
        v.co.z = (v.co.z - zmax) * scale + target_top_z

    bm.to_mesh(me)
    bm.free()
    me.update()

    hair_obj.location = (0.0, 0.0, 0.0)
    hair_obj.rotation_euler = (0.0, 0.0, 0.0)
    hair_obj.scale = (1.0, 1.0, 1.0)
    hair_obj["interverseBinding"] = "socket"
    hair_obj["interverseSocketId"] = "scalp"

    return {
        "targetSlug": target_slug,
        "scale": round(scale, 4),
        "targetTopZ": round(target_top_z, 4),
    }


def generate_hat_crown_morph(
    hair_obj: bpy.types.Object,
    compression_mm: float = 14.0,
    target_slug: str = "female",
) -> dict[str, Any]:
    """Create or update the `fit.hatCrown` shape key compressing upper crown volume for hat compatibility."""
    if hair_obj is None or hair_obj.type != "MESH":
        raise ValueError("Select a hair MESH object.")

    me = hair_obj.data
    if me.shape_keys is None:
        hair_obj.shape_key_add(name="Basis", from_mix=False)
    kb = me.shape_keys.key_blocks.get("fit.hatCrown")
    if kb is None:
        kb = hair_obj.shape_key_add(name="fit.hatCrown", from_mix=False)
    basis = me.shape_keys.key_blocks[0]

    skull_center, skull_radius = _skull_center_blender(target_slug)
    zs = [basis.data[i].co.z for i in range(len(me.vertices))]
    z_min, z_max = min(zs), max(zs)
    # If hair sits near local origin instead of world skull height, center dynamically
    if z_max < 0.5:
        cx = sum(basis.data[i].co.x for i in range(len(me.vertices))) / max(len(me.vertices), 1)
        cy = sum(basis.data[i].co.y for i in range(len(me.vertices))) / max(len(me.vertices), 1)
        crown_center = Vector((cx, cy, z_min + (z_max - z_min) * 0.58))
        cutoff_z = z_min + (z_max - z_min) * 0.48
        band_z = max((z_max - z_min) * 0.45, 0.04)
    else:
        crown_center = skull_center
        cutoff_z = skull_center.z + 0.015
        band_z = max(skull_radius.z * 0.95, 0.05)

    comp_m = float(compression_mm) * 0.001
    affected = 0
    for i in range(len(me.vertices)):
        co = basis.data[i].co.copy()
        if co.z > cutoff_z:
            t = _clamp((co.z - cutoff_z) / band_z)
            t = t * t * (3.0 - 2.0 * t)
            delta = co - crown_center
            dist = delta.length
            if dist > 1e-5:
                inward = min(comp_m * t, dist * 0.35)
                co -= (delta / dist) * inward
                affected += 1
        kb.data[i].co = co

    kb.value = 0.0
    return {"shapeKey": "fit.hatCrown", "affectedVerts": affected, "compression_mm": compression_mm}


def bake_hair_gradient_and_sectors(
    hair_obj: bpy.types.Object,
    target_slug: str = "female",
) -> dict[str, Any]:
    """Bake root-to-tip `HAIR_GRADIENT` + 8-sector spring-chain preview attribute (`_HAIR_SECTORS`) matching `procedural-hair-physics.ts`."""
    if hair_obj is None or hair_obj.type != "MESH":
        raise ValueError("Select a hair MESH object.")

    me = hair_obj.data
    n_verts = len(me.vertices)
    if n_verts == 0:
        raise ValueError("Hair mesh has 0 vertices.")

    skull_center, skull_radius = _skull_center_blender(target_slug)
    zs = [v.co.z for v in me.vertices]
    z_min, z_max = min(zs), max(zs)
    z_span = max(z_max - z_min, 1e-4)

    if z_max < 0.5:
        cx = sum(v.co.x for v in me.vertices) / n_verts
        cy = sum(v.co.y for v in me.vertices) / n_verts
        crown = Vector((cx, cy, z_max - z_span * 0.25))
    else:
        crown = skull_center

    # Root-to-tip gradient: 0.0 at crown root -> 1.0 at hanging hair tips
    for name in ("HAIR_GRADIENT", "_HAIR_SECTORS"):
        old = me.color_attributes.get(name)
        if old is not None:
            me.color_attributes.remove(old)

    grad_attr = me.color_attributes.new(name="HAIR_GRADIENT", type="FLOAT_COLOR", domain="POINT")
    sector_attr = me.color_attributes.new(name="_HAIR_SECTORS", type="FLOAT_COLOR", domain="POINT")

    # 8 distinct sector colors for visual inspection (matching 8 azimuthal spring chains)
    sector_palette = (
        (0.95, 0.28, 0.28),
        (0.95, 0.62, 0.20),
        (0.92, 0.88, 0.22),
        (0.32, 0.85, 0.36),
        (0.20, 0.82, 0.85),
        (0.26, 0.50, 0.95),
        (0.62, 0.34, 0.94),
        (0.94, 0.32, 0.72),
    )

    sector_counts = [0] * 8
    pinned_count = 0
    for i, v in enumerate(me.vertices):
        # Vertical drop + radial distance from crown center defines root->tip parameter
        drop = _clamp((z_max - v.co.z) / z_span)
        rad = _clamp(((v.co - crown).length - skull_radius.x * 0.65) / max(z_span * 0.75, 0.08))
        tip_t = _clamp(0.70 * drop + 0.30 * rad)
        pin_w = _clamp(1.0 - tip_t * 2.4)  # top ~40% pinned to scalp cap

        grad_attr.data[i].color = (tip_t, pin_w, 1.0 - tip_t, 1.0)

        # Azimuth angle around vertical axis into 8 equal sectors (0..7)
        ang = math.atan2(v.co.y - crown.y, v.co.x - crown.x)  # [-pi, pi]
        sec_idx = int(((ang + math.pi) / (2.0 * math.pi)) * 8.0) % 8
        sector_counts[sec_idx] += 1
        if pin_w >= 0.5:
            pinned_count += 1
            sector_attr.data[i].color = (0.95, 0.95, 0.95, 1.0)  # white = root pinned
        else:
            r, g, b = sector_palette[sec_idx]
            sector_attr.data[i].color = (r, g, b, 1.0)

    me.color_attributes.active_color = sector_attr
    return {
        "verts": n_verts,
        "pinnedVerts": pinned_count,
        "sectorCounts": sector_counts,
    }


class INTERVERSE_OT_hair_align_scalp(Operator):
    bl_idname = "interverse.hair_align_scalp"
    bl_label = "Align to Scalp Cap"
    bl_description = "Align rigid hair mesh to canonical Studio male/female skull crown & scalp socket"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        props = context.scene.interverse_avatar
        slug = "male" if (props.target_family_male and not props.target_family_female) else "female"
        try:
            res = align_hair_to_scalp(obj, target_slug=slug)
            props.asset_slot = "hair"
            props.asset_binding = "socket"
            self.report({"INFO"}, f"Aligned hair to '{res['targetSlug']}' scalp (scale={res['scale']}).")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_hair_hat_crown_morph(Operator):
    bl_idname = "interverse.hair_hat_crown_morph"
    bl_label = "Generate fit.hatCrown Morph"
    bl_description = "Author fit.hatCrown shape key compressing upper crown hair cleanly underneath hats"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        props = context.scene.interverse_avatar
        slug = "male" if (props.target_family_male and not props.target_family_female) else "female"
        try:
            res = generate_hat_crown_morph(obj, compression_mm=props.hair_crown_compression_mm, target_slug=slug)
            self.report({"INFO"}, f"Generated '{res['shapeKey']}' ({res['affectedVerts']} crown verts).")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_hair_bake_gradient_sectors(Operator):
    bl_idname = "interverse.hair_bake_gradient_sectors"
    bl_label = "Bake Gradient & 8-Sector Preview"
    bl_description = "Bake root-to-tip HAIR_GRADIENT and 8-sector spring-chain preview attribute"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        props = context.scene.interverse_avatar
        slug = "male" if (props.target_family_male and not props.target_family_female) else "female"
        try:
            res = bake_hair_gradient_and_sectors(obj, target_slug=slug)
            self.report({"INFO"}, f"Baked HAIR_GRADIENT & 8 spring sectors ({res['pinnedVerts']} scalp-pinned verts).")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


CLASSES = (
    INTERVERSE_OT_hair_align_scalp,
    INTERVERSE_OT_hair_hat_crown_morph,
    INTERVERSE_OT_hair_bake_gradient_sectors,
)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
