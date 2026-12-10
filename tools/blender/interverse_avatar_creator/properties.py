"""Blender PropertyGroups for Interverse Avatar Creator N-Panel state and asset metadata."""

from __future__ import annotations

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)
from bpy.types import PropertyGroup

from .constants import CANONICAL_SOCKETS, POSE_QA_PRESETS, WARDROBE_SLOT_ITEMS


_SLOT_ITEMS = [(s[0], s[1], s[2]) for s in WARDROBE_SLOT_ITEMS]
_SOCKET_ITEMS = [(s[0], s[0], f"Attach to {s[0]} socket ({s[1]} bone)") for s in CANONICAL_SOCKETS]
_POSE_LABELS = {
    "A_POSE": ("A-Pose (Rest)", "Canonical 60-degree A-pose rest posture"),
    "T_POSE": ("T-Pose", "Arms raised horizontally for sleeve inspection"),
    "IDLE": ("Idle", "Natural relaxed studio idle posture"),
    "WALK": ("Walk", "Mid-stride walk deformation check"),
    "RUN": ("Run", "Dynamic run stride clipping check"),
    "CROUCH": ("Crouch", "Deep knee/hip crouch deformation check"),
    "SIT": ("Sit", "Seated 90-degree hip/knee check"),
    "WAVE": ("Wave", "Raised-arm wave shoulder/sleeve check"),
}
_POSE_ITEMS = [(k, _POSE_LABELS[k][0], _POSE_LABELS[k][1]) for k in POSE_QA_PRESETS.keys()]


class INTERVERSE_ValidationItem(PropertyGroup):
    severity: EnumProperty(
        name="Severity",
        items=[
            ("PASS", "Pass", "Check passed"),
            ("WARN", "Warn", "Non-blocking warning"),
            ("ERROR", "Error", "Blocking validation error"),
        ],
        default="PASS",
    )
    code: StringProperty(name="Code", default="")
    message: StringProperty(name="Message", default="")
    can_autofix: BoolProperty(name="Auto-Fixable", default=False)


class INTERVERSE_SceneProperties(PropertyGroup):
    # --- Setup & Pose QA ---
    mannequin_body: EnumProperty(
        name="Mannequin",
        description="Studio reference body to spawn",
        items=[
            ("female", "Studio Female", "Spawn canonical studio-female 65-joint Mixamo mannequin"),
            ("male", "Studio Male", "Spawn canonical studio-male 65-joint Mixamo mannequin"),
            ("custom", "Custom Body (Catalog/Pack)", "Spawn a custom body by slug from catalog.json or packs/"),
        ],
        default="female",
    )
    custom_body_slug: StringProperty(
        name="Custom Body Slug",
        description="Slug of a custom body in catalog.json or packs/",
        default="",
    )
    spawn_sockets: BoolProperty(
        name="Create Socket Empties",
        description="Create labeled Empty objects for all 11+ Avatar Studio sockets",
        default=True,
    )
    pose_preset: EnumProperty(
        name="Pose QA",
        description="Apply a procedural Mixamo QA pose to inspect clipping and skinning",
        items=_POSE_ITEMS,
        default="A_POSE",
    )

    # --- Asset Identity & Export Metadata ---
    asset_id: StringProperty(
        name="Asset ID",
        description="Unique slug or versioned ID (e.g. knight-cuirass or interverse:wearable/knight-cuirass)",
        default="custom-asset",
    )
    asset_name: StringProperty(
        name="Display Name",
        description="Human-readable asset name in Avatar Studio",
        default="Custom Asset",
    )
    asset_version: StringProperty(
        name="Version",
        default="1.0.0",
    )
    asset_category: EnumProperty(
        name="Category",
        items=[
            ("wearable", "Wearable", "Clothing, armour, footwear, hair, or socket accessory"),
            ("head-attachment", "Head Attachment (Horn/Ear)", "Canonical left-side horn or demi-human ear with _MASK"),
            ("body-variant", "Body Variant (Type A)", "Morphed base body variant reusing base wardrobe"),
            ("body-custom", "Custom Body (Type B)", "Brand-new custom body mesh with StudioBodyProfile"),
        ],
        default="wearable",
    )
    asset_slot: EnumProperty(
        name="Wardrobe Slot",
        items=_SLOT_ITEMS,
        default="upper.base",
    )
    asset_binding: EnumProperty(
        name="Binding",
        items=[
            ("skinned", "Skinned (Mixamo Rig)", "Deforms with the 65-joint Mixamo armature"),
            ("socket", "Socket (Rigid)", "Rigid mesh attached to a named body socket"),
        ],
        default="skinned",
    )
    target_family_female: BoolProperty(name="Studio Female", default=True)
    target_family_male: BoolProperty(name="Studio Male", default=False)
    extra_families: StringProperty(
        name="Extra Families",
        description="Optional comma-separated family IDs (e.g. interverse:family/studio-athletic@1.0.0)",
        default="",
    )
    layer_rank: IntProperty(
        name="Layer Rank",
        description="Garment layering rank (1=socks, 2=base, 3=feet, 4=outer, 5=armour/waist/neck)",
        default=2,
        min=0,
        max=10,
    )
    covers_feet: BoolProperty(name="Covers preview.feet", default=False)
    covers_regions: StringProperty(
        name="Extra coversBody",
        description="Comma-separated additional body region IDs",
        default="",
    )
    tucks_legwear: BoolProperty(
        name="Tucks Legwear",
        description="Activate TuckIntoBoots morph on lower.base/outfit when equipped (footwear)",
        default=False,
    )
    footwear_lift: FloatProperty(
        name="Footwear Lift (m)",
        description="Vertical armature lift in meters for heels/platforms (0..0.25)",
        default=0.0,
        min=0.0,
        max=0.25,
        step=0.5,
        precision=3,
    )

    # --- Phase 2: Armour ---
    armour_zone_mode: EnumProperty(
        name="Armour Zone",
        items=[
            ("RIGID_PLATE", "Rigid Plate", "Single-bone centroid-anchor lock (zero shear)"),
            ("SEMI_RIGID", "Semi-Rigid / Articulated", "Smoothed weight transfer with sleeveless arm-bleed suppression"),
            ("FLEXIBLE", "Flexible Under-Layer", "Standard smooth 4-influence skin transfer"),
        ],
        default="RIGID_PLATE",
    )
    armour_clearance_mm: FloatProperty(
        name="Outer Clearance (mm)",
        description="Outward normal inflation for outer armour clearance over base layers (7..13.5 mm)",
        default=9.5,
        min=0.0,
        max=30.0,
        precision=1,
    )
    armour_hardware_materials: StringProperty(
        name="Hardware Materials",
        description="Comma-separated material names/substrings forced rigid (_CLOTH_PIN=1.0)",
        default="metal,plate,buckle,armor,hardware",
    )

    # --- Phase 2: Clothing & NeDO ---
    clothing_clearance_mm: FloatProperty(
        name="Skin-Tight Clearance (mm)",
        description="Target surface offset above body skin for tight dresses/bodysuits (4.4..10.5 mm)",
        default=6.5,
        min=0.5,
        max=25.0,
        precision=1,
    )
    cloth_physics_enabled: BoolProperty(
        name="Enable Cloth Physics",
        description="Uncheck for skin-tight dresses/bodysuits/armour (writes clothPhysics: false)",
        default=False,
    )
    nedo_enabled: BoolProperty(
        name="Bake NeDO Sim Cage",
        description="Embed _CLOTH_PIN attribute and extras.nedoCloth manifold sim cage",
        default=False,
    )
    nedo_target_verts: IntProperty(
        name="Cage Target Verts",
        default=500,
        min=80,
        max=2000,
    )
    nedo_lining_max_dist: FloatProperty(
        name="Lining Strip Dist (m)",
        default=0.008,
        min=0.0,
        max=0.05,
        precision=4,
    )
    nedo_layer_order: IntProperty(
        name="NeDO Layer Order",
        default=0,
        min=0,
        max=5,
    )
    nedo_layer_offset: FloatProperty(
        name="NeDO Layer Offset (m)",
        default=0.0,
        min=0.0,
        max=0.05,
        precision=4,
    )
    nedo_pin_height_ratio: FloatProperty(
        name="Auto-Pin Top Fraction",
        description="Top height fraction pinned when auto-seeding _CLOTH_PIN (-1 = smart detect)",
        default=-1.0,
        min=-1.0,
        max=0.95,
        precision=2,
    )
    refit_source_sex: EnumProperty(
        name="From Body",
        items=[("female", "Female", ""), ("male", "Male", "")],
        default="female",
    )
    refit_target_sex: EnumProperty(
        name="To Body",
        items=[("male", "Male", ""), ("female", "Female", "")],
        default="male",
    )

    # --- Phase 2: Accessories, Horns/Ears & Hair ---
    target_socket: EnumProperty(
        name="Target Socket",
        items=_SOCKET_ITEMS,
        default="hat",
    )
    head_attachment_kind: EnumProperty(
        name="Attachment Kind",
        items=[("horn", "Horn", "Canonical left-side fantasy horn"), ("ear", "Ear", "Canonical left-side demi-human ear")],
        default="horn",
    )
    hair_crown_compression_mm: FloatProperty(
        name="Hat Crown Compress (mm)",
        description="Inward compression amount for fit.hatCrown morph target",
        default=14.0,
        min=2.0,
        max=40.0,
        precision=1,
    )

    # --- Phase 2: Dye Mask & PBR ---
    dye_enabled: BoolProperty(
        name="Enable 3-Channel Dye",
        description="Include dye mask metadata (R=Primary, G=Secondary, B=Accent)",
        default=False,
    )
    dye_source_mode: EnumProperty(
        name="Dye Assignment Source",
        items=[
            ("VERTEX_GROUPS", "Vertex Groups (DYE_R/G/B)", "Assign R/G/B channels from DYE_PRIMARY, DYE_SECONDARY, DYE_ACCENT vertex groups"),
            ("MATERIALS", "Material Slots (0/1/2)", "Assign R/G/B channels from first 3 material slots"),
            ("FACE_SETS", "Sculpt Face Sets", "Assign R/G/B channels from active sculpt face sets"),
        ],
        default="VERTEX_GROUPS",
    )
    dye_resolution: IntProperty(
        name="Dye Mask Size",
        default=512,
        min=128,
        max=2048,
    )
    dye_label_r: StringProperty(name="Primary (R) Label", default="Primary")
    dye_label_g: StringProperty(name="Secondary (G) Label", default="Secondary")
    dye_label_b: StringProperty(name="Accent (B) Label", default="Accent")
    dye_color_r: FloatVectorProperty(
        name="Primary Baseline",
        subtype="COLOR",
        size=3,
        min=0.0,
        max=1.0,
        default=(0.75, 0.70, 0.65),
    )
    dye_color_g: FloatVectorProperty(
        name="Secondary Baseline",
        subtype="COLOR",
        size=3,
        min=0.0,
        max=1.0,
        default=(0.45, 0.42, 0.40),
    )
    dye_color_b: FloatVectorProperty(
        name="Accent Baseline",
        subtype="COLOR",
        size=3,
        min=0.0,
        max=1.0,
        default=(0.78, 0.62, 0.34),
    )
    dye_mask_path: StringProperty(
        name="Baked Dye Mask PNG",
        subtype="FILE_PATH",
        default="",
    )
    tint_enabled: BoolProperty(name="Single-Material Tint", default=False)
    tint_material: StringProperty(name="Tint Material", default="")
    tint_color: FloatVectorProperty(
        name="Tint Color",
        subtype="COLOR",
        size=3,
        min=0.0,
        max=1.0,
        default=(0.28, 0.42, 0.40),
    )

    # --- Phase 3: Body Wizards ---
    body_wizard_mode: EnumProperty(
        name="Body Type",
        items=[
            ("TYPE_A", "Type A: Morphed Base Variant", "Sculpt a variant of studio-male or studio-female reusing 100% of existing wardrobe"),
            ("TYPE_B", "Type B: Brand-New Custom Body", "5-step wizard to onboard a new topology/rig with StudioBodyProfile & blendshapes"),
        ],
        default="TYPE_A",
    )
    body_variant_base_slug: EnumProperty(
        name="Base Body",
        items=[("female", "Studio Female", ""), ("male", "Studio Male", "")],
        default="female",
    )
    body_variant_slug: StringProperty(
        name="New Body Slug",
        description="Short URL-safe slug (e.g. athletic-female, broad-male)",
        default="athletic-female",
    )
    body_variant_gender: EnumProperty(
        name="Gender",
        items=[("female", "Female", ""), ("male", "Male", ""), ("neutral", "Neutral", "")],
        default="female",
    )
    body_variant_chest_label: StringProperty(
        name="Chest Slider Label",
        default="Bust",
    )
    body_lock_neck_seam: BoolProperty(
        name="Lock seam.neck",
        description="Protect neck-seam vertices with zero displacement so heads attach cleanly",
        default=True,
    )

    # --- Export & Validation ---
    export_output_dir: StringProperty(
        name="Export Folder",
        description="Output directory for GLB, dye mask PNG, thumbnail WebP, and manifest JSON",
        subtype="DIR_PATH",
        default="",
    )
    export_pack_id: StringProperty(
        name="Pack ID",
        description="Target pack ID when registering into Avatar Studio",
        default="creator-pack",
    )
    validation_items: CollectionProperty(type=INTERVERSE_ValidationItem)
    validation_summary: StringProperty(name="Validation Summary", default="Not run yet")


def register() -> None:
    bpy.utils.register_class(INTERVERSE_ValidationItem)
    bpy.utils.register_class(INTERVERSE_SceneProperties)
    bpy.types.Scene.interverse_avatar = PointerProperty(type=INTERVERSE_SceneProperties)


def unregister() -> None:
    if hasattr(bpy.types.Scene, "interverse_avatar"):
        del bpy.types.Scene.interverse_avatar
    bpy.utils.unregister_class(INTERVERSE_SceneProperties)
    bpy.utils.unregister_class(INTERVERSE_ValidationItem)
