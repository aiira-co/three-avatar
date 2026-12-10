"""Phase 1: Mannequin Spawner (catalog/packs + 11+ Socket Empties) and Live Pose QA Switcher."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import bmesh
import bpy
from bpy.types import Operator
from mathutils import Euler, Matrix, Quaternion, Vector

from .addon_prefs import resolve_avatar_assets_dir, resolve_catalog_path, resolve_packs_dir
from .constants import (
    CANONICAL_SOCKETS,
    POSE_QA_PRESETS,
    REQUIRED_MIXAMO_BONES,
    SOCKET_BONE_TO_MIXAMO,
)


def _get_or_create_collection(name: str) -> bpy.types.Collection:
    coll = bpy.data.collections.get(name)
    if coll is None:
        coll = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(coll)
    return coll


def _link_exclusively(obj: bpy.types.Object, coll: bpy.types.Collection) -> None:
    for existing in list(obj.users_collection):
        existing.objects.unlink(obj)
    coll.objects.link(obj)


def _find_body_entry(slug: str, context=None) -> tuple[dict[str, Any] | None, Path | None]:
    """Locate a body definition & GLB path across rigged/catalog.json and packs/*/manifest.json."""
    assets_dir = resolve_avatar_assets_dir(context)
    if assets_dir is None:
        return None, None

    # 1. Check drop-in packs first so custom bodies can override/extend
    packs_dir = resolve_packs_dir(context)
    if packs_dir is not None and packs_dir.is_dir():
        idx_path = packs_dir / "index.json"
        pack_manifests: list[Path] = []
        if idx_path.is_file():
            try:
                idx = json.loads(idx_path.read_text(encoding="utf-8"))
                for p in idx.get("packs", []):
                    m = p.get("manifest")
                    if m:
                        cand = packs_dir / m if not Path(m).is_absolute() else Path(m)
                        if not cand.is_file():
                            cand = assets_dir / m
                        if cand.is_file():
                            pack_manifests.append(cand)
            except Exception:
                pass
        for manifest_path in pack_manifests:
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                for body in manifest.get("bodies", []):
                    if body.get("slug") == slug or body.get("id") == slug:
                        rel = body.get("file", "")
                        cand = manifest_path.parent / rel
                        if not cand.is_file():
                            cand = assets_dir / rel
                        if cand.is_file():
                            return body, cand
            except Exception:
                continue

    # 2. Check rigged/catalog.json
    cat_path = resolve_catalog_path(context)
    if cat_path is not None:
        try:
            catalog = json.loads(cat_path.read_text(encoding="utf-8"))
            # Prefer studio=True bodies first
            bodies = sorted(catalog.get("bodies", []), key=lambda b: int(bool(b.get("studio"))), reverse=True)
            for body in bodies:
                if body.get("slug") == slug or body.get("id") == slug:
                    rel = body.get("file", "")
                    cand = assets_dir / rel
                    if cand.is_file():
                        return body, cand
        except Exception:
            pass

    # 3. Direct fallback path
    direct = assets_dir / f"rigged/studio-{slug}-body-v1.glb"
    if direct.is_file():
        return {"slug": slug, "file": f"rigged/studio-{slug}-body-v1.glb", "sockets": []}, direct

    return None, None


def _synthesize_fallback_mannequin(slug: str) -> tuple[bpy.types.Object, bpy.types.Object]:
    """Create a clean 1.0m A-pose Mixamo 22-bone fallback mannequin for offline/standalone use."""
    arm_data = bpy.data.armatures.new(f"AvatarArmature_{slug}")
    rig = bpy.data.objects.new(f"AvatarArmature", arm_data)
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")

    # Canonical 1.0 m Mixamo A-pose bone heads/tails in Blender Z-up space
    bone_defs: list[tuple[str, str | None, tuple[float, float, float], tuple[float, float, float]]] = [
        ("mixamorig:Hips", None, (0.0, 0.0, 0.54), (0.0, 0.0, 0.60)),
        ("mixamorig:Spine", "mixamorig:Hips", (0.0, 0.0, 0.60), (0.0, 0.0, 0.67)),
        ("mixamorig:Spine1", "mixamorig:Spine", (0.0, 0.0, 0.67), (0.0, 0.0, 0.74)),
        ("mixamorig:Spine2", "mixamorig:Spine1", (0.0, 0.0, 0.74), (0.0, 0.0, 0.81)),
        ("mixamorig:Neck", "mixamorig:Spine2", (0.0, 0.0, 0.81), (0.0, 0.0, 0.85)),
        ("mixamorig:Head", "mixamorig:Neck", (0.0, 0.0, 0.85), (0.0, 0.0, 0.99)),
        ("mixamorig:LeftShoulder", "mixamorig:Spine2", (0.03, 0.0, 0.79), (0.09, 0.0, 0.78)),
        ("mixamorig:LeftArm", "mixamorig:LeftShoulder", (0.09, 0.0, 0.78), (0.16, 0.0, 0.65)),
        ("mixamorig:LeftForeArm", "mixamorig:LeftArm", (0.16, 0.0, 0.65), (0.22, 0.0, 0.54)),
        ("mixamorig:LeftHand", "mixamorig:LeftForeArm", (0.22, 0.0, 0.54), (0.25, 0.0, 0.48)),
        ("mixamorig:RightShoulder", "mixamorig:Spine2", (-0.03, 0.0, 0.79), (-0.09, 0.0, 0.78)),
        ("mixamorig:RightArm", "mixamorig:RightShoulder", (-0.09, 0.0, 0.78), (-0.16, 0.0, 0.65)),
        ("mixamorig:RightForeArm", "mixamorig:RightArm", (-0.16, 0.0, 0.65), (-0.22, 0.0, 0.54)),
        ("mixamorig:RightHand", "mixamorig:RightForeArm", (-0.22, 0.0, 0.54), (-0.25, 0.0, 0.48)),
        ("mixamorig:LeftUpLeg", "mixamorig:Hips", (0.06, 0.0, 0.53), (0.065, 0.0, 0.30)),
        ("mixamorig:LeftLeg", "mixamorig:LeftUpLeg", (0.065, 0.0, 0.30), (0.062, 0.0, 0.08)),
        ("mixamorig:LeftFoot", "mixamorig:LeftLeg", (0.062, 0.0, 0.08), (0.062, -0.05, 0.02)),
        ("mixamorig:LeftToeBase", "mixamorig:LeftFoot", (0.062, -0.05, 0.02), (0.062, -0.09, 0.01)),
        ("mixamorig:RightUpLeg", "mixamorig:Hips", (-0.06, 0.0, 0.53), (-0.065, 0.0, 0.30)),
        ("mixamorig:RightLeg", "mixamorig:RightUpLeg", (-0.065, 0.0, 0.30), (-0.062, 0.0, 0.08)),
        ("mixamorig:RightFoot", "mixamorig:RightLeg", (-0.062, 0.0, 0.08), (-0.062, -0.05, 0.02)),
        ("mixamorig:RightToeBase", "mixamorig:RightFoot", (-0.062, -0.05, 0.02), (-0.062, -0.09, 0.01)),
    ]
    ebones: dict[str, bpy.types.EditBone] = {}
    for bname, parent_name, head, tail in bone_defs:
        eb = arm_data.edit_bones.new(bname)
        eb.head = Vector(head)
        eb.tail = Vector(tail)
        if parent_name and parent_name in ebones:
            eb.parent = ebones[parent_name]
        ebones[bname] = eb
    bpy.ops.object.mode_set(mode="OBJECT")

    # Build a clean 1.0 m stylized body shell mesh
    bm = bmesh.new()
    # Torso capsule
    bmesh.ops.create_uvsphere(bm, u_segments=16, v_segments=12, radius=0.085, matrix=Matrix.Translation((0, 0, 0.905)) @ Matrix.Diagonal((0.92, 1.02, 1.12, 1.0)))
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=20,
        radius1=0.105,
        radius2=0.115,
        depth=0.30,
        matrix=Matrix.Translation((0, 0, 0.67)),
    )
    for sign in (1.0, -1.0):
        bmesh.ops.create_cone(
            bm,
            cap_ends=True,
            cap_tris=False,
            segments=12,
            radius1=0.032,
            radius2=0.048,
            depth=0.46,
            matrix=Matrix.Translation((sign * 0.062, 0.0, 0.27)),
        )
        bmesh.ops.create_cone(
            bm,
            cap_ends=True,
            cap_tris=False,
            segments=10,
            radius1=0.022,
            radius2=0.032,
            depth=0.28,
            matrix=Matrix.Translation((sign * 0.16, 0.0, 0.65)) @ Matrix.Rotation(sign * math.radians(28), 4, "Y"),
        )
        bmesh.ops.create_cube(
            bm,
            size=0.06,
            matrix=Matrix.Translation((sign * 0.062, -0.02, 0.03)) @ Matrix.Diagonal((0.9, 1.8, 0.9, 1.0)),
        )
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])

    me = bpy.data.meshes.new("AvatarBody")
    bm.to_mesh(me)
    bm.free()
    me.uv_layers.new(name="UVMap")

    mat = bpy.data.materials.new("AvatarSourceSurface")
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (0.76, 0.56, 0.44, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.65
    me.materials.append(mat)

    body = bpy.data.objects.new("AvatarBody", me)
    bpy.context.scene.collection.objects.link(body)
    body.parent = rig
    mod = body.modifiers.new(name="Armature", type="ARMATURE")
    mod.object = rig

    # Nearest-bone single weight assignment for fallback mannequin
    for bname in REQUIRED_MIXAMO_BONES:
        body.vertex_groups.new(name=bname)
    bone_centers = {
        b.name: (rig.matrix_world @ ((b.head_local + b.tail_local) * 0.5))
        for b in rig.data.bones
    }
    for v in me.vertices:
        best = min(bone_centers.items(), key=lambda item: (v.co - item[1]).length_squared)[0]
        body.vertex_groups[best].add([v.index], 1.0, "REPLACE")

    return body, rig


def _gltf_vec_to_blender(pos: list[float] | tuple[float, float, float]) -> Vector:
    # glTF Y-up (x, y, z) -> Blender Z-up (x, -z, y)
    return Vector((float(pos[0]), -float(pos[2]), float(pos[1])))


def _gltf_quat_to_blender(rot: list[float] | tuple[float, float, float, float]) -> Quaternion:
    # glTF [x, y, z, w] -> Blender Quaternion((w, x, -z, y))
    x, y, z, w = float(rot[0]), float(rot[1]), float(rot[2]), float(rot[3])
    return Quaternion((w, x, -z, y)).normalized()


def create_socket_empties(
    rig: bpy.types.Object,
    body: bpy.types.Object | None = None,
    catalog_sockets: list[dict[str, Any]] | None = None,
) -> list[bpy.types.Object]:
    """Create labeled Empty objects for all 11+ Avatar Studio sockets parented to Mixamo bones."""
    socket_coll = _get_or_create_collection("InterverseSockets")
    cat_map = {s["id"]: s for s in (catalog_sockets or []) if isinstance(s, dict) and "id" in s}

    # Build a quick lookup of bone world transforms in Blender space
    bpy.context.view_layer.update()
    created: list[bpy.types.Object] = []

    for sock_id, runtime_bone, fallback_pos in CANONICAL_SOCKETS:
        name = f"AvatarSocket.{sock_id}"
        existing = bpy.data.objects.get(name)
        if existing is not None:
            bpy.data.objects.remove(existing, do_unlink=True)

        empty = bpy.data.objects.new(name, None)
        empty.empty_display_type = "ARROWS"
        empty.empty_display_size = 0.025
        empty.show_name = True
        _link_exclusively(empty, socket_coll)

        spec = cat_map.get(sock_id)
        bone_key = str(spec.get("bone", runtime_bone) if spec else runtime_bone).lower()
        mixamo_bone = SOCKET_BONE_TO_MIXAMO.get(bone_key, "mixamorig:Head")
        pbone = rig.pose.bones.get(mixamo_bone) if rig and rig.type == "ARMATURE" else None

        world_pos = Vector(fallback_pos)
        world_rot = Quaternion((1.0, 0.0, 0.0, 0.0))

        if spec and pbone is not None:
            bone_world = rig.matrix_world @ pbone.matrix
            local_pos = _gltf_vec_to_blender(spec.get("position", [0.0, 0.0, 0.0]))
            world_pos = bone_world @ local_pos
            if "rotation" in spec and len(spec["rotation"]) == 4:
                local_q = _gltf_quat_to_blender(spec["rotation"])
                world_rot = (bone_world.to_quaternion() @ local_q).normalized()
        elif pbone is not None:
            # Adjust fallback height cleanly to actual body scale if body exists
            if body is not None and sock_id.startswith("horn."):
                sign = 1.0 if sock_id.endswith("left") else -1.0
                head_w = rig.matrix_world @ pbone.head
                world_pos = Vector((sign * 0.042, head_w.y - 0.024, head_w.z + 0.115))
            elif body is not None and sock_id == "mouth":
                head_w = rig.matrix_world @ pbone.head
                world_pos = Vector((0.0, head_w.y - 0.062, head_w.z - 0.006))

        empty.location = world_pos
        empty.rotation_mode = "QUATERNION"
        empty.rotation_quaternion = world_rot
        empty["interverseSocketId"] = sock_id
        empty["interverseSocketBone"] = bone_key

        if pbone is not None:
            empty.parent = rig
            empty.parent_type = "BONE"
            empty.parent_bone = mixamo_bone
            # Preserve world transform when parenting to bone
            bone_tail_world = rig.matrix_world @ Matrix.Translation(pbone.tail) @ pbone.matrix.to_3x3().to_4x4()
            empty.matrix_parent_inverse = bone_tail_world.inverted()

        created.append(empty)

    bpy.context.view_layer.update()
    return created


def spawn_mannequin(
    slug: str = "female",
    spawn_sockets: bool = True,
    context=None,
) -> dict[str, Any]:
    """Spawn an official Studio mannequin (or custom catalog/pack body) + socket empties."""
    mannequin_coll = _get_or_create_collection("InterverseMannequin")
    body_entry, glb_path = _find_body_entry(slug, context=context)

    body: bpy.types.Object | None = None
    rig: bpy.types.Object | None = None
    source_label = "fallback-procedural"

    if glb_path is not None and glb_path.is_file():
        before = set(bpy.data.objects)
        bpy.ops.import_scene.gltf(filepath=str(glb_path))
        imported = [obj for obj in bpy.data.objects if obj not in before]
        rigs = [o for o in imported if o.type == "ARMATURE"]
        meshes = [o for o in imported if o.type == "MESH"]
        if rigs:
            rig = rigs[0]
        if meshes:
            body = max(meshes, key=lambda m: len(m.data.vertices))
        # Remove helper objects like glTF Icosphere bone shapes
        for obj in imported:
            if obj is not rig and obj is not body:
                if obj.name.startswith("Icosphere") or obj.type == "EMPTY":
                    bpy.data.objects.remove(obj, do_unlink=True)
        source_label = str(glb_path)

    if body is None or rig is None:
        body, rig = _synthesize_fallback_mannequin(slug)

    _link_exclusively(rig, mannequin_coll)
    _link_exclusively(body, mannequin_coll)

    rig["interverseRole"] = "mannequin_rig"
    rig["interverseBodySlug"] = slug
    rig["interverseRestPose"] = "A"
    body["interverseRole"] = "mannequin_body"
    body["interverseBodySlug"] = slug
    if glb_path is not None:
        body["interverseReferenceGlb"] = str(glb_path)
        rig["interverseReferenceGlb"] = str(glb_path)

    sockets: list[bpy.types.Object] = []
    if spawn_sockets:
        cat_sockets = body_entry.get("sockets", []) if isinstance(body_entry, dict) else []
        sockets = create_socket_empties(rig, body=body, catalog_sockets=cat_sockets)

    return {
        "body": body,
        "rig": rig,
        "sockets": sockets,
        "slug": slug,
        "source": source_label,
    }


def find_mannequin_in_scene(scene=None) -> tuple[bpy.types.Object | None, bpy.types.Object | None]:
    """Find the active Interverse mannequin (body_mesh, armature) in the scene."""
    scn = scene or bpy.context.scene
    body: bpy.types.Object | None = None
    rig: bpy.types.Object | None = None

    for obj in scn.objects:
        role = obj.get("interverseRole", "")
        if role == "mannequin_body" and obj.type == "MESH":
            body = obj
        elif role == "mannequin_rig" and obj.type == "ARMATURE":
            rig = obj

    if rig is None:
        for obj in scn.objects:
            if obj.type == "ARMATURE" and any(b.name.startswith("mixamorig:") for b in obj.data.bones):
                rig = obj
                break
    if body is None:
        for obj in scn.objects:
            if obj.type == "MESH" and (obj.name.startswith("AvatarBody") or obj.find_armature() == rig):
                if body is None or len(obj.data.vertices) > len(body.data.vertices):
                    body = obj

    return body, rig


def apply_pose_qa(armature: bpy.types.Object, preset_name: str = "A_POSE") -> dict[str, Any]:
    """Apply a procedural Mixamo Pose QA preset (A_POSE, T_POSE, IDLE, WALK, RUN, CROUCH, SIT, WAVE)."""
    if armature is None or armature.type != "ARMATURE":
        raise ValueError("Valid Mixamo armature required for Pose QA.")
    if preset_name not in POSE_QA_PRESETS:
        raise ValueError(f"Unknown pose preset '{preset_name}'. Valid: {list(POSE_QA_PRESETS.keys())}")

    # Clear all pose bone transforms cleanly first
    for pb in armature.pose.bones:
        pb.location = (0.0, 0.0, 0.0)
        pb.scale = (1.0, 1.0, 1.0)
        pb.rotation_mode = "XYZ"
        pb.rotation_euler = (0.0, 0.0, 0.0)
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)

    rotations = POSE_QA_PRESETS[preset_name]
    posed_bones: list[str] = []
    for bone_name, deg_xyz in rotations.items():
        pb = armature.pose.bones.get(bone_name)
        if pb is None:
            # Support stripped prefix fallback
            short = bone_name.replace("mixamorig:", "")
            pb = armature.pose.bones.get(short)
        if pb is None:
            continue
        pb.rotation_mode = "XYZ"
        pb.rotation_euler = Euler(
            (math.radians(deg_xyz[0]), math.radians(deg_xyz[1]), math.radians(deg_xyz[2])),
            "XYZ",
        )
        posed_bones.append(pb.name)

    armature["interverseActivePose"] = preset_name
    bpy.context.view_layer.update()
    return {"preset": preset_name, "posedBones": posed_bones}


class INTERVERSE_OT_spawn_mannequin(Operator):
    bl_idname = "interverse.spawn_mannequin"
    bl_label = "Spawn Studio Mannequin"
    bl_description = "Import rigged 65-joint Mixamo Studio body and create labeled socket empties"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = context.scene.interverse_avatar
        slug = props.custom_body_slug.strip() if props.mannequin_body == "custom" else props.mannequin_body
        if not slug:
            self.report({"ERROR"}, "Enter a custom body slug first.")
            return {"CANCELLED"}
        res = spawn_mannequin(slug=slug, spawn_sockets=props.spawn_sockets, context=context)
        self.report(
            {"INFO"},
            f"Spawned mannequin '{slug}' ({len(res['sockets'])} sockets) from {Path(res['source']).name}",
        )
        return {"FINISHED"}


class INTERVERSE_OT_apply_pose_qa(Operator):
    bl_idname = "interverse.apply_pose_qa"
    bl_label = "Apply Pose QA"
    bl_description = "Switch mannequin armature to the selected QA pose to inspect clipping & deformation"
    bl_options = {"REGISTER", "UNDO"}

    preset: bpy.props.StringProperty(name="Preset", default="")

    def execute(self, context):
        props = context.scene.interverse_avatar
        target_preset = self.preset or props.pose_preset
        _, rig = find_mannequin_in_scene(context.scene)
        if rig is None and context.active_object and context.active_object.type == "ARMATURE":
            rig = context.active_object
        if rig is None:
            self.report({"ERROR"}, "No Mixamo armature found. Spawn a Studio Mannequin first.")
            return {"CANCELLED"}
        res = apply_pose_qa(rig, target_preset)
        props.pose_preset = target_preset
        self.report({"INFO"}, f"Applied Pose QA: {target_preset} ({len(res['posedBones'])} bones posed)")
        return {"FINISHED"}


class INTERVERSE_OT_reset_pose(Operator):
    bl_idname = "interverse.reset_pose"
    bl_label = "Reset to A-Pose"
    bl_description = "Reset mannequin armature back to canonical 60-degree A-Pose rest posture"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        _, rig = find_mannequin_in_scene(context.scene)
        if rig is None:
            self.report({"ERROR"}, "No Mixamo armature found.")
            return {"CANCELLED"}
        apply_pose_qa(rig, "A_POSE")
        context.scene.interverse_avatar.pose_preset = "A_POSE"
        self.report({"INFO"}, "Reset mannequin to canonical A-Pose.")
        return {"FINISHED"}


CLASSES = (
    INTERVERSE_OT_spawn_mannequin,
    INTERVERSE_OT_apply_pose_qa,
    INTERVERSE_OT_reset_pose,
)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
