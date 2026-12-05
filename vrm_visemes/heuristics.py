"""Name heuristics that map morph-target names to the five vowel visemes."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from .model import VOWELS

# Dedicated per-vowel shapes, compared against normalize(name).
EXACT: dict[str, set[str]] = {
    "aa": {"a", "aa", "fclmtha", "mtha", "vaa", "visemeaa", "visemea", "moutha", "vowela", "あ", "ア"},
    "ih": {"i", "ih", "fclmthi", "mthi", "vih", "visemeih", "visemei", "mouthi", "voweli", "い", "イ"},
    "ou": {"u", "ou", "fclmthu", "mthu", "vou", "visemeou", "visemeu", "mouthu", "vowelu", "う", "ウ"},
    "ee": {"e", "ee", "fclmthe", "mthe", "ve", "vee", "visemee", "visemeee", "mouthe", "vowele", "え", "エ"},
    "oh": {"o", "oh", "fclmtho", "mtho", "voh", "visemeoh", "visemeo", "moutho", "vowelo", "お", "オ"},
}

# ARKit (52 blendshapes) recipes. Paired bases match Left/Right/L/R variants.
ARKIT_SINGLE = {"jawopen", "mouthfunnel", "mouthpucker", "mouthclose"}
ARKIT_PAIRED = {"mouthstretch", "mouthsmile", "mouthlowerdown", "mouthupperup"}
ARKIT_RECIPES: dict[str, list[tuple[str, float]]] = {
    "aa": [("jawopen", 0.6), ("mouthlowerdown", 0.3), ("mouthupperup", 0.15)],
    "ih": [("jawopen", 0.15), ("mouthsmile", 0.5), ("mouthstretch", 0.3)],
    "ou": [("jawopen", 0.15), ("mouthpucker", 0.8), ("mouthfunnel", 0.35)],
    "ee": [("jawopen", 0.3), ("mouthstretch", 0.6), ("mouthsmile", 0.25)],
    "oh": [("jawopen", 0.45), ("mouthfunnel", 0.7), ("mouthpucker", 0.2)],
}

# Generic fallbacks (low confidence).
GENERIC_OPEN = re.compile(r"^(mouthopen|openmouth|mouthwide|jawopen|jawdown|mouthlarge|open|mouthaopen|mthopen|mouthopen\d+)$")
GENERIC_WIDE = re.compile(r"^(mouthsmile|smile|mouthwide|mouthstretch|grin|mthsmile|mthfun|mthjoy)")
GENERIC_ROUND = re.compile(r"^(mouthpucker|pucker|mouthround|kiss|mouthsmall|mouthnarrow|mouthfunnel|mthsmall)")
GENERIC_RECIPES = {
    "aa": [("open", 1.0)],
    "ih": [("open", 0.25), ("wide", 0.4)],
    "ou": [("open", 0.2), ("round", 0.6)],
    "ee": [("open", 0.45), ("wide", 0.3)],
    "oh": [("open", 0.65), ("round", 0.3)],
}

_PREFIXES = ("blendshape", "shapekey", "arkit", "bs")


def normalize(name: str) -> str:
    n = unicodedata.normalize("NFKC", str(name)).strip()
    if "." in n:
        tail = n.rsplit(".", 1)[1]
        if tail:
            n = tail
    n = re.sub(r"[\s_\-\.:]+", "", n).lower()
    for p in _PREFIXES:
        if n.startswith(p) and len(n) > len(p) + 2 and not n[len(p)].isdigit():
            n = n[len(p):]
            break
        m = re.match(rf"^{p}\d+(.+)$", n)
        if m:
            n = m.group(1)
            break
    return n


def _arkit_key(norm: str) -> tuple[str, str] | None:
    if norm in ARKIT_SINGLE:
        return norm, ""
    for base in ARKIT_PAIRED:
        if norm.startswith(base):
            side = norm[len(base):]
            if side in ("left", "right", "l", "r", ""):
                return base, side
    return None


@dataclass
class VowelMatch:
    vowel: str
    shapes: list[tuple[str, float]] = field(default_factory=list)   # (morph name, weight)
    confidence: str = "none"      # high | medium | low | grok | none
    source: str = ""


def match_vowels(names: list[str]) -> dict[str, VowelMatch]:
    """Map a list of morph names to vowel recipes using name heuristics."""
    uniq = list(dict.fromkeys(names))
    norm = {n: normalize(n) for n in uniq}
    out: dict[str, VowelMatch] = {}

    arkit: dict[str, list[str]] = {}
    for n, nn in norm.items():
        k = _arkit_key(nn)
        if k:
            arkit.setdefault(k[0], []).append(n)

    gen = {"open": [], "wide": [], "round": []}
    for n, nn in norm.items():
        if GENERIC_OPEN.match(nn):
            gen["open"].append(n)
        if GENERIC_WIDE.match(nn):
            gen["wide"].append(n)
        if GENERIC_ROUND.match(nn):
            gen["round"].append(n)

    for v in VOWELS:
        exact = [n for n, nn in norm.items() if nn in EXACT[v]]
        if exact:
            # Prefer the most specific spelling (e.g. Fcl_MTH_A over a stray "A").
            exact.sort(key=lambda n: -len(norm[n]))
            out[v] = VowelMatch(v, [(exact[0], 1.0)], "high", "dedicated vowel shape")
            continue
        if "jawopen" in arkit:
            shapes = []
            for base, w in ARKIT_RECIPES[v]:
                for n in arkit.get(base, []):
                    shapes.append((n, w))
            out[v] = VowelMatch(v, shapes, "medium", "ARKit blend")
            continue
        if gen["open"]:
            shapes = []
            for kind, w in GENERIC_RECIPES[v]:
                pool = gen[kind]
                if kind == "round" and not pool:
                    shapes.append((gen["open"][0], 0.35 if v == "ou" else 0.0))
                    continue
                if pool:
                    shapes.append((pool[0], w))
            shapes = [(n, w) for n, w in shapes if w > 0]
            # merge duplicates
            merged: dict[str, float] = {}
            for n, w in shapes:
                merged[n] = min(1.0, merged.get(n, 0.0) + w)
            out[v] = VowelMatch(v, list(merged.items()), "low", "generic mouth shapes")
            continue
        out[v] = VowelMatch(v)
    return out
