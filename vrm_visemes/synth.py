"""Experimental: generate a jaw-open morph target from a humanoid `jaw` bone.

Used only when a model has NO usable mouth morphs. The jaw rotation is baked into
a new "VV_JawOpen" morph target on every skinned primitive that is weighted to the
jaw bone; the vowels are then bound to that morph at different strengths.

Models without a jaw bone are NOT synthesized: guessing a lip region on a fused
Meshy/Tripo mesh without a jaw produces broken faces, so we refuse and say so.
"""
from __future__ import annotations

import math

from .glb import GLB
from .model import detect_version, humanoid_bone_node

SYNTH_NAME = "VV_JawOpen"
JAW_ANGLE_DEG = 18.0

_CT = {5120: ("i1", 1), 5121: ("u1", 1), 5122: ("i2", 2), 5123: ("u2", 2), 5125: ("u4", 4), 5126: ("f4", 4)}
_NC = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
_NORM_DIV = {5120: 127.0, 5121: 255.0, 5122: 32767.0, 5123: 65535.0}


def _np():
    try:
        import numpy as np
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("jaw synthesis needs numpy: pip install 'vrm-visemes[synth]'") from exc
    return np


def read_accessor(glb: GLB, idx: int):
    np = _np()
    acc = glb.json["accessors"][idx]
    dt, size = _CT[acc["componentType"]]
    nc = _NC[acc["type"]]
    count = acc["count"]
    if "bufferView" not in acc:
        arr = np.zeros((count, nc), dtype=np.float64)
    else:
        bv = glb.json["bufferViews"][acc["bufferView"]]
        if bv.get("buffer", 0) != 0:
            raise ValueError("only buffer 0 (the GLB BIN chunk) is supported")
        start = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
        stride = bv.get("byteStride") or size * nc
        raw = np.frombuffer(glb.bin, dtype=np.uint8, count=stride * (count - 1) + size * nc, offset=start)
        rows = np.lib.stride_tricks.as_strided(raw, shape=(count, size * nc), strides=(stride, 1))
        arr = np.ascontiguousarray(rows).view("<" + dt).reshape(count, nc).astype(np.float64)
    if acc.get("normalized") and acc["componentType"] in _NORM_DIV:
        arr = arr / _NORM_DIV[acc["componentType"]]
    if "sparse" in acc:
        raise ValueError("sparse accessors are not supported for synthesis")
    return arr


def _add_vec3_accessor(glb: GLB, data) -> int:
    np = _np()
    data = np.asarray(data, dtype="<f4")
    off = glb.append_bin(data.tobytes())
    bvs = glb.json.setdefault("bufferViews", [])
    bvs.append({"buffer": 0, "byteOffset": off, "byteLength": int(data.nbytes)})
    accs = glb.json.setdefault("accessors", [])
    accs.append({"bufferView": len(bvs) - 1, "componentType": 5126, "count": int(len(data)), "type": "VEC3",
                 "min": [float(x) for x in data.min(axis=0)], "max": [float(x) for x in data.max(axis=0)]})
    return len(accs) - 1


def _add_zero_accessor(glb: GLB, count: int) -> int:
    accs = glb.json.setdefault("accessors", [])
    accs.append({"componentType": 5126, "count": int(count), "type": "VEC3", "min": [0.0, 0.0, 0.0], "max": [0.0, 0.0, 0.0]})
    return len(accs) - 1


def can_synthesize(gltf: dict) -> tuple[bool, str]:
    jaw = humanoid_bone_node(gltf, "jaw")
    if jaw is None:
        return False, ("no mouth morph targets and no humanoid 'jaw' bone, so vowel shapes can't be generated "
                       "reliably (it would mean guessing the lip region of the mesh). Add mouth shape keys "
                       "in Blender or VRoid first, then run fix again")
    for skin in gltf.get("skins", []):
        if jaw in skin.get("joints", []):
            return True, "jaw bone found"
    return False, "the 'jaw' bone is not used by any skin, so it can't move the mouth"


def synthesize_jaw_morph(glb: GLB, angle_deg: float = JAW_ANGLE_DEG) -> dict[int, int]:
    """Bake a jaw-open morph. Returns {mesh_idx: new morph index} for meshes that move."""
    np = _np()
    g = glb.json
    jaw = humanoid_bone_node(g, "jaw")
    # VRM 1.0 faces +Z, VRM 0.x faces -Z. Opening = chin moves down and back.
    sign = 1.0 if detect_version(g) == "1.0" else -1.0
    a = math.radians(angle_deg) * sign
    c, s = math.cos(a), math.sin(a)
    rot = np.array([[1, 0, 0], [0, c, -s], [0, s, c]])

    mesh_skins: dict[int, int] = {}
    for node in g.get("nodes", []):
        if "mesh" in node and "skin" in node:
            mesh_skins.setdefault(node["mesh"], node["skin"])

    result: dict[int, int] = {}
    for mi, si in mesh_skins.items():
        skin = g["skins"][si]
        joints = skin.get("joints", [])
        if jaw not in joints:
            continue
        jslot = joints.index(jaw)
        if "inverseBindMatrices" in skin:
            ibm = read_accessor(glb, skin["inverseBindMatrices"])[jslot].reshape(4, 4).T  # column-major
            pivot = np.linalg.inv(ibm)[:3, 3]
        else:
            pivot = np.zeros(3)
        mesh = g["meshes"][mi]
        prims = mesh["primitives"]
        deltas = []
        moved = False
        for p in prims:
            attrs = p.get("attributes", {})
            if "POSITION" not in attrs or "JOINTS_0" not in attrs or "WEIGHTS_0" not in attrs:
                deltas.append((None, g["accessors"][attrs["POSITION"]]["count"] if "POSITION" in attrs else 0))
                continue
            pos = read_accessor(glb, attrs["POSITION"])
            w = np.zeros(len(pos))
            k = 0
            while f"JOINTS_{k}" in attrs and f"WEIGHTS_{k}" in attrs:
                jj = read_accessor(glb, attrs[f"JOINTS_{k}"]).astype(int)
                ww = read_accessor(glb, attrs[f"WEIGHTS_{k}"])
                w += np.where(jj == jslot, ww, 0.0).sum(axis=1)
                k += 1
            if not np.any(w > 1e-4):
                deltas.append((None, len(pos)))
                continue
            rel = pos - pivot
            d = (rel @ rot.T - rel) * w[:, None]
            deltas.append((d, len(pos)))
            moved = True
        if not moved:
            continue
        for p, (d, count) in zip(prims, deltas):
            acc = _add_vec3_accessor(glb, d) if d is not None else _add_zero_accessor(glb, count)
            p.setdefault("targets", []).append({"POSITION": acc})
            ex = p.get("extras")
            if isinstance(ex, dict) and isinstance(ex.get("targetNames"), list):
                ex["targetNames"].append(SYNTH_NAME)
        new_index = len(prims[0]["targets"]) - 1
        mex = mesh.setdefault("extras", {})
        names = mex.get("targetNames")
        if not isinstance(names, list):
            names = [f"morph_{i}" for i in range(new_index)]
        names.append(SYNTH_NAME)
        mex["targetNames"] = names
        if "weights" in mesh:
            mesh["weights"].append(0.0)
        for node in g.get("nodes", []):
            if node.get("mesh") == mi and "weights" in node:
                node["weights"].append(0.0)
        result[mi] = new_index
    return result
