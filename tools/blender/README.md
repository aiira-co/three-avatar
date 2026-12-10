# Interverse Blender 5.3+ Avatar Creator Extension & Tools

This folder contains the installable **Interverse Avatar Creator (`interverse_avatar_creator`)** Blender 5.3+ Extension alongside the standalone head-archetype and blendshape workfile CLI scripts.

---

## 1. Interverse Avatar Creator Extension (`interverse_avatar_creator`)

A complete Blender 5.3+ Extension (`blender_manifest.toml`) for authoring, validating, thumbnailing, and exporting Avatar Studio wearables, custom armour, skin-tight & NeDO cloth garments, socket accessories, horns/ears, hairstyles, 3-channel dye masks, and morphed/custom body types.

### Installation in Blender 5.3+

**Option A — Install Release Bundle (`.zip`)**:
1. Open Blender 5.3+ → **Edit → Preferences → Get Extensions** (or **Add-ons → Install from Disk...**).
2. Select `tools/blender/dist/interverse_avatar_creator-1.0.0.zip`.
3. Enable **Interverse Avatar Creator**.
4. In Addon Preferences, choose **Engine Repo** mode (auto-detects `interverse-engine`, or set the path manually) or **Standalone Creator** mode.

**Option B — Symlink for Active Development**:
```bash
ln -s /Users/primus-tech_01/Interverse/Framework/three-avatar/tools/blender/interverse_avatar_creator \
  "$HOME/Library/Application Support/Blender/5.3/extensions/user_default/interverse_avatar_creator"
```

### View3D Sidebar (`N` → **Interverse** Tab)

1. **Setup & Pose QA**:
   - **Spawn Studio Mannequin**: 1-click import of `studio-female`, `studio-male`, or any custom body from `rigged/catalog.json` / `packs/` plus all 14 labeled socket empties (`scalp`, `hat`, `glasses`, `mask`, `headband`, `ear.left/right`, `mouth`, `back`, `wrist.left/right`, `ankle.right`, `horn.left/right`).
   - **Pose QA Switcher**: 1-click procedural Mixamo QA poses (`A-Pose`, `T-Pose`, `Idle`, `Walk`, `Run`, `Crouch`, `Sit`, `Wave`) for live deformation & clipping checks.
2. **Authoring**:
   - **Custom Armour**: Skin selected islands as **Rigid Plate** (single-bone centroid-anchor lock with zero shear), **Semi-Rigid / Articulated** (smoothed transfer with sleeveless arm-bleed suppression), or **Flexible Under-Layer**; outer-layer clearance inflation (`+7..13.5 mm`); hybrid `_CLOTH_PIN = 1.0` + `hardwareMaterials` tagging.
   - **Skin-Tight & Dual-Sex Refit**: Shrinkwrap/conform (`4.4..10.5 mm`), 4-influence Mixamo weight transfer, `TuckIntoBoots` morph authoring, `coversBody` region tagging, and 1-click **Female ↔ Male** refit.
   - **Sockets, Horns & Ears Studio**: Toggle **Socket-Anchored** vs **Head-Skinned**, auto-pivot & snap to sockets, canonical left-side alignment & root-at-origin pivot, live X-Mirror preview, manifold repair, and 1-click `_MASK` `FLOAT_COLOR` `(AO, tip, innerEar)` + `Color` AO baking.
   - **Hair Studio**: Scalp-cap alignment against male/female skulls, `fit.hatCrown` morph generation, root-to-tip `HAIR_GRADIENT`, and 8-sector spring-chain pin/sector preview.
3. **Cloth & Dye**:
   - **NeDO Cloth Toolkit**: Initialize `_CLOTH_PIN` / `NEDO_PIN` with live Red/Blue heatmap, strip opposing-normal inner lining, decimate & preview manifold sim cage (`<= target_verts`), and embed `extras.nedoCloth` v1 JSON.
   - **3-Channel Dye Mask & PBR**: Assign Primary (`R`) / Secondary (`G`) / Accent (`B`) via Vertex Groups, Material Slots, or Sculpt Face Sets → bake gutter-dilated 512px RGB PNG (`R+G+B <= 255`, `flipY=false`) with auto-calibrated baseline hex colors (`lumRatio ≈ 1.0`) + PBR MetallicRoughness texture packing.
4. **Body Wizard**:
   - **Type A — Morphed Base Variant**: Duplicate base body with `BaseBodyVariant` shape key & `seam.neck` lock → bake sparse delta JSON + self-describing GLB + WebP thumbnail reusing 100% of existing wardrobe.
   - **Type B — Brand-New Custom Body (5-Step Wizard)**: (1) Normalize 1.0 m / 22 Mixamo bones / `preview.feet` triangle ordering, (2) Generate UV `skinMask` PNG, (3) Auto-raycast 11+ sockets & export `StudioBodyProfile` JSON, (4) Transfer 59 blendshapes (neck-locked) → `head-archetypes-{slug}.json`, (5) Batch wardrobe refit via `fit-posed-clothing.py --bodies <slug>`.
5. **Validate & Export**:
   - **Preflight Validator + 1-Click Auto-Fix**: Validates transforms, 1.0 m scale, uncompressed glTF 2.0 (no Draco/Meshopt/KTX2), Mixamo bones & `bindMatrix`/`boneInverses <= 1e-4`, `<= 4` normalized weights, manifold/outward normals, UVs, `_CLOTH_PIN`/`_MASK`/`nedoCloth`, `seam.neck` lock, and tri/byte budgets.
   - **256×256 Transparent WebP Thumbnail**, **Export Self-Describing GLB** (`extras.interverseAsset` v1), and **Export & Register in Avatar Studio** (`pnpm avatar:onboard` with atomic `packs/<pack-id>/` fallback).

### Automated Headless Blender 5.3 Test Suite

```bash
/Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup --python-exit-code 1 \
  --python /Users/primus-tech_01/Interverse/Framework/three-avatar/tools/blender/interverse_avatar_creator/tests/test_addon_headless.py
```

---

## 2. Head Archetype Sculpting & Blendshape Workfile Scripts

`sculpt_head_archetypes.py` automates reference setup, neck-seam locking, facial region masking, initial preset sculpting, sparse `HeadArchetypeDefinition` JSON export, and orthographic Front + Side QA rendering on the Studio base bodies (`studio-male-body-v1.glb` / `studio-female-body-v1.glb`).

### Workflow

#### 1. Place Orthographic Front & Side Reference Sheets for Sculpting
```bash
/Applications/Blender.app/Contents/MacOS/Blender --background --python tools/blender/sculpt_head_archetypes.py -- \
  --mode setup-refs \
  --input /Users/primus-tech_01/Interverse/interverse-engine/public/assets/avatar-prototype/rigged/studio-female-body-v1.glb \
  --turnaround docs/concepts/head-archetypes/head-manga-turnaround.png \
  --blend-out /tmp/head-manga-work.blend
```
Open `/tmp/head-manga-work.blend` in Blender, switch to **Sculpt Mode** with **X-Mirror**, choose a `HeadArchetype_<id>` shape key, and sculpt against the aligned `FrontRef` (`-Y` view) and `SideRef` (`+X` view). Keep `neck_lock` / `seam.neck` untouched so the head attaches cleanly to `AvatarBody`.

#### 2. Generate Starting Sculpted Shape Keys + Export Sparse Deltas & QA Renders
```bash
/Applications/Blender.app/Contents/MacOS/Blender --background --python tools/blender/sculpt_head_archetypes.py -- \
  --mode sculpt-presets \
  --input /Users/primus-tech_01/Interverse/interverse-engine/public/assets/avatar-prototype/rigged/studio-female-body-v1.glb \
  --blend-out /tmp/studio-female-heads.blend \
  --json-out /tmp/head-archetypes-female.json \
  --render-dir /tmp/head-qa-female
```

#### 3. Re-Export & Render After Manual Sculpting Tweaks
```bash
/Applications/Blender.app/Contents/MacOS/Blender --background --python tools/blender/sculpt_head_archetypes.py -- \
  --mode export-and-render \
  --input /tmp/studio-female-heads.blend \
  --json-out /tmp/head-archetypes-female.json \
  --glb-out /tmp/studio-female-body-v2-heads.glb \
  --render-dir /tmp/head-qa-female
```

### Full Artist Blendshape Workfiles (Head Styles, Expressions & Ear/Eye Morphs)

`art/avatar-prototype/studio-female-blendshapes.blend` and `art/avatar-prototype/studio-male-blendshapes.blend` inside `interverse-engine` contain `AvatarArmature` + `AvatarBody` with:
- All **59 shape keys** (`Basis` + `HeadArchetype_*` head styles, 30 ARKit facial expressions, and `ProceduralFace_*` ear/eye-socket/face controls) set to their exact runtime slider ranges (`0..1` or `-1..1`).
- Exact sheared-ellipsoid **ReferenceEyes** (`RefEye_Left` / `RefEye_Right`) and selection vertex groups (`feature.eyes`, `feature.ears`, `feature.mouth`, `seam.neck_locked`) so eyelid/socket clearance is visible while sculpting.

```bash
/Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup --python-exit-code 1 \
  --python tools/blender/sync_blendshape_workfile.py -- \
  --mode export --slug female \
  --input /Users/primus-tech_01/Interverse/interverse-engine/art/avatar-prototype/studio-female-blendshapes.blend \
  --head-json-out /Users/primus-tech_01/Interverse/Framework/three-avatar/examples/head-archetypes/head-archetypes-female.json \
  --expression-channels jawOpen,mouthFunnel,mouthPucker \
  --glb-out /tmp/studio-female-sculpted.glb
```
