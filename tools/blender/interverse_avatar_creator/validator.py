"""Phase 1: Unified Pre-Export Preflight Validator and 1-Click Safe Auto-Fix."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import bmesh
import bpy
import numpy as np
from bpy.types import Operator
from mathutils import Vector

from .addon_prefs import resolve_body_glb_path
from .constants import (
    ALL_KNOWN_MIXAMO_BONES,
    DISALLOWED_GLTF_EXTENSIONS,
    IBM_PARITY_TOLERANCE,
    MAX_GLB_BYTES_HARD,
    MAX_WEARABLE_TRIS_HARD,
    RECOMMENDED_WEARABLE_BYTES,
    RECOMMENDED_WEARABLE_TRIS,
)
from .glb_utils import extract_skin_bind_data, read_glb
from .scene_setup import find_mannequin_in_scene


@dataclass
class ValidationItem:
    severity: str  # "PASS" | "WARN" | "ERROR"
    code: str
    message: str
    can_autofix: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "can_autofix": self.can_autofix,
        }


def _find_armature_for(obj: bpy.types.Object) -> bpy.types.Object | None:
    arm = obj.find_armature()
    if arm is not None:
        return arm
    if obj.parent and obj.parent.type == "ARMATURE":
        return obj.parent
    for mod in obj.modifiers:
        if mod.type == "ARMATURE" and mod.object:
            return mod.object
    return None


def validate_asset(
    obj: bpy.types.Object,
    armature: bpy.types.Object | None = None,
    reference_glb: Path | str | None = None,
    glb_path: Path | str | None = None,
    category: str = "wearable",
    binding: str = "skinned",
    nedo_enabled: bool = False,
    check_neck_lock: bool = False,
) -> list[ValidationItem]:
    """Run all Avatar Studio pre-export & post-export preflight checks."""
    items: list[ValidationItem] = []

    if obj is None or obj.type != "MESH":
        items.append(ValidationItem("ERROR", "NO_MESH", "Active object must be a MESH.", False))
        return items

    me: bpy.types.Mesh = obj.data
    arm = armature or _find_armature_for(obj)

    # 1. Scale / Applied transforms check
    sx, sy, sz = obj.scale
    rx, ry, rz = obj.rotation_euler
    tx, ty, tz = obj.location
    scale_ok = all(abs(s - 1.0) <= 1e-4 for s in (sx, sy, sz))
    rot_ok = all(abs(r) <= 1e-4 for r in (rx, ry, rz))
    loc_ok = True if binding == "socket" else all(abs(t) <= 1e-4 for t in (tx, ty, tz))
    if scale_ok and rot_ok and loc_ok:
        items.append(ValidationItem("PASS", "TRANSFORMS", "Transforms applied cleanly (1.0 scale, zero rotation)."))
    else:
        items.append(
            ValidationItem(
                "ERROR",
                "TRANSFORMS",
                f"Unapplied transforms (scale={tuple(round(v, 3) for v in obj.scale)}, rot={tuple(round(v, 3) for v in obj.rotation_euler)}).",
                True,
            )
        )

    # 2. Scale (1.0 m) & +Y/+Z orientation sanity check
    if len(me.vertices) == 0:
        items.append(ValidationItem("ERROR", "EMPTY_MESH", "Mesh has 0 vertices."))
        return items

    world_pts = [obj.matrix_world @ v.co for v in me.vertices]
    zs = [p.z for p in world_pts]
    xs = [p.x for p in world_pts]
    ys = [p.y for p in world_pts]
    span_x, span_y, span_z = max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)
    max_dim = max(span_x, span_y, span_z)
    if category in ("body-variant", "body-custom"):
        if 0.85 <= span_z <= 1.25:
            items.append(ValidationItem("PASS", "HEIGHT_SCALE", f"Body height {span_z:.3f}m matches 1.0m Studio scale."))
        else:
            items.append(
                ValidationItem(
                    "ERROR",
                    "HEIGHT_SCALE",
                    f"Body height is {span_z:.3f}m; Studio contract expects ~1.00m (+Y up in glTF / +Z up in Blender).",
                    True,
                )
            )
    else:
        if 0.005 <= max_dim <= 2.2:
            items.append(ValidationItem("PASS", "HEIGHT_SCALE", f"Asset dimensions ({span_x:.3f}x{span_y:.3f}x{span_z:.3f}m) within 1.0m Studio scale."))
        else:
            items.append(
                ValidationItem(
                    "WARN",
                    "HEIGHT_SCALE",
                    f"Unusual asset size {max_dim:.3f}m (expected 0.005..2.2m in 1.0m Studio scale).",
                    False,
                )
            )

    # 3. Mixamo bone naming + <=4 normalized vertex weights + IBM parity
    if binding == "skinned" or category in ("body-variant", "body-custom"):
        if arm is None:
            items.append(ValidationItem("ERROR", "NO_ARMATURE", "Skinned asset has no Mixamo Armature modifier/parent."))
        else:
            bone_names = {b.name for b in arm.data.bones}
            mixamo_count = sum(1 for n in bone_names if n in ALL_KNOWN_MIXAMO_BONES)
            if mixamo_count >= 22:
                items.append(ValidationItem("PASS", "MIXAMO_RIG", f"Armature has {mixamo_count} valid Mixamo bones."))
            else:
                items.append(
                    ValidationItem(
                        "ERROR",
                        "MIXAMO_RIG",
                        f"Armature has only {mixamo_count}/22 required Mixamo bones.",
                    )
                )

            # Check active vertex groups map to real armature bones (ignoring helper groups like NEDO_PIN/DYE_*/seam.*/region.*)
            ignored_prefixes = ("NEDO_", "DYE_", "seam.", "region.", "feature.", "ARMOUR_", "preview.")
            vg_by_idx = {vg.index: vg.name for vg in obj.vertex_groups}
            unknown_vgs = [
                name
                for name in vg_by_idx.values()
                if not name.startswith(ignored_prefixes) and name not in bone_names
            ]
            if unknown_vgs:
                items.append(
                    ValidationItem(
                        "WARN",
                        "UNKNOWN_BONE_VGS",
                        f"Vertex groups not on armature: {', '.join(unknown_vgs[:5])}",
                    )
                )

            # Check <= 4 influences and normalized sums
            over_4 = 0
            unnormalized = 0
            unweighted = 0
            bone_vg_indices = {idx for idx, n in vg_by_idx.items() if n in bone_names}
            for v in me.vertices:
                b_weights = [g.weight for g in v.groups if g.group in bone_vg_indices and g.weight > 1e-6]
                if len(b_weights) == 0:
                    unweighted += 1
                elif len(b_weights) > 4:
                    over_4 += 1
                if b_weights and abs(sum(b_weights) - 1.0) > 1e-3:
                    unnormalized += 1

            if over_4 == 0 and unnormalized == 0 and unweighted == 0:
                items.append(ValidationItem("PASS", "SKIN_WEIGHTS", "All vertices have 1..4 normalized bone weights."))
            else:
                sev = "ERROR" if (over_4 > 0 or unweighted > 0) else "WARN"
                items.append(
                    ValidationItem(
                        sev,
                        "SKIN_WEIGHTS",
                        f"Weight issues: >4 inf={over_4}, unnormalized={unnormalized}, unweighted={unweighted}.",
                        True,
                    )
                )

            # Live Blender armature bone-matrix check vs mannequin rig if present
            _, ref_rig = find_mannequin_in_scene()
            if ref_rig is not None and ref_rig is not arm:
                max_diff = 0.0
                worst_bone = ""
                for b in arm.data.bones:
                    rb = ref_rig.data.bones.get(b.name)
                    if rb is None:
                        continue
                    m1 = np.array(arm.matrix_world @ b.matrix_local, dtype=np.float64)
                    m2 = np.array(ref_rig.matrix_world @ rb.matrix_local, dtype=np.float64)
                    d = float(np.max(np.abs(m1 - m2)))
                    if d > max_diff:
                        max_diff = d
                        worst_bone = b.name
                if max_diff <= IBM_PARITY_TOLERANCE:
                    items.append(ValidationItem("PASS", "RIG_PARITY", f"Live bone rest parity <= {IBM_PARITY_TOLERANCE:.0e} (max={max_diff:.2e})."))
                else:
                    items.append(
                        ValidationItem(
                            "ERROR",
                            "RIG_PARITY",
                            f"Bone '{worst_bone}' rest matrix differs from mannequin by {max_diff:.5f} (> {IBM_PARITY_TOLERANCE}).",
                        )
                    )

    # 4. Manifold & outward normals check
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-6)
    nm_edges = sum(1 for e in bm.edges if len(e.link_faces) > 2)
    wire_edges = sum(1 for e in bm.edges if len(e.link_faces) == 0)
    boundary_edges = sum(1 for e in bm.edges if e.is_boundary)
    vol = bm.calc_volume()
    tri_count = sum(max(1, len(f.verts) - 2) for f in bm.faces)
    bm.free()

    if nm_edges == 0 and wire_edges == 0:
        if boundary_edges == 0 and vol < -1e-7:
            items.append(ValidationItem("ERROR", "NORMALS", "Closed mesh has inverted inward normals (negative volume).", True))
        else:
            items.append(ValidationItem("PASS", "MANIFOLD", f"Manifold topology cleanly verified ({boundary_edges} open border edges)."))
    else:
        sev = "ERROR" if category == "head-attachment" else "WARN"
        items.append(
            ValidationItem(
                sev,
                "MANIFOLD",
                f"Non-manifold geometry detected (nm_edges={nm_edges}, wire_edges={wire_edges}).",
                True,
            )
        )

    # 5. UV Map check
    if len(me.uv_layers) >= 1:
        items.append(ValidationItem("PASS", "UV_MAP", f"UV map present ('{me.uv_layers.active.name}')."))
    else:
        items.append(ValidationItem("ERROR", "UV_MAP", "Mesh is missing a UVMap layer.", True))

    # 6. Triangle budget check
    if tri_count <= RECOMMENDED_WEARABLE_TRIS:
        items.append(ValidationItem("PASS", "TRI_BUDGET", f"Triangle count {tri_count:,} within budget (<= {RECOMMENDED_WEARABLE_TRIS:,})."))
    elif tri_count <= MAX_WEARABLE_TRIS_HARD:
        items.append(ValidationItem("WARN", "TRI_BUDGET", f"Triangle count {tri_count:,} exceeds recommended {RECOMMENDED_WEARABLE_TRIS:,}."))
    else:
        items.append(ValidationItem("ERROR", "TRI_BUDGET", f"Triangle count {tri_count:,} exceeds hard limit {MAX_WEARABLE_TRIS_HARD:,}."))

    # 7. _CLOTH_PIN & extras.nedoCloth integrity (when NeDO enabled or present)
    has_pin = me.attributes.get("_CLOTH_PIN") is not None or me.attributes.get("_cloth_pin") is not None
    raw_nedo = obj.get("nedoCloth")
    if nedo_enabled or has_pin or raw_nedo is not None:
        if not has_pin:
            items.append(ValidationItem("ERROR", "NEDO_PIN", "NeDO cloth enabled but _CLOTH_PIN attribute is missing.", True))
        else:
            pin_attr = me.attributes.get("_CLOTH_PIN") or me.attributes.get("_cloth_pin")
            vals = [pin_attr.data[i].value for i in range(len(pin_attr.data))] if pin_attr.data_type == "FLOAT" else []
            if vals and (min(vals) < -1e-4 or max(vals) > 1.0001):
                items.append(ValidationItem("ERROR", "NEDO_PIN", "_CLOTH_PIN values out of [0..1] range.", True))
            else:
                items.append(ValidationItem("PASS", "NEDO_PIN", "_CLOTH_PIN attribute valid [0..1]."))

        if raw_nedo is not None:
            try:
                payload = json.loads(raw_nedo) if isinstance(raw_nedo, str) else dict(raw_nedo)
                if payload.get("version") != 1:
                    items.append(ValidationItem("ERROR", "NEDO_CAGE", f"Unsupported nedoCloth version {payload.get('version')}."))
                else:
                    n_v = len(payload.get("positions", [])) // 3
                    n_t = len(payload.get("triangles", [])) // 3
                    pins = sum(1 for p in payload.get("pinned", []) if p)
                    if n_v >= 3 and n_t >= 1 and 0 < pins < n_v:
                        items.append(ValidationItem("PASS", "NEDO_CAGE", f"Baked NeDO sim cage v1 valid ({n_v}v/{n_t}f, {pins} pinned)."))
                    else:
                        items.append(ValidationItem("ERROR", "NEDO_CAGE", f"Invalid NeDO cage pin balance (verts={n_v}, pinned={pins})."))
            except Exception as exc:
                items.append(ValidationItem("ERROR", "NEDO_CAGE", f"Corrupt nedoCloth payload: {exc}"))
        elif nedo_enabled:
            items.append(ValidationItem("WARN", "NEDO_CAGE", "NeDO enabled without baked extras.nedoCloth sim cage (will build at runtime)."))

    # 8. Head attachment _MASK check
    if category == "head-attachment":
        mask_attr = me.attributes.get("_MASK") or me.attributes.get("_mask")
        if mask_attr is not None:
            items.append(ValidationItem("PASS", "HEAD_MASK", "Head attachment _MASK attribute present (AO, tip, innerEar)."))
        else:
            items.append(ValidationItem("ERROR", "HEAD_MASK", "Head attachment missing _MASK FLOAT_COLOR attribute (bake in Horns & Ears Studio)."))

    # 9. seam.neck zero-delta lock check for head/body shape keys
    neck_vg = obj.vertex_groups.get("seam.neck") or obj.vertex_groups.get("seam.neck_locked")
    if (check_neck_lock or neck_vg is not None) and me.shape_keys and len(me.shape_keys.key_blocks) > 1:
        if neck_vg is not None:
            basis = me.shape_keys.key_blocks[0]
            neck_idx = neck_vg.index
            neck_verts = [
                v.index
                for v in me.vertices
                if any(g.group == neck_idx and g.weight > 0.5 for g in v.groups)
            ]
            max_delta = 0.0
            bad_key = ""
            for kb in me.shape_keys.key_blocks[1:]:
                for vi in neck_verts:
                    d = (kb.data[vi].co - basis.data[vi].co).length
                    if d > max_delta:
                        max_delta = d
                        bad_key = kb.name
            if max_delta <= 1e-5:
                items.append(ValidationItem("PASS", "SEAM_NECK", f"seam.neck zero-delta lock verified across {len(me.shape_keys.key_blocks)-1} shape keys."))
            else:
                items.append(
                    ValidationItem(
                        "ERROR",
                        "SEAM_NECK",
                        f"Shape key '{bad_key}' displaces seam.neck by {max_delta*1000:.3f}mm (must be 0).",
                        True,
                    )
                )

    # 10. Exported GLB binary checks (compression, byte budget, exact IBM/bindMatrix parity <= 1e-4)
    if glb_path is not None and Path(glb_path).is_file():
        gp = Path(glb_path)
        size_bytes = gp.stat().st_size
        if size_bytes <= RECOMMENDED_WEARABLE_BYTES:
            items.append(ValidationItem("PASS", "GLB_SIZE", f"GLB size {size_bytes/1024:.1f} KB within budget."))
        elif size_bytes <= MAX_GLB_BYTES_HARD:
            items.append(ValidationItem("WARN", "GLB_SIZE", f"GLB size {size_bytes/1024:.1f} KB exceeds recommended {RECOMMENDED_WEARABLE_BYTES/1024:.0f} KB."))
        else:
            items.append(ValidationItem("ERROR", "GLB_SIZE", f"GLB size {size_bytes/(1024*1024):.2f} MB exceeds hard 32 MB limit."))

        gltf, _ = read_glb(gp)
        used_exts = set(gltf.get("extensionsUsed", [])) | set(gltf.get("extensionsRequired", []))
        disallowed = [e for e in DISALLOWED_GLTF_EXTENSIONS if e in used_exts]
        if not disallowed:
            items.append(ValidationItem("PASS", "GLTF_UNCOMPRESSED", "Uncompressed glTF 2.0 verified (no Draco/Meshopt/KTX2)."))
        else:
            items.append(ValidationItem("ERROR", "GLTF_UNCOMPRESSED", f"Disallowed glTF extensions found: {', '.join(disallowed)}."))

        # Exact bindMatrix & boneInverses <= 1e-4 parity vs reference body GLB
        ref_path = Path(reference_glb) if reference_glb else None
        if ref_path is None:
            body_m, _ = find_mannequin_in_scene()
            if body_m is not None and body_m.get("interverseReferenceGlb"):
                cand = Path(str(body_m["interverseReferenceGlb"]))
                if cand.is_file():
                    ref_path = cand
            if ref_path is None:
                ref_path = resolve_body_glb_path("female")

        if binding == "skinned" and ref_path is not None and ref_path.is_file():
            exp_skin = extract_skin_bind_data(gp)
            ref_skin = extract_skin_bind_data(ref_path)
            if exp_skin["bindMatrix"] is not None and ref_skin["bindMatrix"] is not None:
                bm_diff = float(np.max(np.abs(exp_skin["bindMatrix"] - ref_skin["bindMatrix"])))
                ibm_max = 0.0
                worst_ibm_bone = ""
                missing_bones = []
                for bname, ibm in exp_skin["boneInverses"].items():
                    ref_ibm = ref_skin["boneInverses"].get(bname)
                    if ref_ibm is None:
                        missing_bones.append(bname)
                        continue
                    diff = float(np.max(np.abs(ibm - ref_ibm)))
                    if diff > ibm_max:
                        ibm_max = diff
                        worst_ibm_bone = bname
                if bm_diff <= IBM_PARITY_TOLERANCE and ibm_max <= IBM_PARITY_TOLERANCE and not missing_bones:
                    items.append(
                        ValidationItem(
                            "PASS",
                            "IBM_PARITY",
                            f"Exact bindMatrix ({bm_diff:.1e}) & boneInverses ({ibm_max:.1e}) parity <= 1e-4 vs {ref_path.name}.",
                        )
                    )
                else:
                    msg = f"bindMatrix diff={bm_diff:.2e}, boneInverses max diff={ibm_max:.2e} ({worst_ibm_bone})"
                    if missing_bones:
                        msg += f", unknown bones={missing_bones[:3]}"
                    items.append(ValidationItem("ERROR", "IBM_PARITY", msg))

    return items


def autofix_asset(
    obj: bpy.types.Object,
    binding: str = "skinned",
) -> list[str]:
    """Apply safe 1-click fixes to prepare a mesh for Avatar Studio export."""
    actions: list[str] = []
    if obj is None or obj.type != "MESH":
        return actions

    me: bpy.types.Mesh = obj.data
    bpy.context.view_layer.objects.active = obj
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")

    # 1. Apply scale/rotation (and location for skinned meshes)
    need_scale = any(abs(s - 1.0) > 1e-4 for s in obj.scale)
    need_rot = any(abs(r) > 1e-4 for r in obj.rotation_euler)
    need_loc = binding == "skinned" and any(abs(t) > 1e-4 for t in obj.location)
    if need_scale or need_rot or need_loc:
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.transform_apply(location=need_loc, rotation=need_rot, scale=need_scale)
        actions.append("Applied transforms")

    # 2. Clean degenerate geometry & fix outward normals
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.dissolve_degenerate(bm, edges=bm.edges[:], dist=1e-6)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    if all(not e.is_boundary for e in bm.edges) and bm.calc_volume() < 0:
        bmesh.ops.reverse_faces(bm, faces=bm.faces[:])
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        actions.append("Flipped inverted normals outward")
    bm.to_mesh(me)
    bm.free()
    me.update()

    # 3. Ensure UV map exists
    if not me.uv_layers:
        me.uv_layers.new(name="UVMap")
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.02)
        bpy.ops.object.mode_set(mode="OBJECT")
        actions.append("Generated Smart UVMap")

    # 4. Limit bone weights to <= 4 and normalize
    arm = _find_armature_for(obj)
    if arm is not None and obj.vertex_groups:
        bone_names = {b.name for b in arm.data.bones}
        bone_vg_indices = {vg.index for vg in obj.vertex_groups if vg.name in bone_names}
        fixed_weights = 0
        for v in me.vertices:
            bw = [(g.group, g.weight) for g in v.groups if g.group in bone_vg_indices and g.weight > 1e-6]
            if not bw:
                continue
            need_fix = len(bw) > 4 or abs(sum(w for _, w in bw) - 1.0) > 1e-3
            if need_fix:
                bw.sort(key=lambda item: item[1], reverse=True)
                kept = bw[:4]
                dropped = bw[4:]
                for gid, _ in dropped:
                    obj.vertex_groups[gid].remove([v.index])
                total = sum(w for _, w in kept)
                if total > 1e-8:
                    for gid, w in kept:
                        obj.vertex_groups[gid].add([v.index], w / total, "REPLACE")
                fixed_weights += 1
        if fixed_weights > 0:
            actions.append(f"Normalized & limited <=4 weights on {fixed_weights} verts")

    # 5. Clamp _CLOTH_PIN to [0, 1]
    pin_attr = me.attributes.get("_CLOTH_PIN")
    if pin_attr is not None and pin_attr.data_type == "FLOAT":
        for i in range(len(pin_attr.data)):
            val = pin_attr.data[i].value
            if val < 0.0:
                pin_attr.data[i].value = 0.0
            elif val > 1.0:
                pin_attr.data[i].value = 1.0
        actions.append("Clamped _CLOTH_PIN to [0,1]")

    # 6. Lock seam.neck shape-key deltas to zero
    neck_vg = obj.vertex_groups.get("seam.neck") or obj.vertex_groups.get("seam.neck_locked")
    if neck_vg is not None and me.shape_keys and len(me.shape_keys.key_blocks) > 1:
        basis = me.shape_keys.key_blocks[0]
        neck_idx = neck_vg.index
        neck_verts = [
            v.index for v in me.vertices if any(g.group == neck_idx and g.weight > 0.5 for g in v.groups)
        ]
        for kb in me.shape_keys.key_blocks[1:]:
            for vi in neck_verts:
                kb.data[vi].co = basis.data[vi].co.copy()
        actions.append(f"Locked seam.neck ({len(neck_verts)} verts) across shape keys")

    return actions


def sync_validation_to_scene(scene: bpy.types.Scene, results: list[ValidationItem]) -> tuple[int, int, int]:
    props = scene.interverse_avatar
    props.validation_items.clear()
    n_pass = n_warn = n_err = 0
    for r in results:
        it = props.validation_items.add()
        it.severity = r.severity
        it.code = r.code
        it.message = r.message
        it.can_autofix = r.can_autofix
        if r.severity == "PASS":
            n_pass += 1
        elif r.severity == "WARN":
            n_warn += 1
        else:
            n_err += 1
    props.validation_summary = f"{n_pass} Pass / {n_warn} Warn / {n_err} Error"
    return n_pass, n_warn, n_err


class INTERVERSE_OT_validate_asset(Operator):
    bl_idname = "interverse.validate_asset"
    bl_label = "Run Preflight Validator"
    bl_description = "Validate active asset against all Interverse Avatar Studio runtime contracts"

    def execute(self, context):
        obj = context.active_object
        props = context.scene.interverse_avatar
        results = validate_asset(
            obj,
            category=props.asset_category,
            binding=props.asset_binding,
            nedo_enabled=props.nedo_enabled,
            check_neck_lock=props.body_lock_neck_seam,
        )
        n_pass, n_warn, n_err = sync_validation_to_scene(context.scene, results)
        level = "ERROR" if n_err > 0 else ("WARNING" if n_warn > 0 else "INFO")
        self.report({level}, f"Preflight: {n_pass} pass, {n_warn} warn, {n_err} error")
        return {"FINISHED"}


class INTERVERSE_OT_autofix_asset(Operator):
    bl_idname = "interverse.autofix_asset"
    bl_label = "Auto-Fix Safe Issues"
    bl_description = "Apply safe automatic fixes (transforms, <=4 normalized weights, normals, UVs, seam.neck lock)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        props = context.scene.interverse_avatar
        if obj is None or obj.type != "MESH":
            self.report({"ERROR"}, "Select a mesh object to auto-fix.")
            return {"CANCELLED"}
        actions = autofix_asset(obj, binding=props.asset_binding)
        results = validate_asset(
            obj,
            category=props.asset_category,
            binding=props.asset_binding,
            nedo_enabled=props.nedo_enabled,
            check_neck_lock=props.body_lock_neck_seam,
        )
        sync_validation_to_scene(context.scene, results)
        self.report({"INFO"}, f"Auto-Fix complete: {', '.join(actions) if actions else 'nothing needed'}")
        return {"FINISHED"}


CLASSES = (
    INTERVERSE_OT_validate_asset,
    INTERVERSE_OT_autofix_asset,
)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
