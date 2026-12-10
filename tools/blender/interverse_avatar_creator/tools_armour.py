"""Phase 2: Custom Armour Toolkit — Rigid Plate single-bone centroid lock, Semi-Rigid arm-bleed suppression, clearance inflation, and hybrid hardware pinning."""

from __future__ import annotations

from collections import deque
from typing import Any

import bmesh
import bpy
from bpy.types import Operator
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .constants import DEFAULT_SLOT_LAYER_RANK
from .scene_setup import find_mannequin_in_scene


ARM_BONE_TOKENS = ("leftarm", "rightarm", "leftforearm", "rightforearm", "lefthand", "righthand")


def _connected_islands(me: bpy.types.Mesh, vertex_subset: set[int] | None = None) -> list[list[int]]:
    n = len(me.vertices)
    allowed = vertex_subset if vertex_subset is not None else set(range(n))
    adj: dict[int, list[int]] = {i: [] for i in allowed}
    for e in me.edges:
        a, b = e.vertices[0], e.vertices[1]
        if a in allowed and b in allowed:
            adj[a].append(b)
            adj[b].append(a)
    seen: set[int] = set()
    islands: list[list[int]] = []
    for vi in allowed:
        if vi in seen:
            continue
        comp: list[int] = []
        q = deque([vi])
        seen.add(vi)
        while q:
            u = q.popleft()
            comp.append(u)
            for nxt in adj[u]:
                if nxt not in seen:
                    seen.add(nxt)
                    q.append(nxt)
        islands.append(comp)
    return islands


def _selected_or_all_verts(obj: bpy.types.Object) -> set[int]:
    me = obj.data
    if obj.mode == "EDIT":
        bm = bmesh.from_edit_mesh(me)
        sel = {v.index for v in bm.verts if v.select}
        if sel:
            return sel
    sel_obj = {v.index for v in me.vertices if v.select}
    return sel_obj if sel_obj else set(range(len(me.vertices)))


def _ensure_armature_binding(obj: bpy.types.Object, rig: bpy.types.Object) -> None:
    if obj.parent != rig:
        mw = obj.matrix_world.copy()
        obj.parent = rig
        obj.matrix_world = mw
    has_mod = any(m.type == "ARMATURE" and m.object == rig for m in obj.modifiers)
    if not has_mod:
        mod = obj.modifiers.new(name="Armature", type="ARMATURE")
        mod.object = rig


def _clear_bone_weights(obj: bpy.types.Object, vert_indices: list[int], bone_names: set[str]) -> None:
    for vg in obj.vertex_groups:
        if vg.name in bone_names:
            vg.remove(vert_indices)


def _transfer_weights_from_body(
    garment: bpy.types.Object,
    body: bpy.types.Object,
    rig: bpy.types.Object,
    vert_indices: list[int],
    suppress_arm_bleed: bool = False,
    smooth_passes: int = 2,
) -> int:
    """Transfer nearest-surface Mixamo weights from body onto garment vertices, <=4 normalized."""
    _ensure_armature_binding(garment, rig)
    bone_names = {b.name for b in rig.data.bones}
    body_vg_names = {vg.index: vg.name for vg in body.vertex_groups if vg.name in bone_names}

    # Build BVH of body triangles in world space
    body.data.calc_loop_triangles()
    b_verts = [body.matrix_world @ v.co for v in body.data.vertices]
    b_tris = [tuple(t.vertices) for t in body.data.loop_triangles]
    bvh = BVHTree.FromPolygons(b_verts, b_tris, all_triangles=True)

    # Pre-index body vertex bone weights
    body_weights: list[dict[str, float]] = []
    for v in body.data.vertices:
        wmap: dict[str, float] = {}
        for g in v.groups:
            bname = body_vg_names.get(g.group)
            if bname and g.weight > 1e-6:
                wmap[bname] = g.weight
        body_weights.append(wmap)

    garment_weights: dict[int, dict[str, float]] = {}
    for vi in vert_indices:
        wp = garment.matrix_world @ garment.data.vertices[vi].co
        loc, _norm, face_idx, _dist = bvh.find_nearest(wp)
        wmap: dict[str, float] = {}
        if face_idx is not None:
            tri_vs = b_tris[face_idx]
            # Inverse-distance weighted blend of the 3 triangle vertices
            inv_d = []
            for bvi in tri_vs:
                d = (b_verts[bvi] - (loc or wp)).length
                inv_d.append(1.0 / max(d, 1e-5))
            s_inv = sum(inv_d)
            for bvi, iw in zip(tri_vs, inv_d):
                f = iw / s_inv
                for bn, bw in body_weights[bvi].items():
                    wmap[bn] = wmap.get(bn, 0.0) + bw * f

        if suppress_arm_bleed:
            filtered = {bn: w for bn, w in wmap.items() if not any(tok in bn.lower() for tok in ARM_BONE_TOKENS)}
            if filtered:
                wmap = filtered

        if not wmap:
            # Fallback to nearest bone midpoint
            best_b = min(
                rig.data.bones,
                key=lambda b: (wp - (rig.matrix_world @ ((b.head_local + b.tail_local) * 0.5))).length_squared,
            )
            wmap = {best_b.name: 1.0}
        garment_weights[vi] = wmap

    # Optional Laplacian smoothing over garment adjacency
    if smooth_passes > 0 and len(vert_indices) > 2:
        vset = set(vert_indices)
        adj: dict[int, list[int]] = {vi: [] for vi in vset}
        for e in garment.data.edges:
            a, b = e.vertices[0], e.vertices[1]
            if a in vset and b in vset:
                adj[a].append(b)
                adj[b].append(a)
        for _ in range(smooth_passes):
            nxt: dict[int, dict[str, float]] = {}
            for vi in vert_indices:
                nbrs = adj[vi]
                if not nbrs:
                    nxt[vi] = dict(garment_weights[vi])
                    continue
                acc: dict[str, float] = {}
                for bn, w in garment_weights[vi].items():
                    acc[bn] = w * 0.6
                share = 0.4 / len(nbrs)
                for nb in nbrs:
                    for bn, w in garment_weights[nb].items():
                        acc[bn] = acc.get(bn, 0.0) + w * share
                nxt[vi] = acc
            garment_weights = nxt

    # Write top-4 normalized weights into vertex groups
    _clear_bone_weights(garment, vert_indices, bone_names)
    for vi, wmap in garment_weights.items():
        top4 = sorted(wmap.items(), key=lambda kv: kv[1], reverse=True)[:4]
        total = sum(w for _, w in top4)
        if total <= 1e-8:
            continue
        for bname, w in top4:
            vg = garment.vertex_groups.get(bname) or garment.vertex_groups.new(name=bname)
            vg.add([vi], w / total, "REPLACE")

    return len(vert_indices)


def tag_armour_zone(
    obj: bpy.types.Object,
    mode: str = "RIGID_PLATE",
    body: bpy.types.Object | None = None,
    rig: bpy.types.Object | None = None,
    vertex_subset: set[int] | None = None,
) -> dict[str, Any]:
    """Skin selected/all armour islands as RIGID_PLATE (single-bone centroid lock), SEMI_RIGID, or FLEXIBLE."""
    if obj is None or obj.type != "MESH":
        raise ValueError("Active object must be a MESH.")

    if body is None or rig is None:
        m_body, m_rig = find_mannequin_in_scene()
        body = body or m_body
        rig = rig or obj.find_armature() or m_rig
    if rig is None:
        raise RuntimeError("No Mixamo armature found. Spawn a Studio Mannequin first.")

    was_edit = obj.mode == "EDIT"
    verts_set = vertex_subset if vertex_subset is not None else _selected_or_all_verts(obj)
    if was_edit:
        bpy.ops.object.mode_set(mode="OBJECT")

    _ensure_armature_binding(obj, rig)
    bone_names = {b.name for b in rig.data.bones}
    islands = _connected_islands(obj.data, verts_set)
    assignments: list[dict[str, Any]] = []

    if mode == "RIGID_PLATE":
        # Lock every vertex of each connected island 100% to the single bone closest to its centroid -> zero shear!
        bone_mids = {
            b.name: rig.matrix_world @ ((b.head_local + b.tail_local) * 0.5)
            for b in rig.data.bones
            if not any(tok in b.name.lower() for tok in ("thumb", "index", "middle", "ring", "pinky", "eye", "end"))
        }
        rigid_vg = obj.vertex_groups.get("ARMOUR_RIGID_PLATE") or obj.vertex_groups.new(name="ARMOUR_RIGID_PLATE")

        for island in islands:
            centroid = sum((obj.matrix_world @ obj.data.vertices[vi].co for vi in island), Vector()) / max(len(island), 1)
            best_bone = min(bone_mids.items(), key=lambda kv: (centroid - kv[1]).length_squared)[0]
            _clear_bone_weights(obj, island, bone_names)
            vg = obj.vertex_groups.get(best_bone) or obj.vertex_groups.new(name=best_bone)
            vg.add(island, 1.0, "REPLACE")
            rigid_vg.add(island, 1.0, "REPLACE")
            assignments.append({"bone": best_bone, "verts": len(island)})
    elif mode == "SEMI_RIGID":
        if body is None:
            raise RuntimeError("Semi-Rigid transfer requires a mannequin body mesh in the scene.")
        n_v = _transfer_weights_from_body(obj, body, rig, list(verts_set), suppress_arm_bleed=True, smooth_passes=3)
        assignments.append({"mode": "SEMI_RIGID", "verts": n_v})
    else:
        if body is None:
            raise RuntimeError("Flexible weight transfer requires a mannequin body mesh in the scene.")
        n_v = _transfer_weights_from_body(obj, body, rig, list(verts_set), suppress_arm_bleed=False, smooth_passes=2)
        assignments.append({"mode": "FLEXIBLE", "verts": n_v})

    obj["interverseClothPhysics"] = False
    if was_edit:
        bpy.ops.object.mode_set(mode="EDIT")

    return {"mode": mode, "islands": len(islands), "assignments": assignments}


def inflate_armour_clearance(
    obj: bpy.types.Object,
    clearance_mm: float = 9.5,
    body: bpy.types.Object | None = None,
) -> dict[str, Any]:
    """Inflate armour vertices outward along normals (or push out to >= clearance_mm from body)."""
    if obj is None or obj.type != "MESH":
        raise ValueError("Active object must be a MESH.")
    clearance_m = float(clearance_mm) * 0.001
    if clearance_m <= 0.0:
        return {"moved": 0, "clearance_mm": 0.0}

    if body is None:
        body, _ = find_mannequin_in_scene()

    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bm.normal_update()

    moved = 0
    if body is not None and body.type == "MESH" and body is not obj:
        body.data.calc_loop_triangles()
        b_verts = [body.matrix_world @ v.co for v in body.data.vertices]
        b_tris = [tuple(t.vertices) for t in body.data.loop_triangles]
        bvh = BVHTree.FromPolygons(b_verts, b_tris, all_triangles=True)
        inv_mw = obj.matrix_world.inverted()
        for v in bm.verts:
            wp = obj.matrix_world @ v.co
            loc, bnorm, _fi, dist = bvh.find_nearest(wp)
            if loc is None or bnorm is None:
                continue
            signed = (wp - loc).dot(bnorm)
            if signed < clearance_m:
                push = clearance_m - signed
                new_wp = wp + bnorm.normalized() * push
                v.co = inv_mw @ new_wp
                moved += 1
    else:
        for v in bm.verts:
            if v.normal.length > 1e-6:
                v.co += v.normal.normalized() * clearance_m
                moved += 1

    bm.normal_update()
    bm.to_mesh(me)
    bm.free()
    me.update()
    return {"moved": moved, "clearance_mm": clearance_mm}


def tag_hybrid_plate_hardware(
    obj: bpy.types.Object,
    hardware_materials: list[str] | None = None,
) -> dict[str, Any]:
    """Set _CLOTH_PIN = 1.0 on rigid plate / hardware material vertices and store hardwareMaterials metadata."""
    if obj is None or obj.type != "MESH":
        raise ValueError("Active object must be a MESH.")

    me = obj.data
    n_verts = len(me.vertices)
    substrings = [s.strip().lower() for s in (hardware_materials or ["metal", "plate", "buckle", "armor", "hardware"]) if s.strip()]

    # Preserve existing _CLOTH_PIN values where present, else start at 0.0
    existing = me.attributes.get("_CLOTH_PIN")
    pins = [
        float(existing.data[i].value) if (existing and existing.data_type == "FLOAT" and len(existing.data) == n_verts) else 0.0
        for i in range(n_verts)
    ]

    pinned_count = 0
    # 1. Vertices in ARMOUR_RIGID_PLATE vertex group
    rigid_vg = obj.vertex_groups.get("ARMOUR_RIGID_PLATE")
    if rigid_vg is not None:
        ridx = rigid_vg.index
        for i, v in enumerate(me.vertices):
            if any(g.group == ridx and g.weight > 0.5 for g in v.groups):
                pins[i] = 1.0

    # 2. Vertices belonging to hardware material slots
    matched_mats: list[str] = []
    hw_mat_indices: set[int] = set()
    for idx, mat in enumerate(me.materials):
        if mat and any(sub in mat.name.lower() for sub in substrings):
            hw_mat_indices.add(idx)
            matched_mats.append(mat.name)
    if hw_mat_indices:
        for poly in me.polygons:
            if poly.material_index in hw_mat_indices:
                for vi in poly.vertices:
                    pins[vi] = 1.0

    for attr in list(me.attributes):
        if attr.name in ("_CLOTH_PIN", "_cloth_pin"):
            me.attributes.remove(attr)
    pin_attr = me.attributes.new(name="_CLOTH_PIN", type="FLOAT", domain="POINT")
    for i, val in enumerate(pins):
        pin_attr.data[i].value = val
        if val >= 0.94:
            pinned_count += 1

    # Also mirror into NEDO_PIN vertex group for artist weight painting
    vg = obj.vertex_groups.get("NEDO_PIN") or obj.vertex_groups.new(name="NEDO_PIN")
    for i, val in enumerate(pins):
        vg.add([i], val, "REPLACE")

    hw_list = matched_mats if matched_mats else substrings
    obj["interverseHardwareMaterials"] = ",".join(hw_list)
    return {"pinnedVerts": pinned_count, "totalVerts": n_verts, "hardwareMaterials": hw_list}


class INTERVERSE_OT_armour_skin_zone(Operator):
    bl_idname = "interverse.armour_skin_zone"
    bl_label = "Skin Armour Zone"
    bl_description = "Skin selected faces/islands as Rigid Plate (single-bone zero-shear), Semi-Rigid, or Flexible Under-Layer"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        props = context.scene.interverse_avatar
        try:
            res = tag_armour_zone(obj, mode=props.armour_zone_mode)
            if props.asset_slot not in ("upper.armor", "lower.outer", "waist", "hands", "neck"):
                props.asset_slot = "upper.armor"
                props.layer_rank = DEFAULT_SLOT_LAYER_RANK["upper.armor"]
            props.cloth_physics_enabled = False
            self.report({"INFO"}, f"Armour skinned ({res['mode']}) across {res['islands']} island(s).")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_armour_inflate_clearance(Operator):
    bl_idname = "interverse.armour_inflate_clearance"
    bl_label = "Inflate Outer Clearance"
    bl_description = "Push armour surface outward to achieve outer-layer clearance (+7..13.5mm) over base clothing"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        props = context.scene.interverse_avatar
        try:
            res = inflate_armour_clearance(obj, clearance_mm=props.armour_clearance_mm)
            self.report({"INFO"}, f"Inflated {res['moved']} verts to {res['clearance_mm']:.1f}mm clearance.")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_armour_tag_hardware(Operator):
    bl_idname = "interverse.armour_tag_hardware"
    bl_label = "Pin Plates & Tag Hardware"
    bl_description = "Write _CLOTH_PIN = 1.0 on rigid plates/hardware materials for hybrid plate+cloth armours"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        props = context.scene.interverse_avatar
        try:
            hw = [s.strip() for s in props.armour_hardware_materials.split(",") if s.strip()]
            res = tag_hybrid_plate_hardware(obj, hardware_materials=hw)
            self.report({"INFO"}, f"Pinned {res['pinnedVerts']}/{res['totalVerts']} rigid hardware verts.")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


CLASSES = (
    INTERVERSE_OT_armour_skin_zone,
    INTERVERSE_OT_armour_inflate_clearance,
    INTERVERSE_OT_armour_tag_hardware,
)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
