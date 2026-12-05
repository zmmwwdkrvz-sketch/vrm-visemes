"""Audit and fix logic shared by the CLI and the Python API."""
from __future__ import annotations

from dataclasses import dataclass, field

from . import grok as grok_mod
from .glb import GLB
from .heuristics import VowelMatch, match_vowels
from .model import (LABEL, V0_NAME, V0_PRESET, VOWELS, PresetStatus, all_morphs, detect_version,
                    find_v0_group, mesh_nodes, preset_status)

JAW_WEIGHTS = {"aa": 1.0, "ih": 0.3, "ou": 0.35, "ee": 0.5, "oh": 0.7}


class NotVRMError(ValueError):
    pass


def _mesh_label(gltf: dict, mi: int) -> str:
    return f"{gltf['meshes'][mi].get('name') or 'mesh'}#{mi}"


def audit(glb: GLB) -> dict:
    g = glb.json
    version = detect_version(g)
    if version is None:
        raise NotVRMError("this glTF has no VRM extension (neither VRM 0.x 'VRM' nor VRM 1.0 'VRMC_vrm')")
    morphs = all_morphs(g)
    names = [n for ns in morphs.values() for n in ns]
    statuses = {v: preset_status(g, v) for v in VOWELS}
    matches = match_vowels(names)
    from .synth import can_synthesize
    synth_ok, synth_msg = can_synthesize(g)
    return {
        "version": version,
        "meshes": len(g.get("meshes", [])),
        "morph_meshes": {_mesh_label(g, mi): ns for mi, ns in morphs.items()},
        "morph_count": len(names),
        "presets": {v: statuses[v].to_dict(g) for v in VOWELS},
        "all_ok": all(s.status == "ok" for s in statuses.values()),
        "candidates": {v: {"shapes": [{"name": n, "weight": w} for n, w in m.shapes],
                           "confidence": m.confidence, "source": m.source} for v, m in matches.items()},
        "has_mouth_morphs": any(m.shapes for m in matches.values()),
        "jaw_synthesis_possible": synth_ok,
        "jaw_synthesis_note": synth_msg,
    }


@dataclass
class FixResult:
    version: str
    before: dict[str, PresetStatus]
    after: dict[str, PresetStatus] = field(default_factory=dict)
    actions: dict[str, str] = field(default_factory=dict)     # keep | create | repair | unfixable
    matches: dict[str, VowelMatch] = field(default_factory=dict)
    grok_used: bool = False
    grok_note: str = ""
    synthesized: dict[int, int] = field(default_factory=dict)
    messages: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return any(a in ("create", "repair") for a in self.actions.values())

    @property
    def all_ok(self) -> bool:
        return all(s.status == "ok" for s in self.after.values())


def _resolve(gltf: dict, shapes: list[tuple[str, float]]) -> list[tuple[int, int, float]]:
    binds = []
    for mi, ns in all_morphs(gltf).items():
        for name, w in shapes:
            if name in ns and w > 0:
                binds.append((mi, ns.index(name), float(w)))
    return binds


def _write_v1(gltf: dict, vowel: str, binds: list[tuple[int, int, float]]) -> None:
    nodes_for = mesh_nodes(gltf)
    exprs = gltf["extensions"]["VRMC_vrm"].setdefault("expressions", {})
    preset = exprs.setdefault("preset", {})
    p = preset.get(vowel) or {}
    mtb = []
    for mi, idx, w in binds:
        for ni in nodes_for.get(mi, []):
            mtb.append({"node": ni, "index": idx, "weight": round(w, 4)})
    p["morphTargetBinds"] = mtb
    p.setdefault("isBinary", False)
    for k in ("overrideBlink", "overrideLookAt", "overrideMouth"):
        p.setdefault(k, "none")
    preset[vowel] = p


def _write_v0(gltf: dict, vowel: str, binds: list[tuple[int, int, float]]) -> None:
    vrm = gltf["extensions"]["VRM"]
    bsm = vrm.setdefault("blendShapeMaster", {})
    groups = bsm.setdefault("blendShapeGroups", [])
    grp = find_v0_group(gltf, vowel)
    if grp is None:
        grp = {"name": V0_NAME[vowel], "presetName": V0_PRESET[vowel], "binds": [],
               "materialValues": [], "isBinary": False}
        groups.append(grp)
    grp["binds"] = [{"mesh": mi, "index": idx, "weight": round(w * 100.0, 2)} for mi, idx, w in binds]
    grp.setdefault("materialValues", [])
    grp.setdefault("isBinary", False)


def fix(glb: GLB, *, force: bool = False, use_grok: str = "auto", synthesize: bool = False,
        log=lambda msg: None) -> FixResult:
    """Repair the five vowel presets in place on `glb`. use_grok: auto | always | never."""
    g = glb.json
    version = detect_version(g)
    if version is None:
        raise NotVRMError("this glTF has no VRM extension (neither VRM 0.x nor VRM 1.0)")
    res = FixResult(version, {v: preset_status(g, v) for v in VOWELS})
    todo = [v for v in VOWELS if force or res.before[v].status != "ok"]
    for v in VOWELS:
        res.actions[v] = "keep"
    if not todo:
        res.after = dict(res.before)
        res.messages.append("all five vowel presets already bind to real morphs; nothing to do")
        return res

    names = [n for ns in all_morphs(g).values() for n in ns]
    res.matches = match_vowels(names)

    weak = [v for v in todo if res.matches[v].confidence in ("low", "none")]
    want_grok = use_grok == "always" or (use_grok == "auto" and weak and names)
    if want_grok and names:
        if not grok_mod.grok_enabled():
            if use_grok == "always":
                res.messages.append("Grok requested but XAI_API_KEY is not set; skipped")
            elif weak:
                res.messages.append("some vowels could only be guessed from generic names; set XAI_API_KEY "
                                    "to let Grok suggest a better mapping")
        else:
            try:
                log("asking Grok to map morph names...")
                gm, note = grok_mod.ask_grok(names)
                res.grok_used, res.grok_note = True, note
                for v in todo:
                    if gm[v].shapes and (use_grok == "always" or res.matches[v].confidence in ("low", "none")):
                        res.matches[v] = gm[v]
            except grok_mod.GrokUnavailable as exc:
                res.messages.append(f"Grok mapping skipped: {exc}")

    no_mouth = not any(m.shapes for m in res.matches.values())
    if no_mouth:
        from .synth import can_synthesize, synthesize_jaw_morph
        ok, why = can_synthesize(g)
        if synthesize and ok:
            res.synthesized = synthesize_jaw_morph(glb)
            if res.synthesized:
                for v in VOWELS:
                    res.matches[v] = VowelMatch(v, [("VV_JawOpen", JAW_WEIGHTS[v])], "synthesized",
                                                "generated from jaw bone")
                res.messages.append("generated a VV_JawOpen morph from the jaw bone (experimental)")
            else:
                res.messages.append("jaw bone found but no vertices are weighted to it; nothing generated")
        elif ok:
            res.messages.append("no mouth morphs, but a jaw bone exists: re-run with --synthesize to "
                                "generate a jaw-open morph (experimental)")
        else:
            res.messages.append(why)

    for v in todo:
        binds = _resolve(g, res.matches[v].shapes) if res.matches.get(v) else []
        if not binds:
            res.actions[v] = "unfixable"
            continue
        res.actions[v] = "create" if res.before[v].status == "missing" else "repair"
        (_write_v1 if version == "1.0" else _write_v0)(g, v, binds)
    res.after = {v: preset_status(g, v) for v in VOWELS}
    return res


def describe_binds(gltf: dict, binds: list[tuple[int, int, float]]) -> str:
    from .model import morph_names
    if not binds:
        return "-"
    parts = []
    for mi, idx, w in binds[:4]:
        parts.append(f"{morph_names(gltf, mi)[idx]}@{_mesh_label(gltf, mi)} x{w:.2f}")
    if len(binds) > 4:
        parts.append(f"+{len(binds) - 4} more")
    return ", ".join(parts)


__all__ = ["audit", "fix", "FixResult", "NotVRMError", "describe_binds", "LABEL"]
