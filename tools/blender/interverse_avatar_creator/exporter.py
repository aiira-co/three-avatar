"""Phase 1: 256x256 Transparent WebP Thumbnail Renderer, Self-Describing GLB Exporter, and Avatar Studio Registration."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import bpy
from bpy.types import Operator
from mathutils import Vector

from .addon_prefs import get_prefs, resolve_avatar_assets_dir, resolve_engine_root, resolve_packs_dir
from .constants import DEFAULT_SLOT_LAYER_RANK, SCHEMA_VERSION
from .glb_utils import file_to_data_uri, inject_interverse_asset_extras


def _rgb_to_hex(rgb) -> str:
    r = max(0, min(255, round(float(rgb[0]) * 255)))
    g = max(0, min(255, round(float(rgb[1]) * 255)))
    b = max(0, min(255, round(float(rgb[2]) * 255)))
    return f"#{r:02x}{g:02x}{b:02x}"


def _slugify(raw: str) -> str:
    s = re.sub(r"[^a-z0-9-]+", "-", raw.strip().lower()).strip("-")
    return s or "custom-asset"


def render_studio_thumbnail(
    target_objs: list[bpy.types.Object],
    out_webp_path: Path | str,
    slot: str = "upper.base",
    category: str = "wearable",
    size: int = 256,
) -> Path:
    """Render a consistent 256x256 transparent WebP studio thumbnail using Blender Workbench."""
    out_path = Path(out_webp_path).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    mesh_objs = [o for o in target_objs if o is not None and o.type == "MESH"]
    if not mesh_objs:
        raise ValueError("render_studio_thumbnail requires at least one MESH object.")

    scene = bpy.context.scene

    # Save previous scene render & object visibility state
    prev_engine = scene.render.engine
    prev_res_x = scene.render.resolution_x
    prev_res_y = scene.render.resolution_y
    prev_pct = scene.render.resolution_percentage
    prev_trans = scene.render.film_transparent
    prev_fmt = scene.render.image_settings.file_format
    prev_cm = scene.render.image_settings.color_mode
    prev_quality = scene.render.image_settings.quality
    prev_cam = scene.camera
    prev_filepath = scene.render.filepath
    prev_view_tf = scene.view_settings.view_transform
    prev_light = scene.display.shading.light
    prev_color_type = scene.display.shading.color_type

    hidden_state = {o: o.hide_render for o in scene.objects}
    target_set = set(mesh_objs)

    cam_data = bpy.data.cameras.new("_InterverseThumbCam")
    cam_data.lens = 50.0
    cam_obj = bpy.data.objects.new("_InterverseThumbCam", cam_data)
    scene.collection.objects.link(cam_obj)

    try:
        for o in scene.objects:
            if o.type == "MESH":
                o.hide_render = o not in target_set

        # Compute world bounding box across target meshes
        corners: list[Vector] = []
        for obj in mesh_objs:
            for c in obj.bound_box:
                corners.append(obj.matrix_world @ Vector(c))
        mn = Vector((min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners)))
        mx = Vector((max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners)))
        center = (mn + mx) * 0.5
        extents = mx - mn
        radius = max(extents.length * 0.5, 0.025)

        # Per-slot / per-category framing direction (Blender Z-up, front is -Y)
        if category == "head-attachment":
            dir_vec = Vector((0.32, -1.0, 0.22)).normalized()
            dist_mult = 2.95
        elif slot in ("back",):
            dir_vec = Vector((0.35, 1.0, 0.18)).normalized()
            dist_mult = 3.0
        elif slot in ("feet", "feet.socks", "ankle.right"):
            dir_vec = Vector((0.45, -1.0, 0.30)).normalized()
            dist_mult = 2.9
        elif slot in ("hair", "head.outer", "head.band", "face.eyes", "face.mask", "ear.left", "ear.right"):
            dir_vec = Vector((0.28, -1.0, 0.14)).normalized()
            dist_mult = 2.85
        elif category in ("body-variant", "body-custom"):
            dir_vec = Vector((0.22, -1.0, 0.08)).normalized()
            dist_mult = 3.25
        else:
            dir_vec = Vector((0.30, -1.0, 0.16)).normalized()
            dist_mult = 3.05

        cam_obj.location = center + dir_vec * (radius * dist_mult)
        cam_obj.rotation_euler = (center - cam_obj.location).to_track_quat("-Z", "Y").to_euler()
        scene.camera = cam_obj

        scene.render.engine = "BLENDER_WORKBENCH"
        scene.display.shading.light = "STUDIO"
        has_tex = any(
            m and m.use_nodes and any(n.type == "TEX_IMAGE" and n.image for n in m.node_tree.nodes)
            for obj in mesh_objs
            for m in obj.data.materials
        )
        has_vcol = any(len(obj.data.color_attributes) > 0 for obj in mesh_objs)
        if category == "head-attachment" and has_vcol:
            scene.display.shading.color_type = "VERTEX"
        elif has_tex:
            scene.display.shading.color_type = "TEXTURE"
        else:
            scene.display.shading.color_type = "MATERIAL"

        scene.render.resolution_x = int(size)
        scene.render.resolution_y = int(size)
        scene.render.resolution_percentage = 100
        scene.render.film_transparent = True
        scene.render.image_settings.file_format = "WEBP"
        scene.render.image_settings.color_mode = "RGBA"
        scene.render.image_settings.quality = 88
        scene.view_settings.view_transform = "Standard"
        scene.render.filepath = str(out_path)

        bpy.ops.render.render(write_still=True)
    finally:
        # Restore scene state cleanly
        for o, was_hidden in hidden_state.items():
            if o.name in bpy.data.objects:
                o.hide_render = was_hidden
        scene.camera = prev_cam
        bpy.data.objects.remove(cam_obj, do_unlink=True)
        bpy.data.cameras.remove(cam_data, do_unlink=True)
        scene.render.engine = prev_engine
        scene.render.resolution_x = prev_res_x
        scene.render.resolution_y = prev_res_y
        scene.render.resolution_percentage = prev_pct
        scene.render.film_transparent = prev_trans
        scene.render.image_settings.file_format = prev_fmt
        scene.render.image_settings.color_mode = prev_cm
        scene.render.image_settings.quality = prev_quality
        scene.render.filepath = prev_filepath
        scene.view_settings.view_transform = prev_view_tf
        scene.display.shading.light = prev_light
        scene.display.shading.color_type = prev_color_type

    return out_path


def build_interverse_asset_extras(
    obj: bpy.types.Object,
    props=None,
    overrides: dict[str, Any] | None = None,
    thumbnail_data_uri: str | None = None,
    dye_mask_rel: str | None = None,
    dye_mask_data_uri: str | None = None,
) -> dict[str, Any]:
    """Assemble an exact `InterverseAssetExtrasV1` dictionary matching `@engine-runtime`."""
    ov = overrides or {}
    category = ov.get("category") or (props.asset_category if props else "wearable")
    raw_id = ov.get("id") or (props.asset_id if props else obj.name)
    slug = _slugify(raw_id.split("/")[-1].split("@")[0])
    if ":" in raw_id:
        asset_id = raw_id.strip()
    elif category == "head-attachment":
        asset_id = slug
    elif category in ("body-variant", "body-custom"):
        asset_id = f"interverse:family/studio-{slug}"
    else:
        asset_id = f"interverse:wearable/{slug}"

    version = ov.get("version") or (props.asset_version if props else "1.0.0")
    name = ov.get("name") or (props.asset_name if props else obj.name)
    slot = ov.get("slot") or (props.asset_slot if props else "upper.base")
    binding = ov.get("binding") or (props.asset_binding if props else "skinned")

    extras: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "id": asset_id,
        "version": version,
        "name": name,
        "category": category,
    }

    if category == "wearable":
        extras["slot"] = slot
        extras["binding"] = binding

        families: list[str] = list(ov.get("families", []))
        if not families and props is not None:
            if props.target_family_female:
                families.append("interverse:family/studio-female@1.0.0")
            if props.target_family_male:
                families.append("interverse:family/studio-male@1.0.0")
            if props.extra_families.strip():
                for part in props.extra_families.split(","):
                    p = part.strip()
                    if p and p not in families:
                        families.append(p)
        if not families:
            families = ["interverse:family/studio-female@1.0.0"]
        extras["families"] = families

        # coversBody
        covers: list[str] = list(ov.get("coversBody", []))
        if not covers and props is not None:
            if props.covers_feet:
                covers.append("preview.feet")
            if props.covers_regions.strip():
                for part in props.covers_regions.split(","):
                    p = part.strip()
                    if p and p not in covers:
                        covers.append(p)
        if obj.get("interverseCoversBody"):
            try:
                saved_cov = json.loads(str(obj["interverseCoversBody"]))
                for c in saved_cov:
                    if c not in covers:
                        covers.append(c)
            except Exception:
                pass
        if covers:
            extras["coversBody"] = covers

        # clothPhysics & nedoCloth
        cloth_phys = ov.get("clothPhysics")
        if cloth_phys is None:
            if "interverseClothPhysics" in obj:
                cloth_phys = bool(obj["interverseClothPhysics"])
            elif props is not None:
                cloth_phys = bool(props.cloth_physics_enabled)
            else:
                cloth_phys = False
        extras["clothPhysics"] = bool(cloth_phys)

        nedo_meta = ov.get("nedoCloth")
        if nedo_meta is None and (
            (props is not None and props.nedo_enabled) or obj.get("nedoCloth") is not None
        ):
            hw_mats = []
            if props is not None and props.armour_hardware_materials.strip():
                hw_mats = [s.strip() for s in props.armour_hardware_materials.split(",") if s.strip()]
            elif obj.get("interverseHardwareMaterials"):
                hw_mats = [s.strip() for s in str(obj["interverseHardwareMaterials"]).split(",") if s.strip()]
            nedo_meta = {
                "enabled": True,
                "layerOrder": int(props.nedo_layer_order) if props else 0,
                "layerOffset": round(float(props.nedo_layer_offset), 5) if props else 0.0,
            }
            if hw_mats:
                nedo_meta["hardwareMaterials"] = hw_mats
        if nedo_meta is not None:
            extras["nedoCloth"] = nedo_meta

        # Layer metadata
        layer_rank = ov.get("layer", {}).get("rank") if isinstance(ov.get("layer"), dict) else None
        if layer_rank is None:
            layer_rank = int(props.layer_rank) if props is not None else DEFAULT_SLOT_LAYER_RANK.get(slot, 2)
        layer_dict = dict(ov.get("layer", {})) if isinstance(ov.get("layer"), dict) else {}
        layer_dict.setdefault("rank", layer_rank)
        extras["layer"] = layer_dict

        # Footwear specifics
        tucks = ov.get("tucksLegwear", props.tucks_legwear if props else False)
        if tucks:
            extras["tucksLegwear"] = True
        lift = ov.get("lift", props.footwear_lift if props else 0.0)
        if lift and float(lift) > 0.0:
            extras["lift"] = round(float(lift), 4)

        # Dye or Tint
        first_mat = obj.data.materials[0].name if obj.data.materials and obj.data.materials[0] else "Material"
        if ov.get("dye"):
            extras["dye"] = ov["dye"]
        elif props is not None and props.dye_enabled:
            dye_obj: dict[str, Any] = {
                "material": first_mat,
                "colors": [
                    _rgb_to_hex(props.dye_color_r),
                    _rgb_to_hex(props.dye_color_g),
                    _rgb_to_hex(props.dye_color_b),
                ],
                "labels": [
                    props.dye_label_r or "Primary",
                    props.dye_label_g or "Secondary",
                    props.dye_label_b or "Accent",
                ],
            }
            if dye_mask_rel:
                dye_obj["mask"] = dye_mask_rel
            if dye_mask_data_uri:
                dye_obj["maskDataUri"] = dye_mask_data_uri
            extras["dye"] = dye_obj
        elif ov.get("tint"):
            extras["tint"] = ov["tint"]
        elif props is not None and props.tint_enabled:
            extras["tint"] = {
                "material": props.tint_material.strip() or first_mat,
                "color": _rgb_to_hex(props.tint_color),
            }

        if ov.get("defaultFabrics"):
            extras["defaultFabrics"] = ov["defaultFabrics"]

    elif category == "head-attachment":
        ha = ov.get("headAttachment") or {
            "kind": props.head_attachment_kind if props else "horn",
            "defaultScale": 1.0,
            "defaultOffset": [0.0, 0.0, 0.0],
        }
        extras["headAttachment"] = ha

    elif category == "body-variant":
        bv = ov.get("bodyVariant")
        if bv is None and props is not None:
            vslug = _slugify(props.body_variant_slug)
            bslug = props.body_variant_base_slug
            bv = {
                "slug": vslug,
                "baseSlug": bslug,
                "wearableFamily": f"interverse:family/studio-{bslug}@1.0.0",
                "gender": props.body_variant_gender,
                "chestLabel": props.body_variant_chest_label or ("Bust" if props.body_variant_gender == "female" else "Chest"),
                "morphName": "BaseBodyVariant",
            }
        if bv:
            extras["bodyVariant"] = bv

    elif category == "body-custom":
        # Populate bodyProfile from overrides or object's baked interverseBodyProfile
        body_prof = ov.get("bodyProfile")
        if body_prof is None and obj.get("interverseBodyProfile"):
            try:
                body_prof = json.loads(str(obj["interverseBodyProfile"]))
            except Exception:
                body_prof = None
        if body_prof:
            extras["bodyProfile"] = body_prof

        # Populate bodyCustom: { skinMaskDataUri?, regions?, sockets? } synced with @engine-runtime
        body_custom: dict[str, Any] = dict(ov.get("bodyCustom", {})) if isinstance(ov.get("bodyCustom"), dict) else {}
        if "skinMaskDataUri" not in body_custom and obj.get("interverseSkinMaskPath"):
            sm_path = Path(str(obj["interverseSkinMaskPath"]))
            if sm_path.is_file():
                body_custom["skinMaskDataUri"] = file_to_data_uri(sm_path, "image/png")
        if "regions" not in body_custom and obj.get("interverseBodyRegions"):
            try:
                body_custom["regions"] = json.loads(str(obj["interverseBodyRegions"]))
            except Exception:
                pass
        if "sockets" not in body_custom and obj.get("interverseBodySockets"):
            try:
                body_custom["sockets"] = json.loads(str(obj["interverseBodySockets"]))
            except Exception:
                pass
        if body_custom:
            extras["bodyCustom"] = body_custom

    if thumbnail_data_uri:
        extras["thumbnailDataUri"] = thumbnail_data_uri

    return extras


def export_self_describing_glb(
    obj: bpy.types.Object,
    out_glb_path: Path | str,
    armature: bpy.types.Object | None = None,
    props=None,
    overrides: dict[str, Any] | None = None,
    render_thumbnail: bool = True,
    out_thumb_path: Path | str | None = None,
) -> dict[str, Any]:
    """Export a self-describing GLB with `extras.interverseAsset` v1, optional embedded thumbnail, and NeDO cage."""
    if obj is None or obj.type != "MESH":
        raise ValueError("export_self_describing_glb requires a MESH object.")

    out_path = Path(out_glb_path).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    ov = overrides or {}
    category = ov.get("category") or (props.asset_category if props else "wearable")
    slot = ov.get("slot") or (props.asset_slot if props else "upper.base")
    binding = ov.get("binding") or (props.asset_binding if props else "skinned")

    arm = armature
    if arm is None and (binding == "skinned" or category in ("body-variant", "body-custom")):
        arm = obj.find_armature() or (obj.parent if obj.parent and obj.parent.type == "ARMATURE" else None)

    # 1. Render 256x256 transparent WebP thumbnail if requested
    thumb_path: Path | None = None
    thumb_data_uri: str | None = None
    if render_thumbnail:
        thumb_path = Path(out_thumb_path).resolve() if out_thumb_path else out_path.with_suffix(".webp")
        render_studio_thumbnail([obj], thumb_path, slot=slot, category=category, size=256)
        thumb_data_uri = file_to_data_uri(thumb_path, "image/webp")

    # 2. Check dye mask sidecar / data URI
    dye_mask_rel: str | None = None
    dye_mask_data_uri: str | None = None
    if props is not None and props.dye_enabled and props.dye_mask_path:
        mp = Path(bpy.path.abspath(props.dye_mask_path)).resolve()
        if mp.is_file():
            # Copy sidecar next to GLB if different directory
            target_mask = out_path.parent / f"{out_path.stem}-dye.png"
            if mp != target_mask:
                shutil.copy2(mp, target_mask)
            dye_mask_rel = target_mask.name
            dye_mask_data_uri = file_to_data_uri(target_mask, "image/png")

    # 3. Assemble InterverseAssetExtrasV1
    asset_extras = build_interverse_asset_extras(
        obj=obj,
        props=props,
        overrides=overrides,
        thumbnail_data_uri=thumb_data_uri,
        dye_mask_rel=dye_mask_rel,
        dye_mask_data_uri=dye_mask_data_uri,
    )

    # Extract parsed nedoCloth payload if present on object
    nedo_payload: dict[str, Any] | None = None
    if obj.get("nedoCloth") is not None:
        raw_nc = obj["nedoCloth"]
        try:
            nedo_payload = json.loads(raw_nc) if isinstance(raw_nc, str) else dict(raw_nc)
        except Exception:
            nedo_payload = None

    # 4. Select only target mesh (+ armature if skinned) and export uncompressed glTF 2.0 GLB
    prev_selected = list(bpy.context.selected_objects)
    prev_active = bpy.context.view_layer.objects.active
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")

    # Temporarily reset pose to rest A-pose during export so bind pose is clean
    prev_pose_pos = None
    if arm is not None and arm.type == "ARMATURE":
        prev_pose_pos = arm.data.pose_position
        arm.data.pose_position = "REST"
        bpy.context.view_layer.update()

    try:
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        if arm is not None:
            arm.select_set(True)
            bpy.context.view_layer.objects.active = arm
        else:
            bpy.context.view_layer.objects.active = obj

        bpy.ops.export_scene.gltf(
            filepath=str(out_path),
            export_format="GLB",
            use_selection=True,
            export_extras=True,
            export_attributes=True,
            export_skins=(arm is not None),
            export_morph=True,
            export_yup=True,
            export_normals=True,
            export_texcoords=True,
            export_materials="EXPORT",
            export_draco_mesh_compression_enable=False,
        )
    finally:
        if arm is not None and prev_pose_pos is not None:
            arm.data.pose_position = prev_pose_pos
            bpy.context.view_layer.update()
        bpy.ops.object.select_all(action="DESELECT")
        for s in prev_selected:
            if s.name in bpy.data.objects:
                s.select_set(True)
        if prev_active and prev_active.name in bpy.data.objects:
            bpy.context.view_layer.objects.active = prev_active

    # 5. Inject clean structured extras.interverseAsset v1 & extras.nedoCloth into the GLB
    inject_interverse_asset_extras(out_path, asset_extras, nedo_cloth_payload=nedo_payload)

    return {
        "glb_path": str(out_path),
        "thumb_path": str(thumb_path) if thumb_path else None,
        "extras": asset_extras,
        "bytes": out_path.stat().st_size,
    }


def register_in_avatar_studio(
    glb_path: Path | str,
    pack_id: str = "creator-pack",
    thumb_path: Path | str | None = None,
    extras: dict[str, Any] | None = None,
    context=None,
) -> dict[str, Any]:
    """Register exported GLB in Avatar Studio via `pnpm avatar:onboard` or direct `packs/<pack-id>/` fallback."""
    engine_root = resolve_engine_root(context)
    if engine_root is None:
        raise RuntimeError("Interverse Engine repository root not configured. Set it in Addon Preferences.")

    glb = Path(glb_path).resolve()
    pack_slug = _slugify(pack_id)
    prefs = get_prefs(context)
    pnpm_bin = prefs.pnpm_executable if (prefs and prefs.pnpm_executable) else "pnpm"

    # 1. Try `pnpm avatar:onboard` CLI first if script exists
    onboard_script = engine_root / "scripts/onboard-avatar-asset.mjs"
    if onboard_script.is_file():
        cmd = [pnpm_bin, "avatar:onboard", str(glb), "--pack", pack_slug]
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(engine_root),
                capture_output=True,
                text=True,
                timeout=60,
            )
            if proc.returncode == 0:
                return {
                    "method": "pnpm_cli",
                    "pack_id": pack_slug,
                    "stdout": proc.stdout.strip(),
                }
        except Exception:
            pass

    # 2. Clean atomic direct fallback into public/assets/avatar-prototype/packs/<pack-id>/
    packs_dir = resolve_packs_dir(context)
    if packs_dir is None:
        assets_dir = resolve_avatar_assets_dir(context)
        if assets_dir is None:
            raise RuntimeError("Could not locate public/assets/avatar-prototype directory.")
        packs_dir = assets_dir / "packs"

    pack_dir = packs_dir / pack_slug
    pack_dir.mkdir(parents=True, exist_ok=True)

    dest_glb = pack_dir / glb.name
    if glb != dest_glb:
        shutil.copy2(glb, dest_glb)

    dest_thumb_rel: str | None = None
    if thumb_path and Path(thumb_path).is_file():
        tp = Path(thumb_path).resolve()
        dest_thumb = pack_dir / tp.name
        if tp != dest_thumb:
            shutil.copy2(tp, dest_thumb)
        # Manifest-relative filename so `new URL(thumb, manifestUrl)` resolves to `packs/<pack_slug>/<name>`
        dest_thumb_rel = dest_thumb.name

    meta = extras or {}
    category = meta.get("category", "wearable")

    manifest_path = pack_dir / "manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        manifest = {
            "version": 1,
            "id": pack_slug,
            "name": pack_slug.replace("-", " ").title(),
            "bodies": [],
            "wearables": [],
            "headAttachments": [],
        }

    # Manifest-relative filename so `new URL(file, manifestUrl)` resolves to `packs/<pack_slug>/<name>`
    file_rel = dest_glb.name
    if category == "head-attachment":
        ha_list = manifest.setdefault("headAttachments", [])
        entry = {
            "id": meta.get("id", glb.stem),
            "label": meta.get("name", glb.stem),
            "kind": meta.get("headAttachment", {}).get("kind", "horn"),
            "glb": file_rel,
        }
        if dest_thumb_rel:
            entry["thumb"] = dest_thumb_rel
        ha_list = [e for e in ha_list if e.get("id") != entry["id"]]
        ha_list.append(entry)
        manifest["headAttachments"] = ha_list
    elif category in ("body-variant", "body-custom"):
        b_list = manifest.setdefault("bodies", [])
        bv = meta.get("bodyVariant", {})
        entry = {
            "id": meta.get("id", f"interverse:family/studio-{glb.stem}"),
            "version": meta.get("version", "1.0.0"),
            "name": meta.get("name", glb.stem),
            "slug": bv.get("slug", glb.stem),
            "studio": True,
            "file": file_rel,
            "thumbnail": dest_thumb_rel,
        }
        if bv:
            entry["baseSlug"] = bv.get("baseSlug")
            entry["wearableFamily"] = bv.get("wearableFamily")
            entry["gender"] = bv.get("gender")
            entry["chestLabel"] = bv.get("chestLabel")
        if meta.get("bodyProfile"):
            entry["profile"] = meta["bodyProfile"]
        bc = meta.get("bodyCustom") if isinstance(meta.get("bodyCustom"), dict) else None
        if bc:
            if bc.get("regions"):
                entry["regions"] = bc["regions"]
            if bc.get("sockets"):
                entry["sockets"] = bc["sockets"]
            sm_uri = bc.get("skinMaskDataUri")
            if isinstance(sm_uri, str) and "," in sm_uri:
                import base64

                try:
                    raw_png = base64.b64decode(sm_uri.split(",", 1)[1])
                    sm_dest = pack_dir / f"{dest_glb.stem}-skin-mask.png"
                    sm_dest.write_bytes(raw_png)
                    entry["skinMask"] = sm_dest.name
                except Exception:
                    pass
        b_list = [e for e in b_list if e.get("id") != entry["id"]]
        b_list.append(entry)
        manifest["bodies"] = b_list
    else:
        w_list = manifest.setdefault("wearables", [])
        entry = {
            "id": meta.get("id", f"interverse:wearable/{glb.stem}"),
            "version": meta.get("version", "1.0.0"),
            "name": meta.get("name", glb.stem),
            "slot": meta.get("slot", "upper.base"),
            "binding": meta.get("binding", "skinned"),
            "file": file_rel,
            "thumbnail": dest_thumb_rel,
            "families": meta.get("families", ["interverse:family/studio-female@1.0.0"]),
        }
        for opt_key in ("coversBody", "clothPhysics", "nedoCloth", "tint", "dye", "layer", "tucksLegwear", "lift", "defaultFabrics"):
            if opt_key in meta:
                entry[opt_key] = meta[opt_key]
        w_list = [e for e in w_list if e.get("id") != entry["id"]]
        w_list.append(entry)
        manifest["wearables"] = w_list

    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    # Atomically upsert packs/index.json
    index_path = packs_dir / "index.json"
    if index_path.is_file():
        idx = json.loads(index_path.read_text(encoding="utf-8"))
    else:
        idx = {"version": 1, "packs": []}

    pack_entries = [p for p in idx.get("packs", []) if p.get("id") != pack_slug]
    pack_entries.append(
        {
            "id": pack_slug,
            "name": manifest.get("name", pack_slug),
            "manifest": f"{pack_slug}/manifest.json",
        }
    )
    idx["version"] = 1
    idx["packs"] = pack_entries
    index_path.write_text(json.dumps(idx, indent=2) + "\n", encoding="utf-8")

    return {
        "method": "packs_fallback",
        "pack_id": pack_slug,
        "manifest_path": str(manifest_path),
        "glb_path": str(dest_glb),
    }


def _resolve_export_dir(context) -> Path:
    props = context.scene.interverse_avatar
    if props.export_output_dir.strip():
        return Path(bpy.path.abspath(props.export_output_dir)).expanduser().resolve()
    prefs = get_prefs(context)
    if prefs and prefs.workspace_mode == "STANDALONE" and prefs.standalone_export_dir.strip():
        return Path(bpy.path.abspath(prefs.standalone_export_dir)).expanduser().resolve()
    packs = resolve_packs_dir(context)
    if packs is not None:
        return packs / _slugify(props.export_pack_id or "creator-pack")
    if bpy.data.filepath:
        return Path(bpy.data.filepath).resolve().parent / "interverse_export"
    return Path.home() / "InterverseExports"


class INTERVERSE_OT_render_thumbnail(Operator):
    bl_idname = "interverse.render_thumbnail"
    bl_label = "Render 256px WebP Thumbnail"
    bl_description = "Render a 256x256 transparent WebP studio thumbnail of the active asset"

    def execute(self, context):
        obj = context.active_object
        if obj is None or obj.type != "MESH":
            self.report({"ERROR"}, "Select a mesh object to render.")
            return {"CANCELLED"}
        props = context.scene.interverse_avatar
        out_dir = _resolve_export_dir(context)
        slug = _slugify(props.asset_id or obj.name)
        thumb = render_studio_thumbnail(
            [obj],
            out_dir / f"{slug}.webp",
            slot=props.asset_slot,
            category=props.asset_category,
            size=256,
        )
        self.report({"INFO"}, f"Rendered thumbnail: {thumb}")
        return {"FINISHED"}


class INTERVERSE_OT_export_glb(Operator):
    bl_idname = "interverse.export_glb"
    bl_label = "Export Self-Describing GLB"
    bl_description = "Export GLB with extras.interverseAsset v1, embedded WebP thumbnail, and attributes"

    def execute(self, context):
        obj = context.active_object
        if obj is None or obj.type != "MESH":
            self.report({"ERROR"}, "Select a mesh object to export.")
            return {"CANCELLED"}
        props = context.scene.interverse_avatar
        prefs = get_prefs(context)
        out_dir = _resolve_export_dir(context)
        slug = _slugify(props.asset_id or obj.name)
        res = export_self_describing_glb(
            obj=obj,
            out_glb_path=out_dir / f"{slug}.glb",
            props=props,
            render_thumbnail=bool(prefs.auto_embed_thumbnail if prefs else True),
        )
        self.report({"INFO"}, f"Exported {Path(res['glb_path']).name} ({res['bytes']/1024:.1f} KB)")
        return {"FINISHED"}


class INTERVERSE_OT_export_and_register(Operator):
    bl_idname = "interverse.export_and_register"
    bl_label = "Export & Register in Avatar Studio"
    bl_description = "Export self-describing GLB + thumbnail and register into Avatar Studio (pnpm avatar:onboard or packs/)"

    def execute(self, context):
        obj = context.active_object
        if obj is None or obj.type != "MESH":
            self.report({"ERROR"}, "Select a mesh object to export.")
            return {"CANCELLED"}
        props = context.scene.interverse_avatar
        prefs = get_prefs(context)
        pack_id = _slugify(props.export_pack_id or (prefs.default_pack_id if prefs else "creator-pack"))
        out_dir = _resolve_export_dir(context)
        slug = _slugify(props.asset_id or obj.name)
        exp = export_self_describing_glb(
            obj=obj,
            out_glb_path=out_dir / f"{slug}.glb",
            props=props,
            render_thumbnail=bool(prefs.auto_embed_thumbnail if prefs else True),
        )
        reg = register_in_avatar_studio(
            glb_path=exp["glb_path"],
            pack_id=pack_id,
            thumb_path=exp.get("thumb_path"),
            extras=exp["extras"],
            context=context,
        )
        self.report({"INFO"}, f"Registered in pack '{reg['pack_id']}' via {reg['method']}.")
        return {"FINISHED"}


CLASSES = (
    INTERVERSE_OT_render_thumbnail,
    INTERVERSE_OT_export_glb,
    INTERVERSE_OT_export_and_register,
)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
