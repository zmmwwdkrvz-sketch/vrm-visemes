"""Build tiny synthetic VRM files in code (no real character models in the repo)."""
from __future__ import annotations

import struct

from vrm_visemes.glb import GLB, dump_glb


class _Bin:
    def __init__(self):
        self.data = bytearray()
        self.views: list[dict] = []
        self.accessors: list[dict] = []

    def add(self, fmt: str, rows: list, ctype: int, typ: str, minmax=False) -> int:
        while len(self.data) % 4:
            self.data.append(0)
        off = len(self.data)
        for r in rows:
            self.data += struct.pack("<" + fmt, *r)
        self.views.append({"buffer": 0, "byteOffset": off, "byteLength": len(self.data) - off})
        acc = {"bufferView": len(self.views) - 1, "componentType": ctype, "count": len(rows), "type": typ}
        if minmax:
            acc["min"] = [min(r[i] for r in rows) for i in range(len(rows[0]))]
            acc["max"] = [max(r[i] for r in rows) for i in range(len(rows[0]))]
        self.accessors.append(acc)
        return len(self.accessors) - 1


QUAD = [(-0.1, 1.5, 0.1), (0.1, 1.5, 0.1), (0.1, 1.4, 0.1), (-0.1, 1.4, 0.1)]


def build_vrm(version: str = "1.0", meshes: list[dict] | None = None, presets: dict | None = None,
              jaw: bool = False, extra_expressions: bool = True, names_on: str = "mesh") -> bytes:
    """meshes: [{"name": str, "morphs": [names]}]. presets: VRM1 {"aa": {...}} or VRM0 [groups]."""
    meshes = meshes if meshes is not None else [{"name": "Face", "morphs": []}]
    b = _Bin()
    gm, nodes = [], []
    # skeleton: hips(0) -> head(1) -> jaw(2 optional)
    nodes.append({"name": "Hips", "children": [1]})
    fwd = 1.0 if version == "1.0" else -1.0     # VRM 1.0 faces +Z, VRM 0.x faces -Z
    quad = [(x, y, z * fwd) for x, y, z in QUAD]
    nodes.append({"name": "Head", "translation": [0, 1.45, 0], "children": [2]})
    # node 2 is always present so mesh nodes start at index 3
    nodes.append({"name": "Jaw" if jaw else "HeadTop_End", "translation": [0, -0.02, 0.02 * fwd]})
    skins = []
    for m in meshes:
        pos = b.add("fff", quad, 5126, "VEC3", minmax=True)
        idx = b.add("HHH", [(0, 1, 2), (0, 2, 3)], 5123, "SCALAR")
        attrs = {"POSITION": pos}
        if jaw:
            # top two verts -> head (joint 0), bottom two -> jaw (joint 1)
            attrs["JOINTS_0"] = b.add("BBBB", [(0, 0, 0, 0), (0, 0, 0, 0), (1, 0, 0, 0), (1, 0, 0, 0)], 5121, "VEC4")
            attrs["WEIGHTS_0"] = b.add("ffff", [(1, 0, 0, 0)] * 4, 5126, "VEC4")
        targets = []
        for k, _ in enumerate(m["morphs"]):
            d = [(0.0, -0.001 * (k + 1), 0.0)] * 4
            targets.append({"POSITION": b.add("fff", d, 5126, "VEC3", minmax=True)})
        prim = {"attributes": attrs, "indices": idx}
        if targets:
            prim["targets"] = targets
        mesh = {"name": m["name"], "primitives": [prim]}
        if m["morphs"]:
            if names_on == "mesh":
                mesh["extras"] = {"targetNames": list(m["morphs"])}
            else:
                prim["extras"] = {"targetNames": list(m["morphs"])}
            mesh["weights"] = [0.0] * len(m["morphs"])
        gm.append(mesh)
        node = {"name": m["name"], "mesh": len(gm) - 1}
        if jaw:
            if not skins:
                ibm = []
                for t in ([0, 1.45, 0], [0, 1.43, 0.02 * fwd]):
                    ibm.append((1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, -t[0], -t[1], -t[2], 1))
                skins.append({"joints": [1, 2], "inverseBindMatrices": b.add("f" * 16, ibm, 5126, "MAT4")})
            node["skin"] = 0
        nodes.append(node)
    mesh_node_ids = list(range(len(nodes) - len(meshes), len(nodes)))
    nodes[0]["children"] = [1] + mesh_node_ids

    gltf = {
        "asset": {"version": "2.0", "generator": "vrm-visemes test fixture"},
        "scene": 0, "scenes": [{"nodes": [0]}], "nodes": nodes, "meshes": gm,
        "buffers": [{"byteLength": 0}], "bufferViews": b.views, "accessors": b.accessors,
        "extensionsUsed": [],
    }
    if skins:
        gltf["skins"] = skins
    if version == "1.0":
        bones = {"hips": {"node": 0}, "head": {"node": 1}}
        if jaw:
            bones["jaw"] = {"node": 2}
        expr = {"preset": dict(presets or {})}
        if extra_expressions:
            expr["preset"].setdefault("happy", {"morphTargetBinds": [], "isBinary": False,
                                                "overrideBlink": "none", "overrideLookAt": "none",
                                                "overrideMouth": "none"})
            expr["custom"] = {"Wink": {"morphTargetBinds": [], "isBinary": True}}
        gltf["extensions"] = {"VRMC_vrm": {"specVersion": "1.0", "meta": {"name": "Test", "authors": ["test"],
                                                                         "licenseUrl": "https://vrm.dev/licenses/1.0/"},
                                           "humanoid": {"humanBones": bones}, "expressions": expr}}
        gltf["extensionsUsed"] = ["VRMC_vrm"]
    else:
        bones = [{"bone": "hips", "node": 0}, {"bone": "head", "node": 1}]
        if jaw:
            bones.append({"bone": "jaw", "node": 2})
        groups = list(presets or [])
        if extra_expressions:
            groups.append({"name": "Joy", "presetName": "joy", "binds": [], "materialValues": [], "isBinary": False})
        gltf["extensions"] = {"VRM": {"specVersion": "0.0", "meta": {"title": "Test"},
                                      "humanoid": {"humanBones": bones},
                                      "blendShapeMaster": {"blendShapeGroups": groups}}}
        gltf["extensionsUsed"] = ["VRM"]
    gltf["buffers"][0]["byteLength"] = len(b.data)
    return dump_glb(GLB(json=gltf, bin=bytes(b.data)))


VROID = ["Fcl_ALL_Neutral", "Fcl_EYE_Close", "Fcl_MTH_Close", "Fcl_MTH_A", "Fcl_MTH_I", "Fcl_MTH_U",
         "Fcl_MTH_E", "Fcl_MTH_O", "Fcl_MTH_Angry"]
ARKIT = ["eyeBlinkLeft", "eyeBlinkRight", "jawOpen", "mouthFunnel", "mouthPucker", "mouthSmileLeft",
         "mouthSmileRight", "mouthStretchLeft", "mouthStretchRight", "mouthLowerDownLeft",
         "mouthLowerDownRight", "mouthUpperUpLeft", "mouthUpperUpRight", "browInnerUp"]
VRCHAT = ["vrc.blink_left", "vrc.v_sil", "vrc.v_pp", "vrc.v_aa", "vrc.v_ih", "vrc.v_ou", "vrc.v_e", "vrc.v_oh"]
MMD = ["まばたき", "あ", "い", "う", "え", "お", "にやり"]
