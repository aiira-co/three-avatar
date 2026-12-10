"""Phase 2: Skin-Tight Clothing Conform, Dual-Sex Female<->Male Refit, and Interactive NeDO Cloth Toolkit."""

from __future__ import annotations

import json
import math
import subprocess
import sys
from collections import deque
from pathlib import Path
from typing import Any

import bmesh
import bpy
import numpy as np
from bpy.types import Operator
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from .addon_prefs import resolve_engine_root
from .scene_setup import find_mannequin_in_scene, spawn_mannequin
from .tools_armour import _ensure_armature_binding, _transfer_weights_from_body

WELD_QUANTUM = 1e-5
MIN_TRI_AREA = 1e-9
MAX_ASPECT = 12.0
LINING_OPPOSING_DOT = -0.5
ISLAND_MAX_VERTS = 40
ISLAND_MAX_SHARE = 0.05


def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if v < lo else (hi if v > hi else v)


# ---------------------------------------------------------------------------
# 1. Skin-Tight Dress / Bodysuit Tools
# ---------------------------------------------------------------------------


def conform_skin_tight(
    garment: bpy.types.Object,
    body: bpy.types.Object | None = None,
    rig: bpy.types.Object | None = None,
    clearance_mm: float = 6.5,
    transfer_weights: bool = True,
) -> dict[str, Any]:
    """Conform a tight garment to the mannequin surface at `clearance_mm` (4.4..10.5mm), transfer 4-inf weights, set clothPhysics=False."""
    if garment is None or garment.type != "MESH":
        raise ValueError("Garment must be a MESH object.")
    if body is None or rig is None:
        m_body, m_rig = find_mannequin_in_scene()
        body = body or m_body
        rig = rig or m_rig
    if body is None:
        raise RuntimeError("No mannequin body found. Spawn a Studio Mannequin first.")

    clearance_m = float(clearance_mm) * 0.001
    body.data.calc_loop_triangles()
    b_verts = [body.matrix_world @ v.co for v in body.data.vertices]
    b_tris = [tuple(t.vertices) for t in body.data.loop_triangles]
    bvh = BVHTree.FromPolygons(b_verts, b_tris, all_triangles=True)

    inv_mw = garment.matrix_world.inverted()
    me = garment.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()

    pushed = 0
    pulled = 0
    for v in bm.verts:
        wp = garment.matrix_world @ v.co
        loc, bnorm, _fi, _dist = bvh.find_nearest(wp)
        if loc is None or bnorm is None:
            continue
        n = bnorm.normalized()
        signed = (wp - loc).dot(n)
        if signed < clearance_m:
            # Push penetrating or overly close vertex cleanly to target clearance
            v.co = inv_mw @ (loc + n * clearance_m)
            pushed += 1
        elif signed > clearance_m * 3.0 and signed < 0.045:
            # Gently conform loose skin-tight regions closer to body silhouette
            target = loc + n * (clearance_m + (signed - clearance_m) * 0.35)
            v.co = inv_mw @ target
            pulled += 1

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.to_mesh(me)
    bm.free()
    me.update()

    weighted = 0
    if transfer_weights and rig is not None:
        weighted = _transfer_weights_from_body(
            garment, body, rig, list(range(len(me.vertices))), suppress_arm_bleed=False, smooth_passes=3
        )

    garment["interverseClothPhysics"] = False
    return {
        "pushedVerts": pushed,
        "pulledVerts": pulled,
        "weightedVerts": weighted,
        "clearance_mm": clearance_mm,
        "clothPhysics": False,
    }


def author_tuck_into_boots_morph(
    garment: bpy.types.Object,
    calf_top_z: float = 0.28,
    shrink_ratio: float = 0.84,
) -> dict[str, Any]:
    """Create or update the `TuckIntoBoots` shape key narrowing lower calf/ankle cuffs cleanly into boots."""
    if garment is None or garment.type != "MESH":
        raise ValueError("Garment must be a MESH object.")
    me = garment.data
    if me.shape_keys is None:
        garment.shape_key_add(name="Basis", from_mix=False)
    kb = me.shape_keys.key_blocks.get("TuckIntoBoots")
    if kb is None:
        kb = garment.shape_key_add(name="TuckIntoBoots", from_mix=False)
    basis = me.shape_keys.key_blocks[0]

    # Estimate left/right leg centers below calf_top_z
    left_pts = [basis.data[i].co for i in range(len(me.vertices)) if basis.data[i].co.z < calf_top_z and basis.data[i].co.x >= 0]
    right_pts = [basis.data[i].co for i in range(len(me.vertices)) if basis.data[i].co.z < calf_top_z and basis.data[i].co.x < 0]
    left_cx = sum(p.x for p in left_pts) / len(left_pts) if left_pts else 0.062
    left_cy = sum(p.y for p in left_pts) / len(left_pts) if left_pts else 0.0
    right_cx = sum(p.x for p in right_pts) / len(right_pts) if right_pts else -0.062
    right_cy = sum(p.y for p in right_pts) / len(right_pts) if right_pts else 0.0

    affected = 0
    for i in range(len(me.vertices)):
        co = basis.data[i].co.copy()
        if co.z < calf_top_z:
            t = _clamp((calf_top_z - co.z) / max(calf_top_z - 0.06, 0.05))
            # Smoothstep ease
            t = t * t * (3.0 - 2.0 * t)
            cx = left_cx if co.x >= 0.0 else right_cx
            cy = left_cy if co.x >= 0.0 else right_cy
            s = 1.0 - (1.0 - shrink_ratio) * t
            co.x = cx + (co.x - cx) * s
            co.y = cy + (co.y - cy) * s
            affected += 1
        kb.data[i].co = co

    kb.value = 0.0
    return {"shapeKey": "TuckIntoBoots", "affectedVerts": affected}


def tag_covers_body_regions(garment: bpy.types.Object, regions: list[str]) -> list[str]:
    """Store `coversBody` region tags (`preview.feet`, `region.*`) on the garment object."""
    clean = []
    for r in regions:
        s = r.strip()
        if s and s not in clean:
            clean.append(s)
    garment["interverseCoversBody"] = json.dumps(clean)
    return clean


# ---------------------------------------------------------------------------
# 2. 1-Click Female <-> Male Dual-Sex Refit
# ---------------------------------------------------------------------------


def refit_garment_between_bodies(
    garment: bpy.types.Object,
    source_slug: str = "female",
    target_slug: str = "male",
    clearance_mm: float = 7.5,
    context=None,
) -> dict[str, Any]:
    """Refit a garment from `source_slug` to `target_slug` cleanly inside Blender (proportional morph + clearance + Mixamo weights)."""
    if garment is None or garment.type != "MESH":
        raise ValueError("Select a garment MESH to refit.")

    # Spawn target mannequin alongside or reuse existing
    target_info = spawn_mannequin(slug=target_slug, spawn_sockets=False, context=context)
    target_body: bpy.types.Object = target_info["body"]
    target_rig: bpy.types.Object = target_info["rig"]

    # Find source body if in scene to compute exact per-height-slice proportion ratios
    src_body = None
    for o in bpy.context.scene.objects:
        if o.type == "MESH" and o is not target_body and o.get("interverseBodySlug") == source_slug:
            src_body = o
            break

    # Duplicate garment for target sex so original stays untouched
    refit_me = garment.data.copy()
    refit_me.name = f"{garment.data.name}_{target_slug}"
    refit_obj = bpy.data.objects.new(f"{garment.name}_{target_slug}", refit_me)
    bpy.context.scene.collection.objects.link(refit_obj)
    refit_obj.matrix_world = garment.matrix_world.copy()

    # Copy relevant custom properties
    for k in ("interverseClothPhysics", "interverseCoversBody", "interverseHardwareMaterials"):
        if k in garment:
            refit_obj[k] = garment[k]

    # Compute height-banded X/Y scale factors between source & target bodies (or canonical ratios)
    def _body_slice_radii(bobj: bpy.types.Object, z_lo: float, z_hi: float) -> tuple[float, float, float]:
        pts = [bobj.matrix_world @ v.co for v in bobj.data.vertices if z_lo <= (bobj.matrix_world @ v.co).z <= z_hi]
        if not pts:
            return (0.12, 0.09, (z_lo + z_hi) * 0.5)
        rx = max(abs(p.x) for p in pts)
        ry = (max(p.y for p in pts) - min(p.y for p in pts)) * 0.5
        cy = (max(p.y for p in pts) + min(p.y for p in pts)) * 0.5
        return (max(rx, 0.03), max(ry, 0.03), cy)

    bands = [(0.0, 0.45), (0.45, 0.62), (0.62, 0.82), (0.82, 1.05)]
    if src_body is not None:
        src_stats = [_body_slice_radii(src_body, lo, hi) for lo, hi in bands]
        tgt_stats = [_body_slice_radii(target_body, lo, hi) for lo, hi in bands]
        ratios = [
            (
                _clamp(t[0] / s[0], 0.78, 1.28),
                _clamp(t[1] / s[1], 0.78, 1.28),
                t[2] - s[2],
            )
            for s, t in zip(src_stats, tgt_stats)
        ]
    else:
        # Canonical female -> male / male -> female anatomical ratios
        if source_slug == "female" and target_slug == "male":
            ratios = [(1.04, 1.04, 0.0), (0.98, 1.03, 0.0), (1.12, 1.06, 0.004), (1.06, 1.05, 0.0)]
        elif source_slug == "male" and target_slug == "female":
            ratios = [(0.96, 0.96, 0.0), (1.02, 0.97, 0.0), (0.89, 0.94, -0.004), (0.94, 0.95, 0.0)]
        else:
            ratios = [(1.0, 1.0, 0.0)] * 4

    bm = bmesh.new()
    bm.from_mesh(refit_me)
    bm.verts.ensure_lookup_table()
    for v in bm.verts:
        z = v.co.z
        b_idx = 0
        for idx, (lo, hi) in enumerate(bands):
            if lo <= z <= hi:
                b_idx = idx
                break
        sx, sy, dy = ratios[b_idx]
        v.co.x *= sx
        v.co.y = v.co.y * sy + dy
    bm.to_mesh(refit_me)
    bm.free()
    refit_me.update()

    # Clear skin penetrations & transfer smoothed Mixamo weights on target rig
    conform_res = conform_skin_tight(
        refit_obj,
        body=target_body,
        rig=target_rig,
        clearance_mm=clearance_mm,
        transfer_weights=True,
    )

    return {
        "refitObject": refit_obj,
        "targetBody": target_body,
        "targetRig": target_rig,
        "sourceSlug": source_slug,
        "targetSlug": target_slug,
        "conform": conform_res,
    }


def invoke_fit_posed_clothing_cli(
    garment_glb: Path | str,
    slug: str,
    label: str,
    slot: str,
    bodies: list[str],
    context=None,
) -> dict[str, Any]:
    """Invoke `interverse-engine/scripts/fit-posed-clothing.py` headlessly for full dual-quat unpose batch refit."""
    engine_root = resolve_engine_root(context)
    if engine_root is None:
        raise RuntimeError("Interverse Engine repo not found.")
    script = engine_root / "scripts/fit-posed-clothing.py"
    if not script.is_file():
        raise FileNotFoundError(f"Missing {script}")

    blender_bin = bpy.app.binary_path or "/Applications/Blender.app/Contents/MacOS/Blender"
    cmd = [
        blender_bin,
        "--background",
        "--factory-startup",
        "--python-exit-code",
        "1",
        "--python",
        str(script),
        "--",
        str(Path(garment_glb).resolve()),
        "--slug",
        slug,
        "--label",
        label,
        "--slot",
        slot,
        "--bodies",
        ",".join(bodies),
    ]
    proc = subprocess.run(cmd, cwd=str(engine_root), capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise RuntimeError(f"fit-posed-clothing.py failed (exit {proc.returncode}): {proc.stderr[-500:]}")
    return {"returncode": 0, "stdout": proc.stdout[-1000:], "bodies": bodies}


# ---------------------------------------------------------------------------
# 3. Interactive NeDO Cloth Toolkit (_CLOTH_PIN heatmap + Manifold Sim Cage)
# ---------------------------------------------------------------------------


def _smooth_field(me: bpy.types.Mesh, vals: list[float], passes: int = 2) -> list[float]:
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    cur = list(vals)
    for _ in range(passes):
        nxt = list(cur)
        for v in bm.verts:
            nbrs = [e.other_vert(v).index for e in v.link_edges]
            if not nbrs:
                continue
            avg = sum(cur[idx] for idx in nbrs) / len(nbrs)
            nxt[v.index] = 0.6 * cur[v.index] + 0.4 * avg
        cur = nxt
    bm.free()
    return cur


def compute_cloth_pin_values(
    garment: bpy.types.Object,
    armature: bpy.types.Object | None = None,
    hardware_substrings: list[str] | None = None,
    pin_height_ratio: float = -1.0,
    force_recompute: bool = False,
) -> list[float]:
    """Compute or read `_CLOTH_PIN` float values [0..1] (exact parity with `scripts/prepare-nedo-garment.py`)."""
    me: bpy.types.Mesh = garment.data
    n_verts = len(me.vertices)
    if n_verts == 0:
        raise RuntimeError("Garment mesh has 0 vertices.")

    if not force_recompute:
        for attr_name in ("_CLOTH_PIN", "_cloth_pin"):
            attr = me.attributes.get(attr_name)
            if attr is not None and attr.domain == "POINT" and len(attr.data) == n_verts:
                if attr.data_type == "FLOAT":
                    vals = [_clamp(attr.data[i].value) for i in range(n_verts)]
                    if max(vals) > 0.5 and min(vals) < 0.5:
                        return vals

        nedo_vg = garment.vertex_groups.get("NEDO_PIN")
        if nedo_vg is not None:
            vg_idx = nedo_vg.index
            out = [0.0] * n_verts
            for i, v in enumerate(me.vertices):
                for g in v.groups:
                    if g.group == vg_idx:
                        out[i] = _clamp(g.weight)
                        break
            if max(out) > 0.5 and min(out) < 0.5:
                return out

    zs = [v.co.z for v in me.vertices]
    z_min, z_max = min(zs), max(zs)
    z_span = max(z_max - z_min, 1e-4)

    hips_z = z_min + z_span * 0.65
    spine2_z = z_min + z_span * 0.85
    shoulder_z = z_max - z_span * 0.12
    arm = armature or garment.find_armature()
    if arm is not None and arm.type == "ARMATURE":
        for pb in arm.pose.bones:
            wz = (arm.matrix_world @ pb.head).z
            low = pb.name.lower()
            if "hips" in low:
                hips_z = wz
            elif "spine2" in low:
                spine2_z = wz
            elif "shoulder" in low or "neck" in low:
                shoulder_z = min(shoulder_z, wz) if "neck" in low else wz

    vg_names = {vg.index: vg.name for vg in garment.vertex_groups}
    upper_tokens = ("spine1", "spine2", "neck", "head", "shoulder", "arm", "hand", "clavicle")
    is_cape_like = z_min >= hips_z - 0.12 and z_max >= spine2_z
    is_skirt_like = z_max <= spine2_z + 0.04

    if pin_height_ratio >= 0.0:
        pin_cutoff = z_max - z_span * _clamp(pin_height_ratio, 0.02, 0.9)
    elif is_cape_like:
        pin_cutoff = max(shoulder_z - 0.035, z_max - z_span * 0.24)
    elif is_skirt_like:
        pin_cutoff = max(hips_z + 0.015, z_max - z_span * 0.14)
    else:
        pin_cutoff = max(hips_z + 0.025, z_min + z_span * 0.58)

    band = max(0.035, z_span * 0.08)
    raw_pins = [0.0] * n_verts

    hw_subs = [s.strip().lower() for s in (hardware_substrings or []) if s.strip()]
    hw_mat_indices = {
        idx for idx, mat in enumerate(me.materials) if mat and any(sub in mat.name.lower() for sub in hw_subs)
    }
    hw_verts = [False] * n_verts
    if hw_mat_indices:
        for poly in me.polygons:
            if poly.material_index in hw_mat_indices:
                for vi in poly.vertices:
                    hw_verts[vi] = True

    for i, v in enumerate(me.vertices):
        if hw_verts[i]:
            raw_pins[i] = 1.0
            continue
        height_pin = _clamp((v.co.z - (pin_cutoff - band * 0.5)) / band)
        upper_w = sum(
            g.weight for g in v.groups if any(tok in vg_names.get(g.group, "").lower() for tok in upper_tokens)
        )
        if is_cape_like:
            sleeve_w = sum(
                g.weight
                for g in v.groups
                if any(tok in vg_names.get(g.group, "").lower() for tok in ("neck", "head", "shoulder", "arm", "hand"))
            )
            raw_pins[i] = _clamp(max(height_pin, _clamp((sleeve_w - 0.55) / 0.35)))
        elif is_skirt_like:
            raw_pins[i] = height_pin
        else:
            bone_pin = _clamp((upper_w - 0.55) / 0.35)
            raw_pins[i] = _clamp(max(height_pin, bone_pin))

    smoothed = _smooth_field(me, raw_pins, passes=2)
    out = [_clamp(v) for v in smoothed]
    if max(out) < 0.94:
        top_z = z_max - z_span * 0.08
        for i, v in enumerate(me.vertices):
            if v.co.z >= top_z:
                out[i] = 1.0
    if min(out) >= 0.5:
        bot_z = z_min + z_span * 0.25
        for i, v in enumerate(me.vertices):
            if v.co.z <= bot_z:
                out[i] = 0.0
    return out


def write_cloth_pin_and_heatmap(
    garment: bpy.types.Object,
    pin_values: list[float],
    create_heatmap: bool = True,
) -> dict[str, Any]:
    """Write `_CLOTH_PIN` FLOAT POINT attribute, sync `NEDO_PIN` vertex group, and paint Red=Pinned / Blue=Free heatmap."""
    me = garment.data
    for existing in list(me.attributes):
        if existing.name in ("_CLOTH_PIN", "_cloth_pin"):
            me.attributes.remove(existing)
    attr = me.attributes.new(name="_CLOTH_PIN", type="FLOAT", domain="POINT")
    for i, val in enumerate(pin_values):
        attr.data[i].value = _clamp(val)

    vg = garment.vertex_groups.get("NEDO_PIN") or garment.vertex_groups.new(name="NEDO_PIN")
    for i, val in enumerate(pin_values):
        vg.add([i], _clamp(val), "REPLACE")

    if create_heatmap:
        hm = me.color_attributes.get("_NEDO_HEATMAP")
        if hm is not None:
            me.color_attributes.remove(hm)
        hm = me.color_attributes.new(name="_NEDO_HEATMAP", type="FLOAT_COLOR", domain="POINT")
        for i, val in enumerate(pin_values):
            t = _clamp(val)
            # Red = Pinned (1.0), Blue = Free (0.0)
            hm.data[i].color = (t, 0.15 * (1.0 - abs(2.0 * t - 1.0)), 1.0 - t, 1.0)
        me.color_attributes.active_color = hm

    pinned = sum(1 for v in pin_values if v >= 0.94)
    return {"totalVerts": len(pin_values), "pinnedVerts": pinned, "freeVerts": len(pin_values) - pinned}


def _strip_inner_lining_bmesh(bm: bmesh.types.BMesh, max_dist: float) -> int:
    if max_dist <= 0 or len(bm.faces) < 8:
        return 0
    bm.normal_update()
    bvh = BVHTree.FromBMesh(bm)
    bm.verts.ensure_lookup_table()
    cx = sum(v.co.x for v in bm.verts) / len(bm.verts)
    cy = sum(v.co.y for v in bm.verts) / len(bm.verts)

    lining_faces: list[bmesh.types.BMFace] = []
    for f in bm.faces:
        center = f.calc_center_median()
        n = f.normal
        hit_out = bvh.ray_cast(center + n * 1e-4, n, max_dist)
        if hit_out[0] is None or hit_out[2] is None or hit_out[2] == f.index:
            continue
        other_n = hit_out[1]
        if n.dot(other_n) > LINING_OPPOSING_DOT:
            continue
        inward_dot = (center.x - cx) * n.x + (center.y - cy) * n.y
        if inward_dot < 0.0:
            lining_faces.append(f)

    if not lining_faces or len(bm.faces) - len(lining_faces) < len(bm.faces) * 0.25:
        return 0
    removed = len(lining_faces)
    bmesh.ops.delete(bm, geom=lining_faces, context="FACES")
    loose = [v for v in bm.verts if not v.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="VERTS")
    return removed


def _sanitize_bmesh_manifold(bm: bmesh.types.BMesh, filter_slivers: bool = False) -> None:
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    face_records: list[tuple[float, bmesh.types.BMFace]] = []
    for f in bm.faces:
        if len(f.verts) != 3:
            continue
        a, b, c = f.verts[0], f.verts[1], f.verts[2]
        if a == b or b == c or a == c:
            continue
        area = f.calc_area()
        if area <= MIN_TRI_AREA:
            continue
        if filter_slivers:
            e_lens = [
                (a.co - b.co).length_squared,
                (b.co - c.co).length_squared,
                (c.co - a.co).length_squared,
            ]
            if max(e_lens) > 2.0 * area * MAX_ASPECT:
                continue
        face_records.append((area, f))

    face_records.sort(key=lambda item: item[0], reverse=True)
    edge_counts: dict[tuple[int, int], int] = {}
    face_seen: set[tuple[int, int, int]] = set()
    to_drop: list[bmesh.types.BMFace] = []
    kept: set[bmesh.types.BMFace] = set()

    for _, f in face_records:
        ids = sorted(v.index for v in f.verts)
        fkey = (ids[0], ids[1], ids[2])
        if fkey in face_seen:
            to_drop.append(f)
            continue
        va, vb, vc = f.verts[0].index, f.verts[1].index, f.verts[2].index
        e0 = (va, vb) if va < vb else (vb, va)
        e1 = (vb, vc) if vb < vc else (vc, vb)
        e2 = (vc, va) if vc < va else (va, vc)
        if edge_counts.get(e0, 0) >= 2 or edge_counts.get(e1, 0) >= 2 or edge_counts.get(e2, 0) >= 2:
            to_drop.append(f)
            continue
        face_seen.add(fkey)
        edge_counts[e0] = edge_counts.get(e0, 0) + 1
        edge_counts[e1] = edge_counts.get(e1, 0) + 1
        edge_counts[e2] = edge_counts.get(e2, 0) + 1
        kept.add(f)

    for f in bm.faces:
        if f not in kept and f not in to_drop:
            to_drop.append(f)
    if to_drop:
        bmesh.ops.delete(bm, geom=to_drop, context="FACES")
    loose = [v for v in bm.verts if not v.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="VERTS")
    bm.verts.index_update()
    bm.edges.index_update()
    bm.faces.index_update()
    bm.normal_update()


def bake_nedo_sim_cage(
    garment: bpy.types.Object,
    target_verts: int = 500,
    lining_max_dist: float = 0.008,
    layer_order: int = 0,
    layer_offset: float = 0.0,
    hardware_substrings: list[str] | None = None,
    pin_height_ratio: float = -1.0,
    create_preview_mesh: bool = True,
) -> dict[str, Any]:
    """Bake `_CLOTH_PIN`, strip opposing-normal lining, build manifold sim cage, embed `extras.nedoCloth` v1 JSON."""
    if garment is None or garment.type != "MESH":
        raise ValueError("Garment must be a MESH object.")

    pin_values = compute_cloth_pin_values(
        garment,
        armature=garment.find_armature(),
        hardware_substrings=hardware_substrings,
        pin_height_ratio=pin_height_ratio,
    )
    write_cloth_pin_and_heatmap(garment, pin_values, create_heatmap=True)

    me = garment.data
    n_render = len(me.vertices)
    kd = KDTree(n_render)
    for i, v in enumerate(me.vertices):
        kd.insert(v.co, i)
    kd.balance()

    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=WELD_QUANTUM)
    lining_removed = _strip_inner_lining_bmesh(bm, lining_max_dist)
    _sanitize_bmesh_manifold(bm, filter_slivers=False)

    if len(bm.verts) > target_verts:
        tmp_me = bpy.data.meshes.new("_nedo_tmp_cage")
        bm.to_mesh(tmp_me)
        bm.free()
        tmp_obj = bpy.data.objects.new("_nedo_tmp_cage_obj", tmp_me)
        bpy.context.scene.collection.objects.link(tmp_obj)
        prev_active = bpy.context.view_layer.objects.active
        try:
            ratio = _clamp(target_verts / max(len(tmp_me.vertices), 1), 0.05, 1.0)
            dec = tmp_obj.modifiers.new(name="Decimate", type="DECIMATE")
            dec.decimate_type = "COLLAPSE"
            dec.ratio = ratio
            dec.use_collapse_triangulate = True
            bpy.context.view_layer.objects.active = tmp_obj
            bpy.ops.object.modifier_apply(modifier=dec.name)
            bm = bmesh.new()
            bm.from_mesh(tmp_me)
            bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=WELD_QUANTUM)
            _sanitize_bmesh_manifold(bm, filter_slivers=True)
        finally:
            bpy.data.objects.remove(tmp_obj, do_unlink=True)
            bpy.data.meshes.remove(tmp_me, do_unlink=True)
            if prev_active and prev_active.name in bpy.data.objects:
                bpy.context.view_layer.objects.active = prev_active

    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    sim_verts = len(bm.verts)
    representative = [0] * sim_verts
    pinned = [0] * sim_verts
    for i, v in enumerate(bm.verts):
        _, rep_idx, _ = kd.find(v.co)
        representative[i] = int(rep_idx)
        pinned[i] = 1 if pin_values[rep_idx] >= 0.94 else 0

    # Pin small disconnected trim/hardware islands and any minor component with 0 pinned vertices
    # (exact parity with scripts/prepare-nedo-garment.py L485-511)
    adj: list[list[int]] = [[] for _ in range(sim_verts)]
    for e in bm.edges:
        a, b = e.verts[0].index, e.verts[1].index
        adj[a].append(b)
        adj[b].append(a)
    seen = [False] * sim_verts
    comps: list[list[int]] = []
    for i in range(sim_verts):
        if seen[i]:
            continue
        comp: list[int] = []
        q = deque([i])
        seen[i] = True
        while q:
            u = q.popleft()
            comp.append(u)
            for nxt in adj[u]:
                if not seen[nxt]:
                    seen[nxt] = True
                    q.append(nxt)
        comps.append(comp)
    max_comp = max((len(c) for c in comps), default=0)
    island_limit = max(ISLAND_MAX_VERTS, round(sim_verts * ISLAND_MAX_SHARE))
    for comp in comps:
        if len(comp) < max_comp and (len(comp) <= island_limit or not any(pinned[idx] for idx in comp)):
            for idx in comp:
                pinned[idx] = 1

    # Ensure both pinned and free exist
    if sum(pinned) == 0 and sim_verts >= 2:
        top_i = max(range(sim_verts), key=lambda idx: bm.verts[idx].co.z)
        pinned[top_i] = 1
    if sum(pinned) == sim_verts and sim_verts >= 2:
        bot_i = min(range(sim_verts), key=lambda idx: bm.verts[idx].co.z)
        pinned[bot_i] = 0

    if layer_offset > 0.0:
        for i, v in enumerate(bm.verts):
            if not pinned[i] and v.normal.length > 1e-6:
                v.co += v.normal.normalized() * layer_offset

    # Convert Blender Z-up -> glTF Y-up (x, z, -y)
    positions: list[float] = []
    for v in bm.verts:
        positions.extend([round(v.co.x, 5), round(v.co.z, 5), round(-v.co.y, 5)])
    triangles: list[int] = []
    for f in bm.faces:
        if len(f.verts) == 3:
            triangles.extend([f.verts[0].index, f.verts[1].index, f.verts[2].index])

    # Optional wireframe preview mesh in viewport
    preview_obj = None
    if create_preview_mesh:
        prev_name = f"_NeDO_SimCage_{garment.name}"
        old = bpy.data.objects.get(prev_name)
        if old is not None:
            bpy.data.objects.remove(old, do_unlink=True)
        p_me = bpy.data.meshes.new(prev_name)
        bm.to_mesh(p_me)
        preview_obj = bpy.data.objects.new(prev_name, p_me)
        bpy.context.scene.collection.objects.link(preview_obj)
        preview_obj.matrix_world = garment.matrix_world.copy()
        preview_obj.display_type = "WIRE"
        preview_obj.hide_render = True
        preview_obj["interverseRole"] = "nedo_cage_preview"

    bm.free()

    payload = {
        "version": 1,
        "layerOrder": int(layer_order),
        "layerOffset": round(float(layer_offset), 5),
        "liningFacesRemoved": int(lining_removed),
        "positions": positions,
        "triangles": triangles,
        "pinned": pinned,
        "representative": representative,
    }
    garment["nedoCloth"] = json.dumps(payload, separators=(",", ":"))
    garment["interverseClothPhysics"] = True

    return {
        "payload": payload,
        "simVerts": sim_verts,
        "simTris": len(triangles) // 3,
        "pinnedVerts": sum(pinned),
        "liningFacesRemoved": lining_removed,
        "previewObject": preview_obj,
    }


class INTERVERSE_OT_conform_skin_tight(Operator):
    bl_idname = "interverse.conform_skin_tight"
    bl_label = "Conform Skin-Tight & Skin"
    bl_description = "Shrinkwrap/conform garment to body clearance (4.4..10.5mm), transfer 4-inf Mixamo weights, and disable clothPhysics"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        props = context.scene.interverse_avatar
        try:
            res = conform_skin_tight(obj, clearance_mm=props.clothing_clearance_mm, transfer_weights=True)
            props.cloth_physics_enabled = False
            props.nedo_enabled = False
            self.report(
                {"INFO"},
                f"Conformed ({res['clearance_mm']:.1f}mm): pushed={res['pushedVerts']}, weighted={res['weightedVerts']} verts.",
            )
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_author_tuck_boots(Operator):
    bl_idname = "interverse.author_tuck_boots"
    bl_label = "Author TuckIntoBoots Morph"
    bl_description = "Generate TuckIntoBoots shape key narrowing lower calf/ankle cuffs for footwear compatibility"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        try:
            res = author_tuck_into_boots_morph(obj)
            self.report({"INFO"}, f"Authored '{res['shapeKey']}' morph ({res['affectedVerts']} lower-leg verts).")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_refit_dual_sex(Operator):
    bl_idname = "interverse.refit_dual_sex"
    bl_label = "Refit Female <-> Male"
    bl_description = "Duplicate & refit active garment to the opposite Studio body with clearance and Mixamo weights"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        props = context.scene.interverse_avatar
        try:
            res = refit_garment_between_bodies(
                obj,
                source_slug=props.refit_source_sex,
                target_slug=props.refit_target_sex,
                clearance_mm=props.clothing_clearance_mm,
                context=context,
            )
            self.report(
                {"INFO"},
                f"Refitted '{obj.name}' ({res['sourceSlug']} -> {res['targetSlug']}): created '{res['refitObject'].name}'.",
            )
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_nedo_init_pins(Operator):
    bl_idname = "interverse.nedo_init_pins"
    bl_label = "Init / Preview _CLOTH_PIN Heatmap"
    bl_description = "Initialize _CLOTH_PIN & NEDO_PIN vertex group with Red=Pinned / Blue=Free viewport heatmap"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        props = context.scene.interverse_avatar
        try:
            hw = [s.strip() for s in props.armour_hardware_materials.split(",") if s.strip()]
            pins = compute_cloth_pin_values(
                obj,
                hardware_substrings=hw,
                pin_height_ratio=props.nedo_pin_height_ratio,
                force_recompute=True,
            )
            stats = write_cloth_pin_and_heatmap(obj, pins, create_heatmap=True)
            props.cloth_physics_enabled = True
            props.nedo_enabled = True
            # Switch active 3D viewport to Attribute color display if GUI is open
            for area in context.screen.areas if context.screen else []:
                if area.type == "VIEW_3D":
                    for space in area.spaces:
                        if space.type == "VIEW_3D":
                            space.shading.color_type = "VERTEX"
            self.report({"INFO"}, f"Pinned {stats['pinnedVerts']}/{stats['totalVerts']} verts (Red=Pin, Blue=Free).")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_nedo_bake_cage(Operator):
    bl_idname = "interverse.nedo_bake_cage"
    bl_label = "Bake NeDO Manifold Sim Cage"
    bl_description = "Strip opposing inner lining, decimate manifold sim cage, preview wireframe, and embed extras.nedoCloth v1"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        props = context.scene.interverse_avatar
        try:
            hw = [s.strip() for s in props.armour_hardware_materials.split(",") if s.strip()]
            res = bake_nedo_sim_cage(
                obj,
                target_verts=props.nedo_target_verts,
                lining_max_dist=props.nedo_lining_max_dist,
                layer_order=props.nedo_layer_order,
                layer_offset=props.nedo_layer_offset,
                hardware_substrings=hw,
                pin_height_ratio=props.nedo_pin_height_ratio,
                create_preview_mesh=True,
            )
            props.cloth_physics_enabled = True
            props.nedo_enabled = True
            self.report(
                {"INFO"},
                f"Baked NeDO cage: {res['simVerts']}v/{res['simTris']}f (pinned={res['pinnedVerts']}, -lining={res['liningFacesRemoved']}).",
            )
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


CLASSES = (
    INTERVERSE_OT_conform_skin_tight,
    INTERVERSE_OT_author_tuck_boots,
    INTERVERSE_OT_refit_dual_sex,
    INTERVERSE_OT_nedo_init_pins,
    INTERVERSE_OT_nedo_bake_cage,
)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
