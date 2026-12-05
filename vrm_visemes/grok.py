"""Optional Grok (xAI API) fallback for morph names the heuristics can't map.

Only runs when the XAI_API_KEY environment variable is set. The key is read
from the environment at call time and is never written anywhere.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

from .heuristics import VowelMatch
from .model import VOWELS

DEFAULT_BASE_URL = "https://api.x.ai/v1"
DEFAULT_MODEL = "grok-4.7"

SYSTEM = (
    "You are an expert 3D character rigger. You map avatar blendshape (morph target) "
    "names to the five VRM vowel visemes used for lip sync. Reply with JSON only."
)

USER_TMPL = """These are the morph target names on a VRM avatar's meshes:

{names}

Map them to the VRM vowel presets:
  aa = "A" (as in "father"), ih = "I" (as in "see"), ou = "U" (as in "you"),
  ee = "E" (as in "bed"), oh = "O" (as in "go").

Rules:
- Use ONLY names from the list above, spelled exactly.
- Prefer one dedicated shape per vowel (weight 1.0) if it exists, in any language
  or naming convention (e.g. Japanese あいうえお, viseme names, numbered shapes with hints).
- Otherwise build each vowel from a blend of jaw/mouth shapes with weights 0..1.
- Never use eye, brow, blink, cheek or emotion-only shapes.
- If nothing plausible exists for a vowel, return an empty list for it.

Return exactly this JSON shape:
{{"aa":[{{"name":"...","weight":1.0}}],"ih":[],"ou":[],"ee":[],"oh":[],"notes":"short reason"}}"""


class GrokUnavailable(RuntimeError):
    pass


def grok_enabled() -> bool:
    return bool(os.environ.get("XAI_API_KEY"))


def _extract_json(text: str) -> dict:
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    else:
        s, e = text.find("{"), text.rfind("}")
        if s >= 0 and e > s:
            text = text[s:e + 1]
    return json.loads(text)


def ask_grok(names: list[str], timeout: float = 60.0) -> tuple[dict[str, VowelMatch], str]:
    """Ask Grok for a vowel mapping. Returns ({vowel: VowelMatch}, notes)."""
    key = os.environ.get("XAI_API_KEY")
    if not key:
        raise GrokUnavailable("XAI_API_KEY is not set")
    base = os.environ.get("XAI_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
    model = os.environ.get("XAI_MODEL", DEFAULT_MODEL)
    uniq = list(dict.fromkeys(names))[:600]
    body = {
        "model": model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": USER_TMPL.format(names="\n".join(f"- {n}" for n in uniq))},
        ],
    }
    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}",
                 "User-Agent": "vrm-visemes"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise GrokUnavailable(f"xAI API returned HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise GrokUnavailable(f"could not reach xAI API: {exc}") from exc
    try:
        content = payload["choices"][0]["message"]["content"]
        data = _extract_json(content)
    except (KeyError, IndexError, ValueError, TypeError) as exc:
        raise GrokUnavailable(f"unexpected Grok response: {exc}") from exc

    valid = set(uniq)
    out: dict[str, VowelMatch] = {}
    for v in VOWELS:
        shapes: dict[str, float] = {}
        for item in data.get(v) or []:
            if isinstance(item, str):
                item = {"name": item, "weight": 1.0}
            if not isinstance(item, dict):
                continue
            n = item.get("name")
            try:
                w = float(item.get("weight", 1.0))
            except (TypeError, ValueError):
                continue
            if n in valid and w > 0:      # drop hallucinated names
                shapes[n] = max(0.0, min(1.0, w))
        out[v] = VowelMatch(v, list(shapes.items()), "grok" if shapes else "none",
                            f"Grok ({model})" if shapes else "")
    return out, str(data.get("notes", ""))
