"""Canonical constants, rig contracts, socket specs, and default body profiles for Interverse Avatar Studio."""

from __future__ import annotations

SCHEMA_VERSION = "interverse.avatar.asset.v1"
ADDON_PACKAGE_ID = "interverse_avatar_creator"

# 22 required core Mixamo humanoid bones (matching @interverse/three-avatar humanoidRig)
REQUIRED_MIXAMO_BONES: tuple[str, ...] = (
    "mixamorig:Hips",
    "mixamorig:Spine",
    "mixamorig:Spine1",
    "mixamorig:Spine2",
    "mixamorig:Neck",
    "mixamorig:Head",
    "mixamorig:LeftShoulder",
    "mixamorig:LeftArm",
    "mixamorig:LeftForeArm",
    "mixamorig:LeftHand",
    "mixamorig:RightShoulder",
    "mixamorig:RightArm",
    "mixamorig:RightForeArm",
    "mixamorig:RightHand",
    "mixamorig:LeftUpLeg",
    "mixamorig:LeftLeg",
    "mixamorig:LeftFoot",
    "mixamorig:LeftToeBase",
    "mixamorig:RightUpLeg",
    "mixamorig:RightLeg",
    "mixamorig:RightFoot",
    "mixamorig:RightToeBase",
)

# Optional extended Mixamo bones (fingers, head top, toe ends, eyes)
OPTIONAL_MIXAMO_BONES: tuple[str, ...] = (
    "mixamorig:HeadTop_End",
    "mixamorig:LeftEye",
    "mixamorig:RightEye",
    "mixamorig:LeftToe_End",
    "mixamorig:RightToe_End",
    *(
        f"mixamorig:{side}Hand{finger}{idx}"
        for side in ("Left", "Right")
        for finger in ("Thumb", "Index", "Middle", "Ring", "Pinky")
        for idx in (1, 2, 3, 4)
    ),
)

ALL_KNOWN_MIXAMO_BONES: frozenset[str] = frozenset(REQUIRED_MIXAMO_BONES + OPTIONAL_MIXAMO_BONES)

# Canonical bone name mapping from runtime lowercase socket bone names -> Mixamo bones
SOCKET_BONE_TO_MIXAMO: dict[str, str] = {
    "head": "mixamorig:Head",
    "spine2": "mixamorig:Spine2",
    "lefthand": "mixamorig:LeftHand",
    "righthand": "mixamorig:RightHand",
    "leftforearm": "mixamorig:LeftForeArm",
    "rightforearm": "mixamorig:RightForeArm",
    "rightfoot": "mixamorig:RightFoot",
    "rightleg": "mixamorig:RightLeg",
    "leftfoot": "mixamorig:LeftFoot",
    "hips": "mixamorig:Hips",
}

# Canonical socket definitions (id, runtime lowercase bone, default Blender Z-up fallback world position)
CANONICAL_SOCKETS: tuple[tuple[str, str, tuple[float, float, float]], ...] = (
    ("scalp", "head", (0.0, -0.008, 0.960)),
    ("hat", "head", (0.0, 0.018, 1.000)),
    ("glasses", "head", (0.0, -0.072, 0.896)),
    ("mask", "head", (0.0, -0.056, 0.908)),
    ("headband", "head", (0.0, 0.004, 0.955)),
    ("ear.left", "head", (0.068, 0.012, 0.888)),
    ("ear.right", "head", (-0.068, 0.012, 0.888)),
    ("mouth", "head", (0.0, -0.064, 0.842)),
    ("back", "spine2", (0.0, 0.072, 0.735)),
    ("wrist.left", "leftforearm", (0.215, 0.005, 0.545)),
    ("wrist.right", "rightforearm", (-0.215, 0.005, 0.545)),
    ("ankle.right", "rightleg", (-0.062, 0.004, 0.095)),
    ("horn.left", "head", (0.044, -0.024, 0.968)),
    ("horn.right", "head", (-0.044, -0.024, 0.968)),
)

# All Avatar Studio wardrobe slots (including unlocked Phase 1 armour/layer slots)
WARDROBE_SLOT_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("upper.base", "Top (upper.base)", "Base torso garment"),
    ("upper.outer", "Outerwear (upper.outer)", "Jacket, coat, vest, or cape"),
    ("upper.armor", "Upper Armour (upper.armor)", "Chestplate, pauldrons, or cuirass (rank 5)"),
    ("lower.base", "Legwear (lower.base)", "Trousers, shorts, or skirt"),
    ("lower.outer", "Lower Overwear / Tassets (lower.outer)", "Armoured tassets, overskirt, or greaves (rank 4)"),
    ("outfit", "Full Outfit / Dress (outfit)", "Full-body dress, bodysuit, or jumpsuit"),
    ("waist", "Waist / Belt (waist)", "Belt, sash, faulds, or waist armour (rank 5)"),
    ("neck", "Neck / Collar (neck)", "Gorget, collar, scarf, or necklace (rank 5)"),
    ("hands", "Hands / Gauntlets (hands)", "Gloves, bracers, or gauntlets (rank 2)"),
    ("feet", "Footwear (feet)", "Shoes, boots, or sandals"),
    ("feet.socks", "Socks (feet.socks)", "Ankle, crew, or knee socks"),
    ("hair", "Hairstyle (hair)", "Scalp-anchored hair mesh"),
    ("head.outer", "Hat / Helmet (head.outer)", "Hat, helmet, or crown on hat socket"),
    ("head.band", "Headband (head.band)", "Headband or circlet on headband socket"),
    ("face.eyes", "Glasses (face.eyes)", "Eyewear on glasses socket"),
    ("face.mask", "Mask (face.mask)", "Face mask on mask socket"),
    ("ear.left", "Left Earring (ear.left)", "Accessory on ear.left socket"),
    ("ear.right", "Right Earring (ear.right)", "Accessory on ear.right socket"),
    ("back", "Back / Cape / Pack (back)", "Backpack, wings, quiver, or cape"),
    ("wrist.left", "Left Wrist (wrist.left)", "Watch, cuff, or bracelet on wrist.left"),
    ("wrist.right", "Right Wrist (wrist.right)", "Cuff or bracelet on wrist.right"),
    ("ankle.right", "Right Ankle (ankle.right)", "Anklet on ankle.right"),
)

# Default layer ranks matching @interverse/three-avatar DEFAULT_LAYER_RANKS
DEFAULT_SLOT_LAYER_RANK: dict[str, int] = {
    "feet.socks": 1,
    "upper.base": 2,
    "lower.base": 2,
    "outfit": 2,
    "hands": 2,
    "feet": 3,
    "upper.outer": 4,
    "lower.outer": 4,
    "upper.armor": 5,
    "waist": 5,
    "neck": 5,
    "back": 5,
    "hair": 3,
    "head.band": 4,
    "head.outer": 5,
    "face.eyes": 5,
    "face.mask": 5,
}

# Default socket ID per socket-bound slot
SLOT_TO_SOCKET: dict[str, str] = {
    "hair": "scalp",
    "head.outer": "hat",
    "head.band": "headband",
    "face.eyes": "glasses",
    "face.mask": "mask",
    "ear.left": "ear.left",
    "ear.right": "ear.right",
    "back": "back",
    "wrist.left": "wrist.left",
    "wrist.right": "wrist.right",
    "ankle.right": "ankle.right",
}

# Slots that default to socket binding rather than skinned binding
SOCKET_DEFAULT_SLOTS: frozenset[str] = frozenset(
    {
        "hair",
        "head.outer",
        "head.band",
        "face.eyes",
        "face.mask",
        "ear.left",
        "ear.right",
        "wrist.left",
        "wrist.right",
        "ankle.right",
    }
)

# Slots eligible for NeDO cloth physics
CLOTH_ELIGIBLE_SLOTS: frozenset[str] = frozenset(
    {"outfit", "lower.base", "upper.outer", "upper.base", "back", "waist", "lower.outer"}
)

# Budget thresholds for preflight validation
MAX_GLB_BYTES_HARD = 32 * 1024 * 1024  # 32 MB hard runtime limit
RECOMMENDED_WEARABLE_BYTES = 2 * 1024 * 1024  # 2 MB warning threshold
RECOMMENDED_WEARABLE_TRIS = 35_000
MAX_WEARABLE_TRIS_HARD = 120_000
IBM_PARITY_TOLERANCE = 1e-4
DISALLOWED_GLTF_EXTENSIONS: tuple[str, ...] = (
    "KHR_draco_mesh_compression",
    "EXT_meshopt_compression",
    "KHR_texture_basisu",
)

# Body region IDs supported by BodyVisibilityController & AUTHORING.md
STANDARD_BODY_REGIONS: tuple[str, ...] = (
    "preview.full",
    "preview.feet",
    "region.head",
    "region.neck",
    "region.torso",
    "region.pelvis",
    "region.arm.left",
    "region.arm.right",
    "region.hand.left",
    "region.hand.right",
    "region.leg.left",
    "region.leg.right",
    "region.foot.left",
    "region.foot.right",
)

# Default canonical StudioBodyProfiles (matching stylized-avatar-prototype.ts)
DEFAULT_STUDIO_BODY_PROFILES: dict[str, dict] = {
    "male": {
        "gender": "male",
        "chestLabel": "Chest",
        "eye": {
            "left": [0.0332, 0.8925, 0.0445],
            "right": [-0.0332, 0.8925, 0.0445],
            "radii": [0.0178, 0.0182, 0.0128],
            "lateralShearZ": -0.01,
            "lateralShearY": 0.0,
            "irisRefRadius": 0.0155,
            "restIrisOffset": [0.0012, -0.0004],
        },
        "brow": {"innerX": 0.0175, "outerX": 0.0465, "baseY": 0.922, "baseRiseY": 0.0026},
        "ear": {
            "rootX": 0.0638,
            "rootSlopeY": 0.24,
            "tipX": 0.0896,
            "centerY": 0.892,
            "halfY": 0.028,
            "centerZ": -0.026,
            "halfZ": 0.020,
        },
        "lidStyle": {"upper": "short", "lower": "none", "eyeliner": "tightline"},
        "scalp": {
            "center": [0.0, 0.875, -0.008],
            "phiMax": 2.48,
            "minY": 0.818,
            "maxRadius": 0.135,
            "ear": {
                "rootX": 0.0638,
                "rootSlopeY": 0.24,
                "tipX": 0.0896,
                "centerY": 0.892,
                "halfY": 0.028,
                "centerZ": -0.026,
                "halfZ": 0.020,
            },
            "hairline": [
                [0, 48.5],
                [22, 47.5],
                [38, 45.5],
                [56, 49.0],
                [74, 70.0],
                [88, 61.0],
                [102, 58.0],
                [122, 100.0],
                [150, 120.0],
                [180, 126.0],
            ],
        },
        "craftedAccessories": {
            "headHalfX": 0.081,
            "headTopY": 0.08442,
            "headTiltDeg": 18,
            "leftWristRx": 0.01851,
            "leftWristRz": 0.01674,
            "rightWristRx": 0.01815,
            "rightWristRz": 0.01618,
            "rightAnkleRx": 0.01943,
            "rightAnkleRz": 0.02379,
        },
        "skull": {
            "width": 0.162,
            "height": 0.190,
            "depth": 0.184,
            "centerY": 0.905,
            "templeHalfWidth": 0.081,
            "eyeHeight": 0.8925,
            "crownY": 1.000,
        },
    },
    "female": {
        "gender": "female",
        "chestLabel": "Bust",
        "eye": {
            "left": [0.0268, 0.9010, 0.0365],
            "right": [-0.0268, 0.9010, 0.0365],
            "radii": [0.0220, 0.0225, 0.0172],
            "lateralShearZ": -0.0102,
            "lateralShearY": 0.0024,
            "irisRefRadius": 0.018,
            "restIrisOffset": [0.0016, -0.0005],
        },
        "brow": {"innerX": 0.0165, "outerX": 0.0445, "baseY": 0.924, "baseRiseY": 0.0034},
        "ear": {
            "rootX": 0.0565,
            "rootSlopeY": 0.24,
            "tipX": 0.0774,
            "centerY": 0.896,
            "halfY": 0.024,
            "centerZ": -0.024,
            "halfZ": 0.018,
        },
        "lidStyle": {"upper": "stylized", "lower": "short", "eyeliner": "tightline"},
        "scalp": {
            "center": [0.0, 0.880, -0.004],
            "phiMax": 2.48,
            "minY": 0.822,
            "maxRadius": 0.130,
            "ear": {
                "rootX": 0.0565,
                "rootSlopeY": 0.24,
                "tipX": 0.0774,
                "centerY": 0.896,
                "halfY": 0.024,
                "centerZ": -0.024,
                "halfZ": 0.018,
            },
            "hairline": [
                [0, 49.0],
                [22, 48.5],
                [38, 48.0],
                [56, 51.0],
                [74, 68.0],
                [88, 60.0],
                [102, 57.5],
                [122, 98.0],
                [150, 118.0],
                [180, 124.0],
            ],
        },
        "craftedAccessories": {
            "headHalfX": 0.07499,
            "headTopY": 0.08133,
            "headTiltDeg": 18,
            "leftWristRx": 0.01463,
            "leftWristRz": 0.01428,
            "rightWristRx": 0.01416,
            "rightWristRz": 0.01702,
            "rightAnkleRx": 0.01571,
            "rightAnkleRz": 0.01992,
        },
        "skull": {
            "width": 0.150,
            "height": 0.184,
            "depth": 0.174,
            "centerY": 0.908,
            "templeHalfWidth": 0.075,
            "eyeHeight": 0.901,
            "crownY": 1.000,
        },
    },
}

# Pose QA presets (Euler XYZ degrees applied to Mixamo pose bones relative to 60-deg A-pose rest)
POSE_QA_PRESETS: dict[str, dict[str, tuple[float, float, float]]] = {
    "A_POSE": {},
    "T_POSE": {
        "mixamorig:LeftArm": (0.0, 0.0, 56.0),
        "mixamorig:RightArm": (0.0, 0.0, -56.0),
        "mixamorig:LeftForeArm": (0.0, 0.0, 4.0),
        "mixamorig:RightForeArm": (0.0, 0.0, -4.0),
    },
    "IDLE": {
        "mixamorig:Spine": (3.0, 2.0, 0.0),
        "mixamorig:Spine1": (-2.0, -2.0, 1.0),
        "mixamorig:Head": (-2.0, 4.0, -2.0),
        "mixamorig:LeftArm": (6.0, 8.0, -10.0),
        "mixamorig:LeftForeArm": (0.0, 22.0, 12.0),
        "mixamorig:RightArm": (4.0, -6.0, 8.0),
        "mixamorig:RightForeArm": (0.0, -18.0, -10.0),
        "mixamorig:LeftUpLeg": (-4.0, 4.0, -3.0),
        "mixamorig:LeftLeg": (6.0, 0.0, 0.0),
        "mixamorig:RightUpLeg": (3.0, -4.0, 2.0),
    },
    "WALK": {
        "mixamorig:Hips": (4.0, 6.0, 0.0),
        "mixamorig:Spine1": (-2.0, -8.0, 0.0),
        "mixamorig:LeftUpLeg": (-28.0, 0.0, 0.0),
        "mixamorig:LeftLeg": (18.0, 0.0, 0.0),
        "mixamorig:LeftFoot": (10.0, 0.0, 0.0),
        "mixamorig:RightUpLeg": (24.0, 0.0, 0.0),
        "mixamorig:RightLeg": (28.0, 0.0, 0.0),
        "mixamorig:LeftArm": (22.0, 0.0, -8.0),
        "mixamorig:LeftForeArm": (0.0, 28.0, 0.0),
        "mixamorig:RightArm": (-24.0, 0.0, 8.0),
        "mixamorig:RightForeArm": (0.0, -35.0, 0.0),
    },
    "RUN": {
        "mixamorig:Hips": (12.0, 10.0, 0.0),
        "mixamorig:Spine": (8.0, -12.0, 0.0),
        "mixamorig:LeftUpLeg": (-52.0, 0.0, 0.0),
        "mixamorig:LeftLeg": (38.0, 0.0, 0.0),
        "mixamorig:RightUpLeg": (38.0, 0.0, 0.0),
        "mixamorig:RightLeg": (68.0, 0.0, 0.0),
        "mixamorig:LeftArm": (42.0, 0.0, -12.0),
        "mixamorig:LeftForeArm": (0.0, 75.0, 0.0),
        "mixamorig:RightArm": (-45.0, 0.0, 12.0),
        "mixamorig:RightForeArm": (0.0, -82.0, 0.0),
    },
    "CROUCH": {
        "mixamorig:Hips": (22.0, 0.0, 0.0),
        "mixamorig:Spine": (18.0, 0.0, 0.0),
        "mixamorig:Head": (-18.0, 0.0, 0.0),
        "mixamorig:LeftUpLeg": (-78.0, 8.0, -8.0),
        "mixamorig:LeftLeg": (105.0, 0.0, 0.0),
        "mixamorig:LeftFoot": (-25.0, 0.0, 0.0),
        "mixamorig:RightUpLeg": (-78.0, -8.0, 8.0),
        "mixamorig:RightLeg": (105.0, 0.0, 0.0),
        "mixamorig:RightFoot": (-25.0, 0.0, 0.0),
        "mixamorig:LeftArm": (-28.0, 15.0, -10.0),
        "mixamorig:LeftForeArm": (0.0, 48.0, 0.0),
        "mixamorig:RightArm": (-28.0, -15.0, 10.0),
        "mixamorig:RightForeArm": (0.0, -48.0, 0.0),
    },
    "SIT": {
        "mixamorig:Hips": (-4.0, 0.0, 0.0),
        "mixamorig:Spine": (4.0, 0.0, 0.0),
        "mixamorig:LeftUpLeg": (-86.0, 4.0, -4.0),
        "mixamorig:LeftLeg": (88.0, 0.0, 0.0),
        "mixamorig:RightUpLeg": (-86.0, -4.0, 4.0),
        "mixamorig:RightLeg": (88.0, 0.0, 0.0),
        "mixamorig:LeftArm": (-18.0, 10.0, -8.0),
        "mixamorig:LeftForeArm": (0.0, 38.0, 0.0),
        "mixamorig:RightArm": (-18.0, -10.0, 8.0),
        "mixamorig:RightForeArm": (0.0, -38.0, 0.0),
    },
    "WAVE": {
        "mixamorig:Spine1": (0.0, -6.0, -4.0),
        "mixamorig:Head": (-4.0, 6.0, 6.0),
        "mixamorig:RightShoulder": (0.0, 0.0, -18.0),
        "mixamorig:RightArm": (-12.0, -15.0, -98.0),
        "mixamorig:RightForeArm": (0.0, -68.0, -15.0),
        "mixamorig:LeftArm": (6.0, 8.0, -12.0),
        "mixamorig:LeftForeArm": (0.0, 18.0, 8.0),
    },
}
