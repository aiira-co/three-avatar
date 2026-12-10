"""Phase 2: Socket Accessories, Head-Skinned Toggle, and Horns & Ears Studio (_MASK AO/tip/innerEar baker + X-Mirror)."""

from __future__ import annotations

import math
from typing import Any

import bmesh
import bpy
from bpy.types import Operator
from mathutils import Matrix, Vector

from .constants import SLOT_TO_SOCKET
from .scene_setup import find_mannequin_in_scene


def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if v < lo else (hi if v > hi else v)


def snap_accessory_to_socket(
    obj: bpy.types.Object,
    socket_id: str = "hat",
    center_pivot: bool = True,
) -> dict[str, Any]:
    """Configure an accessory as Socket-Anchored, optionally bake pivot to origin, and snap to AvatarSocket.<id>."""
    if obj is None or obj.type != "MESH":
        raise ValueError("Select a MESH accessory.")

    # Remove Armature modifiers/parenting for rigid socket assets
    for mod in list(obj.modifiers):
        if mod.type == "ARMATURE":
            obj.modifiers.remove(mod)
    if obj.parent and obj.parent.type == "ARMATURE":
        mw = obj.matrix_world.copy()
        obj.parent = None
        obj.matrix_world = mw

    if center_pivot and len(obj.data.vertices) > 0:
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        xs = [v.co.x for v in bm.verts]
        ys = [v.co.y for v in bm.verts]
        zs = [v.co.z for v in bm.verts]
        cx = (min(xs) + max(xs)) * 0.5
        cy = (min(ys) + max(ys)) * 0.5
        # Hats sit at bottom center; glasses/masks/earrings sit at bounding center
        cz = min(zs) if socket_id in ("hat", "scalp", "headband") else (min(zs) + max(zs)) * 0.5
        offset = Vector((cx, cy, cz))
        for v in bm.verts:
            v.co -= offset
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()

    sock_obj = bpy.data.objects.get(f"AvatarSocket.{socket_id}")
    if sock_obj is not None:
        obj.matrix_world = sock_obj.matrix_world.copy()
        snapped_to = sock_obj.name
    else:
        obj.location = (0.0, 0.0, 0.0)
        obj.rotation_euler = (0.0, 0.0, 0.0)
        snapped_to = "world_origin"

    obj["interverseBinding"] = "socket"
    obj["interverseSocketId"] = socket_id
    return {"binding": "socket", "socket": socket_id, "snappedTo": snapped_to}


def convert_accessory_to_head_skinned(obj: bpy.types.Object, rig: bpy.types.Object | None = None) -> dict[str, Any]:
    """Bind an accessory mesh 100% to `mixamorig:Head` for head-skinned deformations."""
    if obj is None or obj.type != "MESH":
        raise ValueError("Select a MESH accessory.")
    if rig is None:
        _, rig = find_mannequin_in_scene()
    if rig is None:
        raise RuntimeError("No Mixamo armature found. Spawn a Studio Mannequin first.")

    head_bone = "mixamorig:Head"
    if head_bone not in rig.data.bones:
        raise RuntimeError(f"Armature missing '{head_bone}'.")

    # Apply current world transform into mesh data so bindMatrix matches identity
    obj.data.transform(obj.matrix_world)
    obj.matrix_world = Matrix.Identity(4)
    obj.parent = rig

    has_mod = any(m.type == "ARMATURE" and m.object == rig for m in obj.modifiers)
    if not has_mod:
        mod = obj.modifiers.new(name="Armature", type="ARMATURE")
        mod.object = rig

    obj.vertex_groups.clear()
    vg = obj.vertex_groups.new(name=head_bone)
    vg.add(list(range(len(obj.data.vertices))), 1.0, "REPLACE")
    obj["interverseBinding"] = "skinned"
    return {"binding": "skinned", "bone": head_bone, "verts": len(obj.data.vertices)}


# ---------------------------------------------------------------------------
# Horns & Ears Studio (Canonical Left-Side + _MASK Baker + X-Mirror Preview)
# ---------------------------------------------------------------------------


def repair_manifold_bmesh(me: bpy.types.Mesh) -> dict[str, int]:
    """Clean non-manifold edges, degenerate faces, and ensure positive outward volume."""
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=5e-4)
    bmesh.ops.dissolve_degenerate(bm, edges=bm.edges[:], dist=1e-5)

    for _ in range(4):
        wire_edges = [e for e in bm.edges if len(e.link_faces) == 0]
        if wire_edges:
            bmesh.ops.delete(bm, geom=wire_edges, context="EDGES")
        loose_verts = [v for v in bm.verts if len(v.link_edges) == 0]
        if loose_verts:
            bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")
        nm_edges = [e for e in bm.edges if len(e.link_faces) > 2]
        if not nm_edges:
            break
        # Drop smallest-area extra face on non-manifold edge
        extra_faces = set()
        for e in nm_edges:
            fs = sorted(e.link_faces, key=lambda f: f.calc_area(), reverse=True)
            for f in fs[2:]:
                extra_faces.add(f)
        if extra_faces:
            bmesh.ops.delete(bm, geom=list(extra_faces), context="FACES")

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    if all(not e.is_boundary for e in bm.edges) and bm.calc_volume() < 0:
        bmesh.ops.reverse_faces(bm, faces=bm.faces[:])
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])

    nm_remaining = sum(1 for e in bm.edges if len(e.link_faces) > 2)
    bm.to_mesh(me)
    bm.free()
    me.update()
    return {"verts": len(me.vertices), "faces": len(me.polygons), "nonManifoldEdges": nm_remaining}


def align_canonical_left_head_attachment(
    obj: bpy.types.Object,
    kind: str = "horn",
    normalize_size: bool = True,
) -> dict[str, Any]:
    """Align horn or ear as canonical left-side (+X outward) with root pivot seated cleanly at (0,0,0)."""
    if obj is None or obj.type != "MESH":
        raise ValueError("Select a horn or ear MESH.")

    me = obj.data
    repair_manifold_bmesh(me)

    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    xs = [v.co.x for v in bm.verts]
    ys = [v.co.y for v in bm.verts]
    zs = [v.co.z for v in bm.verts]
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    zmin, zmax = min(zs), max(zs)
    dx = max(xmax - xmin, 1e-5)
    dy = max(ymax - ymin, 1e-5)
    dz = max(zmax - zmin, 1e-5)

    # Ensure canonical left-side (+X) orientation: if center of mass is predominantly -X, mirror across X
    cx = sum(xs) / len(xs)
    if cx < -0.01 * dx:
        for v in bm.verts:
            v.co.x = -v.co.x
        bmesh.ops.reverse_faces(bm, faces=bm.faces[:])
        xs = [v.co.x for v in bm.verts]
        xmin, xmax = min(xs), max(xs)

    if kind == "horn":
        cand = [v.co for v in bm.verts if v.co.z <= zmin + 0.14 * dz and v.co.x <= xmin + 0.55 * dx]
        if not cand:
            cand = [v.co for v in bm.verts if v.co.z <= zmin + 0.15 * dz]
        anchor = sum(cand, Vector()) / len(cand)
        anchor.z += 0.035 * dz
        target_dim = 0.14
    else:
        cand = [v.co for v in bm.verts if v.co.x <= xmin + 0.25 * dx and v.co.z <= zmin + 0.55 * dz]
        if not cand:
            cand = [v.co for v in bm.verts if v.co.x <= xmin + 0.25 * dx]
        anchor = sum(cand, Vector()) / len(cand)
        anchor.x += 0.04 * dx
        target_dim = 0.105

    scale_factor = (target_dim / max(dx, dy, dz)) if normalize_size else 1.0
    for v in bm.verts:
        v.co = (v.co - anchor) * scale_factor

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.to_mesh(me)
    bm.free()
    me.update()

    # Ensure clean UV map
    if not me.uv_layers:
        me.uv_layers.new(name="UVMap")

    obj.location = (0.0, 0.0, 0.0)
    obj.rotation_euler = (0.0, 0.0, 0.0)
    obj.scale = (1.0, 1.0, 1.0)
    return {"kind": kind, "scaleFactor": round(scale_factor, 4), "verts": len(me.vertices)}


def toggle_head_attachment_mirror_preview(obj: bpy.types.Object) -> bool:
    """Toggle a live X-Mirror preview modifier for horns & ears."""
    if obj is None or obj.type != "MESH":
        raise ValueError("Select a horn or ear MESH.")
    mod = obj.modifiers.get("InterverseMirrorPreview")
    if mod is not None:
        obj.modifiers.remove(mod)
        return False
    mod = obj.modifiers.new(name="InterverseMirrorPreview", type="MIRROR")
    mod.use_axis[0] = True
    mod.use_axis[1] = False
    mod.use_axis[2] = False
    mod.show_render = False
    return True


def _smooth_bm_field(bm: bmesh.types.BMesh, vals: list[float], passes: int = 2) -> list[float]:
    cur = list(vals)
    for _ in range(passes):
        nxt = list(cur)
        for v in bm.verts:
            nbrs = [e.other_vert(v) for e in v.link_edges]
            if not nbrs:
                continue
            avg = sum(cur[n.index] for n in nbrs) / len(nbrs)
            nxt[v.index] = 0.55 * cur[v.index] + 0.45 * avg
        cur = nxt
    return cur


def bake_head_attachment_mask(
    obj: bpy.types.Object,
    kind: str = "horn",
    apply_preview_tint: bool = True,
) -> dict[str, Any]:
    """Bake `_MASK` FLOAT_COLOR (R=AO, G=tip, B=innerEar) + `Color` AO attribute matching `procedural-head-attachments.ts`."""
    if obj is None or obj.type != "MESH":
        raise ValueError("Select a horn or ear MESH.")

    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    bm.normal_update()

    n_verts = len(bm.verts)
    if n_verts == 0:
        bm.free()
        raise ValueError("Mesh has 0 vertices.")

    ao_raw = [0.85] * n_verts
    tip_raw = [0.0] * n_verts
    inner_raw = [0.0] * n_verts

    max_r = max((v.co.length for v in bm.verts), default=0.1)
    xs = [v.co.x for v in bm.verts]
    zs = [v.co.z for v in bm.verts]
    xmin, xmax = min(xs), max(xs)
    zmin, zmax = min(zs), max(zs)
    dx = max(xmax - xmin, 1e-5)
    dz = max(zmax - zmin, 1e-5)

    for v in bm.verts:
        nbrs = [e.other_vert(v) for e in v.link_edges]
        if nbrs:
            avg_offset = Vector((0.0, 0.0, 0.0))
            for n in nbrs:
                d = n.co - v.co
                ln = d.length
                if ln > 1e-7:
                    avg_offset += d / ln
            avg_offset /= len(nbrs)
            concavity = v.normal.dot(avg_offset)
            ao_val = _clamp(0.86 - concavity * 0.52, 0.56, 1.0)
        else:
            ao_val = 0.85
        ao_raw[v.index] = ao_val
        tip_raw[v.index] = _clamp((v.co.length / max(max_r, 1e-5) - 0.12) / 0.85, 0.0, 1.0)

        if kind == "ear":
            front_facing = _clamp((-v.normal.y - 0.18) / 0.65, 0.0, 1.0)
            dist_ok = _clamp((v.co.length / max(max_r, 1e-5) - 0.14) / 0.18, 0.0, 1.0)
            x_norm = (v.co.x - xmin) / dx
            rim_fade = _clamp(1.0 - abs(x_norm - 0.45) * 1.45, 0.0, 1.0)
            recess_boost = _clamp((0.92 - ao_val) / 0.24, 0.25, 1.0)
            inner_raw[v.index] = _clamp(front_facing * dist_ok * rim_fade * recess_boost, 0.0, 1.0)

    ao = _smooth_bm_field(bm, ao_raw, passes=2)
    tip = _smooth_bm_field(bm, tip_raw, passes=2)
    inner = _smooth_bm_field(bm, inner_raw, passes=4) if kind == "ear" else inner_raw
    if kind == "ear" and max(inner) > 0.05:
        mx_in = max(inner)
        inner = [_clamp(val / mx_in, 0.0, 1.0) for val in inner]
    bm.free()

    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))

    for ca in list(me.color_attributes):
        if ca.name in ("Color", "_MASK", "_mask"):
            me.color_attributes.remove(ca)

    col_attr = me.color_attributes.new(name="Color", type="FLOAT_COLOR", domain="POINT")
    mask_attr = me.color_attributes.new(name="_MASK", type="FLOAT_COLOR", domain="POINT")

    for i in range(len(me.vertices)):
        a, t, inn = ao[i], tip[i], inner[i]
        mask_attr.data[i].color = (a, t, inn, 1.0)
        if apply_preview_tint:
            if kind == "horn":
                c = Vector((0.88, 0.80, 0.67)).lerp(Vector((0.36, 0.27, 0.20)), t * 0.65) * a
            else:
                c = Vector((0.68, 0.48, 0.34)).lerp(Vector((0.28, 0.18, 0.14)), t * 0.45).lerp(Vector((0.93, 0.66, 0.66)), inn * 0.85) * a
            col_attr.data[i].color = (c.x, c.y, c.z, 1.0)
        else:
            col_attr.data[i].color = (a, a, a, 1.0)

    me.color_attributes.active_color = col_attr

    # Assign clean material driven by `Color` vertex color attribute
    me.materials.clear()
    mat = bpy.data.materials.new(name=f"HeadAttachment_{kind}_{obj.name}")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    if bsdf is not None:
        vc = nt.nodes.new("ShaderNodeVertexColor")
        vc.layer_name = "Color"
        nt.links.new(vc.outputs["Color"], bsdf.inputs["Base Color"])
        bsdf.inputs["Roughness"].default_value = 0.42 if kind == "horn" else 0.78
        bsdf.inputs["Metallic"].default_value = 0.0
    me.materials.append(mat)

    return {
        "kind": kind,
        "verts": len(me.vertices),
        "aoRange": [round(min(ao), 3), round(max(ao), 3)],
        "tipRange": [round(min(tip), 3), round(max(tip), 3)],
        "innerRange": [round(min(inner), 3), round(max(inner), 3)],
    }


class INTERVERSE_OT_snap_to_socket(Operator):
    bl_idname = "interverse.snap_to_socket"
    bl_label = "Snap to Socket (Rigid)"
    bl_description = "Set binding to Socket, auto-pivot, and snap accessory onto the selected AvatarSocket empty"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        props = context.scene.interverse_avatar
        try:
            sock = props.target_socket or SLOT_TO_SOCKET.get(props.asset_slot, "hat")
            res = snap_accessory_to_socket(obj, socket_id=sock, center_pivot=True)
            props.asset_binding = "socket"
            self.report({"INFO"}, f"Snapped '{obj.name}' to socket '{res['socket']}' ({res['snappedTo']}).")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_convert_head_skinned(Operator):
    bl_idname = "interverse.convert_head_skinned"
    bl_label = "Convert to Head-Skinned"
    bl_description = "Bind accessory 100% to mixamorig:Head for skinned attachment"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        props = context.scene.interverse_avatar
        try:
            res = convert_accessory_to_head_skinned(obj)
            props.asset_binding = "skinned"
            self.report({"INFO"}, f"Bound '{obj.name}' to {res['bone']} ({res['verts']} verts).")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_align_head_attachment(Operator):
    bl_idname = "interverse.align_head_attachment"
    bl_label = "Canonical Left-Side & Repair"
    bl_description = "Clean manifold topology, orient canonical left-side (+X), and seat root pivot at origin"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        props = context.scene.interverse_avatar
        try:
            res = align_canonical_left_head_attachment(obj, kind=props.head_attachment_kind, normalize_size=True)
            props.asset_category = "head-attachment"
            props.asset_binding = "socket"
            self.report({"INFO"}, f"Aligned {res['kind']} to canonical left-side (scale {res['scaleFactor']}).")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_toggle_mirror_preview(Operator):
    bl_idname = "interverse.toggle_mirror_preview"
    bl_label = "Toggle X-Mirror Preview"
    bl_description = "Add/remove non-destructive X-Mirror modifier to preview paired horns or ears"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        try:
            enabled = toggle_head_attachment_mirror_preview(obj)
            self.report({"INFO"}, f"X-Mirror preview {'enabled' if enabled else 'disabled'}.")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_bake_head_mask(Operator):
    bl_idname = "interverse.bake_head_mask"
    bl_label = "Bake _MASK (AO/Tip/Inner) & Tint"
    bl_description = "Bake _MASK FLOAT_COLOR (AO, tip, innerEar) + Color AO attribute and live preview material"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        props = context.scene.interverse_avatar
        try:
            res = bake_head_attachment_mask(obj, kind=props.head_attachment_kind, apply_preview_tint=True)
            props.asset_category = "head-attachment"
            self.report({"INFO"}, f"Baked _MASK on {res['verts']} verts (AO={res['aoRange']}, tip={res['tipRange']}).")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


CLASSES = (
    INTERVERSE_OT_snap_to_socket,
    INTERVERSE_OT_convert_head_skinned,
    INTERVERSE_OT_align_head_attachment,
    INTERVERSE_OT_toggle_mirror_preview,
    INTERVERSE_OT_bake_head_mask,
)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
