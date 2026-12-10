"""View3D N-Panel UI (`Interverse` tab) with 5 clean collapsible sub-panels."""

from __future__ import annotations

import bpy
from bpy.types import Panel

from .addon_prefs import get_prefs, resolve_engine_root

TAB_CATEGORY = "Interverse"


class INTERVERSE_PT_setup_pose(Panel):
    bl_label = "Setup & Pose QA"
    bl_idname = "INTERVERSE_PT_setup_pose"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = TAB_CATEGORY
    bl_order = 0

    def draw(self, context):
        layout = self.layout
        props = context.scene.interverse_avatar
        prefs = get_prefs(context)

        # Workspace connection badge
        row = layout.row(align=True)
        if prefs and prefs.workspace_mode == "STANDALONE":
            row.label(text="Mode: Standalone Creator", icon="EXPORT")
        else:
            root = resolve_engine_root(context)
            if root is not None:
                row.label(text=f"Repo: {root.name}", icon="CHECKMARK")
            else:
                row.label(text="Repo not linked (Prefs)", icon="ERROR")

        # Spawn Mannequin
        box = layout.box()
        box.label(text="Studio Mannequin & Sockets", icon="ARMATURE_DATA")
        box.prop(props, "mannequin_body")
        if props.mannequin_body == "custom":
            box.prop(props, "custom_body_slug")
        box.prop(props, "spawn_sockets")
        box.operator("interverse.spawn_mannequin", icon="OUTLINER_OB_ARMATURE")

        # Live Pose QA Switcher
        pbox = layout.box()
        pbox.label(text="Pose QA Switcher", icon="POSE_HLT")
        pbox.prop(props, "pose_preset", text="")
        row = pbox.row(align=True)
        row.operator("interverse.apply_pose_qa", text="Apply Pose", icon="PLAY")
        row.operator("interverse.reset_pose", text="A-Pose", icon="LOOP_BACK")

        grid = pbox.grid_flow(row_major=True, columns=4, even_columns=True, align=True)
        for pid, lbl in (
            ("A_POSE", "A"),
            ("T_POSE", "T"),
            ("IDLE", "Idle"),
            ("WALK", "Walk"),
            ("RUN", "Run"),
            ("CROUCH", "Crouch"),
            ("SIT", "Sit"),
            ("WAVE", "Wave"),
        ):
            op = grid.operator("interverse.apply_pose_qa", text=lbl)
            op.preset = pid


class INTERVERSE_PT_authoring(Panel):
    bl_label = "Authoring"
    bl_idname = "INTERVERSE_PT_authoring"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = TAB_CATEGORY
    bl_order = 1

    def draw(self, context):
        layout = self.layout
        props = context.scene.interverse_avatar

        # Armour Toolkit
        abox = layout.box()
        abox.label(text="Custom Armour", icon="MOD_SOLIDIFY")
        abox.prop(props, "armour_zone_mode", text="Zone")
        abox.operator("interverse.armour_skin_zone", icon="BONE_DATA")
        row = abox.row(align=True)
        row.prop(props, "armour_clearance_mm")
        row.operator("interverse.armour_inflate_clearance", text="Inflate", icon="MOD_DISPLACE")
        abox.prop(props, "armour_hardware_materials", text="Hardware")
        abox.operator("interverse.armour_tag_hardware", icon="PINNED")

        # Skin-Tight Clothing & Dual-Sex Refit
        cbox = layout.box()
        cbox.label(text="Skin-Tight & Dual-Sex Refit", icon="MOD_CLOTH")
        cbox.prop(props, "clothing_clearance_mm")
        row = cbox.row(align=True)
        row.operator("interverse.conform_skin_tight", icon="MOD_SHRINKWRAP")
        row.operator("interverse.author_tuck_boots", text="TuckBoots", icon="SHAPEKEY_DATA")
        row2 = cbox.row(align=True)
        row2.prop(props, "refit_source_sex", text="")
        row2.label(text="->")
        row2.prop(props, "refit_target_sex", text="")
        cbox.operator("interverse.refit_dual_sex", icon="ARROW_LEFTRIGHT")

        # Accessories, Horns & Ears Studio
        hbox = layout.box()
        hbox.label(text="Sockets, Horns & Ears", icon="EMPTY_ARROWS")
        hbox.prop(props, "target_socket")
        row = hbox.row(align=True)
        row.operator("interverse.snap_to_socket", icon="SNAP_ON")
        row.operator("interverse.convert_head_skinned", text="Head-Skinned", icon="ARMATURE_DATA")
        hbox.separator()
        hbox.prop(props, "head_attachment_kind", expand=True)
        row2 = hbox.row(align=True)
        row2.operator("interverse.align_head_attachment", text="Align & Clean", icon="MOD_MIRROR")
        row2.operator("interverse.toggle_mirror_preview", text="X-Mirror", icon="MOD_MIRROR")
        hbox.operator("interverse.bake_head_mask", icon="BRUSH_DATA")

        # Hair Studio
        hair_box = layout.box()
        hair_box.label(text="Hair Studio", icon="STRANDS")
        hair_box.operator("interverse.hair_align_scalp", icon="USER")
        row = hair_box.row(align=True)
        row.prop(props, "hair_crown_compression_mm", text="Crown mm")
        row.operator("interverse.hair_hat_crown_morph", text="fit.hatCrown", icon="SHAPEKEY_DATA")
        hair_box.operator("interverse.hair_bake_gradient_sectors", icon="COLOR")


class INTERVERSE_PT_cloth_dye(Panel):
    bl_label = "Cloth & Dye"
    bl_idname = "INTERVERSE_PT_cloth_dye"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = TAB_CATEGORY
    bl_order = 2

    def draw(self, context):
        layout = self.layout
        props = context.scene.interverse_avatar

        # NeDO Cloth Toolkit
        nbox = layout.box()
        nbox.label(text="NeDO Cloth Sim Toolkit", icon="PHYSICS")
        nbox.prop(props, "cloth_physics_enabled")
        nbox.prop(props, "nedo_enabled")
        col = nbox.column(align=True)
        col.prop(props, "nedo_target_verts")
        col.prop(props, "nedo_lining_max_dist")
        col.prop(props, "nedo_layer_order")
        col.prop(props, "nedo_layer_offset")
        col.prop(props, "nedo_pin_height_ratio")
        nbox.operator("interverse.nedo_init_pins", icon="GROUP_VERTEX")
        nbox.operator("interverse.nedo_bake_cage", icon="MOD_DECIM")

        # 3-Channel Dye Mask & PBR Packer
        dbox = layout.box()
        dbox.label(text="3-Channel Dye Mask & PBR", icon="MATERIAL")
        dbox.prop(props, "dye_enabled")
        dbox.prop(props, "dye_source_mode", text="Source")
        row = dbox.row(align=True)
        op0 = row.operator("interverse.assign_dye_channel", text="Set R (Pri)")
        op0.channel = 0
        op1 = row.operator("interverse.assign_dye_channel", text="Set G (Sec)")
        op1.channel = 1
        op2 = row.operator("interverse.assign_dye_channel", text="Set B (Acc)")
        op2.channel = 2

        col = dbox.column(align=True)
        col.prop(props, "dye_resolution")
        r1 = col.row(align=True)
        r1.prop(props, "dye_label_r", text="")
        r1.prop(props, "dye_color_r", text="")
        r2 = col.row(align=True)
        r2.prop(props, "dye_label_g", text="")
        r2.prop(props, "dye_color_g", text="")
        r3 = col.row(align=True)
        r3.prop(props, "dye_label_b", text="")
        r3.prop(props, "dye_color_b", text="")
        dbox.prop(props, "dye_mask_path")
        row_b = dbox.row(align=True)
        row_b.operator("interverse.bake_dye_mask", icon="IMAGE_DATA")
        row_b.operator("interverse.pack_pbr_orm", text="Pack MR", icon="NODE_TEXTURE")


class INTERVERSE_PT_body_wizard(Panel):
    bl_label = "Body Wizard"
    bl_idname = "INTERVERSE_PT_body_wizard"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = TAB_CATEGORY
    bl_order = 3
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        props = context.scene.interverse_avatar

        layout.prop(props, "body_wizard_mode", expand=True)
        box = layout.box()
        box.prop(props, "body_variant_slug")
        box.prop(props, "body_variant_base_slug")
        row = box.row(align=True)
        row.prop(props, "body_variant_gender", text="")
        row.prop(props, "body_variant_chest_label", text="")
        box.prop(props, "body_lock_neck_seam")

        if props.body_wizard_mode == "TYPE_A":
            col = layout.column(align=True)
            col.label(text="Type A: Morphed Base Variant", icon="MOD_SIMPLEDEFORM")
            col.operator("interverse.body_duplicate_base", icon="DUPLICATE")
            col.operator("interverse.body_bake_variant", icon="EXPORT")
        else:
            col = layout.column(align=True)
            col.label(text="Type B: Custom Body (5 Steps)", icon="OUTLINER_OB_ARMATURE")
            col.operator("interverse.body_wizard_step1", icon="MOD_REMESH")
            col.operator("interverse.body_wizard_step2", icon="IMAGE_ALPHA")
            col.operator("interverse.body_wizard_step3", icon="EMPTY_ARROWS")
            col.operator("interverse.body_wizard_step4", icon="SHAPEKEY_DATA")
            col.operator("interverse.body_wizard_step5", icon="MOD_CLOTH")


class INTERVERSE_PT_validate_export(Panel):
    bl_label = "Validate & Export"
    bl_idname = "INTERVERSE_PT_validate_export"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = TAB_CATEGORY
    bl_order = 4

    def draw(self, context):
        layout = self.layout
        props = context.scene.interverse_avatar

        # Asset Metadata
        mbox = layout.box()
        mbox.label(text="Asset Metadata (extras.interverseAsset v1)", icon="PROPERTIES")
        mbox.prop(props, "asset_id")
        mbox.prop(props, "asset_name")
        row = mbox.row(align=True)
        row.prop(props, "asset_category", text="")
        row.prop(props, "asset_version", text="")
        if props.asset_category == "wearable":
            mbox.prop(props, "asset_slot")
            mbox.prop(props, "asset_binding")
            frow = mbox.row(align=True)
            frow.prop(props, "target_family_female", toggle=True)
            frow.prop(props, "target_family_male", toggle=True)
            mbox.prop(props, "extra_families")
            row2 = mbox.row(align=True)
            row2.prop(props, "layer_rank")
            row2.prop(props, "covers_feet")
            if props.asset_slot in ("feet", "feet.socks"):
                row3 = mbox.row(align=True)
                row3.prop(props, "tucks_legwear")
                row3.prop(props, "footwear_lift")
            mbox.prop(props, "tint_enabled")
            if props.tint_enabled:
                trow = mbox.row(align=True)
                trow.prop(props, "tint_material", text="")
                trow.prop(props, "tint_color", text="")

        # Preflight Validation
        vbox = layout.box()
        vbox.label(text=f"Preflight: {props.validation_summary}", icon="CHECKMARK")
        row = vbox.row(align=True)
        row.operator("interverse.validate_asset", icon="VIEWZOOM")
        row.operator("interverse.autofix_asset", icon="TOOL_SETTINGS")
        for item in props.validation_items:
            icon = "CHECKMARK" if item.severity == "PASS" else ("ERROR" if item.severity == "WARN" else "CANCEL")
            r = vbox.row()
            r.label(text=f"[{item.code}] {item.message}", icon=icon)

        # Export & Register
        ebox = layout.box()
        ebox.label(text="Export & Avatar Studio Register", icon="EXPORT")
        ebox.prop(props, "export_output_dir")
        prefs = get_prefs(context)
        is_standalone = bool(prefs and prefs.workspace_mode == "STANDALONE")
        repo_ready = (not is_standalone) and (resolve_engine_root(context) is not None)
        if not is_standalone:
            ebox.prop(props, "export_pack_id")
        ebox.operator("interverse.render_thumbnail", icon="RENDER_STILL")
        ebox.operator("interverse.export_glb", icon="EXPORT")
        if not is_standalone:
            reg_row = ebox.row()
            reg_row.enabled = repo_ready
            reg_row.operator("interverse.export_and_register", icon="FILE_REFRESH")
        else:
            ebox.label(text="Standalone mode: drag exported GLB into Avatar Studio.", icon="INFO")


CLASSES = (
    INTERVERSE_PT_setup_pose,
    INTERVERSE_PT_authoring,
    INTERVERSE_PT_cloth_dye,
    INTERVERSE_PT_body_wizard,
    INTERVERSE_PT_validate_export,
)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
