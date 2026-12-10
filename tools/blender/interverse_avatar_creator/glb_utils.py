"""Pure-Python GLB binary utilities: read/write GLB, extract IBMs/bindMatrix, inject extras.interverseAsset v1."""

from __future__ import annotations

import base64
import json
import struct
from pathlib import Path
from typing import Any

import numpy as np

GLB_MAGIC = b"glTF"
GLB_VERSION = 2
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942

COMPONENT_DTYPE: dict[int, str] = {
    5120: "<i1",
    5121: "<u1",
    5122: "<i2",
    5123: "<u2",
    5125: "<u4",
    5126: "<f4",
}

TYPE_COMPONENTS: dict[str, int] = {
    "SCALAR": 1,
    "VEC2": 2,
    "VEC3": 3,
    "VEC4": 4,
    "MAT2": 4,
    "MAT3": 9,
    "MAT4": 16,
}


def read_glb(path: Path | str) -> tuple[dict[str, Any], bytearray]:
    """Read a binary .glb file and return (gltf_json_dict, bin_chunk_bytearray)."""
    raw = Path(path).read_bytes()
    if len(raw) < 20 or raw[:4] != GLB_MAGIC:
        raise ValueError(f"{path}: Not a valid GLB binary file.")
    version, total_length = struct.unpack_from("<II", raw, 4)
    if version != GLB_VERSION:
        raise ValueError(f"{path}: Unsupported glTF version {version}.")

    offset = 12
    gltf_json: dict[str, Any] | None = None
    binary = bytearray()
    while offset + 8 <= min(len(raw), total_length):
        chunk_len, chunk_type = struct.unpack_from("<II", raw, offset)
        offset += 8
        chunk_data = raw[offset : offset + chunk_len]
        offset += chunk_len
        if chunk_type == CHUNK_JSON:
            gltf_json = json.loads(chunk_data.decode("utf-8"))
        elif chunk_type == CHUNK_BIN:
            binary = bytearray(chunk_data)

    if gltf_json is None:
        raise ValueError(f"{path}: Missing JSON chunk in GLB.")
    return gltf_json, binary


def write_glb(path: Path | str, gltf_json: dict[str, Any], binary: bytes | bytearray) -> None:
    """Write a glTF JSON dict and BIN chunk as a 4-byte aligned binary .glb."""
    json_bytes = json.dumps(gltf_json, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    json_pad = (4 - (len(json_bytes) % 4)) % 4
    json_chunk = json_bytes + (b" " * json_pad)

    bin_bytes = bytes(binary)
    bin_pad = (4 - (len(bin_bytes) % 4)) % 4
    bin_chunk = bin_bytes + (b"\x00" * bin_pad)

    has_bin = len(bin_chunk) > 0
    total_len = 12 + 8 + len(json_chunk) + (8 + len(bin_chunk) if has_bin else 0)

    out = bytearray()
    out.extend(GLB_MAGIC)
    out.extend(struct.pack("<II", GLB_VERSION, total_len))
    out.extend(struct.pack("<II", len(json_chunk), CHUNK_JSON))
    out.extend(json_chunk)
    if has_bin:
        out.extend(struct.pack("<II", len(bin_chunk), CHUNK_BIN))
        out.extend(bin_chunk)

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(bytes(out))


def read_accessor(gltf: dict[str, Any], binary: bytes | bytearray, accessor_index: int) -> np.ndarray:
    """Read a glTF accessor into a numpy array."""
    acc = gltf["accessors"][accessor_index]
    dtype = np.dtype(COMPONENT_DTYPE[acc["componentType"]])
    n_comp = TYPE_COMPONENTS[acc["type"]]
    count = int(acc["count"])

    if "bufferView" not in acc:
        shape = (count, n_comp) if n_comp > 1 else (count,)
        return np.zeros(shape, dtype=dtype)

    bv = gltf["bufferViews"][acc["bufferView"]]
    base_offset = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    byte_stride = int(bv.get("byteStride", 0))
    elem_bytes = dtype.itemsize * n_comp

    if byte_stride == 0 or byte_stride == elem_bytes:
        arr = np.frombuffer(binary, dtype=dtype, count=count * n_comp, offset=base_offset).copy()
        return arr.reshape((count, n_comp)) if n_comp > 1 else arr

    out = np.empty((count, n_comp), dtype=dtype)
    for i in range(count):
        off = base_offset + i * byte_stride
        out[i] = np.frombuffer(binary, dtype=dtype, count=n_comp, offset=off)
    return out[:, 0] if n_comp == 1 else out


def _node_local_matrix(node: dict[str, Any]) -> np.ndarray:
    """Return 4x4 column-major glTF node local transform as standard row-major numpy (4,4)."""
    if "matrix" in node:
        return np.array(node["matrix"], dtype=np.float64).reshape((4, 4)).T
    t = node.get("translation", [0.0, 0.0, 0.0])
    r = node.get("rotation", [0.0, 0.0, 0.0, 1.0])  # [x, y, z, w]
    s = node.get("scale", [1.0, 1.0, 1.0])
    x, y, z, w = float(r[0]), float(r[1]), float(r[2]), float(r[3])
    rot = np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w), 0.0],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w), 0.0],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y), 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    scale = np.diag([float(s[0]), float(s[1]), float(s[2]), 1.0])
    mat = rot @ scale
    mat[0, 3] = float(t[0])
    mat[1, 3] = float(t[1])
    mat[2, 3] = float(t[2])
    return mat


def compute_node_world_matrices(gltf: dict[str, Any]) -> list[np.ndarray]:
    """Compute world matrices for every glTF node."""
    nodes = gltf.get("nodes", [])
    n = len(nodes)
    parent = [-1] * n
    for idx, node in enumerate(nodes):
        for child in node.get("children", []):
            if 0 <= child < n:
                parent[child] = idx
    cache: list[np.ndarray | None] = [None] * n

    def resolve(i: int) -> np.ndarray:
        if cache[i] is not None:
            return cache[i]  # type: ignore[return-value]
        local = _node_local_matrix(nodes[i])
        mat = resolve(parent[i]) @ local if parent[i] >= 0 else local
        cache[i] = mat
        return mat

    return [resolve(i) for i in range(n)]


def extract_skin_bind_data(path: Path | str) -> dict[str, Any]:
    """Extract mesh bindMatrix and per-bone inverseBindMatrices from a rigged GLB.

    Returns {
      "bindMatrix": np.ndarray (4,4) | None,
      "boneInverses": dict[bone_name, np.ndarray (4,4)],
      "bones": list[str],
    }.
    """
    gltf, binary = read_glb(path)
    nodes = gltf.get("nodes", [])
    skins = gltf.get("skins", [])
    if not skins:
        return {"bindMatrix": None, "boneInverses": {}, "bones": []}

    worlds = compute_node_world_matrices(gltf)
    skin_idx = 0
    bind_matrix = np.eye(4, dtype=np.float64)
    for node_idx, node in enumerate(nodes):
        if "skin" in node and "mesh" in node:
            skin_idx = int(node["skin"])
            bind_matrix = worlds[node_idx]
            break

    skin = skins[skin_idx]
    joints = skin.get("joints", [])
    bones = [nodes[j].get("name", f"joint_{j}") for j in joints]
    bone_inverses: dict[str, np.ndarray] = {}
    if "inverseBindMatrices" in skin:
        ibms = read_accessor(gltf, binary, int(skin["inverseBindMatrices"])).astype(np.float64)
        for idx, j in enumerate(joints):
            name = nodes[j].get("name", f"joint_{j}")
            # glTF stores MAT4 column-major; reshape(4,4).T yields row-major 4x4
            bone_inverses[name] = ibms[idx].reshape((4, 4)).T
    else:
        for j in joints:
            name = nodes[j].get("name", f"joint_{j}")
            bone_inverses[name] = np.linalg.inv(worlds[j])

    return {
        "bindMatrix": bind_matrix,
        "boneInverses": bone_inverses,
        "bones": bones,
    }


def inject_interverse_asset_extras(
    glb_path: Path | str,
    asset_extras: dict[str, Any],
    nedo_cloth_payload: dict[str, Any] | None = None,
) -> None:
    """Inject `extras.interverseAsset` v1 into the GLB's scene, asset, and primary mesh node.

    Also ensures `extras.nedoCloth` is written as a parsed JSON object on the primary mesh node
    when provided (and parses any JSON string written by Blender custom properties).
    """
    gltf, binary = read_glb(glb_path)

    # 1. Write on asset.extras
    gltf.setdefault("asset", {}).setdefault("extras", {})["interverseAsset"] = asset_extras

    # 2. Write on default scene extras
    scenes = gltf.get("scenes", [])
    scene_idx = int(gltf.get("scene", 0))
    if scenes and 0 <= scene_idx < len(scenes):
        scenes[scene_idx].setdefault("extras", {})["interverseAsset"] = asset_extras

    # 3. Write on primary mesh node extras AND mesh extras (for multi-material garments & runtime readers)
    nodes = gltf.get("nodes", [])
    meshes = gltf.get("meshes", [])
    primary_node = next((n for n in nodes if "mesh" in n), None)
    if primary_node is not None:
        extras = primary_node.setdefault("extras", {})
        extras["interverseAsset"] = asset_extras
        resolved_nedo = nedo_cloth_payload
        if resolved_nedo is None and isinstance(extras.get("nedoCloth"), str):
            try:
                resolved_nedo = json.loads(extras["nedoCloth"])
            except Exception:
                resolved_nedo = None
        elif resolved_nedo is None and isinstance(extras.get("nedoCloth"), dict):
            resolved_nedo = extras["nedoCloth"]
        if resolved_nedo is not None:
            extras["nedoCloth"] = resolved_nedo
            mesh_idx = int(primary_node["mesh"])
            if 0 <= mesh_idx < len(meshes):
                mesh_extras = meshes[mesh_idx].setdefault("extras", {})
                mesh_extras["nedoCloth"] = resolved_nedo
        # Clean up internal addon temporary keys if any leaked onto node extras
        extras.pop("interverseAssetJson", None)

    write_glb(glb_path, gltf, binary)


def read_interverse_asset_extras(glb_path: Path | str) -> dict[str, Any] | None:
    """Read `extras.interverseAsset` from a GLB (checks scene, primary node, asset)."""
    gltf, _ = read_glb(glb_path)
    scenes = gltf.get("scenes", [])
    scene_idx = int(gltf.get("scene", 0))
    if scenes and 0 <= scene_idx < len(scenes):
        val = scenes[scene_idx].get("extras", {}).get("interverseAsset")
        if isinstance(val, dict):
            return val
    for node in gltf.get("nodes", []):
        val = node.get("extras", {}).get("interverseAsset")
        if isinstance(val, dict):
            return val
    val = gltf.get("asset", {}).get("extras", {}).get("interverseAsset")
    return val if isinstance(val, dict) else None


def file_to_data_uri(path: Path | str, mime: str) -> str:
    """Encode a file as a base64 data URI."""
    raw = Path(path).read_bytes()
    b64 = base64.b64encode(raw).decode("ascii")
    return f"data:{mime};base64,{b64}"
