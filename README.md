# vrm-visemes

**Make your VRM avatar's mouth move.** `vrm-visemes` audits and repairs the five vowel
mouth expressions (**A, I, U, E, O**) that VRM apps use for lip sync, so they map
automatically in VSeeFace, VTube Studio-style tools, VRM viewers, and companion devices
like CODE27, with no manual setup.

Works with **VRM 0.x and VRM 1.0**. Pure Python, no dependencies for audit and fix.
Optional **Grok** (xAI API) fallback for morph names no heuristic can read.

## The problem

Lip sync in VRM apps doesn't look at your shape keys directly. It drives five
*preset expressions*:

| Vowel | VRM 0.x preset | VRM 1.0 preset |
|-------|----------------|----------------|
| A     | `a`            | `aa`           |
| I     | `i`            | `ih`           |
| U     | `u`            | `ou`           |
| E     | `e`            | `ee`           |
| O     | `o`            | `oh`           |

Plenty of avatars ship with those presets **missing, empty, or pointing at the wrong
morph**, even though the mesh has perfectly good mouth shapes. Common with models
made or edited in Blender, converted from VRChat/MMD/ARKit rigs, or generated with
Meshy / Tripo. The result: the avatar talks and the mouth stays shut.

### Before / after

```
$ vrm-visemes audit avatar.vrm
avatar.vrm: VRM 1.0, 25 meshes, 11 with morph targets (126 morphs)

  Vowel  Preset        Status   Binds
  A      aa            MISSING  -
  I      ih            MISSING  -
  U      ou            EMPTY    -  (preset exists but binds nothing)
  E      ee            MISSING  -
  O      oh            BROKEN   -  (binds point at morphs that do not exist)

  Mouth shapes found in the model:
    A: A x1.00   [high: dedicated vowel shape]
    I: I x1.00   [high: dedicated vowel shape]
    ...

$ vrm-visemes fix avatar.vrm
  Vowel  Before    After     Action     Binds
  A      missing   ok        create     A@Body#3 x1.00, A@Teeth#23 x1.00, A@Tongue#24 x1.00 ...
  I      missing   ok        create     I@Body#3 x1.00, ...
  U      empty     ok        repair     U@Body#3 x1.00, ...
  E      missing   ok        create     E@Body#3 x1.00, ...
  O      broken    ok        repair     O@Body#3 x1.00, ...

  Wrote avatar.visemes.vrm
```

The new file is identical to the original except for those five presets: every byte of
mesh, texture, skeleton and spring-bone data is copied through unchanged, and all
other expressions (blink, joy, custom ones) are left alone.

## Install

```bash
pip install git+https://github.com/zmmwwdkrvz-sketch/vrm-visemes
# with the experimental jaw-bone generator:
pip install "vrm-visemes[synth] @ git+https://github.com/zmmwwdkrvz-sketch/vrm-visemes"
```

Or from a clone: `pip install -e .` (Python 3.10+).

## Usage

```bash
vrm-visemes audit model.vrm              # read-only report (exit 0 = all five OK, 1 = needs fixing)
vrm-visemes audit model.vrm --list-morphs
vrm-visemes audit model.vrm --json       # for scripts / CI

vrm-visemes fix model.vrm                # writes model.visemes.vrm
vrm-visemes fix model.vrm -o fixed.vrm
vrm-visemes fix model.vrm --dry-run      # show the plan, write nothing
vrm-visemes fix model.vrm --force        # rebuild presets even if they already work
vrm-visemes fix model.vrm --synthesize   # experimental, see below
```

`fix` never overwrites the input file, and it re-reads the file it wrote to confirm
every preset binds to a morph that exists.

Python API:

```python
from vrm_visemes.glb import read_glb, write_glb
from vrm_visemes.core import audit, fix

glb = read_glb("model.vrm")
print(audit(glb)["presets"])
result = fix(glb, use_grok="auto")   # "auto" | "always" | "never"
if result.changed:
    write_glb(glb, "model.visemes.vrm")
```

## How it maps mouth shapes

Morph names are normalized (case, `_`, `-`, spaces, `prefix.` stripped) and matched
in order of confidence. Every mesh that carries the matched shape gets a bind, so
face, teeth and tongue meshes move together.

| Confidence | Naming convention | Example names | Result |
|---|---|---|---|
| high | VRoid | `Fcl_MTH_A` … `Fcl_MTH_O` | one morph per vowel |
| high | VRChat | `vrc.v_aa`, `vrc.v_ih`, `vrc.v_ou`, `vrc.v_e`, `vrc.v_oh` | one morph per vowel |
| high | Oculus/Meta visemes | `viseme_aa`, `viseme_I`, `viseme_U`, `viseme_E`, `viseme_O` | one morph per vowel |
| high | MMD | `あ い う え お` (also katakana) | one morph per vowel |
| high | plain | `A I U E O`, `aa ih ou ee oh`, `mouth_a` … | one morph per vowel |
| medium | ARKit (52 shapes) | `jawOpen`, `mouthFunnel`, `mouthPucker`, `mouthStretchLeft/Right`, `mouthSmileLeft/Right`, … | each vowel is a weighted blend |
| low | generic | `MouthOpen`, `Smile`, `Pucker`, … | rough blends |

ARKit blends used:

| Vowel | Blend |
|---|---|
| A | jawOpen 0.6 + mouthLowerDown L/R 0.3 + mouthUpperUp L/R 0.15 |
| I | jawOpen 0.15 + mouthSmile L/R 0.5 + mouthStretch L/R 0.3 |
| U | jawOpen 0.15 + mouthPucker 0.8 + mouthFunnel 0.35 |
| E | jawOpen 0.3 + mouthStretch L/R 0.6 + mouthSmile L/R 0.25 |
| O | jawOpen 0.45 + mouthFunnel 0.7 + mouthPucker 0.2 |

VRM 1.0 binds use node indices and weights 0–1; VRM 0.x binds use mesh indices and
weights 0–100. The tool writes whichever format the input uses.

## Grok mapping (optional)

When the heuristics can only guess (generic names, numbered shapes, another language),
`fix` can ask **Grok** through the xAI API to read the morph names and return the vowel
mapping as JSON. Only the list of morph *names* is sent, never the model.

```bash
export XAI_API_KEY=...            # from https://console.x.ai
vrm-visemes fix model.vrm         # Grok is consulted only for low-confidence vowels
vrm-visemes fix model.vrm --grok  # always ask Grok and prefer its answer
vrm-visemes fix model.vrm --no-grok
```

- Without `XAI_API_KEY`, Grok is skipped and the tool tells you it could help.
- Names Grok returns that aren't in the model are dropped, and weights are clamped to 0–1.
- Network or API errors never fail the run; you get the heuristic result and a note.
- `XAI_MODEL` overrides the model (default `grok-4.7`), `XAI_BASE_URL` the endpoint
  (default `https://api.x.ai/v1`, OpenAI-compatible chat completions).

## Models with no mouth morphs

If a model has **no mouth shapes at all** (typical for raw Meshy/Tripo output: one fused
mesh, no shape keys), name mapping can't help.

- **With a humanoid `jaw` bone:** `--synthesize` bakes the jaw rotation (18°) into a new
  `VV_JawOpen` morph target on every mesh weighted to the jaw, and binds the vowels to
  it at different strengths (A 1.0, O 0.7, E 0.5, U 0.35, I 0.3). The new data is
  appended to the end of the binary buffer; existing data isn't moved. It's a jaw flap,
  not real lip shapes, but it's enough for talking animation. Experimental.
- **Without a jaw bone:** the tool **refuses** and says so in the audit. Guessing the lip
  region of a fused mesh produces broken faces, so it doesn't ship junk. Add mouth shape
  keys in Blender (or re-export from VRoid) and run `fix` again.

## Supported / not supported

- ✅ `.vrm` (glTF-binary) VRM 0.x and VRM 1.0
- ✅ morph names in `mesh.extras.targetNames` or `primitive.extras.targetNames`
- ✅ presets driven by material/texture binds (2D mouths) count as OK and are left alone
- ❌ encrypted or obfuscated VRMs (anything without a `glTF` header) are reported, not touched
- ❌ `.gltf` JSON + external buffers, `.vrma` animations
- ❌ jaw synthesis does not support sparse accessors or multiple buffers
- ⚠️ JSON is re-serialized (compact UTF-8), so the JSON chunk's formatting changes even
  though its content doesn't. The binary chunk is byte-identical.

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[test]"
pytest -q
```

Tests build tiny synthetic VRMs in code (`tests/fixtures.py`), covering VRoid, VRChat,
MMD, ARKit, plain and cryptic naming, VRM 0.x and 1.0, broken/empty presets, jaw
synthesis, and the Grok path against a local fake xAI server. No real character models
are included or needed.

## License

MIT
