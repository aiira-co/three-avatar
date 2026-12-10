"""Phase 2: Interactive 3-Channel Dye Mask Painter/Baker (R/G/B <= 255, flipY=false, lumRatio~1.0) and PBR ORM/MR Packer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import bmesh
import bpy
import numpy as np
from bpy.types import Operator

DYE_VG_NAMES = ("DYE_PRIMARY", "DYE_SECONDARY", "DYE_ACCENT")


def _rgb_to_hex(rgb: tuple[float, float, float]) -> str:
    r = max(0, min(255, round(float(rgb[0]) * 255)))
    g = max(0, min(255, round(float(rgb[1]) * 255)))
    b = max(0, min(255, round(float(rgb[2]) * 255)))
    return f"#{r:02x}{g:02x}{b:02x}"


def _linear_to_srgb(x: float) -> float:
    x = max(0.0, min(1.0, float(x)))
    return 12.92 * x if x <= 0.0031308 else 1.055 * (x ** (1.0 / 2.4)) - 0.055


def assign_dye_channel_to_selection(obj: bpy.types.Object, channel: int) -> dict[str, Any]:
    """Assign selected faces/verts (or entire mesh if none selected) to dye channel 0=R, 1=G, 2=B."""
    if obj is None or obj.type != "MESH":
        raise ValueError("Select a MESH object.")
    if channel not in (0, 1, 2):
        raise ValueError("Channel must be 0 (Primary R), 1 (Secondary G), or 2 (Accent B).")

    was_edit = obj.mode == "EDIT"
    if was_edit:
        bm = bmesh.from_edit_mesh(obj.data)
        sel = [v.index for v in bm.verts if v.select]
        bpy.ops.object.mode_set(mode="OBJECT")
    else:
        sel = [v.index for v in obj.data.vertices if v.select]

    if not sel:
        sel = list(range(len(obj.data.vertices)))

    for idx, name in enumerate(DYE_VG_NAMES):
        vg = obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)
        if idx == channel:
            vg.add(sel, 1.0, "REPLACE")
        else:
            vg.remove(sel)

    if was_edit:
        bpy.ops.object.mode_set(mode="EDIT")
    return {"channel": DYE_VG_NAMES[channel], "verts": len(sel)}


def _extract_base_color_rgb_array(obj: bpy.types.Object, size: int) -> np.ndarray:
    """Sample the object's primary BaseColor image (or BSDF solid color) at `size x size` in glTF top-down sRGB [0..1]."""
    mat = obj.data.materials[0] if obj.data.materials and obj.data.materials[0] else None
    if mat and mat.use_nodes:
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None:
            bc_input = bsdf.inputs["Base Color"]
            if bc_input.is_linked:
                src_node = bc_input.links[0].from_node
                if src_node.type == "TEX_IMAGE" and src_node.image is not None:
                    img = src_node.image
                    w, h = int(img.size[0]), int(img.size[1])
                    if w > 0 and h > 0:
                        px = np.empty(w * h * 4, dtype=np.float32)
                        img.pixels.foreach_get(px)
                        arr = px.reshape((h, w, 4))[:, :, :3]
                        # Flip vertically from Blender bottom-up -> glTF top-down
                        arr = arr[::-1, :, :]
                        # Nearest-neighbor resample to target size
                        ys = np.clip((np.arange(size) * h) // size, 0, h - 1)
                        xs = np.clip((np.arange(size) * w) // size, 0, w - 1)
                        return arr[np.ix_(ys, xs)]
            # Solid BSDF base color (linear -> sRGB)
            val = bc_input.default_value
            rgb = np.array([_linear_to_srgb(val[0]), _linear_to_srgb(val[1]), _linear_to_srgb(val[2])], dtype=np.float32)
            return np.broadcast_to(rgb, (size, size, 3)).copy()
    return np.full((size, size, 3), 0.72, dtype=np.float32)


def _save_rgb_png_blender(arr_top_down_u8: np.ndarray, out_path: Path) -> None:
    """Save a (H, W, 3) uint8 top-down RGB array to PNG using native Blender `bpy.data.images` (no Pillow needed)."""
    h, w, _ = arr_top_down_u8.shape
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Blender images store row 0 at the bottom, so flip vertically before writing pixels
    bottom_up = arr_top_down_u8[::-1, :, :].astype(np.float32) / 255.0
    rgba = np.ones((h, w, 4), dtype=np.float32)
    rgba[:, :, :3] = bottom_up

    img = bpy.data.images.new(name="_InterverseBakeTmp", width=w, height=h, alpha=False)
    try:
        img.colorspace_settings.name = "Non-Color"
        img.pixels.foreach_set(rgba.ravel())
        img.filepath_raw = str(out_path)
        img.file_format = "PNG"
        img.save()
    finally:
        bpy.data.images.remove(img)


def bake_dye_mask_png(
    obj: bpy.types.Object,
    out_png_path: Path | str,
    source_mode: str = "VERTEX_GROUPS",
    size: int = 512,
    dilation_passes: int = 16,
) -> dict[str, Any]:
    """Bake a gutter-dilated RGB dye mask PNG (R+G+B <= 255, flipY=false) and calibrate baseline hex colors (`lumRatio ~ 1.0`)."""
    if obj is None or obj.type != "MESH":
        raise ValueError("Select a MESH object.")

    me = obj.data
    if not me.uv_layers:
        raise RuntimeError("Mesh must have a UVMap before baking a dye mask.")

    me.calc_loop_triangles()
    n_verts = len(me.vertices)
    uv_data = me.uv_layers.active.uv

    # Compute per-vertex RGB weights [0..1] based on source_mode
    v_rgb = np.zeros((n_verts, 3), dtype=np.float32)

    if source_mode == "MATERIALS":
        for poly in me.polygons:
            ch = min(max(poly.material_index, 0), 2)
            for vi in poly.vertices:
                v_rgb[vi, ch] = 1.0
    elif source_mode == "FACE_SETS":
        fs_attr = me.attributes.get(".sculpt_face_set")
        if fs_attr is not None and len(fs_attr.data) == len(me.polygons):
            unique_ids = sorted({int(fs_attr.data[i].value) for i in range(len(me.polygons))})
            id_to_ch = {fid: idx % 3 for idx, fid in enumerate(unique_ids)}
            for poly in me.polygons:
                ch = id_to_ch.get(int(fs_attr.data[poly.index].value), 0)
                for vi in poly.vertices:
                    v_rgb[vi, ch] = 1.0
        else:
            v_rgb[:, 0] = 1.0
    else:
        # VERTEX_GROUPS (DYE_PRIMARY / DYE_SECONDARY / DYE_ACCENT)
        vg_map = {ch: obj.vertex_groups.get(name) for ch, name in enumerate(DYE_VG_NAMES)}
        any_vg = any(v is not None for v in vg_map.values())
        if any_vg:
            for ch, vg in vg_map.items():
                if vg is None:
                    continue
                gidx = vg.index
                for v in me.vertices:
                    for g in v.groups:
                        if g.group == gidx and g.weight > 1e-4:
                            v_rgb[v.index, ch] = max(v_rgb[v.index, ch], g.weight)
            # Default unassigned vertices to Primary (R)
            unassigned = v_rgb.sum(axis=1) <= 1e-4
            v_rgb[unassigned, 0] = 1.0
        else:
            # Clean fallback: assign R=1 across mesh
            v_rgb[:, 0] = 1.0

    # Normalize per-vertex so R+G+B <= 1.0
    v_sum = v_rgb.sum(axis=1, keepdims=True)
    over = v_sum > 1.0
    v_rgb = np.where(over, v_rgb / np.maximum(v_sum, 1e-6), v_rgb)

    # Rasterize UV triangles into (size, size, 3) top-down glTF UV space (`flipY=false`: row = (1 - v) * (size - 1))
    mask = np.zeros((size, size, 3), dtype=np.float32)
    cov = np.zeros((size, size), dtype=bool)

    for tri in me.loop_triangles:
        loops = tri.loops
        verts = tri.vertices
        u0, v0 = float(uv_data[loops[0]].vector[0]), float(uv_data[loops[0]].vector[1])
        u1, v1 = float(uv_data[loops[1]].vector[0]), float(uv_data[loops[1]].vector[1])
        u2, v2 = float(uv_data[loops[2]].vector[0]), float(uv_data[loops[2]].vector[1])

        # glTF UV (0,0) = top-left when flipY=false -> Blender UV v=1 is top, v=0 is bottom
        x0, y0 = np.clip(u0, 0.0, 1.0) * (size - 1), np.clip(1.0 - v0, 0.0, 1.0) * (size - 1)
        x1, y1 = np.clip(u1, 0.0, 1.0) * (size - 1), np.clip(1.0 - v1, 0.0, 1.0) * (size - 1)
        x2, y2 = np.clip(u2, 0.0, 1.0) * (size - 1), np.clip(1.0 - v2, 0.0, 1.0) * (size - 1)

        xmin = max(0, int(np.floor(min(x0, x1, x2))))
        xmax = min(size - 1, int(np.ceil(max(x0, x1, x2))))
        ymin = max(0, int(np.floor(min(y0, y1, y2))))
        ymax = min(size - 1, int(np.ceil(max(y0, y1, y2))))
        denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if xmax < xmin or ymax < ymin or abs(denom) < 1e-8:
            continue

        gx = np.arange(xmin, xmax + 1, dtype=np.float32)[None, :]
        gy = np.arange(ymin, ymax + 1, dtype=np.float32)[:, None]
        w0 = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) / denom
        w1 = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) / denom
        w2 = 1.0 - w0 - w1

        inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        if not inside.any():
            continue

        c0, c1, c2 = v_rgb[verts[0]], v_rgb[verts[1]], v_rgb[verts[2]]
        interp = (
            w0[:, :, None] * c0[None, None, :]
            + w1[:, :, None] * c1[None, None, :]
            + w2[:, :, None] * c2[None, None, :]
        )
        patch = mask[ymin : ymax + 1, xmin : xmax + 1]
        patch[inside] = np.clip(interp[inside], 0.0, 1.0)
        cov[ymin : ymax + 1, xmin : xmax + 1] |= inside

    # Gutter dilation across empty UV margins so bilinear filtering stays crisp across seams
    for _ in range(dilation_passes):
        if cov.all():
            break
        padded_m = np.pad(mask, ((1, 1), (1, 1), (0, 0)), mode="edge")
        padded_c = np.pad(cov, ((1, 1), (1, 1)), mode="constant", constant_values=False)
        acc = np.zeros_like(mask)
        cnt = np.zeros((size, size), dtype=np.float32)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                nc = padded_c[1 + dy : 1 + dy + size, 1 + dx : 1 + dx + size]
                nm = padded_m[1 + dy : 1 + dy + size, 1 + dx : 1 + dx + size]
                acc += nm * nc[:, :, None]
                cnt += nc.astype(np.float32)
        fill = (~cov) & (cnt > 0.0)
        if not fill.any():
            break
        mask[fill] = acc[fill] / cnt[fill][:, None]
        cov[fill] = True

    # Quantize to uint8 while strictly enforcing R + G + B <= 255
    mask_u8 = np.rint(np.clip(mask, 0.0, 1.0) * 255.0).astype(np.int32)
    ch_sum = mask_u8.sum(axis=2, keepdims=True)
    overflow = ch_sum > 255
    if overflow.any():
        scale = 255.0 / np.maximum(ch_sum, 1)
        mask_u8 = np.where(overflow, np.floor(mask_u8 * scale).astype(np.int32), mask_u8)
    mask_u8 = np.clip(mask_u8, 0, 255).astype(np.uint8)

    out_path = Path(out_png_path).resolve()
    _save_rgb_png_blender(mask_u8, out_path)

    # Auto-calibrate baseline hex colors from BaseColor texture weighted by channel mask (lumRatio ~ 1.0)
    base_rgb = _extract_base_color_rgb_array(obj, size)
    calibrated_hex: list[str] = []
    calibrated_rgb: list[tuple[float, float, float]] = []
    channel_coverage: list[float] = []
    for ch in range(3):
        w_ch = mask_u8[:, :, ch].astype(np.float32) / 255.0
        w_sum = float(w_ch.sum())
        channel_coverage.append(round(w_sum / float(size * size), 4))
        if w_sum > 1.0:
            avg_c = (base_rgb * w_ch[:, :, None]).sum(axis=(0, 1)) / w_sum
            rgb_t = (float(avg_c[0]), float(avg_c[1]), float(avg_c[2]))
        else:
            rgb_t = (0.72, 0.72, 0.72)
        calibrated_rgb.append(rgb_t)
        calibrated_hex.append(_rgb_to_hex(rgb_t))

    max_sum = int(mask_u8.astype(np.int32).sum(axis=2).max())
    return {
        "pngPath": str(out_path),
        "size": size,
        "maxChannelSum": max_sum,
        "colors": calibrated_hex,
        "colorsRgb": calibrated_rgb,
        "coverage": channel_coverage,
    }


def pack_pbr_orm_texture(
    out_png_path: Path | str,
    roughness_value: float = 0.72,
    metallic_value: float = 0.0,
    ao_value: float = 1.0,
    size: int = 512,
    assign_to_material: bpy.types.Material | None = None,
) -> Path:
    """Pack glTF ORM/MetallicRoughness PNG (R=AO/0, G=Roughness, B=Metallic) and optionally wire to material."""
    arr = np.zeros((size, size, 3), dtype=np.uint8)
    arr[:, :, 0] = int(round(max(0.0, min(1.0, ao_value)) * 255))
    arr[:, :, 1] = int(round(max(0.0, min(1.0, roughness_value)) * 255))
    arr[:, :, 2] = int(round(max(0.0, min(1.0, metallic_value)) * 255))

    out_path = Path(out_png_path).resolve()
    _save_rgb_png_blender(arr, out_path)

    if assign_to_material is not None and assign_to_material.use_nodes:
        nt = assign_to_material.node_tree
        bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None:
            tex = nt.nodes.new("ShaderNodeTexImage")
            tex.image = bpy.data.images.load(str(out_path), check_existing=True)
            tex.image.colorspace_settings.name = "Non-Color"
            sep = nt.nodes.new("ShaderNodeSeparateColor")
            nt.links.new(tex.outputs["Color"], sep.inputs["Color"])
            nt.links.new(sep.outputs["Green"], bsdf.inputs["Roughness"])
            nt.links.new(sep.outputs["Blue"], bsdf.inputs["Metallic"])

    return out_path


class INTERVERSE_OT_assign_dye_channel(Operator):
    bl_idname = "interverse.assign_dye_channel"
    bl_label = "Assign Dye Channel"
    bl_description = "Assign selected faces/verts to Dye Primary (R), Secondary (G), or Accent (B)"
    bl_options = {"REGISTER", "UNDO"}

    channel: bpy.props.IntProperty(name="Channel", default=0, min=0, max=2)

    def execute(self, context):
        obj = context.active_object
        try:
            res = assign_dye_channel_to_selection(obj, self.channel)
            context.scene.interverse_avatar.dye_enabled = True
            self.report({"INFO"}, f"Assigned {res['verts']} verts to {res['channel']}.")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_bake_dye_mask(Operator):
    bl_idname = "interverse.bake_dye_mask"
    bl_label = "Bake 3-Ch Dye Mask PNG"
    bl_description = "Bake gutter-dilated 512px RGB dye mask (R+G+B<=255, flipY=false) and calibrate baseline hex colors"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        props = context.scene.interverse_avatar
        if obj is None or obj.type != "MESH":
            self.report({"ERROR"}, "Select a MESH object.")
            return {"CANCELLED"}
        out_dir = Path(bpy.path.abspath(props.export_output_dir)) if props.export_output_dir.strip() else Path.home() / "InterverseExports"
        slug = props.asset_id.strip() or obj.name
        out_png = out_dir / f"{slug}-dye.png"
        try:
            res = bake_dye_mask_png(
                obj,
                out_png_path=out_png,
                source_mode=props.dye_source_mode,
                size=props.dye_resolution,
            )
            props.dye_enabled = True
            props.dye_mask_path = res["pngPath"]
            props.dye_color_r = res["colorsRgb"][0]
            props.dye_color_g = res["colorsRgb"][1]
            props.dye_color_b = res["colorsRgb"][2]
            self.report({"INFO"}, f"Baked dye mask {Path(res['pngPath']).name} (colors={res['colors']}).")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class INTERVERSE_OT_pack_pbr_orm(Operator):
    bl_idname = "interverse.pack_pbr_orm"
    bl_label = "Pack PBR MR Texture"
    bl_description = "Pack glTF MetallicRoughness PNG and wire into active object's primary material"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        props = context.scene.interverse_avatar
        if obj is None or obj.type != "MESH":
            self.report({"ERROR"}, "Select a MESH object.")
            return {"CANCELLED"}
        out_dir = Path(bpy.path.abspath(props.export_output_dir)) if props.export_output_dir.strip() else Path.home() / "InterverseExports"
        slug = props.asset_id.strip() or obj.name
        mat = obj.data.materials[0] if obj.data.materials else None
        out_png = pack_pbr_orm_texture(out_dir / f"{slug}-mr.png", assign_to_material=mat)
        self.report({"INFO"}, f"Packed PBR MR map: {out_png.name}")
        return {"FINISHED"}


CLASSES = (
    INTERVERSE_OT_assign_dye_channel,
    INTERVERSE_OT_bake_dye_mask,
    INTERVERSE_OT_pack_pbr_orm,
)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
