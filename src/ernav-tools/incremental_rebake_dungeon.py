"""Incremental single-block ERNav dungeon physics exporter, gate sync, and ernav-block-3 baker.

Strictly reads prototypes/ERNav/tools as a read-only library and writes ONLY under
games/elden-ring/ernav/ (work/export_overlay, work/stage, data/navblocks-cave/blocks/<map>).
Never modifies prototypes/ERNav/ and never touches unrelated healthy blocks.

Usage (on worker with Elden Ring Game files installed):
  python incremental_rebake_dungeon.py m21_00_00_00 [m21_01_00_00 ...] [--sync-only] [--skip-export] [--threads 6]
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import gzip
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import types
from collections import Counter

import numpy as np

# Install Windows bcrypt.dll AES shim if pycryptodome is absent
try:
    import Crypto  # noqa: F401
except ModuleNotFoundError:
    crypto_mod = types.ModuleType("Crypto")
    crypto_pk = types.ModuleType("Crypto.PublicKey")
    crypto_pk.RSA = None
    crypto_cipher = types.ModuleType("Crypto.Cipher")
    _bcrypt = ctypes.WinDLL("bcrypt.dll")

    class _WinAes:
        MODE_ECB = 1
        MODE_CBC = 2

        def __init__(self, key: bytes, mode: int, iv: bytes | None = None):
            self.mode = mode
            self.iv = bytearray(iv) if iv else None
            self.hAlg = ctypes.c_void_p()
            assert _bcrypt.BCryptOpenAlgorithmProvider(ctypes.byref(self.hAlg), "AES", None, 0) == 0
            ch = "ChainingModeCBC" if mode == 2 else "ChainingModeECB"
            m = ch.encode("utf-16-le") + b"\x00\x00"
            assert _bcrypt.BCryptSetProperty(self.hAlg, "ChainingMode", m, len(m), 0) == 0
            self.hKey = ctypes.c_void_p()
            assert _bcrypt.BCryptGenerateSymmetricKey(
                self.hAlg, ctypes.byref(self.hKey), None, 0, key, len(key), 0
            ) == 0

        def decrypt(self, data: bytes) -> bytes:
            out = ctypes.create_string_buffer(len(data))
            cbResult = wt.ULONG(0)
            iv_buf = (ctypes.c_char * len(self.iv)).from_buffer(self.iv) if self.iv else None
            iv_len = len(self.iv) if self.iv else 0
            st = _bcrypt.BCryptDecrypt(
                self.hKey, data, len(data), None, iv_buf, iv_len, out, len(data), ctypes.byref(cbResult), 0
            )
            assert st == 0, f"BCryptDecrypt failed: {st:#x}"
            return out.raw[: cbResult.value]

        def __del__(self):
            if getattr(self, "hKey", None):
                _bcrypt.BCryptDestroyKey(self.hKey)
            if getattr(self, "hAlg", None):
                _bcrypt.BCryptCloseAlgorithmProvider(self.hAlg, 0)

    class _AesFactory:
        MODE_ECB = 1
        MODE_CBC = 2

        @staticmethod
        def new(key, mode, iv=None):
            return _WinAes(key, mode, iv)

    crypto_cipher.AES = _AesFactory
    sys.modules["Crypto"] = crypto_mod
    sys.modules["Crypto.PublicKey"] = crypto_pk
    sys.modules["Crypto.Cipher"] = crypto_cipher

SCRIPT_PATH = pathlib.Path(__file__).resolve()
ERNAV_DIR = SCRIPT_PATH.parents[1]              # games/elden-ring/ernav
GAME_ROOT = ERNAV_DIR.parent                    # games/elden-ring
WS_ROOT = GAME_ROOT.parents[1]                  # WitcherGuide
PROTO_TOOLS = WS_ROOT / "prototypes" / "ERNav" / "tools"
PROD_GUIDES = GAME_ROOT / "outputs" / "elden-guide-lab" / "data" / "guides"

EXPORT_DIR = ERNAV_DIR / "work" / "export_overlay"
STAGE_DIR = ERNAV_DIR / "work" / "stage"
NAVGRID_EXE = ERNAV_DIR / "tools" / "bin" / "navgrid" / "navgrid.exe"
OUT_CAVE_BLOCKS = ERNAV_DIR / "data" / "navblocks-cave" / "blocks"

if not os.environ.get("ERNAV_GAME"):
    for cand in (
        r"D:\Program Files (x86)\Steam\steamapps\common\ELDEN RING\Game",
        r"C:\Program Files (x86)\Steam\steamapps\common\ELDEN RING\Game",
    ):
        if pathlib.Path(cand).is_dir():
            os.environ["ERNAV_GAME"] = cand
            break

# Isolate ERNAV_DATA_ROOT strictly inside games/elden-ring/ernav/work/baker-root so prototypes/ERNav is NEVER written
BAKER_ROOT = ERNAV_DIR / "work" / "baker-root"
BAKER_ROOT.mkdir(parents=True, exist_ok=True)
os.environ["ERNAV_DATA_ROOT"] = str(BAKER_ROOT)

sys.path.insert(0, str(PROTO_TOOLS))
from ernav import gamefs as g, geom  # noqa: E402
from erlib import paramdef  # noqa: E402
import build_navgrid as bng  # noqa: E402
import cave_block as cbk  # noqa: E402
import export_region as er  # noqa: E402
import navblocks as nbk  # noqa: E402

# Redirect all writable paths strictly inside games/elden-ring/ernav/
g.EXPORT = EXPORT_DIR
g.STAGE = STAGE_DIR
bng.NAVGRID = NAVGRID_EXE

STATE_ENTRY = re.compile(r"^AEG\d{3}_\d{3}_\d+_[HL]\.hkx$", re.I)
AEG_FIELDS = (
    "hitCreateType",
    "behaviorType",
    "collisionType",
    "hp",
    "defense",
    "isBushesForDamage",
    "isLadder",
    "isMoveObj",
    "isBreakByPlayerCollide",
    "isBreakOnPickUp",
    "navimeshFlag",
)


def _is_player_breakable(aeg: dict | None) -> bool:
    """True ONLY for genuine player-breakable props (crates/pots/jars/barrels/pickups),
    strictly preserving static/partial-static stone walls (behaviorType in 1,2),
    parapets/trees (collisionType == 15), and boss/giant-only destructibles
    (defense >= 50) as solid obstacles.
    Dynamic low-defense props (behaviorType == 0, defense < 50, collisionType in (0, 13))
    with hp > 0 (e.g. Ruined Forge barrels/crates AEG447_026..036, AEG003_054) are
    1-hit player-breakable and skipped so they never seal doorways.
    """
    if not aeg:
        return False
    if aeg.get("isBreakByPlayerCollide") == 1 or aeg.get("isBreakOnPickUp") == 1:
        return True
    return (
        (aeg.get("hp") or -1) > 0
        and aeg.get("behaviorType") == 0
        and aeg.get("collisionType") in (0, 13)
        and (aeg.get("defense") or 0) < 50
    )


_TUNED_DUNGEON_AGENTS: dict[str, dict] = {
    "m35_00_00_00": {"height": 1.38, "climb": 0.6, "radius": 0.3, "maxSlopeDeg": 54.0, "jumpUp": 1.8, "jumpGap": 4.6, "dropReach": 2.15, "maxDrop": 20.0},
    "m41_00_00_00": {"height": 1.7, "climb": 0.55, "radius": 0.4, "maxSlopeDeg": 68.0, "jumpUp": 5.0, "jumpGap": 12.0, "dropReach": 1.0, "maxDrop": 80.0},
}
_TUNED_R035_AGENT = {"height": 1.55, "climb": 0.58, "radius": 0.35, "maxSlopeDeg": 50.0, "jumpUp": 1.8, "jumpGap": 4.6, "dropReach": 1.65, "maxDrop": 20.0}
for _m_r035 in (
    "m12_02_00_00", "m12_03_00_00", "m14_00_00_00", "m15_00_00_00", "m16_00_00_00",
    "m20_00_00_00", "m20_01_00_00", "m22_00_00_00", "m28_00_00_00", "m30_03_00_00",
    "m30_20_00_00", "m32_01_00_00", "m32_02_00_00", "m40_00_00_00", "m40_02_00_00",
    "m43_00_00_00",
):
    _TUNED_DUNGEON_AGENTS[_m_r035] = dict(_TUNED_R035_AGENT)


def _tri_count(p: pathlib.Path) -> int:
    return p.stat().st_size // 36 if p.exists() else 0


def _build_model_info(m: str, row: dict | None) -> dict:
    d = g.EXPORT / "assets" / m
    info: dict = dict(model=m)
    for tag in ("h", "l"):
        bj = d / f"{tag}.bodies.json"
        if bj.exists():
            b = json.loads(bj.read_text(encoding="utf-8"))
            bodies = b["bodies"]
            intact = [x for x in bodies if not STATE_ENTRY.search(x["entry"]) and not x["phantom"]]
            info[tag] = dict(
                bodies=len(bodies),
                tris=b["triangles"],
                intactTris=sum(x["triCount"] for x in intact),
                phantom=sum(x["phantom"] for x in bodies),
                stateBodies=sum(bool(STATE_ENTRY.search(x["entry"])) for x in bodies),
                approx=b["approx"],
                unknown=len(b["unknown"]),
                motion=dict(Counter(x["motionType"] for x in bodies)),
            )
    info["renderTris"] = _tri_count(d / "render.f32")
    info["aeg"] = row
    phys = info.get("h") or info.get("l")
    if phys and phys["intactTris"] > 0:
        st = "physics"
    elif phys and phys["phantom"] and phys["intactTris"] == 0:
        st = "phantom_only"
    elif phys:
        st = "physics_empty"
    else:
        st = "no_physics_archive"
    info["status"] = st
    return info


def sync_local_guides_models_and_gates(target_maps: list[str] | None = None) -> None:
    """Sync guide snapshots, coverage/models.json, and transitions.json strictly inside games/elden-ring/ernav/."""
    # 1. Sync guide snapshots under BAKER_ROOT/data/src/guides (used by build_navgrid for lift-links & nonblocking-models)
    src_guides = BAKER_ROOT / "data" / "src" / "guides"
    src_guides.mkdir(parents=True, exist_ok=True)
    for fname in ("door-links.json", "lift-links.json", "boss-fog-gates.json"):
        src_p = PROD_GUIDES / fname
        if src_p.exists():
            data = json.loads(src_p.read_text(encoding="utf-8-sig"))
            (src_guides / fname).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    proto_nb = WS_ROOT / "prototypes" / "ERNav" / "data" / "src" / "guides" / "nonblocking-models.json"
    if proto_nb.exists() and not (src_guides / "nonblocking-models.json").exists():
        shutil.copy2(proto_nb, src_guides / "nonblocking-models.json")

    # 2. Update coverage/models.json for any models placed in target_maps (or all exported maps) that are missing or newly exported
    models_path = g.EXPORT / "coverage" / "models.json"
    models_path.parent.mkdir(parents=True, exist_ok=True)
    models = json.loads(models_path.read_text(encoding="utf-8")) if models_path.exists() else {}
    orig_models_count = len(models)

    scan_maps = target_maps or sorted(
        p.name for p in g.EXPORT.iterdir() if p.is_dir() and (p / "msb.json").exists()
    )
    need_models = set()
    for mid in scan_maps:
        mp = g.EXPORT / mid / "msb.json"
        if not mp.exists():
            continue
        msb = json.loads(mp.read_text(encoding="utf-8"))
        for p in msb.get("parts", []):
            if p.get("kind") in ("Asset", "DummyAsset") and p.get("ModelName"):
                mn = p["ModelName"]
                cur = models.get(mn)
                if cur is None or (cur.get("aeg") is not None and any(k not in cur["aeg"] for k in AEG_FIELDS)):
                    need_models.add(mn)
                else:
                    ad = g.EXPORT / "assets" / mn
                    if ((ad / "h.bodies.json").exists() and "h" not in cur) or (
                        (ad / "l.bodies.json").exists() and "l" not in cur
                    ):
                        need_models.add(mn)

    if need_models:
        P = g.regulation_params()
        pd = paramdef.load(str(PROTO_TOOLS / "erlib_data" / "paramdefs" / "AssetGeometryParam.xml"))
        pa = P["AssetEnvironmentGeometryParam"]
        for m in sorted(need_models):
            row = None
            try:
                rid = int(m[3:6]) * 1000 + int(m[7:10])
                r = pa.by_id(rid)
                if r is not None:
                    v = pd.as_dict(r.data)
                    row = {k: v.get(k) for k in AEG_FIELDS}
            except ValueError:
                row = None
            models[m] = _build_model_info(m, row)
        ordered = {k: models[k] for k in sorted(models.keys())}
        models_path.write_text(json.dumps(ordered, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[models.json] {orig_models_count} -> {len(ordered)} (updated/added {len(need_models)} models)", flush=True)
    else:
        ordered = models

    # 3. Sync transitions.json (strictly append missing door-links, ObjAct doors, event_gates, and fog walls)
    trans_path = g.EXPORT / "transitions.json"
    trans = json.loads(trans_path.read_text(encoding="utf-8")) if trans_path.exists() else []
    orig_trans_count = len(trans)

    existing_gate_keys = set()
    existing_ids = set()
    for t in trans:
        existing_ids.add(t.get("id"))
        if t.get("type") in ("door", "boss_fog", "fog_wall", "objact", "event_gate"):
            part = t.get("assetPart") or t.get("part")
            for s in t.get("sources", []):
                if s.get("kind") == "msb_part":
                    part = s.get("name") or part
            if t.get("map") and part:
                existing_gate_keys.add((t["map"], part))

    door_data = json.loads((src_guides / "door-links.json").read_text(encoding="utf-8"))
    door_rows = door_data if isinstance(door_data, list) else door_data.get("links", [])
    static_parts = {
        (row.get("map"), row.get("assetPart"))
        for row in door_rows
        if row.get("staticBarrier") and row.get("map") and row.get("assetPart")
    }

    appended_doors = 0
    for row in door_rows:
        if row.get("staticBarrier"):
            continue
        mid = row.get("map")
        part = row.get("assetPart")
        if not mid or not part or (mid, part) in existing_gate_keys:
            continue
        tid = row["id"]
        if tid in existing_ids:
            tid = f"{tid}:{part}"
        off = g.map_offset(mid) or (0.0, 0.0, 0.0)
        pos = row.get("position")
        w = [round(float(pos[i]) + float(off[i]), 3) for i in range(3)] if pos else None
        open_flag = row.get("openFlag")
        conds = []
        if open_flag not in (None, "", "0", 0):
            try:
                conds.append(dict(kind="flag", flag=int(open_flag), meaning="door open"))
            except ValueError:
                conds.append(dict(kind="flag", flag=str(open_flag), meaning="door open"))
        trans.append(
            dict(
                id=tid,
                type="door",
                map=mid,
                model=row.get("model"),
                assetPart=part,
                a=w,
                yaw=row.get("yaw"),
                halfWidth=row.get("halfWidth"),
                access="conditional",
                conditions=conds,
                staticBarrier=False,
                sources=[dict(kind="guide", file="door-links.json", detail=row.get("source"))],
            )
        )
        existing_gate_keys.add((mid, part))
        existing_ids.add(tid)
        appended_doors += 1

    # ObjAct doors in non-overworld maps
    all_msb_dirs = sorted(
        p.name for p in g.EXPORT.iterdir()
        if p.is_dir() and not p.name.startswith(("m60_", "m61_")) and (p / "msb.json").exists()
    )
    door_keywords = ("扉", "門", "ドア", "ゲート", "door", "gate")
    appended_objacts = 0
    for mid in all_msb_dirs:
        msb = json.loads((g.EXPORT / mid / "msb.json").read_text(encoding="utf-8"))
        parts_by_name = {p["Name"]: p for p in msb.get("parts", [])}
        off = g.map_offset(mid) or (0.0, 0.0, 0.0)
        for e in msb.get("events", []):
            if e.get("kind") != "ObjAct":
                continue
            pname = e.get("ObjActPartName")
            ename = e.get("Name", "")
            if not pname or (mid, pname) in existing_gate_keys or (mid, pname) in static_parts:
                continue
            if "レバー" in ename or not any(k in ename.lower() or k in ename for k in door_keywords):
                continue
            p = parts_by_name.get(pname)
            if not p:
                continue
            pos = p.get("Position")
            w = [round(float(pos[i]) + float(off[i]), 3) for i in range(3)] if pos else None
            ent = e.get("ObjActEntityID") or 0
            evflag = e.get("EventFlagID") or 0
            tid = f"objact:{mid}:{ent}" if ent else f"objact:{mid}:{pname}"
            if tid in existing_ids:
                tid = f"objact:{mid}:{pname}:{ent}"
            trans.append(
                dict(
                    id=tid,
                    type="objact",
                    map=mid,
                    a=w,
                    model=p.get("ModelName"),
                    part=pname,
                    assetPart=pname,
                    objActId=e.get("ObjActID"),
                    msbName=ename,
                    access="unconditional" if not evflag else "conditional",
                    conditions=[dict(kind="flag", flag=evflag)] if evflag else [],
                    sources=[dict(kind="msb_event", file=f"{mid}.msb", name=ename)],
                )
            )
            existing_gate_keys.add((mid, pname))
            existing_ids.add(tid)
            appended_objacts += 1

    # Event/lever-driven doors & movable barriers
    lift_data = json.loads((src_guides / "lift-links.json").read_text(encoding="utf-8"))
    lift_ents = {
        (x.get("fromMap") or x.get("map"), int(x["platformEntity"]))
        for x in (lift_data if isinstance(lift_data, list) else lift_data.get("links", []))
        if x.get("platformEntity")
    }
    gimmick_prefixes = (
        "AEG027_", "AEG219_", "AEG227_", "AEG257_", "AEG417_013", "AEG427_",
        "AEG449_011", "AEG464_000", "AEG464_001", "AEG464_009",
    )
    appended_event_gates = 0
    for mid in all_msb_dirs:
        msb = json.loads((g.EXPORT / mid / "msb.json").read_text(encoding="utf-8"))
        off = g.map_offset(mid) or (0.0, 0.0, 0.0)
        for p in msb.get("parts", []):
            if p.get("kind") != "Asset":
                continue
            pname = p.get("Name")
            mname = p.get("ModelName") or ""
            ent = int(p.get("EntityID") or 0)
            if not pname or ent <= 0 or not mname.startswith(gimmick_prefixes):
                continue
            if (mid, pname) in existing_gate_keys or (mid, pname) in static_parts or (mid, ent) in lift_ents:
                continue
            mi = ordered.get(mname) or {}
            if (mi.get("aeg") or {}).get("isLadder") == 1:
                continue
            st = mi.get("h") or mi.get("l") or {}
            motion = st.get("motion") or {}
            if "1" not in motion and 1 not in motion:
                continue
            pos = p.get("Position")
            w = [round(float(pos[i]) + float(off[i]), 3) for i in range(3)] if pos else None
            tid = f"event_gate:{mid}:{ent}"
            if tid in existing_ids:
                tid = f"event_gate:{mid}:{pname}:{ent}"
            trans.append(
                dict(
                    id=tid,
                    type="event_gate",
                    map=mid,
                    a=w,
                    model=mname,
                    part=pname,
                    assetPart=pname,
                    entityId=ent,
                    access="conditional",
                    conditions=[],
                    sources=[dict(kind="msb_part", file=f"{mid}.msb", name=pname)],
                )
            )
            existing_gate_keys.add((mid, pname))
            existing_ids.add(tid)
            appended_event_gates += 1

    if appended_doors or appended_objacts or appended_event_gates:
        trans_path.write_text(json.dumps(trans, ensure_ascii=False, indent=1), encoding="utf-8")
    print(
        f"[transitions.json] {orig_trans_count} -> {len(trans)} "
        f"(+{appended_doors} door-links, +{appended_objacts} objacts, +{appended_event_gates} event_gates)",
        flush=True,
    )


def export_missing_assets(maps: list[str], workers: int = 2) -> None:
    models = er.asset_models(maps)
    ea_path = g.EXPORT / "export-assets.json"
    prev = json.loads(ea_path.read_text(encoding="utf-8")) if ea_path.exists() else {}
    todo = {}
    for m, v in models.items():
        ad = g.EXPORT / "assets" / m
        if (ad / "h.bodies.json").exists() or (ad / "l.bodies.json").exists():
            continue
        ent = prev.get(m, {})
        if ent.get("h") == "no_physics_archive" and ent.get("l") == "no_physics_archive":
            continue
        todo[m] = v
    print(f"[export] maps={maps} total_models={len(models)} todo={len(todo)}", flush=True)
    if not todo:
        return
    g.STAGE.mkdir(parents=True, exist_ok=True)
    status = er.export_assets(todo, g.STAGE, workers, True)
    for model, result in status.items():
        prior = prev.get(model, {})
        prev[model] = dict(prior, **result, maps=sorted(set(prior.get("maps", ())) | models[model]))
    ea_path.write_text(json.dumps(prev, indent=1), encoding="utf-8")
    print(f"[export] done exported={len(status)}", flush=True)


def _collect_sources_strict_breakable(bbox, stats, map_layers=None):
    """Equivalent to build_navgrid.collect_sources but uses _is_player_breakable(aeg)
    so 520+ static/partial-static/high-defense stone walls (AEG210_*, AEG110_220, AEG004_583, etc.)
    with hp==1 are NEVER misclassified as breakable air.
    """
    maps = sorted(geom.maps())
    src = []
    asset_inventory = json.loads((g.EXPORT / "export-assets.json").read_text(encoding="utf-8")) if (g.EXPORT / "export-assets.json").exists() else {}
    transitions = json.loads((g.EXPORT / "transitions.json").read_text(encoding="utf-8")) if (g.EXPORT / "transitions.json").exists() else []
    gate_parts = {}
    for k, t in enumerate(transitions):
        if t.get("type") in ("door", "boss_fog", "fog_wall", "objact", "event_gate"):
            name = None
            for s in t.get("sources", []):
                if s.get("kind") == "msb_part":
                    name = s["name"]
            if t.get("type") == "objact":
                name = t.get("part")
            name = name or t.get("assetPart")
            if name:
                gate_parts[(t["map"], name)] = k
    fog_ids = [k for k, t in enumerate(transitions) if t.get("type") in ("boss_fog", "fog_wall") and t.get("a")]
    models = json.loads((g.EXPORT / "coverage" / "models.json").read_text(encoding="utf-8"))
    breakable = {m for m, v in models.items() if _is_player_breakable(v.get("aeg"))}
    nb = g.ROOT / "data" / "src" / "guides" / "nonblocking-models.json"
    nonblocking = set(json.loads(nb.read_text(encoding="utf-8"))["models"]) if nb.exists() else set()
    hw = g.EXPORT / "hidden-walls.json"
    hidden_walls = {(r["map"], r["part"]) for r in json.loads(hw.read_text(encoding="utf-8"))["walls"] if r.get("part")} if hw.exists() else set()
    lf = g.ROOT / "data" / "src" / "guides" / "lift-links.json"
    lift_platforms = {(x["fromMap"], int(x["platformEntity"])) for x in json.loads(lf.read_text(encoding="utf-8"))["links"] if x.get("platformEntity")} if lf.exists() else set()
    for mid in maps:
        if not (g.EXPORT / mid / "msb.json").exists():
            stats["map_not_exported"] += 1
            continue
        d = geom.msb(mid)
        off = geom.offset(mid)
        refd = {f"h{mid[1:]}_{p['ModelName'][1:]}" for p in d["parts"] if p["kind"] == "Collision"}
        hdir = g.EXPORT / mid / "collision" / "h"
        for f in sorted(hdir.glob("*.f32")) if hdir.exists() and mid[:3] in ("m10", "m34") else []:
            if f.stem in refd or f.stat().st_size < 36 * 20:
                continue
            M = np.eye(4)
            M[3, :3] = off
            src.append(dict(path=str(f), m=bng.mat_list(M), role="solid"))
            stats["collision_unreferenced"] += 1
        active_layer = (map_layers or {}).get(mid, 0)
        for p in d["parts"]:
            if active_layer is not None and p["kind"] in ("Collision", "Asset") and p.get("MapStudioLayer") is not None:
                if not (int(p["MapStudioLayer"]) & (1 << active_layer)):
                    stats["inactive_ceremony_" + p["kind"].lower()] += 1
                    continue
            if p["kind"] == "Collision":
                f = g.EXPORT / mid / "collision" / "h" / f"h{mid[1:]}_{p['ModelName'][1:]}.f32"
                if not f.exists():
                    stats["collision_missing"] += 1
                    continue
                if p["HitFilterID"] not in bng.WALK_FILTERS:
                    stats["collision_special"] += 1
                    continue
                src.append(dict(path=str(f), m=bng.mat_list(bng.part_world_matrix(mid, p)), role="solid"))
                stats["collision_parts"] += 1
                # R214 (Ticket 20261206-183952-d006c5ea): m12_02 h012700 omits 7 vertical (ny=0.00) masonry pier walls
                # at Deep Siofra Well [1572..1583, -783.8..-759.0, 1895..1908] that exist ONLY in player-movement l012700.
                if mid == "m12_02_00_00" and p["ModelName"] == "h012700":
                    fl = g.EXPORT / mid / "collision" / "l" / f"l{mid[1:]}_{p['ModelName'][1:]}.f32"
                    if fl.exists():
                        src.append(dict(path=str(fl), m=bng.mat_list(bng.part_world_matrix(mid, p)), role="solid"))
                        stats["collision_l_supplement"] += 1
            elif p["kind"] == "Asset":
                w = np.array(p["Position"]) + off
                if bbox and not (bbox[0] - 300 <= w[0] <= bbox[2] + 300 and bbox[1] - 300 <= w[2] <= bbox[3] + 300):
                    continue
                if p["ModelName"] in breakable and not bng.KEEP_BREAKABLES:
                    stats["asset_breakable_skipped"] += 1
                    continue
                if p["ModelName"] in nonblocking:
                    stats["asset_nonblocking_skipped"] += 1
                    continue
                if ((models.get(p["ModelName"]) or {}).get("aeg") or {}).get("isBushesForDamage") == 1:
                    stats["asset_stealth_bush_skipped"] += 1
                    continue
                if (mid, p["Name"]) in hidden_walls:
                    stats["asset_hidden_wall_skipped"] += 1
                    continue
                if (mid, p.get("EntityID") or 0) in lift_platforms:
                    stats["asset_lift_platform_skipped"] += 1
                    continue
                # R227 (Tickets a4f91973/55943a6d): m42_00_00_00 scaffold AEG447_031_0500 (entity 42001641) is moved
                # immediately at load by EMEVD 42002640 (region 櫓アセット結果再現用); its static MSB pose blocks the
                # collapsed rubble slope and never exists in gameplay.
                if mid == "m42_00_00_00" and p["Name"] == "AEG447_031_0500":
                    stats["asset_bodies_excluded"] += 1
                    continue
                adir = g.EXPORT / "assets" / p["ModelName"]
                # R227: m42_00_00_00 collapsed rubble slope AEG442_279_1000 has jagged bullet-only h.f32 (11475 tris)
                # that breaks walkability; Elden Ring player movement walks on smooth l.f32 (374 tris).
                if mid == "m42_00_00_00" and p["Name"] == "AEG442_279_1000" and (adir / "l.bodies.json").exists():
                    tag = "l"
                else:
                    tag = "h" if (adir / "h.bodies.json").exists() else "l" if (adir / "l.bodies.json").exists() else None
                if tag is None:
                    stats["asset_no_physics"] += 1
                    entry = asset_inventory.get(p["ModelName"], {})
                    if not all(entry.get(level) == "no_physics_archive" for level in ("h", "l")):
                        stats["asset_physics_not_exported"] += 1
                    continue
                bodies = json.loads((adir / f"{tag}.bodies.json").read_text(encoding="utf-8"))["bodies"]
                M = bng.mat_list(bng.part_world_matrix(mid, p))
                gate = gate_parts.get((mid, p["Name"]))
                if gate is None and p["ModelName"] in bng.FOG_MODELS:
                    gate = min(fog_ids, key=lambda k: sum((a - b) ** 2 for a, b in zip(transitions[k]["a"], w)), default=None) if fog_ids else None
                    if gate is not None and sum((a - b) ** 2 for a, b in zip(transitions[gate]["a"], w)) > 100:
                        gate = None
                    if gate is None:
                        stats["fog_without_transition"] += 1
                        continue
                for b in bodies:
                    b_name_low = str(b.get("name") or "").lower()
                    b_ent_low = str(b.get("entry") or "").lower()
                    if "_stealth" in b_name_low or "_stealth" in b_ent_low:
                        stats["asset_bodies_excluded"] += 1
                        continue
                    if gate is not None and bng.body_ok(b):
                        src.append(dict(path=str(adir / f"{tag}.f32"), m=M, first=b["firstTri"], count=b["triCount"], role="gate", gate=gate))
                        stats["gate_bodies"] += 1
                    elif bng.body_ok(b):
                        src.append(dict(path=str(adir / f"{tag}.f32"), m=M, first=b["firstTri"], count=b["triCount"], role="solid", part=p["Name"]))
                        stats["asset_bodies"] += 1
                        # m42_00_00_00 Ruined Forge Lava Intake: lever 42000630 lowers rotating screw pipe AEG449_001_0500
                        # by -19.80m into the walkable raised-forge ramp (ernav_stages.py:1243 dynamically gates it on flag 42000630).
                        if mid == "m42_00_00_00" and p["Name"] == "AEG449_001_0500":
                            M_low = list(M)
                            M_low[13] = float(M_low[13]) - 19.80
                            src.append(dict(path=str(adir / f"{tag}.f32"), m=M_low, first=b["firstTri"], count=b["triCount"], role="floor_only", part="AEG449_001_0500_lowered"))
                            stats["asset_bodies"] += 1
                    else:
                        stats["asset_bodies_excluded"] += 1
        # R214 (Ticket 20261206-173155-627d3f4b): m12_02_00_00 & m12_07_00_00 share the exact same 3D coordinate frame
        # across the Siofra aqueduct bridge overlap zone (local x in [900..1020], z in [1260..1380]). Include m12_07's
        # solid non-breakable assets (AEG230_306/745/307 bridge parapet & pillars) so m12_02 never routes through them.
        if mid == "m12_02_00_00" and (g.EXPORT / "m12_07_00_00" / "msb.json").exists():
            d_sib = geom.msb("m12_07_00_00")
            for ps in d_sib["parts"]:
                if ps["kind"] != "Asset":
                    continue
                if ps.get("MapStudioLayer") is not None and not (int(ps["MapStudioLayer"]) & 1):
                    continue
                lp = ps["Position"]
                if not (900.0 <= lp[0] <= 1020.0 and 1260.0 <= lp[2] <= 1380.0):
                    continue
                mn_s = ps["ModelName"]
                if mn_s in breakable and not bng.KEEP_BREAKABLES:
                    continue
                if mn_s in nonblocking or ((models.get(mn_s) or {}).get("aeg") or {}).get("isBushesForDamage") == 1:
                    continue
                if ("m12_07_00_00", ps["Name"]) in hidden_walls or ("m12_07_00_00", ps.get("EntityID") or 0) in lift_platforms:
                    continue
                if ("m12_07_00_00", ps["Name"]) in gate_parts:
                    continue
                adir_s = g.EXPORT / "assets" / mn_s
                tag_s = "h" if (adir_s / "h.bodies.json").exists() else "l" if (adir_s / "l.bodies.json").exists() else None
                if tag_s is None:
                    continue
                bodies_s = json.loads((adir_s / f"{tag_s}.bodies.json").read_text(encoding="utf-8"))["bodies"]
                # Same shared world offset as m12_02_00_00
                M_s = bng.mat_list(bng.part_world_matrix(mid, ps))
                for bs in bodies_s:
                    if "_stealth" in str(bs.get("name") or "").lower() or "_stealth" in str(bs.get("entry") or "").lower():
                        continue
                    if bng.body_ok(bs):
                        src.append(dict(path=str(adir_s / f"{tag_s}.f32"), m=M_s, first=bs["firstTri"], count=bs["triCount"], role="solid", part=f"m12_07:{ps['Name']}"))
                        stats["sibling_m12_07_asset_bodies"] += 1
    return src


def rebake_one_dungeon(mid: str, slope: float = 50.0, margin: float = 8.0, threads: int = 4) -> dict:
    t0 = time.time()
    off = g.map_offset(mid) or (0.0, 0.0, 0.0)
    geom._maps = {mid: off}
    lo, hi = cbk.extents(mid)
    side = max(hi[0] - lo[0], hi[2] - lo[2]) + 2 * margin
    x0 = float(np.floor(lo[0] - margin))
    z0 = float(np.floor(lo[2] - margin))
    x1, z1 = x0 + side, z0 + side

    stats = Counter({
        "collision_parts": 0,
        "asset_bodies": 0,
        "asset_bodies_excluded": 0,
        "asset_breakable_skipped": 0,
        "asset_no_physics": 0,
        "asset_physics_not_exported": 0,
        "gate_bodies": 0,
    })
    sources = _collect_sources_strict_breakable([x0, z0, x1, z1], stats)
    out_dir = OUT_CAVE_BLOCKS / mid
    tmp = out_dir / "_run_r182"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)

    n = int(round(side / nbk.CS))
    if mid in _TUNED_DUNGEON_AGENTS:
        agent = dict(_TUNED_DUNGEON_AGENTS[mid])
    else:
        agent = dict(nbk.AGENT, maxSlopeDeg=slope)
        old_meta_p = out_dir / "meta.json"
        if old_meta_p.exists():
            try:
                old_ag = json.loads(old_meta_p.read_text(encoding="utf-8")).get("agent")
                if isinstance(old_ag, dict) and old_ag.get("radius"):
                    agent = dict(old_ag)
            except Exception:
                pass
    man = dict(
        grid=dict(x0=x0, z0=z0, cs=nbk.CS, nx=n, nz=n),
        agent=agent,
        islands=0,
        sources=sources,
        queries=[],
        block=dict(id=mid, x0=x0, z0=z0, x1=x1, z1=z1),
    )
    (tmp / "manifest.json").write_text(json.dumps(man), encoding="utf-8")
    env = dict(os.environ, NAVGRID_THREADS=str(threads))
    p = subprocess.run([str(NAVGRID_EXE), "build", str(tmp / "manifest.json"), str(tmp)], capture_output=True, text=True, env=env)
    (out_dir / "navgrid.log").write_text(p.stdout + p.stderr, encoding="utf-8")
    if p.returncode or not (tmp / "block.json").exists():
        raise RuntimeError(f"navgrid failed for {mid} rc={p.returncode}: {(p.stdout + p.stderr)[-1200:]}")

    transitions = json.loads((g.EXPORT / "transitions.json").read_text(encoding="utf-8"))
    B = json.loads((tmp / "block.json").read_text(encoding="utf-8"))
    for poly in B["polys"]:
        gi = poly[5]
        poly[5] = "breakable" if gi == 900000 else transitions[gi]["id"] if 0 <= gi < len(transitions) else None
    B["statusRule"] = "cave-only bake: no native navmesh, every polygon is a geometry region (islands = 0)"
    B["frame"] = dict(
        map=mid,
        maps=[mid],
        worldOffset=list(off),
        note="ERNav world = local + worldOffset; route_server coordinates for a legacy map = local, for m60 tiles = ERNav world - 128 (x, z)",
    )
    blk_tmp = tmp / "block.json.gz"
    with gzip.open(blk_tmp, "wt", encoding="utf-8") as f:
        json.dump(B, f, separators=(",", ":"))
    cm_tmp = tmp / "cellmap.bin.gz"
    with open(tmp / "cellmap.bin", "rb") as fi, gzip.open(cm_tmp, "wb", compresslevel=6) as fo:
        shutil.copyfileobj(fi, fo)

    meta = dict(
        map=mid,
        maps=[mid],
        schema=B.get("schema", "ernav-block-3"),
        bbox=[x0, z0, x1, z1],
        yRange=[float(lo[1]), float(hi[1])],
        cs=nbk.CS,
        agent=agent,
        sources=dict(stats),
        asset_physics_not_exported=int(stats.get("asset_physics_not_exported", 0)),
        assetExportObservability={
            "assetBodiesBaked": int(stats.get("asset_bodies", 0)),
            "assetBodiesExcluded": int(stats.get("asset_bodies_excluded", 0)),
            "assetNoPhysics": int(stats.get("asset_no_physics", 0)),
            "assetPhysicsNotExported": int(stats.get("asset_physics_not_exported", 0)),
            "gateBodiesBaked": int(stats.get("gate_bodies", 0)),
            "schemaNote": "Explicitly distinguishes no_physics_archive (asset_no_physics) from missing export (asset_physics_not_exported).",
        },
        polys=len(B["polys"]),
        adjacency=len(B["adjacency"]),
        seams=len(B["seams"]),
        ledges=len(B["ledges"]),
        seconds=round(time.time() - t0, 1),
        builtAt=time.strftime("%Y-%m-%d %H:%M:%S"),
    )
    os.replace(blk_tmp, out_dir / "block.json.gz")
    os.replace(cm_tmp, out_dir / "cellmap.bin.gz")
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"[bake] {mid} DONE in {meta['seconds']}s: schema={meta['schema']} polys={meta['polys']} "
          f"gate_bodies={stats.get('gate_bodies',0)} not_exported={stats.get('asset_physics_not_exported',0)}", flush=True)
    return meta


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("maps", nargs="+", help="Dungeon map IDs to incrementally export & rebake")
    ap.add_argument("--skip-export", action="store_true")
    ap.add_argument("--sync-only", action="store_true")
    ap.add_argument("--slope", type=float, default=50.0)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--export-workers", type=int, default=2)
    args = ap.parse_args()

    missing = [m for m in args.maps if not (g.EXPORT / m / "msb.json").exists()]
    if missing:
        g.STAGE.mkdir(parents=True, exist_ok=True)
        for m in missing:
            print(f"[export_map] exporting missing map {m} from game archives...", flush=True)
            er.export_map(m, g.STAGE, skip_render=True)
    valid = [m for m in args.maps if (g.EXPORT / m / "msb.json").exists()]
    still_missing = [m for m in args.maps if m not in valid]
    if still_missing:
        print(f"ERROR: maps missing msb.json in {g.EXPORT}: {still_missing}", file=sys.stderr)
        return 2
    if not args.skip_export:
        export_missing_assets(valid, workers=args.export_workers)
    sync_local_guides_models_and_gates(valid)
    if args.sync_only:
        return 0
    for mid in valid:
        rebake_one_dungeon(mid, slope=args.slope, threads=args.threads)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
