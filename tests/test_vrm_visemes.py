import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fixtures import ARKIT, MMD, VRCHAT, VROID, build_vrm

from vrm_visemes.cli import main
from vrm_visemes.core import audit, fix
from vrm_visemes.glb import NotGLBError, dump_glb, read_glb
from vrm_visemes.heuristics import match_vowels, normalize
from vrm_visemes.model import VOWELS, morph_names, preset_status


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("XAI_API_KEY", raising=False)


def load(data):
    return read_glb(data)


def v1_binds(glb, vowel):
    return glb.json["extensions"]["VRMC_vrm"]["expressions"]["preset"][vowel]["morphTargetBinds"]


def bound_names(glb, vowel):
    st = preset_status(glb.json, vowel)
    return sorted({morph_names(glb.json, m)[i] for m, i, _ in st.binds})


# ------------------------------------------------------------------ glb I/O
def test_roundtrip_is_byte_identical_for_bin():
    data = build_vrm("1.0", [{"name": "Face", "morphs": VROID}])
    glb = load(data)
    again = dump_glb(glb)
    assert again == data


def test_not_glb_raises():
    with pytest.raises(NotGLBError):
        read_glb(b"\x8c!Kq" + b"\x00" * 40)


# ------------------------------------------------------------------ heuristics
def test_normalize():
    assert normalize("Fcl_MTH_A") == "fclmtha"
    assert normalize("vrc.v_aa") == "vaa"
    assert normalize("blendShape1.jawOpen") == "jawopen"
    assert normalize("ARKit_mouthFunnel") == "mouthfunnel"


@pytest.mark.parametrize("names,expect", [
    (VROID, {"aa": "Fcl_MTH_A", "ih": "Fcl_MTH_I", "ou": "Fcl_MTH_U", "ee": "Fcl_MTH_E", "oh": "Fcl_MTH_O"}),
    (VRCHAT, {"aa": "vrc.v_aa", "ih": "vrc.v_ih", "ou": "vrc.v_ou", "ee": "vrc.v_e", "oh": "vrc.v_oh"}),
    (MMD, {"aa": "あ", "ih": "い", "ou": "う", "ee": "え", "oh": "お"}),
    (["A", "A2", "I", "U", "E", "O", "O2", "Smile"], {"aa": "A", "ih": "I", "ou": "U", "ee": "E", "oh": "O"}),
    (["viseme_sil", "viseme_aa", "viseme_I", "viseme_U", "viseme_E", "viseme_O"],
     {"aa": "viseme_aa", "ih": "viseme_I", "ou": "viseme_U", "ee": "viseme_E", "oh": "viseme_O"}),
])
def test_dedicated_shapes(names, expect):
    m = match_vowels(names)
    for v, n in expect.items():
        assert m[v].shapes == [(n, 1.0)] and m[v].confidence == "high"


def test_arkit_blends():
    m = match_vowels(ARKIT)
    for v in VOWELS:
        assert m[v].confidence == "medium"
        names = {n for n, _ in m[v].shapes}
        assert "jawOpen" in names and not any("eye" in n or "brow" in n for n in names)
    assert {"mouthPucker", "mouthFunnel"} <= {n for n, _ in m["ou"].shapes}
    assert {"mouthStretchLeft", "mouthStretchRight"} <= {n for n, _ in m["ee"].shapes}


def test_generic_low_confidence():
    m = match_vowels(["Blink", "MouthOpen", "Smile", "Joy"])
    assert m["aa"].shapes == [("MouthOpen", 1.0)] and m["aa"].confidence == "low"
    assert ("Smile", 0.4) in m["ih"].shapes


def test_no_false_positives():
    m = match_vowels(["Fcl_MTH_Angry", "Fcl_EYE_Close", "Blink", "Angry"])
    assert all(not x.shapes for x in m.values())


# ------------------------------------------------------------------ audit
def test_audit_statuses_v1():
    presets = {
        "aa": {"morphTargetBinds": [{"node": 3, "index": 3, "weight": 1.0}]},   # ok (Fcl_MTH_A)
        "ih": {"morphTargetBinds": []},                                           # empty
        "ou": {"morphTargetBinds": [{"node": 3, "index": 99, "weight": 1.0}]},  # broken
    }
    glb = load(build_vrm("1.0", [{"name": "Face", "morphs": VROID}], presets))
    rep = audit(glb)
    st = {v: rep["presets"][v]["status"] for v in VOWELS}
    assert st == {"aa": "ok", "ih": "empty", "ou": "broken", "ee": "missing", "oh": "missing"}
    assert not rep["all_ok"] and rep["has_mouth_morphs"]


def test_audit_v0_empty_groups():
    groups = [{"name": n.upper(), "presetName": n, "binds": [], "materialValues": []} for n in "aiueo"]
    glb = load(build_vrm("0.x", [{"name": "Face", "morphs": VRCHAT}], groups))
    rep = audit(glb)
    assert rep["version"] == "0.x"
    assert all(rep["presets"][v]["status"] == "empty" for v in VOWELS)


# ------------------------------------------------------------------ fix
def test_fix_vroid_v1_and_preserve_everything_else():
    data = build_vrm("1.0", [{"name": "Face", "morphs": VROID}])
    glb = load(data)
    orig = read_glb(data)
    res = fix(glb, use_grok="never")
    assert res.all_ok and all(res.actions[v] == "create" for v in VOWELS)
    for v, n in zip(VOWELS, ["Fcl_MTH_A", "Fcl_MTH_I", "Fcl_MTH_U", "Fcl_MTH_E", "Fcl_MTH_O"]):
        b = v1_binds(glb, v)
        assert b == [{"node": 3, "index": VROID.index(n), "weight": 1.0}]
        p = glb.json["extensions"]["VRMC_vrm"]["expressions"]["preset"][v]
        assert p["overrideMouth"] == "none" and p["isBinary"] is False
    out = read_glb(dump_glb(glb))
    assert out.bin == orig.bin                      # mesh/texture bytes untouched
    a, b = json.loads(json.dumps(out.json)), json.loads(json.dumps(orig.json))
    for v in VOWELS:
        a["extensions"]["VRMC_vrm"]["expressions"]["preset"].pop(v)
    assert a == b                                   # nothing but the 5 vowels changed


def test_fix_v0_writes_0_to_100_weights_and_mesh_index():
    groups = [{"name": n.upper(), "presetName": n, "binds": [], "materialValues": []} for n in "aiueo"]
    glb = load(build_vrm("0.x", [{"name": "Body", "morphs": []}, {"name": "Face", "morphs": VRCHAT}], groups))
    res = fix(glb, use_grok="never")
    assert res.all_ok and all(res.actions[v] == "repair" for v in VOWELS)
    groups = glb.json["extensions"]["VRM"]["blendShapeMaster"]["blendShapeGroups"]
    a = next(g for g in groups if g["presetName"] == "a")
    assert a["binds"] == [{"mesh": 1, "index": VRCHAT.index("vrc.v_aa"), "weight": 100.0}]
    assert any(g["presetName"] == "joy" for g in groups)   # other groups kept
    assert len([g for g in groups if g["presetName"] == "a"]) == 1


def test_fix_v0_creates_missing_groups():
    glb = load(build_vrm("0.x", [{"name": "Face", "morphs": MMD}], [], names_on="primitive"))
    res = fix(glb, use_grok="never")
    assert res.all_ok
    assert bound_names(glb, "oh") == ["お"]


def test_fix_arkit_blend_v1():
    glb = load(build_vrm("1.0", [{"name": "Head", "morphs": ARKIT}]))
    res = fix(glb, use_grok="never")
    assert res.all_ok
    ou = {ARKIT[b["index"]]: b["weight"] for b in v1_binds(glb, "ou")}
    assert ou["mouthPucker"] == 0.8 and ou["jawOpen"] == 0.15


def test_fix_binds_every_mesh_with_the_shape():
    names = ["A", "I", "U", "E", "O", "Blink"]
    glb = load(build_vrm("1.0", [{"name": "Body", "morphs": names}, {"name": "Teeth", "morphs": names[:5]},
                                 {"name": "Eyelashes", "morphs": ["Blink"]}]))
    fix(glb, use_grok="never")
    nodes = {b["node"] for b in v1_binds(glb, "aa")}
    assert nodes == {3, 4}       # Body + Teeth, not Eyelashes


def test_existing_ok_presets_untouched_unless_force():
    presets = {v: {"morphTargetBinds": [{"node": 3, "index": 0, "weight": 0.5}], "custom": 1} for v in VOWELS}
    glb = load(build_vrm("1.0", [{"name": "Face", "morphs": VROID}], presets))
    res = fix(glb, use_grok="never")
    assert not res.changed
    res = fix(glb, force=True, use_grok="never")
    assert res.changed and v1_binds(glb, "aa")[0]["index"] == VROID.index("Fcl_MTH_A")
    assert glb.json["extensions"]["VRMC_vrm"]["expressions"]["preset"]["aa"]["custom"] == 1


def test_no_mouth_morphs_no_jaw_is_reported_not_faked():
    glb = load(build_vrm("1.0", [{"name": "Mesh_0", "morphs": []}]))
    res = fix(glb, use_grok="never", synthesize=True)
    assert not res.changed and all(res.actions[v] == "unfixable" for v in VOWELS)
    assert any("jaw" in m for m in res.messages)


# ------------------------------------------------------------------ jaw synthesis
@pytest.mark.parametrize("version", ["1.0", "0.x"])
def test_jaw_synthesis(version):
    np = pytest.importorskip("numpy")
    from vrm_visemes.synth import read_accessor
    glb = load(build_vrm(version, [{"name": "Head", "morphs": []}], [] if version == "0.x" else None, jaw=True))
    res = fix(glb, use_grok="never")
    assert not res.changed and any("--synthesize" in m for m in res.messages)
    res = fix(glb, use_grok="never", synthesize=True)
    assert res.all_ok and res.synthesized == {0: 0}
    prim = glb.json["meshes"][0]["primitives"][0]
    d = read_accessor(glb, prim["targets"][0]["POSITION"])
    assert np.allclose(d[:2], 0)            # head-weighted verts stay still
    assert (d[2:, 1] < -0.005).all()       # jaw-weighted verts move down
    fwd = 1 if version == "1.0" else -1
    assert (d[2:, 2] * fwd < 0).all()      # ...and back (VRM1 faces +Z, VRM0 faces -Z)
    assert glb.json["meshes"][0]["extras"]["targetNames"] == ["VV_JawOpen"]
    re = read_glb(dump_glb(glb))
    assert all(preset_status(re.json, v).status == "ok" for v in VOWELS)


# ------------------------------------------------------------------ Grok
class _FakeXAI(BaseHTTPRequestHandler):
    reply: dict = {}
    seen: list = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _FakeXAI.seen.append((self.path, self.headers.get("Authorization"), body))
        out = json.dumps({"choices": [{"message": {"content": json.dumps(_FakeXAI.reply)}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


@pytest.fixture
def fake_xai(monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), _FakeXAI)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    monkeypatch.setenv("XAI_BASE_URL", f"http://127.0.0.1:{srv.server_port}/v1")
    _FakeXAI.seen = []
    yield _FakeXAI
    srv.shutdown()


CRYPTIC = ["shape_00_blink", "shape_01_ah", "shape_02_ee", "shape_03_oo", "shape_04_eh", "shape_05_oh"]


def test_grok_maps_cryptic_names(fake_xai):
    fake_xai.reply = {"aa": [{"name": "shape_01_ah", "weight": 1}], "ih": [{"name": "shape_02_ee", "weight": 1}],
                      "ou": [{"name": "shape_03_oo", "weight": 1}], "ee": [{"name": "shape_04_eh", "weight": 1}],
                      "oh": [{"name": "shape_05_oh", "weight": 1}, {"name": "made_up_shape", "weight": 1}],
                      "notes": "numbered shapes with phonetic hints"}
    glb = load(build_vrm("1.0", [{"name": "Face", "morphs": CRYPTIC}]))
    res = fix(glb)
    assert res.grok_used and res.all_ok
    assert bound_names(glb, "oh") == ["shape_05_oh"]         # hallucinated name dropped
    path, auth, body = fake_xai.seen[0]
    assert path == "/v1/chat/completions" and auth == "Bearer test-key"
    assert body["model"].startswith("grok") and "shape_03_oo" in body["messages"][1]["content"]


def test_grok_not_called_when_heuristics_are_confident(fake_xai):
    glb = load(build_vrm("1.0", [{"name": "Face", "morphs": VROID}]))
    res = fix(glb)
    assert res.all_ok and not res.grok_used and fake_xai.seen == []


def test_grok_skipped_gracefully_without_key():
    glb = load(build_vrm("1.0", [{"name": "Face", "morphs": CRYPTIC}]))
    res = fix(glb)
    assert not res.grok_used and not res.changed


def test_grok_unreachable_is_not_fatal(monkeypatch):
    monkeypatch.setenv("XAI_API_KEY", "k")
    monkeypatch.setenv("XAI_BASE_URL", "http://127.0.0.1:9/v1")
    glb = load(build_vrm("1.0", [{"name": "Face", "morphs": ["MouthOpen"]}]))
    res = fix(glb)
    assert res.all_ok and any("Grok mapping skipped" in m for m in res.messages)


# ------------------------------------------------------------------ CLI
def test_cli_audit_and_fix(tmp_path, capsys):
    src = tmp_path / "m.vrm"
    src.write_bytes(build_vrm("1.0", [{"name": "Face", "morphs": VROID}]))
    assert main(["audit", str(src)]) == 1
    assert main(["fix", str(src), "--dry-run"]) == 0
    assert not (tmp_path / "m.visemes.vrm").exists()
    assert main(["fix", str(src)]) == 0
    out = tmp_path / "m.visemes.vrm"
    assert out.exists() and main(["audit", str(out)]) == 0
    assert main(["fix", str(src), "-o", str(src)]) == 2       # never overwrite input
    assert main(["audit", str(src), "--json"]) == 1
    assert '"version": "1.0"' in capsys.readouterr().out


def test_cli_bad_file(tmp_path):
    p = tmp_path / "x.vrm"
    p.write_bytes(b"nope" * 10)
    assert main(["audit", str(p)]) == 2
