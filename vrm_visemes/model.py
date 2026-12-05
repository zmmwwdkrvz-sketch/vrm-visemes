"""VRM structure helpers: version detection, morph names, preset audit."""
from __future__ import annotations

from dataclasses import dataclass, field

VOWELS = ["aa", "ih", "ou", "ee", "oh"]          # VRM 1.0 preset names
V0_PRESET = {"aa": "a", "ih": "i", "ou": "u", "ee": "e", "oh": "o"}  # VRM 0.x
V0_NAME = {"aa": "A", "ih": "I", "ou": "U", "ee": "E", "oh": "O"}
LABEL = {"aa": "A", "ih": "I", "ou": "U", "ee": "E", "oh": "O"}


def detect_version(gltf: dict) -> str | None:
    ext = gltf.get("extensions") or {}
    if "VRMC_vrm" in ext:
        return "1.0"
    if "VRM" in ext:
        return "0.x"
    return None


def target_count(gltf: dict, mesh_idx: int) -> int:
    prims = gltf["meshes"][mesh_idx].get("primitives", [])
    return max((len(p.get("targets", []) or []) for p in prims), default=0)


def morph_names(gltf: dict, mesh_idx: int) -> list[str]:
    """Morph target names for a mesh (mesh.extras.targetNames, else primitive extras)."""
    mesh = gltf["meshes"][mesh_idx]
    n = target_count(gltf, mesh_idx)
    names = (mesh.get("extras") or {}).get("targetNames")
    if not names:
        for p in mesh.get("primitives", []):
            names = (p.get("extras") or {}).get("targetNames")
            if names:
                break
    names = list(names or [])
    if len(names) < n:
        names += [f"morph_{i}" for i in range(len(names), n)]
    return [str(x) for x in names[:n]]


def mesh_nodes(gltf: dict) -> dict[int, list[int]]:
    out: dict[int, list[int]] = {}
    for ni, node in enumerate(gltf.get("nodes", [])):
        if "mesh" in node:
            out.setdefault(node["mesh"], []).append(ni)
    return out


def all_morphs(gltf: dict) -> dict[int, list[str]]:
    """{mesh_idx: [names]} for every mesh that has morph targets."""
    return {mi: morph_names(gltf, mi) for mi in range(len(gltf.get("meshes", [])))
            if target_count(gltf, mi) > 0}


def humanoid_bone_node(gltf: dict, bone: str) -> int | None:
    ext = gltf.get("extensions") or {}
    if "VRMC_vrm" in ext:
        hb = (ext["VRMC_vrm"].get("humanoid") or {}).get("humanBones") or {}
        b = hb.get(bone)
        return b.get("node") if b else None
    if "VRM" in ext:
        for b in (ext["VRM"].get("humanoid") or {}).get("humanBones") or []:
            if b.get("bone") == bone:
                return b.get("node")
    return None


# ---------------------------------------------------------------- presets
def _v1_preset_map(gltf: dict) -> dict:
    return (((gltf.get("extensions") or {}).get("VRMC_vrm") or {}).get("expressions") or {}).get("preset") or {}


def _v0_groups(gltf: dict) -> list:
    return (((gltf.get("extensions") or {}).get("VRM") or {}).get("blendShapeMaster") or {}).get("blendShapeGroups") or []


def find_v0_group(gltf: dict, vowel: str) -> dict | None:
    want = V0_PRESET[vowel]
    for g in _v0_groups(gltf):
        if str(g.get("presetName", "")).lower() == want:
            return g
    return None


@dataclass
class PresetStatus:
    vowel: str
    status: str                     # ok | missing | empty | broken
    binds: list[tuple[int, int, float]] = field(default_factory=list)  # (mesh, morph, weight 0..1)
    invalid_binds: int = 0
    note: str = ""

    def to_dict(self, gltf: dict) -> dict:
        return {
            "vowel": LABEL[self.vowel], "preset": self.vowel, "status": self.status,
            "binds": [{"mesh": m, "morph": i, "name": morph_names(gltf, m)[i], "weight": round(w, 4)}
                      for m, i, w in self.binds],
            "invalid_binds": self.invalid_binds, "note": self.note,
        }


def preset_status(gltf: dict, vowel: str) -> PresetStatus:
    version = detect_version(gltf)
    meshes = gltf.get("meshes", [])
    nodes = gltf.get("nodes", [])
    valid: list[tuple[int, int, float]] = []
    invalid = 0
    material_binds = False
    if version == "1.0":
        p = _v1_preset_map(gltf).get(vowel)
        if p is None:
            return PresetStatus(vowel, "missing")
        material_binds = bool(p.get("materialColorBinds") or p.get("textureTransformBinds"))
        raw = p.get("morphTargetBinds") or []
        for b in raw:
            ni, idx, w = b.get("node"), b.get("index"), float(b.get("weight", 1.0))
            mi = nodes[ni].get("mesh") if isinstance(ni, int) and 0 <= ni < len(nodes) else None
            if mi is None or not isinstance(idx, int) or not (0 <= idx < target_count(gltf, mi)):
                invalid += 1
            elif w > 0:
                valid.append((mi, idx, w))
    elif version == "0.x":
        g = find_v0_group(gltf, vowel)
        if g is None:
            return PresetStatus(vowel, "missing")
        material_binds = bool(g.get("materialValues"))
        raw = g.get("binds") or []
        for b in raw:
            mi, idx, w = b.get("mesh"), b.get("index"), float(b.get("weight", 100)) / 100.0
            if not isinstance(mi, int) or not (0 <= mi < len(meshes)) or not isinstance(idx, int) \
                    or not (0 <= idx < target_count(gltf, mi)):
                invalid += 1
            elif w > 0:
                valid.append((mi, idx, w))
    else:
        return PresetStatus(vowel, "missing", note="not a VRM")
    if valid:
        return PresetStatus(vowel, "ok", valid, invalid)
    if material_binds:
        return PresetStatus(vowel, "ok", [], invalid, note="driven by material/texture binds (2D mouth)")
    if invalid:
        return PresetStatus(vowel, "broken", [], invalid, note="binds point at morphs that do not exist")
    return PresetStatus(vowel, "empty", note="preset exists but binds nothing")
