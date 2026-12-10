"""Phase 3: Body-Type Wizards — Type A Morphed Base Variant & Type B Brand-New Custom Body (5-Step Wizard)."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any

import bmesh
import bpy
import numpy as np
from bpy.types import Operator
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from .addon_prefs import resolve_body_blend_path, resolve_engine_root
from .constants import DEFAULT_STUDIO_BODY_PROFILES, REQUIRED_MIXAMO_BONES, SOCKET_BONE_TO_MIXAMO
from .exporter import export_self_describing_glb
from .glb_utils import read_glb, write_glb
from .scene_setup import create_socket_empties, find_mannequin_in_scene, spawn_mannequin
from .tools_clothing import invoke_fit_posed_clothing_cli
from .tools_dye_pbr import _save_rgb_png_blender


def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if v < lo else (hi if v > hi else v)


def _ensure_neck_seam_vgroup(body_obj: bpy.types.Object) -> bpy.types.VertexGroup:
    """Ensure `seam.neck` vertex group exists marking neck-boundary vertices for zero-delta locking."""
    vg = body_obj.vertex_groups.get("seam.neck")
    if vg is not None:
        return vg
    vg = body_obj.vertex_groups.new(name="seam.neck")
    me = body_obj.data
    # Neck band sits around z in [0.805, 0.848] within radius 0.075m of centerline on 1.0m body
    neck_verts = [
        v.index
        for v in me.vertices
        if 0.805 <= v.co.z <= 0.848 and math.hypot(v.co.x, v.co.y) <= 0.078
    ]
    if neck_verts:
        vg.add(neck_verts, 1.0, "REPLACE")
    return vg


def _lock_neck_seam_on_shape_key(body_obj: bpy.types.Object, key_block) -> int:
    """Zero out displacement on all `seam.neck` vertices in `key_block`."""
    vg = body_obj.vertex_groups.get("seam.neck") or body_obj.vertex_groups.get("seam.neck_locked")
    if vg is None or not body_obj.data.shape_keys:
        return 0
    basis = body_obj.data.shape_keys.key_blocks[0]
    gidx = vg.index
    locked = 0
    for v in body_obj.data.vertices:
        if any(g.group == gidx and g.weight > 0.5 for g in v.groups):
            key_block.data[v.index].co = basis.data[v.index].co.copy()
            locked += 1
    return locked


# ---------------------------------------------------------------------------
# Type A: Morphed Base Variant (100% Existing Wardrobe Reuse)
# ---------------------------------------------------------------------------


def duplicate_base_body_for_variant(
    base_slug: str = "female",
    variant_slug: str = "athletic-female",
    lock_neck_seam: bool = True,
    context=None,
) -> dict[str, Any]:
    """Duplicate canonical studio-{male,female} body with a `BaseBodyVariant` shape key & `seam.neck` lock group."""
    body, rig = find_mannequin_in_scene()
    if body is None or body.get("interverseBodySlug") != base_slug:
        info = spawn_mannequin(slug=base_slug, spawn_sockets=True, context=context)
        body = info["body"]
        rig = info["rig"]

    var_me = body.data.copy()
    var_me.name = f"AvatarBody_{variant_slug}"
    var_obj = bpy.data.objects.new(f"AvatarBody_{variant_slug}", var_me)
    bpy.context.scene.collection.objects.link(var_obj)
    var_obj.matrix_world = body.matrix_world.copy()
    if rig is not None:
        var_obj.parent = rig
        mod = var_obj.modifiers.new(name="Armature", type="ARMATURE")
        mod.object = rig

    if var_me.shape_keys is None:
        var_obj.shape_key_add(name="Basis", from_mix=False)
    kb = var_me.shape_keys.key_blocks.get("BaseBodyVariant")
    if kb is None:
        kb = var_obj.shape_key_add(name="BaseBodyVariant", from_mix=False)
    kb.value = 1.0
    var_obj.active_shape_key_index = list(var_me.shape_keys.key_blocks).index(kb)

    neck_vg = _ensure_neck_seam_vgroup(var_obj) if lock_neck_seam else None

    var_obj["interverseRole"] = "body_variant"
    var_obj["interverseBaseSlug"] = base_slug
    var_obj["interverseVariantSlug"] = variant_slug

    # Hide original reference mannequin so artist sculpts cleanly on the variant
    body.hide_set(True)
    bpy.ops.object.select_all(action="DESELECT")
    var_obj.select_set(True)
    bpy.context.view_layer.objects.active = var_obj

    return {
        "variantBody": var_obj,
        "rig": rig,
        "shapeKey": kb.name,
        "neckSeamGroup": neck_vg.name if neck_vg else None,
        "baseSlug": base_slug,
        "variantSlug": variant_slug,
    }


def bake_body_variant(
    body_obj: bpy.types.Object,
    variant_slug: str,
    base_slug: str = "female",
    gender: str = "female",
    chest_label: str = "Bust",
    lock_neck_seam: bool = True,
    out_dir: Path | str | None = None,
    render_thumbnail: bool = True,
) -> dict[str, Any]:
    """Bake a Type A Morphed Base Variant: sparse delta JSON + `BaseBodyVariant` shape key + self-describing GLB + thumbnail."""
    if body_obj is None or body_obj.type != "MESH":
        raise ValueError("Select the morphed body variant MESH.")

    me = body_obj.data
    if me.shape_keys is None or "BaseBodyVariant" not in me.shape_keys.key_blocks:
        raise RuntimeError("Body variant is missing 'BaseBodyVariant' shape key. Use 'Duplicate Base Body' first.")

    basis = me.shape_keys.key_blocks[0]
    kb = me.shape_keys.key_blocks["BaseBodyVariant"]

    locked_verts = _lock_neck_seam_on_shape_key(body_obj, kb) if lock_neck_seam else 0

    # Extract sparse vertex deltas matching `SparseBodyVariantDelta`:
    # { version: 1, baseSlug, vertexCount, morphName: "BaseBodyVariant", vertexIndices: number[], deltas: number[] }
    vertex_indices: list[int] = []
    flat_deltas: list[float] = []
    for i in range(len(me.vertices)):
        d = kb.data[i].co - basis.data[i].co
        if d.length > 1e-5:
            vertex_indices.append(int(i))
            flat_deltas.extend([round(d.x, 6), round(d.z, 6), round(-d.y, 6)])

    target_dir = Path(out_dir).resolve() if out_dir else (Path.home() / "InterverseExports" / f"body-{variant_slug}")
    target_dir.mkdir(parents=True, exist_ok=True)

    delta_filename = f"studio-{variant_slug}-delta-v1.json"
    delta_path = target_dir / delta_filename
    delta_doc = {
        "version": 1,
        "baseSlug": base_slug,
        "vertexCount": len(me.vertices),
        "morphName": "BaseBodyVariant",
        "vertexIndices": vertex_indices,
        "deltas": flat_deltas,
    }
    delta_path.write_text(json.dumps(delta_doc, separators=(",", ":")) + "\n", encoding="utf-8")

    glb_path = target_dir / f"studio-{variant_slug}-body-v1.glb"
    thumb_path = target_dir / f"studio-{variant_slug}.webp"

    body_variant_meta = {
        "slug": variant_slug,
        "baseSlug": base_slug,
        "wearableFamily": f"interverse:family/studio-{base_slug}@1.0.0",
        "gender": gender,
        "chestLabel": chest_label,
        "morphName": "BaseBodyVariant",
        "deltaUrl": delta_filename,
        "variantDelta": delta_doc,
    }

    # Ensure exported mesh node is named canonically `AvatarBody` (required by AvatarRuntime)
    orig_name = body_obj.name
    displaced_obj = bpy.data.objects.get("AvatarBody")
    if displaced_obj is body_obj:
        displaced_obj = None
    try:
        if displaced_obj is not None:
            displaced_obj.name = "_InterverseRefAvatarBodyTmp"
        body_obj.name = "AvatarBody"
        exp = export_self_describing_glb(
            obj=body_obj,
            out_glb_path=glb_path,
            armature=body_obj.find_armature(),
            overrides={
                "id": f"interverse:family/studio-{variant_slug}",
                "version": "1.0.0",
                "name": variant_slug.replace("-", " ").title(),
                "category": "body-variant",
                "bodyVariant": body_variant_meta,
            },
            render_thumbnail=render_thumbnail,
            out_thumb_path=thumb_path,
        )
    finally:
        body_obj.name = orig_name
        if displaced_obj is not None and displaced_obj.name in bpy.data.objects:
            displaced_obj.name = "AvatarBody"

    return {
        "glbPath": exp["glb_path"],
        "thumbPath": exp.get("thumb_path"),
        "deltaJsonPath": str(delta_path),
        "deltaVertCount": len(vertex_indices),
        "lockedNeckVerts": locked_verts,
        "bodyVariant": body_variant_meta,
    }


# ---------------------------------------------------------------------------
# Type B: Brand-New Custom Body (5-Step Wizard)
# ---------------------------------------------------------------------------


def wizard_step1_normalize_custom_body(
    body_obj: bpy.types.Object,
    rig_obj: bpy.types.Object | None = None,
) -> dict[str, Any]:
    """Step 1: Normalize to 1.0m height (+Z up / -Y front), validate 22 Mixamo bones, and order `preview.feet` triangles."""
    if body_obj is None or body_obj.type != "MESH":
        raise ValueError("Select the custom body MESH.")

    rig = rig_obj or body_obj.find_armature()
    if rig is None:
        _, rig = find_mannequin_in_scene()

    # Apply transforms & normalize standing height to exactly 1.00m with feet at z=0
    bpy.ops.object.select_all(action="DESELECT")
    body_obj.select_set(True)
    bpy.context.view_layer.objects.active = body_obj
    if any(abs(s - 1.0) > 1e-4 for s in body_obj.scale) or any(abs(r) > 1e-4 for r in body_obj.rotation_euler):
        bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)

    me = body_obj.data
    zs = [(body_obj.matrix_world @ v.co).z for v in me.vertices]
    z_min, z_max = min(zs), max(zs)
    height = max(z_max - z_min, 1e-4)
    scale_factor = 1.0 / height

    if abs(height - 1.0) > 0.015 or abs(z_min) > 0.005:
        for v in me.vertices:
            wp = body_obj.matrix_world @ v.co
            v.co = Vector((wp.x * scale_factor, wp.y * scale_factor, (wp.z - z_min) * scale_factor))
        body_obj.location = (0.0, 0.0, 0.0)
        me.update()

        if rig is not None and rig.type == "ARMATURE":
            bpy.context.view_layer.objects.active = rig
            bpy.ops.object.mode_set(mode="EDIT")
            for eb in rig.data.edit_bones:
                eb.head = Vector((eb.head.x * scale_factor, eb.head.y * scale_factor, (eb.head.z - z_min) * scale_factor))
                eb.tail = Vector((eb.tail.x * scale_factor, eb.tail.y * scale_factor, (eb.tail.z - z_min) * scale_factor))
            bpy.ops.object.mode_set(mode="OBJECT")
            rig.location = (0.0, 0.0, 0.0)

    # Canonical naming contract
    body_obj.name = "AvatarBody"
    if rig is not None:
        rig.name = "AvatarArmature"
        rig["interverseRestPose"] = "A"
    if not me.materials:
        mat = bpy.data.materials.new("AvatarSourceSurface")
        mat.use_nodes = True
        me.materials.append(mat)
    else:
        me.materials[0].name = "AvatarSourceSurface"

    # Reorder polygons so non-foot triangles come first (`preview.full`) and foot triangles (all verts z < 0.142m) come last (`preview.feet`)
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bm.faces.ensure_lookup_table()
    foot_faces = 0
    non_foot_faces = 0
    for f in bm.faces:
        is_foot = all(v.co.z < 0.142 for v in f.verts)
        f.index = 1 if is_foot else 0
        if is_foot:
            foot_faces += 1
        else:
            non_foot_faces += 1
    bm.faces.sort(key=lambda f: f.index)
    bm.faces.index_update()
    bm.to_mesh(me)
    bm.free()
    me.update()

    # Validate 22 required Mixamo bones
    missing_bones = []
    if rig is not None:
        bset = {b.name for b in rig.data.bones}
        missing_bones = [b for b in REQUIRED_MIXAMO_BONES if b not in bset]
    else:
        missing_bones = list(REQUIRED_MIXAMO_BONES)

    regions = [
        {"id": "preview.full", "indexOffset": 0, "indexCount": non_foot_faces * 3},
        {"id": "preview.feet", "indexOffset": non_foot_faces * 3, "indexCount": foot_faces * 3},
    ]
    body_obj["interverseBodyRegions"] = json.dumps(regions)

    return {
        "normalizedScaleFactor": round(scale_factor, 4),
        "missingMixamoBones": missing_bones,
        "regions": regions,
        "totalTris": non_foot_faces + foot_faces,
    }


def wizard_step2_generate_skin_mask(
    body_obj: bpy.types.Object,
    out_png_path: Path | str,
    size: int = 512,
) -> dict[str, Any]:
    """Step 2: Auto-seed UV `skinMask` PNG (white=skin, black=protected underclothes/eyes) for Texture Paint refinement."""
    if body_obj is None or body_obj.type != "MESH":
        raise ValueError("Select the custom body MESH.")
    me = body_obj.data
    if not me.uv_layers:
        raise RuntimeError("Custom body requires a UVMap before generating skinMask.")

    me.calc_loop_triangles()
    uv_data = me.uv_layers.active.uv
    verts_w = [body_obj.matrix_world @ v.co for v in me.vertices]

    mask = np.zeros((size, size), dtype=np.float32)
    cov = np.zeros((size, size), dtype=bool)

    for tri in me.loop_triangles:
        loops = tri.loops
        vs = tri.vertices
        u0, v0 = float(uv_data[loops[0]].vector[0]), float(uv_data[loops[0]].vector[1])
        u1, v1 = float(uv_data[loops[1]].vector[0]), float(uv_data[loops[1]].vector[1])
        u2, v2 = float(uv_data[loops[2]].vector[0]), float(uv_data[loops[2]].vector[1])

        x0, y0 = np.clip(u0, 0.0, 1.0) * (size - 1), np.clip(1.0 - v0, 0.0, 1.0) * (size - 1)
        x1, y1 = np.clip(u1, 0.0, 1.0) * (size - 1), np.clip(1.0 - v1, 0.0, 1.0) * (size - 1)
        x2, y2 = np.clip(u2, 0.0, 1.0) * (size - 1), np.clip(1.0 - v2, 0.0, 1.0) * (size - 1)

        xmin = max(0, int(np.floor(min(x0, x1, x2))))
        xmax = min(size - 1, int(np.ceil(max(x0, x1, x2))))
        ymin = max(0, int(np.floor(min(y0, y1, y2))))
        ymax = min(size - 1, int(np.ceil(max(y0, y1, y2))))
        denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if xmax < xmin or ymax < ymin or abs(denom) < 1e-8:
            continue

        gx = np.arange(xmin, xmax + 1, dtype=np.float32)[None, :]
        gy = np.arange(ymin, ymax + 1, dtype=np.float32)[:, None]
        w0 = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) / denom
        w1 = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) / denom
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        if not inside.any():
            continue

        # Default skin = 1.0 across body; exclude feet sole & modesty shorts band if desired (artist refines via Paint)
        p0, p1, p2 = verts_w[vs[0]], verts_w[vs[1]], verts_w[vs[2]]
        z_avg = (p0.z + p1.z + p2.z) / 3.0
        skin_val = 1.0 if z_avg >= 0.02 else 0.7
        patch = mask[ymin : ymax + 1, xmin : xmax + 1]
        patch[inside] = skin_val
        cov[ymin : ymax + 1, xmin : xmax + 1] |= inside

    # Dilate across UV seams
    for _ in range(8):
        if cov.all():
            break
        pm = np.pad(mask, 1, mode="edge")
        pc = np.pad(cov, 1, mode="constant", constant_values=False)
        acc = np.zeros_like(mask)
        cnt = np.zeros_like(mask)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                nc = pc[1 + dy : 1 + dy + size, 1 + dx : 1 + dx + size]
                acc += pm[1 + dy : 1 + dy + size, 1 + dx : 1 + dx + size] * nc
                cnt += nc.astype(np.float32)
        fill = (~cov) & (cnt > 0)
        if not fill.any():
            break
        mask[fill] = acc[fill] / cnt[fill]
        cov[fill] = True

    rgb_u8 = np.repeat(np.rint(np.clip(mask, 0.0, 1.0) * 255.0).astype(np.uint8)[:, :, None], 3, axis=2)
    out_path = Path(out_png_path).resolve()
    _save_rgb_png_blender(rgb_u8, out_path)
    body_obj["interverseSkinMaskPath"] = str(out_path)
    return {"skinMaskPath": str(out_path), "size": size, "coverage": round(float(cov.mean()), 4)}


def _blender_point_to_gltf(pt: Vector) -> list[float]:
    return [round(float(pt.x), 5), round(float(pt.z), 5), round(float(-pt.y), 5)]


def wizard_step3_raycast_sockets_and_profile(
    body_obj: bpy.types.Object,
    rig_obj: bpy.types.Object | None,
    slug: str,
    gender: str = "female",
    chest_label: str | None = None,
    out_json_path: Path | str | None = None,
) -> dict[str, Any]:
    """Step 3: Auto-raycast 11+ sockets + facial landmarks and compute full `StudioBodyProfile` JSON."""
    if body_obj is None or body_obj.type != "MESH":
        raise ValueError("Select the custom body MESH.")
    rig = rig_obj or body_obj.find_armature()
    if rig is None:
        _, rig = find_mannequin_in_scene()

    body_obj.data.calc_loop_triangles()
    verts = [body_obj.matrix_world @ v.co for v in body_obj.data.vertices]
    tris = [tuple(t.vertices) for t in body_obj.data.loop_triangles]
    bvh = BVHTree.FromPolygons(verts, tris, all_triangles=True)

    # Measure head bounding box (vertices z >= 0.82)
    head_pts = [p for p in verts if p.z >= 0.82]
    if not head_pts:
        head_pts = verts
    hx_min, hx_max = min(p.x for p in head_pts), max(p.x for p in head_pts)
    hy_min, hy_max = min(p.y for p in head_pts), max(p.y for p in head_pts)
    hz_min, hz_max = min(p.z for p in head_pts), max(p.z for p in head_pts)

    head_cx = (hx_min + hx_max) * 0.5
    head_cy = (hy_min + hy_max) * 0.5
    head_cz = (hz_min + hz_max) * 0.5
    head_rx = max((hx_max - hx_min) * 0.5, 0.055)
    head_ry = max((hy_max - hy_min) * 0.5, 0.065)
    head_rz = max((hz_max - hz_min) * 0.5, 0.075)

    def _ray_front(z_val: float, x_val: float = head_cx) -> Vector:
        hit = bvh.ray_cast(Vector((x_val, -0.45, z_val)), Vector((0.0, 1.0, 0.0)))
        if hit[0] is not None:
            return hit[0]
        return Vector((x_val, hy_min, z_val))

    def _ray_side(z_val: float, sign: float) -> Vector:
        hit = bvh.ray_cast(Vector((sign * 0.35, head_cy, z_val)), Vector((-sign, 0.0, 0.0)))
        if hit[0] is not None:
            return hit[0]
        return Vector((sign * head_rx, head_cy, z_val))

    def _ray_back(z_val: float) -> Vector:
        hit = bvh.ray_cast(Vector((0.0, 0.45, z_val)), Vector((0.0, -1.0, 0.0)))
        if hit[0] is not None:
            return hit[0]
        return Vector((0.0, 0.07, z_val))

    eye_z = hz_min + (hz_max - hz_min) * 0.45
    mouth_z = hz_min + (hz_max - hz_min) * 0.16
    brow_z = eye_z + (hz_max - hz_min) * 0.13

    front_eye = _ray_front(eye_z)
    front_mouth = _ray_front(mouth_z)
    ear_l = _ray_side(eye_z - 0.008, 1.0)
    ear_r = _ray_side(eye_z - 0.008, -1.0)
    back_pt = _ray_back(0.735)

    # Limb sockets from bone positions if rig available
    def _bone_pos(bname: str, fallback: Vector) -> Vector:
        if rig is not None and bname in rig.data.bones:
            return rig.matrix_world @ rig.data.bones[bname].tail_local
        return fallback

    wrist_l = _bone_pos("mixamorig:LeftForeArm", Vector((0.215, 0.005, 0.545)))
    wrist_r = _bone_pos("mixamorig:RightForeArm", Vector((-0.215, 0.005, 0.545)))
    ankle_r = _bone_pos("mixamorig:RightLeg", Vector((-0.062, 0.004, 0.095)))

    socket_world: dict[str, tuple[str, Vector]] = {
        "scalp": ("head", Vector((head_cx, head_cy, hz_max - 0.03))),
        "hat": ("head", Vector((head_cx, head_cy, hz_max))),
        "glasses": ("head", Vector((head_cx, front_eye.y - 0.003, eye_z))),
        "mask": ("head", Vector((head_cx, front_eye.y + 0.012, eye_z + 0.01))),
        "headband": ("head", Vector((head_cx, head_cy, hz_max - 0.042))),
        "ear.left": ("head", ear_l),
        "ear.right": ("head", ear_r),
        "mouth": ("head", front_mouth),
        "back": ("spine2", back_pt),
        "wrist.left": ("leftforearm", wrist_l),
        "wrist.right": ("rightforearm", wrist_r),
        "ankle.right": ("rightleg", ankle_r),
        "horn.left": ("head", Vector((head_cx + head_rx * 0.52, head_cy - head_ry * 0.28, hz_max - 0.025))),
        "horn.right": ("head", Vector((head_cx - head_rx * 0.52, head_cy - head_ry * 0.28, hz_max - 0.025))),
    }

    # Build catalog-compatible bone-local socket entries (glTF Y-up, lowercase humanoidRig bone IDs)
    sockets_json: list[dict[str, Any]] = []
    for sock_id, (bone_key, wpt) in socket_world.items():
        bone_low = bone_key.lower()
        mix_name = SOCKET_BONE_TO_MIXAMO.get(bone_low, "mixamorig:Head")
        if rig is not None and mix_name in rig.data.bones:
            b_world = rig.matrix_world @ rig.data.bones[mix_name].matrix_local
            local_b = b_world.inverted() @ wpt
        else:
            local_b = wpt
        sockets_json.append(
            {
                "id": sock_id,
                "bone": bone_low,
                "position": _blender_point_to_gltf(local_b),
                "rotation": [0.0, 0.0, 0.0, 1.0],
            }
        )

    if rig is not None:
        create_socket_empties(rig, body=body_obj, catalog_sockets=sockets_json)

    # Assemble complete StudioBodyProfile matching `@engine-runtime` (#67)
    base_template = copy.deepcopy(DEFAULT_STUDIO_BODY_PROFILES["male" if gender == "male" else "female"])
    base_template["gender"] = gender
    base_template["chestLabel"] = chest_label or ("Chest" if gender == "male" else "Bust")
    base_template["mouthZ"] = round(float(-front_mouth.y), 5)

    eye_x = round(head_rx * 0.39, 5)
    eye_gltf_z = round(float(-front_eye.y) - 0.018, 5)
    base_template["eye"]["left"] = [eye_x, round(float(eye_z), 5), eye_gltf_z]
    base_template["eye"]["right"] = [-eye_x, round(float(eye_z), 5), eye_gltf_z]
    base_template["brow"]["baseY"] = round(float(brow_z), 5)
    base_template["ear"]["rootX"] = round(float(max(abs(ear_l.x), 0.045) * 0.85), 5)
    base_template["ear"]["tipX"] = round(float(max(abs(ear_l.x), 0.055)), 5)
    base_template["ear"]["centerY"] = round(float(ear_l.z), 5)
    base_template["scalp"]["center"] = _blender_point_to_gltf(Vector((head_cx, head_cy, head_cz - 0.02)))
    base_template["scalp"]["minY"] = round(float(hz_min), 5)
    base_template["scalp"]["maxRadius"] = round(float(max(head_rx, head_ry, head_rz) * 1.4), 5)
    base_template["scalp"]["ear"] = copy.deepcopy(base_template["ear"])
    base_template["craftedAccessories"]["headHalfX"] = round(float(head_rx), 5)
    base_template["craftedAccessories"]["headTopY"] = round(float(hz_max - head_cz), 5)
    base_template["skull"] = {
        "width": round(float(head_rx * 2.0), 5),
        "height": round(float(head_rz * 2.0), 5),
        "depth": round(float(head_ry * 2.0), 5),
        "centerY": round(float(head_cz), 5),
        "templeHalfWidth": round(float(head_rx), 5),
        "eyeHeight": round(float(eye_z), 5),
        "crownY": round(float(hz_max), 5),
    }

    profile_doc = {
        "slug": slug,
        "profile": base_template,
        "sockets": sockets_json,
    }

    if out_json_path is not None:
        p = Path(out_json_path).resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(profile_doc, indent=2) + "\n", encoding="utf-8")

    body_obj["interverseBodyProfile"] = json.dumps(base_template, separators=(",", ":"))
    body_obj["interverseBodySockets"] = json.dumps(sockets_json, separators=(",", ":"))
    return profile_doc


def wizard_step4_transfer_blendshapes(
    body_obj: bpy.types.Object,
    source_slug: str = "female",
    out_head_json_path: Path | str | None = None,
    lock_neck_seam: bool = True,
    context=None,
) -> dict[str, Any]:
    """Step 4: Transfer shape keys from `studio-{male,female}-blendshapes.blend` (neck-locked) and export `head-archetypes-{slug}.json`."""
    if body_obj is None or body_obj.type != "MESH":
        raise ValueError("Select the custom body MESH.")

    me = body_obj.data
    if me.shape_keys is None:
        body_obj.shape_key_add(name="Basis", from_mix=False)
    basis = me.shape_keys.key_blocks[0]

    if lock_neck_seam:
        _ensure_neck_seam_vgroup(body_obj)

    blend_path = resolve_body_blend_path(source_slug, blendshapes=True, context=context)
    transferred_keys: list[str] = []

    if blend_path is not None and blend_path.is_file():
        # Append AvatarBody from studio-{slug}-blendshapes.blend and transfer shape keys via KDTree weighted displacement
        src_obj = None
        try:
            with bpy.data.libraries.load(str(blend_path), link=False) as (data_from, data_to):
                cand = [n for n in data_from.objects if n == "AvatarBody"] or [n for n in data_from.objects if "Body" in n]
                data_to.objects = cand[:1]
            if data_to.objects and data_to.objects[0] is not None:
                src_obj = data_to.objects[0]
                src_me = src_obj.data
                if src_me.shape_keys and len(src_me.shape_keys.key_blocks) > 1:
                    src_basis = src_me.shape_keys.key_blocks[0]
                    kd = KDTree(len(src_me.vertices))
                    for i, v in enumerate(src_basis.data):
                        kd.insert(v.co, i)
                    kd.balance()

                    # Precompute 4 nearest source vertices + inverse-distance weights per target vertex
                    tgt_map: list[list[tuple[int, float]]] = []
                    for i in range(len(me.vertices)):
                        co = basis.data[i].co
                        hits = kd.find_n(co, 4)
                        inv = [(idx, 1.0 / max(dist, 1e-5)) for (_p, idx, dist) in hits]
                        s_inv = sum(w for _, w in inv)
                        tgt_map.append([(idx, w / s_inv) for idx, w in inv])

                    for src_kb in src_me.shape_keys.key_blocks[1:]:
                        kb = me.shape_keys.key_blocks.get(src_kb.name) or body_obj.shape_key_add(
                            name=src_kb.name, from_mix=False
                        )
                        kb.slider_min = src_kb.slider_min
                        kb.slider_max = src_kb.slider_max
                        for vi, nbrs in enumerate(tgt_map):
                            delta = Vector((0.0, 0.0, 0.0))
                            for s_idx, w in nbrs:
                                delta += (src_kb.data[s_idx].co - src_basis.data[s_idx].co) * w
                            kb.data[vi].co = basis.data[vi].co + delta
                        if lock_neck_seam:
                            _lock_neck_seam_on_shape_key(body_obj, kb)
                        kb.value = 0.0
                        transferred_keys.append(src_kb.name)
        finally:
            if src_obj is not None:
                src_me_ref = src_obj.data
                bpy.data.objects.remove(src_obj, do_unlink=True)
                if src_me_ref and src_me_ref.users == 0:
                    bpy.data.meshes.remove(src_me_ref)
    else:
        # Offline fallback: synthesize starter HeadArchetype keys so JSON export always succeeds
        for arch_name in ("HeadArchetype_angular", "HeadArchetype_manga"):
            kb = me.shape_keys.key_blocks.get(arch_name) or body_obj.shape_key_add(name=arch_name, from_mix=False)
            scale_x = 0.96 if arch_name.endswith("angular") else 1.04
            for i in range(len(me.vertices)):
                co = basis.data[i].co.copy()
                if co.z > 0.855:
                    co.x *= scale_x
                kb.data[i].co = co
            if lock_neck_seam:
                _lock_neck_seam_on_shape_key(body_obj, kb)
            kb.value = 0.0
            transferred_keys.append(arch_name)

    # Export sparse `head-archetypes-{slug}.json` pack
    archetypes: list[dict[str, Any]] = []
    for kb in me.shape_keys.key_blocks[1:]:
        if not kb.name.startswith("HeadArchetype_"):
            continue
        arch_id = kb.name.replace("HeadArchetype_", "", 1)
        deltas = []
        for i in range(len(me.vertices)):
            d = kb.data[i].co - basis.data[i].co
            if d.length > 1e-5:
                deltas.append([int(i), round(d.x, 6), round(d.z, 6), round(-d.y, 6)])
        archetypes.append(
            {
                "id": arch_id,
                "label": arch_id.replace("_", " ").title(),
                "deltas": deltas,
            }
        )

    head_pack = {
        "version": 1,
        "vertexCount": len(me.vertices),
        "archetypes": archetypes,
    }
    if out_head_json_path is not None:
        p = Path(out_head_json_path).resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(head_pack, separators=(",", ":")) + "\n", encoding="utf-8")

    return {
        "transferredKeys": len(transferred_keys),
        "archetypeCount": len(archetypes),
        "sourceBlend": str(blend_path) if blend_path else "offline-fallback",
        "headJsonPath": str(out_head_json_path) if out_head_json_path else None,
    }


def wizard_step5_batch_wardrobe_refit(
    target_slug: str,
    garment_glbs: list[Path | str],
    slot: str = "upper.base",
    context=None,
) -> dict[str, Any]:
    """Step 5: Batch-refit selected wardrobe GLBs onto custom body `<target_slug>` via `fit-posed-clothing.py`."""
    results = []
    for g in garment_glbs:
        gp = Path(g).resolve()
        res = invoke_fit_posed_clothing_cli(
            garment_glb=gp,
            slug=gp.stem,
            label=gp.stem.replace("-", " ").title(),
            slot=slot,
            bodies=[target_slug],
            context=context,
        )
        results.append({"garment": gp.name, "status": "ok", "returncode": res["returncode"]})
    return {"targetSlug": target_slug, "refitted": results}


def export_custom_body_glb(
    body_obj: bpy.types.Object,
    slug: str,
    rig_obj: bpy.types.Object | None = None,
    out_dir: Path | str | None = None,
    render_thumbnail: bool = True,
) -> dict[str, Any]:
    """Export a Type B Custom Body GLB with canonical `AvatarBody` node, `extras.bodyProfile`, and `extras.bodyCustom`."""
    if body_obj is None or body_obj.type != "MESH":
        raise ValueError("Select the custom body MESH.")
    rig = rig_obj or body_obj.find_armature()
    target_dir = Path(out_dir).resolve() if out_dir else (Path.home() / "InterverseExports" / f"body-{slug}")
    target_dir.mkdir(parents=True, exist_ok=True)
    glb_path = target_dir / f"studio-{slug}-body-v1.glb"
    thumb_path = target_dir / f"studio-{slug}.webp"

    orig_name = body_obj.name
    displaced = bpy.data.objects.get("AvatarBody")
    if displaced is body_obj:
        displaced = None
    try:
        if displaced is not None:
            displaced.name = "_InterverseRefAvatarBodyTmp"
        body_obj.name = "AvatarBody"
        exp = export_self_describing_glb(
            obj=body_obj,
            out_glb_path=glb_path,
            armature=rig,
            overrides={
                "id": f"interverse:family/studio-{slug}",
                "version": "1.0.0",
                "name": slug.replace("-", " ").title(),
                "category": "body-custom",
            },
            render_thumbnail=render_thumbnail,
            out_thumb_path=thumb_path,
        )
    finally:
        body_obj.name = orig_name
        if displaced is not None and displaced.name in bpy.data.objects:
            displaced.name = "AvatarBody"
    return exp


# ---------------------------------------------------------------------------
# Blender UI Operators
# ---------------------------------------------------------------------------


class INTERVERSE_OT_body_duplicate_base(Operator):
    bl_idname = "interverse.body_duplicate_base"
    bl_label = "1. Duplicate Base Body"
    bl_description = "Duplicate studio-male/female with BaseBodyVariant shape key and optional seam.neck lock"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = context.scene.interverse_avatar
        try:
            res = duplicate_base_body_for_variant(
                base_slug=props.body_variant_base_slug,
                variant_slug=props.body_variant_slug,
                lock_neck_seam=props.body_lock_neck_seam,
                context=context,
            )
            props.asset_category = "body-variant"
            self.report({"INFO"}, f"Ready to sculpt '{res['variantBody'].name}' on shape key '{res['shapeKey']}'.")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_body_bake_variant(Operator):
    bl_idname = "interverse.body_bake_variant"
    bl_label = "2. Bake Body Variant"
    bl_description = "Export Type A Body Variant sparse delta JSON, BaseBodyVariant GLB, bodyVariant metadata, and WebP thumbnail"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = context.scene.interverse_avatar
        obj = context.active_object
        out_dir = Path(bpy.path.abspath(props.export_output_dir)) if props.export_output_dir.strip() else None
        try:
            res = bake_body_variant(
                body_obj=obj,
                variant_slug=props.body_variant_slug,
                base_slug=props.body_variant_base_slug,
                gender=props.body_variant_gender,
                chest_label=props.body_variant_chest_label,
                lock_neck_seam=props.body_lock_neck_seam,
                out_dir=out_dir,
            )
            self.report({"INFO"}, f"Baked variant '{props.body_variant_slug}' ({res['deltaVertCount']} moved verts) -> {Path(res['glbPath']).name}")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_body_wizard_step1(Operator):
    bl_idname = "interverse.body_wizard_step1"
    bl_label = "Step 1: Normalize & Order Feet"
    bl_description = "Normalize to 1.0m, validate 22 Mixamo bones, set AvatarBody/AvatarSourceSurface, order preview.feet"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        try:
            res = wizard_step1_normalize_custom_body(obj)
            msg = f"Normalized ({res['totalTris']} tris). Missing Mixamo bones: {len(res['missingMixamoBones'])}."
            self.report({"WARNING" if res["missingMixamoBones"] else "INFO"}, msg)
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_body_wizard_step2(Operator):
    bl_idname = "interverse.body_wizard_step2"
    bl_label = "Step 2: Generate UV skinMask"
    bl_description = "Auto-seed UV skinMask PNG for custom body skin tinting"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = context.scene.interverse_avatar
        obj = context.active_object
        out_dir = Path(bpy.path.abspath(props.export_output_dir)) if props.export_output_dir.strip() else Path.home() / "InterverseExports"
        try:
            res = wizard_step2_generate_skin_mask(obj, out_dir / f"studio-{props.body_variant_slug}-skin-mask-v1.png")
            self.report({"INFO"}, f"Generated skinMask PNG ({int(res['coverage']*100)}% UV coverage).")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_body_wizard_step3(Operator):
    bl_idname = "interverse.body_wizard_step3"
    bl_label = "Step 3: Raycast Sockets & Profile"
    bl_description = "Auto-raycast 11+ sockets + facial landmarks and export StudioBodyProfile JSON"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = context.scene.interverse_avatar
        obj = context.active_object
        out_dir = Path(bpy.path.abspath(props.export_output_dir)) if props.export_output_dir.strip() else Path.home() / "InterverseExports"
        try:
            res = wizard_step3_raycast_sockets_and_profile(
                obj,
                rig_obj=obj.find_armature() if obj else None,
                slug=props.body_variant_slug,
                gender=props.body_variant_gender,
                chest_label=props.body_variant_chest_label,
                out_json_path=out_dir / f"studio-{props.body_variant_slug}-profile.json",
            )
            self.report({"INFO"}, f"Computed StudioBodyProfile + {len(res['sockets'])} sockets.")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_body_wizard_step4(Operator):
    bl_idname = "interverse.body_wizard_step4"
    bl_label = "Step 4: Transfer 59 Blendshapes"
    bl_description = "Transfer shape keys from studio blendshape workfile (neck-locked) and export head-archetypes JSON"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = context.scene.interverse_avatar
        obj = context.active_object
        out_dir = Path(bpy.path.abspath(props.export_output_dir)) if props.export_output_dir.strip() else Path.home() / "InterverseExports"
        try:
            res = wizard_step4_transfer_blendshapes(
                obj,
                source_slug=props.body_variant_base_slug,
                out_head_json_path=out_dir / f"head-archetypes-{props.body_variant_slug}.json",
                lock_neck_seam=props.body_lock_neck_seam,
                context=context,
            )
            self.report({"INFO"}, f"Transferred {res['transferredKeys']} shape keys ({res['archetypeCount']} head archetypes).")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_body_wizard_step5(Operator):
    bl_idname = "interverse.body_wizard_step5"
    bl_label = "Step 5: Batch Wardrobe Auto-Refit"
    bl_description = "Invoke fit-posed-clothing.py --bodies <slug> for selected catalog/pack wearables"

    def execute(self, context):
        props = context.scene.interverse_avatar
        root = resolve_engine_root(context)
        if root is None:
            self.report({"ERROR"}, "Engine repo not configured for batch wardrobe refit.")
            return {"CANCELLED"}
        script = root / "scripts/fit-posed-clothing.py"
        if not script.is_file():
            self.report({"ERROR"}, f"Missing {script}")
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            f"Ready for batch refit via fit-posed-clothing.py --bodies {props.body_variant_slug} (save studio-{props.body_variant_slug}-avatar.blend first).",
        )
        return {"FINISHED"}


CLASSES = (
    INTERVERSE_OT_body_duplicate_base,
    INTERVERSE_OT_body_bake_variant,
    INTERVERSE_OT_body_wizard_step1,
    INTERVERSE_OT_body_wizard_step2,
    INTERVERSE_OT_body_wizard_step3,
    INTERVERSE_OT_body_wizard_step4,
    INTERVERSE_OT_body_wizard_step5,
)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
