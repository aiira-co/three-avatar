"""Automated Blender 5.3+ headless test suite for `interverse_avatar_creator`.

Run with:
  /Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup --python-exit-code 1 \
    --python /Users/primus-tech_01/Interverse/Framework/three-avatar/tools/blender/interverse_avatar_creator/tests/test_addon_headless.py
"""

from __future__ import annotations

import json
import math
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector

# Add tools/blender to sys.path so `interverse_avatar_creator` imports cleanly headlessly
ADDON_PARENT = Path(__file__).resolve().parents[2]
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

import interverse_avatar_creator as addon
from interverse_avatar_creator import (
    constants,
    exporter,
    glb_utils,
    scene_setup,
    tools_accessories,
    tools_armour,
    tools_body,
    tools_clothing,
    tools_dye_pbr,
    tools_hair,
    validator,
)

# Deterministic output folder so QA verifier can also inspect & run `pnpm avatar:onboard` on outputs
OUT_DIR = Path("/tmp/interverse_addon_test_output")


def _reset_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _create_uv_mesh(name: str, bm: bmesh.types.BMesh, mat_name: str = "TestMaterial", color=(0.72, 0.52, 0.38, 1.0)) -> bpy.types.Object:
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    uv_layer = bm.loops.layers.uv.verify()
    # Clean planar/cylindrical UV unwrap so every face has valid [0..1] UVs
    xs = [v.co.x for v in bm.verts]
    zs = [v.co.z for v in bm.verts]
    x_min, x_max = min(xs), max(xs)
    z_min, z_max = min(zs), max(zs)
    dx = max(x_max - x_min, 1e-4)
    dz = max(z_max - z_min, 1e-4)
    for f in bm.faces:
        for loop in f.loops:
            u = (loop.vert.co.x - x_min) / dx * 0.8 + 0.1
            v = (loop.vert.co.z - z_min) / dz * 0.8 + 0.1
            loop[uv_layer].uv = (u, v)

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()

    mat = bpy.data.materials.new(mat_name)
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF") if nt else None
    if bsdf:
        bsdf.inputs["Base Color"].default_value = color
        bsdf.inputs["Roughness"].default_value = 0.72
    me.materials.append(mat)

    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _make_torso_garment(name: str = "TestGarment", z_center: float = 0.68, height: float = 0.24, radius: float = 0.115) -> bpy.types.Object:
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm,
        cap_ends=False,
        cap_tris=False,
        segments=24,
        radius1=radius * 1.08,
        radius2=radius,
        depth=height,
        matrix=Matrix.Translation((0.0, 0.0, z_center)),
    )
    bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=3, use_grid_fill=True)
    return _create_uv_mesh(name, bm, mat_name=f"{name}_Mat")


def _make_skirt_garment(name: str = "TestSkirt") -> bpy.types.Object:
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm,
        cap_ends=False,
        cap_tris=False,
        segments=28,
        radius1=0.22,
        radius2=0.115,
        depth=0.38,
        matrix=Matrix.Translation((0.0, 0.0, 0.39)),
    )
    bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=4, use_grid_fill=True)
    return _create_uv_mesh(name, bm, mat_name="SkirtFabric")


def test_01_register_unregister() -> None:
    addon.register()
    assert hasattr(bpy.types.Scene, "interverse_avatar"), "Scene.interverse_avatar property missing"
    assert hasattr(bpy.ops.interverse, "spawn_mannequin"), "spawn_mannequin operator missing"
    assert hasattr(bpy.ops.interverse, "export_glb"), "export_glb operator missing"
    addon.unregister()
    assert not hasattr(bpy.types.Scene, "interverse_avatar"), "Scene.interverse_avatar not cleaned up"
    # Re-register cleanly (verifies reload support)
    addon.register()
    assert hasattr(bpy.types.Scene, "interverse_avatar"), "Re-registration failed"


def test_02_spawn_mannequin_and_pose_qa() -> None:
    _reset_scene()
    res = scene_setup.spawn_mannequin(slug="female", spawn_sockets=True)
    body, rig, sockets = res["body"], res["rig"], res["sockets"]
    assert body is not None and body.type == "MESH", "Mannequin body missing"
    assert rig is not None and rig.type == "ARMATURE", "Mannequin rig missing"
    assert len(sockets) >= 11, f"Expected >= 11 sockets, got {len(sockets)}"
    socket_ids = {s.get("interverseSocketId") for s in sockets}
    for req in ("scalp", "hat", "glasses", "mask", "headband", "ear.left", "ear.right", "back", "wrist.left", "wrist.right", "ankle.right", "mouth"):
        assert req in socket_ids, f"Missing required socket '{req}'"

    # Cycle through all Pose QA presets
    for preset in constants.POSE_QA_PRESETS.keys():
        p_res = scene_setup.apply_pose_qa(rig, preset)
        assert p_res["preset"] == preset
        if preset != "A_POSE":
            assert len(p_res["posedBones"]) >= 2, f"Pose {preset} did not rotate Mixamo bones"
    # Verify clean reset to A_POSE
    scene_setup.apply_pose_qa(rig, "A_POSE")
    for pb in rig.pose.bones:
        assert pb.rotation_euler.x == 0.0 and pb.rotation_euler.y == 0.0 and pb.rotation_euler.z == 0.0


def test_03_armour_rigid_plate_and_hybrid_export() -> None:
    _reset_scene()
    m_res = scene_setup.spawn_mannequin(slug="female", spawn_sockets=True)
    body, rig = m_res["body"], m_res["rig"]

    # Build 2-island armour cuirass + shoulder pauldron with a packed BaseColor texture so runtime dye shaders have a map
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=0.14, matrix=Matrix.Translation((0.0, -0.04, 0.72)) @ Matrix.Diagonal((1.4, 0.9, 1.3, 1.0)))
    bmesh.ops.create_uvsphere(bm, u_segments=12, v_segments=8, radius=0.055, matrix=Matrix.Translation((0.13, 0.0, 0.77)))
    armour = _create_uv_mesh("KnightCuirass", bm, mat_name="KnightSteelPlate", color=(0.58, 0.60, 0.64, 1.0))
    steel_tex_path = OUT_DIR / "knight-steel-basecolor.png"
    import numpy as np
    steel_arr = np.full((64, 64, 3), [196, 200, 208], dtype=np.uint8)
    tools_dye_pbr._save_rgb_png_blender(steel_arr, steel_tex_path)
    mat_steel = armour.data.materials[0]
    nt = mat_steel.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    tex_node = nt.nodes.new("ShaderNodeTexImage")
    tex_node.image = bpy.data.images.load(str(steel_tex_path))
    tex_node.image.pack()
    nt.links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])

    # Inflate outer clearance + Rigid Plate centroid-anchor skinning + hybrid hardware pin
    inf = tools_armour.inflate_armour_clearance(armour, clearance_mm=9.5, body=body)
    assert inf["clearance_mm"] == 9.5
    skin_res = tools_armour.tag_armour_zone(armour, mode="RIGID_PLATE", body=body, rig=rig)
    assert skin_res["islands"] == 2, f"Expected 2 rigid plate islands, got {skin_res['islands']}"
    # Verify every vertex has exactly 1 bone weight == 1.0 (zero shear!)
    bone_names = {b.name for b in rig.data.bones}
    vg_names = {vg.index: vg.name for vg in armour.vertex_groups}
    for v in armour.data.vertices:
        bw = [g.weight for g in v.groups if vg_names.get(g.group) in bone_names and g.weight > 1e-6]
        assert len(bw) == 1 and abs(bw[0] - 1.0) < 1e-5, f"Rigid plate vertex {v.index} not single-bone locked: {bw}"

    hw_res = tools_armour.tag_hybrid_plate_hardware(armour, hardware_materials=["plate", "steel"])
    assert hw_res["pinnedVerts"] == len(armour.data.vertices)

    # Set scene properties and test 3-channel dye mask bake + self-describing GLB export + preflight validation
    props = bpy.context.scene.interverse_avatar
    props.asset_id = "test-knight-cuirass"
    props.asset_name = "Test Knight Cuirass"
    props.asset_category = "wearable"
    props.asset_slot = "upper.armor"
    props.asset_binding = "skinned"
    props.layer_rank = 5
    props.cloth_physics_enabled = False
    props.target_family_female = True
    props.target_family_male = False

    # Assign R/G/B dye channels & bake 512px PNG
    tools_dye_pbr.assign_dye_channel_to_selection(armour, 0)
    dye_png = OUT_DIR / "test-knight-cuirass-dye.png"
    dye_res = tools_dye_pbr.bake_dye_mask_png(armour, dye_png, source_mode="VERTEX_GROUPS", size=512)
    assert Path(dye_res["pngPath"]).is_file(), "Dye mask PNG not written"
    assert dye_res["maxChannelSum"] <= 255, f"Dye R+G+B overflow: {dye_res['maxChannelSum']}"
    assert len(dye_res["colors"]) == 3 and all(c.startswith("#") and len(c) == 7 for c in dye_res["colors"])
    props.dye_enabled = True
    props.dye_mask_path = dye_res["pngPath"]
    props.dye_color_r = dye_res["colorsRgb"][0]
    props.dye_color_g = dye_res["colorsRgb"][1]
    props.dye_color_b = dye_res["colorsRgb"][2]

    # Export self-describing GLB + 256x256 WebP thumbnail
    out_glb = OUT_DIR / "test-knight-cuirass.glb"
    exp = exporter.export_self_describing_glb(armour, out_glb, armature=rig, props=props, render_thumbnail=True)
    assert Path(exp["glb_path"]).is_file(), "Exported GLB missing"
    assert exp["thumb_path"] and Path(exp["thumb_path"]).is_file(), "Rendered WebP thumbnail missing"
    assert Path(exp["thumb_path"]).stat().st_size > 200, "WebP thumbnail empty"

    # Verify extras.interverseAsset v1 round-trip
    read_back = glb_utils.read_interverse_asset_extras(out_glb)
    assert read_back is not None, "extras.interverseAsset missing from GLB"
    assert read_back["schema"] == "interverse.avatar.asset.v1"
    assert read_back["slot"] == "upper.armor"
    assert read_back["binding"] == "skinned"
    assert read_back["clothPhysics"] is False
    assert read_back["layer"]["rank"] == 5
    assert read_back.get("thumbnailDataUri", "").startswith("data:image/webp;base64,")
    assert read_back.get("dye", {}).get("maskDataUri", "").startswith("data:image/png;base64,")

    # Run full preflight validator including GLB binary & IBM parity <= 1e-4 check!
    val_items = validator.validate_asset(
        armour,
        armature=rig,
        glb_path=out_glb,
        category="wearable",
        binding="skinned",
    )
    errors = [v for v in val_items if v.severity == "ERROR"]
    assert not errors, f"Preflight errors on exported knight cuirass: {[e.to_dict() for e in errors]}"


def test_04_skin_tight_conform_tuck_and_dual_sex_refit() -> None:
    _reset_scene()
    m_res = scene_setup.spawn_mannequin(slug="female", spawn_sockets=False)
    body, rig = m_res["body"], m_res["rig"]

    dress = _make_torso_garment("SkinTightDress", z_center=0.52, height=0.52, radius=0.095)
    c_res = tools_clothing.conform_skin_tight(dress, body=body, rig=rig, clearance_mm=6.5, transfer_weights=True)
    assert c_res["weightedVerts"] == len(dress.data.vertices)
    assert c_res["clothPhysics"] is False

    tuck = tools_clothing.author_tuck_into_boots_morph(dress, calf_top_z=0.35)
    assert tuck["shapeKey"] == "TuckIntoBoots"
    assert "TuckIntoBoots" in dress.data.shape_keys.key_blocks

    regions = tools_clothing.tag_covers_body_regions(dress, ["preview.feet"])
    assert regions == ["preview.feet"]

    # 1-Click Female -> Male Dual-Sex Refit
    refit = tools_clothing.refit_garment_between_bodies(dress, source_slug="female", target_slug="male", clearance_mm=7.5)
    assert refit["refitObject"] is not None
    assert refit["refitObject"].find_armature() == refit["targetRig"]


def test_05_nedo_cloth_pin_and_manifold_cage() -> None:
    _reset_scene()
    m_res = scene_setup.spawn_mannequin(slug="female", spawn_sockets=False)
    body, rig = m_res["body"], m_res["rig"]

    skirt = _make_skirt_garment("FlowySkirt")
    tools_clothing.conform_skin_tight(skirt, body=body, rig=rig, clearance_mm=8.0, transfer_weights=True)

    cage = tools_clothing.bake_nedo_sim_cage(
        skirt,
        target_verts=320,
        lining_max_dist=0.008,
        layer_order=0,
        layer_offset=0.002,
        create_preview_mesh=True,
    )
    assert cage["simVerts"] <= 350 and cage["simVerts"] >= 20
    assert 0 < cage["pinnedVerts"] < cage["simVerts"]
    assert skirt.data.attributes.get("_CLOTH_PIN") is not None
    assert skirt.data.color_attributes.get("_NEDO_HEATMAP") is not None
    assert cage["previewObject"] is not None

    out_glb = OUT_DIR / "test-flowy-skirt-nedo.glb"
    props = bpy.context.scene.interverse_avatar
    props.asset_id = "test-flowy-skirt"
    props.asset_name = "Test Flowy Skirt"
    props.asset_category = "wearable"
    props.asset_slot = "lower.base"
    props.asset_binding = "skinned"
    props.cloth_physics_enabled = True
    props.nedo_enabled = True
    props.dye_enabled = False

    exporter.export_self_describing_glb(skirt, out_glb, armature=rig, props=props, render_thumbnail=False)
    gltf, _ = glb_utils.read_glb(out_glb)
    mesh_node = next(n for n in gltf["nodes"] if "mesh" in n)
    assert isinstance(mesh_node.get("extras", {}).get("nedoCloth"), dict), "node extras.nedoCloth not written as JSON object"
    assert mesh_node["extras"]["nedoCloth"]["version"] == 1
    mesh_obj_gltf = gltf["meshes"][mesh_node["mesh"]]
    assert isinstance(mesh_obj_gltf.get("extras", {}).get("nedoCloth"), dict), "mesh extras.nedoCloth missing"
    assert mesh_obj_gltf["extras"]["nedoCloth"]["version"] == 1

    val_items = validator.validate_asset(skirt, armature=rig, glb_path=out_glb, nedo_enabled=True)
    errors = [v for v in val_items if v.severity == "ERROR"]
    assert not errors, f"NeDO skirt preflight errors: {[e.to_dict() for e in errors]}"


def test_06_horn_ear_mask_and_socket_accessory() -> None:
    _reset_scene()
    scene_setup.spawn_mannequin(slug="female", spawn_sockets=True)

    # Create a horn cone offset to -X to verify canonical left-side flip + root pivot + _MASK bake
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=14,
        radius1=0.025,
        radius2=0.004,
        depth=0.14,
        matrix=Matrix.Translation((-0.08, 0.0, 0.12)) @ Matrix.Rotation(math.radians(-22), 4, "Y"),
    )
    horn = _create_uv_mesh("TestDemonHorn", bm, mat_name="HornMat")

    align_res = tools_accessories.align_canonical_left_head_attachment(horn, kind="horn", normalize_size=True)
    assert align_res["kind"] == "horn"
    # Verify X-Mirror preview toggle
    assert tools_accessories.toggle_head_attachment_mirror_preview(horn) is True
    assert tools_accessories.toggle_head_attachment_mirror_preview(horn) is False

    mask_res = tools_accessories.bake_head_attachment_mask(horn, kind="horn", apply_preview_tint=True)
    assert horn.data.attributes.get("_MASK") is not None
    assert horn.data.color_attributes.get("Color") is not None
    assert mask_res["tipRange"][1] > 0.7

    out_glb = OUT_DIR / "test-demon-horn.glb"
    exporter.export_self_describing_glb(
        horn,
        out_glb,
        overrides={
            "id": "test-demon-horn",
            "name": "Test Demon Horn",
            "category": "head-attachment",
            "headAttachment": {"kind": "horn", "defaultScale": 1.0, "defaultOffset": [0.0, 0.0, 0.0]},
        },
        render_thumbnail=True,
    )
    val_items = validator.validate_asset(horn, glb_path=out_glb, category="head-attachment", binding="socket")
    errors = [v for v in val_items if v.severity == "ERROR"]
    assert not errors, f"Horn preflight errors: {[e.to_dict() for e in errors]}"


def test_07_hair_scalp_hatcrown_and_sectors() -> None:
    _reset_scene()
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=18, v_segments=12, radius=0.11, matrix=Matrix.Translation((0.0, 0.0, 0.5)))
    hair = _create_uv_mesh("TestAnimeHair", bm, mat_name="HairMat")

    al = tools_hair.align_hair_to_scalp(hair, target_slug="female")
    assert al["targetSlug"] == "female"
    hc = tools_hair.generate_hat_crown_morph(hair, compression_mm=14.0, target_slug="female")
    assert hc["shapeKey"] == "fit.hatCrown" and hc["affectedVerts"] > 0
    gs = tools_hair.bake_hair_gradient_and_sectors(hair, target_slug="female")
    assert sum(gs["sectorCounts"]) == len(hair.data.vertices)
    assert hair.data.color_attributes.get("HAIR_GRADIENT") is not None
    assert hair.data.color_attributes.get("_HAIR_SECTORS") is not None


def test_08_body_type_a_morphed_variant() -> None:
    _reset_scene()
    dup = tools_body.duplicate_base_body_for_variant(
        base_slug="female",
        variant_slug="athletic-female",
        lock_neck_seam=True,
    )
    var_body = dup["variantBody"]
    kb = var_body.data.shape_keys.key_blocks["BaseBodyVariant"]
    # Simulate artist sculpting broader shoulders & subtly touching neck to verify neck-lock enforces zero delta!
    for i in range(len(var_body.data.vertices)):
        co = kb.data[i].co
        if 0.62 <= co.z <= 0.84:
            co.x *= 1.07
            kb.data[i].co = co

    res = tools_body.bake_body_variant(
        body_obj=var_body,
        variant_slug="athletic-female",
        base_slug="female",
        gender="female",
        chest_label="Bust",
        lock_neck_seam=True,
        out_dir=OUT_DIR / "body-type-a",
        render_thumbnail=True,
    )
    assert Path(res["glbPath"]).is_file(), "Type A GLB missing"
    assert Path(res["deltaJsonPath"]).is_file(), "Type A sparse delta JSON missing"
    assert res["deltaVertCount"] > 0, "Expected non-zero sculpted deltas"
    assert res["bodyVariant"]["wearableFamily"] == "interverse:family/studio-female@1.0.0"

    # Verify canonical `AvatarBody` node name inside exported Type A GLB (required by AvatarRuntime)
    gltf_a, _ = glb_utils.read_glb(res["glbPath"])
    node_names_a = [n.get("name") for n in gltf_a.get("nodes", []) if "mesh" in n]
    assert "AvatarBody" in node_names_a, f"Expected canonical 'AvatarBody' node in Type A GLB, got {node_names_a}"

    # Verify exact SparseBodyVariantDelta contract
    delta_doc = json.loads(Path(res["deltaJsonPath"]).read_text(encoding="utf-8"))
    assert delta_doc["version"] == 1
    assert delta_doc["morphName"] == "BaseBodyVariant"
    assert isinstance(delta_doc["vertexIndices"], list) and len(delta_doc["vertexIndices"]) == res["deltaVertCount"]
    assert isinstance(delta_doc["deltas"], list) and len(delta_doc["deltas"]) == res["deltaVertCount"] * 3

    # Verify seam.neck zero-delta lock passes validator
    val_items = validator.validate_asset(
        var_body,
        armature=var_body.find_armature(),
        category="body-variant",
        binding="skinned",
        check_neck_lock=True,
    )
    errors = [v for v in val_items if v.severity == "ERROR"]
    assert not errors, f"Type A body variant preflight errors: {[e.to_dict() for e in errors]}"


def test_09_body_type_b_custom_body_wizard() -> None:
    _reset_scene()
    # Synthesize a brand-new 1.65m custom body & rig to test full 5-step normalization, skinMask, sockets, profile, blendshapes
    body, rig = scene_setup._synthesize_fallback_mannequin("custom-hero")
    # Scale up to 1.65m to verify Step 1 normalizes cleanly back to 1.00m
    body.scale = (1.65, 1.65, 1.65)
    bpy.context.view_layer.update()

    s1 = tools_body.wizard_step1_normalize_custom_body(body, rig_obj=rig)
    assert len(s1["missingMixamoBones"]) == 0, f"Missing Mixamo bones: {s1['missingMixamoBones']}"
    assert len(s1["regions"]) == 2 and s1["regions"][1]["id"] == "preview.feet"
    assert s1["regions"][1]["indexCount"] > 0, "Expected foot triangles ordered into preview.feet"

    type_b_dir = OUT_DIR / "body-type-b"
    s2 = tools_body.wizard_step2_generate_skin_mask(body, type_b_dir / "studio-custom-hero-skin-mask-v1.png", size=256)
    assert Path(s2["skinMaskPath"]).is_file()

    profile_json = type_b_dir / "studio-custom-hero-profile.json"
    s3 = tools_body.wizard_step3_raycast_sockets_and_profile(
        body,
        rig_obj=rig,
        slug="custom-hero",
        gender="neutral",
        chest_label="Torso",
        out_json_path=profile_json,
    )
    assert profile_json.is_file()
    assert len(s3["sockets"]) >= 11
    prof = s3["profile"]
    for key in ("gender", "chestLabel", "mouthZ", "eye", "brow", "ear", "lidStyle", "scalp", "craftedAccessories", "skull"):
        assert key in prof, f"StudioBodyProfile missing key '{key}'"
    assert isinstance(prof["scalp"].get("ear"), dict), "StudioBodyProfile.scalp missing required 'ear'"
    for sk_key in ("width", "height", "depth", "centerY", "templeHalfWidth", "eyeHeight", "crownY"):
        assert sk_key in prof["skull"], f"StudioBodyProfile.skull missing key '{sk_key}'"

    head_json = type_b_dir / "head-archetypes-custom-hero.json"
    s4 = tools_body.wizard_step4_transfer_blendshapes(
        body,
        source_slug="female",
        out_head_json_path=head_json,
        lock_neck_seam=True,
    )
    assert head_json.is_file()
    assert s4["transferredKeys"] >= 2
    head_data = json.loads(head_json.read_text(encoding="utf-8"))
    assert head_data["vertexCount"] == len(body.data.vertices)

    # Export real Type B custom body GLB for live Avatar Studio & CLI QA
    custom_glb_path = type_b_dir / "test-custom-body-v1.glb"
    exp_b = exporter.export_self_describing_glb(
        obj=body,
        out_glb_path=custom_glb_path,
        armature=rig,
        overrides={
            "id": "interverse:family/studio-custom-hero",
            "version": "1.0.0",
            "name": "Custom Hero",
            "category": "body-custom",
        },
        render_thumbnail=True,
        out_thumb_path=type_b_dir / "test-custom-body-v1.webp",
    )
    assert Path(exp_b["glb_path"]).is_file(), "Type B custom body GLB missing"
    gltf_b, _ = glb_utils.read_glb(custom_glb_path)
    b_node_names = [n.get("name") for n in gltf_b.get("nodes", []) if "mesh" in n]
    assert "AvatarBody" in b_node_names, f"Type B GLB missing canonical 'AvatarBody' node: {b_node_names}"
    b_extras = glb_utils.read_interverse_asset_extras(custom_glb_path)
    assert b_extras is not None and b_extras["category"] == "body-custom"
    assert isinstance(b_extras.get("bodyProfile"), dict), "Type B GLB missing extras.bodyProfile"
    bc = b_extras.get("bodyCustom")
    assert isinstance(bc, dict), "Type B GLB missing extras.bodyCustom"
    assert bc.get("skinMaskDataUri", "").startswith("data:image/png;base64,"), "bodyCustom missing skinMaskDataUri"
    assert isinstance(bc.get("regions"), list) and len(bc["regions"]) == 2, "bodyCustom missing regions"
    assert isinstance(bc.get("sockets"), list) and len(bc["sockets"]) >= 11, "bodyCustom missing sockets"
    for sock in bc["sockets"]:
        assert sock["bone"] == sock["bone"].lower(), f"Expected lowercase humanoidRig socket bone, got {sock}"


def test_10_packs_fallback_manifest_contract() -> None:
    """Verify fallback drop-in pack registration (wearable, head-attachment, body-custom) and Standalone mode."""
    from types import SimpleNamespace
    from unittest.mock import patch
    from interverse_avatar_creator import addon_prefs

    # Verify Standalone Creator mode strictly suppresses engine repo resolution
    fake_standalone = SimpleNamespace(workspace_mode="STANDALONE", engine_repo_root="/Users/primus-tech_01/Interverse/interverse-engine")
    with patch.object(addon_prefs, "get_prefs", return_value=fake_standalone):
        assert addon_prefs.resolve_engine_root() is None, "STANDALONE mode must return None from resolve_engine_root()"

    fake_repo = OUT_DIR / "fake-engine-repo"
    packs_dir = fake_repo / "public/assets/avatar-prototype/packs"
    packs_dir.mkdir(parents=True, exist_ok=True)

    horn_glb = OUT_DIR / "test-demon-horn.glb"
    horn_thumb = OUT_DIR / "test-demon-horn.webp"
    cuirass_glb = OUT_DIR / "test-knight-cuirass.glb"
    cuirass_thumb = OUT_DIR / "test-knight-cuirass.webp"
    custom_body_glb = OUT_DIR / "body-type-b/test-custom-body-v1.glb"
    custom_body_thumb = OUT_DIR / "body-type-b/test-custom-body-v1.webp"

    with patch.object(exporter, "resolve_engine_root", return_value=fake_repo), \
         patch.object(exporter, "resolve_packs_dir", return_value=packs_dir):
        r_ha = exporter.register_in_avatar_studio(
            glb_path=horn_glb,
            pack_id="qa-pack",
            thumb_path=horn_thumb,
            extras={
                "id": "test-demon-horn",
                "name": "Test Demon Horn",
                "category": "head-attachment",
                "headAttachment": {"kind": "horn"},
            },
        )
        assert r_ha["method"] == "packs_fallback"
        r_w = exporter.register_in_avatar_studio(
            glb_path=cuirass_glb,
            pack_id="qa-pack",
            thumb_path=cuirass_thumb,
            extras=glb_utils.read_interverse_asset_extras(cuirass_glb),
        )
        assert r_w["method"] == "packs_fallback"
        r_b = exporter.register_in_avatar_studio(
            glb_path=custom_body_glb,
            pack_id="qa-pack",
            thumb_path=custom_body_thumb,
            extras=glb_utils.read_interverse_asset_extras(custom_body_glb),
        )
        assert r_b["method"] == "packs_fallback"

    manifest = json.loads((packs_dir / "qa-pack/manifest.json").read_text(encoding="utf-8"))
    ha = manifest["headAttachments"][0]
    assert ha["glb"] == "test-demon-horn.glb", f"Expected manifest-relative glb, got {ha}"
    assert ha["thumb"] == "test-demon-horn.webp", f"Expected manifest-relative thumb, got {ha}"
    assert "file" not in ha and "thumbnail" not in ha
    w = manifest["wearables"][0]
    assert w["file"] == "test-knight-cuirass.glb", f"Expected manifest-relative file, got {w}"
    assert w["thumbnail"] == "test-knight-cuirass.webp", f"Expected manifest-relative thumbnail, got {w}"
    b = manifest["bodies"][0]
    assert b["file"] == "test-custom-body-v1.glb"
    assert b.get("skinMask") == "test-custom-body-v1-skin-mask.png"
    assert (packs_dir / "qa-pack/test-custom-body-v1-skin-mask.png").is_file()
    assert isinstance(b.get("regions"), list) and len(b["regions"]) == 2
    assert isinstance(b.get("sockets"), list) and len(b["sockets"]) >= 11


def main() -> None:
    if OUT_DIR.exists():
        shutil.rmtree(OUT_DIR)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    tests = [
        ("01_register_unregister", test_01_register_unregister),
        ("02_spawn_mannequin_and_pose_qa", test_02_spawn_mannequin_and_pose_qa),
        ("03_armour_rigid_plate_and_hybrid_export", test_03_armour_rigid_plate_and_hybrid_export),
        ("04_skin_tight_conform_tuck_and_dual_sex_refit", test_04_skin_tight_conform_tuck_and_dual_sex_refit),
        ("05_nedo_cloth_pin_and_manifold_cage", test_05_nedo_cloth_pin_and_manifold_cage),
        ("06_horn_ear_mask_and_socket_accessory", test_06_horn_ear_mask_and_socket_accessory),
        ("07_hair_scalp_hatcrown_and_sectors", test_07_hair_scalp_hatcrown_and_sectors),
        ("08_body_type_a_morphed_variant", test_08_body_type_a_morphed_variant),
        ("09_body_type_b_custom_body_wizard", test_09_body_type_b_custom_body_wizard),
        ("10_packs_fallback_manifest_contract", test_10_packs_fallback_manifest_contract),
    ]

    passed = 0
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"[PASS] {name}", flush=True)
            passed += 1
        except Exception as exc:
            print(f"[FAIL] {name}: {exc}", flush=True)
            traceback.print_exc()
            failed += 1

    print(f"\n=== INTERVERSE BLENDER 5.3 HEADLESS SUITE: {passed}/{len(tests)} PASSED, {failed} FAILED ===", flush=True)
    print(f"Sample exported GLB for CLI/Studio QA: {OUT_DIR / 'test-knight-cuirass.glb'}", flush=True)
    if failed > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
