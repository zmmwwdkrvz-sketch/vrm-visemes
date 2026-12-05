"""Command line interface: `vrm-visemes audit|fix`."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .core import NotVRMError, audit, describe_binds, fix
from .glb import NotGLBError, read_glb, write_glb
from .model import LABEL, VOWELS, preset_status

STATUS_ICON = {"ok": "OK     ", "missing": "MISSING", "empty": "EMPTY  ", "broken": "BROKEN "}


def _print_audit(path: Path, rep: dict, glb, list_morphs: bool) -> None:
    g = glb.json
    print(f"{path.name}: VRM {rep['version']}, {rep['meshes']} meshes, "
          f"{len(rep['morph_meshes'])} with morph targets ({rep['morph_count']} morphs)")
    print()
    print("  Vowel  Preset        Status   Binds")
    for v in VOWELS:
        p = rep["presets"][v]
        st = preset_status(g, v)
        preset = v if rep["version"] == "1.0" else p["vowel"].lower()
        extra = f"  ({p['note']})" if p["note"] else ""
        print(f"  {LABEL[v]:<6} {preset:<13} {STATUS_ICON[p['status']]}  {describe_binds(g, st.binds)}{extra}")
    print()
    if rep["all_ok"]:
        print("  All five vowels are set up. Lip sync should work in VRM apps.")
    else:
        print("  Mouth shapes found in the model:")
        if not rep["has_mouth_morphs"]:
            print(f"    none. {rep['jaw_synthesis_note']}")
        for v in VOWELS:
            c = rep["candidates"][v]
            if c["shapes"]:
                shapes = " + ".join(f"{s['name']} x{s['weight']:.2f}" for s in c["shapes"])
                print(f"    {LABEL[v]}: {shapes}   [{c['confidence']}: {c['source']}]")
        if rep["has_mouth_morphs"]:
            print("\n  Run `vrm-visemes fix` to write these into the VRM.")
    if list_morphs:
        print("\n  Morph targets:")
        for mesh, names in rep["morph_meshes"].items():
            print(f"    {mesh}: {', '.join(names)}")


def cmd_audit(args) -> int:
    path = Path(args.model)
    glb = read_glb(path)
    rep = audit(glb)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        _print_audit(path, rep, glb, args.list_morphs)
    return 0 if rep["all_ok"] else 1


def cmd_fix(args) -> int:
    src = Path(args.model)
    out = Path(args.output) if args.output else src.with_name(src.stem + ".visemes.vrm")
    if not args.dry_run and out.resolve() == src.resolve():
        print("error: refusing to overwrite the input file; choose a different --output", file=sys.stderr)
        return 2
    glb = read_glb(src)
    use_grok = "never" if args.no_grok else ("always" if args.grok else "auto")
    log = (lambda m: None) if args.json else (lambda m: print(f"  ... {m}"))
    res = fix(glb, force=args.force, use_grok=use_grok, synthesize=args.synthesize, log=log)
    g = glb.json

    if args.json:
        print(json.dumps({
            "version": res.version,
            "before": {v: res.before[v].status for v in VOWELS},
            "after": {v: res.after[v].to_dict(g) for v in VOWELS},
            "actions": res.actions, "grok_used": res.grok_used, "grok_note": res.grok_note,
            "synthesized": {str(k): v for k, v in res.synthesized.items()},
            "messages": res.messages, "output": None if args.dry_run or not res.changed else str(out),
        }, ensure_ascii=False, indent=2))
    else:
        print(f"{src.name}: VRM {res.version}")
        print("\n  Vowel  Before    After     Action     Binds")
        for v in VOWELS:
            b, a = res.before[v].status, res.after[v].status
            print(f"  {LABEL[v]:<6} {b:<9} {a:<9} {res.actions[v]:<10} {describe_binds(g, res.after[v].binds)}")
        if res.grok_used:
            print(f"\n  Grok helped with the mapping. {res.grok_note}".rstrip())
        for m in res.messages:
            print(f"\n  note: {m}")
    if not res.changed:
        if not args.json:
            print("\n  No changes made; no file written.")
        return 0 if res.all_ok else 1
    if args.dry_run:
        if not args.json:
            print(f"\n  Dry run: would write {out}")
        return 0 if res.all_ok else 1
    write_glb(glb, out)
    # Validate what we wrote.
    check = read_glb(out)
    bad = [LABEL[v] for v in VOWELS if res.after[v].status == "ok" and preset_status(check.json, v).status != "ok"]
    if bad:
        print(f"error: written file failed validation for {', '.join(bad)}", file=sys.stderr)
        return 2
    if not args.json:
        print(f"\n  Wrote {out}")
    return 0 if res.all_ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vrm-visemes",
                                description="Audit and repair the A/I/U/E/O mouth expressions of VRM avatars.")
    p.add_argument("--version", action="version", version=f"vrm-visemes {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("audit", help="report which vowel presets exist and work (read-only)")
    a.add_argument("model")
    a.add_argument("--json", action="store_true", help="machine-readable output")
    a.add_argument("--list-morphs", action="store_true", help="also list every morph target name")
    a.set_defaults(func=cmd_audit)

    f = sub.add_parser("fix", help="create or repair the vowel presets and write a new .vrm")
    f.add_argument("model")
    f.add_argument("-o", "--output", help="output path (default: <name>.visemes.vrm)")
    f.add_argument("--dry-run", action="store_true", help="show what would change, write nothing")
    f.add_argument("--force", action="store_true", help="rebuild presets even if they already work")
    f.add_argument("--grok", action="store_true", help="always ask Grok and prefer its mapping (needs XAI_API_KEY)")
    f.add_argument("--no-grok", action="store_true", help="never call the xAI API")
    f.add_argument("--synthesize", action="store_true",
                   help="experimental: if there are no mouth morphs, generate one from the jaw bone")
    f.add_argument("--json", action="store_true", help="machine-readable output")
    f.set_defaults(func=cmd_fix)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (NotGLBError, NotVRMError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
