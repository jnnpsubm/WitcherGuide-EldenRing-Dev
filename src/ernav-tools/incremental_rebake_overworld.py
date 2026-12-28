"""Incremental single-tile overworld (m61 / m60) ERNav solid-wall rebaker & link builder.

Strictly reads prototypes/ERNav tools & export caches as READ-ONLY inputs, and writes ONLY
under games/elden-ring/ernav/work/ow-rebake-<world>/ (never touches prototypes/ERNav/).
Uses the fixed _is_player_breakable rule so static/partial-static/high-defense solid walls
(e.g. Cathedral of Manus Metyr AEG110_220/227, Shadow Keep AEG427_118/122, Sinner's Shield
AEG004_581..584) are preserved as solid obstacles instead of being skipped as breakable.

Usage:
  python incremental_rebake_overworld.py m61 t51_45 t49_48 t47_42 t44_43 t45_42 --threads 16 --relink
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
from collections import Counter
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

SCRIPT_PATH = pathlib.Path(__file__).resolve()
ERNAV_DIR = SCRIPT_PATH.parents[1]              # games/elden-ring/ernav
GAME_ROOT = ERNAV_DIR.parent                    # games/elden-ring
WS_ROOT = GAME_ROOT.parents[1]                  # WitcherGuide
PROTO_ROOT = WS_ROOT / "prototypes" / "ERNav"
PROTO_TOOLS = PROTO_ROOT / "tools"
NAVGRID_EXE = ERNAV_DIR / "tools" / "bin" / "navgrid" / "navgrid.exe"


def _sha256(p: pathlib.Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_player_breakable_overworld(aeg: dict | None, model_name: str = "") -> bool:
    """Overworld breakable predicate:
    - True for genuine player-breakable props (isBreakByPlayerCollide / isBreakOnPickUp / dynamic low-def hp>0).
    - True for low-defense damage-bushes/shrubs (isBushesForDamage==1 and defense<50) so bushes stay passable.
    - False (SOLID!) for static/partial-static architectural walls (behaviorType in (1,2), collisionType==0,
      e.g. AEG110_220/227 Cathedral walls, AEG427_118/122 Shadow Keep walls, AEG004_581..584 masonry,
      AEG050_626/627), high-defense boss-destructible mature trees (e.g. AEG801_250/253/016 with
      behaviorType==2 and defense>=50, R203 ticket 20261205-152030-7ca463f7), and solid parapets.
    """
    # R225 (Ticket ext-20261209-190205-eb81911e): User 2026-11-07 ruling waives all 24 single-press
    # ruins-cellar sliding stone doors (AEG004_970, ObjAct 1110064) as pass-through so rebakes never seal them.
    if str(model_name or "").upper().startswith("AEG004_970"):
        return True
    if not aeg:
        return False
    if aeg.get("isBreakByPlayerCollide") or aeg.get("isBreakOnPickUp"):
        return True
    hp = aeg.get("hp", 0) or 0
    if hp <= 0:
        return False
    beh = aeg.get("behaviorType")
    col = aeg.get("collisionType")
    defense = aeg.get("defense", 0) or 0
    is_bush = bool(aeg.get("isBushesForDamage", 0))
    if beh == 0 and col in (0, 13, 15) and defense < 50:
        return True
    if is_bush and defense < 50:
        return True
    return False


def clone_baseline(source: pathlib.Path, target: pathlib.Path) -> None:
    manifest = source / "manifest.json"
    target.mkdir(parents=True, exist_ok=True)
    for name in ("capability.json", "confirmations.json"):
        if (source / name).is_file() and not (target / name).exists():
            shutil.copy2(source / name, target / name)
    doc = json.loads(manifest.read_bytes())
    for bid in doc["blocks"]:
        src = source / "blocks" / bid
        dst = target / "blocks" / bid
        dst.mkdir(parents=True, exist_ok=True)
        for f in src.iterdir():
            if f.is_file() and not (dst / f.name).exists():
                os.link(f, dst / f.name)
    if not (target / "manifest.json").exists():
        shutil.copy2(manifest, target / "manifest.json")


def verify_block(folder: pathlib.Path, bid: str) -> dict:
    from ernav.blocks import Block

    b = Block(bid, root=folder)
    meta = json.loads((folder / "blocks" / bid / "meta.json").read_bytes())
    if (
        b.B["block"] != bid
        or meta["polys"] != b.n
        or b.B.get("polyFields", [])[-1:] != ["clr"]
        or any(len(p) < 13 for p in b.B["polys"])
        or np.any((b.clr < 0) | (b.clr > 3))
    ):
        raise ValueError(f"Invalid block mesh {bid}")
    if len(b.first) != b.bw * b.bh + 1 or b.first[0] != 0 or b.first[-1] != len(b.cells) or np.any(b.first[1:] < b.first[:-1]):
        raise ValueError(f"Invalid cell offsets {bid}")
    if len(b.cells) and (b.cells["poly"].min() < -1 or b.cells["poly"].max() >= b.n):
        raise ValueError(f"Invalid polygon indices {bid}")
    return meta


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("world", choices=("m61", "m60"))
    ap.add_argument("tiles", nargs="+", help="Tile IDs e.g. t51_45 t49_48")
    ap.add_argument("--threads", type=int, default=16)
    ap.add_argument("--relink", action="store_true")
    args = ap.parse_args()

    stage_root = ERNAV_DIR / "work" / f"ow-rebake-{args.world}"
    stage_root.mkdir(parents=True, exist_ok=True)
    os.environ["ERNAV_DATA_ROOT"] = str(ERNAV_DIR / "work" / "baker-root")

    sys.path.insert(0, str(PROTO_TOOLS))
    import types as _types
    if "Crypto" not in sys.modules:
        _cm = _types.ModuleType("Crypto")
        _cpk = _types.ModuleType("Crypto.PublicKey"); _cpk.RSA = None
        _cc = _types.ModuleType("Crypto.Cipher"); _cc.AES = None
        sys.modules["Crypto"] = _cm
        sys.modules["Crypto.PublicKey"] = _cpk
        sys.modules["Crypto.Cipher"] = _cc
    from ernav import gamefs as g, geom, blocks
    import build_navgrid as bng
    import navblocks as nbk
    import navlinks

    # Read-only export source
    if args.world == "m61":
        ro_export = PROTO_ROOT / "data" / "codex-72h" / "dlcroot" / "data" / "export"
        live_nb = ERNAV_DIR / "data" / "navblocks-m61"
        staged_nb = stage_root / "navblocks-m61"
    else:
        ro_export = PROTO_ROOT / "data" / "export"
        live_nb = ERNAV_DIR / "data" / "navblocks"
        staged_nb = stage_root / "navblocks"

    # Point gamefs.EXPORT to read-only export (we NEVER write to g.EXPORT)
    g.EXPORT = ro_export
    bng.NAVGRID = NAVGRID_EXE
    geom._maps = json.loads((ro_export / "maps.json").read_text(encoding="utf-8"))

    # Load full enriched models.json (with defense field from our overlay!)
    overlay_models_p = ERNAV_DIR / "work" / "export_overlay" / "coverage" / "models.json"
    ro_models_p = ro_export / "coverage" / "models.json"
    models = {}
    if ro_models_p.is_file():
        models.update(json.loads(ro_models_p.read_text(encoding="utf-8")))
    if overlay_models_p.is_file():
        models.update(json.loads(overlay_models_p.read_text(encoding="utf-8")))
    print(f"[init] world={args.world} models={len(models)} ro_export={ro_export}", flush=True)

    # Monkey-patch bng.is_breakable (or bng.collect_sources's model loader & breakable check)
    # Inspect bng to see exact hook!
    orig_collect = bng.collect_sources

    # Patch build_navgrid module-level breakable helper if present, else wrap models dict
    # Check how build_navgrid decides breakables:
    # We pre-mark models with a cleaned copy in a staged coverage/models.json or patch bng directly!
    patched_models = {}
    kept_solid = 0
    for mn, info in models.items():
        if not isinstance(info, dict):
            patched_models[mn] = info
            continue
        ci = dict(info)
        aeg = ci.get("aeg")
        if isinstance(aeg, dict):
            caeg = dict(aeg)
            if (caeg.get("hp", 0) or 0) > 0 and not _is_player_breakable_overworld(caeg, mn):
                # Force build_navgrid (which checks hp > 0) to treat this solid wall as non-breakable!
                caeg["hp"] = 0
                caeg["isBreakByPlayerCollide"] = 0
                caeg["isBreakOnPickUp"] = 0
                kept_solid += 1
            ci["aeg"] = caeg
        patched_models[mn] = ci
    print(f"[init] Preserved {kept_solid} solid wall models (hp>0 non-breakable) as SOLID", flush=True)

    # Redirect bng's coverage/models.json read to our patched in-memory dict!
    orig_open = open

    def _collect_with_fixed_models(bbox, stats):
        # build_navgrid reads g.EXPORT / 'coverage' / 'models.json' via json.load(open(...))
        # Write patched_models to stage_root/patched-models.json and temporarily shadow open for that path
        pm_path = stage_root / "patched-models.json"
        if not pm_path.is_file():
            pm_path.write_text(json.dumps(patched_models, separators=(",", ":")), encoding="utf-8")
        target_str = str((ro_export / "coverage" / "models.json").resolve()).lower()
        orig_json_load = bng.json.load
        orig_bng_open = getattr(bng, "open", None)

        def _patched_open(file, *a, **kw):
            try:
                if str(pathlib.Path(file).resolve()).lower() == target_str:
                    return orig_open(pm_path, *a, **kw)
            except Exception:
                pass
            return orig_open(file, *a, **kw)

        with patch("builtins.open", side_effect=_patched_open):
            return orig_collect(bbox, stats)

    bng.collect_sources = _collect_with_fixed_models

    # Clone baseline navblocks into staged_nb via hardlinks (zero copy overhead!)
    clone_baseline(live_nb, staged_nb)
    nbk.NB = blocks.NB = staged_nb

    # Override navgrid threads & ensure schema ernav-block-3
    nbk.GEN_VERSION = "ernav-block-3"

    def _run_grid(argv, **kw):
        kw["env"] = dict(kw.get("env") or os.environ, NAVGRID_THREADS=str(args.threads))
        return subprocess.run(argv, **kw)

    nbk.subprocess = SimpleNamespace(run=_run_grid)

    transitions = json.loads((ro_export / "transitions.json").read_text(encoding="utf-8"))
    manifest_p = staged_nb / "manifest.json"
    manifest = json.loads(manifest_p.read_bytes())

    for bid in args.tiles:
        # Remove hardlinked old files in staged_nb/blocks/bid so we never mutate live_nb via hardlink!
        bdir = staged_nb / "blocks" / bid
        if bdir.exists():
            shutil.rmtree(bdir)
        bdir.mkdir(parents=True, exist_ok=True)
        print(f"[bake] {args.world}/{bid} starting (threads={args.threads})...", flush=True)
        t0 = time.time()
        res = nbk.build_one(bid, transitions)
        if not res.get("ok"):
            print(f"[bake] FAILED {bid}: {res}", flush=True)
            return 1
        # Patch meta.json schema key to match ernav-block-3 convention
        mp = bdir / "meta.json"
        meta = json.loads(mp.read_text(encoding="utf-8"))
        meta["schema"] = "ernav-block-3"
        mp.write_text(json.dumps(meta, indent=1), encoding="utf-8")
        meta = verify_block(staged_nb, bid)
        src = meta.get("sources") or {}
        old_meta = json.loads((live_nb / "blocks" / bid / "meta.json").read_text(encoding="utf-8"))
        old_src = old_meta.get("sources") or {}
        print(
            f"[bake] {bid} DONE in {time.time()-t0:.1f}s: "
            f"polys={old_meta.get('polys')}->{meta['polys']} "
            f"assets={old_src.get('asset_bodies')}->{src.get('asset_bodies')} "
            f"brk_skip={old_src.get('asset_breakable_skipped')}->{src.get('asset_breakable_skipped')} "
            f"gates={old_src.get('gate_bodies')}->{src.get('gate_bodies')} "
            f"unexp={src.get('asset_physics_not_exported', 0)}",
            flush=True,
        )
        manifest["blocks"][bid] = {
            "bbox": meta["bbox"],
            "polys": meta["polys"],
            "schema": "ernav-block-3",
            "builtAt": meta["builtAt"],
        }
        tmp = manifest_p.with_suffix(".tmp")
        tmp.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
        os.replace(tmp, manifest_p)

    if args.relink:
        print(f"[links] Rebuilding {args.world} links/foot-default...", flush=True)
        t_l = time.time()
        navlinks.NB = staged_nb
        # Compact store to keep RAM low
        base_store = navlinks.Store

        class CompactStore(base_store):
            def get(self, bid):
                block = super().get(bid)
                if block is not None and "polys" in block.B:
                    block.B = {k: block.B[k] for k in ("seams", "ledges", "islands")}
                return block

        navlinks.Store = CompactStore
        if args.world == "m61":
            native = json.loads((ro_export / "navmesh" / "native-navmesh.json").read_text(encoding="utf-8"))
            isl = set(range(native["islands"]))
            navlinks.ridable_islands = lambda: (isl, isl)
        # Filter opposite-world catalog links
        opposite = "m60_" if args.world == "m61" else "m61_"
        orig_gz = gzip.open

        def _filtered_gz(filename, mode="rb", *a, **kw):
            if (
                not isinstance(filename, (str, os.PathLike))
                or mode != "rt"
                or pathlib.Path(filename).name not in ("verified_links.jsonl.gz", "video_routes.jsonl.gz")
            ):
                return orig_gz(filename, mode, *a, **kw)
            buf = io.StringIO()
            with orig_gz(filename, mode, *a, **kw) as src_f:
                for line in src_f:
                    rec = json.loads(line)
                    frames = [str((rec.get(k) or {}).get("map") or "") for k in ("raw", "ernav")]
                    if not any(fr.startswith(opposite) for fr in frames):
                        buf.write(line)
            buf.seek(0)
            return buf

        with patch.object(gzip, "open", _filtered_gz):
            navlinks.main(str(staged_nb / "capability.json"))

        # Verify blocksManifestSha & enrich summary.json with schema=ernav-block-3
        sp = staged_nb / "links" / "foot-default" / "summary.json"
        summ = json.loads(sp.read_text(encoding="utf-8"))
        mf_sha = _sha256(manifest_p)
        assert summ["blocksManifestSha"] == mf_sha, (summ["blocksManifestSha"], mf_sha)
        summ["schema"] = "ernav-block-3"
        sp.write_text(json.dumps(summ, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[links] DONE in {time.time()-t_l:.1f}s: links={summ['links']} sha={mf_sha[:12]}", flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
