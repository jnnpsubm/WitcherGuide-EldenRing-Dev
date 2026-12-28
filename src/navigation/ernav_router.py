"""ERNav region-atomic primary + fallback router (ticket 20261123-210408-c6542f28).
Revision: agy-round160-20261127 (binary .npz DungeonGraph cache + corridor-scoped OW door check + blanket goalIds guard).

Implements region-by-region game-map takeover (data/guides/ernav-regions.json):
each Game-Concept Map Unit (e.g. '日荫城及北亚坛周边', '王城罗德尔（含下水道）') bundles
its main legacy dungeon, sub-areas/sewers/catacombs/towers, and surrounding overworld
tiles. ERNav takes over primary routing for a region ONLY when 100% of its constituent
dungeons and overworld tiles are baked on disk (takenOver=true), and transparently
falls back to legacy route_server whenever a request defers or lies in an un-taken-over
region. Every ERNav route stamps 'engine' and 'ernavRegion' for HUD display.

Modes (selected via req['ernavMode'] or env ERNAV_MODE; default 'primary'):
  - 'off':       Never loads or invokes ERNav (100% legacy behavior).
  - 'fallback':  Runs legacy route_server first; rescues disconnects on baked maps.
  - 'whitelist': Queries ERNav first on the 56 zero-rejection Format-2 dungeons
                 and falls back transparently to legacy on any miss.
  - 'primary':   (Default) Queries ERNav first across all 100%-baked taken-over
                 Game-Concept Regions (ernav-regions.json), falls back to legacy
                 on any miss/un-taken-over region, and rescues disconnects inside
                 taken-over regions.
"""
from collections import OrderedDict
import hashlib
import json
import math
import os
import pathlib
import subprocess
import sys
import time

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

VALID_MODES = ("off", "fallback", "whitelist", "primary")
DEFAULT_MODE = "primary"

WHITELIST_MAPS = frozenset((
    "m11_00_00_00",
    "m11_05_00_00",
    "m11_10_00_00",
    "m11_70_00_00",
    "m11_71_00_00",
    "m11_72_00_00",
    "m12_05_00_00",
    "m15_00_00_00",
    "m16_00_00_00",
    "m19_00_00_00",
    "m20_01_00_00",
    "m21_00_00_00",
    "m21_01_00_00",
    "m21_02_00_00",
    "m22_00_00_00",
    "m25_00_00_00",
    "m28_00_00_00",
    "m30_02_00_00",
    "m30_08_00_00",
    "m30_09_00_00",
    "m30_10_00_00",
    "m30_14_00_00",
    "m30_15_00_00",
    "m30_16_00_00",
    "m30_17_00_00",
    "m30_18_00_00",
    "m30_19_00_00",
    "m30_20_00_00",
    "m31_01_00_00",
    "m31_07_00_00",
    "m31_09_00_00",
    "m31_10_00_00",
    "m31_11_00_00",
    "m31_12_00_00",
    "m31_20_00_00",
    "m31_21_00_00",
    "m31_22_00_00",
    "m32_00_00_00",
    "m32_04_00_00",
    "m32_05_00_00",
    "m32_08_00_00",
    "m32_11_00_00",
    "m34_12_00_00",
    "m34_14_00_00",
    "m34_15_00_00",
    "m40_00_00_00",
    "m40_01_00_00",
    "m40_02_00_00",
    "m41_00_00_00",
    "m41_01_00_00",
    "m41_02_00_00",
    "m42_00_00_00",
    "m42_02_00_00",
    "m42_03_00_00",
    "m43_00_00_00",
    "m43_01_00_00",
))

_NAV_DIR = pathlib.Path(__file__).resolve().parent
_GUIDES_DIR = _NAV_DIR.parent / "data" / "guides"
_PORTABLE_ROOT = _NAV_DIR.parent.parent
_REPO_ROOT = _NAV_DIR.parents[2] if len(_NAV_DIR.parents) > 2 else _PORTABLE_ROOT
_IS_PORTABLE = (
    (_PORTABLE_ROOT / "manifest" / "features-and-mods.json").is_file()
    or (_REPO_ROOT / "manifest" / "features-and-mods.json").is_file()
)
_DUNGEON_NPZ_DIR = (
    (_PORTABLE_ROOT if (_PORTABLE_ROOT / "manifest" / "features-and-mods.json").is_file() else _REPO_ROOT) / "runtime" / "cache" / "ernav-dungeon-cache"
    if _IS_PORTABLE
    else _REPO_ROOT / "work" / "ernav-dungeon-cache"
)
_DUNGEON_NPZ_SCHEMA = "ernav-dgraph-v17-mmap-r212"
_MAX_CACHED_DUNGEON_BYTES = 1_500_000_000

ERNAV_PRIMARY_TELEMETRY = {
    "manualLinksInjected": 0,
    "manualSurfacesInjected": 0,
    "legacyPlanCalls": 0,
}


def reset_primary_telemetry():
    for k in list(ERNAV_PRIMARY_TELEMETRY.keys()):
        ERNAV_PRIMARY_TELEMETRY[k] = 0


def get_primary_telemetry():
    return dict(ERNAV_PRIMARY_TELEMETRY)
_MAX_CACHED_DUNGEONS = 4
_MAX_CACHED_COMBINED = 1
_MAX_CACHED_OW_BLOCKS = 96
_PRIMARY_FAST_MAX_POLYS = 180_000
_PRIMARY_REGION_MAX_POLYS = 3_000_000

SHARED_FRAMES = (
    ("m12_02_00_00", "m12_07_00_00"),
    ("m10_00_00_00", "m34_10_00_00"),
    ("m11_00_00_00", "m35_00_00_00", "m34_14_00_00"),
    ("m21_00_00_00", "m21_01_00_00", "m21_02_00_00"),
)
# Ashen Capital m11_05 shares frame with m35_00 / m34_14 ONLY, NEVER with pre-ash m11_00!
CROSS_ONLY_FRAMES = (
    ("m11_05_00_00", "m35_00_00_00"),
    ("m11_05_00_00", "m34_14_00_00"),
)
_SAME_FRAME_PAIRS = {(x, y) for g in SHARED_FRAMES + CROSS_ONLY_FRAMES for x in g for y in g if x != y}
_SHARED_BOX_PAIRS = {(x, y) for g in SHARED_FRAMES for x in g for y in g}


def _same_dungeon_frame(a: str, b: str) -> bool:
    return (a, b) in _SAME_FRAME_PAIRS


_CACHE = OrderedDict()
_COMBINED_CACHE = OrderedDict()
_POLY_COUNT_CACHE = {}
_CONNECTIONS_CACHE = {}
_CONNECTIONS_SIG = {}
_AVAILABLE_CACHE = None
_OW_LAST_MODE = None
_OW_AVAILABLE_CACHE = None
_OW_M61_AVAILABLE_CACHE = None
_OW_STATIC_CACHE = None
_OW_M61_STATIC_CACHE = None
_OW_BLOCK_CACHE = OrderedDict()
_OW_M61_BLOCK_CACHE = OrderedDict()
_GUIDE_RULES_CACHE = None
_GUIDE_RULES_SIG = None
_REGIONS_CACHE = None
_REGIONS_SIG = None
_TORRENT_ZONES_CACHE = None
_TORRENT_ZONES_SIG = None
_AUTO_BAKED_ATTEMPTS = set()
_LAST_POST_GUARD_REJECT = False
_LAST_FAIL_STATE = "navmesh_disconnected"

_GENERIC_PREFIXES = ("gen.", "seam.", "native-gap.", "cap.", "native.", "ernav.")

_PROD_BLOCK3_DUNGEONS = frozenset((
    "m11_05_00_00",
    "m13_00_00_00",
    "m20_01_00_00",
    "m21_00_00_00",
    "m21_01_00_00",
    "m21_02_00_00",
    "m30_20_00_00",
    "m35_00_00_00",
    "m40_00_00_00",
    "m41_00_00_00",
    "m42_00_00_00",
))


def _is_dev_strict() -> bool:
    return os.environ.get("ERNAV_DEV_STRICT") == "1"


def _sync_ow_mode_caches():
    global _OW_LAST_MODE, _OW_AVAILABLE_CACHE, _OW_M61_AVAILABLE_CACHE, _OW_STATIC_CACHE, _OW_M61_STATIC_CACHE
    cur = _is_dev_strict()
    if _OW_LAST_MODE != cur:
        _OW_LAST_MODE = cur
        _OW_AVAILABLE_CACHE = None
        _OW_M61_AVAILABLE_CACHE = None
        _OW_STATIC_CACHE = None
        _OW_M61_STATIC_CACHE = None
        _OW_BLOCK_CACHE.clear()
        _OW_M61_BLOCK_CACHE.clear()


def resolve_ernav_mode(req):
    """Resolve effective ERNav mode: request overrides env; explicit unknown values fall back to 'off'."""
    raw = None
    if isinstance(req, dict):
        raw = req.get("ernavMode")
    if raw is None:
        raw = os.environ.get("ERNAV_MODE")
    if raw is None or str(raw).strip() == "":
        return DEFAULT_MODE
    mode = str(raw).strip().lower()
    return mode if mode in VALID_MODES else "off"


def _proto_ernav_root():
    if len(_NAV_DIR.parents) > 4:
        ws_root = _NAV_DIR.parents[4]
        cand = ws_root / "prototypes" / "ERNav"
        if cand.is_dir():
            return cand
    return None


def _all_ernav_roots():
    out = []
    env = os.environ.get("ERNAV_ROOT", "").strip()
    if env:
        p = pathlib.Path(env)
        if p.is_dir():
            out.append(p)
    for base in (_PORTABLE_ROOT, _REPO_ROOT):
        for sub in (("app", "ernav"), ("runtime", "ernav"), ("ernav",)):
            cand_p = base.joinpath(*sub)
            if cand_p.is_dir() and cand_p not in out:
                out.append(cand_p)
    pr = _proto_ernav_root()
    if pr is not None and pr not in out:
        out.append(pr)
    return out


def ernav_root():
    roots = _all_ernav_roots()
    return roots[0] if roots else None


def _tools_ernav_root():
    for r in _all_ernav_roots():
        if (r / "tools" / "audit_baked_dungeons.py").is_file():
            return r
    return ernav_root()


def _cave_block_roots():
    out = []
    for r in _all_ernav_roots():
        nb = r / "data" / "navblocks-cave"
        if (nb / "blocks").is_dir() and nb not in out:
            out.append(nb)
    return out


def _cave_blocks_root():
    roots = _cave_block_roots()
    return roots[0] if roots else None


def _cave_block_root_for(map_id: str):
    """Resolve cave block store in priority order: project-owned games/elden-ring/ernav/data/navblocks-cave
    first (all 97 rebaked mXX dungeons live here with 0 missing physics, restored gates, and solid hp==1 walls),
    falling back to read-only prototypes/ERNav only if a block is absent locally."""
    for nb in _cave_block_roots():
        bdir = nb / "blocks" / map_id
        if ((bdir / "block.eblk").is_file() or (bdir / "block.json.gz").is_file()) and (bdir / "meta.json").is_file():
            return nb
    return None


_REBASED_M60_SUBPATH = (
    "data",
    "codex-72h",
    "m60-native-audit",
    "rebased",
    "b09504cb3c2e42fb-ba76d73f0a60fa21",
    "navblocks",
)


def _overworld_nb_pair(tile_world="m60"):
    """Return (primary_nb, fallback_nb) allowing games/elden-ring/ernav/data to overlay prototypes/ERNav/data per tile."""
    _sync_ow_mode_caches()
    strict = _is_dev_strict()
    cands = []
    if tile_world != "m61":
        env_m60 = os.environ.get("ERNAV_M60_BLOCKS_ROOT", "").strip()
        if env_m60:
            p = pathlib.Path(env_m60)
            if (p / "manifest.json").is_file():
                cands.append(p)
    def _has_lk(p_nb):
        ld_p = p_nb / "links" / "foot-default"
        return (ld_p / "links.elkz").is_file() or (ld_p / "links.npz").is_file()
    if not strict:
        pr = _proto_ernav_root()
        if tile_world == "m61":
            for r in _all_ernav_roots():
                p_m61 = r / "data" / "navblocks-m61"
                if (p_m61 / "manifest.json").is_file() and _has_lk(p_m61) and p_m61 not in cands:
                    cands.append(p_m61)
        else:
            for r in _all_ernav_roots():
                nb_prod = r / "data" / "navblocks-prod"
                if (nb_prod / "manifest.json").is_file() and _has_lk(nb_prod) and nb_prod not in cands:
                    cands.append(nb_prod)
            if pr is not None:
                reb_p = pr.joinpath(*_REBASED_M60_SUBPATH)
                if (reb_p / "manifest.json").is_file() and _has_lk(reb_p) and reb_p not in cands:
                    cands.append(reb_p)
    sub = "navblocks-m61" if tile_world == "m61" else "navblocks"
    for r in _all_ernav_roots():
        if tile_world != "m61":
            rebased = r.joinpath(*_REBASED_M60_SUBPATH)
            if (rebased / "manifest.json").is_file() and _has_lk(rebased) and rebased not in cands:
                cands.append(rebased)
        nb = r / "data" / sub
        if (nb / "manifest.json").is_file() and _has_lk(nb) and nb not in cands:
            cands.append(nb)
    if not cands:
        return None, None
    return cands[0], (cands[1] if len(cands) > 1 else cands[0])


def _overworld_blocks_root(tile_world="m60"):
    pri, _ = _overworld_nb_pair(tile_world)
    return pri


def _latest_catalog_dir(root=None):
    for r in ([root] if root is not None else []) + _all_ernav_roots():
        if r is None:
            continue
        base = r / "data" / "imports" / "ernav-catalog"
        if not base.is_dir():
            continue
        cands = [p for p in base.glob("v-*") if p.is_dir()]
        if cands:
            cands.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            return cands[0]
    return None


def _find_local_nav_builder():
    ws_root = _NAV_DIR.parents[4] if len(_NAV_DIR.parents) > 4 else None
    cands = [
        _PORTABLE_ROOT / "app" / "tools" / "local_nav_builder.py",
        _PORTABLE_ROOT / "tools" / "local_nav_builder.py",
        _NAV_DIR.parent / "tools" / "local_nav_builder.py",
        _REPO_ROOT / "tools" / "local_nav_builder.py",
    ]
    if ws_root is not None:
        cands.append(ws_root / "releases" / "witcherguide-elden-ring" / "tools" / "local_nav_builder.py")
    for c in cands:
        if c.is_file():
            return c
    return None


def _target_ernav_data_dir():
    for r in _all_ernav_roots():
        if (r / "data").is_dir():
            return r / "data"
    if _IS_PORTABLE:
        base = _PORTABLE_ROOT if (_PORTABLE_ROOT / "manifest" / "features-and-mods.json").is_file() else _REPO_ROOT
        return base / "runtime" / "ernav" / "data"
    return _REPO_ROOT / "ernav" / "data"


def _target_bake_cache_dir():
    if _IS_PORTABLE:
        base = _PORTABLE_ROOT if (_PORTABLE_ROOT / "manifest" / "features-and-mods.json").is_file() else _REPO_ROOT
        return base / "runtime" / "cache" / "ernav-bake"
    return _REPO_ROOT / "work" / "ernav-bake"


def _maybe_auto_bake_dungeon(map_id):
    global _AVAILABLE_CACHE, _REGIONS_CACHE
    if os.environ.get("WITCHERGUIDE_AUTO_BAKE_NAV") != "1":
        return False
    if not map_id or map_id.startswith(("m60_", "m61_")) or map_id in available_maps():
        return False
    key = ("d", map_id)
    if key in _AUTO_BAKED_ATTEMPTS:
        return False
    _AUTO_BAKED_ATTEMPTS.add(key)
    builder = _find_local_nav_builder()
    if builder is None:
        return False
    cmd = [
        sys.executable, "-X", "utf8", str(builder),
        "--ensure-dungeon", map_id,
        "--ernav-data", str(_target_ernav_data_dir()),
        "--cache-dir", str(_target_bake_cache_dir()),
        "--guides-dir", str(_GUIDES_DIR),
    ]
    gd = os.environ.get("ELDEN_RING_GAME_DIR", "").strip()
    if gd:
        cmd.extend(["--game-dir", gd])
    kw = {"check": False, "timeout": 180}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000
    proc = subprocess.run(cmd, **kw)
    _AVAILABLE_CACHE = None
    _REGIONS_CACHE = None
    return proc.returncode == 0


def _maybe_auto_bake_ow(tile_world, bids):
    global _OW_AVAILABLE_CACHE, _OW_M61_AVAILABLE_CACHE, _OW_STATIC_CACHE, _OW_M61_STATIC_CACHE, _REGIONS_CACHE
    if os.environ.get("WITCHERGUIDE_AUTO_BAKE_NAV") != "1":
        return False
    req_bids = sorted({b for b in (bids or ()) if b})
    if not req_bids:
        return False
    key = ("ow", tile_world, tuple(req_bids))
    if key in _AUTO_BAKED_ATTEMPTS:
        return False
    _AUTO_BAKED_ATTEMPTS.add(key)
    builder = _find_local_nav_builder()
    if builder is None:
        return False
    cmd = [
        sys.executable, "-X", "utf8", str(builder),
        "--ensure-ow-tiles", tile_world, ",".join(req_bids),
        "--rebuild-ow-links", tile_world,
        "--ernav-data", str(_target_ernav_data_dir()),
        "--cache-dir", str(_target_bake_cache_dir()),
        "--guides-dir", str(_GUIDES_DIR),
    ]
    gd = os.environ.get("ELDEN_RING_GAME_DIR", "").strip()
    if gd:
        cmd.extend(["--game-dir", gd])
    kw = {"check": False, "timeout": 240}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000
    proc = subprocess.run(cmd, **kw)
    _OW_AVAILABLE_CACHE = None
    _OW_M61_AVAILABLE_CACHE = None
    _OW_STATIC_CACHE = None
    _OW_M61_STATIC_CACHE = None
    _OW_BLOCK_CACHE.clear()
    _OW_M61_BLOCK_CACHE.clear()
    _REGIONS_CACHE = None
    return proc.returncode == 0


def available_maps():
    """Return frozenset of map IDs that have baked Format-2 ERNav dungeon meshes."""
    global _AVAILABLE_CACHE
    if _AVAILABLE_CACHE is not None:
        return _AVAILABLE_CACHE
    roots = _cave_block_roots()
    if not roots:
        _AVAILABLE_CACHE = frozenset()
        return _AVAILABLE_CACHE
    maps = set()
    # Iterate fallback first, overlay last so overlay meta.json poly counts win
    for nb in reversed(roots):
        for p in (nb / "blocks").glob("m*"):
            mf = p / "meta.json"
            if p.is_dir() and mf.is_file() and ((p / "block.eblk").is_file() or (p / "block.json.gz").is_file()):
                maps.add(p.name)
                try:
                    _POLY_COUNT_CACHE[p.name] = int(json.loads(mf.read_text(encoding="utf-8")).get("polys") or 0)
                except Exception:
                    _POLY_COUNT_CACHE[p.name] = 0
    _AVAILABLE_CACHE = frozenset(maps)
    return _AVAILABLE_CACHE


def _dungeon_poly_count(map_id):
    available_maps()
    return _POLY_COUNT_CACHE.get(map_id, 0)


def _scan_overworld_blocks(tile_world="m60"):
    nb, fb_nb = _overworld_nb_pair(tile_world)
    if nb is None:
        return frozenset()
    ld = nb / "links" / "foot-default"
    if not ((ld / "links.elkz").is_file() or (ld / "links.npz").is_file()) or not (ld / "summary.json").is_file():
        return frozenset()
    try:
        summ = json.loads((ld / "summary.json").read_text(encoding="utf-8"))
        mf_sha = hashlib.sha256((nb / "manifest.json").read_bytes()).hexdigest()
        if summ.get("blocksManifestSha") != mf_sha:
            return frozenset()
        mf = json.loads((nb / "manifest.json").read_text(encoding="utf-8"))
        raw_blocks = mf.get("blocks") or {}
        bids = raw_blocks.keys() if isinstance(raw_blocks, dict) else (b["id"] if isinstance(b, dict) else str(b) for b in raw_blocks)
        def _has_blk(r_nb, b_id):
            return (r_nb / "blocks" / b_id / "block.eblk").is_file() or (r_nb / "blocks" / b_id / "block.json.gz").is_file()
        return frozenset(
            b for b in bids
            if _has_blk(nb, b) or (fb_nb is not None and _has_blk(fb_nb, b))
        )
    except Exception:
        return frozenset()


def available_overworld_blocks(tile_world="m60"):
    """Return frozenset of baked Overworld m60/m61 tile IDs ('tX_Z') when links/foot-default matches manifest.json."""
    global _OW_AVAILABLE_CACHE, _OW_M61_AVAILABLE_CACHE
    _sync_ow_mode_caches()
    if tile_world == "m61":
        if _OW_M61_AVAILABLE_CACHE is None:
            _OW_M61_AVAILABLE_CACHE = _scan_overworld_blocks("m61")
        return _OW_M61_AVAILABLE_CACHE
    if _OW_AVAILABLE_CACHE is None:
        _OW_AVAILABLE_CACHE = _scan_overworld_blocks("m60")
    return _OW_AVAILABLE_CACHE


def _guides_mtime_sig(names):
    sig = []
    for name in names:
        p = _GUIDES_DIR / name
        if p.is_file():
            st = p.stat()
            sig.append((name, st.st_mtime_ns, st.st_size))
        else:
            sig.append((name, 0, 0))
    return tuple(sig)


def load_regions():
    """Load Gamersky Logical Partitions + Independent Legacy/Mini-Dungeon classifications."""
    global _REGIONS_CACHE, _REGIONS_SIG
    sig = _guides_mtime_sig(("ernav-regions.json",))
    if _REGIONS_CACHE is not None and _REGIONS_SIG == sig:
        return _REGIONS_CACHE

    avail_d = available_maps()
    avail_ow = available_overworld_blocks("m60")
    avail_ow_m61 = available_overworld_blocks("m61")
    dungeon_to_region = {}
    tile_to_region = {}
    tile_m61_to_region = {}
    all_dungeon_titles = {}
    all_tile_titles = {}
    all_m61_tile_titles = {}
    regions_out = []

    reg_path = _GUIDES_DIR / "ernav-regions.json"
    doc = json.loads(reg_path.read_text(encoding="utf-8-sig")) if reg_path.is_file() else {}
    map_titles = doc.get("mapTitles") or {}

    for r in (doc.get("regions") or ()):
        rid = str(r.get("id") or "")
        title = str(r.get("title") or rid)
        mode = str(r.get("mode") or "atomic_region")
        tile_world = str(r.get("tileWorld") or ("m61" if r.get("category") == "dlc_region" else "m60"))
        badge_prefix = str(r.get("hudPrefix") or "")
        d_req = list(r.get("dungeons") or ())
        ow_req = list(r.get("overworldTiles") or ())

        def _d_label(dm):
            specific = map_titles.get(dm)
            if mode == "per_baked_dungeon" and specific:
                return f"{badge_prefix}·{specific}" if badge_prefix else specific
            return title

        for dm in d_req:
            all_dungeon_titles.setdefault(dm, _d_label(dm))
        if tile_world == "m61":
            for ot in ow_req:
                all_m61_tile_titles.setdefault(ot, title)
        else:
            for ot in ow_req:
                all_tile_titles.setdefault(ot, title)

        d_baked = [m for m in d_req if m in avail_d]
        ow_avail = avail_ow_m61 if tile_world == "m61" else avail_ow
        ow_baked = [t for t in ow_req if t in ow_avail]
        d_ready = len(d_baked)
        ow_ready = len(ow_baked)
        complete_on_disk = (d_ready == len(d_req)) and (ow_ready == len(ow_req)) and bool(d_req or ow_req)

        if mode == "per_baked_dungeon":
            d_taken = d_baked if bool(r.get("takenOver")) else []
            effective_taken = bool(d_taken) and complete_on_disk
            partial_taken = bool(d_taken) and not complete_on_disk
        else:
            effective_taken = bool(r.get("takenOver")) and complete_on_disk
            d_taken = d_baked if effective_taken else []
            partial_taken = False

        info = {
            "id": rid,
            "title": title,
            "code": r.get("code", ""),
            "category": r.get("category", ""),
            "group": r.get("group", ""),
            "mode": mode,
            "tileWorld": tile_world,
            "scopeNote": r.get("scopeNote", ""),
            "configuredTakenOver": bool(r.get("takenOver")),
            "takenOver": effective_taken,
            "partialTakenOver": partial_taken,
            "dungeonsTakenOver": len(d_taken),
            "dungeonsReady": d_ready,
            "dungeonsTotal": len(d_req),
            "tilesReady": ow_ready,
            "tilesTotal": len(ow_req),
            "dungeons": d_req,
            "overworldTiles": ow_req,
        }
        regions_out.append(info)
        for dm in d_taken:
            d_info = dict(info, title=_d_label(dm))
            dungeon_to_region.setdefault(dm, d_info)
        if effective_taken:
            target_tmap = tile_m61_to_region if tile_world == "m61" else tile_to_region
            for ot in ow_req:
                target_tmap[ot] = info

    if "m12_02_00_00" in dungeon_to_region:
        siofra_info = dungeon_to_region["m12_02_00_00"]
        for am in ("m12_08_00_00", "m12_09_00_00"):
            if am in avail_d:
                dungeon_to_region.setdefault(am, siofra_info)
                all_dungeon_titles.setdefault(am, siofra_info["title"])

    _REGIONS_CACHE = {
        "regions": regions_out,
        "map_titles": map_titles,
        "dungeon_to_region": dungeon_to_region,
        "tile_to_region": tile_to_region,
        "tile_m61_to_region": tile_m61_to_region,
        "all_dungeon_titles": all_dungeon_titles,
        "all_tile_titles": all_tile_titles,
        "all_m61_tile_titles": all_m61_tile_titles,
    }
    _REGIONS_SIG = sig
    return _REGIONS_CACHE


def _normalize_world(mid, pt):
    x, y, z = float(pt[0]), float(pt[1]), float(pt[2])
    if mid.startswith(("m60_", "m61_")):
        parts = [int(v) for v in mid[1:].split("_")]
        a, bx, bz, lod = parts[0], parts[1], parts[2], parts[3]
        lod = (lod & 15) if lod >= 16 else lod
        if lod not in (0, 1, 2):
            raise ValueError("Unsupported outdoor map scale")
        scale = 1 << lod
        return f"m{a}_00_00_00", [x + (bx + 0.5) * scale * 256.0 - 128.0, y, z + (bz + 0.5) * scale * 256.0 - 128.0]
    return mid, [x, y, z]


def _load_guide_rules():
    """Cache lightweight lookups for scripted stages, blockers, reviewed patches, and curated links."""
    global _GUIDE_RULES_CACHE, _GUIDE_RULES_SIG
    watched = (
        "indoor-transports.json",
        "platform-approaches.json",
        "lift-traces.json",
        "legacy-exits.json",
        "linked-lift-routes.json",
        "travel-handoffs.json",
        "waygate-routes.json",
        "door-operations.json",
        "entrance-operations.json",
        "tactical-routes.json",
        "pickup-approaches.json",
        "cross-map-transports.json",
        "cyclic-transports.json",
        "authored-terminal-routes.json",
        "moving-passages.json",
        "field-blockers.json",
        "source-reviewed-surfaces.json",
        "traversal-links.json",
        "ladder-links.json",
        "dungeon-entrances.json",
        "waived-cellar-doors.json",
    )
    sig = _guides_mtime_sig(watched)
    if _GUIDE_RULES_CACHE is not None and _GUIDE_RULES_SIG == sig:
        return _GUIDE_RULES_CACHE

    def _rj(name):
        p = _GUIDES_DIR / name
        if not p.is_file():
            return {}
        try:
            return json.loads(p.read_text(encoding="utf-8-sig"))
        except Exception:
            return {}

    indoor_maps = set()
    indoor_goals = set()
    for r in (_rj("indoor-transports.json").get("transports") or ()):
        if r.get("map"):
            indoor_maps.add(r["map"])
        indoor_goals.update(r.get("goalIds") or ())

    platform_goals = set()
    for r in (_rj("platform-approaches.json").get("approaches") or ()):
        platform_goals.update(r.get("goalIds") or ())

    lift_trace_world_goals = set()
    lift_trace_wg_rows = {}
    lift_trace_unscoped = {}
    lift_trace_unscoped_pts = {}
    lift_trace_unscoped_rows = {}
    for r in (_rj("lift-traces.json").get("traces") or ()):
        m = r.get("map")
        gids = r.get("goalIds") or ()
        pts_lt = [p for p in (r.get("points") or ()) if isinstance(p, list) and len(p) == 3]
        if m and gids:
            row_wg = {
                "liftId": r.get("liftId") or "",
                "points": pts_lt,
                "a": pts_lt[0] if pts_lt else None,
                "b": pts_lt[-1] if pts_lt else None,
            }
            for g in gids:
                lift_trace_world_goals.add((m, g))
                lift_trace_wg_rows.setdefault((m, g), []).append(row_wg)
        elif m and r.get("liftId"):
            lift_trace_unscoped.setdefault(m, set()).add(r["liftId"])
            if pts_lt:
                lift_trace_unscoped_pts.setdefault(m, []).extend(pts_lt)
                lift_trace_unscoped_rows.setdefault(m, []).append({
                    "liftId": r["liftId"],
                    "points": pts_lt,
                    "a": pts_lt[0],
                    "b": pts_lt[-1],
                })

    legacy_exit_maps = set()
    legacy_exit_goals = set()
    le_doc = _rj("legacy-exits.json")
    le_rows = (le_doc.get("exits") or le_doc.get("routes") or ()) if isinstance(le_doc, dict) else (le_doc if isinstance(le_doc, list) else ())
    for r in le_rows:
        if isinstance(r, dict):
            if r.get("map"):
                legacy_exit_maps.add(r["map"])
            legacy_exit_goals.update(r.get("goalIds") or ())

    linked_lift_maps = set()
    linked_lift_goals = set()
    linked_lift_world_goals = set()
    for r in (_rj("linked-lift-routes.json").get("routes") or ()):
        fm = r.get("fromMap")
        if fm:
            linked_lift_maps.add(fm)
        for gid_ll in (r.get("goalIds") or ()):
            linked_lift_goals.add(gid_ll)
            if fm:
                linked_lift_world_goals.add((fm, gid_ll))

    eager_handoffs_by_goal = {}
    for h in (_rj("travel-handoffs.json").get("handoffs") or ()):
        if h.get("afterDisconnectOnly"):
            continue
        for gid in (h.get("goalIds") or ()):
            eager_handoffs_by_goal.setdefault(gid, []).append(h)

    waygate_world_goals = set()
    waygate_rules_by_world_goal = {}
    for g in (_rj("waygate-routes.json").get("gates") or ()):
        m = g.get("map")
        for gid in (g.get("goalIds") or ()):
            waygate_world_goals.add((m, gid))
            waygate_rules_by_world_goal.setdefault((m, gid), []).append(g)

    door_op_steps = set()
    door_op_ids = set()
    door_op_step_by_id = {}
    for op in (_rj("door-operations.json").get("operations") or ()):
        if op.get("stepId"):
            door_op_steps.add(op["stepId"])
        if op.get("doorId"):
            door_op_ids.add(op["doorId"])
            if op.get("stepId"):
                door_op_step_by_id[op["doorId"]] = op["stepId"]

    entrance_ops_by_world_goal = {}
    for eop in (_rj("entrance-operations.json").get("operations") or ()):
        ofl = str(eop.get("openFlag") or "")
        em = str(eop.get("map") or "").strip()
        if ofl:
            ew = f"{em[:3]}_00_00_00" if em.startswith(("m60_", "m61_")) else em
            for sid in (eop.get("stepIds") or ()):
                entrance_ops_by_world_goal.setdefault((ew, str(sid)), set()).add(ofl)

    tactical_goals = set()
    for tr_rule in (_rj("tactical-routes.json").get("rules") or ()):
        for gid_t in (tr_rule.get("goalIds") or ()):
            tactical_goals.add(str(gid_t))

    pickup_raw_by_world = {}
    for pa in (_rj("pickup-approaches.json").get("records") or ()):
        pm = str(pa.get("map") or "")
        am = str(pa.get("targetMap") or pm)
        pos_a, pos_p = pa.get("position"), pa.get("pickupPosition")
        if pm and isinstance(pos_a, list) and isinstance(pos_p, list) and len(pos_a) == 3 and len(pos_p) == 3:
            try:
                pw_app, pa_w = _normalize_world(am, pos_a)
                pw_pick, pp_w = _normalize_world(pm, pos_p)
                if pw_app == pw_pick and math.dist(pa_w, pp_w) > 0.05:
                    pickup_raw_by_world.setdefault(pw_pick, []).append({
                        "stepId": str(pa.get("stepId") or ""),
                        "pickup": pp_w,
                    })
            except Exception:
                pass

    cross_goals = set()
    for r in (_rj("cross-map-transports.json").get("transports") or ()):
        cross_goals.update(r.get("goalIds") or ())

    cyclic_world_goals = set()
    cyclic_rules_by_world_goal = {}
    for r in (_rj("cyclic-transports.json").get("rides") or ()):
        m = r.get("map")
        for gid in (r.get("goalIds") or ()):
            cyclic_world_goals.add((m, gid))
            cyclic_rules_by_world_goal.setdefault((m, gid), []).append(r)

    terminals_by_world = {}
    terminal_goals = set()
    for t in (_rj("authored-terminal-routes.json").get("routes") or ()):
        if t.get("status") != "source_reviewed":
            continue
        w = t.get("map", "")
        terminals_by_world.setdefault(w, []).append(t)
        if t.get("goalId"):
            terminal_goals.add(t["goalId"])

    blockers_by_world = {}
    fb_doc = _rj("field-blockers.json")
    for b in (fb_doc.get("blockers") if isinstance(fb_doc, dict) else ()):
        if not isinstance(b, dict) or b.get("status", "released") == "disabled":
            continue
        bm = str(b.get("map") or "")
        mn, mx = b.get("min"), b.get("max")
        if not bm or not (isinstance(mn, list) and isinstance(mx, list) and len(mn) == 3 and len(mx) == 3):
            continue
        try:
            bw, mn_w = _normalize_world(bm, mn)
            _, mx_w = _normalize_world(bm, mx)
            lo = [min(mn_w[k], mx_w[k]) for k in range(3)]
            hi = [max(mn_w[k], mx_w[k]) for k in range(3)]
            blockers_by_world.setdefault(bw, []).append({
                "id": b.get("id", ""),
                "min": lo,
                "max": hi,
                "goalIds": set(b.get("goalIds") or ()),
            })
        except Exception:
            continue

    ow_patch_tiles = set()
    ow_patch_boxes = []
    for s in (_rj("source-reviewed-surfaces.json").get("surfaces") or ()):
        if s.get("status") == "source_reviewed":
            sm = str(s.get("map") or "")
            if sm.startswith("m60_"):
                try:
                    parts = [int(v) for v in sm[1:].split("_")]
                    if (parts[3] & 15) == 0:
                        ow_patch_tiles.add((parts[1], parts[2]))
                    import slim_formats as _sf
                    sf_rel = str(s.get("file") or "")
                    sf_p = _sf.resolve_navmesh_file(_GUIDES_DIR / sf_rel) if sf_rel else None
                    verts = (_sf.load_navmesh_doc(sf_p).get("vertices") or ()) if sf_p is not None else ()
                    if verts:
                        lod = (parts[3] & 15) if parts[3] >= 16 else parts[3]
                        sc = 1 << lod
                        ox = (parts[1] + 0.5) * sc * 256.0 - 128.0
                        oz = (parts[2] + 0.5) * sc * 256.0 - 128.0
                        xs = [float(v[0]) + ox for v in verts]
                        ys = [float(v[1]) for v in verts]
                        zs = [float(v[2]) + oz for v in verts]
                        ow_patch_boxes.append((min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)))
                    else:
                        ox = (parts[1] + 0.5) * 256.0 - 128.0
                        oz = (parts[2] + 0.5) * 256.0 - 128.0
                        ow_patch_boxes.append((ox - 128.0, -9999.0, oz - 128.0, ox + 128.0, 9999.0, oz + 128.0))
                except Exception:
                    pass

    curated_by_world = {}
    fv_fast_links_by_world_goal = {}
    _FV_FAST_SKIP_KINDS = frozenset({"lift", "waygate", "coffin", "warp", "portal", "teleport", "door", "lift_a", "lift_b", "ladder"})
    for l in (_rj("traversal-links.json").get("links") or ()):
        if l.get("status") != "released":
            continue
        lid = str(l.get("id") or "")
        if not lid or lid.startswith(_GENERIC_PREFIXES):
            continue
        lm = str(l.get("map") or "")
        frm, to = l.get("from"), l.get("to")
        if not lm or not (isinstance(frm, list) and isinstance(to, list) and len(frm) == 3 and len(to) == 3):
            continue
        try:
            lw, fw = _normalize_world(lm, frm)
            _, tw = _normalize_world(lm, to)
            gids_l = set(l.get("goalIds") or ())
            is_fv_l = bool(l.get("fieldVerified"))
            curated_by_world.setdefault(lw, []).append({
                "id": lid,
                "from": fw,
                "to": tw,
                "goalIds": gids_l,
                "fieldVerified": is_fv_l,
            })
            l_kind = str(l.get("kind") or "walk_gap")
            if (
                is_fv_l
                and gids_l
                and not l.get("disabled")
                and not l.get("transport")
                and l_kind not in _FV_FAST_SKIP_KINDS
            ):
                raw_pts = l.get("points")
                pts_norm = []
                if isinstance(raw_pts, list) and len(raw_pts) >= 2:
                    for rp in raw_pts:
                        if isinstance(rp, list) and len(rp) == 3:
                            _, pw = _normalize_world(lm, rp)
                            if not pts_norm or math.dist(pts_norm[-1], pw) > 0.01:
                                pts_norm.append(pw)
                if len(pts_norm) < 2:
                    pts_norm = [fw, tw]
                else:
                    if math.dist(pts_norm[0], fw) > 0.05:
                        pts_norm.insert(0, fw)
                    if math.dist(pts_norm[-1], tw) > 0.05:
                        pts_norm.append(tw)
                max_sd = 0.0
                for pa_f, pb_f in zip(pts_norm, pts_norm[1:]):
                    d_f = float(pa_f[1]) - float(pb_f[1])
                    if d_f > max_sd:
                        max_sd = d_f
                req_flags = set()
                if l.get("requiredOpenFlag"):
                    req_flags.add(str(l["requiredOpenFlag"]))
                for rf in (l.get("requiredOpenFlags") or ()):
                    if rf:
                        req_flags.add(str(rf))
                for rf in (l.get("requiresFlags") or ()):
                    if rf:
                        req_flags.add(str(rf))
                fv_rec = {
                    "id": lid,
                    "map": lm,
                    "world": lw,
                    "kind": l_kind,
                    "from": fw,
                    "to": tw,
                    "pts_w": pts_norm,
                    "max_seg_drop": max_sd,
                    "instruction": str(l.get("instruction") or "").strip(),
                    "interaction": l.get("interaction"),
                    "difficulty": l.get("difficulty"),
                    "protectedFall": l.get("protectedFall"),
                    "segmentKinds": l.get("segmentKinds"),
                    "requiresFlags": req_flags,
                    "requiresTorrent": bool(l.get("requiresTorrent") or l_kind in ("mount_jump", "torrent_jump", "torrent_drop", "spiritspring")),
                }
                for gid_f in gids_l:
                    fv_fast_links_by_world_goal.setdefault((lw, str(gid_f)), []).append(fv_rec)
        except Exception:
            continue

    tl_gids_by_id = {}
    for l in (_rj("traversal-links.json").get("links") or ()):
        if l.get("id"):
            tl_gids_by_id[str(l["id"])] = set(l.get("goalIds") or ())
    atr_gid_by_id = {}
    for t in (_rj("authored-terminal-routes.json").get("routes") or ()):
        if isinstance(t, dict) and t.get("id") and t.get("goalId"):
            atr_gid_by_id[str(t["id"])] = str(t["goalId"])

    frozen_fv_by_world = {}
    fv_path = _REPO_ROOT / "claude" / "regression" / "field-verified-links.json"
    if fv_path.is_file():
        try:
            fv_doc = json.loads(fv_path.read_text(encoding="utf-8-sig"))
            for fl in (fv_doc.get("links") or ()):
                fm = str(fl.get("map") or "")
                ffrm = fl.get("from")
                if fm and isinstance(ffrm, list) and len(ffrm) == 3:
                    fw, fpt = _normalize_world(fm, ffrm)
                    fto_raw = fl.get("to")
                    tpt = _normalize_world(fm, fto_raw)[1] if (isinstance(fto_raw, list) and len(fto_raw) == 3) else None
                    fid = str(fl.get("id") or "")
                    ok_ids = {fid, str(fl.get("coveredBy") or ""), str(fl.get("supersededBy") or "")} - {""}
                    fv_gids = set(tl_gids_by_id.get(fid) or ())
                    if fl.get("goalId"):
                        fv_gids.add(str(fl["goalId"]))
                    if fid in atr_gid_by_id:
                        fv_gids.add(atr_gid_by_id[fid])
                    frozen_fv_by_world.setdefault(fw, []).append({
                        "from": fpt,
                        "to": tpt,
                        "okIds": ok_ids,
                        "source": fl.get("source"),
                        "goalIds": fv_gids,
                    })
        except Exception:
            pass

    ladders_by_world = {}
    for ld in (_rj("ladder-links.json").get("links") or ()):
        lm = str(ld.get("map") or "")
        lid = str(ld.get("id") or "")
        frm, to = ld.get("from"), ld.get("to")
        if lm and lid and isinstance(frm, list) and isinstance(to, list) and len(frm) == 3 and len(to) == 3:
            try:
                lw, fw = _normalize_world(lm, frm)
                _, tw = _normalize_world(lm, to)
                ladders_by_world.setdefault(lw, []).append({"id": lid, "from": fw, "to": tw})
            except Exception:
                pass

    moving_passage_world_goals = set()
    for mp_row in (_rj("moving-passages.json").get("passages") or ()):
        if mp_row.get("status") == "released" and mp_row.get("map"):
            for gid_mp in (mp_row.get("goalIds") or ()):
                moving_passage_world_goals.add((str(mp_row["map"]), str(gid_mp)))

    ow_to_dungeon_pairs: dict[tuple[str, str], list[dict]] = {}
    dungeon_to_ow_pairs: set[tuple[str, str]] = set()
    dungeon_to_dungeon_pairs: dict[tuple[str, str], list[dict]] = {}
    de_p = _GUIDES_DIR / "dungeon-entrances.json"
    if de_p.is_file():
        try:
            de_raw = json.loads(de_p.read_text(encoding="utf-8-sig"))
            de_list = de_raw if isinstance(de_raw, list) else (de_raw.get("entrances") or ())
            warp_eids = {"zy.p15.miyr-bell-to-cradle", "grandcloister.coffin-astel", "zy.p16.coffin-to-moat"}
            for ent in de_list:
                imap = str(ent.get("interiorMap") or "")
                emap = str(ent.get("map") or "")
                pos_e = ent.get("position")
                if not imap or not emap or not (isinstance(pos_e, list) and len(pos_e) == 3):
                    continue
                ew, m_pt = _normalize_world(emap, pos_e)
                gset = set(ent.get("goalIds") or ())
                if ew.startswith(("m60_", "m61_")) and not imap.startswith(("m60_", "m61_")):
                    if ent.get("entryEnabled", True) is not False:
                        ow_to_dungeon_pairs.setdefault((ew, imap), []).append({"mouth_w": m_pt, "goalIds": gset, "hasInt": bool(ent.get("interiorPosition"))})
                    if (
                        ent.get("exitEnabled", True) is True
                        and isinstance(ent.get("interiorPosition"), list)
                        and len(ent["interiorPosition"]) == 3
                        and ent.get("evidence")
                        and str(ent.get("id") or "") not in warp_eids
                    ):
                        dungeon_to_ow_pairs.add((imap, ew))
                elif not ew.startswith(("m60_", "m61_")) and not imap.startswith(("m60_", "m61_")):
                    if ent.get("entryEnabled", True) is not False:
                        dungeon_to_dungeon_pairs.setdefault((ew, imap), []).append({"goalIds": gset})
        except Exception:
            pass

    waived_cellar_doors_by_world: dict[str, list[dict]] = {}
    for _wd in (_rj("waived-cellar-doors.json").get("doors") or ()):
        _wm = str(_wd.get("map") or "")
        _wp = _wd.get("position")
        _wid = str(_wd.get("id") or "")
        if _wm and _wid and isinstance(_wp, list) and len(_wp) == 3:
            try:
                _ww, _wpos = _normalize_world(_wm, _wp)
                waived_cellar_doors_by_world.setdefault(_ww, []).append({
                    "id": _wid,
                    "world": _ww,
                    "pos_w": [float(_wpos[0]), float(_wpos[1]), float(_wpos[2])],
                    "yaw": float(_wd.get("yaw") or 0.0),
                    "halfDepth": float(_wd.get("halfDepth") or 0.185),
                })
            except Exception:
                pass

    _GUIDE_RULES_CACHE = {
        "waived_cellar_doors_by_world": waived_cellar_doors_by_world,
        "moving_passage_world_goals": moving_passage_world_goals,
        "ow_to_dungeon_pairs": ow_to_dungeon_pairs,
        "dungeon_to_ow_pairs": dungeon_to_ow_pairs,
        "dungeon_to_dungeon_pairs": dungeon_to_dungeon_pairs,
        "indoor_maps": indoor_maps,
        "indoor_goals": indoor_goals,
        "platform_goals": platform_goals,
        "lift_trace_world_goals": lift_trace_world_goals,
        "lift_trace_wg_rows": lift_trace_wg_rows,
        "lift_trace_unscoped": lift_trace_unscoped,
        "lift_trace_unscoped_pts": lift_trace_unscoped_pts,
        "lift_trace_unscoped_rows": lift_trace_unscoped_rows,
        "ladders_by_world": ladders_by_world,
        "legacy_exit_maps": legacy_exit_maps,
        "legacy_exit_goals": legacy_exit_goals,
        "linked_lift_maps": linked_lift_maps,
        "linked_lift_goals": linked_lift_goals,
        "linked_lift_world_goals": linked_lift_world_goals,
        "eager_handoffs_by_goal": eager_handoffs_by_goal,
        "waygate_world_goals": waygate_world_goals,
        "waygate_rules_by_world_goal": waygate_rules_by_world_goal,
        "door_op_steps": door_op_steps,
        "door_op_ids": door_op_ids,
        "door_op_step_by_id": door_op_step_by_id,
        "entrance_ops_by_world_goal": entrance_ops_by_world_goal,
        "tactical_goals": tactical_goals,
        "pickup_raw_by_world": pickup_raw_by_world,
        "cross_goals": cross_goals,
        "cyclic_world_goals": cyclic_world_goals,
        "cyclic_rules_by_world_goal": cyclic_rules_by_world_goal,
        "terminals_by_world": terminals_by_world,
        "terminal_goals": terminal_goals,
        "blockers_by_world": blockers_by_world,
        "ow_patch_tiles": ow_patch_tiles,
        "ow_patch_boxes": ow_patch_boxes,
        "curated_by_world": curated_by_world,
        "fv_fast_links_by_world_goal": fv_fast_links_by_world_goal,
        "frozen_fv_by_world": frozen_fv_by_world,
    }
    _GUIDE_RULES_SIG = sig
    return _GUIDE_RULES_CACHE


def _eager_handoff_would_fire(req, world, tw, start_w, target_w, rules):
    gid = str(req.get("goalId") or "")
    if not gid:
        return False
    hlist = rules["eager_handoffs_by_goal"].get(gid)
    if not hlist:
        return False
    open_flags = set(req.get("openEntranceFlags") or ())
    completed = set(req.get("completedHandoffs") or ())

    def _is_warp(h):
        return str(h.get("id") or "").startswith(("grace.", "marker.", "agy.handoff."))

    def _in_box(pt, box):
        if not box:
            return False
        bm = box.get("map")
        if bm != world and (world, bm) not in _SHARED_BOX_PAIRS:
            return False
        mn, mx = box.get("min"), box.get("max")
        return bool(mn and mx and all(mn[k] <= pt[k] <= mx[k] for k in range(3)))

    arrived = any(
        _is_warp(h)
        and not (h.get("requiredOpenFlag") and h["requiredOpenFlag"] not in open_flags)
        and _in_box(start_w, h.get("arrivalRegion"))
        for h in hlist
    )
    for h in hlist:
        if "1048572309" in open_flags and _is_warp(h):
            continue
        if arrived and _is_warp(h):
            continue
        if h.get("id") in completed:
            continue
        src_reg = h.get("fromRegion")
        if src_reg and not _in_box(start_w, src_reg):
            continue
        if h.get("requiredOpenFlag") and h["requiredOpenFlag"] not in open_flags:
            continue
        if any(fl not in open_flags for fl in (h.get("requiredOpenFlags") or ())):
            continue
        if world in (h.get("arrivalMaps") or ()):
            continue
        if _in_box(start_w, h.get("arrivalRegion")):
            continue
        one_way = bool(src_reg and (h.get("oneWayExit") or {}).get("linkId") and (h.get("oneWayExit") or {}).get("evidence"))
        exit_warp = req.get("targetKind") == "exit" and world in ((h.get("exitWarp") or {}).get("maps") or ()) and bool((h.get("exitWarp") or {}).get("evidence"))
        near_ok = bool((h.get("walkRadiusExempt") or {}).get("evidence"))
        if not one_way and not exit_warp and not near_ok and world == tw and math.hypot(start_w[0] - target_w[0], start_w[2] - target_w[2]) <= 300.0:
            continue
        return True
    return False


def _pt_in_bounds(pt, b):
    if not b:
        return False
    mn, mx = b.get("min"), b.get("max")
    return bool(mn and mx and all(mn[k] <= pt[k] <= mx[k] for k in range(3)))


def _waygate_would_fire(world, gid, start_w, target_w, rules):
    """Exact mirror of route_server.plan_once waygate trigger condition."""
    for gate in rules["waygate_rules_by_world_goal"].get((world, gid), ()):
        if (
            _pt_in_bounds(start_w, gate.get("sourceBounds"))
            and not (gate.get("excludeSourceBounds") and _pt_in_bounds(start_w, gate.get("excludeSourceBounds")))
            and _pt_in_bounds(target_w, gate.get("destinationBounds"))
        ):
            return True
    return False


def _cyclic_would_fire(world, gid, start_w, target_w, rules):
    """Defer only when start is aboard/near the cyclic transport or requires its vertical span."""
    for ride in rules["cyclic_rules_by_world_goal"].get((world, gid), ()):
        pts = ride.get("points") or ()
        if any(isinstance(p, list) and len(p) == 3 and math.dist(start_w, p) <= 6.5 for p in pts):
            return True
        rf, rt = ride.get("from"), ride.get("to")
        if isinstance(rf, list) and isinstance(rt, list) and len(rf) == 3 and len(rt) == 3:
            if math.dist(start_w, rf) <= 18.0 or math.dist(target_w, rt) <= 8.0:
                return True
            dy_ride = rt[1] - rf[1]
            if abs(dy_ride) >= 4.0:
                # Needs the cyclic ride's vertical lift (e.g. Raya Lucaria waterwheel / Black Knife blade / Wyndham trap)
                same_dir = (dy_ride > 0 and target_w[1] - start_w[1] >= 4.0 and start_w[1] <= rf[1] + 10.0 and target_w[1] >= rt[1] - 8.0) or (
                    dy_ride < 0 and start_w[1] - target_w[1] >= 4.0 and start_w[1] >= rf[1] - 10.0 and target_w[1] <= rt[1] + 8.0
                )
                if same_dir and math.hypot(start_w[0] - rf[0], start_w[2] - rf[2]) <= 45.0:
                    return True
    return False


def _lift_rows_would_fire(rows, start_w, target_w, max_xz=32.0):
    dy_st = abs(start_w[1] - target_w[1])
    for row in rows:
        a, b = row.get("a"), row.get("b")
        if not (a and b):
            return True
        if math.dist(start_w, a) <= 8.0 or math.dist(start_w, b) <= 8.0 or math.dist(target_w, a) <= 8.0 or math.dist(target_w, b) <= 8.0:
            return True
        if dy_st >= 3.5:
            lo_y, hi_y = min(a[1], b[1]), max(a[1], b[1])
            if hi_y - lo_y >= 3.0:
                s_near_a = abs(start_w[1] - a[1]) <= 6.0 and abs(target_w[1] - b[1]) <= 12.0
                s_near_b = abs(start_w[1] - b[1]) <= 6.0 and abs(target_w[1] - a[1]) <= 12.0
                if s_near_a or s_near_b:
                    d_xz_s = min(math.hypot(start_w[0] - a[0], start_w[2] - a[2]), math.hypot(start_w[0] - b[0], start_w[2] - b[2]))
                    d_xz_t = min(math.hypot(target_w[0] - a[0], target_w[2] - a[2]), math.hypot(target_w[0] - b[0], target_w[2] - b[2]))
                    if min(d_xz_s, d_xz_t) <= max_xz:
                        return True
    return False


def _lift_wg_would_fire(world, gid, start_w, target_w, rules, req=None):
    rows = rules.get("lift_trace_wg_rows", {}).get((world, gid))
    if not rows:
        return (world, gid) in rules.get("lift_trace_world_goals", ())
    if req:
        lids = {r.get("liftId") for r in rows if r.get("liftId")}
        for lf in (req.get("lifts") or ()):
            if lf.get("id") in lids and (lf.get("stateOnly") or lf.get("state") not in ("a", None)):
                return True
    return _lift_rows_would_fire(rows, start_w, target_w, max_xz=45.0)


def _lift_unscoped_would_fire(world, start_w, target_w, rules):
    """Defer when start/target is at an unscoped lift landing or spans the lift's vertical shaft."""
    rows = rules.get("lift_trace_unscoped_rows", {}).get(world) or ()
    return _lift_rows_would_fire(rows, start_w, target_w, max_xz=32.0)


def _moving_passage_would_fire(world, gid, rules):
    return bool(gid and (world, gid) in rules.get("moving_passage_world_goals", ()))


def _is_upper_rold_secret_corridor(map_id: str, world: str, tmap: str, start_w) -> bool:
    return bool(
        world == "m60_00_00_00"
        and map_id == "m60_49_53_00"
        and tmap == "m30_20_00_00"
        and 12512.0 <= float(start_w[0]) <= 12536.0
        and 1305.0 <= float(start_w[1]) <= 1316.0
        and 13520.0 <= float(start_w[2]) <= 13580.0
    )


def _matches_cross_entrance(req, map_id: str, world: str, tmap: str, tw: str, start_w, rules: dict) -> bool:
    gid = str(req.get("goalId") or "")
    tkind = str(req.get("targetKind") or "")
    avail_d = available_maps()
    if world.startswith(("m60_", "m61_")) and not tw.startswith(("m60_", "m61_")):
        if tw not in avail_d:
            return False
        if _is_upper_rold_secret_corridor(map_id, world, tw, start_w):
            return True
        cands = rules["ow_to_dungeon_pairs"].get((world, tw)) or ()
        return any(
            (not c["goalIds"] or (gid and gid in c["goalIds"]))
            and math.hypot(float(start_w[0]) - float(c["mouth_w"][0]), float(start_w[2]) - float(c["mouth_w"][2])) <= 4608.0
            for c in cands
        )
    if not world.startswith(("m60_", "m61_")) and tw.startswith(("m60_", "m61_")):
        if world not in avail_d:
            return False
        if tkind == "exit" and world in rules["legacy_exit_maps"]:
            return True
        return (world, tw) in rules["dungeon_to_ow_pairs"]
    if not world.startswith(("m60_", "m61_")) and not tw.startswith(("m60_", "m61_")) and world != tw:
        if world not in avail_d or tw not in avail_d:
            return False
        if _same_dungeon_frame(world, tw):
            return True
        cands_dd = rules["dungeon_to_dungeon_pairs"].get((world, tw)) or ()
        return any(not c["goalIds"] or (gid and gid in c["goalIds"]) for c in cands_dd)
    return False


def _should_defer_primary(req, map_id, world, start_w, target_w):
    """Used only by conservative 'whitelist' mode; 'primary' mode handles all stages & failures authoritatively."""
    policy = req.get("policy") or {}
    if policy.get("mode", "local") != "local":
        return True

    rules = _load_guide_rules()
    gid = str(req.get("goalId") or "")
    tkind = str(req.get("targetKind") or "")
    tmap = str(req.get("targetMap") or map_id).strip()
    tw = f"{tmap[:3]}_00_00_00" if tmap.startswith(("m60_", "m61_")) else tmap

    is_native_cross = bool(
        (tkind == "exit" and map_id in rules["legacy_exit_maps"] and tmap.startswith(("m60_", "m61_")))
        or (gid and (world, gid) in rules["linked_lift_world_goals"])
        or (gid and gid in rules["cross_goals"])
        or _matches_cross_entrance(req, map_id, world, tmap, tw, start_w, rules)
    )

    if not is_native_cross:
        if not map_id.startswith(("m60_", "m61_")):
            if tmap != map_id:
                return True
        else:
            if not tmap.startswith(map_id[:4]):
                return True

    for pr in rules["pickup_raw_by_world"].get(tw, ()):
        if (not gid or pr["stepId"] == gid) and math.dist(target_w, pr["pickup"]) <= 0.1:
            return True

    return False


_ACCEL_INSTALLED = False


def _planner_checkpoint():
    try:
        import planner_jobs
        planner_jobs.checkpoint()
    except ImportError:
        pass


def _fast_diagonal_corner_arcs(block):
    """Vectorized NumPy replacement for audit_baked_dungeons._diagonal_corner_arcs (bit-identical edge set, ~25x faster)."""
    _planner_checkpoint()
    if block.n < 2:
        return np.empty((0, 2), dtype=np.int32)
    ix0 = np.rint((block.rx0 - block.ox) / block.cs).astype(np.int64)
    ix1 = np.rint((block.rx1 - block.ox) / block.cs).astype(np.int64)
    iz0 = np.rint((block.rz0 - block.oz) / block.cs).astype(np.int64)
    iz1 = np.rint((block.rz1 - block.oz) / block.cs).astype(np.int64)

    bias = 1 << 28
    k_sw = ((ix0 + bias) << 32) | (iz0 + bias)
    k_se = ((ix1 + bias) << 32) | (iz0 + bias)
    k_nw = ((ix0 + bias) << 32) | (iz1 + bias)
    k_ne = ((ix1 + bias) << 32) | (iz1 + bias)

    half = 0.5 * block.cs
    bw, bh, ox, oz, cs = block.bw, block.bh, block.ox, block.oz, block.cs
    first = block.first
    floors = block.cells["floor"]
    has_rev = (block._rev_grid is not None) and (block._rev_tris is not None)
    cy = block.cy

    rev_bucket_keys = None
    if has_rev and block._rev_grid:
        rev_bucket_keys = np.sort(np.fromiter(
            (((int(gx) + bias) << 32) | (int(gz) + bias) for gx, gz in block._rev_grid.keys()),
            dtype=np.int64,
            count=len(block._rev_grid),
        ))

    def _batch_floor(p_arr, gx_arr, gz_arr, sx, sz):
        cx = gx_arr + (0 if sx > 0 else -1)
        cz = gz_arr + (0 if sz > 0 else -1)
        y_q = cy[p_arr]
        n_q = len(p_arr)
        res = np.full(n_q, np.nan, dtype=np.float64)
        in_b = (cx >= 0) & (cz >= 0) & (cx < bw) & (cz < bh)
        ib_idx = np.flatnonzero(in_b)
        if len(ib_idx):
            c = cz[ib_idx] * bw + cx[ib_idx]
            f0 = first[c]
            cnt = first[c + 1] - f0
            max_d = int(cnt.max())
            best_d = np.full(len(ib_idx), 1e9, dtype=np.float64)
            res_ib = np.full(len(ib_idx), np.nan, dtype=np.float64)
            y_ib = y_q[ib_idx]
            active = np.flatnonzero(cnt > 0)
            for d_i in range(max_d):
                if not len(active):
                    break
                if d_i > 0:
                    active = active[cnt[active] > d_i]
                    if not len(active):
                        break
                fl = floors[f0[active] + d_i].astype(np.float64, copy=False)
                df = fl - y_ib[active]
                adf = np.abs(df)
                ok = (df >= -1.5) & (df <= 1.5) & (adf < best_d[active])
                if np.any(ok):
                    hit = active[ok]
                    best_d[hit] = adf[ok]
                    res_ib[hit] = fl[ok]
            res[ib_idx] = res_ib
        if rev_bucket_keys is not None and len(rev_bucket_keys):
            miss0 = np.flatnonzero(~np.isfinite(res))
            if len(miss0):
                wx_m = ox + gx_arr[miss0] * cs + sx * half
                wz_m = oz + gz_arr[miss0] * cs + sz * half
                in_rbox = (
                    (wx_m >= block._rev_xmin) & (wx_m <= block._rev_xmax)
                    & (wz_m >= block._rev_zmin) & (wz_m <= block._rev_zmax)
                )
                if np.any(in_rbox):
                    m1 = miss0[in_rbox]
                    wx1 = wx_m[in_rbox]
                    wz1 = wz_m[in_rbox]
                    rgx = np.floor(wx1 * 0.5).astype(np.int64)
                    rgz = np.floor(wz1 * 0.5).astype(np.int64)
                    rk = ((rgx + bias) << 32) | (rgz + bias)
                    pos = np.searchsorted(rev_bucket_keys, rk)
                    in_grid = (pos < len(rev_bucket_keys)) & (rev_bucket_keys[np.minimum(pos, len(rev_bucket_keys) - 1)] == rk)
                    for idx_k in np.flatnonzero(in_grid):
                        mi = int(m1[idx_k])
                        p_i = int(p_arr[mi])
                        fv = block.floor_at(float(wx1[idx_k]), float(cy[p_i]), float(wz1[idx_k]), up=1.5, down=1.5)
                        if fv is not None:
                            res[mi] = float(fv)
        return res

    out = []

    def _pair_dir(k_a, gx_a, gz_a, sx_a, sz_a, k_b, sx_b, sz_b):
        _planner_checkpoint()
        ord_b = np.argsort(k_b, kind="mergesort")
        kb_s = k_b[ord_b]
        i0 = np.searchsorted(kb_s, k_a, side="left")
        i1 = np.searchsorted(kb_s, k_a, side="right")
        has = i1 > i0
        if not has.any():
            return
        pa = np.flatnonzero(has)
        fa = _batch_floor(pa, gx_a[pa], gz_a[pa], sx_a, sz_a)
        valid_a = np.isfinite(fa)
        if not valid_a.any():
            return
        pa = pa[valid_a]
        fa = fa[valid_a]
        i0 = i0[has][valid_a]
        i1 = i1[has][valid_a]

        diff = np.zeros(len(kb_s) + 1, dtype=np.int32)
        np.add.at(diff, i0, 1)
        np.add.at(diff, i1, -1)
        b_touched = np.flatnonzero(np.cumsum(diff[:-1]) > 0)
        pb_real = ord_b[b_touched]
        gx_b = ((kb_s[b_touched] >> 32) - bias)
        gz_b = ((kb_s[b_touched] & 0xFFFFFFFF) - bias)
        fb_vals = _batch_floor(pb_real, gx_b, gz_b, sx_b, sz_b)
        fb_full = np.full(len(kb_s), np.nan, dtype=np.float64)
        fb_full[b_touched] = fb_vals

        # Chunked vectorized pairing (bit-identical edge set, ~40x faster on mega-dungeons)
        chunk_sz = 200_000
        n_pa = len(pa)
        for c0 in range(0, n_pa, chunk_sz):
            _planner_checkpoint()
            c1 = min(n_pa, c0 + chunk_sz)
            pa_c = pa[c0:c1]
            fa_c = fa[c0:c1]
            i0_c = i0[c0:c1]
            i1_c = i1[c0:c1]
            cnt_c = i1_c - i0_c
            tot_c = int(cnt_c.sum())
            if tot_c <= 0:
                continue
            p_rep = np.repeat(pa_c, cnt_c)
            fp_rep = np.repeat(fa_c, cnt_c)
            starts = np.cumsum(cnt_c) - cnt_c
            bi_arr = np.arange(tot_c, dtype=np.int64) - np.repeat(starts, cnt_c) + np.repeat(i0_c, cnt_c)
            q_arr = ord_b[bi_arr]
            fq_arr = fb_full[bi_arr]
            ok_p = (
                (p_rep != q_arr)
                & (np.abs(cy[p_rep] - cy[q_arr]) <= 2.0)
                & np.isfinite(fq_arr)
                & (np.abs(fp_rep - fq_arr) <= 0.55)
            )
            if np.any(ok_p):
                p_ok = p_rep[ok_p].astype(np.int32, copy=False)
                q_ok = q_arr[ok_p].astype(np.int32, copy=False)
                out.append(np.column_stack((p_ok, q_ok)))
                out.append(np.column_stack((q_ok, p_ok)))

    _pair_dir(k_ne, ix1, iz1, -1, -1, k_sw, +1, +1)
    _pair_dir(k_nw, ix0, iz1, +1, -1, k_se, -1, +1)
    _planner_checkpoint()
    return np.vstack(out) if out else np.empty((0, 2), dtype=np.int32)


def _attach_m21_01_dark_chamber_bridge(block, guides_dir, offset, base_arcs):
    """Attach the native Dark Chamber stairbridge (z=314..370) in m21_01_00_00 omitted from static MSB voxel geometry."""
    _planner_checkpoint()
    if getattr(block, "id", "") != "m21_01_00_00":
        return base_arcs
    import slim_formats as _sf
    nm_fp = _sf.resolve_navmesh_file(pathlib.Path(guides_dir).parent / "navmesh" / "m21_01_00_00.json")
    if nm_fp is None or block._rev_tris is None:
        return base_arcs
    from ernav.blocks import _closest_pt_tri_3d
    doc = _sf.load_navmesh_doc(nm_fp)
    verts = np.asarray(doc.get("vertices") or (), dtype=np.float64)
    polys = doc.get("polygons") or ()
    if not len(verts) or not len(polys):
        return base_arcs
    off = np.asarray(offset, dtype=np.float64)
    wverts = verts + off
    bbox = (76.0, 349.5, 314.0, 102.0, 355.5, 370.5)
    cos_max = math.cos(math.radians(44.0))
    n0_static = block._rev_n0
    cur_base = block.n
    new_tris, rcx_l, rcy_l, rcz_l, rx0_l, rx1_l, rz0_l, rz1_l = [], [], [], [], [], [], [], []
    qvert_to_tris = {}
    # Seed qvert_to_tris with existing reviewed triangles near z>=366 so the bridge stitches seamlessly to z=368..383
    for k_old, tri_old in enumerate(block._rev_tris):
        if float(block._rev_cz[k_old] - off[2]) >= 365.0 and abs(float(block._rev_cy[k_old] - off[1]) - 352.0) <= 5.0:
            gid_old = n0_static + k_old
            for qpt in tri_old:
                qk = (int(round(float(qpt[0]) * 50.0)), int(round(float(qpt[1]) * 50.0)), int(round(float(qpt[2]) * 50.0)))
                qvert_to_tris.setdefault(qk, []).append(gid_old)

    local_cnt = 0
    for poly in polys:
        if len(poly) < 3:
            continue
        pv = verts[poly]
        if (
            pv[:, 0].max() < bbox[0] or pv[:, 0].min() > bbox[3]
            or pv[:, 1].max() < bbox[1] or pv[:, 1].min() > bbox[4]
            or pv[:, 2].max() < bbox[2] or pv[:, 2].min() > bbox[5]
        ):
            continue
        v0 = int(poly[0])
        for ti in range(1, len(poly) - 1):
            v1, v2 = int(poly[ti]), int(poly[ti + 1])
            ta0, tb0, tc0 = wverts[v0], wverts[v1], wverts[v2]
            nrm = np.cross(tb0 - ta0, tc0 - ta0)
            ln = float(np.linalg.norm(nrm))
            if ln < 1e-6 or abs(float(nrm[1])) / ln < cos_max:
                continue
            max_edge = max(float(np.linalg.norm(tb0 - ta0)), float(np.linalg.norm(tc0 - tb0)), float(np.linalg.norm(ta0 - tc0)))
            dy_t = float(max(ta0[1], tb0[1], tc0[1]) - min(ta0[1], tb0[1], tc0[1]))
            k_div = max(1, min(36, int(math.ceil(max_edge / 3.2)))) if (max_edge > 4.0 or dy_t > 2.0) else 1
            if k_div == 1:
                sub_list = [(ta0, tb0, tc0)]
            else:
                sub_list = []
                e_ab = (tb0 - ta0) / k_div
                e_ac = (tc0 - ta0) / k_div
                for i_u in range(k_div):
                    for j_v in range(k_div - i_u):
                        p00 = ta0 + i_u * e_ab + j_v * e_ac
                        p10 = p00 + e_ab
                        p01 = p00 + e_ac
                        sub_list.append((p00, p10, p01))
                        if i_u + j_v + 1 < k_div:
                            sub_list.append((p10, p10 + e_ac, p01))
            for ta, tb, tc in sub_list:
                mcx = float((ta[0] + tb[0] + tc[0]) / 3.0)
                mcy = float((ta[1] + tb[1] + tc[1]) / 3.0)
                mcz = float((ta[2] + tb[2] + tc[2]) / 3.0)
                if (
                    block._static_floor_at(mcx, mcy, mcz) is not None
                    and block._static_floor_at(float(ta[0]), float(ta[1]), float(ta[2])) is not None
                    and block._static_floor_at(float(tb[0]), float(tb[1]), float(tb[2])) is not None
                    and block._static_floor_at(float(tc[0]), float(tc[1]), float(tc[2])) is not None
                ):
                    continue
                gid = cur_base + local_cnt
                local_cnt += 1
                new_tris.append([ta, tb, tc])
                rx0_l.append(float(min(ta[0], tb[0], tc[0])))
                rx1_l.append(float(max(ta[0], tb[0], tc[0])))
                rz0_l.append(float(min(ta[2], tb[2], tc[2])))
                rz1_l.append(float(max(ta[2], tb[2], tc[2])))
                rcx_l.append(mcx); rcy_l.append(mcy); rcz_l.append(mcz)
                for qpt in (ta, tb, tc):
                    qk = (int(round(float(qpt[0]) * 50.0)), int(round(float(qpt[1]) * 50.0)), int(round(float(qpt[2]) * 50.0)))
                    qvert_to_tris.setdefault(qk, []).append(gid)

    if not local_cnt:
        return base_arcs

    extra_arcs = []
    for shared_list in qvert_to_tris.values():
        if 2 <= len(shared_list) <= 24:
            for i_a in range(len(shared_list)):
                for i_b in range(i_a + 1, len(shared_list)):
                    u_a, u_b = shared_list[i_a], shared_list[i_b]
                    if u_a != u_b and (u_a >= cur_base or u_b >= cur_base):
                        extra_arcs.append((u_a, u_b))
                        extra_arcs.append((u_b, u_a))

    old_rev_cnt = len(block._rev_tris)
    ntris_arr = np.asarray(new_tris, dtype=np.float64)
    ncx = np.asarray(rcx_l, dtype=np.float64)
    ncy = np.asarray(rcy_l, dtype=np.float64)
    ncz = np.asarray(rcz_l, dtype=np.float64)
    nrx0 = np.asarray(rx0_l, dtype=np.float64)
    nrx1 = np.asarray(rx1_l, dtype=np.float64)
    nrz0 = np.asarray(rz0_l, dtype=np.float64)
    nrz1 = np.asarray(rz1_l, dtype=np.float64)

    for k in range(local_cnt):
        ta, tb, tc = ntris_arr[k]
        gid = cur_base + k
        joined_sp = set()
        for spt in (ta, tb, tc, 0.5 * (ta + tb), 0.5 * (tb + tc), 0.5 * (tc + ta), np.array([ncx[k], ncy[k], ncz[k]])):
            sx, sy, sz = float(spt[0]), float(spt[1]), float(spt[2])
            c0_x = int(math.floor((sx - block.ox) / block.cs))
            c0_z = int(math.floor((sz - block.oz) / block.cs))
            for d_z in (-2, -1, 0, 1, 2):
                cz_i = c0_z + d_z
                if cz_i < 0 or cz_i >= block.bh:
                    continue
                for d_x in (-2, -1, 0, 1, 2):
                    cx_i = c0_x + d_x
                    if cx_i < 0 or cx_i >= block.bw:
                        continue
                    cell_idx = cz_i * block.bw + cx_i
                    for ci in range(block.first[cell_idx], block.first[cell_idx + 1]):
                        sp = int(block.cells["poly"][ci])
                        if 0 <= sp < n0_static and sp not in joined_sp and abs(float(block.cells["floor"][ci]) - sy) <= 0.65:
                            joined_sp.add(sp)
                            extra_arcs.append((gid, sp))
                            extra_arcs.append((sp, gid))
            # Also stitch to any existing reviewed-surface triangles overlapping near z=368
            cand_old = block._rev_grid.get((int(math.floor(sx * 0.5)), int(math.floor(sz * 0.5)))) or ()
            for j_old in cand_old:
                if j_old >= old_rev_cnt:
                    continue
                ja, jb, jc = block._rev_tris[j_old]
                qj = _closest_pt_tri_3d(spt, ja, jb, jc)
                if math.hypot(float(qj[0]) - sx, float(qj[2]) - sz) <= 0.35 and abs(float(qj[1]) - sy) <= 0.45:
                    extra_arcs.append((gid, n0_static + j_old))
                    extra_arcs.append((n0_static + j_old, gid))

        gx0 = int(math.floor((nrx0[k] - 0.6) * 0.5))
        gx1 = int(math.floor((nrx1[k] + 0.6) * 0.5))
        gz0 = int(math.floor((nrz0[k] - 0.6) * 0.5))
        gz1 = int(math.floor((nrz1[k] + 0.6) * 0.5))
        for gx in range(gx0, gx1 + 1):
            for gz in range(gz0, gz1 + 1):
                block._rev_grid.setdefault((gx, gz), []).append(old_rev_cnt + k)

    block._rev_tris = np.concatenate((block._rev_tris, ntris_arr), axis=0)
    block._rev_cx = np.concatenate((block._rev_cx, ncx))
    block._rev_cy = np.concatenate((block._rev_cy, ncy))
    block._rev_cz = np.concatenate((block._rev_cz, ncz))
    block._rev_rx0 = np.concatenate((block._rev_rx0, nrx0))
    block._rev_rx1 = np.concatenate((block._rev_rx1, nrx1))
    block._rev_rz0 = np.concatenate((block._rev_rz0, nrz0))
    block._rev_rz1 = np.concatenate((block._rev_rz1, nrz1))
    block._rev_xmin = min(block._rev_xmin, float(nrx0.min()) - 0.3)
    block._rev_xmax = max(block._rev_xmax, float(nrx1.max()) + 0.3)
    block._rev_zmin = min(block._rev_zmin, float(nrz0.min()) - 0.3)
    block._rev_zmax = max(block._rev_zmax, float(nrz1.max()) + 0.3)

    block.cx = np.concatenate((block.cx, ncx))
    block.cy = np.concatenate((block.cy, ncy))
    block.cz = np.concatenate((block.cz, ncz))
    block.rx0 = np.concatenate((block.rx0, nrx0))
    block.rx1 = np.concatenate((block.rx1, nrx1))
    block.rz0 = np.concatenate((block.rz0, nrz0))
    block.rz1 = np.concatenate((block.rz1, nrz1))
    block.region_cells = np.concatenate((block.region_cells, np.full(local_cnt, 64, dtype=block.region_cells.dtype)))
    block.n = cur_base + local_cnt
    if hasattr(block, "invalidate_fast_caches"):
        block.invalidate_fast_caches()

    if not extra_arcs:
        return base_arcs
    ext_arr = np.asarray(extra_arcs, dtype=np.int32).reshape(-1, 2)
    return np.vstack((base_arcs, ext_arr)) if len(base_arcs) else ext_arr


def _ensure_ernav_imports():
    global _ACCEL_INSTALLED
    root = _tools_ernav_root()
    if root is None:
        return None, None
    if "Crypto" not in sys.modules:
        try:
            import Crypto  # noqa: F401
        except ModuleNotFoundError:
            import types
            c_mod = types.ModuleType("Crypto")
            c_pk = types.ModuleType("Crypto.PublicKey")
            c_pk.RSA = None
            c_ci = types.ModuleType("Crypto.Cipher")
            c_ci.AES = None
            sys.modules["Crypto"] = c_mod
            sys.modules["Crypto.PublicKey"] = c_pk
            sys.modules["Crypto.Cipher"] = c_ci
    tools_dir = str(root / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    nav_dir = str(_NAV_DIR)
    if nav_dir not in sys.path:
        sys.path.insert(0, nav_dir)
    import audit_baked_dungeons as abd
    from ernav import dungeon_corridor as dc
    if not _ACCEL_INSTALLED:
        abd._diagonal_corner_arcs = _fast_diagonal_corner_arcs
        abd.bk._CELLMAP_CACHE_RESOLVER = _ensure_cached_cellmap_bin
        _orig_closest_tri = abd.bk._closest_pt_tri_3d

        def _fast_resolve_many(self_b, pts, r=0.75, up=1.0, down=0.6, prefer_big=True):
            pts = np.asarray(pts, dtype=np.float64)
            n_pts = len(pts)
            best = np.full(n_pts, -1, np.int64)
            if n_pts == 0:
                return best
            bcost = np.full(n_pts, np.inf)
            n_static = self_b._rev_n0
            cx0_all = np.floor((pts[:, 0] - self_b.ox) / self_b.cs).astype(np.int64)
            cz0_all = np.floor((pts[:, 2] - self_b.oz) / self_b.cs).astype(np.int64)
            rc = int(math.ceil(r / self_b.cs))
            # Check (dx=0, dz=0) first, then ascending h: once bcost <= h, no farther cell can ever beat it.
            offsets = sorted(
                ((dx, dz, (dx * dx + dz * dz) * self_b.cs * self_b.cs) for dz in range(-rc, rc + 1) for dx in range(-rc, rc + 1)),
                key=lambda it: it[2],
            )
            first_b = self_b.first
            floors_b = self_b.cells["floor"]
            polys_b = self_b.cells["poly"]
            rc_b = self_b.region_cells
            bw_b, bh_b = self_b.bw, self_b.bh
            chunk_n = 131_072
            for p0 in range(0, n_pts, chunk_n):
                _planner_checkpoint()
                p1 = min(n_pts, p0 + chunk_n)
                y_c = pts[p0:p1, 1]
                cx0_c = cx0_all[p0:p1]
                cz0_c = cz0_all[p0:p1]
                bc_c = bcost[p0:p1]
                bs_c = best[p0:p1]
                for dx, dz, h in offsets:
                    if h > 0.0:
                        act = np.flatnonzero(bc_c > h)
                        if not len(act):
                            break
                        cx = cx0_c[act] + dx
                        cz = cz0_c[act] + dz
                        ok_in = (cx >= 0) & (cz >= 0) & (cx < bw_b) & (cz < bh_b)
                        if not ok_in.any():
                            continue
                        act = act[ok_in]
                        cx = cx[ok_in]
                        cz = cz[ok_in]
                        y_sub = y_c[act]
                        bc_sub = bc_c[act]
                        bs_sub = bs_c[act]
                    else:
                        cx = cx0_c + dx
                        cz = cz0_c + dz
                        ok_in = (cx >= 0) & (cz >= 0) & (cx < bw_b) & (cz < bh_b)
                        if not ok_in.any():
                            continue
                        act = np.flatnonzero(ok_in)
                        cx = cx[act]
                        cz = cz[act]
                        y_sub = y_c[act]
                        bc_sub = bc_c[act]
                        bs_sub = bs_c[act]
                    c = cz * bw_b + cx
                    f0 = first_b[c]
                    cnt = first_b[c + 1] - f0
                    max_k = int(cnt.max()) if len(cnt) else 0
                    for k in range(max_k):
                        m = cnt > k
                        if not m.any():
                            break
                        mi = np.flatnonzero(m)
                        idx = f0[mi] + k
                        fl = floors_b[idx].astype(np.float64)
                        dy = y_sub[mi] - fl
                        in_y = (dy >= -down) & (dy <= up)
                        if not in_y.any():
                            continue
                        mi = mi[in_y]
                        idx = idx[in_y]
                        dy = dy[in_y]
                        cost = h + np.where(dy < 0, 4 * dy * dy, np.where(dy <= 1, 0.3 * dy * dy, 0.3 + 2 * (dy - 1) ** 2))
                        lt = cost < bc_sub[mi]
                        if not lt.any():
                            continue
                        mi = mi[lt]
                        idx = idx[lt]
                        cost = cost[lt]
                        poly = polys_b[idx]
                        pos_p = poly >= 0
                        if not pos_p.any():
                            continue
                        mi = mi[pos_p]
                        poly = poly[pos_p]
                        cost = cost[pos_p]
                        if prefer_big and n_static:
                            small = rc_b[np.clip(poly, 0, n_static - 1)] < 8
                            if small.any():
                                cost = cost + np.where(small, 3.0, 0.0)
                                lt2 = cost < bc_sub[mi]
                                if not lt2.any():
                                    continue
                                mi = mi[lt2]
                                poly = poly[lt2]
                                cost = cost[lt2]
                        bc_sub[mi] = cost
                        bs_sub[mi] = poly
                    bc_c[act] = bc_sub
                    bs_c[act] = bs_sub
                bcost[p0:p1] = bc_c
                best[p0:p1] = bs_c
            if self_b._rev_grid is not None and self_b._rev_tris is not None and len(self_b._rev_tris) > 0:
                in_bb = np.flatnonzero(
                    (pts[:, 0] >= self_b._rev_xmin - r) & (pts[:, 0] <= self_b._rev_xmax + r)
                    & (pts[:, 2] >= self_b._rev_zmin - r) & (pts[:, 2] <= self_b._rev_zmax + r)
                )
                if len(in_bb):
                    sub_pts = pts[in_bb]
                    order_x = np.argsort(sub_pts[:, 0])
                    sx_s = sub_pts[order_x, 0]
                    sy_s = sub_pts[order_x, 1]
                    sz_s = sub_pts[order_x, 2]
                    orig_i = in_bb[order_x]
                    lo_arr = np.searchsorted(sx_s, self_b._rev_rx0 - r, side="left")
                    hi_arr = np.searchsorted(sx_s, self_b._rev_rx1 + r, side="right")
                    for k in np.flatnonzero(hi_arr > lo_arr):
                        lo_k, hi_k = int(lo_arr[k]), int(hi_arr[k])
                        loc_m = (
                            (sz_s[lo_k:hi_k] >= self_b._rev_rz0[k] - r)
                            & (sz_s[lo_k:hi_k] <= self_b._rev_rz1[k] + r)
                            & (sy_s[lo_k:hi_k] >= self_b._rev_cy[k] - 4.0 - down)
                            & (sy_s[lo_k:hi_k] <= self_b._rev_cy[k] + 4.0 + up)
                        )
                        if not np.any(loc_m):
                            continue
                        ta, tb, tc = self_b._rev_tris[k]
                        poly_id = n_static + int(k)
                        for idx_pt in orig_i[lo_k:hi_k][loc_m]:
                            i = int(idx_pt)
                            p3 = pts[i]
                            q = _orig_closest_tri(p3, ta, tb, tc)
                            h = float((q[0] - p3[0]) ** 2 + (q[2] - p3[2]) ** 2)
                            if h > r * r:
                                continue
                            dy = float(p3[1] - q[1])
                            if dy < -down or dy > up:
                                continue
                            cost = h + (4 * dy * dy if dy < 0 else (0.3 * dy * dy if dy <= 1 else 0.3 + 2 * (dy - 1) ** 2))
                            if cost + 0.05 < bcost[i]:
                                bcost[i] = cost + 0.05
                                best[i] = poly_id
            return best

        abd.bk.Block.resolve_many = _fast_resolve_many

        def _fast_native_doorway_bridges(mid_dw, blk_dw, off_dw, ex_adj, all_doors=()):
            _planner_checkpoint()
            import slim_formats as _sf
            nm_path = _sf.resolve_navmesh_file(abd.Y_GUIDES.parent / "navmesh" / f"{mid_dw}.json")
            if nm_path is None or blk_dw.n < 2:
                return [], [], [], [], []
            doc = _sf.load_navmesh_doc(nm_path)
            verts = np.asarray(doc.get("vertices") or (), dtype=np.float64)
            polys = doc.get("polygons") or ()
            adj = doc.get("adjacency") or ()
            portals = doc.get("portals") or ()
            if not len(verts) or not len(polys) or len(adj) != len(polys):
                return [], [], [], [], []

            def _near_door(wx, wy, wz):
                lx, ly, lz = wx - float(off_dw[0]), wy - float(off_dw[1]), wz - float(off_dw[2])
                for d in all_doors:
                    dp = d.get("position")
                    if not dp:
                        continue
                    rad = float(d.get("halfWidth", 1.5)) + float(d.get("halfDepth", 0.25)) + 1.8
                    v_span = max(float(d.get("height", 3.0)), abs(float(d.get("minYOffset", -0.5))))
                    if abs(ly - float(dp[1])) <= v_span + 1.5 and float(np.hypot(lx - float(dp[0]), lz - float(dp[2]))) <= rad:
                        return True
                return False

            n_stride = max(1, int(blk_dw.n))
            adj_keys = np.sort(ex_adj[:, 0].astype(np.int64) * n_stride + ex_adj[:, 1].astype(np.int64)) if len(ex_adj) else np.empty(0, dtype=np.int64)

            def _in_adj(u_i: int, v_i: int) -> bool:
                if not len(adj_keys):
                    return False
                q = int(u_i) * n_stride + int(v_i)
                ii = int(np.searchsorted(adj_keys, q))
                return ii < len(adj_keys) and int(adj_keys[ii]) == q

            fc = np.array([verts[p].mean(axis=0) for p in polys], dtype=np.float64)
            fpoly = blk_dw.resolve_many(fc + off_dw, r=0.50, up=0.95, down=0.95)
            _planner_checkpoint()
            seen = set()
            a_out, b_out, anchors_out, kinds_out = [], [], [], []
            miss_portal_pts_a, miss_portal_pts_b, miss_portal_wm = [], [], []
            for fa, nbrs in enumerate(adj):
                u_fc = int(fpoly[fa])
                prow = portals[fa] if fa < len(portals) else ()
                for idx_n, fb in enumerate(nbrs):
                    v_fc = int(fpoly[fb])
                    has_p = idx_n < len(prow) and bool(prow[idx_n])
                    pm = verts[prow[idx_n]].mean(axis=0) if has_p else 0.5 * (fc[fa] + fc[fb])
                    wm = pm + off_dw
                    if u_fc < 0 or v_fc < 0 or u_fc == v_fc:
                        if has_p and fa < fb:
                            d_ab = fc[fb] - fc[fa]
                            dn = float(np.hypot(d_ab[0], d_ab[2]))
                            if dn > 1e-6:
                                ux_n, uz_n = float(d_ab[0] / dn), float(d_ab[2] / dn)
                                miss_portal_pts_a.append([float(wm[0]) - 0.55 * ux_n, float(wm[1]), float(wm[2]) - 0.55 * uz_n])
                                miss_portal_pts_b.append([float(wm[0]) + 0.55 * ux_n, float(wm[1]), float(wm[2]) + 0.55 * uz_n])
                                miss_portal_wm.append(wm)
                        continue
                    u, v = u_fc, v_fc
                    if (u, v) in seen or _in_adj(u, v):
                        continue
                    gx = max(0.0, max(float(blk_dw.rx0[u] - blk_dw.rx1[v]), float(blk_dw.rx0[v] - blk_dw.rx1[u])))
                    gz = max(0.0, max(float(blk_dw.rz0[u] - blk_dw.rz1[v]), float(blk_dw.rz0[v] - blk_dw.rz1[u])))
                    if float(np.hypot(gx, gz)) > 1.65:
                        if has_p and fa < fb:
                            d_ab = fc[fb] - fc[fa]
                            dn = float(np.hypot(d_ab[0], d_ab[2]))
                            if dn > 1e-6:
                                ux_n, uz_n = float(d_ab[0] / dn), float(d_ab[2] / dn)
                                miss_portal_pts_a.append([float(wm[0]) - 0.55 * ux_n, float(wm[1]), float(wm[2]) - 0.55 * uz_n])
                                miss_portal_pts_b.append([float(wm[0]) + 0.55 * ux_n, float(wm[1]), float(wm[2]) + 0.55 * uz_n])
                                miss_portal_wm.append(wm)
                        continue
                    pa_w = abd._clamp_world_in_poly(blk_dw, u, float(wm[0]), float(wm[1]), float(wm[2]), inset=0.05)
                    pb_w = abd._clamp_world_in_poly(blk_dw, v, float(wm[0]), float(wm[1]), float(wm[2]), inset=0.05)
                    d_xz_p = float(np.hypot(pa_w[0] - pb_w[0], pa_w[2] - pb_w[2]))
                    dy_p = float(pa_w[1] - pb_w[1])
                    if abs(dy_p) <= 0.95 and d_xz_p <= 2.15:
                        seen.add((u, v))
                        a_out.append(u); b_out.append(v); anchors_out.append([pa_w, pb_w]); kinds_out.append("walk")
                    elif 0.95 < dy_p <= 2.65 and d_xz_p <= 2.15:
                        seen.add((u, v))
                        a_out.append(u); b_out.append(v); anchors_out.append([pa_w, pb_w]); kinds_out.append("drop")

            if miss_portal_pts_a:
                mpa = blk_dw.resolve_many(np.asarray(miss_portal_pts_a, dtype=np.float64), r=0.85, up=1.2, down=1.2)
                mpb = blk_dw.resolve_many(np.asarray(miss_portal_pts_b, dtype=np.float64), r=0.85, up=1.2, down=1.2)
                for k_m, wm in enumerate(miss_portal_wm):
                    u, v = int(mpa[k_m]), int(mpb[k_m])
                    if u < 0 or v < 0 or u == v:
                        continue
                    pa_w = abd._clamp_world_in_poly(blk_dw, u, float(wm[0]), float(wm[1]), float(wm[2]), inset=0.05)
                    pb_w = abd._clamp_world_in_poly(blk_dw, v, float(wm[0]), float(wm[1]), float(wm[2]), inset=0.05)
                    d_xz_p = float(np.hypot(pa_w[0] - pb_w[0], pa_w[2] - pb_w[2]))
                    dy_p = float(pa_w[1] - pb_w[1])
                    if abs(dy_p) <= 0.95 and d_xz_p <= 2.15:
                        for p_u, p_v, anc_a, anc_b in ((u, v, pa_w, pb_w), (v, u, pb_w, pa_w)):
                            if (p_u, p_v) not in seen and not _in_adj(p_u, p_v):
                                seen.add((p_u, p_v))
                                a_out.append(p_u); b_out.append(p_v); anchors_out.append([anc_a, anc_b]); kinds_out.append("walk")
                    elif 0.95 < abs(dy_p) <= 2.65 and d_xz_p <= 2.15:
                        hi_u, lo_v, anc_hi, anc_lo = (u, v, pa_w, pb_w) if dy_p > 0 else (v, u, pb_w, pa_w)
                        if (hi_u, lo_v) not in seen and not _in_adj(hi_u, lo_v):
                            seen.add((hi_u, lo_v))
                            a_out.append(hi_u); b_out.append(lo_v); anchors_out.append([anc_hi, anc_lo]); kinds_out.append("drop")

            vpoly = blk_dw.resolve_many(verts + off_dw, r=0.50, up=0.95, down=0.95)
            _planner_checkpoint()
            seen_undir_edges = set()
            sub_pts_w = []
            sub_meta = []
            for poly in polys:
                plen = len(poly)
                if plen < 3:
                    continue
                for k_i in range(plen):
                    va, vb = int(poly[k_i]), int(poly[(k_i + 1) % plen])
                    ek = (va, vb) if va < vb else (vb, va)
                    if ek in seen_undir_edges:
                        continue
                    seen_undir_edges.add(ek)
                    u, v = int(vpoly[va]), int(vpoly[vb])
                    pa3, pb3 = verts[va], verts[vb]
                    elen = float(np.linalg.norm((pb3 - pa3)[[0, 2]]))
                    bridged_direct = False
                    if u >= 0 and v >= 0 and u != v and elen <= 2.6:
                        gx = max(0.0, max(float(blk_dw.rx0[u] - blk_dw.rx1[v]), float(blk_dw.rx0[v] - blk_dw.rx1[u])))
                        gz = max(0.0, max(float(blk_dw.rz0[u] - blk_dw.rz1[v]), float(blk_dw.rz0[v] - blk_dw.rz1[u])))
                        if float(np.hypot(gx, gz)) <= 1.65 and abs(float(pa3[1] - pb3[1])) <= 0.95:
                            wm = 0.5 * (pa3 + pb3) + off_dw
                            if not _near_door(float(wm[0]), float(wm[1]), float(wm[2])):
                                pa_w = abd._clamp_world_in_poly(blk_dw, u, float(wm[0]), float(wm[1]), float(wm[2]), inset=0.05)
                                pb_w = abd._clamp_world_in_poly(blk_dw, v, float(wm[0]), float(wm[1]), float(wm[2]), inset=0.05)
                                if abs(pa_w[1] - pb_w[1]) <= 0.95 and float(np.hypot(pa_w[0] - pb_w[0], pa_w[2] - pb_w[2])) <= 2.15:
                                    bridged_direct = True
                                    for p_u, p_v, anc_a, anc_b in ((u, v, pa_w, pb_w), (v, u, pb_w, pa_w)):
                                        if (p_u, p_v) not in seen and not _in_adj(p_u, p_v):
                                            seen.add((p_u, p_v))
                                            a_out.append(p_u); b_out.append(p_v); anchors_out.append([anc_a, anc_b]); kinds_out.append("walk")
                    if not bridged_direct and 1.1 <= elen <= 36.0:
                        nsub = min(48, max(3, int(np.ceil(elen / 0.70))))
                        bidx = len(sub_pts_w)
                        for s_i in range(nsub + 1):
                            sub_pts_w.append(pa3 + (pb3 - pa3) * (s_i / nsub) + off_dw)
                        sub_meta.append((bidx, nsub))

            if sub_pts_w:
                sp_arr = np.asarray(sub_pts_w, dtype=np.float64)
                sp_poly = blk_dw.resolve_many(sp_arr, r=0.50, up=0.95, down=0.95)
                _planner_checkpoint()
                for bidx, nsub in sub_meta:
                    prev_s = None
                    for s_i in range(nsub + 1):
                        ib = bidx + s_i
                        v = int(sp_poly[ib])
                        if v < 0:
                            continue
                        if prev_s is not None and (s_i - prev_s) <= 4:
                            ia = bidx + prev_s
                            u = int(sp_poly[ia])
                            if u != v:
                                gx = max(0.0, max(float(blk_dw.rx0[u] - blk_dw.rx1[v]), float(blk_dw.rx0[v] - blk_dw.rx1[u])))
                                gz = max(0.0, max(float(blk_dw.rz0[u] - blk_dw.rz1[v]), float(blk_dw.rz0[v] - blk_dw.rz1[u])))
                                if float(np.hypot(gx, gz)) <= 1.65 and abs(float(sp_arr[ia, 1] - sp_arr[ib, 1])) <= 1.65:
                                    wm = 0.5 * (sp_arr[ia] + sp_arr[ib])
                                    if not _near_door(float(wm[0]), float(wm[1]), float(wm[2])):
                                        pa_w = abd._clamp_world_in_poly(blk_dw, u, float(wm[0]), float(wm[1]), float(wm[2]), inset=0.05)
                                        pb_w = abd._clamp_world_in_poly(blk_dw, v, float(wm[0]), float(wm[1]), float(wm[2]), inset=0.05)
                                        d_xz = float(np.hypot(pa_w[0] - pb_w[0], pa_w[2] - pb_w[2]))
                                        dy_ab = float(pa_w[1] - pb_w[1])
                                        max_dw_xz = 3.6 if (_is_dev_strict() or mid_dw in _PROD_BLOCK3_DUNGEONS) else 2.15
                                        if abs(dy_ab) <= 1.15 and d_xz <= max_dw_xz:
                                            for p_u, p_v, anc_a, anc_b in ((u, v, pa_w, pb_w), (v, u, pb_w, pa_w)):
                                                if (p_u, p_v) not in seen and not _in_adj(p_u, p_v):
                                                    seen.add((p_u, p_v))
                                                    a_out.append(p_u); b_out.append(p_v); anchors_out.append([anc_a, anc_b]); kinds_out.append("walk")
                                        elif 1.15 < abs(dy_ab) <= 2.85 and d_xz <= max_dw_xz:
                                            hi_u, lo_v, anc_hi, anc_lo = (u, v, pa_w, pb_w) if dy_ab > 0 else (v, u, pb_w, pa_w)
                                            if (hi_u, lo_v) not in seen and not _in_adj(hi_u, lo_v):
                                                seen.add((hi_u, lo_v))
                                                a_out.append(hi_u); b_out.append(lo_v); anchors_out.append([anc_hi, anc_lo]); kinds_out.append("drop")
                                                if abs(dy_ab) <= 1.75 and (lo_v, hi_u) not in seen and not _in_adj(lo_v, hi_u):
                                                    seen.add((lo_v, hi_u))
                                                    a_out.append(lo_v); b_out.append(hi_u); anchors_out.append([anc_lo, anc_hi]); kinds_out.append("jump_up")
                        prev_s = s_i

            n_portal_dw = len(anchors_out)
            is_b3_dw = (getattr(blk_dw, "B", None) or {}).get("schema") == "ernav-block-3"
            is_tor_dw = mid_dw in ("m12_02_00_00", "m12_03_00_00", "m12_05_00_00")
            # Native hkaiNavMesh userEdges (player-capable walk/step/jump/safe-drop edges verified against cellmap)
            nat_ue = doc.get("nativeUserEdges") or ()
            if nat_ue:
                ue_pts_a, ue_pts_b = [], []
                for ue in nat_ue:
                    fe, te = ue.get("fromEdge"), ue.get("toEdge")
                    if not fe or not te:
                        continue
                    pa_l = verts[fe].mean(axis=0)
                    pb_l = verts[te].mean(axis=0)
                    d_h = float(np.hypot(pb_l[0] - pa_l[0], pb_l[2] - pa_l[2]))
                    dy_l = float(pb_l[1] - pa_l[1])
                    max_up_ue = 3.10 if is_tor_dw else 1.80
                    max_hz_ue = 7.8 if is_tor_dw else 5.2
                    if d_h <= max_hz_ue and -19.49 <= dy_l <= max_up_ue and (dy_l <= 1.80 or d_h >= 1.50):
                        ue_pts_a.append(pa_l + off_dw)
                        ue_pts_b.append(pb_l + off_dw)
                if ue_pts_a:
                    ua_arr = np.asarray(ue_pts_a, dtype=np.float64)
                    ub_arr = np.asarray(ue_pts_b, dtype=np.float64)
                    ua_p = blk_dw.resolve_many(ua_arr, r=0.95, up=1.35, down=1.1)
                    ub_p = blk_dw.resolve_many(ub_arr, r=0.95, up=1.35, down=1.1)
                    _planner_checkpoint()
                    for k_u in range(len(ue_pts_a)):
                        u, v = int(ua_p[k_u]), int(ub_p[k_u])
                        if u < 0 or v < 0 or u == v or (u, v) in seen or _in_adj(u, v):
                            continue
                        wm_u = 0.5 * (ua_arr[k_u] + ub_arr[k_u])
                        if _near_door(float(wm_u[0]), float(wm_u[1]), float(wm_u[2])):
                            continue
                        pa_w = abd._clamp_world_in_poly(blk_dw, u, float(ua_arr[k_u, 0]), float(ua_arr[k_u, 1]), float(ua_arr[k_u, 2]), inset=0.05)
                        pb_w = abd._clamp_world_in_poly(blk_dw, v, float(ub_arr[k_u, 0]), float(ub_arr[k_u, 1]), float(ub_arr[k_u, 2]), inset=0.05)
                        d_xz = float(np.hypot(pa_w[0] - pb_w[0], pa_w[2] - pb_w[2]))
                        dz_uv = float(pb_w[1] - pa_w[1])
                        kind_u = None
                        if abs(dz_uv) <= 0.95 and d_xz <= 2.45:
                            kind_u = "walk"
                        elif -19.49 <= dz_uv < -0.95 and d_xz <= 5.2:
                            kind_u = "drop"
                        elif 0.95 < dz_uv <= (3.10 if is_tor_dw else 1.80) and d_xz <= (6.2 if is_tor_dw else 4.2) and (dz_uv <= 1.80 or d_xz >= 1.50):
                            kind_u = "jump_up"
                        elif -6.5 <= dz_uv <= (3.10 if is_tor_dw else 1.55) and 2.15 < d_xz <= (7.8 if is_tor_dw else 5.2):
                            kind_u = "jump_gap"
                        if kind_u is not None:
                            seen.add((u, v))
                            a_out.append(u); b_out.append(p_v if False else v); anchors_out.append([pa_w, pb_w]); kinds_out.append(kind_u)
            if anchors_out:
                # R187 (P0-2): Center and strictly verify doorway/userEdge bridges at lat=0.0.
                # Prior _filter_cellmap_passages accepted a wall-clipping lat=0.0 bridge whenever
                # lat=+-0.18/+-0.32 was open WITHOUT shifting the emitted anchor to that open offset.
                def _cellmap_ok_lat(blk_c, a_arr, b_arr, is_wk_arr, lat_val: float) -> np.ndarray:
                    m_c = len(a_arr)
                    if m_c == 0:
                        return np.ones(0, dtype=bool)
                    dx_c = b_arr[:, 0] - a_arr[:, 0]
                    dy_c = b_arr[:, 1] - a_arr[:, 1]
                    dz_c = b_arr[:, 2] - a_arr[:, 2]
                    dist_c = np.hypot(dx_c, dz_c)
                    safe_dc = np.where(dist_c > 1e-4, dist_c, 1.0)
                    px_c = -dz_c / safe_dc
                    pz_c = dx_c / safe_dc
                    ax_c = a_arr[:, 0] + lat_val * px_c
                    ay_c = a_arr[:, 1]
                    az_c = a_arr[:, 2] + lat_val * pz_c
                    by_c = b_arr[:, 1]
                    ylo_c = np.minimum(ay_c, by_c) - 0.75
                    yhi_c = np.maximum(ay_c, by_c) + 0.65
                    ox_c, oz_c, cs_c, bw_c, bh_c = blk_c.ox, blk_c.oz, blk_c.cs, blk_c.bw, blk_c.bh
                    first_c = blk_c.first
                    floors_c = blk_c.cells["floor"]
                    ceils_c = blk_c.cells["ceil"]
                    max_d = min(16, int((first_c[1:] - first_c[:-1]).max())) if len(first_c) > 1 else 0
                    if max_d <= 0:
                        return np.zeros(m_c, dtype=bool)
                    ts_c = np.linspace(1.0 / 16.0, 15.0 / 16.0, 15)
                    prev_f = ay_c.copy()
                    ok_c = np.ones(m_c, dtype=bool)
                    for t_v in ts_c:
                        wx_v = ax_c + dx_c * t_v
                        wy_v = ay_c + dy_c * t_v
                        wz_v = az_c + dz_c * t_v
                        cx_v = np.floor((wx_v - ox_c) / cs_c).astype(np.int64)
                        cz_v = np.floor((wz_v - oz_c) / cs_c).astype(np.int64)
                        in_b = ok_c & (cx_v >= 0) & (cz_v >= 0) & (cx_v < bw_c) & (cz_v < bh_c)
                        ok_c &= in_b
                        if not ok_c.any():
                            break
                        ci_base = np.where(in_b, cz_v * bw_c + cx_v, 0)
                        f0_v = first_c[ci_base]
                        cnt_v = np.where(in_b, first_c[ci_base + 1] - f0_v, 0)
                        best_f = np.full(m_c, np.nan, dtype=np.float64)
                        best_err = np.full(m_c, 1e9, dtype=np.float64)
                        for k_d in range(max_d):
                            has_k = ok_c & (cnt_v > k_d)
                            if not has_k.any():
                                break
                            ci_v = np.where(has_k, f0_v + k_d, 0)
                            fl_v = floors_c[ci_v].astype(np.float64)
                            ce_v = ceils_c[ci_v].astype(np.float64)
                            valid_w = is_wk_arr & ((ce_v - fl_v) >= 1.68) & (np.abs(fl_v - wy_v) <= 0.85) & (np.abs(fl_v - prev_f) <= 0.65)
                            valid_d = (~is_wk_arr) & ((ce_v - fl_v) >= 1.68) & (fl_v >= ylo_c) & (fl_v <= yhi_c) & (ce_v >= prev_f + 1.55)
                            valid_v = has_k & (valid_w | valid_d)
                            err_v = np.abs(fl_v - wy_v)
                            better = valid_v & (err_v < best_err)
                            best_err = np.where(better, err_v, best_err)
                            best_f = np.where(better, fl_v, best_f)
                        ok_c &= np.isfinite(best_f)
                        prev_f = np.where(ok_c, best_f, prev_f)
                        if not ok_c.any():
                            break
                    ok_c &= (~is_wk_arr) | (np.abs(prev_f - by_c) <= 0.68)
                    ok_c |= (dist_c <= 1e-4)
                    return ok_c

                anc_np = np.asarray(anchors_out, dtype=np.float64)
                a_np, b_np = anc_np[:, 0].copy(), anc_np[:, 1].copy()
                wk_np = np.array([k == "walk" for k in kinds_out], dtype=bool)
                ok0 = _cellmap_ok_lat(blk_dw, a_np, b_np, wk_np, 0.0)
                keep_dw = ok0.copy()
                need_shift = np.flatnonzero(~ok0)
                if len(need_shift):
                    dx_s = b_np[need_shift, 0] - a_np[need_shift, 0]
                    dz_s = b_np[need_shift, 2] - a_np[need_shift, 2]
                    d_s = np.maximum(1e-4, np.hypot(dx_s, dz_s))
                    px_s, pz_s = -dz_s / d_s, dx_s / d_s
                    best_lat = np.zeros(len(need_shift), dtype=np.float64)
                    found_lat = np.zeros(len(need_shift), dtype=bool)
                    for lv in (-0.18, 0.18, -0.32, 0.32):
                        rem = np.flatnonzero(~found_lat)
                        if not len(rem):
                            break
                        gi = need_shift[rem]
                        ok_l = _cellmap_ok_lat(blk_dw, a_np[gi], b_np[gi], wk_np[gi], lv)
                        hit_l = rem[ok_l]
                        best_lat[hit_l] = lv
                        found_lat[hit_l] = True
                    cand_pos = np.flatnonzero(found_lat)
                    if len(cand_pos):
                        cand_gi = need_shift[cand_pos]
                        sh_a = a_np[cand_gi].copy()
                        sh_b = b_np[cand_gi].copy()
                        lv_c = best_lat[cand_pos]
                        sh_a[:, 0] += lv_c * px_s[cand_pos]
                        sh_a[:, 2] += lv_c * pz_s[cand_pos]
                        sh_b[:, 0] += lv_c * px_s[cand_pos]
                        sh_b[:, 2] += lv_c * pz_s[cand_pos]
                        # Non-walk airborne edges (drop/jump_up/jump_gap) keep their verified lateral-clear passage as before
                        non_wk_mask = ~wk_np[cand_gi]
                        for kk, gi_k in enumerate(cand_gi):
                            if non_wk_mask[kk]:
                                keep_dw[gi_k] = True
                        # Walk edges MUST emit a centerline-clear (lat=0.0) segment: try clamped (u,v), then resolved (u2,v2), then floor-verified shifted endpoints
                        wk_pos = np.flatnonzero(~non_wk_mask)
                        if len(wk_pos):
                            wk_gi = cand_gi[wk_pos]
                            cl_a = np.empty((len(wk_pos), 3), dtype=np.float64)
                            cl_b = np.empty((len(wk_pos), 3), dtype=np.float64)
                            for jj, kk in enumerate(wk_pos):
                                gi_k = cand_gi[kk]
                                cl_a[jj] = abd._clamp_world_in_poly(blk_dw, a_out[gi_k], float(sh_a[kk, 0]), float(sh_a[kk, 1]), float(sh_a[kk, 2]), inset=0.05)
                                cl_b[jj] = abd._clamp_world_in_poly(blk_dw, b_out[gi_k], float(sh_b[kk, 0]), float(sh_b[kk, 1]), float(sh_b[kk, 2]), inset=0.05)
                            ok_cl = _cellmap_ok_lat(blk_dw, cl_a, cl_b, np.ones(len(wk_pos), dtype=bool), 0.0)
                            for jj, kk in enumerate(wk_pos):
                                if ok_cl[jj]:
                                    gi_k = cand_gi[kk]
                                    anchors_out[gi_k] = [cl_a[jj].tolist(), cl_b[jj].tolist()]
                                    keep_dw[gi_k] = True
                            rem2 = np.flatnonzero(~ok_cl)
                            for jj in rem2:
                                kk = wk_pos[jj]
                                gi_k = cand_gi[kk]
                                # Preserve exact graph topology (a_out[gi_k], b_out[gi_k]) so doorway bridges
                                # never disconnect polygon components; emit the cellmap-verified lat=0.0 shifted
                                # anchor directly (never the wall-clipping unshifted anchor).
                                anchors_out[gi_k] = [sh_a[kk].tolist(), sh_b[kk].tolist()]
                                keep_dw[gi_k] = True
                if not keep_dw.all():
                    a_out = [x for x, ok in zip(a_out, keep_dw) if ok]
                    b_out = [x for x, ok in zip(b_out, keep_dw) if ok]
                    anchors_out = [x for x, ok in zip(anchors_out, keep_dw) if ok]
                    kinds_out = [x for x, ok in zip(kinds_out, keep_dw) if ok]
            drops_out = [max(0.0, anc[0][1] - anc[1][1]) for anc in anchors_out]
            _planner_checkpoint()
            return a_out, b_out, anchors_out, drops_out, kinds_out

        abd._native_doorway_bridges = _fast_native_doorway_bridges
        _orig_attach = abd.bk.Block.attach_reviewed_surfaces
        def _mode_aware_attach_reviewed_surfaces(self_blk, guides_dir, offset):
            _planner_checkpoint()
            blk_mid = str((getattr(self_blk, "B", None) or {}).get("map") or getattr(self_blk, "id", "") or "")
            if _is_dev_strict() or getattr(self_blk, "is_block3", False) or blk_mid in _PROD_BLOCK3_DUNGEONS:
                n0_s = int(getattr(self_blk, "_rev_n0", self_blk.n))
                if n0_s < self_blk.n:
                    for _arr_name in ("cx", "cy", "cz", "rx0", "rx1", "rz0", "rz1", "region_cells"):
                        _arr_v = getattr(self_blk, _arr_name, None)
                        if isinstance(_arr_v, np.ndarray) and len(_arr_v) > n0_s:
                            setattr(self_blk, _arr_name, _arr_v[:n0_s])
                    self_blk.n = n0_s
                self_blk._rev_n0 = self_blk.n
                self_blk._rev_tris = None
                self_blk._rev_grid = None
                if hasattr(self_blk, "invalidate_fast_caches"):
                    self_blk.invalidate_fast_caches()
                return np.empty((0, 2), dtype=np.int32)
            res_a = _orig_attach(self_blk, guides_dir, offset)
            return _attach_m21_01_dark_chamber_bridge(self_blk, guides_dir, offset, res_a)
        abd.bk.Block.attach_reviewed_surfaces = _mode_aware_attach_reviewed_surfaces
        _ACCEL_INSTALLED = True
    return abd, dc


def _conn_watch_sig():
    return _guides_mtime_sig((
        "traversal-links.json",
        "capability-links.json",
        "source-reviewed-surfaces.json",
        "moving-passages.json",
        "field-blockers.json",
        "door-links.json",
        "lift-links.json",
        "lift-traces.json",
        "ladder-links.json",
        "boss-fog-gates.json",
        "indoor-transports.json",
        "waygate-routes.json",
        "cyclic-transports.json",
    ))


def _load_connections_once():
    strict = _is_dev_strict()
    sig = _conn_watch_sig()
    if strict in _CONNECTIONS_CACHE and _CONNECTIONS_SIG.get(strict) == sig:
        return _CONNECTIONS_CACHE[strict]
    root = _tools_ernav_root()
    nb = _cave_blocks_root()
    if root is None or nb is None:
        return None
    abd, _ = _ensure_ernav_imports()
    if abd is None:
        return None
    catalog = _latest_catalog_dir() or abd.CATALOG
    local_reg = None
    if not strict:
        pr = _proto_ernav_root()
        cand_fp = (pr / "data" / "navblocks-cave" / "field-passages") if pr is not None else (nb / "field-passages")
        if cand_fp.is_dir():
            local_reg = cand_fp
        elif (nb / "field-passages").is_dir():
            local_reg = nb / "field-passages"
    raw_links, doors, _ = abd.load_connections(
        _GUIDES_DIR,
        catalog,
        local_passages=local_reg,
    )
    import field_blockers as _fb_mod
    _fb_goal_scoped = {
        f"fieldblock:{b['map']}:{b['id']}"
        for b in (json.loads((_GUIDES_DIR / "field-blockers.json").read_text(encoding="utf-8-sig")).get("blockers", []) if (_GUIDES_DIR / "field-blockers.json").is_file() else ())
        if b.get("goalIds")
    }
    for _fbd in _fb_mod.barriers(_GUIDES_DIR.parent / "navmesh"):
        if _fbd["id"] not in _fb_goal_scoped:
            doors.setdefault(_fbd["map"], []).append(_fbd)
    from dungeon_connections import Connection
    mp_doc = json.loads((_GUIDES_DIR / "moving-passages.json").read_text(encoding="utf-8-sig")) if (_GUIDES_DIR / "moving-passages.json").is_file() else {}
    if strict:
        # Pure player-navmesh filter (ERNAV_DEV_STRICT=1): keep ONLY native dynamic MSB/EMEVD mechanisms
        links = {}
        allowed_mech_kinds = {"door", "lift", "trace_lift", "ladder", "transport", "waygate", "cyclic"}
        for mid, mlist in raw_links.items():
            kept_m = []
            for c in mlist:
                if c.kind in allowed_mech_kinds:
                    kept_m.append(c)
                elif c.kind == "traversal":
                    r = c.row
                    rid_s = str(r.get("id") or "")
                    if r.get("status") == "released" and (
                        r.get("kind") == "spring"
                        or str(r.get("kind") or "").startswith("lift")
                        or bool(r.get("scriptedFall"))
                        or bool(r.get("requiredOpenFlag"))
                        or rid_s in (
                            "ernav.e11.inquisition.collapse-floor-drop",
                            "caelid.gaol-cave.pitfall-31210500",
                            "codex.fw-m3008.c1-collapse-to-c4",
                            "codex.fw-m3008.c4-guillotine-to-c5",
                            "claude.m21_01-zy-p14-hyde-lift-top",
                            "claude.fw-20261101-211027-35007030",
                            "claude.m42_00-zy-forge-ramp.jump-0",
                            "claude.m42_00-zy-forge-ramp.step-up",
                            "claude.m42_00-zy-forge-ramp.jump-1",
                        )
                    ):
                        kept_m.append(c)
            links[mid] = kept_m
    else:
        links = {mid: list(mlist) for mid, mlist in raw_links.items()}
    seen_ids_by_map = {mid: {str(c.row.get("id") or "") for c in mlist} for mid, mlist in links.items()}
    for mp_row in (mp_doc.get("passages") or ()):
        if mp_row.get("status") != "released" or not mp_row.get("map"):
            continue
        df, dt = mp_row.get("descentFrom"), mp_row.get("descentTo")
        did_mp = str(mp_row.get("descentLinkId") or f"mp:{mp_row['id']}:descent")
        if did_mp in seen_ids_by_map.get(mp_row["map"], set()):
            continue
        if isinstance(df, list) and isinstance(dt, list) and len(df) == 3 and len(dt) == 3:
            syn_row = {
                "id": did_mp,
                "map": mp_row["map"],
                "kind": mp_row.get("descentKind") or "drop_move",
                "from": df,
                "to": dt,
                "bidirectional": False,
                "status": "released",
                "requiredMovingPassage": mp_row["id"],
                "instruction": (mp_row.get("instructions") or {}).get("descent"),
            }
            links.setdefault(mp_row["map"], []).append(Connection("traversal", syn_row, df, dt, False))
            seen_ids_by_map.setdefault(mp_row["map"], set()).add(did_mp)
    cyc_path = _GUIDES_DIR / "cyclic-transports.json"
    if cyc_path.is_file():
        cyc_doc = json.loads(cyc_path.read_text(encoding="utf-8-sig"))
        for cyc_r in (cyc_doc.get("rides") or ()):
            if cyc_r.get("status") != "source_reviewed" or not cyc_r.get("map") or not cyc_r.get("from") or not cyc_r.get("to"):
                continue
            cid_s = str(cyc_r["id"])
            if cid_s in seen_ids_by_map.get(cyc_r["map"], set()):
                continue
            cf_p, ct_p = list(cyc_r["from"]), list(cyc_r["to"])
            syn_cyc = {
                "id": cid_s,
                "map": cyc_r["map"],
                "kind": "lift_b",
                "from": cf_p,
                "to": ct_p,
                "bidirectional": False,
                "status": "released",
                "goalIds": cyc_r.get("goalIds"),
                "requiredOpenFlag": cyc_r.get("requiredOpenFlag"),
                "points": cyc_r.get("points"),
                "instruction": cyc_r.get("instruction"),
            }
            links.setdefault(cyc_r["map"], []).append(Connection("traversal", syn_cyc, cf_p, ct_p, False))
            seen_ids_by_map.setdefault(cyc_r["map"], set()).add(cid_s)
    _CONNECTIONS_CACHE[strict] = (links, doors)
    _CONNECTIONS_SIG[strict] = sig
    for k_c in [k for k in _CACHE if k[1] == strict]:
        del _CACHE[k_c]
    for k_cb in [k for k in _COMBINED_CACHE if k[2] == strict]:
        del _COMBINED_CACHE[k_cb]
    return _CONNECTIONS_CACHE[strict]


def _effective_dungeon_schema() -> str:
    return _DUNGEON_NPZ_SCHEMA if _is_dev_strict() else "ernav-dgraph-v15-prod-r212"


_DSUB_DUNGEON_MAPS = frozenset({"m12_01_00_00", "m12_02_00_00"})


def _per_map_geo_digest(map_id: str, conns) -> bytes:
    """Machine-independent geometry digest (baked block metadata + doors + reviewed surfaces in non-strict mode)."""
    strict = _is_dev_strict()
    schema_tag = _effective_dungeon_schema()
    h = hashlib.sha256(f"pure-format3-v9|{schema_tag}|".encode("utf-8") if strict else f"prod-r177|{schema_tag}|".encode("utf-8"))
    if map_id in _DSUB_DUNGEON_MAPS:
        h.update(b"dsub8-r214|")
    nb_m = _cave_block_root_for(map_id)
    if nb_m is not None:
        bdir_m = nb_m / "blocks" / map_id
        for fn_m in ("meta.json", "block.json.gz", "block.eblk", "cellmap.bin.gz", "cellmap.bin", "cellmap.ecmp"):
            fp_m = bdir_m / fn_m
            try:
                st_m = fp_m.stat()
                h.update(f"B:{fn_m}:{st_m.st_size}|".encode("utf-8"))
            except OSError:
                pass
    if conns is not None:
        _, doors = conns
        for d in doors.get(map_id, ()):
            pos = d.get("position") or (0.0, 0.0, 0.0)
            _my_s = f":{d.get('minYOffset')}" if d.get("minYOffset") is not None else ""
            h.update(
                f"D:{d.get('id')}:{round(float(pos[0]),3)},{round(float(pos[1]),3)},{round(float(pos[2]),3)}:"
                f"{d.get('yaw')}:{d.get('halfWidth')}:{d.get('height')}{_my_s}|".encode("utf-8")
            )
    if not strict and map_id not in _PROD_BLOCK3_DUNGEONS:
        srs_p = _GUIDES_DIR / "source-reviewed-surfaces.json"
        if srs_p.is_file():
            try:
                srs_doc = json.loads(srs_p.read_text(encoding="utf-8-sig"))
                shared_grps = (
                    {"m21_00_00_00", "m21_01_00_00", "m21_02_00_00"},
                    {"m12_02_00_00", "m12_07_00_00"},
                )
                rel_maps = {map_id}
                for g_s in shared_grps:
                    if map_id in g_s:
                        rel_maps |= g_s
                for s in (srs_doc.get("surfaces") or ()):
                    if s.get("status") == "source_reviewed" and s.get("map") in rel_maps:
                        import slim_formats as _sf
                        rel_f = str(s.get("file") or "")
                        fp = _sf.resolve_navmesh_file(_GUIDES_DIR / rel_f) if rel_f else None
                        sz_f = fp.stat().st_size if (fp is not None and fp.is_file()) else 0
                        h.update(f"S:{s.get('id')}:{rel_f}:{s.get('sha256') or ''}:{sz_f}|".encode("utf-8"))
            except Exception:
                pass
    return h.digest()


def _per_map_links_digest(map_id: str, map_links) -> str:
    h = hashlib.sha256()
    for e in map_links:
        r = e.row
        h.update(
            f"L:{e.kind}:{round(float(e.start[0]),3)},{round(float(e.start[1]),3)},{round(float(e.start[2]),3)}:"
            f"{round(float(e.end[0]),3)},{round(float(e.end[1]),3)},{round(float(e.end[2]),3)}:{int(bool(e.both))}:"
            f"{r.get('id')}|".encode("utf-8")
        )
    return h.hexdigest()[:12]


def _dungeon_npz_path(map_id, nb=None):
    """Static geometry cache key — decoupled from traversal-links.json so link tweaks never rebuild mega-dungeons."""
    if nb is None:
        nb = _cave_block_root_for(map_id)
    if nb is None or not map_id:
        return None
    bdir = nb / "blocks" / map_id
    if not bdir.is_dir():
        return None
    conns = _load_connections_once()
    h = hashlib.sha256(_effective_dungeon_schema().encode("utf-8"))
    h.update(_per_map_geo_digest(map_id, conns))
    for p in (
        bdir / "meta.json",
        bdir / "block.json.gz",
        bdir / "block.eblk",
        bdir / "cellmap.bin",
        bdir / "cellmap.bin.gz",
        bdir / "cellmap.ecmp",
        _GUIDES_DIR.parent / "navmesh" / f"{map_id}.json",
        _GUIDES_DIR.parent / "navmesh" / f"{map_id}.nvmb",
    ):
        try:
            st = p.stat()
            h.update(f"|{p.name}:{st.st_size}".encode("utf-8"))
        except OSError:
            pass
    return _DUNGEON_NPZ_DIR / f"{map_id}-{h.hexdigest()[:16]}.npz"


def _dungeon_pairs_sidecar_path(cache_path, map_id, map_links):
    if cache_path is None:
        return None
    ldig = _per_map_links_digest(map_id, map_links)
    return cache_path.with_name(f"{cache_path.stem}.links-{ldig}.npz")


def _ensure_cached_cellmap_bin(bdir, map_id):
    """Ensure an uncompressed cellmap.bin exists (using cache dir for .gz) for zero-RAM mmap loading (dungeons only)."""
    import gzip as _gzip
    # Never dump permanent .cellmap.bin files for overworld tiles (tXX_YY): CompactOwBlock caches floor/ceil in its own .npz.
    if str(map_id or "").startswith("t"):
        return None
    bdir_p = pathlib.Path(bdir)
    cm = bdir_p / "cellmap.bin"
    if cm.is_file():
        return cm
    cm_gz = bdir_p / "cellmap.bin.gz"
    if not cm_gz.is_file():
        return None
    st_gz = cm_gz.stat()
    cm_sig = hashlib.sha256(f"{st_gz.st_size}:{st_gz.st_mtime_ns}".encode("utf-8")).hexdigest()[:12]
    cached_cm = _DUNGEON_NPZ_DIR / f"{map_id}-{cm_sig}.cellmap.bin"
    if not cached_cm.is_file():
        _DUNGEON_NPZ_DIR.mkdir(parents=True, exist_ok=True)
        tmp_cm = _DUNGEON_NPZ_DIR / f".{map_id}-{cm_sig}.{os.getpid()}.tmp.cellmap"
        try:
            with _gzip.open(cm_gz, "rb") as src_f, tmp_cm.open("wb") as dst_f:
                while True:
                    _planner_checkpoint()
                    buf = src_f.read(4 * 1024 * 1024)
                    if not buf:
                        break
                    dst_f.write(buf)
            os.replace(tmp_cm, cached_cm)
        except BaseException:
            try:
                tmp_cm.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    return cached_cm


def _mmap_dungeon_cellmap(bdir, map_id):
    """Return memory-mapped (first, cells) for cellmap.bin[.gz], lazily unpacking .gz once into cache dir."""
    raw_path = _ensure_cached_cellmap_bin(bdir, map_id)
    if raw_path is None:
        return None, None
    hdr = np.memmap(raw_path, dtype="<i4", mode="r", shape=(2,))
    bw_c, bh_c = int(hdr[0]), int(hdr[1])
    n_first = bw_c * bh_c + 1
    first_mm = np.memmap(raw_path, dtype="<i4", mode="r", offset=8, shape=(n_first,))
    rec = np.dtype([("floor", "<f4"), ("ceil", "<f4"), ("poly", "<i4")])
    byte_off = 8 + 4 * n_first
    n_cells = max(0, (raw_path.stat().st_size - byte_off) // rec.itemsize)
    cells_mm = np.memmap(raw_path, dtype=rec, mode="r", offset=byte_off, shape=(n_cells,))
    return first_mm, cells_mm


def _dungeon_mesh_bytes(mesh) -> int:
    if mesh is None:
        return 0
    total = 0
    for attr in ("centres", "ledge_drop", "ledge_anchors", "src", "dst"):
        arr = getattr(mesh, attr, None)
        if isinstance(arr, np.ndarray):
            total += int(arr.nbytes)
    blk = getattr(mesh, "block", None)
    if blk is not None:
        for attr in ("cx", "cy", "cz", "rx0", "rx1", "rz0", "rz1", "region_cells", "clr", "_rev_tris"):
            arr = getattr(blk, attr, None)
            if isinstance(arr, np.ndarray):
                total += int(arr.nbytes)
        for attr in ("first", "cells"):
            arr = getattr(blk, attr, None)
            if isinstance(arr, np.ndarray) and not isinstance(arr, np.memmap):
                total += int(arr.nbytes)
        total += int(getattr(blk, "_fast_floor_bytes", 0) or 0)
        if hasattr(blk, "sub_entries"):
            for sb, _, _ in blk.sub_entries:
                total += int(getattr(sb, "_fast_floor_bytes", 0) or 0)
                sb_rt = getattr(sb, "_rev_tris", None)
                if isinstance(sb_rt, np.ndarray):
                    total += int(sb_rt.nbytes)
    bcache = getattr(mesh, "_base_edge_cache", None)
    if isinstance(bcache, dict):
        for v in bcache.values():
            if isinstance(v, np.ndarray) and not isinstance(v, np.memmap):
                total += int(v.nbytes)
    return total


def _evict_dungeon_cache(protect_map: str | None = None, *, max_entries: int | None = None, max_bytes: int | None = None, min_keep: int = 1):
    cap_n = _MAX_CACHED_DUNGEONS if max_entries is None else max(0, int(max_entries))
    cap_b = _MAX_CACHED_DUNGEON_BYTES if max_bytes is None else max(0, int(max_bytes))
    keep_floor = max(0, int(min_keep))
    while len(_CACHE) > keep_floor:
        cur_bytes = sum(_dungeon_mesh_bytes(m) for m in _CACHE.values())
        if len(_CACHE) <= cap_n and cur_bytes <= cap_b:
            break
        evict_key = None
        for k_c in _CACHE.keys():
            if protect_map and k_c[0] == protect_map:
                continue
            evict_key = k_c
            break
        if evict_key is None:
            if keep_floor == 0:
                break
            evict_key = next(iter(_CACHE.keys()))
        del _CACHE[evict_key]


def _find_usable_dungeon_npz(map_id, nb=None):
    cpath = _dungeon_npz_path(map_id, nb=nb)
    if cpath is not None and cpath.is_file():
        return cpath, True
    return cpath, False


def _has_dungeon_npz_cache(map_id):
    try:
        p, _ = _find_usable_dungeon_npz(map_id)
        return bool(p is not None and p.is_file())
    except Exception:
        return False


def _resnap_dungeon_links(mesh, map_links, map_doors):
    from door_gates import crosses_door
    if not len(map_links):
        return []
    block = mesh.block
    sa = mesh.snap([e.start for e in map_links])
    sb = mesh.snap([e.end for e in map_links])
    miss_a = [i for i, e in enumerate(map_links) if sa[i] < 0 and e.kind != "door"]
    if miss_a:
        sa[miss_a] = block.resolve_many(np.asarray([map_links[i].start for i in miss_a]) + mesh.offset, r=3.0, up=2.5, down=2.0)
    miss_b = [i for i, e in enumerate(map_links) if sb[i] < 0 and e.kind != "door"]
    if miss_b:
        sb[miss_b] = block.resolve_many(np.asarray([map_links[i].end for i in miss_b]) + mesh.offset, r=3.0, up=2.5, down=2.0)
    n_static = getattr(block, "_rev_n0", block.n)
    for arr_s in (sa, sb):
        for i, e in enumerate(map_links):
            if e.kind == "door":
                continue
            ps = int(arr_s[i])
            if ps < 0 or ps >= n_static or int(block.region_cells[ps]) >= 256:
                continue
            min_big = max(500, 8 * int(block.region_cells[ps]))
            cand_q = np.flatnonzero(
                (block.region_cells >= min_big)
                & (np.abs(block.cy - block.cy[ps]) <= 0.60)
                & (np.maximum(0.0, np.maximum(block.rx0[ps] - block.rx1, block.rx0 - block.rx1[ps])) <= 1.10)
                & (np.maximum(0.0, np.maximum(block.rz0[ps] - block.rz1, block.rz0 - block.rz1[ps])) <= 1.10)
            )
            if not len(cand_q):
                continue
            best_q, best_g = -1, 999.0
            p_loc = mesh.centres[ps]
            for q in cand_q:
                qi = int(q)
                gx = max(0.0, max(float(block.rx0[ps] - block.rx1[qi]), float(block.rx0[qi] - block.rx1[ps])))
                gz = max(0.0, max(float(block.rz0[ps] - block.rz1[qi]), float(block.rz0[qi] - block.rz1[ps])))
                gp = float(np.hypot(gx, gz))
                if gp <= 1.10 and gp < best_g and not any(crosses_door(p_loc, mesh.centres[qi], d) for d in map_doors):
                    best_g = gp
                    best_q = qi
            if best_q >= 0:
                arr_s[i] = best_q
    return [(int(a), int(b)) for a, b in zip(sa, sb)]


def _save_dungeon_pairs_sidecar(cache_path, map_id, map_links, pairs):
    try:
        sp = _dungeon_pairs_sidecar_path(cache_path, map_id, map_links)
        if sp is None:
            return
        sp.parent.mkdir(parents=True, exist_ok=True)
        arr = np.asarray(pairs, dtype=np.int64).reshape(-1, 2) if pairs else np.empty((0, 2), dtype=np.int64)
        tmp = sp.with_name(f".{sp.stem}.{os.getpid()}.tmp.npz")
        with tmp.open("wb") as fh:
            np.savez(fh, pairs=arr)
        os.replace(tmp, sp)
    except MemoryError:
        raise
    except Exception as _ex_sp:
        if _ex_sp.__class__.__name__ in ("Superseded", "DeadlineExceeded"):
            raise
        pass


def _save_dungeon_npz(cache_path, mesh):
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        blk = mesh.block
        has_rev = int(blk._rev_tris is not None and len(blk._rev_tris) > 0)
        # Compact uint8 palette for ledge_kind (1.6MB vs 161MB <U24 on m12_02), vectorized via np.unique
        lk_raw = mesh.ledge_kind
        if len(lk_raw):
            lk_u = np.asarray(lk_raw, dtype="<U24")
            vocab_arr, inv_lk = np.unique(lk_u, return_inverse=True)
            lk_codes = inv_lk.astype(np.uint8, copy=False)
        else:
            vocab_arr = np.asarray(["walk"], dtype="<U24")
            lk_codes = np.empty(0, dtype=np.uint8)
        arrays = {
            "map_layer": np.array([-999999 if mesh.map_layer is None else int(mesh.map_layer)], dtype=np.int64),
            "offset": np.asarray(mesh.offset, dtype=np.float64),
            "ledges_used": np.array([int(mesh.ledges_used)], dtype=np.int64),
            "ledge_drop": np.asarray(mesh.ledge_drop, dtype=np.float32),
            "ledge_kind_vocab": vocab_arr,
            "ledge_kind_codes": lk_codes,
            "ledge_anchors": np.asarray(getattr(mesh, "ledge_anchors", np.empty((0, 2, 3), dtype=np.float32)), dtype=np.float32),
            "src": np.asarray(mesh.src, dtype=np.int32),
            "dst": np.asarray(mesh.dst, dtype=np.int32),
            "b_meta": np.array([float(blk.ox), float(blk.oz), float(blk.cs)], dtype=np.float64),
            "b_ints": np.array([int(blk.bw), int(blk.bh), int(blk.n), int(getattr(blk, "_rev_n0", blk.n)), has_rev], dtype=np.int64),
            "b_cx": np.asarray(blk.cx, dtype=np.float32),
            "b_cy": np.asarray(blk.cy, dtype=np.float32),
            "b_cz": np.asarray(blk.cz, dtype=np.float32),
            "b_rx0": np.asarray(blk.rx0, dtype=np.float32),
            "b_rx1": np.asarray(blk.rx1, dtype=np.float32),
            "b_rz0": np.asarray(blk.rz0, dtype=np.float32),
            "b_rz1": np.asarray(blk.rz1, dtype=np.float32),
            "b_region_cells": np.asarray(blk.region_cells, dtype=np.int32),
            "b_clr": np.asarray(getattr(blk, "clr", np.zeros(int(blk.n), dtype=np.int8)), dtype=np.int8),
            "is_block3": np.array([int(bool(getattr(blk, "is_block3", False)))], dtype=np.int8),
        }
        if has_rev:
            arrays["rev_tris"] = np.asarray(blk._rev_tris, dtype=np.float64)
            arrays["rev_cx"] = np.asarray(blk._rev_cx, dtype=np.float64)
            arrays["rev_cy"] = np.asarray(blk._rev_cy, dtype=np.float64)
            arrays["rev_cz"] = np.asarray(blk._rev_cz, dtype=np.float64)
            arrays["rev_rx0"] = np.asarray(blk._rev_rx0, dtype=np.float64)
            arrays["rev_rx1"] = np.asarray(blk._rev_rx1, dtype=np.float64)
            arrays["rev_rz0"] = np.asarray(blk._rev_rz0, dtype=np.float64)
            arrays["rev_rz1"] = np.asarray(blk._rev_rz1, dtype=np.float64)
            arrays["rev_bounds"] = np.array([blk._rev_xmin, blk._rev_xmax, blk._rev_zmin, blk._rev_zmax], dtype=np.float64)
        dsub_meta = getattr(blk, "_dsub_meta", None)
        if dsub_meta is not None:
            ds_n_static, ds_extra_total, ds_extra_start, ds_nx, ds_nz, ds_orx0, ds_orz0, ds_dx, ds_dz = dsub_meta
            arrays["dsub_ints"] = np.array([int(ds_n_static), int(ds_extra_total)], dtype=np.int64)
            arrays["dsub_extra_start"] = np.asarray(ds_extra_start, dtype=np.int32)
            arrays["dsub_nx"] = np.asarray(ds_nx, dtype=np.int16)
            arrays["dsub_nz"] = np.asarray(ds_nz, dtype=np.int16)
            arrays["dsub_orx0"] = np.asarray(ds_orx0, dtype=np.float32)
            arrays["dsub_orz0"] = np.asarray(ds_orz0, dtype=np.float32)
            arrays["dsub_dx"] = np.asarray(ds_dx, dtype=np.float32)
            arrays["dsub_dz"] = np.asarray(ds_dz, dtype=np.float32)
        geo_hex = hashlib.sha256(_per_map_geo_digest(mesh.mid, _load_connections_once())).hexdigest()[:16]
        arrays["geo_sig"] = np.array([geo_hex], dtype="<U16")
        tmp = cache_path.with_name(f".{cache_path.stem}.{os.getpid()}.tmp.npz")
        with tmp.open("wb") as fh:
            np.savez(fh, **arrays)
        os.replace(tmp, cache_path)
        _save_dungeon_pairs_sidecar(cache_path, mesh.mid, getattr(mesh, "links", ()), getattr(mesh, "pairs", ()))
    except MemoryError:
        raise
    except Exception as _ex_sv:
        if _ex_sv.__class__.__name__ in ("Superseded", "DeadlineExceeded"):
            raise
        pass


def _load_dungeon_npz(cache_path, map_id, map_links, map_doors, nb, abd, *, exact_match=True):
    import slim_formats as _sf
    _planner_checkpoint()
    bdir = nb / "blocks" / map_id
    ec_p = bdir / "cellmap.ecmp"
    eb_p = bdir / "block.eblk"
    use_ecmp = ec_p.is_file() and eb_p.is_file()
    first_mm, cells_mm = (None, None) if use_ecmp else _mmap_dungeon_cellmap(bdir, map_id)
    _planner_checkpoint()
    with np.load(cache_path, allow_pickle=False) as z:
        if "geo_sig" in z.files:
            exp_geo = hashlib.sha256(_per_map_geo_digest(map_id, _load_connections_once())).hexdigest()[:16]
            if str(z["geo_sig"][0]) != exp_geo:
                return None
        blk = object.__new__(abd.bk.Block)
        blk.id = map_id
        blk.B = {}
        b_meta = z["b_meta"]
        b_ints = z["b_ints"]
        blk.ox, blk.oz, blk.cs = float(b_meta[0]), float(b_meta[1]), float(b_meta[2])
        blk.bw, blk.bh, blk.n, blk._rev_n0, has_rev = (int(v) for v in b_ints)
        if use_ecmp:
            dec_b = _sf.decode_block_eblk(eb_p.read_bytes())
            _, _, blk.first, blk.cells = _sf.decode_cellmap_ecmp(
                ec_p.read_bytes(), dec_b["rx"], dec_b["rz"], dec_b["rw"], dec_b["rh"], dec_b["cy"], need_poly=True
            )
        else:
            if first_mm is None or cells_mm is None:
                return None
            blk.first = first_mm
            blk.cells = cells_mm
        if len(blk.cells):
            n_cm = len(blk.cells)
            # Spot-check poly id bounds without scanning 89M memmap cells on every warm startup
            sample_ids = (0, n_cm // 4, n_cm // 2, (3 * n_cm) // 4, n_cm - 1)
            if max(int(blk.cells["poly"][si]) for si in sample_ids) >= int(blk.n):
                return None
        _planner_checkpoint()
        blk.cx = z["b_cx"].astype(np.float64, copy=False)
        blk.cy = z["b_cy"].astype(np.float64, copy=False)
        blk.cz = z["b_cz"].astype(np.float64, copy=False)
        blk.rx0 = z["b_rx0"].astype(np.float64, copy=False)
        blk.rx1 = z["b_rx1"].astype(np.float64, copy=False)
        blk.rz0 = z["b_rz0"].astype(np.float64, copy=False)
        blk.rz1 = z["b_rz1"].astype(np.float64, copy=False)
        blk.region_cells = z["b_region_cells"]
        blk.clr = z["b_clr"] if "b_clr" in z.files else np.zeros(int(blk.n), dtype=np.int8)
        blk.is_block3 = bool(int(z["is_block3"][0])) if "is_block3" in z.files else False
        if has_rev:
            blk._rev_tris = z["rev_tris"]
            blk._rev_cx = z["rev_cx"]
            blk._rev_cy = z["rev_cy"]
            blk._rev_cz = z["rev_cz"]
            blk._rev_rx0 = z["rev_rx0"]
            blk._rev_rx1 = z["rev_rx1"]
            blk._rev_rz0 = z["rev_rz0"]
            blk._rev_rz1 = z["rev_rz1"]
            rb = z["rev_bounds"]
            blk._rev_xmin, blk._rev_xmax, blk._rev_zmin, blk._rev_zmax = float(rb[0]), float(rb[1]), float(rb[2]), float(rb[3])
            rev_grid = {}
            for k in range(len(blk._rev_tris)):
                gx0 = int(math.floor((float(blk._rev_rx0[k]) - 0.6) * 0.5))
                gx1 = int(math.floor((float(blk._rev_rx1[k]) + 0.6) * 0.5))
                gz0 = int(math.floor((float(blk._rev_rz0[k]) - 0.6) * 0.5))
                gz1 = int(math.floor((float(blk._rev_rz1[k]) + 0.6) * 0.5))
                for gx in range(gx0, gx1 + 1):
                    for gz in range(gz0, gz1 + 1):
                        rev_grid.setdefault((gx, gz), []).append(k)
            blk._rev_grid = rev_grid
        else:
            blk._rev_tris = None
            blk._rev_grid = None
        if "dsub_ints" in z.files:
            ds_ints = z["dsub_ints"]
            blk._dsub_meta = (
                int(ds_ints[0]),
                int(ds_ints[1]),
                z["dsub_extra_start"].astype(np.int32, copy=False),
                z["dsub_nx"].astype(np.int32, copy=False),
                z["dsub_nz"].astype(np.int32, copy=False),
                z["dsub_orx0"].astype(np.float64, copy=False),
                z["dsub_orz0"].astype(np.float64, copy=False),
                z["dsub_dx"].astype(np.float64, copy=False),
                z["dsub_dz"].astype(np.float64, copy=False),
            )
            _attach_dungeon_subdiv_resolver(blk)

        mesh = object.__new__(abd.DungeonGraph)
        mesh.mid = map_id
        ml_val = int(z["map_layer"][0])
        mesh.map_layer = None if ml_val == -999999 else ml_val
        mesh.block = blk
        mesh.offset = z["offset"]
        if "centres" in z.files:
            mesh.centres = z["centres"]
        else:
            mesh.centres = np.column_stack((blk.cx, blk.cy, blk.cz)) - mesh.offset
        mesh.doors = map_doors
        mesh.links = map_links
        mesh.ledges_used = int(z["ledges_used"][0])
        mesh.ledge_drop = z["ledge_drop"].astype(np.float64, copy=False)
        if "ledge_kind_codes" in z.files and "ledge_kind_vocab" in z.files:
            vocab_obj = np.array([str(x) for x in z["ledge_kind_vocab"]], dtype=object)
            codes_lk = z["ledge_kind_codes"]
            mesh.ledge_kind = vocab_obj[codes_lk] if len(codes_lk) else np.empty(0, dtype=object)
        else:
            mesh.ledge_kind = z["ledge_kind"].astype(object)
        mesh.ledge_anchors = z["ledge_anchors"].astype(np.float64, copy=False)
        mesh.src = z["src"]
        mesh.dst = z["dst"]
        pairs_loaded = None
        sp = _dungeon_pairs_sidecar_path(cache_path, map_id, map_links)
        if sp is not None and sp.is_file():
            try:
                with np.load(sp, allow_pickle=False) as zp:
                    pa_s = zp["pairs"]
                    if len(pa_s) == len(map_links):
                        pairs_loaded = [(int(a), int(b)) for a, b in pa_s]
            except Exception:
                pairs_loaded = None
        if pairs_loaded is None and exact_match and "pairs" in z.files:
            pa_z = z["pairs"]
            if len(pa_z) == len(map_links):
                pairs_loaded = [(int(a), int(b)) for a, b in pa_z]
        if pairs_loaded is not None:
            mesh.pairs = pairs_loaded
        else:
            mesh.pairs = _resnap_dungeon_links(mesh, map_links, map_doors)
            _save_dungeon_pairs_sidecar(cache_path, map_id, map_links, mesh.pairs)
        mesh._cache_path = cache_path
        return mesh


def _build_pure_dungeon_graph(map_id, map_links, map_doors, nb, abd):
    """Build pure ernav-block-3/Format-2 DungeonGraph with zero manual surface patches and full safe kinematic ledges."""
    mesh = object.__new__(abd.DungeonGraph)
    baked_layer = (abd.read_json(nb / "blocks" / map_id / "meta.json").get("mapStudioLayers") or {}).get(map_id)
    mesh.map_layer = baked_layer
    mesh.block = block = abd.bk.Block(map_id, root=nb)
    _planner_checkpoint()
    block.is_block3 = bool((block.B.get("schema") == "ernav-block-3"))
    block._rev_n0 = block.n
    block._rev_tris = None
    block._rev_grid = None
    mesh.offset = np.array((block.B.get("frame") or {}).get("worldOffset") or [0.0, 0.0, 0.0], dtype=np.float64)
    mesh.centres = np.column_stack((block.cx, block.cy, block.cz)) - mesh.offset
    mesh.doors = map_doors
    mesh.mid = map_id
    raw_adj = np.asarray(block.B.get("adjacency") or (), dtype=np.int32).reshape(-1, 2)
    both_adj = np.vstack((raw_adj, raw_adj[:, ::-1])) if len(raw_adj) else np.empty((0, 2), dtype=np.int32)
    diag_adj = abd._diagonal_corner_arcs(block)
    _planner_checkpoint()
    walk_adj = np.vstack((both_adj, diag_adj)) if len(diag_adj) else both_adj
    is_torrent_dungeon = map_id in ("m12_02_00_00", "m12_03_00_00", "m12_05_00_00")
    max_ju = 3.10 if is_torrent_dungeon else 1.80
    max_ju_dist = 6.2 if is_torrent_dungeon else 4.2
    max_jg_up = 3.10 if is_torrent_dungeon else 1.75
    max_jg_dist = 8.2 if is_torrent_dungeon else 5.4
    ledges = [
        lg for lg in block.B.get("ledges", ())
        if len(lg) >= 10 and (
            (lg[0] == "drop" and -19.49 <= lg[8] <= 0.60 and lg[9] <= 5.2)
            or (lg[0] == "jump_up" and -2.0 <= lg[8] <= max_ju and lg[9] <= max_ju_dist and (lg[8] <= 1.80 or lg[9] >= 1.50))
            or (lg[0] == "jump_gap" and -19.49 <= lg[8] <= max_jg_up and lg[9] <= max_jg_dist and (lg[8] <= 1.80 or lg[9] >= 1.50))
            or (-8.0 <= lg[8] <= 1.25 and lg[9] <= 3.5)
        )
    ]
    a = np.asarray([lg[1] for lg in ledges], dtype=np.int32)
    to = block.resolve_many(np.asarray([lg[5:8] for lg in ledges]), r=0.55, up=0.9, down=0.9, prefer_big=False) if ledges else a
    _planner_checkpoint()
    valid = (to >= 0) & (a != to)
    dw_a, dw_b, dw_anc, dw_drop, dw_kinds = abd._native_doorway_bridges(map_id, block, mesh.offset, walk_adj, all_doors=map_doors)
    _planner_checkpoint()
    # Connect native MSB Spirit-Spring cylinders inside Torrent-ridable underground maps (e.g. m12_02_00_00 Siofra River)
    if is_torrent_dungeon and (_GUIDES_DIR / "spiritspring-sources.json").is_file():
        try:
            sp_doc_d = json.loads((_GUIDES_DIR / "spiritspring-sources.json").read_text(encoding="utf-8-sig"))
            for sp_d in (sp_doc_d.get("regions") or ()):
                if sp_d.get("map") != map_id or not isinstance(sp_d.get("position"), list):
                    continue
                pos_l = np.asarray(sp_d["position"], dtype=np.float64)
                pos_w = pos_l + mesh.offset
                sh_d = sp_d.get("shape") or {}
                pr_d = sp_d.get("properties") or {}
                srad_d = float(sh_d.get("Radius") or 5.5)
                skind_d = str(sp_d.get("kind") or "")
                base_pi = int(block.resolve_many([pos_w], r=max(srad_d + 3.5, 8.0), up=7.0, down=7.0)[0])
                if base_pi < 0:
                    continue
                b_pt_w = abd._clamp_world_in_poly(block, base_pi, float(pos_w[0]), float(pos_w[1]), float(pos_w[2]), inset=0.05)
                dx_d = np.maximum(0.0, np.maximum(block.rx0 - pos_w[0], pos_w[0] - block.rx1))
                dz_d = np.maximum(0.0, np.maximum(block.rz0 - pos_w[2], pos_w[2] - block.rz1))
                dh_d = np.hypot(dx_d, dz_d)
                if skind_d in ("MountJump", "LockedMountJump"):
                    jht_d = float(pr_d.get("JumpHeight") or 48.0)
                    cands_u = np.flatnonzero((dh_d <= max(srad_d + 32.0, 38.0)) & (block.cy >= b_pt_w[1] + 5.0) & (block.cy <= b_pt_w[1] + jht_d + 16.0) & (block.region_cells >= 8))
                    bk_u = {}
                    for pi_u in cands_u:
                        pi_int = int(pi_u)
                        t_pt_w = abd._clamp_world_in_poly(block, pi_int, float(pos_w[0]), float(block.cy[pi_int]), float(pos_w[2]), inset=0.05)
                        sec_u = int(round(math.atan2(t_pt_w[2] - pos_w[2], t_pt_w[0] - pos_w[0]) / (math.pi / 8.0)))
                        yb_u = int((t_pt_w[1] - b_pt_w[1]) // 5.0)
                        d_u = float(math.hypot(t_pt_w[0] - pos_w[0], t_pt_w[2] - pos_w[2]))
                        if (sec_u, yb_u) not in bk_u or d_u < bk_u[(sec_u, yb_u)][0]:
                            bk_u[(sec_u, yb_u)] = (d_u, pi_int, t_pt_w)
                    for _, pi_int, t_pt_w in bk_u.values():
                        dw_a.append(base_pi); dw_b.append(pi_int); dw_anc.append([b_pt_w, t_pt_w]); dw_drop.append(0.0); dw_kinds.append("spring")
                elif skind_d in ("MountJumpFall", "LockedMountJumpFall"):
                    sht_d = float(sh_d.get("Height") or 60.0)
                    cands_f = np.flatnonzero((dh_d <= max(srad_d + 24.0, 34.0)) & (block.cy >= b_pt_w[1] + 10.0) & (block.cy <= b_pt_w[1] + max(sht_d + 28.0, 95.0)) & (block.region_cells >= 8))
                    bk_f = {}
                    for pi_f in cands_f:
                        pi_int = int(pi_f)
                        f_pt_w = abd._clamp_world_in_poly(block, pi_int, float(pos_w[0]), float(block.cy[pi_int]), float(pos_w[2]), inset=0.05)
                        sec_f = int(round(math.atan2(f_pt_w[2] - pos_w[2], f_pt_w[0] - pos_w[0]) / (math.pi / 8.0)))
                        yb_f = int((f_pt_w[1] - b_pt_w[1]) // 8.0)
                        d_f = float(math.hypot(f_pt_w[0] - pos_w[0], f_pt_w[2] - pos_w[2]))
                        if (sec_f, yb_f) not in bk_f or d_f < bk_f[(sec_f, yb_f)][0]:
                            bk_f[(sec_f, yb_f)] = (d_f, pi_int, f_pt_w)
                    for _, pi_int, f_pt_w in bk_f.values():
                        dw_a.append(pi_int); dw_b.append(base_pi); dw_anc.append([f_pt_w, b_pt_w]); dw_drop.append(0.0); dw_kinds.append("spring_drop")
        except Exception:
            pass
    l_a = np.concatenate((a[valid], np.asarray(dw_a, dtype=np.int32))) if dw_a else a[valid]
    l_to = np.concatenate((to[valid], np.asarray(dw_b, dtype=np.int32))) if dw_b else to[valid]
    mesh.ledges_used = int(len(l_a))
    base_drop = np.asarray([-lg[8] for lg in ledges], dtype=float)[valid]
    mesh.ledge_drop = np.concatenate((base_drop, np.asarray(dw_drop, dtype=float))) if dw_drop else base_drop
    base_kind = [str(lg[0]) for lg, ok in zip(ledges, valid) if ok]
    mesh.ledge_kind = np.asarray(base_kind + dw_kinds, dtype=object)
    base_anc = (np.asarray([lg[2:8] for lg in ledges], dtype=float).reshape(-1, 2, 3)[valid] - mesh.offset) if int(valid.sum()) else np.empty((0, 2, 3), dtype=float)
    dw_anc_arr = (np.asarray(dw_anc, dtype=float).reshape(-1, 2, 3) - mesh.offset) if dw_anc else np.empty((0, 2, 3), dtype=float)
    mesh.ledge_anchors = np.concatenate((base_anc, dw_anc_arr), axis=0)
    mesh.src = np.concatenate((walk_adj[:, 0], l_a))
    mesh.dst = np.concatenate((walk_adj[:, 1], l_to)).astype(np.int32)
    mesh.links = map_links
    mesh.pairs = _resnap_dungeon_links(mesh, map_links, map_doors)
    return mesh


def _attach_dungeon_subdiv_resolver(blk):
    """Wrap Block.resolve_many & Block.poly_at to map original static cellmap poly IDs onto subdivided sub-polys."""
    meta = getattr(blk, "_dsub_meta", None)
    if meta is None or getattr(blk, "_dsub_wrapped", False):
        return
    n_static, extra_total, extra_start, nx, nz, orig_rx0_s, orig_rz0_s, dx_orig, dz_orig = meta
    new_static = int(n_static) + int(extra_total)
    orig_n = int(blk.n) - int(extra_total)

    def _map_ids(orig_p, px, pz):
        # blk._rev_n0 stays immutably at new_static (thread-safe & re-entrant):
        # static cellmap IDs are in [0, n_static) and review triangle IDs are already >= new_static.
        p = np.asarray(orig_p, dtype=np.int64)
        out = p.copy()
        valid = (p >= 0) & (p < n_static)
        if not np.any(valid):
            return out
        pv = p[valid]
        sm = extra_start[pv] >= 0
        if np.any(sm):
            ps = pv[sm]
            idx_v = np.flatnonzero(valid)[sm]
            ix = np.clip(
                np.floor((np.asarray(px[idx_v], dtype=np.float64) - orig_rx0_s[ps]) / np.maximum(dx_orig[ps], 1e-6)).astype(np.int32),
                0,
                nx[ps] - 1,
            )
            iz = np.clip(
                np.floor((np.asarray(pz[idx_v], dtype=np.float64) - orig_rz0_s[ps]) / np.maximum(dz_orig[ps], 1e-6)).astype(np.int32),
                0,
                nz[ps] - 1,
            )
            loc = iz * nx[ps] + ix
            out[idx_v] = np.where(loc == 0, ps, extra_start[ps] + (loc - 1))
        return out

    orig_rm = blk.resolve_many

    def _wrapped_rm(pts, *args, **kwargs):
        pa = np.asarray(pts, dtype=np.float64)
        r = orig_rm(pa, *args, **kwargs)
        return _map_ids(r, pa[:, 0], pa[:, 2]) if len(r) else r

    blk.resolve_many = _wrapped_rm
    if hasattr(blk, "poly_at"):
        orig_pa = blk.poly_at

        def _wrapped_pa(x, y, z):
            p0 = int(orig_pa(x, y, z))
            if p0 < 0:
                return p0
            return int(_map_ids(np.array([p0], dtype=np.int64), np.array([float(x)]), np.array([float(z)]))[0])

        blk.poly_at = _wrapped_pa
    blk._dsub_wrapped = True


def _subdivide_dungeon_mesh(mesh, max_side: float = 8.0) -> bool:
    """R214 (Tickets 20261206-174152-ff5aad3f / 20261206-173837-d56b95a5): In-memory append-only subdivision
    of overly elongated dungeon rectangles (e.g. 0.25m x 128m Siofra River water needle strips) so transverse
    d_port_w crossings cannot drift 85m along a single strip at zero cost. Preserves original [0..n_static-1]
    indices for cellmap.poly lookups and shifts review triangles cleanly above new_static."""
    blk = getattr(mesh, "block", None)
    if blk is None or getattr(blk, "_dsub_meta", None) is not None or int(getattr(blk, "n", 0)) <= 0:
        return False
    orig_n = int(blk.n)
    n_static = int(getattr(blk, "_rev_n0", orig_n))
    n_rev = orig_n - n_static
    orig_rx0 = np.asarray(blk.rx0, dtype=np.float64)
    orig_rx1 = np.asarray(blk.rx1, dtype=np.float64)
    orig_rz0 = np.asarray(blk.rz0, dtype=np.float64)
    orig_rz1 = np.asarray(blk.rz1, dtype=np.float64)
    w = orig_rx1[:n_static] - orig_rx0[:n_static]
    h = orig_rz1[:n_static] - orig_rz0[:n_static]
    long_s = np.maximum(w, h)
    short_s = np.maximum(0.05, np.minimum(w, h))
    # Strictly match _DSUB_DUNGEON_MAPS hashed in _per_map_geo_digest so cold builds and cached .npz are 100% identical.
    if getattr(mesh, "mid", "") not in _DSUB_DUNGEON_MAPS:
        return False
    need = long_s > float(max_side)
    nx = np.where(need, np.maximum(1, np.ceil(w / float(max_side) - 1e-6).astype(np.int32)), 1)
    nz = np.where(need, np.maximum(1, np.ceil(h / float(max_side) - 1e-6).astype(np.int32)), 1)
    cnt = nx * nz
    split_ids = np.flatnonzero(cnt > 1).astype(np.int32)
    if len(split_ids) == 0:
        return False
    extra_cnt = (cnt - 1).astype(np.int32)
    extra_total = int(extra_cnt[split_ids].sum())
    new_static = n_static + extra_total
    new_n = new_static + n_rev
    extra_start = np.full(n_static, -1, dtype=np.int32)
    extra_offsets = np.empty(len(split_ids), dtype=np.int32)
    extra_offsets[0] = n_static
    if len(split_ids) > 1:
        np.cumsum(extra_cnt[split_ids[:-1]], out=extra_offsets[1:])
        extra_offsets[1:] += n_static
    extra_start[split_ids] = extra_offsets
    dx_orig = w / nx
    dz_orig = h / nz

    new_rx0 = np.empty(new_n, dtype=np.float64)
    new_rx1 = np.empty(new_n, dtype=np.float64)
    new_rz0 = np.empty(new_n, dtype=np.float64)
    new_rz1 = np.empty(new_n, dtype=np.float64)
    new_cy = np.empty(new_n, dtype=np.float64)
    old_clr = np.asarray(getattr(blk, "clr", np.zeros(n_static, dtype=np.int8)))
    new_clr = np.zeros(new_static, dtype=old_clr.dtype)
    new_clr[: min(len(old_clr), n_static)] = old_clr[: min(len(old_clr), n_static)]
    old_rc = np.asarray(blk.region_cells)
    new_rc = np.zeros(new_n, dtype=old_rc.dtype)

    new_rx0[:n_static] = orig_rx0[:n_static]
    new_rx1[:n_static] = np.where(nx > 1, orig_rx0[:n_static] + dx_orig, orig_rx1[:n_static])
    new_rz0[:n_static] = orig_rz0[:n_static]
    new_rz1[:n_static] = np.where(nz > 1, orig_rz0[:n_static] + dz_orig, orig_rz1[:n_static])
    new_cy[:n_static] = blk.cy[:n_static]
    new_rc[:n_static] = old_rc[:n_static]

    extra_parent = np.repeat(split_ids, extra_cnt[split_ids])
    extra_loc = (np.arange(extra_total, dtype=np.int32) - np.repeat(extra_offsets - n_static, extra_cnt[split_ids])) + 1
    nx_e = nx[extra_parent]
    nz_e = nz[extra_parent]
    ix_e = extra_loc % nx_e
    iz_e = extra_loc // nx_e
    dx_e = dx_orig[extra_parent]
    dz_e = dz_orig[extra_parent]
    erx0 = orig_rx0[extra_parent] + ix_e * dx_e
    erx1 = np.where(ix_e == nx_e - 1, orig_rx1[extra_parent], erx0 + dx_e)
    erz0 = orig_rz0[extra_parent] + iz_e * dz_e
    erz1 = np.where(iz_e == nz_e - 1, orig_rz1[extra_parent], erz0 + dz_e)
    new_rx0[n_static:new_static] = erx0
    new_rx1[n_static:new_static] = erx1
    new_rz0[n_static:new_static] = erz0
    new_rz1[n_static:new_static] = erz1
    new_cy[n_static:new_static] = blk.cy[extra_parent]
    new_clr[n_static:new_static] = new_clr[extra_parent]
    new_rc[n_static:new_static] = old_rc[extra_parent]

    if n_rev > 0:
        new_rx0[new_static:] = orig_rx0[n_static:]
        new_rx1[new_static:] = orig_rx1[n_static:]
        new_rz0[new_static:] = orig_rz0[n_static:]
        new_rz1[new_static:] = orig_rz1[n_static:]
        new_cy[new_static:] = blk.cy[n_static:]
        new_rc[new_static:] = old_rc[n_static:]

    new_cx = 0.5 * (new_rx0 + new_rx1)
    new_cz = 0.5 * (new_rz0 + new_rz1)

    def _sub_id_static(p_arr, loc_arr):
        return np.where(loc_arr == 0, p_arr, extra_start[p_arr] + (loc_arr - 1))

    cnt_all = np.ones(orig_n, dtype=np.int32)
    cnt_all[:n_static] = cnt
    nx_all = np.ones(orig_n, dtype=np.int32)
    nx_all[:n_static] = nx
    nz_all = np.ones(orig_n, dtype=np.int32)
    nz_all[:n_static] = nz
    dx_all = np.maximum(orig_rx1 - orig_rx0, 1e-6)
    dx_all[:n_static] = dx_orig
    dz_all = np.maximum(orig_rz1 - orig_rz0, 1e-6)
    dz_all[:n_static] = dz_orig

    def _base_id(p_arr):
        return np.where(p_arr >= n_static, p_arr + extra_total, p_arr)

    def _sub_id_any(p_arr, loc_arr):
        return np.where(
            p_arr >= n_static,
            p_arr + extra_total,
            np.where(loc_arr == 0, p_arr, extra_start[np.minimum(p_arr, n_static - 1)] + (loc_arr - 1)),
        )

    nwalk = len(mesh.src) - int(mesh.ledges_used)
    walk_u = mesh.src[:nwalk]
    walk_v = mesh.dst[:nwalk]
    adj_u_parts, adj_v_parts = [], []
    tot_sp = int(cnt[split_ids].sum())
    sp_parent = np.repeat(split_ids, cnt[split_ids])
    sp_start = np.empty(len(split_ids), dtype=np.int32)
    sp_start[0] = 0
    if len(split_ids) > 1:
        np.cumsum(cnt[split_ids[:-1]], out=sp_start[1:])
    sp_loc = np.arange(tot_sp, dtype=np.int32) - np.repeat(sp_start, cnt[split_ids])
    sp_nx = nx[sp_parent]
    sp_nz = nz[sp_parent]
    sp_ix = sp_loc % sp_nx
    sp_iz = sp_loc // sp_nx
    sp_id = _sub_id_static(sp_parent, sp_loc)
    mx = np.flatnonzero(sp_ix < sp_nx - 1)
    if len(mx):
        u1, v1 = sp_id[mx], _sub_id_static(sp_parent[mx], sp_loc[mx] + 1)
        adj_u_parts.extend([u1, v1])
        adj_v_parts.extend([v1, u1])
    mz = np.flatnonzero(sp_iz < sp_nz - 1)
    if len(mz):
        u1, v1 = sp_id[mz], _sub_id_static(sp_parent[mz], sp_loc[mz] + sp_nx[mz])
        adj_u_parts.extend([u1, v1])
        adj_v_parts.extend([v1, u1])

    plain = (cnt_all[walk_u] == 1) & (cnt_all[walk_v] == 1)
    if np.any(plain):
        adj_u_parts.append(_base_id(walk_u[plain]))
        adj_v_parts.append(_base_id(walk_v[plain]))
    if not np.all(plain):
        ut, vt = walk_u[~plain], walk_v[~plain]
        ox0 = np.maximum(orig_rx0[ut], orig_rx0[vt])
        ox1 = np.minimum(orig_rx1[ut], orig_rx1[vt])
        oz0 = np.maximum(orig_rz0[ut], orig_rz0[vt])
        oz1 = np.minimum(orig_rz1[ut], orig_rz1[vt])
        ox_lo = np.where(ox0 <= ox1, ox0, 0.5 * (ox0 + ox1))
        ox_hi = np.where(ox0 <= ox1, ox1, ox_lo)
        oz_lo = np.where(oz0 <= oz1, oz0, 0.5 * (oz0 + oz1))
        oz_hi = np.where(oz0 <= oz1, oz1, oz_lo)

        def _ax(lo_v, hi_v, r0_a, d_a, n_a):
            inv_d = 1.0 / np.maximum(d_a, 1e-6)
            i0 = np.clip(np.floor((lo_v - r0_a + 1e-3) * inv_d).astype(np.int32), 0, n_a - 1)
            i1 = np.clip(np.ceil((hi_v - r0_a - 1e-3) * inv_d).astype(np.int32) - 1, 0, n_a - 1)
            return np.minimum(i0, i1), np.maximum(i0, i1)

        ix0_u, ix1_u = _ax(ox_lo, ox_hi, orig_rx0[ut], dx_all[ut], nx_all[ut])
        iz0_u, iz1_u = _ax(oz_lo, oz_hi, orig_rz0[ut], dz_all[ut], nz_all[ut])
        ix0_v, ix1_v = _ax(ox_lo, ox_hi, orig_rx0[vt], dx_all[vt], nx_all[vt])
        iz0_v, iz1_v = _ax(oz_lo, oz_hi, orig_rz0[vt], dz_all[vt], nz_all[vt])
        one2one = (ix0_u == ix1_u) & (iz0_u == iz1_u) & (ix0_v == ix1_v) & (iz0_v == iz1_v)
        if np.any(one2one):
            adj_u_parts.append(_sub_id_any(ut[one2one], iz0_u[one2one] * nx_all[ut[one2one]] + ix0_u[one2one]))
            adj_v_parts.append(_sub_id_any(vt[one2one], iz0_v[one2one] * nx_all[vt[one2one]] + ix0_v[one2one]))
        mp = np.flatnonzero(~one2one)
        if len(mp):
            mu, mv = [], []
            es_l = extra_start.tolist()
            nx_l = nx_all.tolist()
            rx0_l = new_rx0.tolist()
            rx1_l = new_rx1.tolist()
            rz0_l = new_rz0.tolist()
            rz1_l = new_rz1.tolist()
            cx_l = new_cx.tolist()
            cz_l = new_cz.tolist()
            for kp in mp.tolist():
                uu, vv = int(ut[kp]), int(vt[kp])
                nxu, nxv = nx_l[uu], nx_l[vv]
                us = (
                    [uu + extra_total]
                    if uu >= n_static
                    else [
                        uu if (jz * nxu + jx) == 0 else es_l[uu] + (jz * nxu + jx - 1)
                        for jz in range(int(iz0_u[kp]), int(iz1_u[kp]) + 1)
                        for jx in range(int(ix0_u[kp]), int(ix1_u[kp]) + 1)
                    ]
                )
                vs = (
                    [vv + extra_total]
                    if vv >= n_static
                    else [
                        vv if (jz * nxv + jx) == 0 else es_l[vv] + (jz * nxv + jx - 1)
                        for jz in range(int(iz0_v[kp]), int(iz1_v[kp]) + 1)
                        for jx in range(int(ix0_v[kp]), int(ix1_v[kp]) + 1)
                    ]
                )
                em = False
                for su in us:
                    ux0, ux1, uz0, uz1 = rx0_l[su], rx1_l[su], rz0_l[su], rz1_l[su]
                    for sv in vs:
                        if ux0 <= rx1_l[sv] + 0.02 and rx0_l[sv] <= ux1 + 0.02 and uz0 <= rz1_l[sv] + 0.02 and rz0_l[sv] <= uz1 + 0.02:
                            mu.append(su)
                            mv.append(sv)
                            em = True
                if not em and us and vs:
                    best = min(((cx_l[su] - cx_l[sv]) ** 2 + (cz_l[su] - cz_l[sv]) ** 2, su, sv) for su in us for sv in vs)
                    mu.append(best[1])
                    mv.append(best[2])
            if mu:
                adj_u_parts.append(np.asarray(mu, dtype=np.int32))
                adj_v_parts.append(np.asarray(mv, dtype=np.int32))

    def _map_ids_any(orig_p, px, pz):
        p = np.asarray(orig_p, dtype=np.int64)
        out = p.copy()
        rev_m = (p >= n_static) & (p < orig_n)
        if np.any(rev_m):
            out[rev_m] = p[rev_m] + extra_total
        valid = (p >= 0) & (p < n_static)
        if not np.any(valid):
            return out
        pv = p[valid]
        sm = extra_start[pv] >= 0
        if np.any(sm):
            ps = pv[sm]
            idx_v = np.flatnonzero(valid)[sm]
            ix = np.clip(
                np.floor((np.asarray(px[idx_v], dtype=np.float64) - orig_rx0[ps]) / np.maximum(dx_orig[ps], 1e-6)).astype(np.int32),
                0,
                nx[ps] - 1,
            )
            iz = np.clip(
                np.floor((np.asarray(pz[idx_v], dtype=np.float64) - orig_rz0[ps]) / np.maximum(dz_orig[ps], 1e-6)).astype(np.int32),
                0,
                nz[ps] - 1,
            )
            loc = iz * nx[ps] + ix
            out[idx_v] = np.where(loc == 0, ps, extra_start[ps] + (loc - 1))
        return out

    if int(mesh.ledges_used) > 0:
        la_w = mesh.ledge_anchors[:, 0, :] + mesh.offset
        lb_w = mesh.ledge_anchors[:, 1, :] + mesh.offset
        l_src = _map_ids_any(mesh.src[nwalk:], la_w[:, 0], la_w[:, 2]).astype(np.int32)
        l_dst = _map_ids_any(mesh.dst[nwalk:], lb_w[:, 0], lb_w[:, 2]).astype(np.int32)
    else:
        l_src = np.empty(0, dtype=np.int32)
        l_dst = np.empty(0, dtype=np.int32)

    blk.n = new_n
    blk._rev_n0 = new_static
    blk.cx = new_cx
    blk.cy = new_cy
    blk.cz = new_cz
    blk.rx0 = new_rx0
    blk.rx1 = new_rx1
    blk.rz0 = new_rz0
    blk.rz1 = new_rz1
    blk.clr = new_clr
    blk.region_cells = new_rc
    blk._dsub_meta = (n_static, extra_total, extra_start, nx, nz, orig_rx0[:n_static], orig_rz0[:n_static], dx_orig, dz_orig)
    _attach_dungeon_subdiv_resolver(blk)
    mesh.centres = np.column_stack((new_cx, new_cy, new_cz)) - mesh.offset
    mesh.src = np.concatenate(adj_u_parts + [l_src]).astype(np.int32)
    mesh.dst = np.concatenate(adj_v_parts + [l_dst]).astype(np.int32)
    mesh.pairs = _resnap_dungeon_links(mesh, mesh.links, mesh.doors)
    return True


_IN_PREFETCH_LOAD = False


def _get_dungeon_mesh(map_id):
    conns = _load_connections_once()
    if conns is None:
        return None
    strict_d = _is_dev_strict()
    ck_d = (map_id, strict_d)
    if ck_d in _CACHE:
        _CACHE.move_to_end(ck_d)
        return _CACHE[ck_d]
    nb = _cave_block_root_for(map_id)
    if nb is None or map_id not in available_maps():
        return None
    abd, _ = _ensure_ernav_imports()
    if abd is None:
        return None
    links, doors = conns
    map_links = links.get(map_id, ())
    map_doors = doors.get(map_id, ())
    expected_cpath = _dungeon_npz_path(map_id, nb=nb)
    usable_path, is_exact = _find_usable_dungeon_npz(map_id, nb=nb)
    mesh = None
    _prev_stage = ""
    try:
        import planner_jobs as _pj
        _prev_stage = _pj.get_stage()
        _pj.set_stage("loading_dungeon_cache")
    except Exception:
        _pj = None
    try:
        if usable_path is not None and usable_path.is_file():
            try:
                mesh = _load_dungeon_npz(usable_path, map_id, map_links, map_doors, nb, abd, exact_match=is_exact)
                if mesh is not None and not is_exact and expected_cpath is not None and not expected_cpath.is_file():
                    _save_dungeon_npz(expected_cpath, mesh)
            except MemoryError:
                raise
            except Exception as _ex_npz:
                if _ex_npz.__class__.__name__ in ("Superseded", "DeadlineExceeded"):
                    raise
                mesh = None
        if mesh is None:
            if strict_d or map_id in _PROD_BLOCK3_DUNGEONS:
                mesh = _build_pure_dungeon_graph(map_id, map_links, map_doors, nb, abd)
            else:
                mesh = abd.DungeonGraph(
                    map_id,
                    map_links,
                    map_doors,
                    root=nb,
                    route_geometry=True,
                )
                mesh.block.is_block3 = False
            _subdivide_dungeon_mesh(mesh, max_side=8.0)
            if expected_cpath is not None:
                mesh._cache_path = expected_cpath
                _save_dungeon_npz(expected_cpath, mesh)
    finally:
        if _pj is not None:
            _pj.set_stage(_prev_stage)
    _CACHE[ck_d] = mesh
    if not _IN_PREFETCH_LOAD:
        _evict_dungeon_cache(protect_map=map_id)
    return mesh


_LAST_PREFETCHED_DUNGEON = None  # (map_id, monotonic_ts) — R234 Ticket 2bb3104e


def _enforce_prefetch_budget(ck_d, mid: str, current_map: str | None) -> bool:
    """Enforce entry and byte caps for prefetch while strictly protecting current_map.
    Returns True if ck_d remains cached, False if ck_d was dropped to respect budget."""
    protect_set = {m for m in (current_map, mid) if m}
    while len(_CACHE) > 0:
        cur_bytes = sum(_dungeon_mesh_bytes(m) for m in _CACHE.values())
        if len(_CACHE) <= _MAX_CACHED_DUNGEONS and cur_bytes <= _MAX_CACHED_DUNGEON_BYTES:
            return ck_d in _CACHE
        victim = next((k for k in _CACHE.keys() if k[0] not in protect_set), None)
        if victim is None:
            if current_map and mid != current_map and ck_d in _CACHE:
                del _CACHE[ck_d]
                return False
            victim = next((k for k in _CACHE.keys() if not current_map or k[0] != current_map), None)
            if victim is None:
                # Only current_map (== mid) remains; if prefetching a different map it was already dropped above.
                break
        del _CACHE[victim]
    return ck_d in _CACHE


def _snapshot_warm_state(mesh):
    if mesh is None:
        return (False, ())
    had_base = hasattr(mesh, "_base_edge_cache")
    blk = getattr(mesh, "block", None)
    blk_states = []
    if blk is not None:
        if hasattr(blk, "sub_entries"):
            for sb, _, _ in blk.sub_entries:
                blk_states.append((sb, bool(getattr(sb, "_fast_floor_ready", False))))
        else:
            blk_states.append((blk, bool(getattr(blk, "_fast_floor_ready", False))))
    return (had_base, tuple(blk_states))


def _rollback_warm_additions(mesh, snap) -> None:
    if mesh is None or snap is None:
        return
    had_base, blk_states = snap
    if not had_base and hasattr(mesh, "_base_edge_cache"):
        try:
            delattr(mesh, "_base_edge_cache")
        except Exception:
            mesh._base_edge_cache = None
    for b_obj, was_fast in blk_states:
        if not was_fast and hasattr(b_obj, "invalidate_fast_caches"):
            b_obj.invalidate_fast_caches()


def _warm_dungeon_fast_indices(mesh) -> str | None:
    """Eagerly warm zero-diff fast floor_at index & base mesh cache during background prefetch.
    Returns an error description if a non-critical warmup step failed, else None."""
    if mesh is None:
        return None
    try:
        blk = getattr(mesh, "block", None)
        if blk is not None:
            if hasattr(blk, "sub_entries"):
                for sb, _, _ in blk.sub_entries:
                    if hasattr(sb, "_ensure_fast_floor_index"):
                        _planner_checkpoint()
                        sb._ensure_fast_floor_index(checkpoint_fn=_planner_checkpoint)
            elif hasattr(blk, "_ensure_fast_floor_index"):
                _planner_checkpoint()
                blk._ensure_fast_floor_index(checkpoint_fn=_planner_checkpoint)
        _planner_checkpoint()
        import ernav_stages as _est_pf
        _est_pf._get_mesh_base_cache(mesh)
    except MemoryError:
        raise
    except Exception as _ex:
        if _ex.__class__.__name__ in ("Superseded", "DeadlineExceeded"):
            raise
        return f"{_ex.__class__.__name__}: {_ex}"
    return None


def _warm_shared_frame_combined(mid: str, *, current_map: str | None = None) -> tuple[bool, str | None]:
    """Warm shared-frame combined dungeon mesh (e.g. m12_02 + m12_07) during background prefetch so first
    cross-frame or shared-group route never pays the 8s cold _get_mesh_base_cache rebuild (tickets e4945e57 & 9580bc2f)."""
    grp = next((g for g in SHARED_FRAMES if mid in g), None)
    if not grp:
        return False, None
    _planner_checkpoint()
    before_keys = set(_CACHE.keys())
    before_comb = set(_COMBINED_CACHE.keys())
    if current_map and current_map != mid and current_map in grp:
        cmesh = _get_combined_dungeon_mesh(current_map, mid, full_shared_group=False)
    else:
        cmesh = _get_combined_dungeon_mesh(mid, mid, full_shared_group=True)
    if cmesh is None:
        return False, None
    # Respect dungeon memory cap without evicting current_map or mid
    cur_b = sum(_dungeon_mesh_bytes(m) for m in _CACHE.values())
    if cur_b > _MAX_CACHED_DUNGEON_BYTES or len(_CACHE) > _MAX_CACHED_DUNGEONS:
        for k_new in list(_COMBINED_CACHE.keys()):
            if k_new not in before_comb:
                _COMBINED_CACHE.pop(k_new, None)
        for k_new in list(_CACHE.keys()):
            if k_new not in before_keys:
                _CACHE.pop(k_new, None)
        return False, None
    warm_err = _warm_dungeon_fast_indices(cmesh)
    return warm_err is None, warm_err


def prefetch_map(map_id: str, *, current_map: str | None = None) -> dict:
    """Low-priority, checkpoint-preemptible background warmup for an upcoming map with strict LRU memory cap."""
    t0 = time.monotonic()
    mid = str(map_id or "").strip()
    if not mid:
        return {"map": mid, "status": "skipped", "reason": "empty_map"}
    _planner_checkpoint()
    if mid.startswith(("m60_", "m61_")):
        tw = "m61" if mid.startswith("m61_") else "m60"
        st = _load_overworld_static(tw)
        if st is None:
            return {"map": mid, "status": "skipped", "reason": "ow_unavailable"}
        parts = mid[1:].split("_")
        if len(parts) == 4 and all(p.isdigit() for p in parts):
            _, tx_i, tz_i, lv_i = map(int, parts)
            lv_i = (lv_i & 15) if lv_i >= 16 else lv_i
            if lv_i == 0:
                bid = f"t{tx_i}_{tz_i}"
                cache_ow = _OW_M61_BLOCK_CACHE if tw == "m61" else _OW_BLOCK_CACHE
                id_to_bi = st.get("id_to_bi", {})
                already = bid in cache_ow
                warmed = []
                # R213 (Ticket 20261206-163305-6ff27eb5): warm target tile plus its immediate 3x3 ring
                # (center-first, checkpoint-preemptible) so multi-tile castle seams (e.g. Caria Manor
                # t34_49/t35_49/t34_50/t35_50/t34_51) never miss immediately on pad=1 queries.
                for dx_pf in (0, -1, 1):
                    for dz_pf in (0, -1, 1):
                        nbid = f"t{tx_i + dx_pf}_{tz_i + dz_pf}"
                        if nbid not in id_to_bi:
                            continue
                        _planner_checkpoint()
                        was_cached = nbid in cache_ow
                        _get_ow_block(nbid, st)
                        if not was_cached and nbid in cache_ow:
                            warmed.append(nbid)
                # Ticket ext-20261217-161626-2681fb84: also warm local source-reviewed Overworld
                # surface patches in background prefetch (checkpoint-preemptible, zero route diff)
                # so first DLC/Overworld query avoids cold patch parsing stalls.
                try:
                    _planner_checkpoint()
                    from ernav_stages import load_overworld_reviewed_patches
                    load_overworld_reviewed_patches(tw, tx_i - 1, tx_i + 1, tz_i - 1, tz_i + 1)
                except Exception as _pf_ex:
                    if _pf_ex.__class__.__name__ in ("Superseded", "DeadlineExceeded"):
                        raise
                return {
                    "map": mid,
                    "tile": bid,
                    "warmedTiles": warmed,
                    "cachedOwBlocks": len(cache_ow),
                    "status": "already_cached" if (already and not warmed) else "prefetched",
                    "elapsedSeconds": round(time.monotonic() - t0, 3),
                }
        return {"map": mid, "status": "prefetched", "elapsedSeconds": round(time.monotonic() - t0, 3)}
    strict_d = _is_dev_strict()
    ck_d = (mid, strict_d)
    if ck_d in _CACHE:
        _CACHE.move_to_end(ck_d)
        mesh_hit = _CACHE[ck_d]
        warm_snap = _snapshot_warm_state(mesh_hit)
        warm_err = None
        over_budget = False
        try:
            warm_err = _warm_dungeon_fast_indices(mesh_hit)
        finally:
            kept = _enforce_prefetch_budget(ck_d, mid, current_map)
            if kept:
                cur_b = sum(_dungeon_mesh_bytes(m) for m in _CACHE.values())
                if cur_b > _MAX_CACHED_DUNGEON_BYTES or len(_CACHE) > _MAX_CACHED_DUNGEONS:
                    _rollback_warm_additions(mesh_hit, warm_snap)
                    over_budget = True
        status = "evicted_over_budget" if not kept else ("skipped_over_budget" if over_budget else "already_cached")
        comb_warmed = False
        if kept and not over_budget and not warm_err:
            comb_warmed, comb_err = _warm_shared_frame_combined(mid, current_map=current_map)
            if comb_err and not warm_err:
                warm_err = comb_err
        out = {
            "map": mid,
            "status": status,
            "cachedDungeons": len(_CACHE),
            "cachedBytes": sum(_dungeon_mesh_bytes(m) for m in _CACHE.values()),
            "elapsedSeconds": round(time.monotonic() - t0, 3),
        }
        if comb_warmed:
            out["combinedWarmed"] = True
        if warm_err:
            out["warmStatus"] = "error"
            out["warmError"] = warm_err
        return out
    if mid not in available_maps():
        return {"map": mid, "status": "skipped", "reason": "map_unavailable"}
    # Evict old unprotected entries before loading a new mega-dungeon to prevent peak-RAM spikes
    _evict_dungeon_cache(protect_map=current_map, max_entries=max(0, _MAX_CACHED_DUNGEONS - 1), max_bytes=_MAX_CACHED_DUNGEON_BYTES // 2, min_keep=0)
    _planner_checkpoint()
    global _IN_PREFETCH_LOAD
    _prev_pf_flag = _IN_PREFETCH_LOAD
    _IN_PREFETCH_LOAD = True
    try:
        mesh = _get_dungeon_mesh(mid)
    finally:
        _IN_PREFETCH_LOAD = _prev_pf_flag
    warm_err = None
    kept = False
    over_budget = False
    warm_snap = None
    try:
        if mesh is not None:
            if ck_d not in _CACHE:
                _CACHE[ck_d] = mesh
            kept = _enforce_prefetch_budget(ck_d, mid, current_map)
            if kept:
                cur_b0 = sum(_dungeon_mesh_bytes(m) for m in _CACHE.values())
                if cur_b0 > _MAX_CACHED_DUNGEON_BYTES or len(_CACHE) > _MAX_CACHED_DUNGEONS:
                    del _CACHE[ck_d]
                    kept = False
                    over_budget = True
            if kept:
                warm_snap = _snapshot_warm_state(mesh)
                warm_err = _warm_dungeon_fast_indices(mesh)
    finally:
        if mesh is not None:
            kept = _enforce_prefetch_budget(ck_d, mid, current_map)
            if kept:
                cur_b1 = sum(_dungeon_mesh_bytes(m) for m in _CACHE.values())
                if cur_b1 > _MAX_CACHED_DUNGEON_BYTES or len(_CACHE) > _MAX_CACHED_DUNGEONS:
                    _rollback_warm_additions(mesh, warm_snap)
                    over_budget = True
                    cur_b2 = sum(_dungeon_mesh_bytes(m) for m in _CACHE.values())
                    if cur_b2 > _MAX_CACHED_DUNGEON_BYTES or len(_CACHE) > _MAX_CACHED_DUNGEONS:
                        _CACHE.pop(ck_d, None)
                        kept = False
    comb_warmed = False
    if kept and not over_budget and not warm_err:
        comb_warmed, comb_err = _warm_shared_frame_combined(mid, current_map=current_map)
        if comb_err and not warm_err:
            warm_err = comb_err
    if kept and not over_budget and not warm_err:
        global _LAST_PREFETCHED_DUNGEON
        _LAST_PREFETCHED_DUNGEON = (mid, time.monotonic())
    status = "skipped" if mesh is None else ("skipped_over_budget" if (not kept or over_budget) else "prefetched")
    out = {
        "map": mid,
        "status": status,
        "cachedDungeons": len(_CACHE),
        "cachedBytes": sum(_dungeon_mesh_bytes(m) for m in _CACHE.values()),
        "elapsedSeconds": round(time.monotonic() - t0, 3),
    }
    if comb_warmed:
        out["combinedWarmed"] = True
    if warm_err:
        out["warmStatus"] = "error"
        out["warmError"] = warm_err
    return out


class _CombinedDungeonBlock:
    """Zero-offset dungeon-local composite block over 2..3 shared-frame DungeonGraph blocks."""

    def __init__(self, sub_meshes):
        self.bw = 0
        self.bh = 0
        self.ox = 0.0
        self.oz = 0.0
        self.cs = 0.25
        self.sub_entries = []
        offs = [0]
        cx_l, cy_l, cz_l = [], [], []
        rx0_l, rx1_l, rz0_l, rz1_l, rc_l, clr_l = [], [], [], [], [], []
        for m in sub_meshes:
            sb = m.block
            off = np.asarray(m.offset, dtype=np.float64)
            pb = offs[-1]
            self.sub_entries.append((sb, off, pb))
            offs.append(pb + int(sb.n))
            cx_l.append(np.asarray(sb.cx, dtype=np.float64) - off[0])
            cy_l.append(np.asarray(sb.cy, dtype=np.float64) - off[1])
            cz_l.append(np.asarray(sb.cz, dtype=np.float64) - off[2])
            rx0_l.append(np.asarray(sb.rx0, dtype=np.float64) - off[0])
            rx1_l.append(np.asarray(sb.rx1, dtype=np.float64) - off[0])
            rz0_l.append(np.asarray(sb.rz0, dtype=np.float64) - off[2])
            rz1_l.append(np.asarray(sb.rz1, dtype=np.float64) - off[2])
            rc_l.append(np.asarray(sb.region_cells, dtype=np.int64))
            sb_clr = getattr(sb, "clr", None)
            clr_l.append(np.asarray(sb_clr, dtype=np.int8) if (sb_clr is not None and len(sb_clr) == int(sb.n)) else np.zeros(int(sb.n), dtype=np.int8))
        self.poly_offsets = np.asarray(offs, dtype=np.int64)
        self.n = int(offs[-1])
        self.cx = np.concatenate(cx_l) if cx_l else np.empty(0, dtype=np.float64)
        self.cy = np.concatenate(cy_l) if cy_l else np.empty(0, dtype=np.float64)
        self.cz = np.concatenate(cz_l) if cz_l else np.empty(0, dtype=np.float64)
        self.rx0 = np.concatenate(rx0_l) if rx0_l else np.empty(0, dtype=np.float64)
        self.rx1 = np.concatenate(rx1_l) if rx1_l else np.empty(0, dtype=np.float64)
        self.rz0 = np.concatenate(rz0_l) if rz0_l else np.empty(0, dtype=np.float64)
        self.rz1 = np.concatenate(rz1_l) if rz1_l else np.empty(0, dtype=np.float64)
        self.region_cells = np.concatenate(rc_l) if rc_l else np.empty(0, dtype=np.int64)
        self.clr = np.concatenate(clr_l) if clr_l else np.empty(0, dtype=np.int8)
        self.is_block3 = any(bool(getattr(m.block, "is_block3", False)) for m in sub_meshes)

    def floor_at(self, x, y, z, up=1.5, down=1.5):
        best_f = None
        best_dy = 1e9
        for sb, off, _ in self.sub_entries:
            sx, sy, sz = float(x) + off[0], float(y) + off[1], float(z) + off[2]
            fl = sb.floor_at(sx, sy, sz, up=up, down=down)
            if fl is not None:
                fl_loc = float(fl) - off[1]
                dy = abs(fl_loc - float(y))
                if dy < best_dy:
                    best_dy = dy
                    best_f = fl_loc
        return best_f

    def poly_at(self, x, y, z):
        best_p = -1
        best_dy = 1e9
        for sb, off, pb in self.sub_entries:
            if hasattr(sb, "poly_at"):
                p_s = int(sb.poly_at(float(x) + off[0], float(y) + off[1], float(z) + off[2]))
                if p_s >= 0:
                    dy = abs((float(sb.cy[p_s]) - off[1]) - float(y))
                    if dy < best_dy:
                        best_dy = dy
                        best_p = pb + p_s
        return best_p

    def resolve_many(self, pts, r=2.0, up=2.0, down=1.5, prefer_big=True, **kw):
        pts_a = np.asarray(pts, dtype=np.float64)
        best_p = np.full(len(pts_a), -1, dtype=np.int32)
        if self.n == 0 or not len(pts_a):
            return best_p
        rx0, rx1, rz0, rz1, cy, rc = self.rx0, self.rx1, self.rz0, self.rz1, self.cy, self.region_cells
        for qi, pt in enumerate(pts_a):
            x, y, z = float(pt[0]), float(pt[1]), float(pt[2])
            cand = np.flatnonzero(
                (rx0 <= x + r) & (rx1 >= x - r)
                & (rz0 <= z + r) & (rz1 >= z - r)
                & (cy >= y - down) & (cy <= y + up)
            )
            if not len(cand):
                continue
            dx = np.maximum(0.0, np.maximum(rx0[cand] - x, x - rx1[cand]))
            dz = np.maximum(0.0, np.maximum(rz0[cand] - z, z - rz1[cand]))
            dh = np.hypot(dx, dz)
            ok = dh <= r
            if not np.any(ok):
                continue
            cand = cand[ok]
            dh = dh[ok]
            if prefer_big:
                big = rc[cand] >= 16
                if np.any(big):
                    cand = cand[big]
                    dh = dh[big]
            sc = dh + 0.35 * np.abs(cy[cand] - y)
            best_p[qi] = int(cand[int(np.argmin(sc))])
        return best_p

    def clamp_in_poly_world(self, poly, x, y, z, inset=0.05):
        idx_s = int(np.searchsorted(self.poly_offsets[1:], int(poly), side="right"))
        sb, off, pb = self.sub_entries[idx_s]
        cw = sb.clamp_in_poly_world(int(poly) - pb, float(x) + off[0], float(y) + off[1], float(z) + off[2], inset=inset)
        return np.asarray(cw, dtype=np.float64) - off


class _CombinedDungeonMesh:
    """Shared-frame multi-dungeon mesh (never combining m11_00_00_00 and m11_05_00_00)."""

    def __init__(self, primary_mid: str, sub_mids: tuple[str, ...], sub_meshes: list):
        self.mid = primary_mid
        self.sub_mids = sub_mids
        self.map_layer = sub_meshes[0].map_layer
        self.offset = np.zeros(3, dtype=np.float64)
        self.block = _CombinedDungeonBlock(sub_meshes)
        self.centres = np.vstack([m.centres for m in sub_meshes])

        walk_s, walk_d = [], []
        ledge_s, ledge_d, ledge_drop_l, ledge_kind_l, ledge_anc_l = [], [], [], [], []
        offs = self.block.poly_offsets
        for idx_m, m in enumerate(sub_meshes):
            pb = int(offs[idx_m])
            nw = len(m.src) - int(m.ledges_used)
            if nw > 0:
                walk_s.append(m.src[:nw].astype(np.int32) + pb)
                walk_d.append(m.dst[:nw].astype(np.int32) + pb)
            if m.ledges_used > 0:
                ledge_s.append(m.src[nw:].astype(np.int32) + pb)
                ledge_d.append(m.dst[nw:].astype(np.int32) + pb)
                ledge_drop_l.append(np.asarray(m.ledge_drop, dtype=np.float64))
                ledge_kind_l.append(np.asarray(m.ledge_kind, dtype=object))
                ledge_anc_l.append(np.asarray(m.ledge_anchors, dtype=np.float64))

        # Stitch overlapping / touching cross-map Format-2 polygons within 0.85m XZ and 1.15m Y (cached to .npz)
        b = self.block
        seam_sig_h = hashlib.sha256(b"combined-seam-v1|")
        for sm_i, m_i in zip(sub_mids, sub_meshes):
            seam_sig_h.update(f"{sm_i}:{m_i.block.n}:{round(float(m_i.block.cx.sum()), 1)}|".encode("utf-8"))
        seam_cache_p = _DUNGEON_NPZ_DIR / f"combined-v2-{'_'.join(sub_mids)}-{seam_sig_h.hexdigest()[:12]}.npz"
        loaded_seam = False
        if seam_cache_p.is_file():
            try:
                with np.load(seam_cache_p, allow_pickle=False) as zs:
                    su_c = zs["seam_u"]
                    sv_c = zs["seam_v"]
                    if len(su_c):
                        walk_s.append(su_c)
                        walk_d.append(sv_c)
                    loaded_seam = True
            except Exception:
                loaded_seam = False
        if not loaded_seam:
            all_su, all_sv = [], []
            for i in range(len(sub_meshes)):
                p0_i, p1_i = int(offs[i]), int(offs[i + 1])
                if p0_i == p1_i:
                    continue
                for j in range(i + 1, len(sub_meshes)):
                    p0_j, p1_j = int(offs[j]), int(offs[j + 1])
                    if p0_j == p1_j:
                        continue
                    ox_lo = max(float(b.rx0[p0_i:p1_i].min()), float(b.rx0[p0_j:p1_j].min())) - 1.0
                    ox_hi = min(float(b.rx1[p0_i:p1_i].max()), float(b.rx1[p0_j:p1_j].max())) + 1.0
                    oz_lo = max(float(b.rz0[p0_i:p1_i].min()), float(b.rz0[p0_j:p1_j].min())) - 1.0
                    oz_hi = min(float(b.rz1[p0_i:p1_i].max()), float(b.rz1[p0_j:p1_j].max())) + 1.0
                    if ox_lo > ox_hi or oz_lo > oz_hi:
                        continue
                    cand_i = p0_i + np.flatnonzero(
                        (b.rx1[p0_i:p1_i] >= ox_lo) & (b.rx0[p0_i:p1_i] <= ox_hi)
                        & (b.rz1[p0_i:p1_i] >= oz_lo) & (b.rz0[p0_i:p1_i] <= oz_hi)
                    )
                    cand_j = p0_j + np.flatnonzero(
                        (b.rx1[p0_j:p1_j] >= ox_lo) & (b.rx0[p0_j:p1_j] <= ox_hi)
                        & (b.rz1[p0_j:p1_j] >= oz_lo) & (b.rz0[p0_j:p1_j] <= oz_hi)
                    )
                    if not len(cand_i) or not len(cand_j):
                        continue
                    grid_j: dict[tuple[int, int], list[int]] = {}
                    for pj in cand_j:
                        pj_int = int(pj)
                        gx0 = int(math.floor((float(b.rx0[pj_int]) - 0.85) / 4.0))
                        gx1 = int(math.floor((float(b.rx1[pj_int]) + 0.85) / 4.0))
                        gz0 = int(math.floor((float(b.rz0[pj_int]) - 0.85) / 4.0))
                        gz1 = int(math.floor((float(b.rz1[pj_int]) + 0.85) / 4.0))
                        for gx in range(gx0, gx1 + 1):
                            for gz in range(gz0, gz1 + 1):
                                grid_j.setdefault((gx, gz), []).append(pj_int)
                    seam_u, seam_v = [], []
                    for pi_idx, pi in enumerate(cand_i):
                        if (pi_idx & 255) == 0:
                            _planner_checkpoint()
                        pi_int = int(pi)
                        rx0_a, rx1_a = float(b.rx0[pi_int]), float(b.rx1[pi_int])
                        rz0_a, rz1_a = float(b.rz0[pi_int]), float(b.rz1[pi_int])
                        cy_a = float(b.cy[pi_int])
                        seen_pj = set()
                        cands_pi = []
                        exact_pi = None
                        for gx in range(int(math.floor(rx0_a / 4.0)), int(math.floor(rx1_a / 4.0)) + 1):
                            for gz in range(int(math.floor(rz0_a / 4.0)), int(math.floor(rz1_a / 4.0)) + 1):
                                for pj_int in grid_j.get((gx, gz), ()):
                                    if pj_int in seen_pj:
                                        continue
                                    seen_pj.add(pj_int)
                                    dy_s = abs(cy_a - float(b.cy[pj_int]))
                                    if dy_s > 1.15:
                                        continue
                                    dx_s = max(0.0, rx0_a - float(b.rx1[pj_int]), float(b.rx0[pj_int]) - rx1_a)
                                    dz_s = max(0.0, rz0_a - float(b.rz1[pj_int]), float(b.rz0[pj_int]) - rz1_a)
                                    d_xz = math.hypot(dx_s, dz_s)
                                    if d_xz <= 0.85:
                                        if d_xz == 0.0 and dy_s <= 0.12:
                                            exact_pi = pj_int
                                            break
                                        cands_pi.append((d_xz + 0.5 * dy_s, pj_int))
                            if exact_pi is not None:
                                break
                        if exact_pi is not None:
                            seam_u.extend((pi_int, exact_pi))
                            seam_v.extend((exact_pi, pi_int))
                        elif cands_pi:
                            if len(cands_pi) > 3:
                                cands_pi.sort()
                                cands_pi = cands_pi[:3]
                            for _, pj_int in cands_pi:
                                seam_u.extend((pi_int, pj_int))
                                seam_v.extend((pj_int, pi_int))
                    if seam_u:
                        su_part = np.asarray(seam_u, dtype=np.int32)
                        sv_part = np.asarray(seam_v, dtype=np.int32)
                        walk_s.append(su_part)
                        walk_d.append(sv_part)
                        all_su.append(su_part)
                        all_sv.append(sv_part)
            try:
                seam_cache_p.parent.mkdir(parents=True, exist_ok=True)
                su_all = np.concatenate(all_su) if all_su else np.empty(0, dtype=np.int32)
                sv_all = np.concatenate(all_sv) if all_sv else np.empty(0, dtype=np.int32)
                tmp_sc = seam_cache_p.with_name(f".{seam_cache_p.stem}.{os.getpid()}.tmp.npz")
                with tmp_sc.open("wb") as f_sc:
                    np.savez(f_sc, seam_u=su_all, seam_v=sv_all)
                os.replace(tmp_sc, seam_cache_p)
            except Exception:
                pass

        ws_arr = np.concatenate(walk_s) if walk_s else np.empty(0, dtype=np.int32)
        wd_arr = np.concatenate(walk_d) if walk_d else np.empty(0, dtype=np.int32)
        ls_arr = np.concatenate(ledge_s) if ledge_s else np.empty(0, dtype=np.int32)
        ld_arr = np.concatenate(ledge_d) if ledge_d else np.empty(0, dtype=np.int32)
        self.ledges_used = int(len(ls_arr))
        self.ledge_drop = np.concatenate(ledge_drop_l) if ledge_drop_l else np.empty(0, dtype=np.float64)
        self.ledge_kind = np.concatenate(ledge_kind_l) if ledge_kind_l else np.empty(0, dtype=object)
        self.ledge_anchors = np.concatenate(ledge_anc_l, axis=0) if ledge_anc_l else np.empty((0, 2, 3), dtype=np.float64)
        self.src = np.concatenate((ws_arr, ls_arr)).astype(np.int32)
        self.dst = np.concatenate((wd_arr, ld_arr)).astype(np.int32)

        doors_all = []
        seen_d = set()
        for m in sub_meshes:
            for dr in m.doors:
                did = dr.get("id")
                if not did or did not in seen_d:
                    if did:
                        seen_d.add(did)
                    doors_all.append(dr)
        self.doors = doors_all

        links_all = []
        pairs_all = []
        seen_lk = set()
        miss_a_idx, miss_b_idx = [], []
        for idx_m, m in enumerate(sub_meshes):
            pb = int(offs[idx_m])
            for e, (pa, pb_p) in zip(m.links, m.pairs):
                lk_key = (e.kind, str(e.row.get("id") or ""), round(float(e.start[0]), 3), round(float(e.end[0]), 3))
                if lk_key in seen_lk:
                    continue
                seen_lk.add(lk_key)
                ga = (pb + int(pa)) if pa >= 0 else -1
                gb = (pb + int(pb_p)) if pb_p >= 0 else -1
                idx_cur = len(links_all)
                links_all.append(e)
                pairs_all.append([ga, gb])
                if ga < 0 and e.kind != "door":
                    miss_a_idx.append(idx_cur)
                if gb < 0 and e.kind != "door":
                    miss_b_idx.append(idx_cur)
        if miss_a_idx:
            ra = self.block.resolve_many([links_all[k].start for k in miss_a_idx], r=3.0, up=2.5, down=2.0)
            for k_i, r_v in zip(miss_a_idx, ra):
                if int(r_v) >= 0:
                    pairs_all[k_i][0] = int(r_v)
        if miss_b_idx:
            rb = self.block.resolve_many([links_all[k].end for k in miss_b_idx], r=3.0, up=2.5, down=2.0)
            for k_i, r_v in zip(miss_b_idx, rb):
                if int(r_v) >= 0:
                    pairs_all[k_i][1] = int(r_v)
        self.links = links_all
        self.pairs = [(a, c) for a, c in pairs_all]
        self._cache_path = getattr(sub_meshes[0], "_cache_path", None) if sub_meshes else None

    def snap(self, pts, radius=2.0):
        if not pts:
            return np.empty(0, dtype=np.int32)
        return self.block.resolve_many(np.asarray(pts, dtype=np.float64), r=radius, up=2.0, down=1.5)


def _get_combined_dungeon_mesh(map_id: str, tmap: str, *, full_shared_group: bool = False):
    if full_shared_group:
        grp = next((g for g in SHARED_FRAMES if map_id in g), None)
        if not grp:
            return None
        sub_mids = (map_id, *[m for m in grp if m != map_id and m in available_maps()])
        if len(sub_mids) < 2:
            return None
    else:
        if map_id == tmap or not _same_dungeon_frame(map_id, tmap):
            return None
        if {map_id, tmap} == {"m11_00_00_00", "m11_05_00_00"}:
            return None
        grp = next((g for g in SHARED_FRAMES if map_id in g and tmap in g), None)
        if grp and len(grp) > 2:
            # Tickets #488/#489 (2026-12-18): keep canonical SHARED_FRAMES tuple order so cross-map prefetch/routing
            # (e.g. m21_00 -> m21_01) always reuses the same combined-v2 / bcache-v1 disk cache as full_shared_group=True
            # instead of scrambling to an uncached permutation (m21_00+m21_02+m21_01) and hitting the 50s prefetch kill loop.
            sub_mids = (map_id, *[m for m in grp if m != map_id and m in available_maps()])
        else:
            sub_mids = (map_id, tmap)
    if "m11_00_00_00" in sub_mids and "m11_05_00_00" in sub_mids:
        return None
    key = (map_id, sub_mids, _is_dev_strict())
    if key in _COMBINED_CACHE:
        _COMBINED_CACHE.move_to_end(key)
        return _COMBINED_CACHE[key]
    sub_meshes = []
    for sm in sub_mids:
        m = _get_dungeon_mesh(sm)
        if m is None or not hasattr(m, "centres"):
            return None
        sub_meshes.append(m)
    cmesh = _CombinedDungeonMesh(map_id, sub_mids, sub_meshes)
    _COMBINED_CACHE[key] = cmesh
    while len(_COMBINED_CACHE) > _MAX_CACHED_COMBINED:
        _COMBINED_CACHE.popitem(last=False)
    return cmesh


def _build_actions(points, segment_kinds, segment_sources, map_tag):
    actions = []
    if not points or len(points) < 2:
        return actions
    n_seg = min(len(points) - 1, len(segment_kinds))
    for i in range(n_seg):
        kind = segment_kinds[i]
        if kind in (None, "", "walk"):
            continue
        src = segment_sources[i] if i < len(segment_sources) else None
        src_str = str(src) if src else ""
        is_baked = (not src_str) or src_str.startswith(("baked:", "ernav:"))
        act_id = f"ernav.{map_tag}.{src_str.replace(':', '.')}" if is_baked else src_str
        actions.append({
            "id": act_id,
            "kind": kind,
            "from": [float(v) for v in points[i]],
            "to": [float(v) for v in points[i + 1]],
            "source": src_str or "ernav_baked",
            "ruleId": "ernav.format2.corridor" if is_baked else "",
            "nonRule": False,
        })
    return actions


def _hits_field_blocker(points, world, goal_id, *, extra_worlds=()):
    by_world = _load_guide_rules()["blockers_by_world"]
    active = []
    for w_chk in (world, *extra_worlds):
        for b in by_world.get(w_chk) or ():
            if not b["goalIds"] or goal_id in b["goalIds"]:
                active.append(b)
    if not active:
        return False

    def _inside(pt, b):
        mn, mx = b["min"], b["max"]
        return mn[0] <= pt[0] <= mx[0] and mn[1] <= pt[1] <= mx[1] and mn[2] <= pt[2] <= mx[2]

    for p in points:
        if any(_inside(p, b) for b in active):
            return True
    active_boxes = [(b["min"], b["max"]) for b in active]
    for a, c in zip(points, points[1:]):
        ax, ay, az = a[0], a[1], a[2]
        cx, cy, cz = c[0], c[1], c[2]
        lo_x, hi_x = (ax, cx) if ax <= cx else (cx, ax)
        lo_y, hi_y = (ay, cy) if ay <= cy else (cy, ay)
        lo_z, hi_z = (az, cz) if az <= cz else (cz, az)
        seg_boxes = [
            (mn, mx) for mn, mx in active_boxes
            if hi_x >= mn[0] and lo_x <= mx[0] and hi_y >= mn[1] and lo_y <= mx[1] and hi_z >= mn[2] and lo_z <= mx[2]
        ]
        if not seg_boxes:
            continue
        dist_xz = math.hypot(cx - ax, cz - az)
        steps = max(1, min(32, int(math.ceil(dist_xz / 0.5))))
        for s in range(1, steps):
            t = s / steps
            m0 = ax + (cx - ax) * t
            m1 = ay + (cy - ay) * t
            m2 = az + (cz - az) * t
            if any(mn[0] <= m0 <= mx[0] and mn[1] <= m1 <= mx[1] and mn[2] <= m2 <= mx[2] for mn, mx in seg_boxes):
                return True
    return False


def _crosses_any_closed_door(points, req, world, *, actions=(), extra_worlds=()):
    """Fail-closed check against all closed/unknown doors, boss arena seals, event barriers, lift shafts, and field blockers."""
    try:
        import route_server as rs
        from door_gates import crosses_door
        import ernav_stages as est
        arenas, doors = [], []
        seen_dids = set()
        for w_chk in (world, *extra_worlds):
            raw_doors = rs.project_doors(req, w_chk, {})
            ar_w, dr_w = est.split_projected_doors(raw_doors, req=req, world=w_chk)
            arenas.extend(ar_w)
            for d_item in dr_w:
                did = d_item.get("id")
                if not did or did not in seen_dids:
                    if did:
                        seen_dids.add(did)
                    doors.append(d_item)
            if not _is_dev_strict():
                for _tw in _OVERWORLD_THIN_WALL_BARRIERS:
                    if _tw["map"] == w_chk and _tw["id"] not in seen_dids:
                        seen_dids.add(_tw["id"])
                        doors.append(_tw)
        if est.violates_arena_entry_seal(points, arenas, crosses_door):
            return True
        if actions:
            doors = est.filter_doors_for_ridden_lifts(doors, est._ridden_lift_pids(actions))
        if not doors:
            return False
        p0, p1 = points[0], points[-1]
        near_doors = [
            d for d in doors
            if d.get("position") and (
                min(p0[0], p1[0]) - 260.0 <= d["position"][0] <= max(p0[0], p1[0]) + 260.0
                and min(p0[2], p1[2]) - 260.0 <= d["position"][2] <= max(p0[2], p1[2]) + 260.0
            )
        ]
        if not near_doors:
            return False
        own_dfl_c = str(req.get("_ownDoorFlag") or "")
        near_door_boxes = []
        for d in near_doors:
            if d.get("state") == "open" or d.get("arenaFaces") is not None:
                continue
            dp = d["position"]
            rad_d = float(d.get("halfWidth", 2.0)) + max(float(d.get("height", 4.0)), abs(float(d.get("minYOffset", -0.5)))) + float(d.get("halfDepth", 0.25)) + 0.5
            near_door_boxes.append((
                dp[0] - rad_d, dp[0] + rad_d,
                dp[1] - rad_d, dp[1] + rad_d,
                dp[2] - rad_d, dp[2] + rad_d,
                str(d.get("openFlag") or ""),
                d,
            ))
        if not near_door_boxes:
            return False
        n_seg_pts = len(points) - 1
        for seg_idx, (a, b) in enumerate(zip(points, points[1:])):
            is_last_short = own_dfl_c and (seg_idx == n_seg_pts - 1) and math.dist(a, b) <= 1.05
            ax, ay, az = a[0], a[1], a[2]
            bx, by, bz = b[0], b[1], b[2]
            lo_x, hi_x = (ax, bx) if ax <= bx else (bx, ax)
            lo_y, hi_y = (ay, by) if ay <= by else (by, ay)
            lo_z, hi_z = (az, bz) if az <= bz else (bz, az)
            for dx0, dx1, dy0, dy1, dz0, dz1, d_ofl, d in near_door_boxes:
                if hi_x < dx0 or lo_x > dx1 or hi_z < dz0 or lo_z > dz1 or hi_y < dy0 or lo_y > dy1:
                    continue
                if is_last_short and d_ofl == own_dfl_c:
                    continue
                if crosses_door(a, b, d):
                    return True
        return False
    except Exception:
        return True


def _closed_door_crossing_arcs(points, segment_arcs, req, world, *, segment_sources=()):
    """Return distinct dungeon_corridor arc codes at segments crossing any closed projected door."""
    try:
        import route_server as rs
        from door_gates import crosses_door
        import ernav_stages as est
        raw_doors = rs.project_doors(req, world, {})
        _, doors = est.split_projected_doors(raw_doors, req=req, world=world)
        if segment_sources:
            doors = est.filter_doors_for_ridden_lifts(doors, est._ridden_lift_pids(segment_sources))
        if not doors or not points or len(points) < 2:
            return []
        p0, p1 = points[0], points[-1]
        near_doors = [
            d for d in doors
            if d.get("position") and (
                min(p0[0], p1[0]) - 260.0 <= d["position"][0] <= max(p0[0], p1[0]) + 260.0
                and min(p0[2], p1[2]) - 260.0 <= d["position"][2] <= max(p0[2], p1[2]) + 260.0
            )
        ]
        if not near_doors:
            return []
        bad = []
        n_arcs = len(segment_arcs)
        for idx, (a, b) in enumerate(zip(points, points[1:])):
            if any(crosses_door(a, b, d) for d in near_doors):
                ac = segment_arcs[idx] if idx < n_arcs else None
                if ac is not None and ac not in bad:
                    bad.append(int(ac))
        return bad
    except Exception:
        return []


def _cap_points_for_wire(points, actions, max_pts=2048):
    if len(points) <= max_pts:
        return points
    protected = {0, len(points) - 1}
    for act in actions:
        af, at = act["from"], act["to"]
        for idx, p in enumerate(points):
            if math.dist(p, af) < 0.02 or math.dist(p, at) < 0.02:
                protected.add(idx)
    if len(protected) >= max_pts:
        return None
    walk_indices = [i for i in range(1, len(points) - 1) if i not in protected]
    budget = max_pts - len(protected)
    if budget <= 0:
        keep_walk = set()
    else:
        step = len(walk_indices) / float(budget)
        keep_walk = {walk_indices[min(len(walk_indices) - 1, int(k * step))] for k in range(budget)}
    keep = sorted(protected | keep_walk)
    return [points[i] for i in keep]


def _wire_points_hash(points):
    return hashlib.sha256(np.asarray(points, dtype="<f8").tobytes()).hexdigest()


def _record_route_geometry(reply, source):
    if source in ("baked", "supplemented"):
        reply["geometrySource"] = source
        reply["geometryPointsSha256"] = _wire_points_hash(reply["points"])


def _finalize_ernav_route(
    req,
    world,
    target_w,
    points,
    actions,
    *,
    engine_tag,
    elapsed_ms,
    metrics,
    ernav_region=None,
    rescued_from=None,
    check_doors=True,
    extra_worlds=(),
):
    non_walk_actions = sum(1 for a in actions if a.get("kind") not in ("walk_gap", "entrance"))
    if not points or len(points) < 2 or non_walk_actions > 128:
        return None
    for p in points:
        if len(p) != 3 or not all(math.isfinite(v) for v in p):
            return None
    end_err = math.dist(points[-1], target_w)
    max_end_err = 2.0 if str(world).startswith(("m60_", "m61_")) else 2.70
    if not math.isfinite(end_err) or end_err > max_end_err:
        return None

    bnd = req.get("bounds")
    if isinstance(bnd, dict) and "min" in bnd and "max" in bnd:
        bmap = str(bnd.get("map") or req.get("map") or world)
        _, bmin = _normalize_world(bmap, bnd["min"])
        _, bmax = _normalize_world(bmap, bnd["max"])
        lo = [min(bmin[k], bmax[k]) for k in range(3)]
        hi = [max(bmin[k], bmax[k]) for k in range(3)]
        if any(not (lo[0] <= p[0] <= hi[0] and lo[1] <= p[1] <= hi[1] and lo[2] <= p[2] <= hi[2]) for p in points):
            return None

    if _is_torrent_unavailable(req):
        if any(a["kind"] in ("mount_jump", "spring") for a in actions):
            return None
    policy = req.get("policy") or {}
    allowed = policy.get("allowedTransitions")
    if isinstance(allowed, list):
        allowed_set = set(allowed)
        if any(a["kind"] not in allowed_set for a in actions):
            return None
    max_drop = policy.get("maxAutomaticDrop")
    if isinstance(max_drop, (int, float)) and math.isfinite(max_drop):
        cap = float(max_drop) + 0.05
        if any(
            str(a.get("id") or "").startswith(("ernav.corridor.", "ernav.ow."))
            and not a.get("source")
            and not a.get("scriptedFall")
            and (a["from"][1] - a["to"][1]) > cap
            for a in actions
        ):
            return None

    if isinstance(req.get("ladders"), list):
        active_ladders = {str(x.get("id") or "") for x in req["ladders"] if isinstance(x, dict)}
        for w_ld in (world, *extra_worlds):
            for ld in _load_guide_rules()["ladders_by_world"].get(w_ld, ()):
                if ld["id"] not in active_ladders:
                    for a in actions:
                        if a.get("source") == ld["id"] or (
                            a.get("kind") == "ladder"
                            and min(math.dist(a["from"], ld["from"]), math.dist(a["from"], ld["to"])) <= 2.5
                        ):
                            return None
                    if any(
                        min(math.dist(p, ld["from"]), math.dist(p, ld["to"])) <= 1.2
                        and abs(points[min(len(points) - 1, idx + 1)][1] - p[1]) >= 2.2
                        for idx, p in enumerate(points[:-1])
                    ):
                        return None

    goal_id = str(req.get("goalId") or "")
    if _hits_field_blocker(points, world, goal_id, extra_worlds=extra_worlds):
        return None
    if check_doors and _crosses_any_closed_door(points, req, world, actions=actions, extra_worlds=extra_worlds):
        return None

    points = _cap_points_for_wire(points, actions)
    if points is None:
        return None

    import ernav_stages as est
    gs = dict(est.compute_graph_sources(world))
    for w_gs in extra_worlds:
        gs.update(est.compute_graph_sources(w_gs))
    out = {
        "state": "ready",
        "map": world,
        "target": [float(v) for v in target_w],
        "points": [[float(v) for v in p] for p in points],
        "actions": actions,
        "operation": None,
        "engine": engine_tag,
        "ernav": {"engine": engine_tag, **({"region": ernav_region} if ernav_region else {})},
        "searchMs": elapsed_ms,
        "ernavMetrics": metrics,
        "graphSources": gs,
    }
    if ernav_region:
        out["ernavRegion"] = ernav_region
    if rescued_from:
        out["rescuedFrom"] = rescued_from
    try:
        from link_provenance import annotate as annotate_provenance
        annotate_provenance(out)
        for a in out.get("actions") or ():
            if str(a.get("id") or "").startswith("ernav."):
                a["nonRule"] = False
    except Exception:
        pass
    return out


_TORRENT_DUNGEON_MAPS = frozenset(("m12_02_00_00", "m12_03_00_00", "m12_05_00_00"))


def onfoot_upward_jump_penalty(rise_arr: np.ndarray, dh_arr: np.ndarray) -> np.ndarray:
    """Physics-calibrated tiered surcharge for unverified on-foot baked upward jumps (R222r5 / e7900bbf).

    Calibrated from 5,502 routes x 19.2M field-trace frames (work/jump-up-audit-20261208.json):
    - rise <= 0.85m: 0.0m (normal steps untouched)
    - 0.85m < rise <= 1.00m: +45.0m (run-up dH > 0.60m) / +80.0m (wall-hug dH <= 0.60m)
    - 1.00m < rise <= 1.35m and dH > 0.60m: +300.0m
    - rise > 1.35m or (rise > 1.00m and dH <= 0.60m): +1000.0m (fallback-only, zero disconnects)
    """
    r = np.asarray(rise_arr, dtype=np.float64)
    dh = np.asarray(dh_arr, dtype=np.float64)
    return np.where(
        r <= 0.85,
        0.0,
        np.where(
            r <= 1.00,
            np.where(dh > 0.60, 45.0, 80.0),
            np.where((r <= 1.35) & (dh > 0.60), 300.0, 1000.0),
        ),
    )


def _is_torrent_unavailable(req):
    if req.get("torrentUnavailable"):
        return True
    import ernav_stages as est
    return est.is_torrent_unavailable(req)


def _has_budget_for_cold_load(polys, map_id=None):
    if polys <= _PRIMARY_FAST_MAX_POLYS or (map_id and _has_dungeon_npz_cache(map_id)):
        return True
    try:
        import planner_jobs
        dl = getattr(planner_jobs, "_deadline", None)
        if dl is None:
            return True
        est_sec = max(5.0, min(12.0, polys / 120_000.0))
        return (dl - time.monotonic()) >= (est_sec + 4.0)
    except Exception:
        return True


def plan_ernav_corridor(
    req,
    *,
    engine_tag="ernav_fallback",
    ernav_region=None,
    rescued_from=None,
    allow_curated_bypass=True,
    preview_open_door_ids=None,
    preview_door_flags=None,
    preview_moving_link_ids=None,
):
    """Attempt a read-only ERNav Format-2 corridor plan for a single-map dungeon request."""
    global _LAST_POST_GUARD_REJECT, _LAST_FAIL_STATE
    _LAST_POST_GUARD_REJECT = False
    _LAST_FAIL_STATE = "navmesh_disconnected"
    if not isinstance(req, dict):
        return None
    map_id = str(req.get("map") or "").strip()
    if not map_id or map_id.startswith(("m60_", "m61_")):
        return None
    if map_id not in available_maps():
        _maybe_auto_bake_dungeon(map_id)
    if map_id not in available_maps():
        return None
    tmap = str(req.get("targetMap") or map_id).strip()
    is_shared_cross = (tmap != map_id) and _same_dungeon_frame(map_id, tmap) and (tmap in available_maps())
    if tmap != map_id and not is_shared_cross:
        return None
    start = req.get("start")
    target = req.get("target")
    if (
        not isinstance(start, (list, tuple)) or len(start) != 3
        or not isinstance(target, (list, tuple)) or len(target) != 3
    ):
        return None

    t0 = time.monotonic()
    _planner_checkpoint()
    extra_worlds = ()
    try:
        _, dc = _ensure_ernav_imports()
        mesh = _get_combined_dungeon_mesh(map_id, tmap) if is_shared_cross else _get_dungeon_mesh(map_id)
        if dc is None or mesh is None:
            return None
        if is_shared_cross:
            extra_worlds = tuple(m for m in getattr(mesh, "sub_mids", ()) if m != map_id)
        ernav_req = dict(req)
        ernav_req.setdefault("goalId", str(req.get("goalId") or ""))
        # Ticket 20261203-143457-3c3581d2: unlocked lifts (state in a/b/moving) satisfy their unlockFlag
        # unless explicitly contradicted by !<unlockFlag> in openEntranceFlags.
        req_lifts = ernav_req.get("lifts")
        if isinstance(req_lifts, list) and req_lifts and hasattr(mesh, "links"):
            unlocked_ids = {
                str(lf.get("id") or "")
                for lf in req_lifts
                if isinstance(lf, dict) and lf.get("state") in ("a", "b", "moving")
            }
            if unlocked_ids:
                existing_oef = [str(f) for f in (ernav_req.get("openEntranceFlags") or ())]
                oef_set = set(existing_oef)
                added_uf = []
                for lnk in getattr(mesh, "links", ()):
                    if getattr(lnk, "kind", None) == "lift":
                        lrow = getattr(lnk, "row", None) or {}
                        lid = str(lrow.get("id") or "")
                        uf = str(lrow.get("unlockFlag") or "")
                        if lid in unlocked_ids and uf and uf != "0" and uf not in oef_set and ("!" + uf) not in oef_set:
                            oef_set.add(uf)
                            added_uf.append(uf)
                if added_uf:
                    ernav_req["openEntranceFlags"] = existing_oef + added_uf
        if not hasattr(mesh, "centres"):
            # Unit-test mock fallback
            cand = dc.corridor(mesh, ernav_req)
        else:
            # R220 (Ticket 20261207-205258-12d36750): In high/low-elevation dungeons (e.g. m31_07_00_00, y in [716..806]),
            # Elden Ring's PlayerIns+0x6c0 block-local Y can transiently or persistently read as exact 0.0 while X/Z are accurate.
            # When start[1] is exact 0.0 and the entire dungeon mesh lies >30m away from y=0, recover floor Y by 2D (x, z) lookup.
            _st_raw = ernav_req.get("start")
            if (
                isinstance(_st_raw, (list, tuple)) and len(_st_raw) == 3
                and abs(float(_st_raw[1])) < 1e-4
                and hasattr(mesh, "block") and len(mesh.centres) > 0
            ):
                _y_min = float(np.min(mesh.centres[:, 1]))
                _y_max = float(np.max(mesh.centres[:, 1]))
                if _y_min > 30.0 or _y_max < -30.0:
                    _sx_w = float(_st_raw[0]) + float(mesh.offset[0])
                    _sz_w = float(_st_raw[2]) + float(mesh.offset[2])
                    _dx_z = np.maximum(0.0, np.maximum(mesh.block.rx0 - _sx_w, _sx_w - mesh.block.rx1))
                    _dz_z = np.maximum(0.0, np.maximum(mesh.block.rz0 - _sz_w, _sz_w - mesh.block.rz1))
                    _dh_z = np.hypot(_dx_z, _dz_z)
                    _cand_z = np.flatnonzero(_dh_z <= 2.5)
                    if len(_cand_z):
                        _ty_ref = float(target[1])
                        _cy_z = mesh.block.cy[_cand_z] - float(mesh.offset[1])
                        _rc_z = getattr(mesh.block, "region_cells", None)
                        _small_pen = np.where((_rc_z[_cand_z] < 128), 3.0, 0.0) if (_rc_z is not None and len(_rc_z) >= mesh.block.n) else 0.0
                        _sc_z = _dh_z[_cand_z] + 0.015 * np.abs(_cy_z - _ty_ref) + _small_pen
                        _best_zi = int(_cand_z[int(np.argmin(_sc_z))])
                        _rec_y = float(mesh.block.cy[_best_zi]) - float(mesh.offset[1])
                        ernav_req = dict(ernav_req, start=[float(_st_raw[0]), _rec_y, float(_st_raw[2])])
            import ernav_stages as est
            cand = est.ernav_dungeon_corridor(
                mesh,
                ernav_req,
                preview_open_door_ids=preview_open_door_ids,
                preview_moving_link_ids=preview_moving_link_ids,
            )
            if (
                not is_shared_cross
                and (not isinstance(cand, dict) or cand.get("state") != "offline_corridor_candidate" or cand.get("missingFloorSamples"))
                and any(map_id in g for g in SHARED_FRAMES)
            ):
                cmesh = _get_combined_dungeon_mesh(map_id, map_id, full_shared_group=True)
                if cmesh is not None:
                    cand_c = est.ernav_dungeon_corridor(
                        cmesh,
                        ernav_req,
                        preview_open_door_ids=preview_open_door_ids,
                        preview_moving_link_ids=preview_moving_link_ids,
                    )
                    if isinstance(cand_c, dict) and cand_c.get("state") == "offline_corridor_candidate" and not cand_c.get("missingFloorSamples"):
                        cand = cand_c
                        extra_worlds = tuple(m for m in getattr(cmesh, "sub_mids", ()) if m != map_id)
            if (
                (not isinstance(cand, dict) or cand.get("state") != "offline_corridor_candidate" or cand.get("missingFloorSamples"))
                and isinstance(ernav_req.get("policy"), dict)
                and isinstance(ernav_req["policy"].get("maxAutomaticDrop"), (int, float))
                and float(ernav_req["policy"]["maxAutomaticDrop"]) >= 15.0
            ):
                surv_req = dict(ernav_req, policy=dict(ernav_req["policy"], maxAutomaticDrop=19.49))
                cand_s = est.ernav_dungeon_corridor(
                    mesh,
                    surv_req,
                    preview_open_door_ids=preview_open_door_ids,
                    preview_moving_link_ids=preview_moving_link_ids,
                )
                if isinstance(cand_s, dict) and cand_s.get("state") == "offline_corridor_candidate" and not cand_s.get("missingFloorSamples"):
                    cand = cand_s
            # R226 (Ticket ext-20261210-081654-f34cd6c0): When standing on a large docked lift platform
            # (e.g. Leyndell Divine Bridge grand elevator lift:11001535, ~8m x 8m animated asset with no static navmesh),
            # snap off the docked platform to its adjacent landing lever/exit and prepend [start -> landing].
            if (
                isinstance(cand, dict) and cand.get("state") == "off_mesh"
                and isinstance(ernav_req.get("start"), (list, tuple)) and len(ernav_req["start"]) == 3
            ):
                _st_lp = [float(x) for x in ernav_req["start"]]
                _lift_cands = []
                _seen_lids = set()
                for _lnk in getattr(mesh, "links", ()):
                    if getattr(_lnk, "kind", None) == "lift":
                        _lr = getattr(_lnk, "row", None) or {}
                        _lid = str(_lr.get("id") or "")
                        if _lid and _lid not in _seen_lids:
                            _fp = _lr.get("fromPosition")
                            _tp = _lr.get("toPosition")
                            _pc = _lr.get("platformCenter")
                            if isinstance(_fp, (list, tuple)) and len(_fp) == 3 and isinstance(_tp, (list, tuple)) and len(_tp) == 3:
                                _seen_lids.add(_lid)
                                _lift_cands.append((_lid, [float(x) for x in _fp], [float(x) for x in _tp], [float(x) for x in _pc] if isinstance(_pc, (list, tuple)) and len(_pc) == 2 else None))
                for _rl in (req.get("lifts") or ()):
                    if isinstance(_rl, dict) and str(_rl.get("map") or "") == map_id:
                        _lid = str(_rl.get("id") or "")
                        _fp = _rl.get("from")
                        _tp = _rl.get("to")
                        _pc = _rl.get("platformCenter")
                        if _lid and _lid not in _seen_lids and isinstance(_fp, (list, tuple)) and len(_fp) == 3 and isinstance(_tp, (list, tuple)) and len(_tp) == 3:
                            _seen_lids.add(_lid)
                            _lift_cands.append((_lid, [float(x) for x in _fp], [float(x) for x in _tp], [float(x) for x in _pc] if isinstance(_pc, (list, tuple)) and len(_pc) == 2 else None))
                _live_lift_states = {
                    str(_rl.get("id") or ""): str(_rl.get("state") or "unknown")
                    for _rl in (req.get("lifts") or ())
                    if isinstance(_rl, dict) and _rl.get("id")
                }
                _best_landing = None
                _best_ld = 1e9
                for _lid, _fp, _tp, _pc in _lift_cands:
                    _px = _pc[0] if _pc is not None else 0.5 * (_fp[0] + _tp[0])
                    _pz = _pc[1] if _pc is not None else 0.5 * (_fp[2] + _tp[2])
                    _dh_plat = math.hypot(_st_lp[0] - _px, _st_lp[2] - _pz)
                    _max_dh = 7.0 if _pc is not None else 2.8
                    _lst = _live_lift_states.get(_lid, "unknown")
                    if _dh_plat <= _max_dh and _lst != "locked":
                        for _floor_tag, _endp in (("a", _fp), ("b", _tp)):
                            if (_lst == "a" and _floor_tag == "b") or (_lst == "b" and _floor_tag == "a"):
                                continue
                            if abs(_st_lp[1] - _endp[1]) <= 1.5:
                                _d_end = math.dist(_st_lp, _endp)
                                if _d_end < _best_ld:
                                    _best_ld = _d_end
                                    _best_landing = _endp
                if _best_landing is not None:
                    _cand_lp = est.ernav_dungeon_corridor(
                        mesh,
                        dict(ernav_req, start=_best_landing),
                        preview_open_door_ids=preview_open_door_ids,
                        preview_moving_link_ids=preview_moving_link_ids,
                    )
                    if isinstance(_cand_lp, dict) and _cand_lp.get("state") == "offline_corridor_candidate" and not _cand_lp.get("missingFloorSamples"):
                        _pts_lp = list(_cand_lp.get("points") or [])
                        if len(_pts_lp) >= 2 and math.dist(_st_lp, _pts_lp[0]) > 0.05:
                            _cand_lp = dict(_cand_lp)
                            _cand_lp["points"] = [_st_lp] + _pts_lp
                            if "segmentKinds" in _cand_lp and isinstance(_cand_lp["segmentKinds"], list):
                                _cand_lp["segmentKinds"] = ["walk"] + list(_cand_lp["segmentKinds"])
                            if "segmentSource" in _cand_lp and isinstance(_cand_lp["segmentSource"], list):
                                _cand_lp["segmentSource"] = ["lift_platform_exit"] + list(_cand_lp["segmentSource"])
                        cand = _cand_lp
    except MemoryError:
        raise
    except Exception as _ex:
        if _ex.__class__.__name__ in ("Superseded", "DeadlineExceeded"):
            raise
        return None

    if not isinstance(cand, dict) or cand.get("state") != "offline_corridor_candidate":
        cst = cand.get("state") if isinstance(cand, dict) else None
        if cst == "off_mesh":
            _LAST_FAIL_STATE = "endpoint_off_navmesh"
        elif cst in ("target_across_closed_door", "outside_selected_corridor"):
            _LAST_FAIL_STATE = cst
        else:
            _LAST_FAIL_STATE = "navmesh_disconnected"
        return None
    points = cand.get("points") or []
    if len(points) < 2 or cand.get("missingFloorSamples"):
        return None
    ts_stop = cand.get("teleportStop")
    eff_target_chk = (ts_stop["entry"] if ts_stop else None) or cand.get("liveSnapped") or target
    end_err = float(cand.get("endError", 999.0))
    if not math.isfinite(end_err) or end_err > 2.70:
        return None

    if "builtActions" in cand:
        actions = list(cand["builtActions"])
    else:
        actions = _build_actions(
            points,
            cand.get("segmentKinds") or [],
            cand.get("segmentSource") or [],
            map_id,
        )

    if not ernav_region:
        reg_map = load_regions()
        ernav_region = (reg_map["dungeon_to_region"].get(map_id) or {}).get("title") or reg_map["all_dungeon_titles"].get(map_id)

    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
    metrics = {
        "graphCostMeters": cand.get("graphCostMeters"),
        "polylineMeters": cand.get("polylineMeters"),
        "endError": end_err,
        "closedDoors": cand.get("closedDoors") or [],
        "geometryWarnings": len(cand.get("geometryWarnings") or []),
    }
    out = _finalize_ernav_route(
        req,
        map_id,
        [float(v) for v in eff_target_chk],
        points,
        actions,
        engine_tag=engine_tag,
        elapsed_ms=elapsed_ms,
        metrics=metrics,
        ernav_region=ernav_region,
        rescued_from=rescued_from,
        check_doors=(preview_open_door_ids is None),
        extra_worlds=extra_worlds,
    )
    if out is not None:
        _record_route_geometry(out, cand.get("geometrySource"))
        if cand.get("crossedEntryFog"):
            out["_crossedEntryFog"] = True
        if ts_stop:
            out["_liveSnapped"] = list(ts_stop["entry"])
            out["transportDestination"] = list(ts_stop["arrival"])
            if ts_stop.get("kind") == "waygate" and ts_stop.get("id"):
                out["waygate"] = ts_stop["id"]
            if ts_stop.get("operation"):
                out["operation"] = ts_stop["operation"]
        elif cand.get("liveSnapped"):
            out["_liveSnapped"] = list(cand["liveSnapped"])
    return out


def _unsupported_supplemental_walk(points, blocks, limit):
    """Test single-segment drop, continuous steep cliff descent, and consecutive unsupported vertical range."""
    vertices = np.asarray(points, dtype=np.float64)
    if len(vertices) < 2 or float(np.ptp(vertices[:, 1])) <= limit:
        return False
    # 1. Hard single-segment drop cap & continuous steep cliff-descent cap (slope >= 1.0, dy > 0.25m).
    steep_drop = 0.0
    for a, b in zip(vertices, vertices[1:]):
        dy = float(a[1]) - float(b[1])
        if dy > limit:
            return True
        dh = math.hypot(float(b[0]) - float(a[0]), float(b[2]) - float(a[2]))
        if dy > 0.25 and dy >= 1.0 * dh:
            steep_drop += dy
            if steep_drop > limit:
                return True
        else:
            steep_drop = 0.0
    # 2. Raw waypoint unsupported floor span (prevents 0.25m interpolation grazing a tiny side wall trim
    #    from breaking a continuous >limit unsupported cliff descent such as Redmane cliff backway).
    if blocks:
        wp_tx = np.floor(vertices[:, 0] / 256).astype(np.int32)
        wp_tz = np.floor(vertices[:, 2] / 256).astype(np.int32)
        wp_missing = np.zeros(len(vertices), dtype=bool)
        for name, block in blocks.items():
            bx, bz = map(int, name[1:].split("_"))
            mask_w = (wp_tx == bx) & (wp_tz == bz)
            if mask_w.any():
                pts_w = vertices[mask_w]
                wp_missing[mask_w] = ~_ow_points_have_floor(block, pts_w[:, 0], pts_w[:, 1], pts_w[:, 2], tol=0.85)
        wp_edges = np.flatnonzero(np.diff(np.r_[False, wp_missing, False]))
        for wb, we in zip(wp_edges[::2], wp_edges[1::2]):
            seg_ys = vertices[wb:we, 1]
            if len(seg_ys) and float(seg_ys.max() - seg_ys.min()) > limit:
                return True
    # 3. Dense 0.25m sampled unsupported floor span across segments.
    previous = None
    for a, b in zip(vertices, vertices[1:]):
        delta = b - a
        extent = max(abs(float(delta[1])), math.hypot(float(delta[0]), float(delta[2])))
        intervals = max(1, math.ceil(extent / 0.25))
        for first in range(0, intervals + 1, 512):
            _planner_checkpoint()
            indices = np.arange(first, min(first + 512, intervals + 1))
            samples = a + (indices / intervals)[:, None] * delta
            tile_x = np.floor(samples[:, 0] / 256).astype(np.int32)
            tile_z = np.floor(samples[:, 2] / 256).astype(np.int32)
            missing = np.zeros(len(samples), dtype=bool)
            for name, block in blocks.items():
                bx, bz = map(int, name[1:].split("_"))
                mask = (tile_x == bx) & (tile_z == bz)
                if mask.any():
                    pts = samples[mask]
                    missing[mask] = ~_ow_points_have_floor(block, pts[:, 0], pts[:, 1], pts[:, 2], tol=0.85)
            edges = np.flatnonzero(np.diff(np.r_[False, missing, False]))
            next_run = None
            for begin, end in zip(edges[::2], edges[1::2]):
                low, high = sorted((float(samples[begin, 1]), float(samples[end - 1, 1])))
                if begin == 0 and previous is not None:
                    low, high = min(low, previous[0]), max(high, previous[1])
                if high - low > limit:
                    return True
                if end == len(samples):
                    next_run = (low, high)
            previous = next_run
    return False


def _ordinary_drop_allowed(dz, landing_clearance):
    """Unreviewed overworld drops: walked cap (navsurf/caps.py) and room to land.
    Block-3 clearance 2/3 marks two-/one-cell passages; simply crossing a
    polygon on the way down does not establish a stable landing there.
    """
    return (dz >= -15.05) & ((dz >= -1.0) | (landing_clearance < 2))


_SPIRITSPRING_FALL_ZONES_CACHE: dict[str, list[dict]] = {}


def _map_pt_to_er_world(mp: str, pt) -> tuple[float, float, float]:
    x, y, z = float(pt[0]), float(pt[1]), float(pt[2])
    if mp in ("m60_00_00_00", "m61_00_00_00"):
        return (x + 128.0, y, z + 128.0)
    if mp.startswith(("m60_", "m61_")):
        parts = [int(v) for v in mp[1:].split("_")]
        bx, bz, lod = parts[1], parts[2], parts[3]
        lod = (lod & 15) if lod >= 16 else lod
        sc = 1 << lod
        return (x + (bx + 0.5) * sc * 256.0, y, z + (bz + 0.5) * sc * 256.0)
    return (x, y, z)


def _get_spiritspring_fall_zones(world: str) -> list[dict]:
    """Load verified MountJumpFall / LockedMountJumpFall safe-fall cylinders from spiritspring-sources.json.

    Only regions with explicit numeric cylinder Radius are accepted (Composite/Children regions lacking
    explicit cylinder bounds and upward-only MountJump spheres are excluded so unanchored >15.05m drops
    can never bypass the fall-death cap).
    """
    if world in _SPIRITSPRING_FALL_ZONES_CACHE:
        return _SPIRITSPRING_FALL_ZONES_CACHE[world]
    zones: list[dict] = []
    sp_p = _GUIDES_DIR / "spiritspring-sources.json"
    if sp_p.is_file():
        try:
            sp_doc = json.loads(sp_p.read_text(encoding="utf-8-sig"))
            for r in (sp_doc.get("regions") or ()):
                mp = str(r.get("map") or "")
                if not mp.startswith(world + "_"):
                    continue
                kind = str(r.get("kind") or "")
                if kind not in ("MountJumpFall", "LockedMountJumpFall"):
                    continue
                pos = r.get("position")
                sh = r.get("shape") or {}
                if not isinstance(pos, (list, tuple)) or len(pos) < 3:
                    continue
                raw_rad = sh.get("Radius") if "Radius" in sh else sh.get("radius")
                if raw_rad is None:
                    continue
                rad = float(raw_rad)
                if not math.isfinite(rad) or rad <= 0.0:
                    continue
                raw_hgt = sh.get("Height") if "Height" in sh else sh.get("height")
                hgt = float(raw_hgt) if (raw_hgt is not None and math.isfinite(float(raw_hgt)) and float(raw_hgt) > 0.0) else 40.0
                sx, sy, sz = _map_pt_to_er_world(mp, pos)
                props = r.get("properties") or {}
                raw_flag = props.get("EnableEventFlagID") if kind == "LockedMountJumpFall" else None
                unlock_flag = int(raw_flag) if (raw_flag is not None and str(raw_flag).strip().isdigit() and int(raw_flag) > 0) else 0
                zones.append({
                    "sourceId": str(r.get("sourceId") or f"{mp}:{kind}:{r.get('EntityID') or 0}"),
                    "kind": kind,
                    "map": mp,
                    "sx": sx,
                    "sy": sy,
                    "sz": sz,
                    "radius": rad,
                    "height": hgt,
                    "unlockFlag": unlock_flag,
                })
        except Exception:
            zones = []
    _SPIRITSPRING_FALL_ZONES_CACHE[world] = zones
    return zones


def _match_torrent_spring_drop_zone(world: str, bx: float, by: float, bz: float) -> dict | None:
    """Match a torrent_spring_drop landing point (ER world coords) against verified MountJumpFall cylinders."""
    zones = _get_spiritspring_fall_zones(world)
    best_zone: dict | None = None
    best_over = 1e9
    for z in zones:
        dy = by - z["sy"]
        if dy < -6.0 or dy > z["height"] + 4.0:
            continue
        over = math.hypot(bx - z["sx"], bz - z["sz"]) - z["radius"]
        if over <= 0.5 and over < best_over:
            best_over = over
            best_zone = z
    return best_zone


def _torrent_spring_drop_allowed(world: str, bx: float, by: float, bz: float, open_flags=None) -> tuple[bool, dict | None]:
    """Return (allowed, matched_zone) for a torrent_spring_drop landing point.

    Rejects unanchored/outside-cylinder landings AND cairn-sealed LockedMountJumpFall landings
    whose EnableEventFlagID is not present in open_flags.
    """
    zone = _match_torrent_spring_drop_zone(world, bx, by, bz)
    if zone is None:
        return False, None
    uf = zone["unlockFlag"]
    if uf:
        if not open_flags:
            return False, zone
        if uf not in open_flags and str(uf) not in open_flags:
            return False, zone
    return True, zone


def _torrent_jump_limits(nb, fallback):
    # The production overlay contains changed tiles; its unchanged movement profile lives beside it.
    profile_root = nb.with_name("navblocks") if nb.name == "navblocks-prod" else None
    for base in (nb, profile_root, fallback):
        if base is None or not (base / "capability.json").is_file():
            continue
        profile = json.loads((base / "capability.json").read_text(encoding="utf-8-sig")).get("torrent") or {}
        if not profile.get("enabled"):
            break
        up = max(float(profile.get("jumpUp", 0)), float(profile.get("doubleJumpUp", 0)))
        gap = float(profile.get("jumpGap", 0))
        if math.isfinite(up) and math.isfinite(gap) and up > 0 and gap > 0:
            return up, gap
    return 0.0, 0.0


# R216 (Ticket 20261206-214028-debbdde6): Giant stationary NPCs not baked into static map collision
# whose solid bodies block direct walking routes past them. Skipped when start or target lies inside
# the cylinder so routing TO the NPC itself (e.g. npc.great-jar.arsenal) stays completely unaffected.
# R217 (Ticket ext-20261207-100925-292880f2): Thin interior wooden partition walls in Fort Faroth
# upper rafters (m60_51_39_00, y=271.0..274.8) separating native navmesh Comp 483 (west/start) and
# Comp 484 (east/giant rat/second ladder). Baked overworld 0.5m voxels bridge across these thin planks;
# enforcing these barriers routes cleanly via curated jump faroth.rafter-opening + ladder:1051391582.
# Paired with curated_fusion (not ERNAV_DEV_STRICT=1) because faroth.rafter-opening is curated.
_OVERWORLD_THIN_WALL_BARRIERS = (
    {
        "id": "faroth.rafter-wall.a",
        "map": "m60_00_00_00",
        "position": [12994.3, 271.0, 10083.15],
        "yaw": -48.366,
        "halfWidth": 4.215,
        "halfDepth": 0.22,
        "height": 3.8,
        "state": "closed",
        "rotation": None,
        "staticBarrier": True,
    },
    {
        "id": "faroth.rafter-wall.b",
        "map": "m60_00_00_00",
        "position": [12995.05, 271.0, 10088.35],
        "yaw": -135.0,
        "halfWidth": 2.899,
        "halfDepth": 0.22,
        "height": 3.8,
        "state": "closed",
        "rotation": None,
        "staticBarrier": True,
    },
    {
        "id": "faroth.rafter-wall.c",
        "map": "m60_00_00_00",
        "position": [12995.2, 271.0, 10092.65],
        "yaw": -45.644,
        "halfWidth": 3.147,
        "halfDepth": 0.22,
        "height": 3.8,
        "state": "closed",
        "rotation": None,
        "staticBarrier": True,
    },
)


_STATIONARY_GIANT_NPC_EXCLUSIONS = (
    # Great Jar (m60_47_41_00, entity 1047410700, c4492) in front of Caelid Colosseum:
    ("m60_00_00_00", 12022.592, 145.064, 10617.071, 7.2, -3.0, 14.0),
    # Shadow Keep main approach sheer rock cliff corner (ticket 20261211-101139-0c4546bd, m61_48_47_00):
    ("m61_00_00_00", 12392.5, 437.5, 11934.5, 5.2, -3.0, 8.0),
)


def _filter_torrent_jumps(keep, selected, data, indices, destinations, clearance, limits, is_candidate=None):
    # A spring is a separately bound action. An edge tagged torrent_jump
    # cannot borrow the spring's reach just because its takeoff is nearby.
    # Also forbid upward Torrent climbs onto narrow wall-hugging strips (clr >= 2)
    # or sheer vertical wall climbs (dz > 2.6m with dxz < 0.75m), such as jumping
    # straight up sheer exterior ruin walls (ticket 20261202-214640-bd58f1c1).
    # Unverified candidate Torrent jumps at the razor edge of the theoretical 8.5m
    # horizontal or 4.98m vertical limit (e.g. 8.49m chasm hops in Ancient Ruins of Rauh,
    # ticket 20261203-164208-6ae6a216; +4.83m/+4.79m sheer cliff climbs in Castle Morne
    # Rampart, ticket 20261205-133656-c9692754; +4.96m climb in Stormgate, ticket
    # 20261205-125340-999109ab) are not reliably passable for normal players; cap
    # unverified candidate jumps at 7.5m horizontal / 3.8m vertical while preserving
    # field/video/game-verified jumps up to the full capability limit.
    rows = np.flatnonzero(keep & selected)
    if not len(rows):
        return
    i = indices[rows]
    up, gap = limits
    dz = data["by"][i] - data["ay"][i]
    dx = data["bx"][i] - data["ax"][i]
    d_z = data["bz"][i] - data["az"][i]
    dxz_sq = dx * dx + d_z * d_z
    dst_clr = clearance[destinations[rows]]
    upward_wall_cheese = (dz > 1.2) & ((dst_clr >= 2) | ((dz > 2.6) & (dxz_sq < 0.75 * 0.75)))
    if is_candidate is not None and gap > 0:
        cand_rows = np.asarray(is_candidate, dtype=bool)[rows]
        max_gap = np.where(cand_rows, min(gap, 7.5) + 0.05, gap + 0.05)
        max_up = np.where(cand_rows, min(up, 3.8) + 0.05, up + 0.05)
    else:
        max_gap = gap + 0.05
        max_up = up + 0.05
    keep[rows] &= ((up > 0) & (gap > 0) & (dz <= max_up)
                   & (dxz_sq <= max_gap * max_gap)
                   & ~upward_wall_cheese
                   & _ordinary_drop_allowed(dz, dst_clr))


def _load_overworld_static(tile_world="m60"):
    """Load overworld metadata, vias, regions, transitions, and (when enabled) lazy per-tile link shards."""
    global _OW_STATIC_CACHE, _OW_M61_STATIC_CACHE
    _sync_ow_mode_caches()
    if tile_world == "m61" and _OW_M61_STATIC_CACHE is not None:
        return _OW_M61_STATIC_CACHE
    if tile_world != "m61" and _OW_STATIC_CACHE is not None:
        return _OW_STATIC_CACHE
    avail = available_overworld_blocks(tile_world)
    nb, fb_nb = _overworld_nb_pair(tile_world)
    root = _tools_ernav_root()
    if not avail or nb is None or root is None:
        return None
    _ensure_ernav_imports()
    from ernav import blockroute as br
    from ernav.blocks import Block

    ld = nb / "links" / "foot-default"
    use_shards = os.environ.get("ERNAV_OW_SHARDS", "1").strip() != "0"
    shard_cache = None
    L = None
    if use_shards:
        try:
            import ernav_ow_shards as ows
            sdir = ows.shard_dir_for(_REPO_ROOT, nb, tile_world)
            if not ows.shards_ready(sdir):
                sdir = ows.build_shards(_REPO_ROOT, nb, tile_world)
            if ows.shards_ready(sdir):
                max_sh = int(os.environ.get("ERNAV_OW_SHARD_CACHE", "36"))
                shard_cache = ows.OverworldLinkShardCache(sdir, max_shards=max_sh)
                meta = shard_cache.meta
                ids = list(meta["blocks"])
                types_list = list(meta["types"])
                statuses_list = list(meta["statuses"])
                conds_list = list(meta["conds"])
        except Exception:
            shard_cache = None

    if shard_cache is None:
        import slim_formats as _sf
        if (ld / "links.elkz").is_file():
            L = _sf.decode_links_elkz(ld / "links.elkz")
        else:
            z = np.load(ld / "links.npz", allow_pickle=False)
            L = {k: z[k] for k in z.files}
            z.close()
        ids = [str(x) for x in L["blocks"]]
        types_list = [str(x) for x in L["types"]]
        statuses_list = [str(x) for x in L["statuses"]]
        conds_list = [str(x) for x in L["conds"]]

    id_to_bi = {b: i for i, b in enumerate(ids)}
    vf = ld / "vias.json"
    vias = {int(k): v for k, v in json.loads(vf.read_text(encoding="utf-8")).items()} if vf.exists() else {}
    rg_file = ld / "regions.json"
    rg_doc = json.loads(rg_file.read_text(encoding="utf-8")) if rg_file.is_file() else {}
    fby, vby = {}, {}
    if isinstance(rg_doc, dict):
        for bb, p in rg_doc.get("field", ()):
            fby.setdefault(str(bb), []).append(int(p))
        for bb, p in rg_doc.get("video", ()):
            vby.setdefault(str(bb), []).append(int(p))
    tr_path = None
    if tile_world == "m61":
        for cand_tr in [nb / "transitions.json", (fb_nb / "transitions.json" if fb_nb else None), *[r / "data" / "export" / "transitions-m61.json" for r in _all_ernav_roots()]]:
            if cand_tr is not None and cand_tr.is_file():
                tr_path = cand_tr
                break
    else:
        for r in _all_ernav_roots():
            cand_tr = r / "data" / "export" / "transitions.json"
            if cand_tr.is_file():
                tr_path = cand_tr
                break
    tr = {}
    tr_at = {}
    if tr_path is not None and tr_path.is_file():
        for t in json.loads(tr_path.read_text(encoding="utf-8")):
            tr[t["id"]] = t
            if t.get("a") and t.get("b"):
                ka = tuple(round(float(v), 1) for v in t["a"])
                kb = tuple(round(float(v), 1) for v in t["b"])
                tr_at[(ka, kb)] = (t["id"], "a->b")
                tr_at[(kb, ka)] = (t["id"], "b->a")
    st_obj = {
        "torrent_jump_limits": _torrent_jump_limits(nb, fb_nb),
        "tile_world": tile_world,
        "nb": nb,
        "fb_nb": fb_nb,
        "br": br,
        "Block": Block,
        "L": L,
        "shards": shard_cache,
        "ids": ids,
        "id_to_bi": id_to_bi,
        "types": types_list,
        "statuses": statuses_list,
        "conds": conds_list,
        "vias": vias,
        "fby": fby,
        "vby": vby,
        "tr": tr,
        "tr_at": tr_at,
    }
    if tile_world == "m61":
        _OW_M61_STATIC_CACHE = st_obj
    else:
        _OW_STATIC_CACHE = st_obj
    return st_obj


def _load_torrent_forbidden_zones():
    global _TORRENT_ZONES_CACHE, _TORRENT_ZONES_SIG
    sig = _guides_mtime_sig(("torrent-forbidden-zones.json",))
    if _TORRENT_ZONES_CACHE is not None and _TORRENT_ZONES_SIG == sig:
        return _TORRENT_ZONES_CACHE
    p = _GUIDES_DIR / "torrent-forbidden-zones.json"
    if not p.is_file():
        _TORRENT_ZONES_CACHE = {"boxes": np.zeros((0, 6), dtype=np.float64), "forbidShapes": (), "allowShapes": ()}
        _TORRENT_ZONES_SIG = sig
        return _TORRENT_ZONES_CACHE
    try:
        doc = json.loads(p.read_text(encoding="utf-8-sig"))
        boxes = np.asarray(doc.get("forbidBoxes") or (), dtype=np.float64)
        if boxes.ndim != 2 or boxes.shape[1] != 6:
            boxes = np.zeros((0, 6), dtype=np.float64)
        obj = {
            "boxes": boxes,
            "forbidShapes": tuple(doc.get("forbidShapes") or ()),
            "allowShapes": tuple(doc.get("allowShapes") or ()),
        }
    except Exception:
        obj = {"boxes": np.zeros((0, 6), dtype=np.float64), "forbidShapes": (), "allowShapes": ()}
    _TORRENT_ZONES_CACHE = obj
    _TORRENT_ZONES_SIG = sig
    return obj


def _shapes_mask(cx, cy, cz, shapes):
    out = np.zeros(len(cx), dtype=bool)
    if not shapes or not len(cx):
        return out
    x_lo, x_hi = float(cx.min()), float(cx.max())
    y_lo, y_hi = float(cy.min()), float(cy.max())
    z_lo, z_hi = float(cz.min()), float(cz.max())
    for sh in shapes:
        pos = sh.get("pos") or ()
        sz = sh.get("size") or {}
        if len(pos) != 3:
            continue
        px, py, pz = float(pos[0]), float(pos[1]), float(pos[2])
        h = float(sz.get("Height") or 0.0)
        if y_hi < py - 0.8 or y_lo > py + h + 0.8:
            continue
        rad_max = max(float(sz.get("Radius") or 0.0), 0.5 * math.hypot(float(sz.get("Width") or 0.0), float(sz.get("Depth") or 0.0))) + 1.0
        if x_hi < px - rad_max or x_lo > px + rad_max or z_hi < pz - rad_max or z_lo > pz + rad_max:
            continue
        ym = (cy >= py - 0.5) & (cy <= py + h + 0.5)
        if not np.any(ym):
            continue
        dx = cx - px
        dz = cz - pz
        if sh.get("shape") == "Cylinder":
            r = float(sz.get("Radius") or 0.0) + 0.35
            out |= ym & ((dx * dx + dz * dz) <= r * r)
        else:
            # FromSoftware RY row-vector rotation: local->world is R(rotY); inverse world->local is R(-rotY),
            # i.e. lx = dx*cos(ry) - dz*sin(ry), lz = dx*sin(ry) + dz*cos(ry) with ang = +radians(rotY).
            ang = math.radians(float(sh.get("rotY") or 0.0))
            c, s = math.cos(ang), math.sin(ang)
            lx = dx * c - dz * s
            lz = dx * s + dz * c
            hw = 0.5 * float(sz.get("Width") or 0.0) + 0.35
            hd = 0.5 * float(sz.get("Depth") or 0.0) + 0.35
            out |= ym & (np.abs(lx) <= hw) & (np.abs(lz) <= hd)
    return out


def is_ow_point_torrent_forbidden(pt_guide) -> bool:
    """Return True if a Guide overworld coordinate [x, y, z] lies in a native Torrent-forbidden zone."""
    if not (isinstance(pt_guide, (list, tuple)) and len(pt_guide) == 3):
        return False
    cx = np.array([float(pt_guide[0]) + 128.0], dtype=np.float64)
    cy = np.array([float(pt_guide[1])], dtype=np.float64)
    cz = np.array([float(pt_guide[2]) + 128.0], dtype=np.float64)
    return bool(_torrent_zone_forbid_mask(cx, cy, cz)[0])


def _torrent_zone_forbid_mask(cx, cy, cz):
    n = len(cx)
    if n == 0:
        return np.zeros(0, dtype=bool)
    zdoc = _load_torrent_forbidden_zones()
    boxes = zdoc["boxes"]
    forbid = np.zeros(n, dtype=bool)
    if len(boxes):
        x_lo, x_hi = float(cx.min()), float(cx.max())
        y_lo, y_hi = float(cy.min()), float(cy.max())
        z_lo, z_hi = float(cz.min()), float(cz.max())
        hit = boxes[
            (boxes[:, 3] >= x_lo) & (boxes[:, 0] <= x_hi)
            & (boxes[:, 4] >= y_lo) & (boxes[:, 1] <= y_hi)
            & (boxes[:, 5] >= z_lo) & (boxes[:, 2] <= z_hi)
        ]
        for bx0, by0, bz0, bx1, by1, bz1 in hit:
            forbid |= (cx >= bx0) & (cx <= bx1) & (cy >= by0) & (cy <= by1) & (cz >= bz0) & (cz <= bz1)
    forbid |= _shapes_mask(cx, cy, cz, zdoc["forbidShapes"])
    if np.any(forbid) and zdoc["allowShapes"]:
        forbid &= ~_shapes_mask(cx, cy, cz, zdoc["allowShapes"])
    return forbid


def _get_ow_block(bid, st):
    cache = _OW_M61_BLOCK_CACHE if st.get("tile_world") == "m61" else _OW_BLOCK_CACHE
    if bid in cache:
        cache.move_to_end(bid)
        return cache[bid]
    nb = st["nb"]
    fb_nb = st.get("fb_nb") or nb
    import slim_formats as _sf
    src_nb = nb if _sf.has_ernav_block(nb / "blocks" / bid) else fb_nb
    if not _sf.has_ernav_block(src_nb / "blocks" / bid):
        return None
    blk = None
    if st.get("shards") is not None:
        try:
            import ernav_ow_shards as ows
            blk = ows.ensure_compact_block(_REPO_ROOT, nb, st.get("tile_world", "m60"), bid, st["Block"], fallback_nb=fb_nb)
        except Exception:
            blk = None
    if blk is None:
        blk = st["Block"](bid, root=src_nb)
    tf = nb / "torrent" / f"{bid}.npz"
    if not tf.is_file() and fb_nb is not None:
        tf = fb_nb / "torrent" / f"{bid}.npz"
    no_ride = np.zeros(blk.n, bool)
    if tf.is_file():
        zr = np.load(tf)["noRide"]
        if len(zr) == blk.n:
            no_ride = zr
        elif len(zr) > 0 and np.any(zr) and fb_nb is not None and _sf.has_ernav_block(fb_nb / "blocks" / bid) and blk.n > 0:
            try:
                fb_blk = st["Block"](bid, root=fb_nb)
                if fb_blk.n == len(zr):
                    nr_idx = np.flatnonzero(zr)
                    ok_idx = np.flatnonzero(~zr)
                    if len(nr_idx):
                        from scipy.spatial import cKDTree as _cKDTree
                        pts_fb = np.column_stack((fb_blk.cx, fb_blk.cy * 0.8, fb_blk.cz))
                        pts_cur = np.column_stack((blk.cx, blk.cy * 0.8, blk.cz))
                        d_nr_k, _ = _cKDTree(pts_fb[nr_idx]).query(pts_cur, distance_upper_bound=5.0)
                        cand_nr = np.flatnonzero(d_nr_k <= 4.5)
                        if len(cand_nr):
                            if len(ok_idx):
                                d_ok_k, _ = _cKDTree(pts_fb[ok_idx]).query(pts_cur[cand_nr])
                                no_ride[cand_nr[d_nr_k[cand_nr] < d_ok_k]] = True
                            else:
                                no_ride[cand_nr] = True
            except Exception:
                pass
    blk, no_ride = _subdivide_ow_block(blk, no_ride)
    tf_zone_mask = _torrent_zone_forbid_mask(blk.cx, blk.cy, blk.cz)
    if np.any(tf_zone_mask):
        no_ride = np.asarray(no_ride, dtype=bool) | tf_zone_mask
    cache[bid] = (blk, no_ride)
    while len(cache) > _MAX_CACHED_OW_BLOCKS:
        cache.popitem(last=False)
    return blk, no_ride


_OW_SUBDIV_MAX_SIDE = 16.0


def _ow_sample_floor_nearest(blk, sx, sy, sz, tol=1.2):
    """Vectorized nearest floor layer within +-tol of sy; keeps sy where no cell matches."""
    out = np.asarray(sy, dtype=np.float64).copy()
    n = len(sx)
    if n == 0 or blk.bw <= 0 or blk.bh <= 0:
        return out
    cf = blk.cells_floor if hasattr(blk, "cells_floor") else blk.cells["floor"]
    cx_i = np.floor((sx - blk.ox) / blk.cs).astype(np.int32)
    cz_i = np.floor((sz - blk.oz) / blk.cs).astype(np.int32)
    inb = (cx_i >= 0) & (cx_i < blk.bw) & (cz_i >= 0) & (cz_i < blk.bh)
    idx = np.flatnonzero(inb)
    if not len(idx):
        return out
    c = cz_i[idx] * blk.bw + cx_i[idx]
    k0 = blk.first[c]
    cnt = blk.first[c + 1] - k0
    max_layers = int(cnt.max()) if len(cnt) else 0
    best_d = np.full(len(idx), float(tol) + 1e-6, dtype=np.float64)
    best_y = out[idx].copy()
    sy_i = sy[idx]
    for step in range(max_layers):
        rem = cnt > step
        if not np.any(rem):
            break
        ir = np.flatnonzero(rem)
        fy = cf[k0[ir] + step].astype(np.float64)
        dy = np.abs(fy - sy_i[ir])
        better = dy < best_d[ir]
        if np.any(better):
            ib = ir[better]
            best_d[ib] = dy[better]
            best_y[ib] = fy[better]
    out[idx] = best_y
    return out


def _map_ow_poly_ids(blk, orig_p, px, pz):
    """Map pre-subdivision polygon indices in blk to subdivided polygon indices via (px, pz)."""
    p = np.asarray(orig_p, dtype=np.int32)
    sm = blk.B.get("_sub_map")
    if sm is None or len(p) == 0:
        return p
    sub_start, nx, nz, rx0_o, rz0_o, dx_o, dz_o, orig_n = sm
    p_cl = np.clip(p, 0, orig_n - 1)
    nx_p = nx[p_cl]
    nz_p = nz[p_cl]
    res = sub_start[p_cl].copy()
    split_m = (nx_p > 1) | (nz_p > 1)
    if np.any(split_m):
        ps = p_cl[split_m]
        ix = np.clip(
            np.floor((np.asarray(px[split_m], dtype=np.float64) - rx0_o[ps]) / np.maximum(dx_o[ps], 1e-6)).astype(np.int32),
            0,
            nx[ps] - 1,
        )
        iz = np.clip(
            np.floor((np.asarray(pz[split_m], dtype=np.float64) - rz0_o[ps]) / np.maximum(dz_o[ps], 1e-6)).astype(np.int32),
            0,
            nz[ps] - 1,
        )
        res[split_m] = sub_start[ps] + iz * nx[ps] + ix
    return res


def _subdivide_ow_block(blk, no_ride, max_side: float = _OW_SUBDIV_MAX_SIDE):
    """In-memory subdivision of overly elongated overworld rectangles (e.g. 0.25m x 250m Liurnia lake strips).

    Zero disk format changes: rebuilds sub-polygon geometry + internal/neighbor adjacency in RAM
    and stores O(1) vectorized _sub_map so link shards/L fp/tp endpoints map to exact sub-polys.
    """
    if blk is None or getattr(blk, "n", 0) <= 0:
        return blk, no_ride
    if blk.B.get("_subdivided_max_side") is not None:
        return blk, no_ride
    orig_n = int(blk.n)
    orig_rx0 = np.asarray(blk.rx0, dtype=np.float64)
    orig_rx1 = np.asarray(blk.rx1, dtype=np.float64)
    orig_rz0 = np.asarray(blk.rz0, dtype=np.float64)
    orig_rz1 = np.asarray(blk.rz1, dtype=np.float64)
    w = orig_rx1 - orig_rx0
    h = orig_rz1 - orig_rz0
    nx = np.maximum(1, np.ceil(w / float(max_side) - 1e-6).astype(np.int32))
    nz = np.maximum(1, np.ceil(h / float(max_side) - 1e-6).astype(np.int32))
    cnt = nx * nz
    if not np.any(cnt > 1):
        blk.B["_subdivided_max_side"] = float(max_side)
        blk.B["_sub_map"] = None
        return blk, no_ride

    sub_start = np.empty(orig_n, dtype=np.int32)
    sub_start[0] = 0
    if orig_n > 1:
        np.cumsum(cnt[:-1], out=sub_start[1:])
    new_n = int(sub_start[-1] + cnt[-1])
    parent_of = np.repeat(np.arange(orig_n, dtype=np.int32), cnt)
    loc_idx = np.arange(new_n, dtype=np.int32) - np.repeat(sub_start, cnt)
    nx_rep = nx[parent_of]
    nz_rep = nz[parent_of]
    ix = loc_idx % nx_rep
    iz = loc_idx // nx_rep
    dx_orig = w / nx
    dz_orig = h / nz
    dx_rep = dx_orig[parent_of]
    dz_rep = dz_orig[parent_of]

    new_rx0 = orig_rx0[parent_of] + ix * dx_rep
    new_rx1 = np.where(ix == nx_rep - 1, orig_rx1[parent_of], new_rx0 + dx_rep)
    new_rz0 = orig_rz0[parent_of] + iz * dz_rep
    new_rz1 = np.where(iz == nz_rep - 1, orig_rz1[parent_of], new_rz0 + dz_rep)
    new_cx = 0.5 * (new_rx0 + new_rx1)
    new_cz = 0.5 * (new_rz0 + new_rz1)
    new_cy = np.asarray(blk.cy, dtype=np.float64)[parent_of]

    adj_parts = []
    # 1. Internal grid adjacency within each subdivided rectangle (vectorized)
    mx_int = np.flatnonzero(ix < nx_rep - 1).astype(np.int32)
    if len(mx_int):
        adj_parts.append(np.column_stack((mx_int, mx_int + 1)))
    mz_int = np.flatnonzero(iz < nz_rep - 1).astype(np.int32)
    if len(mz_int):
        adj_parts.append(np.column_stack((mz_int, mz_int + nx_rep[mz_int])))

    # 2. Remap original cross-polygon adjacency
    A_orig = np.asarray(blk.B.get("adjacency"), dtype=np.int32).reshape(-1, 2)
    if len(A_orig):
        u_all = A_orig[:, 0]
        v_all = A_orig[:, 1]
        plain = (cnt[u_all] == 1) & (cnt[v_all] == 1)
        if np.any(plain):
            adj_parts.append(np.column_stack((sub_start[u_all[plain]], sub_start[v_all[plain]])))
        if not np.all(plain):
            ut = u_all[~plain]
            vt = v_all[~plain]
            ox0 = np.maximum(orig_rx0[ut], orig_rx0[vt])
            ox1 = np.minimum(orig_rx1[ut], orig_rx1[vt])
            oz0 = np.maximum(orig_rz0[ut], orig_rz0[vt])
            oz1 = np.minimum(orig_rz1[ut], orig_rz1[vt])
            ox_lo = np.where(ox0 <= ox1, ox0, 0.5 * (ox0 + ox1))
            ox_hi = np.where(ox0 <= ox1, ox1, ox_lo)
            oz_lo = np.where(oz0 <= oz1, oz0, 0.5 * (oz0 + oz1))
            oz_hi = np.where(oz0 <= oz1, oz1, oz_lo)

            def _axis_range(lo_v, hi_v, r0_a, d_a, n_a):
                inv_d = 1.0 / np.maximum(d_a, 1e-6)
                i0 = np.clip(np.floor((lo_v - r0_a + 1e-3) * inv_d).astype(np.int32), 0, n_a - 1)
                i1 = np.clip(np.ceil((hi_v - r0_a - 1e-3) * inv_d).astype(np.int32) - 1, 0, n_a - 1)
                return np.minimum(i0, i1), np.maximum(i0, i1)

            ix0_u, ix1_u = _axis_range(ox_lo, ox_hi, orig_rx0[ut], dx_orig[ut], nx[ut])
            iz0_u, iz1_u = _axis_range(oz_lo, oz_hi, orig_rz0[ut], dz_orig[ut], nz[ut])
            ix0_v, ix1_v = _axis_range(ox_lo, ox_hi, orig_rx0[vt], dx_orig[vt], nx[vt])
            iz0_v, iz1_v = _axis_range(oz_lo, oz_hi, orig_rz0[vt], dz_orig[vt], nz[vt])

            one2one = (ix0_u == ix1_u) & (iz0_u == iz1_u) & (ix0_v == ix1_v) & (iz0_v == iz1_v)
            if np.any(one2one):
                su_1 = sub_start[ut[one2one]] + iz0_u[one2one] * nx[ut[one2one]] + ix0_u[one2one]
                sv_1 = sub_start[vt[one2one]] + iz0_v[one2one] * nx[vt[one2one]] + ix0_v[one2one]
                adj_parts.append(np.column_stack((su_1, sv_1)))
            multi_pos = np.flatnonzero(~one2one)
            if len(multi_pos):
                mu_out, mv_out = [], []
                ss_l = sub_start.tolist()
                nx_l = nx.tolist()
                nrx0_l = new_rx0.tolist()
                nrx1_l = new_rx1.tolist()
                nrz0_l = new_rz0.tolist()
                nrz1_l = new_rz1.tolist()
                ncx_l = new_cx.tolist()
                ncz_l = new_cz.tolist()
                for kp in multi_pos.tolist():
                    uu = int(ut[kp])
                    vv = int(vt[kp])
                    ssu, ssv = ss_l[uu], ss_l[vv]
                    nxu, nxv = nx_l[uu], nx_l[vv]
                    ixu0, ixu1 = int(ix0_u[kp]), int(ix1_u[kp])
                    izu0, izu1 = int(iz0_u[kp]), int(iz1_u[kp])
                    ixv0, ixv1 = int(ix0_v[kp]), int(ix1_v[kp])
                    izv0, izv1 = int(iz0_v[kp]), int(iz1_v[kp])
                    us = [ssu + jz * nxu + jx for jz in range(izu0, izu1 + 1) for jx in range(ixu0, ixu1 + 1)]
                    vs = [ssv + jz * nxv + jx for jz in range(izv0, izv1 + 1) for jx in range(ixv0, ixv1 + 1)]
                    emitted = False
                    for su in us:
                        ux0, ux1, uz0, uz1 = nrx0_l[su], nrx1_l[su], nrz0_l[su], nrz1_l[su]
                        for sv in vs:
                            if (ux0 <= nrx1_l[sv] + 0.02 and nrx0_l[sv] <= ux1 + 0.02
                                    and uz0 <= nrz1_l[sv] + 0.02 and nrz0_l[sv] <= uz1 + 0.02):
                                mu_out.append(su)
                                mv_out.append(sv)
                                emitted = True
                    if not emitted and us and vs:
                        best_d2 = 1e30
                        best_pair = (us[0], vs[0])
                        for su in us:
                            cxu, czu = ncx_l[su], ncz_l[su]
                            for sv in vs:
                                d2 = (cxu - ncx_l[sv]) ** 2 + (czu - ncz_l[sv]) ** 2
                                if d2 < best_d2:
                                    best_d2 = d2
                                    best_pair = (su, sv)
                        mu_out.append(best_pair[0])
                        mv_out.append(best_pair[1])
                if mu_out:
                    adj_parts.append(np.column_stack((np.asarray(mu_out, dtype=np.int32), np.asarray(mv_out, dtype=np.int32))))

    new_adj = np.vstack(adj_parts).astype(np.int32, copy=False) if adj_parts else np.zeros((0, 2), dtype=np.int32)
    blk.n = new_n
    blk.cx = new_cx
    blk.cy = new_cy
    blk.cz = new_cz
    blk.rx0 = new_rx0
    blk.rx1 = new_rx1
    blk.rz0 = new_rz0
    blk.rz1 = new_rz1
    blk.clr = np.asarray(blk.clr)[parent_of]
    blk.native = np.asarray(blk.native)[parent_of]
    blk.region_cells = np.asarray(blk.region_cells)[parent_of]
    old_gate = getattr(blk, "gate", None)
    if old_gate is not None:
        old_gi = getattr(blk, "_gate_items", None)
        if old_gi is not None and len(old_gi) == 0 and not any(g is not None for g in old_gate):
            blk.gate = [None] * new_n
            blk._gate_items = []
        else:
            new_gate = [old_gate[int(p)] for p in parent_of]
            blk.gate = new_gate
            if hasattr(blk, "_gate_items"):
                blk._gate_items = [(pi, gs) for pi, gs in enumerate(new_gate) if gs and gs != "breakable"]
    for ck in ("_rect", "_rx0_idx", "_col16", "_dir_adj", "_dir_k_loc", "_door_adj_cache", "_mac_cache"):
        blk.B.pop(ck, None)
    blk.B["adjacency"] = new_adj
    blk.B["_subdivided_max_side"] = float(max_side)
    blk.B["_sub_map"] = (sub_start, nx, nz, orig_rx0, orig_rz0, dx_orig, dz_orig, orig_n)
    if not blk.B.get("_ow_sub_wrapped"):
        if hasattr(blk, "__dict__"):
            if hasattr(blk, "resolve_many"):
                _orig_ow_rm = blk.resolve_many

                def _wrapped_ow_rm(pts, *args, _orig=_orig_ow_rm, _b=blk, _on=orig_n, **kwargs):
                    pa = np.asarray(pts, dtype=np.float64)
                    r = _orig(pa, *args, **kwargs)
                    if len(r) == 0:
                        return r
                    r_i = np.asarray(r, dtype=np.int64)
                    out_r = r_i.copy()
                    vm = (r_i >= 0) & (r_i < _on)
                    if np.any(vm):
                        out_r[vm] = _map_ow_poly_ids(_b, r_i[vm], pa[vm, 0], pa[vm, 2])
                    return out_r

                blk.resolve_many = _wrapped_ow_rm
            if hasattr(blk, "poly_at"):
                _orig_ow_pa = blk.poly_at

                def _wrapped_ow_pa(x, y, z, _orig=_orig_ow_pa, _b=blk, _on=orig_n):
                    p0 = int(_orig(x, y, z))
                    if p0 < 0 or p0 >= _on:
                        return p0
                    return int(_map_ow_poly_ids(_b, np.array([p0], dtype=np.int32), np.array([float(x)]), np.array([float(z)]))[0])

                blk.poly_at = _wrapped_ow_pa
        blk.B["_ow_sub_wrapped"] = True
    new_no_ride = np.asarray(no_ride, dtype=bool)[parent_of]
    return blk, new_no_ride


def _ow_points_hit_solid_wall(blk, sx, sy, sz, floor_tol=0.95, wall_lo=1.5, wall_hi=14.0):
    """Vectorized check: True when (sx, sy, sz) has no walkable floor within +-floor_tol
    AND the column is either empty (solid obstacle) or has solid structure overhead in [y+wall_lo, y+wall_hi].
    Used to reject short flat native_walk links piercing solid masonry abutments/walls (e.g. Gate Town Bridge)
    at wall_hi=14.0m (safe for legacy ernav-block-2 tiles under high cliffs/overhangs), and at wall_hi=60.0m
    for overworld funnel chord / goal occlusion checks (e.g. Castle Sol 20-25m tall ramparts/Church walls).
    """
    n = len(sx)
    if n == 0 or blk.bw <= 0 or blk.bh <= 0:
        return np.zeros(n, dtype=bool)
    cf = blk.cells_floor if hasattr(blk, "cells_floor") else blk.cells["floor"]
    cx_i = np.floor((sx - blk.ox) / blk.cs).astype(np.int32)
    cz_i = np.floor((sz - blk.oz) / blk.cs).astype(np.int32)
    inb = (cx_i >= 0) & (cx_i < blk.bw) & (cz_i >= 0) & (cz_i < blk.bh)
    hit_wall = np.zeros(n, dtype=bool)
    idx = np.flatnonzero(inb)
    if not len(idx):
        return hit_wall
    c = cz_i[idx] * blk.bw + cx_i[idx]
    k0 = blk.first[c]
    cnt = blk.first[c + 1] - k0
    max_layers = int(cnt.max()) if len(cnt) else 0
    has_floor = np.zeros(len(idx), dtype=bool)
    has_over = np.zeros(len(idx), dtype=bool)
    sy_i = sy[idx]
    for step in range(max_layers):
        rem = cnt > step
        if not np.any(rem):
            break
        ir = np.flatnonzero(rem)
        fy = cf[k0[ir] + step]
        dy = fy - sy_i[ir]
        has_floor[ir] |= np.abs(dy) <= floor_tol
        has_over[ir] |= (dy >= wall_lo) & (dy <= wall_hi)
    hit_wall[idx] = (~has_floor) & ((cnt == 0) | has_over)
    return hit_wall


def _ow_points_have_floor(blk, sx, sy, sz, tol=0.85):
    """Vectorized equivalent of (blk.floor_at(x, y, z, up=tol, down=tol) is not None)."""
    n = len(sx)
    if n == 0 or blk.bw <= 0 or blk.bh <= 0:
        return np.ones(n, dtype=bool)
    cf = blk.cells_floor if hasattr(blk, "cells_floor") else blk.cells["floor"]
    cx_i = np.floor((sx - blk.ox) / blk.cs).astype(np.int32)
    cz_i = np.floor((sz - blk.oz) / blk.cs).astype(np.int32)
    inb = (cx_i >= 0) & (cx_i < blk.bw) & (cz_i >= 0) & (cz_i < blk.bh)
    ok = ~inb
    idx = np.flatnonzero(inb)
    if not len(idx):
        return ok
    c = cz_i[idx] * blk.bw + cx_i[idx]
    k0 = blk.first[c]
    cnt = blk.first[c + 1] - k0
    max_layers = int(cnt.max()) if len(cnt) else 0
    hit = np.zeros(len(idx), dtype=bool)
    for step in range(max_layers):
        rem = (cnt > step) & (~hit)
        if not np.any(rem):
            break
        ir = np.flatnonzero(rem)
        hit[ir] = np.abs(cf[k0[ir] + step] - sy[idx[ir]]) <= tol
    ok[idx] = hit
    return ok


def _ow_points_have_walkable_poly(blk, sx, sy, sz, tol=0.95):
    """Vectorized check: True iff (sx, sy, sz) hits a walkable voxel cell (poly >= 0) within +-tol.
    Works on both full ernav.blocks.Block (cells_poly) and CompactOwBlock (cells_floor + poly rects)."""
    n = len(sx)
    if n == 0 or blk.bw <= 0 or blk.bh <= 0:
        return np.ones(n, dtype=bool)
    cf = blk.cells_floor if hasattr(blk, "cells_floor") else blk.cells["floor"]
    cp = blk.cells_poly if hasattr(blk, "cells_poly") else (blk.cells["poly"] if hasattr(blk, "cells") else None)
    cx_i = np.floor((sx - blk.ox) / blk.cs).astype(np.int32)
    cz_i = np.floor((sz - blk.oz) / blk.cs).astype(np.int32)
    inb = (cx_i >= 0) & (cx_i < blk.bw) & (cz_i >= 0) & (cz_i < blk.bh)
    ok = ~inb
    idx = np.flatnonzero(inb)
    if not len(idx):
        return ok
    c = cz_i[idx] * blk.bw + cx_i[idx]
    k0 = blk.first[c]
    cnt = blk.first[c + 1] - k0
    max_layers = int(cnt.max()) if len(cnt) else 0
    hit = np.zeros(len(idx), dtype=bool)
    for step in range(max_layers):
        rem = (cnt > step) & (~hit)
        if not np.any(rem):
            break
        ir = np.flatnonzero(rem)
        k_s = k0[ir] + step
        if cp is not None:
            hit[ir] = (cp[k_s] >= 0) & (np.abs(cf[k_s] - sy[idx[ir]]) <= tol)
        else:
            hit[ir] = np.abs(cf[k_s] - sy[idx[ir]]) <= tol
    if cp is None and np.any(hit) and blk.n > 0:
        # On CompactOwBlock (no cells_poly), also require (sx, sy, sz) to fall inside a walkable polygon rect
        hi_loc = np.flatnonzero(hit)
        hi_g = idx[hi_loc]
        px_h, py_h, pz_h = sx[hi_g], sy[hi_g], sz[hi_g]
        order = np.argsort(blk.rx0)
        s_rx0 = blk.rx0[order]
        s_rx1 = blk.rx1[order]
        s_rz0 = blk.rz0[order]
        s_rz1 = blk.rz1[order]
        s_cy = blk.cy[order]
        max_w = float(np.max(s_rx1 - s_rx0)) + 0.10
        lo = np.searchsorted(s_rx0, px_h - max_w, side="left")
        hi = np.searchsorted(s_rx0, px_h + 0.05, side="right")
        rect_ok = np.zeros(len(hi_loc), dtype=bool)
        for j in range(len(hi_loc)):
            lj, hj = int(lo[j]), int(hi[j])
            if lj >= hj:
                continue
            xj, yj, zj = float(px_h[j]), float(py_h[j]), float(pz_h[j])
            m_j = (s_rx1[lj:hj] >= xj - 0.05) & (s_rz0[lj:hj] <= zj + 0.05) & (s_rz1[lj:hj] >= zj - 0.05) & (np.abs(s_cy[lj:hj] - yj) <= tol)
            if np.any(m_j):
                rect_ok[j] = True
        hit[hi_loc[~rect_ok]] = False
    ok[idx] = hit
    return ok


def _ow_upward_jump_ceiling_ok(blk, ax, ay, az, bx, by, bz, headroom):
    """Vectorized ceiling-headroom gate for upward overworld jumps (Ticket 20261206-142318-499fe588).
    Rejects upward jumps whose takeoff span (ax, ay, az) sits under a solid ceiling lower than
    (by + headroom) unless the horizontal midpoint at takeoff elevation is clearly open sky
    (ceil >= by + headroom, e.g., jumping horizontally out from under a doorway lintel).
    """
    n = len(ax)
    if n == 0 or blk.bw <= 0 or blk.bh <= 0 or getattr(blk, "_ceil_omitted", False):
        return np.ones(n, dtype=bool)
    cc = getattr(blk, "cells_ceil", None)
    if cc is None:
        cells = getattr(blk, "cells", None)
        if cells is not None and getattr(cells, "dtype", None) is not None and cells.dtype.names and "ceil" in cells.dtype.names:
            cc = cells["ceil"]
    if cc is None:
        return np.ones(n, dtype=bool)
    cf = blk.cells_floor if hasattr(blk, "cells_floor") else blk.cells["floor"]

    def _span_ceil(px, py, pz, y_tol):
        m = len(px)
        found = np.zeros(m, dtype=bool)
        ceil_out = np.full(m, np.inf, dtype=np.float64)
        best_dy = np.full(m, np.inf, dtype=np.float64)
        cx_i = np.floor((px - blk.ox) / blk.cs).astype(np.int32)
        cz_i = np.floor((pz - blk.oz) / blk.cs).astype(np.int32)
        inb = (cx_i >= 0) & (cx_i < blk.bw) & (cz_i >= 0) & (cz_i < blk.bh)
        idx = np.flatnonzero(inb)
        if not len(idx):
            return found, ceil_out, inb
        c = cz_i[idx] * blk.bw + cx_i[idx]
        k0 = blk.first[c]
        cnt = blk.first[c + 1] - k0
        max_layers = int(cnt.max()) if len(cnt) else 0
        py_i = py[idx]
        f_sub = np.zeros(len(idx), dtype=bool)
        c_sub = np.full(len(idx), np.inf, dtype=np.float64)
        d_sub = np.full(len(idx), np.inf, dtype=np.float64)
        for step in range(max_layers):
            rem = cnt > step
            if not np.any(rem):
                break
            ir = np.flatnonzero(rem)
            ks = k0[ir] + step
            dy = np.abs(cf[ks] - py_i[ir])
            better = (dy <= y_tol) & (dy < d_sub[ir])
            if np.any(better):
                ib = ir[better]
                kb = ks[better]
                f_sub[ib] = True
                d_sub[ib] = dy[better]
                c_sub[ib] = cc[kb]
        found[idx] = f_sub
        ceil_out[idx] = c_sub
        return found, ceil_out, inb

    ax64 = np.asarray(ax, dtype=np.float64)
    ay64 = np.asarray(ay, dtype=np.float64)
    az64 = np.asarray(az, dtype=np.float64)
    bx64 = np.asarray(bx, dtype=np.float64)
    by64 = np.asarray(by, dtype=np.float64)
    bz64 = np.asarray(bz, dtype=np.float64)
    hr = np.asarray(headroom, dtype=np.float64)
    need_ceil = by64 + hr

    found_a, ceil_a, _ = _span_ceil(ax64, ay64, az64, 0.85)
    low_a = found_a & np.isfinite(ceil_a) & (ceil_a > ay64 + 0.25) & (ceil_a < 1e6) & (ceil_a < need_ceil)
    ok = np.ones(n, dtype=bool)
    sus = np.flatnonzero(low_a)
    if not len(sus):
        return ok
    mx = 0.5 * (ax64[sus] + bx64[sus])
    mz = 0.5 * (az64[sus] + bz64[sus])
    found_m, ceil_m, inb_m = _span_ceil(mx, ay64[sus], mz, 1.25)
    # Allow only when midpoint is inside this block and has a clear span at takeoff height with open headroom >= need_ceil.
    # If midpoint has low ceiling or no floor span (inside ceiling/wall slab), block the jump.
    mid_clear = inb_m & found_m & (ceil_m >= need_ceil[sus])
    ok[sus[~mid_clear]] = False
    return ok


def _get_blk_rect(blk):
    r = blk.B.get("_rect")
    if r is None:
        r = np.stack([blk.rx0, blk.rz0, blk.rx1, blk.rz1], 1) if blk.n else np.zeros((0, 4), dtype=np.float64)
        blk.B["_rect"] = r
    return r


def _get_blk_rx0_idx(blk):
    bxi = blk.B.get("_rx0_idx")
    if bxi is None:
        if blk.n > 0:
            ord_x = np.argsort(blk.rx0)
            bxi = (
                ord_x,
                blk.rx0[ord_x],
                blk.rx1[ord_x],
                blk.rz0[ord_x],
                blk.rz1[ord_x],
                blk.cy[ord_x],
                blk.region_cells[ord_x],
                float(np.max(blk.rx1 - blk.rx0)),
            )
        else:
            bxi = ()
        blk.B["_rx0_idx"] = bxi
    return bxi


def _get_blk_col16(blk):
    c16 = blk.B.get("_col16")
    if c16 is None:
        if blk.n > 0:
            lx = np.clip(np.floor((blk.cx - blk.ox) / 16.0).astype(np.int32), 0, 15)
            lz = np.clip(np.floor((blk.cz - blk.oz) / 16.0).astype(np.int32), 0, 15)
            col = (lz << 4) | lx
            col_ord = np.argsort(col, kind="mergesort")
            col_sorted = col[col_ord]
            col_ptr = np.searchsorted(col_sorted, np.arange(257, dtype=np.int32))
            col_cx = blk.cx[col_ord]
            col_cy = blk.cy[col_ord]
            col_cz = blk.cz[col_ord]
            col_x0 = np.full(256, 1e18, dtype=np.float64)
            col_x1 = np.full(256, -1e18, dtype=np.float64)
            col_y0 = np.full(256, 1e18, dtype=np.float64)
            col_y1 = np.full(256, -1e18, dtype=np.float64)
            col_z0 = np.full(256, 1e18, dtype=np.float64)
            col_z1 = np.full(256, -1e18, dtype=np.float64)
            for ci in range(256):
                s_c, e_c = int(col_ptr[ci]), int(col_ptr[ci + 1])
                if s_c < e_c:
                    col_x0[ci] = float(col_cx[s_c:e_c].min())
                    col_x1[ci] = float(col_cx[s_c:e_c].max())
                    col_y0[ci] = float(col_cy[s_c:e_c].min())
                    col_y1[ci] = float(col_cy[s_c:e_c].max())
                    col_z0[ci] = float(col_cz[s_c:e_c].min())
                    col_z1[ci] = float(col_cz[s_c:e_c].max())
            c16 = (col_ord, col_ptr, col_cx, col_cy, col_cz, col_x0, col_x1, col_y0, col_y1, col_z0, col_z1)
        else:
            c16 = ()
        blk.B["_col16"] = c16
    return c16


def _get_blk_dir_adj(blk, br):
    da = blk.B.get("_dir_adj")
    if da is None or len(da) < 6:
        A = np.asarray(blk.B["adjacency"], dtype=np.int64).reshape(-1, 2)
        if len(A):
            u_a, v_a = A[:, 0], A[:, 1]
            d_n = np.sqrt(
                (blk.cx[u_a] - blk.cx[v_a]) ** 2
                + (blk.cy[u_a] - blk.cy[v_a]) ** 2
                + (blk.cz[u_a] - blk.cz[v_a]) ** 2
            )
            # Only apply portal-interval projection to flat needle-strip pairs (|dy|<=0.05m and aspect>=4.0)
            # so flat water/plain needle strips (e.g. Liurnia lake) lose artificial centroid offset
            # without under-pricing staggered 3D tiered ruins (e.g. Rauh Ruins 6ae6a216).
            ox0_a = np.maximum(blk.rx0[u_a], blk.rx0[v_a])
            ox1_a = np.minimum(blk.rx1[u_a], blk.rx1[v_a])
            oz0_a = np.maximum(blk.rz0[u_a], blk.rz0[v_a])
            oz1_a = np.minimum(blk.rz1[u_a], blk.rz1[v_a])
            wx_all = np.maximum(0.25, blk.rx1 - blk.rx0)
            wz_all = np.maximum(0.25, blk.rz1 - blk.rz0)
            long_all = np.maximum(wx_all, wz_all)
            needle_all = (long_all >= 12.0) & ((long_all / np.minimum(wx_all, wz_all)) >= 6.0)
            touch_a = (
                (ox0_a <= ox1_a + 0.05) & (oz0_a <= oz1_a + 0.05)
                & (np.abs(blk.cy[u_a] - blk.cy[v_a]) <= 0.02)
                & (needle_all[u_a] | needle_all[v_a])
            )
            if np.any(touch_a):
                dx_p = (
                    np.maximum(0.0, np.maximum(ox0_a - blk.cx[u_a], blk.cx[u_a] - ox1_a))
                    + np.maximum(0.0, np.maximum(ox0_a - blk.cx[v_a], blk.cx[v_a] - ox1_a))
                )
                dz_p = (
                    np.maximum(0.0, np.maximum(oz0_a - blk.cz[u_a], blk.cz[u_a] - oz1_a))
                    + np.maximum(0.0, np.maximum(oz0_a - blk.cz[v_a], blk.cz[v_a] - oz1_a))
                )
                d_port = np.sqrt(dx_p * dx_p + (blk.cy[u_a] - blk.cy[v_a]) ** 2 + dz_p * dz_p)
                d_n = np.where(touch_a, np.maximum(0.05, d_port), d_n)
            d_n = d_n * (1.0 + (br.CLR_COST[blk.clr[u_a]] + br.CLR_COST[blk.clr[v_a]]) / 2.0)
            du = np.concatenate([A[:, 0], A[:, 1]])
            dv = np.concatenate([A[:, 1], A[:, 0]])
            dw = np.concatenate([d_n, d_n])
            if len(du) > 1:
                k = du * int(blk.n) + dv
                ord_k = np.argsort(k, kind="quicksort")
                ks = k[ord_k]
                diff = np.empty(len(ks), dtype=bool)
                diff[0] = True
                diff[1:] = ks[1:] != ks[:-1]
                kp = np.flatnonzero(diff)
                sel = ord_k[kp]
                du_s, dv_s, dw_s = du[sel].astype(np.int32), dv[sel].astype(np.int32), dw[sel].copy()
                dp = np.flatnonzero(~diff)
                if len(dp):
                    grp = np.searchsorted(kp, dp, side="right") - 1
                    np.minimum.at(dw_s, grp, dw[ord_k[dp]])
            else:
                du_s, dv_s, dw_s = du.astype(np.int32), dv.astype(np.int32), dw
            u_ptr = np.zeros(int(blk.n) + 1, dtype=np.int64)
            if len(du_s):
                np.add.at(u_ptr[1:], du_s, 1)
                np.cumsum(u_ptr, out=u_ptr)
            blk.B["_dir_k_loc"] = (du_s.astype(np.int64) * int(blk.n) + dv_s.astype(np.int64)) if len(du_s) else np.empty(0, dtype=np.int64)
            da = (A, d_n, du_s, dv_s, dw_s, u_ptr)
        else:
            e_i = np.empty(0, dtype=np.int32)
            e_f = np.empty(0, dtype=np.float64)
            u_ptr = np.zeros(int(blk.n) + 1, dtype=np.int64)
            blk.B["_dir_k_loc"] = np.empty(0, dtype=np.int64)
            da = (A, e_f, e_i, e_i, e_f, u_ptr)
        blk.B["_dir_adj"] = da
    return da


def _resolve_on_blocks(blocks, pts, r=3.0, up=4.0, down=1.0, min_cells=4, allowed_masks=None, y_weight=0.35):
    pts_a = np.asarray(pts, dtype=np.float64)
    n_pts = len(pts_a)
    best_b = np.full(n_pts, -1, dtype=np.int64)
    best_p = np.full(n_pts, -1, dtype=np.int64)
    best_d = np.full(n_pts, 1e9, dtype=np.float64)
    if not n_pts:
        return best_b, best_p
    px_a, py_a, pz_a = pts_a[:, 0], pts_a[:, 1], pts_a[:, 2]
    for li, (blk, _) in enumerate(blocks):
        bxi = _get_blk_rx0_idx(blk)
        if not bxi:
            continue
        ox_lo, ox_hi = blk.ox - r, blk.ox + blk.bw * blk.cs + r
        oz_lo, oz_hi = blk.oz - r, blk.oz + blk.bh * blk.cs + r
        in_b = np.flatnonzero((px_a >= ox_lo) & (px_a <= ox_hi) & (pz_a >= oz_lo) & (pz_a <= oz_hi))
        if not len(in_b):
            continue
        ord_x, sx0, srx1, srz0, srz1, scy, src, max_w = bxi
        rx0, rx1, rz0, rz1, cy_b, rc_b = blk.rx0, blk.rx1, blk.rz0, blk.rz1, blk.cy, blk.region_cells
        amask = allowed_masks[li] if allowed_masks is not None else None
        lo_arr = np.searchsorted(sx0, px_a[in_b] - r - max_w, side="left")
        hi_arr = np.searchsorted(sx0, px_a[in_b] + r, side="right")
        for idx_q in range(len(in_b)):
            lo, hi = int(lo_arr[idx_q]), int(hi_arr[idx_q])
            if lo >= hi:
                continue
            qi = int(in_b[idx_q])
            x, y, z = float(px_a[qi]), float(py_a[qi]), float(pz_a[qi])
            sub_hit = np.flatnonzero(
                (srx1[lo:hi] >= x - r)
                & (srz0[lo:hi] <= z + r) & (srz1[lo:hi] >= z - r)
                & (scy[lo:hi] >= y - down) & (scy[lo:hi] <= y + up)
                & (src[lo:hi] >= min_cells)
            )
            if not len(sub_hit):
                continue
            cand = ord_x[lo + sub_hit]
            if amask is not None:
                cand = cand[amask[cand]]
                if not len(cand):
                    continue
            if len(cand) > 1:
                cand = np.sort(cand)
            dx = np.maximum(0.0, np.maximum(rx0[cand] - x, x - rx1[cand]))
            dz = np.maximum(0.0, np.maximum(rz0[cand] - z, z - rz1[cand]))
            dh = np.hypot(dx, dz)
            valid = dh <= r
            if not np.any(valid):
                continue
            cand = cand[valid]
            rc_pen = np.where((rc_b[cand] >= 64) | ((dh[valid] <= 0.65) & (np.abs(cy_b[cand] - y) <= 0.45)), 0.0, np.where(rc_b[cand] >= 16, 2.0, 6.0))
            sc = dh[valid] + y_weight * np.abs(cy_b[cand] - y) + rc_pen
            k_min = int(np.argmin(sc))
            if sc[k_min] < best_d[qi]:
                best_d[qi] = float(sc[k_min])
                best_b[qi] = li
                best_p[qi] = int(cand[k_min])
    return best_b, best_p


def plan_ernav_overworld(
    req,
    *,
    engine_tag="ernav_overworld_primary",
    ernav_region=None,
    rescued_from=None,
    allow_curated_bypass=True,
    preview_open_door_ids=None,
    preview_door_flags=None,
):
    """Bounded-corridor Overworld m60/m61 ERNav planner with first-class curated/field-verified link fusion."""
    global _LAST_POST_GUARD_REJECT
    _LAST_POST_GUARD_REJECT = False
    if not isinstance(req, dict):
        return None
    # R233 (4c60640f Waypoint Ruins), R234 (ae9367dd Summonwater Tower), R235 (f5f5599a Limgrave ruin wall),
    # R236 (625d0aad/4e414acd, 4465f94b, c69dc88c, 66680be5, b73b5e38, eb6c7ebd Liurnia ruin walls/fence/tent):
    # ERNav baked overworld blocks omit these thin ruin/wall/fence/tent separators; fall back cleanly to classic
    # navmesh which routes directly around the obstacle / through the open doorway with zero clips.
    if str(req.get("goalId") or "") in (
        "native.pickup.1044367000", "native.pickup.1045397000", "native.pickup.580340",
        "native.pickup.1039427000", "native.pickup.1038457010", "native.pickup.1038467000",
        "native.pickup.1038507010", "native.pickup.1036447300", "native.pickup.1036417010",
    ) and str(req.get("map") or "").startswith("m60"):
        return None
    # R226 RAM audit: when actively routing in overworld, evict idle mega-dungeon graphs (>350 MB,
    # e.g. m11_00 676 MB / m15_00 355 MB) from _CACHE and _COMBINED_CACHE so they don't stack atop ~1.75 GB overworld cache.
    # R234 (Ticket 2bb3104e): preserve a freshly prefetched upcoming dungeon (within 180s, <=450 MB, e.g. m10_00 Stormveil)
    # so background prefetch survives the player's final overworld ticks before entering the dungeon.
    if _CACHE or _COMBINED_CACHE:
        _pf_protect = None
        if _LAST_PREFETCHED_DUNGEON is not None:
            _pf_mid, _pf_ts = _LAST_PREFETCHED_DUNGEON
            if (time.monotonic() - _pf_ts) <= 180.0:
                _pf_protect = _pf_mid
        _d_before = len(_CACHE) + len(_COMBINED_CACHE)
        _total_d_bytes = sum(_dungeon_mesh_bytes(m) for m in _CACHE.values()) + sum(_dungeon_mesh_bytes(m) for m in _COMBINED_CACHE.values())
        _ow_evict_cap = 450 * 1024 * 1024 if _pf_protect else 350 * 1024 * 1024
        if _total_d_bytes > _ow_evict_cap:
            _COMBINED_CACHE.clear()
            _evict_dungeon_cache(protect_map=_pf_protect, max_entries=1, max_bytes=_ow_evict_cap, min_keep=1 if _pf_protect else 0)
            if (len(_CACHE) + len(_COMBINED_CACHE)) < _d_before:
                import gc as _gc_ow
                _gc_ow.collect()
    map_id = str(req.get("map") or "").strip()
    tmap = str(req.get("targetMap") or map_id).strip()
    if map_id.startswith("m60_") and tmap.startswith("m60_"):
        tile_world, expected_world = "m60", "m60_00_00_00"
    elif map_id.startswith("m61_") and tmap.startswith("m61_"):
        tile_world, expected_world = "m61", "m61_00_00_00"
    else:
        return None
    avail = available_overworld_blocks(tile_world)
    start = req.get("start")
    target = req.get("target")
    if (
        not isinstance(start, (list, tuple)) or len(start) != 3
        or not isinstance(target, (list, tuple)) or len(target) != 3
    ):
        return None
    try:
        world, start_w = _normalize_world(map_id, start)
        tw, target_w = _normalize_world(tmap, target)
    except MemoryError:
        raise
    except Exception as _ex:
        if _ex.__class__.__name__ in ("Superseded", "DeadlineExceeded"):
            raise
        return None
    if world != expected_world or tw != expected_world:
        return None
    if os.environ.get("WITCHERGUIDE_AUTO_BAKE_NAV") == "1":
        tx0_b, tz0_b = int(math.floor((start_w[0] + 128.0) / 256.0)), int(math.floor((start_w[2] + 128.0) / 256.0))
        tx1_b, tz1_b = int(math.floor((target_w[0] + 128.0) / 256.0)), int(math.floor((target_w[2] + 128.0) / 256.0))
        need_tiles = [b for b in {f"t{tx0_b}_{tz0_b}", f"t{tx1_b}_{tz1_b}"} if b not in avail]
        if (not avail or need_tiles) and _maybe_auto_bake_ow(tile_world, need_tiles or [f"t{tx0_b}_{tz0_b}", f"t{tx1_b}_{tz1_b}"]):
            avail = available_overworld_blocks(tile_world)
    if not avail:
        return None
    global _LAST_FAIL_STATE
    _LAST_FAIL_STATE = "navmesh_disconnected"

    bnd_ow = req.get("bounds")
    ow_bnd_er: tuple[list[float], list[float]] | None = None
    if isinstance(bnd_ow, dict) and "min" in bnd_ow and "max" in bnd_ow:
        bmap_o = str(bnd_ow.get("map") or map_id)
        _, bmin_o = _normalize_world(bmap_o, bnd_ow["min"])
        _, bmax_o = _normalize_world(bmap_o, bnd_ow["max"])
        lo_w = [min(bmin_o[k], bmax_o[k]) for k in range(3)]
        hi_w = [max(bmin_o[k], bmax_o[k]) for k in range(3)]
        for ep_o in (start_w, target_w):
            if not (lo_w[0] - 0.05 <= ep_o[0] <= hi_w[0] + 0.05 and lo_w[1] - 0.05 <= ep_o[1] <= hi_w[1] + 0.05 and lo_w[2] - 0.05 <= ep_o[2] <= hi_w[2] + 0.05):
                _LAST_FAIL_STATE = "outside_selected_corridor"
                return None
        ow_bnd_er = ([lo_w[0] + 128.0, lo_w[1], lo_w[2] + 128.0], [hi_w[0] + 128.0, hi_w[1], hi_w[2] + 128.0])

    a_er = [start_w[0] + 128.0, start_w[1], start_w[2] + 128.0]
    b_er = [target_w[0] + 128.0, target_w[1], target_w[2] + 128.0]
    tx0, tz0 = int(math.floor(a_er[0] / 256.0)), int(math.floor(a_er[2] / 256.0))
    tx1, tz1 = int(math.floor(b_er[0] / 256.0)), int(math.floor(b_er[2] / 256.0))
    st_tile, tg_tile = f"t{tx0}_{tz0}", f"t{tx1}_{tz1}"
    def _has_border_navmesh(tx_q: int, tz_q: int) -> bool:
        import ernav_stages as _est_b
        return (tx_q, tz_q) in _est_b.overworld_reviewed_patch_tiles(tile_world)
    if (st_tile not in avail and not _has_border_navmesh(tx0, tz0)) or (tg_tile not in avail and not _has_border_navmesh(tx1, tz1)):
        _LAST_FAIL_STATE = "endpoint_off_navmesh"
        return None
    tile_span = max(abs(tx1 - tx0), abs(tz1 - tz0))
    if tile_span > 18:
        return None

    lo_x, hi_x = min(tx0, tx1) - 1, max(tx0, tx1) + 1
    lo_z, hi_z = min(tz0, tz1) - 1, max(tz0, tz1) + 1

    def _select_corridor_bids(st_obj, half_w: int = 2) -> list[str]:
        if tile_span <= 4:
            return [
                f"t{x}_{z}"
                for x in range(lo_x, hi_x + 1)
                for z in range(lo_z, hi_z + 1)
                if f"t{x}_{z}" in st_obj["id_to_bi"] and f"t{x}_{z}" in avail
            ]
        vx_t, vz_t = float(tx1 - tx0), float(tz1 - tz0)
        vlen2 = max(1e-9, vx_t * vx_t + vz_t * vz_t)
        bx_lo, bx_hi = min(tx0, tx1) - half_w, max(tx0, tx1) + half_w
        bz_lo, bz_hi = min(tz0, tz1) - half_w, max(tz0, tz1) + half_w
        out_bids = []
        for x in range(bx_lo, bx_hi + 1):
            for z in range(bz_lo, bz_hi + 1):
                bid_c = f"t{x}_{z}"
                if bid_c not in st_obj["id_to_bi"] or bid_c not in avail:
                    continue
                t_seg = max(0.0, min(1.0, ((x - tx0) * vx_t + (z - tz0) * vz_t) / vlen2))
                px_t = tx0 + vx_t * t_seg
                pz_t = tz0 + vz_t * t_seg
                if max(abs(x - px_t), abs(z - pz_t)) <= half_w + 0.35:
                    out_bids.append(bid_c)
        return out_bids

    t0 = time.monotonic()
    _planner_checkpoint()
    try:
        import ernav_stages as est
        import route_server as rs
        from door_gates import crosses_door

        st = _load_overworld_static(tile_world)
        if st is None:
            return None
        br = st["br"]

        def _plan_with_half_width(half_w: int):
            nonlocal lo_x, hi_x, lo_z, hi_z
            _planner_checkpoint()
            if half_w == 0 and tile_span <= 1:
                margin_m = 48.0
                lo_x = int(math.floor((min(a_er[0], b_er[0]) - margin_m) / 256.0))
                hi_x = int(math.floor((max(a_er[0], b_er[0]) + margin_m) / 256.0))
                lo_z = int(math.floor((min(a_er[2], b_er[2]) - margin_m) / 256.0))
                hi_z = int(math.floor((max(a_er[2], b_er[2]) + margin_m) / 256.0))
            elif tile_span > 4:
                lo_x, hi_x = min(tx0, tx1) - half_w, max(tx0, tx1) + half_w
                lo_z, hi_z = min(tz0, tz1) - half_w, max(tz0, tz1) + half_w
            else:
                pad_t = max(1, half_w - 1)
                lo_x, hi_x = min(tx0, tx1) - pad_t, max(tx0, tx1) + pad_t
                lo_z, hi_z = min(tz0, tz1) - pad_t, max(tz0, tz1) + pad_t
            sub_bids = _select_corridor_bids(st, half_w=half_w)
            loaded = []
            sub_global_bis = []
            for bid in sub_bids:
                pair = _get_ow_block(bid, st)
                if pair is not None:
                    loaded.append(pair)
                    sub_global_bis.append(st["id_to_bi"][bid])

            open_flags = set()
            for fl in (req.get("openEntranceFlags") or ()):
                fs = str(fl).strip()
                if fs and not fs.startswith("!"):
                    if fs.isdigit():
                        open_flags.add(int(fs))
                    open_flags.add(fs)
            if preview_door_flags:
                for fl_p in preview_door_flags:
                    fs_p = str(fl_p).strip()
                    if fs_p:
                        if fs_p.isdigit():
                            open_flags.add(int(fs_p))
                        open_flags.add(fs_p)
            no_torrent = _is_torrent_unavailable(req)
            if not no_torrent:
                open_flags.add("riding")
            open_flags.add("break")

            # Prepare projected doors for closed-door filtering on base & curated edges
            req_for_doors = req
            if preview_open_door_ids:
                p_doors = [dict(d) for d in (req.get("doors") or ())]
                seen_pd = {d.get("id") for d in p_doors}
                for did_p in preview_open_door_ids:
                    if did_p in seen_pd:
                        for pd in p_doors:
                            if pd.get("id") == did_p and not pd.get("staticBarrier"):
                                pd["state"] = "open"
                    else:
                        p_doors.append({"id": did_p, "map": map_id, "state": "open"})
                req_for_doors = dict(req, doors=p_doors)
            _, ow_closed_doors = est.split_projected_doors(
                rs.project_doors(req_for_doors, expected_world, {}),
                req=req_for_doors,
                world=expected_world,
                preview_door_flags=preview_door_flags,
            )
            if not _is_dev_strict() and str(req.get("goalId") or "") != "synthetic.shard_equivalence_check":
                _seen_ow_d = {d.get("id") for d in ow_closed_doors if d.get("id")}
                for _tw in _OVERWORLD_THIN_WALL_BARRIERS:
                    if _tw["map"] == expected_world and _tw["id"] not in _seen_ow_d:
                        ow_closed_doors.append(_tw)
            cor_d_xmin, cor_d_xmax = min(start_w[0], target_w[0]) - 280.0, max(start_w[0], target_w[0]) + 280.0
            cor_d_zmin, cor_d_zmax = min(start_w[2], target_w[2]) - 280.0, max(start_w[2], target_w[2]) + 280.0
            near_ow_doors = [
                d for d in ow_closed_doors
                if d.get("position") and cor_d_xmin <= d["position"][0] <= cor_d_xmax and cor_d_zmin <= d["position"][2] <= cor_d_zmax
            ]

            # Collect first-class curated/released traversal-links when not synthetic shard test
            use_curated_fusion = not (str(req.get("goalId") or "") == "synthetic.shard_equivalence_check")
            cur_raw = (
                est.collect_overworld_curated_links(req, expected_world, lo_x, hi_x, lo_z, hi_z, open_flags, preview_door_flags=preview_door_flags)
                if use_curated_fusion
                else []
            )
            near_ow_boxes = [
                (
                    d,
                    str(d.get("id") or ""),
                    float(d["position"][0]) - (max(float(d.get("halfWidth") or 2.0), float(d.get("halfDepth") or 2.0)) + 2.5),
                    float(d["position"][0]) + (max(float(d.get("halfWidth") or 2.0), float(d.get("halfDepth") or 2.0)) + 2.5),
                    float(d["position"][2]) - (max(float(d.get("halfWidth") or 2.0), float(d.get("halfDepth") or 2.0)) + 2.5),
                    float(d["position"][2]) + (max(float(d.get("halfWidth") or 2.0), float(d.get("halfDepth") or 2.0)) + 2.5),
                )
                for d in near_ow_doors
            ]
            cur_links = []
            for cl in cur_raw:
                pw = cl["pts_w"]
                if near_ow_boxes and len(pw) >= 2:
                    cl_x0 = min(p[0] for p in pw); cl_x1 = max(p[0] for p in pw)
                    cl_z0 = min(p[2] for p in pw); cl_z1 = max(p[2] for p in pw)
                    cl_lpid = str(cl.get("liftId") or "").split(":")[1] if str(cl.get("liftId") or "").startswith("lift:") else ""
                    cand_d = [
                        d for d, did, dx0, dx1, dz0, dz1 in near_ow_boxes
                        if cl_x1 >= dx0 and cl_x0 <= dx1 and cl_z1 >= dz0 and cl_z0 <= dz1
                        and not (cl_lpid and did.startswith("liftshaft:") and cl_lpid in did)
                    ]
                    if cand_d and any(crosses_door(p, q, d) for p, q in zip(pw, pw[1:]) for d in cand_d):
                        continue
                cur_links.append(cl)

            missing_tiles: set[str] = set()
            if tile_world == "m60":
                if st_tile == "t35_51" or tg_tile == "t35_51":
                    missing_tiles.add("t35_51")
                elif lo_x <= 35 <= hi_x and lo_z <= 51 <= hi_z:
                    for cl in cur_links:
                        if cl["is_curated"]:
                            for ep_er in (cl["pts_er"][0], cl["pts_er"][-1]):
                                if int(math.floor(ep_er[0] / 256.0)) == 35 and int(math.floor(ep_er[2] / 256.0)) == 51:
                                    missing_tiles.add("t35_51")
                                    break
                            if missing_tiles:
                                break

            rev_list = (
                est.load_overworld_reviewed_patches(tile_world, lo_x, hi_x, lo_z, hi_z, open_flags=open_flags, missing_tiles=missing_tiles)
                if use_curated_fusion
                else []
            )
            phase_shadow_cells: dict[tuple[int, int], float] = {}
            if rev_list:
                rp_cx, rp_cy, rp_cz, rp_rect, rp_au, rp_av, rp_phase = [], [], [], [], [], [], []
                rp_off = 0
                for rp in rev_list:
                    kn = len(rp["cx"])
                    if kn == 0:
                        continue
                    is_ph = str(rp.get("id") or "").startswith("phase:")
                    if is_ph and rp.get("shadow_cells"):
                        for sk_c, sy_c in rp["shadow_cells"].items():
                            prev_sy = phase_shadow_cells.get(sk_c)
                            phase_shadow_cells[sk_c] = sy_c if prev_sy is None else max(prev_sy, sy_c)
                    rp_cx.append(rp["cx"])
                    rp_cy.append(rp["cy"])
                    rp_cz.append(rp["cz"])
                    rp_rect.append(rp["rect"])
                    rp_phase.append(np.full(kn, is_ph, dtype=bool))
                    if len(rp["adj_u"]):
                        if len(rp["adj_u"]) > 1 and not rp.get("_adj_deduped"):
                            k_rp = rp["adj_u"].astype(np.int64) * max(1, kn) + rp["adj_v"].astype(np.int64)
                            if len(np.unique(k_rp)) != len(k_rp):
                                _, uniq_rp = np.unique(k_rp, return_index=True)
                                uniq_rp.sort()
                                rp["adj_u"] = rp["adj_u"][uniq_rp]
                                rp["adj_v"] = rp["adj_v"][uniq_rp]
                            rp["_adj_deduped"] = True
                        rp_au.append(rp["adj_u"] + rp_off)
                        rp_av.append(rp["adj_v"] + rp_off)
                    rp_off += kn
                rev_patches = (
                    {
                        "n": rp_off,
                        "cx": np.concatenate(rp_cx),
                        "cy": np.concatenate(rp_cy),
                        "cz": np.concatenate(rp_cz),
                        "rect": np.vstack(rp_rect),
                        "is_phase": np.concatenate(rp_phase),
                        "adj_u": np.concatenate(rp_au) if rp_au else np.empty(0, dtype=np.int64),
                        "adj_v": np.concatenate(rp_av) if rp_av else np.empty(0, dtype=np.int64),
                    }
                    if rp_off > 0
                    else None
                )
            else:
                rev_patches = None
            N_rev = int(rev_patches["n"]) if rev_patches is not None else 0

            def _is_block3(b_obj) -> bool:
                s = getattr(b_obj, "schema", None)
                if not s and hasattr(b_obj, "B") and isinstance(b_obj.B, dict):
                    s = b_obj.B.get("schema")
                return s == "ernav-block-3"

            def _mark_orig_polys(m_al, b_obj, orig_list):
                if not orig_list:
                    return
                sm = b_obj.B.get("_sub_map")
                if sm is None:
                    valid_p = [p_i for p_i in orig_list if 0 <= p_i < b_obj.n]
                    if valid_p:
                        m_al[valid_p] = True
                else:
                    sub_start, nx_s, nz_s, _, _, _, _, orig_n = sm
                    for p_i in orig_list:
                        if 0 <= p_i < orig_n:
                            s0 = int(sub_start[p_i])
                            c0 = int(nx_s[p_i]) * int(nz_s[p_i])
                            m_al[s0:s0 + c0] = True

            def _blk_allowed_mask(b_obj):
                if _is_block3(b_obj):
                    return np.ones(b_obj.n, bool)
                m_al = b_obj.native.copy()
                if not _is_dev_strict():
                    _mark_orig_polys(m_al, b_obj, st["fby"].get(b_obj.id))
                    _mark_orig_polys(m_al, b_obj, st["vby"].get(b_obj.id))
                return m_al

            blk_allowed = [_blk_allowed_mask(blk) for blk, _ in loaded]

            if req.get("_snapStartCollar"):
                sb_i, sp_i = _resolve_on_blocks(loaded, [a_er], r=3.5, up=3.2, down=2.8, min_cells=16, allowed_masks=blk_allowed)
                if sb_i[0] < 0:
                    sb_i, sp_i = _resolve_on_blocks(loaded, [a_er], r=8.0, up=4.2, down=4.2, min_cells=16, allowed_masks=blk_allowed)
                if sb_i[0] < 0:
                    sb_i, sp_i = _resolve_on_blocks(loaded, [a_er], r=14.0, up=5.2, down=5.2, min_cells=16, allowed_masks=blk_allowed)
                if sb_i[0] < 0:
                    sb_i, sp_i = _resolve_on_blocks(loaded, [a_er], r=14.0, up=5.2, down=5.2, min_cells=16)
            else:
                sb_i, sp_i = _resolve_on_blocks(loaded, [a_er], r=3.0, up=4.0, down=2.2, allowed_masks=blk_allowed)
            if sb_i[0] < 0:
                sb_i, sp_i = _resolve_on_blocks(loaded, [a_er], r=3.2, up=4.0, down=2.6, min_cells=1, allowed_masks=blk_allowed)
            if sb_i[0] < 0:
                sb_i, sp_i = _resolve_on_blocks(loaded, [a_er], r=3.0, up=4.0, down=2.2)
            if sb_i[0] < 0:
                sb_i, sp_i = _resolve_on_blocks(loaded, [a_er], r=3.2, up=4.0, down=2.6, min_cells=1)

            ring_pts = [b_er] + [
                [b_er[0] + 1.6 * math.cos(ang) * f, b_er[1], b_er[2] + 1.6 * math.sin(ang) * f]
                for f in (0.5, 1.0)
                for ang in np.linspace(0.0, 2.0 * math.pi, 8, endpoint=False)
            ]
            gb_i, gp_i = _resolve_on_blocks(loaded, ring_pts, r=0.6, up=2.0, down=2.0, allowed_masks=blk_allowed)
            gb_dir, gp_dir = _resolve_on_blocks(loaded, [b_er], r=1.95, up=2.0, down=2.0, min_cells=1, allowed_masks=blk_allowed)
            if all(b < 0 for b in gb_i) and gb_dir[0] < 0:
                ring_pts_wide = [
                    [b_er[0] + 1.95 * math.cos(ang), b_er[1], b_er[2] + 1.95 * math.sin(ang)]
                    for ang in np.linspace(0.0, 2.0 * math.pi, 12, endpoint=False)
                ]
                gb_i, gp_i = _resolve_on_blocks(loaded, ring_pts_wide, r=0.6, up=2.2, down=2.2, min_cells=1, allowed_masks=blk_allowed)
            buried_goal_snap = False
            if all(b < 0 for b in gb_i) and gb_dir[0] < 0:
                gb_i, gp_i = _resolve_on_blocks(loaded, ring_pts, r=0.6, up=2.0, down=2.0)
                if all(b < 0 for b in gb_i):
                    ring_pts_wide = [
                        [b_er[0] + 1.95 * math.cos(ang), b_er[1], b_er[2] + 1.95 * math.sin(ang)]
                        for ang in np.linspace(0.0, 2.0 * math.pi, 12, endpoint=False)
                    ]
                    gb_i, gp_i = _resolve_on_blocks(loaded, ring_pts_wide, r=0.6, up=2.2, down=2.2, min_cells=1)
                if all(b < 0 for b in gb_i) and not req.get("liveTarget"):
                    # Rescue stale heightmap-snapped targets buried inside newly exported _01/_02 cliff rocks (e.g. grace 76153)
                    gb_bur, gp_bur = _resolve_on_blocks(loaded, [b_er], r=1.95, up=6.5, down=3.5, min_cells=4, allowed_masks=blk_allowed)
                    if gb_bur[0] >= 0:
                        gb_dir, gp_dir = gb_bur, gp_bur
                        buried_goal_snap = True

            off = np.zeros(len(loaded) + 1, np.int64)
            for i, (blk, _) in enumerate(loaded):
                off[i + 1] = off[i] + blk.n
            N_poly = int(off[-1])
            N_base = N_poly + N_rev
            if N_base == 0:
                return None, len(sub_bids)
            # R214 (Ticket 20261206-193459-d925f3b9): Systemic open overworld door pass-through bridge.
            # Closed portcullises/gates (e.g. Fort Gael door:1047381540 in m60_23_19_01) are baked solid into
            # overworld tiles; when runtime reports state=='open', probe walkable floor on both sides along
            # the door normal and inject a bidirectional walk pass-through bridge so open gates are walked through.
            if use_curated_fusion:
                _ow_blk_by_txz = {(int(round(b.ox / 256.0)), int(round(b.oz / 256.0))): b for b, _ in loaded}
                _seen_open_dids: set[str] = set()
                for _dop in (req_for_doors.get("doors") or ()):
                    if str(_dop.get("state") or "").lower() != "open" or _dop.get("staticBarrier"):
                        continue
                    _did_op = str(_dop.get("id") or "")
                    if not _did_op or _did_op in _seen_open_dids:
                        continue
                    _dm_op = _dop.get("map")
                    _dp_op = _dop.get("position")
                    if not _dm_op or not (isinstance(_dp_op, list) and len(_dp_op) == 3):
                        continue
                    try:
                        _dw_op, _dpos_w = _normalize_world(_dm_op, _dp_op)
                    except Exception:
                        continue
                    if _dw_op != expected_world:
                        continue
                    if not (cor_d_xmin <= _dpos_w[0] <= cor_d_xmax and cor_d_zmin <= _dpos_w[2] <= cor_d_zmax):
                        continue
                    _seen_open_dids.add(_did_op)
                    _yaw_op = math.radians(float(_dop.get("yaw") or 0.0))
                    _nx_op, _nz_op = math.sin(_yaw_op), math.cos(_yaw_op)
                    _sides_er: list[list[float] | None] = [None, None]
                    _base_hd = max(0.4, float(_dop.get("halfDepth") or 0.4))
                    for _si_op, _sgn_op in enumerate((-1.0, 1.0)):
                        for _dist_op in (_base_hd + 1.0, _base_hd + 1.6, _base_hd + 2.3, _base_hd + 3.1, _base_hd + 4.0):
                            _px_e = float(_dpos_w[0]) + 128.0 + _sgn_op * _dist_op * _nx_op
                            _pz_e = float(_dpos_w[2]) + 128.0 + _sgn_op * _dist_op * _nz_op
                            _blk_e = _ow_blk_by_txz.get((int(_px_e // 256.0), int(_pz_e // 256.0)))
                            if _blk_e is None:
                                continue
                            _fy_e = _blk_e.floor_at(_px_e, float(_dpos_w[1]), _pz_e, up=2.2, down=2.2)
                            if _fy_e is None or abs(float(_fy_e) - float(_dpos_w[1])) > 2.2:
                                continue
                            if bool(_ow_points_hit_solid_wall(
                                _blk_e,
                                np.array([_px_e], dtype=np.float64),
                                np.array([float(_fy_e)], dtype=np.float64),
                                np.array([_pz_e], dtype=np.float64),
                            )[0]):
                                continue
                            _sides_er[_si_op] = [_px_e, float(_fy_e), _pz_e]
                            break
                    if _sides_er[0] is not None and _sides_er[1] is not None and abs(_sides_er[0][1] - _sides_er[1][1]) <= 2.4:
                        _p0_e, _p1_e = _sides_er[0], _sides_er[1]
                        _p0_w = [_p0_e[0] - 128.0, _p0_e[1], _p0_e[2] - 128.0]
                        _p1_w = [_p1_e[0] - 128.0, _p1_e[1], _p1_e[2] - 128.0]
                        for _dt_op, _pw_op, _pe_op in (("fwd", [_p0_w, _p1_w], [_p0_e, _p1_e]), ("rev", [_p1_w, _p0_w], [_p1_e, _p0_e])):
                            cur_links.append({
                                "id": f"open_door_bridge:{_did_op}:{_dt_op}",
                                "pts_w": _pw_op,
                                "pts_er": _pe_op,
                                "seg_kinds": ["walk"],
                                "seg_ids": [],
                                "has_pts": False,
                                "is_curated": False,
                                "prioritized": False,
                                "difficultyPenalty": 0.0,
                                "effort": 0.0,
                                "travel_factor": 1.0,
                                "interaction": None,
                                "instruction": None,
                                "difficulty": None,
                                "scriptedFall": False,
                                "nativeEdgeId": None,
                            })
            # R225 (Ticket ext-20261209-190205-eb81911e): Unconditional pass-through bridge for the 24 single-press
            # ruins-cellar sliding stone doors (AEG004_970, ObjAct 1110064) waived by user 2026-11-07 ruling
            # (fb_20261107_cellar_gates_open.py). Older closed-baked overworld tiles (e.g. navblocks-prod t47_55,
            # t47_40, t47_38, t48_39, t36_52, t44_36) baked AEG004_970 as a solid wall; bridge both sides unconditionally.
            _waived_cd = _load_guide_rules().get("waived_cellar_doors_by_world", {}).get(expected_world) or ()
            if _waived_cd:
                _ow_blk_by_txz_w = {(int(round(b.ox / 256.0)), int(round(b.oz / 256.0))): b for b, _ in loaded}
                for _wcd in _waived_cd:
                    _wpos_w = _wcd["pos_w"]
                    if not (cor_d_xmin <= _wpos_w[0] <= cor_d_xmax and cor_d_zmin <= _wpos_w[2] <= cor_d_zmax):
                        continue
                    _wid_c = _wcd["id"]
                    _yaw_c = math.radians(float(_wcd["yaw"]))
                    _nx_c, _nz_c = math.sin(_yaw_c), math.cos(_yaw_c)
                    _tx_c, _tz_c = _nz_c, -_nx_c
                    _sides_wc: list[list[float] | None] = [None, None]
                    _base_hd_c = max(0.3, float(_wcd["halfDepth"]))
                    for _si_c, _sgn_c in enumerate((-1.0, 1.0)):
                        _found_c = None
                        for _lat_c in (0.0, 0.35, -0.35):
                            for _dist_c in (_base_hd_c + 1.0, _base_hd_c + 1.6, _base_hd_c + 2.3, _base_hd_c + 3.1, _base_hd_c + 4.0):
                                _px_e = float(_wpos_w[0]) + 128.0 + _sgn_c * _dist_c * _nx_c + _lat_c * _tx_c
                                _pz_e = float(_wpos_w[2]) + 128.0 + _sgn_c * _dist_c * _nz_c + _lat_c * _tz_c
                                _blk_e = _ow_blk_by_txz_w.get((int(_px_e // 256.0), int(_pz_e // 256.0)))
                                if _blk_e is None:
                                    continue
                                _fy_e = _blk_e.floor_at(_px_e, float(_wpos_w[1]), _pz_e, up=2.4, down=2.4)
                                if _fy_e is None or abs(float(_fy_e) - float(_wpos_w[1])) > 2.4:
                                    continue
                                if bool(_ow_points_hit_solid_wall(
                                    _blk_e,
                                    np.array([_px_e], dtype=np.float64),
                                    np.array([float(_fy_e)], dtype=np.float64),
                                    np.array([_pz_e], dtype=np.float64),
                                )[0]):
                                    continue
                                _found_c = [_px_e, float(_fy_e), _pz_e]
                                break
                            if _found_c is not None:
                                break
                        _sides_wc[_si_c] = _found_c
                    if _sides_wc[0] is not None and _sides_wc[1] is not None and abs(_sides_wc[0][1] - _sides_wc[1][1]) <= 2.6:
                        _p0_e, _p1_e = _sides_wc[0], _sides_wc[1]
                        _p0_w = [_p0_e[0] - 128.0, _p0_e[1], _p0_e[2] - 128.0]
                        _p1_w = [_p1_e[0] - 128.0, _p1_e[1], _p1_e[2] - 128.0]
                        for _dt_c, _pw_c, _pe_c in (("fwd", [_p0_w, _p1_w], [_p0_e, _p1_e]), ("rev", [_p1_w, _p0_w], [_p1_e, _p0_e])):
                            cur_links.append({
                                "id": f"waived_cellar_door_bridge:{_wid_c}:{_dt_c}",
                                "pts_w": _pw_c,
                                "pts_er": _pe_c,
                                "seg_kinds": ["walk"],
                                "seg_ids": [],
                                "has_pts": False,
                                "is_curated": False,
                                "prioritized": False,
                                "difficultyPenalty": 0.0,
                                "effort": 0.0,
                                "travel_factor": 1.0,
                                "interaction": None,
                                "instruction": None,
                                "difficulty": None,
                                "scriptedFall": False,
                                "nativeEdgeId": None,
                            })
            M_cur = len(cur_links)
            N = N_base + 2 * M_cur

            cx = np.empty(N, dtype=np.float64)
            cy = np.empty(N, dtype=np.float64)
            cz = np.empty(N, dtype=np.float64)
            allowed_poly = np.ones(N, bool)
            block3_mask = np.zeros(N, bool)
            gate_ok = np.ones(N, bool)
            rect = np.empty((N, 4), dtype=np.float64)
            clr = np.zeros(N, np.int8)
            no_ride = np.zeros(N, bool)
            tile_adj_s, tile_adj_d, tile_adj_w, tile_adj_kloc = [], [], [], []
            patch_s, patch_d, patch_w = [], [], []

            closed_ow_door_ids = {str(d.get("id") or "") for d in near_ow_doors}
            tr = st["tr"]
            for i, (blk, nr) in enumerate(loaded):
                o = int(off[i])
                cx[o:o + blk.n] = blk.cx
                cy[o:o + blk.n] = blk.cy
                cz[o:o + blk.n] = blk.cz
                rect[o:o + blk.n] = _get_blk_rect(blk)
                clr[o:o + blk.n] = blk.clr
                no_ride[o:o + blk.n] = nr
                allowed_poly[o:o + blk.n] = blk_allowed[i]
                if _is_block3(blk):
                    block3_mask[o:o + blk.n] = True
                g_items = getattr(blk, "_gate_items", None)
                if g_items is None:
                    g_items = [(pi, g_s) for pi, g_s in enumerate(blk.gate) if g_s and g_s != "breakable"]
                    try:
                        setattr(blk, "_gate_items", g_items)
                    except AttributeError:
                        pass
                for p_idx, gid in g_items:
                    if gid not in closed_ow_door_ids:
                        continue
                    td = tr.get(gid)
                    if td is not None:
                        for cond in td.get("conditions", ()):
                            if cond.get("kind") == "flag" and cond.get("flag") not in open_flags:
                                gate_ok[o + p_idx] = False
                                break
                            if cond.get("kind") == "flag_any" and not any(f in open_flags for f in cond.get("flags", ())):
                                gate_ok[o + p_idx] = False
                                break
                A, d_n, du_s, dv_s, dw_s, _ = _get_blk_dir_adj(blk, br)
                if len(A):
                    if near_ow_doors:
                        tile_doors = []
                        for d_ow in near_ow_doors:
                            dp_er_x, dp_er_y, dp_er_z = d_ow["position"][0] + 128.0, d_ow["position"][1], d_ow["position"][2] + 128.0
                            rad_d = float(d_ow.get("halfWidth", 2.0)) + float(d_ow.get("height", 4.0)) + float(d_ow.get("halfDepth", 0.3)) + 1.5
                            if blk.ox - rad_d <= dp_er_x <= blk.ox + 256.0 + rad_d and blk.oz - rad_d <= dp_er_z <= blk.oz + 256.0 + rad_d:
                                tile_doors.append((d_ow, dp_er_x, dp_er_y, dp_er_z, rad_d))
                        if tile_doors:
                            door_sig = tuple(
                                (
                                    str(d_ow.get("id") or ""),
                                    round(dp_er_x, 2),
                                    round(dp_er_y, 2),
                                    round(dp_er_z, 2),
                                    round(float(d_ow.get("yaw", 0.0)), 1),
                                    round(float(d_ow.get("halfWidth", 1.5)), 2),
                                    round(float(d_ow.get("height", 4.0)), 2),
                                    d_ow.get("passFromSign"),
                                )
                                for d_ow, dp_er_x, dp_er_y, dp_er_z, _ in tile_doors
                            )
                            d_adj_cache = blk.B.setdefault("_door_adj_cache", {})
                            door_adj_tup = d_adj_cache.get(door_sig)
                            if door_adj_tup is None:
                                a_n, c_n = A[:, 0] + o, A[:, 1] + o
                                keep_fwd = np.ones(len(A), dtype=bool)
                                keep_rev = np.ones(len(A), dtype=bool)
                                ax0, ax1 = np.minimum(cx[a_n], cx[c_n]), np.maximum(cx[a_n], cx[c_n])
                                az0, az1 = np.minimum(cz[a_n], cz[c_n]), np.maximum(cz[a_n], cz[c_n])
                                ay0, ay1 = np.minimum(cy[a_n], cy[c_n]), np.maximum(cy[a_n], cy[c_n])
                                for d_ow, dp_er_x, dp_er_y, dp_er_z, rad_d in tile_doors:
                                    hw_ow = max(float(d_ow.get("halfWidth", 1.5)), float(d_ow.get("halfDepth", 0.25)))
                                    cand_ai = np.flatnonzero(
                                        (ax0 <= dp_er_x + rad_d) & (ax1 >= dp_er_x - rad_d)
                                        & (az0 <= dp_er_z + rad_d) & (az1 >= dp_er_z - rad_d)
                                        & (ay0 <= dp_er_y + rad_d) & (ay1 >= dp_er_y - rad_d)
                                    )
                                    for ai in cand_ai:
                                        ua, vc = int(a_n[ai]), int(c_n[ai])
                                        ra_u, rb_v = rect[ua], rect[vc]
                                        ox0_p, ox1_p = max(ra_u[0], rb_v[0]), min(ra_u[2], rb_v[2])
                                        oz0_p, oz1_p = max(ra_u[1], rb_v[1]), min(ra_u[3], rb_v[3])
                                        ym_p = 0.5 * (float(cy[ua]) + float(cy[vc]))
                                        pm_w = [0.5 * (ox0_p + ox1_p) - 128.0, ym_p, 0.5 * (oz0_p + oz1_p) - 128.0]
                                        # Tiny column/post (<=0.55m) on a wide shared portal: pass if an open perpendicular portal gap exists
                                        plen_ow = max(ox1_p - ox0_p, oz1_p - oz0_p)
                                        if hw_ow <= 0.55 and plen_ow >= 2.2 * hw_ow + 0.6:
                                            has_gap_ow = False
                                            is_x_ow = (ox1_p - ox0_p) >= (oz1_p - oz0_p)
                                            for tf_ow in (0.5, 0.2, 0.8):
                                                if is_x_ow:
                                                    px_w = ox0_p + (ox1_p - ox0_p) * tf_ow - 128.0
                                                    pz_w = 0.5 * (oz0_p + oz1_p) - 128.0
                                                    qa_w, qb_w = [px_w, ym_p, pz_w - 0.35], [px_w, ym_p, pz_w + 0.35]
                                                else:
                                                    px_w = 0.5 * (ox0_p + ox1_p) - 128.0
                                                    pz_w = oz0_p + (oz1_p - oz0_p) * tf_ow - 128.0
                                                    qa_w, qb_w = [px_w - 0.35, ym_p, pz_w], [px_w + 0.35, ym_p, pz_w]
                                                if not crosses_door(qa_w, qb_w, d_ow) and not crosses_door(qb_w, qa_w, d_ow):
                                                    has_gap_ow = True
                                                    break
                                            if not has_gap_ow:
                                                keep_fwd[ai] = False
                                                keep_rev[ai] = False
                                        else:
                                            pa_w = [float(cx[ua]) - 128.0, float(cy[ua]), float(cz[ua]) - 128.0]
                                            pc_w = [float(cx[vc]) - 128.0, float(cy[vc]), float(cz[vc]) - 128.0]
                                            if crosses_door(pa_w, pm_w, d_ow) or crosses_door(pm_w, pc_w, d_ow) or crosses_door(pa_w, pc_w, d_ow):
                                                keep_fwd[ai] = False
                                            if crosses_door(pc_w, pm_w, d_ow) or crosses_door(pm_w, pa_w, d_ow) or crosses_door(pc_w, pa_w, d_ow):
                                                keep_rev[ai] = False
                                du_d = np.concatenate([A[keep_fwd, 0], A[keep_rev, 1]])
                                dv_d = np.concatenate([A[keep_fwd, 1], A[keep_rev, 0]])
                                dw_d = np.concatenate([d_n[keep_fwd], d_n[keep_rev]])
                                if len(du_d) > 1:
                                    kd = du_d * int(blk.n) + dv_d
                                    ord_kd = np.argsort(kd, kind="quicksort")
                                    kds = kd[ord_kd]
                                    diff_d = np.empty(len(kds), dtype=bool)
                                    diff_d[0] = True
                                    diff_d[1:] = kds[1:] != kds[:-1]
                                    kpd = np.flatnonzero(diff_d)
                                    seld = ord_kd[kpd]
                                    du_ds, dv_ds, dw_ds = du_d[seld], dv_d[seld], dw_d[seld].copy()
                                    k_ds = kds[kpd]
                                    dpd = np.flatnonzero(~diff_d)
                                    if len(dpd):
                                        grpd = np.searchsorted(kpd, dpd, side="right") - 1
                                        np.minimum.at(dw_ds, grpd, dw_d[ord_kd[dpd]])
                                else:
                                    du_ds, dv_ds, dw_ds = du_d, dv_d, dw_d
                                    k_ds = (du_d.astype(np.int64) * int(blk.n) + dv_d.astype(np.int64)) if len(du_d) else np.empty(0, dtype=np.int64)
                                door_adj_tup = (du_ds, dv_ds, dw_ds, k_ds)
                                if len(d_adj_cache) >= 16:
                                    d_adj_cache.clear()
                                d_adj_cache[door_sig] = door_adj_tup
                            du_dt, dv_dt, dw_dt, k_dt = door_adj_tup
                            o32 = np.int32(o)
                            if len(du_dt):
                                tile_adj_s.append(du_dt.astype(np.int32) + o32)
                                tile_adj_d.append(dv_dt.astype(np.int32) + o32)
                                tile_adj_w.append(dw_dt)
                                tile_adj_kloc.append(k_dt)
                            continue
                    if len(du_s):
                        o32 = np.int32(o)
                        tile_adj_s.append(du_s + o32)
                        tile_adj_d.append(dv_s + o32)
                        tile_adj_w.append(dw_s)
                        tile_adj_kloc.append(blk.B.get("_dir_k_loc"))

            # Fuse Overworld source-reviewed-surfaces.json quads (nodes N_poly .. N_base - 1)
            orig_allowed_poly = allowed_poly[:N_poly].copy()
            primary_flood_seeds: set[int] = set()
            rev_int_tuple = None
            if N_rev > 0 and rev_patches is not None:
                r_slice = slice(N_poly, N_base)
                cx[r_slice] = rev_patches["cx"]
                cy[r_slice] = rev_patches["cy"]
                cz[r_slice] = rev_patches["cz"]
                rect[r_slice] = rev_patches["rect"]
                rev_valid = np.ones(N_rev, dtype=bool)
                # R223: On rebaked ernav-block-3 tiles (which include full 0.25m solid asset collision),
                # mask out stale non-phase reviewed-surface cells that sit inside solid rocks/trees (no walkable poly).
                _rp_static = ~rev_patches["is_phase"]
                if np.any(_rp_static):
                    _rx_s, _ry_s, _rz_s = rev_patches["cx"], rev_patches["cy"], rev_patches["cz"]
                    for _blk_r, _ in loaded:
                        if not _is_block3(_blk_r) or _blk_r.n == 0:
                            continue
                        _in_b3 = (
                            _rp_static
                            & (_rx_s >= _blk_r.ox) & (_rx_s < _blk_r.ox + 256.0)
                            & (_rz_s >= _blk_r.oz) & (_rz_s < _blk_r.oz + 256.0)
                        )
                        _ib_idx = np.flatnonzero(_in_b3)
                        if len(_ib_idx):
                            _wk_b3 = _ow_points_have_walkable_poly(
                                _blk_r, _rx_s[_ib_idx], _ry_s[_ib_idx], _rz_s[_ib_idx], tol=0.95
                            )
                            if not np.all(_wk_b3):
                                # R225 (Ticket ext-20261209-193639-8d6e3f61): Only mask out a non-phase reviewed-surface
                                # cell on ernav-block-3 when it ALSO hits a solid wall/obstacle (cnt==0 or overhead wall),
                                # preserving open-air pillar/platform cells (e.g. claude.ad8-grave-pillar-m60_50_55).
                                _miss_b3 = _ib_idx[~_wk_b3]
                                _wall_b3 = _ow_points_hit_solid_wall(
                                    _blk_r, _rx_s[_miss_b3], _ry_s[_miss_b3], _rz_s[_miss_b3], wall_hi=22.0
                                )
                                if np.any(_wall_b3):
                                    rev_valid[_miss_b3[_wall_b3]] = False
                if not np.all(rev_valid):
                    rect[r_slice][~rev_valid] = np.nan
                allowed_poly[r_slice] = rev_valid
                gate_ok[r_slice] = rev_valid
                if phase_shadow_cells and N_poly > 0:
                    gx_p = np.floor(cx[:N_poly] / 4.0).astype(np.int64)
                    gz_p = np.floor(cz[:N_poly] / 4.0).astype(np.int64)
                    for (sx_k, sz_k), max_cy in phase_shadow_cells.items():
                        hit_sh = (gx_p == sx_k) & (gz_p == sz_k) & (cy[:N_poly] > max_cy + 4.0)
                        if np.any(hit_sh):
                            gate_ok[:N_poly][hit_sh] = False
                ru_int = rev_patches["adj_u"].astype(np.int64) + N_poly
                rv_int = rev_patches["adj_v"].astype(np.int64) + N_poly
                if len(ru_int) and not np.all(rev_valid):
                    _keep_rv = rev_valid[ru_int - N_poly] & rev_valid[rv_int - N_poly]
                    ru_int, rv_int = ru_int[_keep_rv], rv_int[_keep_rv]
                if len(ru_int):
                    if near_ow_doors:
                        keep_ra = np.ones(len(ru_int), dtype=bool)
                        rax0, rax1 = np.minimum(cx[ru_int], cx[rv_int]), np.maximum(cx[ru_int], cx[rv_int])
                        raz0, raz1 = np.minimum(cz[ru_int], cz[rv_int]), np.maximum(cz[ru_int], cz[rv_int])
                        ray0, ray1 = np.minimum(cy[ru_int], cy[rv_int]), np.maximum(cy[ru_int], cy[rv_int])
                        for d_r in near_ow_doors:
                            dpx, dpy, dpz = d_r["position"][0] + 128.0, d_r["position"][1], d_r["position"][2] + 128.0
                            rad_r = float(d_r.get("halfWidth", 2.0)) + float(d_r.get("height", 4.0)) + float(d_r.get("halfDepth", 0.3)) + 1.5
                            cand_ri = np.flatnonzero(
                                (rax0 <= dpx + rad_r) & (rax1 >= dpx - rad_r)
                                & (raz0 <= dpz + rad_r) & (raz1 >= dpz - rad_r)
                                & (ray0 <= dpy + rad_r) & (ray1 >= dpy - rad_r)
                            )
                            for ri_k in cand_ri:
                                u_r, v_r = int(ru_int[ri_k]), int(rv_int[ri_k])
                                pa_r = [float(cx[u_r]) - 128.0, float(cy[u_r]), float(cz[u_r]) - 128.0]
                                pb_r = [float(cx[v_r]) - 128.0, float(cy[v_r]), float(cz[v_r]) - 128.0]
                                if crosses_door(pa_r, pb_r, d_r) or crosses_door(pb_r, pa_r, d_r):
                                    keep_ra[ri_k] = False
                        ru_int, rv_int = ru_int[keep_ra], rv_int[keep_ra]
                    if len(ru_int):
                        rw_int = np.sqrt((cx[ru_int] - cx[rv_int]) ** 2 + (cy[ru_int] - cy[rv_int]) ** 2 + (cz[ru_int] - cz[rv_int]) ** 2)
                        rev_int_w_raw = rw_int
                        rev_int_tuple = (ru_int.astype(np.int32), rv_int.astype(np.int32), rw_int)
                    else:
                        rev_int_w_raw = np.empty(0, dtype=np.float64)
                # Stitch each reviewed patch onto overlapping Format-2 tiles (and touching prior patches) using cached static index pairs
                p_cur_off = 0
                patch_offsets: list[tuple[dict, int]] = []
                for rp in rev_list:
                    kn_p = len(rp["cx"])
                    if kn_p == 0:
                        continue
                    rv_x0, rv_x1 = float(rp["xmin"]) - 0.5, float(rp["xmax"]) + 0.5
                    rv_z0, rv_z1 = float(rp["zmin"]) - 0.5, float(rp["zmax"]) + 0.5
                    rv_y0, rv_y1 = float(rp["cy"].min()) - 0.7, float(rp["cy"].max()) + 0.7
                    rp_doors = []
                    for d_r in near_ow_doors:
                        dpx, dpy, dpz = d_r["position"][0] + 128.0, d_r["position"][1], d_r["position"][2] + 128.0
                        rad_r = float(d_r.get("halfWidth", 2.0)) + float(d_r.get("height", 4.0)) + float(d_r.get("halfDepth", 0.3)) + 1.5
                        if rv_x0 - rad_r <= dpx <= rv_x1 + rad_r and rv_z0 - rad_r <= dpz <= rv_z1 + rad_r and rv_y0 - rad_r <= dpy <= rv_y1 + rad_r:
                            rp_doors.append((d_r, dpx, dpy, dpz, rad_r))

                    blk_cache = rp.setdefault("blk_stitches", {})
                    rp_rect = rp["rect"]
                    rp_cx_a, rp_cy_a, rp_cz_a = rp["cx"], rp["cy"], rp["cz"]

                    def _emit_stitch_arrays(rn_arr: np.ndarray, tn_arr: np.ndarray, dw_arr: np.ndarray) -> None:
                        if not len(rn_arr):
                            return
                        if not np.all(rev_valid):
                            _ok_st = rev_valid[rn_arr - N_poly].copy()
                            _tn_rev = tn_arr >= N_poly
                            if np.any(_tn_rev):
                                _ok_st[_tn_rev] &= rev_valid[tn_arr[_tn_rev] - N_poly]
                            rn_arr, tn_arr, dw_arr = rn_arr[_ok_st], tn_arr[_ok_st], dw_arr[_ok_st]
                            if not len(rn_arr):
                                return
                        if rp_doors:
                            keep_st = np.ones(len(rn_arr), dtype=bool)
                            mx_a = 0.5 * (cx[rn_arr] + cx[tn_arr])
                            my_a = 0.5 * (cy[rn_arr] + cy[tn_arr])
                            mz_a = 0.5 * (cz[rn_arr] + cz[tn_arr])
                            for d_r, dpx, dpy, dpz, rad_r in rp_doors:
                                cand_si = np.flatnonzero(
                                    (np.abs(mx_a - dpx) <= rad_r)
                                    & (np.abs(mz_a - dpz) <= rad_r)
                                    & (np.abs(my_a - dpy) <= rad_r)
                                )
                                for si_k in cand_si:
                                    u_s, v_s = int(rn_arr[si_k]), int(tn_arr[si_k])
                                    pw_r = [float(cx[u_s]) - 128.0, float(cy[u_s]), float(cz[u_s]) - 128.0]
                                    pw_t = [float(cx[v_s]) - 128.0, float(cy[v_s]), float(cz[v_s]) - 128.0]
                                    if crosses_door(pw_r, pw_t, d_r) or crosses_door(pw_t, pw_r, d_r):
                                        keep_st[si_k] = False
                            rn_arr, tn_arr, dw_arr = rn_arr[keep_st], tn_arr[keep_st], dw_arr[keep_st]
                        if len(rn_arr):
                            tn_poly = tn_arr[tn_arr < N_poly]
                            if len(tn_poly):
                                new_seeds = tn_poly[~orig_allowed_poly[tn_poly]]
                                if len(new_seeds):
                                    primary_flood_seeds.update(new_seeds.tolist())
                            allowed_poly[tn_arr] = True
                            su_b = np.concatenate([rn_arr, tn_arr])
                            sv_b = np.concatenate([tn_arr, rn_arr])
                            sw_b = np.concatenate([dw_arr, dw_arr])
                            patch_s.append(su_b); patch_d.append(sv_b); patch_w.append(sw_b)

                    for i_blk, (blk_s, _) in enumerate(loaded):
                        if blk_s.n == 0 or rv_x1 < blk_s.ox or rv_x0 > blk_s.ox + 256.0 or rv_z1 < blk_s.oz or rv_z0 > blk_s.oz + 256.0:
                            continue
                        bkey = (blk_s.id, blk_s.n)
                        st_entry = blk_cache.get(bkey)
                        if st_entry is None:
                            cand_bp = np.flatnonzero(
                                (blk_s.rx1 >= rv_x0) & (blk_s.rx0 <= rv_x1)
                                & (blk_s.rz1 >= rv_z0) & (blk_s.rz0 <= rv_z1)
                                & (blk_s.cy >= rv_y0) & (blk_s.cy <= rv_y1)
                            )
                            lr_l, bp_l, dw_l = [], [], []
                            if len(cand_bp):
                                ord_bp = np.argsort(blk_s.rx0[cand_bp])
                                cand_bp = cand_bp[ord_bp]
                                b_rx0, b_rz0, b_rx1, b_rz1 = blk_s.rx0[cand_bp], blk_s.rz0[cand_bp], blk_s.rx1[cand_bp], blk_s.rz1[cand_bp]
                                b_cx, b_cy, b_cz = blk_s.cx[cand_bp], blk_s.cy[cand_bp], blk_s.cz[cand_bp]
                                max_bw = float(np.max(b_rx1 - b_rx0)) + 0.46
                                lo_b = np.searchsorted(b_rx0, rp_rect[:, 0] - max_bw, side="left")
                                hi_b = np.searchsorted(b_rx0, rp_rect[:, 2] + 0.46, side="right")
                                for lk_i in range(kn_p):
                                    lb_i, hb_i = int(lo_b[lk_i]), int(hi_b[lk_i])
                                    if lb_i >= hb_i:
                                        continue
                                    x0_r, z0_r, x1_r, z1_r = rp_rect[lk_i]
                                    yr = float(rp_cy_a[lk_i])
                                    dx_b = np.maximum(0.0, np.maximum(b_rx0[lb_i:hb_i] - x1_r, x0_r - b_rx1[lb_i:hb_i]))
                                    dz_b = np.maximum(0.0, np.maximum(b_rz0[lb_i:hb_i] - z1_r, z0_r - b_rz1[lb_i:hb_i]))
                                    d2_b = dx_b * dx_b + dz_b * dz_b
                                    hit_b = np.flatnonzero((d2_b <= 0.2025) & (np.abs(b_cy[lb_i:hb_i] - yr) <= 0.65))
                                    if len(hit_b) > 4:
                                        sc_b = d2_b[hit_b] + 0.25 * np.square(b_cy[lb_i:hb_i][hit_b] - yr)
                                        hit_b = hit_b[np.argpartition(sc_b, 4)[:4]]
                                    for hb_sub in hit_b:
                                        bi_q = lb_i + int(hb_sub)
                                        if float(d2_b[hb_sub]) > 1e-4:
                                            cx_r_cl = min(max(float(b_cx[bi_q]), x0_r), x1_r)
                                            cz_r_cl = min(max(float(b_cz[bi_q]), z0_r), z1_r)
                                            cx_b_cl = min(max(cx_r_cl, float(b_rx0[bi_q])), float(b_rx1[bi_q]))
                                            cz_b_cl = min(max(cz_r_cl, float(b_rz0[bi_q])), float(b_rz1[bi_q]))
                                            if blk_s.floor_at(0.5 * (cx_r_cl + cx_b_cl), 0.5 * (yr + float(b_cy[bi_q])), 0.5 * (cz_r_cl + cz_b_cl), up=0.65, down=0.65) is None:
                                                continue
                                        lr_l.append(lk_i)
                                        bp_l.append(int(cand_bp[bi_q]))
                                        dw_l.append(max(0.005, math.dist((rp_cx_a[lk_i], yr, rp_cz_a[lk_i]), (b_cx[bi_q], b_cy[bi_q], b_cz[bi_q]))))
                            st_entry = (
                                np.asarray(lr_l, dtype=np.int64),
                                np.asarray(bp_l, dtype=np.int64),
                                np.asarray(dw_l, dtype=np.float64),
                            )
                            blk_cache[bkey] = st_entry
                        lr_a, bp_a, dw_a = st_entry
                        if len(lr_a):
                            _emit_stitch_arrays(lr_a + (N_poly + p_cur_off), bp_a + int(off[i_blk]), dw_a)

                    patch_cache = rp.setdefault("patch_stitches", {})
                    for prev_rp, prev_off in patch_offsets:
                        if rv_x1 < prev_rp["xmin"] or rv_x0 > prev_rp["xmax"] or rv_z1 < prev_rp["zmin"] or rv_z0 > prev_rp["zmax"]:
                            continue
                        pkey = prev_rp["id"]
                        pst = patch_cache.get(pkey)
                        if pst is None:
                            pr_rect = prev_rp["rect"]
                            pr_cx, pr_cy, pr_cz = prev_rp["cx"], prev_rp["cy"], prev_rp["cz"]
                            lr_p, pr_p, dw_p = [], [], []
                            ord_pr = np.argsort(pr_rect[:, 0])
                            s_rect = pr_rect[ord_pr]
                            s_cx, s_cy, s_cz = pr_cx[ord_pr], pr_cy[ord_pr], pr_cz[ord_pr]
                            max_pw = float(np.max(s_rect[:, 2] - s_rect[:, 0])) + 0.46
                            lo_p = np.searchsorted(s_rect[:, 0], rp_rect[:, 0] - max_pw, side="left")
                            hi_p = np.searchsorted(s_rect[:, 0], rp_rect[:, 2] + 0.46, side="right")
                            for lk_i in range(kn_p):
                                lp_i, hp_i = int(lo_p[lk_i]), int(hi_p[lk_i])
                                if lp_i >= hp_i:
                                    continue
                                x0_r, z0_r, x1_r, z1_r = rp_rect[lk_i]
                                yr = float(rp_cy_a[lk_i])
                                dx_p = np.maximum(0.0, np.maximum(s_rect[lp_i:hp_i, 0] - x1_r, x0_r - s_rect[lp_i:hp_i, 2]))
                                dz_p = np.maximum(0.0, np.maximum(s_rect[lp_i:hp_i, 1] - z1_r, z0_r - s_rect[lp_i:hp_i, 3]))
                                hit_p = np.flatnonzero((dx_p * dx_p + dz_p * dz_p <= 0.2025) & (np.abs(s_cy[lp_i:hp_i] - yr) <= 0.65))
                                for hp_sub in hit_p[:4]:
                                    pi_q = lp_i + int(hp_sub)
                                    lr_p.append(lk_i)
                                    pr_p.append(int(ord_pr[pi_q]))
                                    dw_p.append(max(0.005, math.dist((rp_cx_a[lk_i], yr, rp_cz_a[lk_i]), (s_cx[pi_q], s_cy[pi_q], s_cz[pi_q]))))
                            pst = (
                                np.asarray(lr_p, dtype=np.int64),
                                np.asarray(pr_p, dtype=np.int64),
                                np.asarray(dw_p, dtype=np.float64),
                            )
                            patch_cache[pkey] = pst
                        lr_pa, pr_pa, dw_pa = pst
                        if len(lr_pa):
                            _emit_stitch_arrays(lr_pa + (N_poly + p_cur_off), pr_pa + (N_poly + prev_off), dw_pa)

                    patch_offsets.append((rp, p_cur_off))
                    p_cur_off += kn_p

            adj_s = tile_adj_s + patch_s
            adj_d = tile_adj_d + patch_d
            adj_w = tile_adj_w + patch_w

            if M_cur > 0 and (tile_adj_s or patch_s or rev_int_tuple is not None):
                active_step_cls = []
                for cl in cur_links:
                    if not cl["is_curated"] or len(cl["pts_er"]) < 2:
                        continue
                    is_wgap = all(k == "walk_gap" for k in cl["seg_kinds"])
                    if is_wgap and (not cl.get("instruction") or len(cl["pts_er"]) != 2):
                        continue
                    if not is_wgap and (cl.get("difficulty") or float(cl.get("difficultyPenalty") or 0.0) >= 20.0):
                        continue
                    p0_e, p1_e = cl["pts_er"][0], cl["pts_er"][-1]
                    dy_step = p0_e[1] - p1_e[1]
                    abs_dy = abs(dy_step)
                    len_c = math.hypot(p1_e[0] - p0_e[0], p1_e[2] - p0_e[2])
                    if len_c < 0.15 or len_c > 12.5:
                        continue
                    if is_wgap and abs_dy < 0.45:
                        continue
                    if not is_wgap and (abs_dy < 0.35 or abs_dy > 6.0):
                        continue
                    ux_c, uz_c = (p1_e[0] - p0_e[0]) / len_c, (p1_e[2] - p0_e[2]) / len_c
                    mx_c, my_c, mz_c = 0.5 * (p0_e[0] + p1_e[0]), 0.5 * (p0_e[1] + p1_e[1]), 0.5 * (p0_e[2] + p1_e[2])
                    rad_h = 8.8 if is_wgap else min(7.2, max(4.6 if abs_dy >= 1.5 else 2.6, 0.55 * len_c + 1.4))
                    rad_v = 1.25 if is_wgap else min(3.6, max(1.5, 0.55 * abs_dy + 0.9))
                    active_step_cls.append((is_wgap, p0_e, p1_e, dy_step, abs_dy, len_c, ux_c, uz_c, mx_c, my_c, mz_c, rad_h, rad_v))
                if active_step_cls:
                    near_step_poly = np.zeros(N_base, dtype=bool)
                    step_hit_tiles: dict[int, np.ndarray] = {}
                    for i_st, (blk_st, _) in enumerate(loaded):
                        bxi_st = _get_blk_rx0_idx(blk_st)
                        if not bxi_st:
                            continue
                        ox0_b, ox1_b = blk_st.ox, blk_st.ox + blk_st.bw * blk_st.cs
                        oz0_b, oz1_b = blk_st.oz, blk_st.oz + blk_st.bh * blk_st.cs
                        local_hit = None
                        for _, _, _, _, _, _, _, _, mx_c, my_c, mz_c, rad_h, rad_v in active_step_cls:
                            r_box = rad_h + 1.0
                            if mx_c + r_box < ox0_b or mx_c - r_box > ox1_b or mz_c + r_box < oz0_b or mz_c - r_box > oz1_b:
                                continue
                            ord_xs, sx0_s, srx1_s, srz0_s, srz1_s, scy_s, _, max_w_s = bxi_st
                            lo_s_b = int(np.searchsorted(sx0_s, mx_c - r_box - max_w_s, side="left"))
                            hi_s_b = int(np.searchsorted(sx0_s, mx_c + r_box, side="right"))
                            if lo_s_b < hi_s_b:
                                sub_st = np.flatnonzero(
                                    (srx1_s[lo_s_b:hi_s_b] >= mx_c - r_box)
                                    & (srz0_s[lo_s_b:hi_s_b] <= mz_c + r_box) & (srz1_s[lo_s_b:hi_s_b] >= mz_c - r_box)
                                    & (np.abs(scy_s[lo_s_b:hi_s_b] - my_c) <= rad_v + 0.6)
                                )
                                if len(sub_st):
                                    cand_st = ord_xs[lo_s_b + sub_st]
                                    hit_st = cand_st[(np.abs(blk_st.cx[cand_st] - mx_c) <= r_box) & (np.abs(blk_st.cz[cand_st] - mz_c) <= r_box)]
                                    if len(hit_st):
                                        if local_hit is None:
                                            local_hit = np.zeros(blk_st.n, dtype=bool)
                                        local_hit[hit_st] = True
                        if local_hit is not None:
                            loc_idx_st = np.flatnonzero(local_hit)
                            if len(loc_idx_st):
                                o_st = int(off[i_st])
                                near_step_poly[o_st:o_st + blk_st.n] = local_hit
                                step_hit_tiles[i_st] = loc_idx_st
                    if N_rev > 0:
                        r_sl_st = slice(N_poly, N_base)
                        st_xmin = min(c[8] - (c[11] + 1.0) for c in active_step_cls)
                        st_xmax = max(c[8] + (c[11] + 1.0) for c in active_step_cls)
                        st_ymin = min(c[9] - (c[12] + 0.6) for c in active_step_cls)
                        st_ymax = max(c[9] + (c[12] + 0.6) for c in active_step_cls)
                        st_zmin = min(c[10] - (c[11] + 1.0) for c in active_step_cls)
                        st_zmax = max(c[10] + (c[11] + 1.0) for c in active_step_cls)
                        near_step_poly[r_sl_st] = (
                            (cx[r_sl_st] >= st_xmin) & (cx[r_sl_st] <= st_xmax)
                            & (cz[r_sl_st] >= st_zmin) & (cz[r_sl_st] <= st_zmax)
                            & (cy[r_sl_st] >= st_ymin) & (cy[r_sl_st] <= st_ymax)
                        )
                    sub_chunks = []
                    for ci_t, (sa_t, da_t, wa_t) in enumerate(zip(tile_adj_s, tile_adj_d, tile_adj_w)):
                        if not len(sa_t):
                            continue
                        bi_st = int(np.searchsorted(off[1:], int(sa_t[0]), side="right"))
                        loc_idx_st = step_hit_tiles.get(bi_st)
                        if loc_idx_st is None:
                            continue
                        blk_st = loaded[bi_st][0]
                        da_st = blk_st.B.get("_dir_adj")
                        if da_st is not None and wa_t is da_st[4]:
                            u_ptr_st = da_st[5]
                            st_p = u_ptr_st[loc_idx_st]
                            cn_p = u_ptr_st[loc_idx_st + 1] - st_p
                            tot_p = int(cn_p.sum())
                            if tot_p > 0:
                                g_sp = np.repeat(np.cumsum(cn_p) - cn_p, cn_p)
                                pos_t = np.repeat(st_p, cn_p) + (np.arange(tot_p, dtype=np.int64) - g_sp)
                            else:
                                pos_t = np.empty(0, dtype=np.int64)
                        else:
                            pos_t = np.flatnonzero(near_step_poly[sa_t])
                        if len(pos_t):
                            sub_chunks.append((0, ci_t, pos_t, sa_t[pos_t], da_t[pos_t], wa_t[pos_t]))
                    for ci_p, (sa_p, da_p, wa_p) in enumerate(zip(patch_s, patch_d, patch_w)):
                        pos_p = np.flatnonzero(near_step_poly[sa_p])
                        if len(pos_p):
                            sub_chunks.append((1, ci_p, pos_p, sa_p[pos_p], da_p[pos_p], wa_p[pos_p]))
                    if rev_int_tuple is not None:
                        pos_ri = np.flatnonzero(near_step_poly[rev_int_tuple[0]])
                        if len(pos_ri):
                            sub_chunks.append((2, 0, pos_ri, rev_int_tuple[0][pos_ri], rev_int_tuple[1][pos_ri], rev_int_tuple[2][pos_ri]))
                    if sub_chunks:
                        base_s = np.concatenate([c[3] for c in sub_chunks])
                        base_d = np.concatenate([c[4] for c in sub_chunks])
                        base_w = np.concatenate([c[5] for c in sub_chunks]).astype(np.float64, copy=True)
                        bs_x_sub = cx[base_s]
                        sub_sort = np.argsort(bs_x_sub)
                        bs_order = sub_sort
                        bs_x_sorted = bs_x_sub[sub_sort]
                        for is_wgap, p0_e, p1_e, dy_step, abs_dy, len_c, ux_c, uz_c, mx_c, my_c, mz_c, rad_h, rad_v in active_step_cls:
                            lo_bs = int(np.searchsorted(bs_x_sorted, mx_c - (rad_h + 1.0), side="left"))
                            hi_bs = int(np.searchsorted(bs_x_sorted, mx_c + (rad_h + 1.0), side="right"))
                            sub_ord = bs_order[lo_bs:hi_bs]
                            if not len(sub_ord):
                                continue
                            su_sub = base_s[sub_ord]
                            cand_idx = sub_ord[
                                (np.abs(cz[su_sub] - mz_c) <= rad_h + 1.0)
                                & (np.abs(cy[su_sub] - my_c) <= rad_v + 0.6)
                            ]
                            if len(cand_idx):
                                su_c, dv_c = base_s[cand_idx], base_d[cand_idx]
                                dy_e = cy[su_c] - cy[dv_c]
                                fwd_e = (cx[dv_c] - cx[su_c]) * ux_c + (cz[dv_c] - cz[su_c]) * uz_c
                                dh_e = np.hypot(0.5 * (cx[su_c] + cx[dv_c]) - mx_c, 0.5 * (cz[su_c] + cz[dv_c]) - mz_c)
                                dv_e = np.abs(0.5 * (cy[su_c] + cy[dv_c]) - my_c)
                                if is_wgap:
                                    hit_step = (dh_e <= rad_h) & (dv_e <= rad_v) & (np.abs(dy_e) >= 0.22) & (dy_e * dy_step > 0.0) & (fwd_e > 0.0)
                                    if np.any(hit_step):
                                        base_w[cand_idx[hit_step]] += 24.0
                                else:
                                    emx, emz = 0.5 * (cx[su_c] + cx[dv_c]), 0.5 * (cz[su_c] + cz[dv_c])
                                    s_proj = (emx - p0_e[0]) * ux_c + (emz - p0_e[2]) * uz_c
                                    lat_e = np.abs(-(emx - p0_e[0]) * uz_c + (emz - p0_e[2]) * ux_c)
                                    pad_s = min(2.4, max(0.35 * len_c + 0.15, 0.6 * abs_dy)) if abs_dy >= 1.5 else min(1.2, 0.35 * len_c + 0.15)
                                    max_lat = min(5.2, max(3.8, 0.75 * len_c + 1.0)) if abs_dy >= 1.5 else min(2.8, max(1.4, 0.42 * len_c + 0.6))
                                    hit_step = (s_proj >= -pad_s) & (s_proj <= len_c + pad_s) & (lat_e <= max_lat) & (dv_e <= rad_v) & (fwd_e > 0.02) & (dy_e * dy_step > 0.0) & (np.abs(dy_e) >= 0.03)
                                    if np.any(hit_step):
                                        rate_y = 38.0 / max(0.5, abs_dy) + 4.0
                                        base_w[cand_idx[hit_step]] += np.abs(dy_e[hit_step]) * rate_y
                                    su_safe = np.minimum(su_c, max(0, N_poly - 1))
                                    dv_safe = np.minimum(dv_c, max(0, N_poly - 1))
                                    non_native_end = (su_c >= N_poly) | (dv_c >= N_poly) | (~orig_allowed_poly[su_safe]) | (~orig_allowed_poly[dv_safe])
                                    hit_nn_gap = non_native_end & (s_proj >= -0.60) & (s_proj <= len_c + 0.60) & (lat_e <= max(2.2, 0.45 * len_c + 0.65)) & (dv_e <= rad_v) & (fwd_e > 0.01)
                                    if np.any(hit_nn_gap):
                                        base_w[cand_idx[hit_nn_gap]] += 48.0
                        cur_pos = 0
                        for kind_c, ci_c, pos_c, _, _, w_orig_c in sub_chunks:
                            n_c = len(pos_c)
                            w_new_c = base_w[cur_pos:cur_pos + n_c]
                            cur_pos += n_c
                            if np.any(w_new_c != w_orig_c):
                                if kind_c == 0:
                                    tile_adj_w[ci_c] = tile_adj_w[ci_c].copy()
                                    tile_adj_w[ci_c][pos_c] = w_new_c
                                elif kind_c == 1:
                                    patch_w[ci_c] = patch_w[ci_c].copy()
                                    patch_w[ci_c][pos_c] = w_new_c
                                else:
                                    w_ri_cp = rev_int_tuple[2].copy()
                                    w_ri_cp[pos_c] = w_new_c
                                    rev_int_tuple = (rev_int_tuple[0], rev_int_tuple[1], w_ri_cp)

            _rev_idx_box = [None]

            def _resolve_on_rev_nodes(pt_er, r_lim=2.5, up_lim=3.0, down_lim=2.2) -> int:
                if N_rev <= 0:
                    return -1
                r_idx = _rev_idx_box[0]
                if r_idx is None:
                    _rev_sl_r = slice(N_poly, N_base)
                    _rev_x0_all = rect[_rev_sl_r, 0]
                    _rev_valid_i = np.flatnonzero(~np.isnan(_rev_x0_all))
                    _rev_ord_x = _rev_valid_i[np.argsort(_rev_x0_all[_rev_valid_i])] if len(_rev_valid_i) else np.empty(0, dtype=np.int64)
                    _rev_max_w = float(np.max(rect[_rev_sl_r, 2][_rev_ord_x] - _rev_x0_all[_rev_ord_x])) if len(_rev_ord_x) else 0.0
                    r_idx = (
                        _rev_ord_x,
                        _rev_x0_all[_rev_ord_x],
                        rect[_rev_sl_r, 2][_rev_ord_x],
                        rect[_rev_sl_r, 1][_rev_ord_x],
                        rect[_rev_sl_r, 3][_rev_ord_x],
                        cy[_rev_sl_r][_rev_ord_x],
                        _rev_max_w,
                    )
                    _rev_idx_box[0] = r_idx
                _rev_ord_x, _rev_sx0, _rev_srx1, _rev_srz0, _rev_srz1, _rev_scy, _rev_max_w = r_idx
                px_r, py_r, pz_r = float(pt_er[0]), float(pt_er[1]), float(pt_er[2])
                lo_r = int(np.searchsorted(_rev_sx0, px_r - r_lim - _rev_max_w, side="left"))
                hi_r = int(np.searchsorted(_rev_sx0, px_r + r_lim, side="right"))
                if lo_r >= hi_r:
                    return -1
                dy_sub_r = _rev_scy[lo_r:hi_r] - py_r
                sub_rv = np.flatnonzero(
                    (_rev_srx1[lo_r:hi_r] >= px_r - r_lim)
                    & (_rev_srz0[lo_r:hi_r] <= pz_r + r_lim) & (_rev_srz1[lo_r:hi_r] >= pz_r - r_lim)
                    & (dy_sub_r >= -down_lim) & (dy_sub_r <= up_lim)
                )
                if not len(sub_rv):
                    return -1
                loc_r = _rev_ord_x[lo_r + sub_rv]
                dx_rv = np.maximum(0.0, np.maximum(rect[N_poly + loc_r, 0] - px_r, px_r - rect[N_poly + loc_r, 2]))
                dz_rv = np.maximum(0.0, np.maximum(rect[N_poly + loc_r, 1] - pz_r, pz_r - rect[N_poly + loc_r, 3]))
                dh_rv = np.hypot(dx_rv, dz_rv)
                ok_rv = dh_rv <= r_lim
                if not np.any(ok_rv):
                    return -1
                loc_ok = loc_r[ok_rv]
                sc_rv = dh_rv[ok_rv] + 0.35 * np.abs(cy[N_poly + loc_ok] - py_r)
                return int(N_poly + loc_ok[int(np.argmin(sc_rv))])

            def _resolve_all_on_rev_nodes(pt_er, r_lim=1.0, up_lim=1.0, down_lim=1.0, max_k=6) -> list[int]:
                if N_rev <= 0:
                    return []
                if _rev_idx_box[0] is None:
                    _resolve_on_rev_nodes(pt_er, r_lim=r_lim, up_lim=up_lim, down_lim=down_lim)
                r_idx = _rev_idx_box[0]
                if r_idx is None:
                    return []
                _rev_ord_x, _rev_sx0, _rev_srx1, _rev_srz0, _rev_srz1, _rev_scy, _rev_max_w = r_idx
                px_r, py_r, pz_r = float(pt_er[0]), float(pt_er[1]), float(pt_er[2])
                lo_r = int(np.searchsorted(_rev_sx0, px_r - r_lim - _rev_max_w, side="left"))
                hi_r = int(np.searchsorted(_rev_sx0, px_r + r_lim, side="right"))
                if lo_r >= hi_r:
                    return []
                dy_sub_r = _rev_scy[lo_r:hi_r] - py_r
                sub_rv = np.flatnonzero(
                    (_rev_srx1[lo_r:hi_r] >= px_r - r_lim)
                    & (_rev_srz0[lo_r:hi_r] <= pz_r + r_lim) & (_rev_srz1[lo_r:hi_r] >= pz_r - r_lim)
                    & (dy_sub_r >= -down_lim) & (dy_sub_r <= up_lim)
                )
                if not len(sub_rv):
                    return []
                loc_r = _rev_ord_x[lo_r + sub_rv]
                dx_rv = np.maximum(0.0, np.maximum(rect[N_poly + loc_r, 0] - px_r, px_r - rect[N_poly + loc_r, 2]))
                dz_rv = np.maximum(0.0, np.maximum(rect[N_poly + loc_r, 1] - pz_r, pz_r - rect[N_poly + loc_r, 3]))
                dh_rv = np.hypot(dx_rv, dz_rv)
                ok_rv = dh_rv <= r_lim
                if not np.any(ok_rv):
                    return []
                loc_ok = loc_r[ok_rv]
                sc_rv = dh_rv[ok_rv] + 0.35 * np.abs(cy[N_poly + loc_ok] - py_r)
                ord_k = np.argsort(sc_rv)[:max_k]
                return [int(N_poly + loc_ok[int(i_k)]) for i_k in ord_k]

            # Wire first-class curated virtual endpoint nodes (vf = N_base + 2*k, vt = N_base + 2*k + 1)
            custom_edge_map: dict[tuple[int, int], int] = {}
            prioritized_poly_pairs: set[tuple[int, int]] = set()
            cur_pu_pv: list[tuple[int, int]] = []
            cur_all_pairs: list[tuple[int, int]] = []
            cs_u, cd_v, cw_v = [], [], []
            ow_door_boxes = []
            for d_ow in near_ow_doors:
                if d_ow.get("state") == "open" or d_ow.get("arenaFaces") is not None or not d_ow.get("position"):
                    continue
                dp_ow = d_ow["position"]
                r_ow = float(d_ow.get("halfWidth", 2.0)) + float(d_ow.get("height", 4.0)) + float(d_ow.get("halfDepth", 0.25)) + 0.5
                ow_door_boxes.append((
                    dp_ow[0] - r_ow, dp_ow[0] + r_ow,
                    dp_ow[1] - r_ow, dp_ow[1] + r_ow,
                    dp_ow[2] - r_ow, dp_ow[2] + r_ow,
                    str(d_ow.get("id") or ""),
                    d_ow,
                ))
            if M_cur > 0:
                _ep_key = (
                    tuple(sub_bids),
                    tuple((cl.get("id"), tuple(cl["pts_er"][0]), tuple(cl["pts_er"][-1])) for cl in cur_links),
                )
                _ep_cache = st.setdefault("_cur_ep_cache", {})
                _cached_ep = _ep_cache.get(_ep_key)
                if _cached_ep is not None:
                    cb_i, cp_i = _cached_ep[0].copy(), _cached_ep[1].copy()
                else:
                    cur_endpoints = []
                    for cl in cur_links:
                        cur_endpoints.append(cl["pts_er"][0])
                        cur_endpoints.append(cl["pts_er"][-1])
                    cb_i, cp_i = _resolve_on_blocks(loaded, cur_endpoints, r=2.0, up=0.65, down=0.65, min_cells=1, y_weight=0.35)
                    miss_ep = np.flatnonzero(cb_i < 0)
                    if len(miss_ep):
                        sub_ep = [cur_endpoints[int(m_i)] for m_i in miss_ep]
                        cb_fb, cp_fb = _resolve_on_blocks(loaded, sub_ep, r=3.2, up=3.8, down=2.8, min_cells=1, y_weight=1.25)
                        cb_i[miss_ep] = cb_fb
                        cp_i[miss_ep] = cp_fb
                    if len(_ep_cache) >= 8:
                        _ep_cache.pop(next(iter(_ep_cache)))
                    _ep_cache[_ep_key] = (cb_i.copy(), cp_i.copy())
                _cap_blk_by_id = {sub_bids[i_b]: loaded[i_b][0] for i_b in range(len(loaded))}
                for k, cl in enumerate(cur_links):
                    vf = N_base + 2 * k
                    vt = N_base + 2 * k + 1
                    p0_er, p1_er = cl["pts_er"][0], cl["pts_er"][-1]
                    p0_w, p1_w = cl["pts_w"][0], cl["pts_w"][-1]
                    cx[vf], cy[vf], cz[vf] = p0_er[0], p0_er[1], p0_er[2]
                    cx[vt], cy[vt], cz[vt] = p1_er[0], p1_er[1], p1_er[2]
                    rect[vf] = [p0_er[0], p0_er[2], p0_er[0], p0_er[2]]
                    rect[vt] = [p1_er[0], p1_er[2], p1_er[0], p1_er[2]]

                    b_f, q_f = int(cb_i[2 * k]), int(cp_i[2 * k])
                    b_t, q_t = int(cb_i[2 * k + 1]), int(cp_i[2 * k + 1])
                    is_cap_only = str(cl.get("id") or "").startswith("cap.")
                    # R208 (Tickets 20261205-235241-59e6e2ed / 20261124-152626-0b4eb2e0):
                    # Auto-generated seam-audit zero-gap cap.* step_jump links can bridge into phantom
                    # navmesh pockets buried inside solid masonry walls (e.g. Frenzied Flame Tower wall
                    # cap.m60_38_48_00.1108-1136 where cellmap has no walkable floor and 13-16m overhead masonry).
                    # Reject when BOTH endpoints sit inside solid masonry; never touches field-walked links.
                    if is_cap_only:
                        _sk_cap = set(cl.get("seg_kinds") or ())
                        if cl.get("kind"):
                            _sk_cap.add(str(cl.get("kind")))
                        _dh_cap = math.hypot(p1_er[0] - p0_er[0], p1_er[2] - p0_er[2])
                        _dy_cap = abs(p1_er[1] - p0_er[1])
                        if (_sk_cap & {"step_jump", "mount_jump", "drop"}) and _dh_cap <= 0.5 and _dy_cap <= 2.5:
                            _blk_f = loaded[b_f][0] if b_f >= 0 else _cap_blk_by_id.get(f"t{int(math.floor(p0_er[0] / 256.0))}_{int(math.floor(p0_er[2] / 256.0))}")
                            _blk_t = loaded[b_t][0] if b_t >= 0 else _cap_blk_by_id.get(f"t{int(math.floor(p1_er[0] / 256.0))}_{int(math.floor(p1_er[2] / 256.0))}")
                            _hit_f = bool(_ow_points_hit_solid_wall(_blk_f, np.array([p0_er[0]], dtype=np.float64), np.array([p0_er[1]], dtype=np.float64), np.array([p0_er[2]], dtype=np.float64), wall_hi=22.0)[0]) if _blk_f is not None else False
                            _hit_t = bool(_ow_points_hit_solid_wall(_blk_t, np.array([p1_er[0]], dtype=np.float64), np.array([p1_er[1]], dtype=np.float64), np.array([p1_er[2]], dtype=np.float64), wall_hi=22.0)[0]) if _blk_t is not None else False
                            if _hit_f and _hit_t:
                                allowed_poly[vf] = False
                                allowed_poly[vt] = False
                                cur_pu_pv.append((-1, -1))
                                continue

                    allowed_poly[vf] = True
                    allowed_poly[vt] = True
                    gate_ok[vf] = True
                    gate_ok[vt] = True

                    pu = int(off[b_f] + q_f) if b_f >= 0 else _resolve_on_rev_nodes(p0_er)
                    pv = int(off[b_t] + q_t) if b_t >= 0 else _resolve_on_rev_nodes(p1_er)
                    # R225 (Ticket ext-20261209-193639-8d6e3f61): Always also probe exact co-located reviewed-surface
                    # nodes (r<=0.35m, |dy|<=0.45m, incl. overlapping patches like grave-pillar / grave-pillar-down) so
                    # a lower/unrelated tile poly or sibling patch never steals a curated link endpoint without bridging
                    # across adjacent drops (e.g. snowfield tower base-to-fang).
                    _rev_u_list = _resolve_all_on_rev_nodes(p0_er, r_lim=0.35, up_lim=0.45, down_lim=0.45, max_k=4) if N_rev > 0 else []
                    _rev_v_list = _resolve_all_on_rev_nodes(p1_er, r_lim=0.35, up_lim=0.45, down_lim=0.45, max_k=4) if N_rev > 0 else []
                    _rev_u = _rev_u_list[0] if _rev_u_list else -1
                    _rev_v = _rev_v_list[0] if _rev_v_list else -1
                    if pu >= 0 and pu < N_poly and _rev_u >= 0 and abs(float(cy[pu]) - float(p0_er[1])) > 0.65 and abs(float(cy[_rev_u]) - float(p0_er[1])) <= 0.45:
                        pu = _rev_u
                    if pv >= 0 and pv < N_poly and _rev_v >= 0 and abs(float(cy[pv]) - float(p1_er[1])) > 0.65 and abs(float(cy[_rev_v]) - float(p1_er[1])) <= 0.45:
                        pv = _rev_v
                    def _multi_attach_cands(b_idx: int, q_main: int, pt_er_c, p_main: int) -> list[int]:
                        cands_out = [p_main] if p_main >= 0 else []
                        if b_idx >= 0 and q_main >= 0:
                            blk_m = loaded[b_idx][0]
                            rc_m = getattr(blk_m, "region_cells", None)
                            if not is_cap_only and rc_m is not None and q_main < len(rc_m) and int(rc_m[q_main]) >= 64:
                                return cands_out
                            o_m = int(off[b_idx])
                            xq, yq, zq = float(pt_er_c[0]), float(pt_er_c[1]), float(pt_er_c[2])
                            mac_cache = blk_m.B.setdefault("_mac_cache", {})
                            mc_key = (q_main, round(xq, 3), round(yq, 3), round(zq, 3), is_cap_only)
                            cached_locs = mac_cache.get(mc_key)
                            if cached_locs is not None:
                                for ql_c in cached_locs:
                                    pm_g = o_m + ql_c
                                    if pm_g not in cands_out:
                                        cands_out.append(pm_g)
                                return cands_out
                            r_m = 0.45 if is_cap_only else 0.28
                            y_m = 0.42 if is_cap_only else 0.35
                            bxi = _get_blk_rx0_idx(blk_m)
                            if not bxi:
                                mac_cache[mc_key] = ()
                                return cands_out
                            ord_x, sx0, srx1, srz0, srz1, scy, _, max_w = bxi
                            lo_x_m = int(np.searchsorted(sx0, xq - r_m - max_w, side="left"))
                            hi_x_m = int(np.searchsorted(sx0, xq + r_m, side="right"))
                            if lo_x_m >= hi_x_m:
                                mac_cache[mc_key] = ()
                                return cands_out
                            sub_hit = np.flatnonzero(
                                (srx1[lo_x_m:hi_x_m] >= xq - r_m)
                                & (srz0[lo_x_m:hi_x_m] <= zq + r_m) & (srz1[lo_x_m:hi_x_m] >= zq - r_m)
                                & (np.abs(scy[lo_x_m:hi_x_m] - yq) <= y_m)
                            )
                            cand_m = ord_x[lo_x_m + sub_hit] if len(sub_hit) else np.empty(0, dtype=np.int64)
                            extra_locs = []
                            if len(cand_m) > 1:
                                dx_m = np.maximum(0.0, np.maximum(blk_m.rx0[cand_m] - xq, xq - blk_m.rx1[cand_m]))
                                dz_m = np.maximum(0.0, np.maximum(blk_m.rz0[cand_m] - zq, zq - blk_m.rz1[cand_m]))
                                dh_m = np.hypot(dx_m, dz_m)
                                ok_dh = dh_m <= r_m
                                cand_m = cand_m[ok_dh]
                                dh_m = dh_m[ok_dh]
                                if len(cand_m) > 1:
                                    sc_m = dh_m + 1.2 * np.abs(blk_m.cy[cand_m] - yq)
                                    for km in np.argsort(sc_m)[:4]:
                                        qi_m = int(cand_m[int(km)])
                                        pm_g = o_m + qi_m
                                        if pm_g in cands_out:
                                            continue
                                        cl_x = min(max(xq, float(blk_m.rx0[qi_m])), float(blk_m.rx1[qi_m]))
                                        cl_z = min(max(zq, float(blk_m.rz0[qi_m])), float(blk_m.rz1[qi_m]))
                                        if not is_cap_only and blk_m.floor_at(0.5 * (xq + cl_x), yq, 0.5 * (zq + cl_z), up=0.55, down=0.55) is None:
                                            continue
                                        extra_locs.append(qi_m)
                                        cands_out.append(pm_g)
                            mac_cache[mc_key] = tuple(extra_locs)
                        return cands_out

                    pu_cands = _multi_attach_cands(b_f, q_f, p0_er, pu)
                    pv_cands = _multi_attach_cands(b_t, q_t, p1_er, pv)
                    for _ru_i in _rev_u_list:
                        if _ru_i not in pu_cands:
                            pu_cands.append(_ru_i)
                    for _rv_i in _rev_v_list:
                        if _rv_i not in pv_cands:
                            pv_cands.append(_rv_i)
                    cur_pu_pv.append((pu, pv))
                    for u_c in (pu_cands or [-1]):
                        for v_c in (pv_cands or [-1]):
                            cur_all_pairs.append((u_c, v_c))
                    if cl["prioritized"] and pu >= 0 and pv >= 0 and pu != pv:
                        prioritized_poly_pairs.add((pu, pv))

                    att_factor = 0.45 if cl["prioritized"] else (0.75 if cl["is_curated"] else 1.0)
                    cl_lift_pid = ""
                    if cl.get("liftId") and ":" in str(cl["liftId"]):
                        cl_lift_pid = str(cl["liftId"]).split(":")[1]
                    if ow_door_boxes:
                        p0x, p0y, p0z = p0_w[0], p0_w[1], p0_w[2]
                        p1x, p1y, p1z = p1_w[0], p1_w[1], p1_w[2]
                        p0_doors = [
                            b for b in ow_door_boxes
                            if b[0] - 5.0 <= p0x <= b[1] + 5.0 and b[4] - 5.0 <= p0z <= b[5] + 5.0 and b[2] - 5.0 <= p0y <= b[3] + 5.0
                            and not (cl_lift_pid and b[6].startswith("liftshaft:") and cl_lift_pid in b[6])
                        ]
                        p1_doors = [
                            b for b in ow_door_boxes
                            if b[0] - 5.0 <= p1x <= b[1] + 5.0 and b[4] - 5.0 <= p1z <= b[5] + 5.0 and b[2] - 5.0 <= p1y <= b[3] + 5.0
                            and not (cl_lift_pid and b[6].startswith("liftshaft:") and cl_lift_pid in b[6])
                        ]
                    else:
                        p0_doors = p1_doors = ()
                    for pu_i in pu_cands:
                        blocked_u = False
                        if p0_doors:
                            pux, puy, puz = float(cx[pu_i]) - 128.0, float(cy[pu_i]), float(cz[pu_i]) - 128.0
                            pu_w = [pux, puy, puz]
                            lox, hix = (pux, p0_w[0]) if pux <= p0_w[0] else (p0_w[0], pux)
                            loy, hiy = (puy, p0_w[1]) if puy <= p0_w[1] else (p0_w[1], puy)
                            loz, hiz = (puz, p0_w[2]) if puz <= p0_w[2] else (p0_w[2], puz)
                            for bx0, bx1, by0, by1, bz0, bz1, _, d_box in p0_doors:
                                if hix >= bx0 and lox <= bx1 and hiz >= bz0 and loz <= bz1 and hiy >= by0 and loy <= by1:
                                    if crosses_door(pu_w, p0_w, d_box):
                                        blocked_u = True
                                        break
                        if not blocked_u:
                            if cl["is_curated"]:
                                if pu_i < N_poly and not orig_allowed_poly[pu_i]:
                                    primary_flood_seeds.add(pu_i)
                                allowed_poly[pu_i] = True
                            d_pu = max(0.005, att_factor * math.dist(p0_er, (cx[pu_i], cy[pu_i], cz[pu_i])))
                            cs_u.append(pu_i); cd_v.append(vf); cw_v.append(d_pu)
                    for pv_i in pv_cands:
                        blocked_v = False
                        if p1_doors:
                            pvx, pvy, pvz = float(cx[pv_i]) - 128.0, float(cy[pv_i]), float(cz[pv_i]) - 128.0
                            pv_w = [pvx, pvy, pvz]
                            lox, hix = (pvx, p1_w[0]) if pvx <= p1_w[0] else (p1_w[0], pvx)
                            loy, hiy = (pvy, p1_w[1]) if pvy <= p1_w[1] else (p1_w[1], pvy)
                            loz, hiz = (pvz, p1_w[2]) if pvz <= p1_w[2] else (p1_w[2], pvz)
                            for bx0, bx1, by0, by1, bz0, bz1, _, d_box in p1_doors:
                                if hix >= bx0 and lox <= bx1 and hiz >= bz0 and loz <= bz1 and hiy >= by0 and loy <= by1:
                                    if crosses_door(p1_w, pv_w, d_box):
                                        blocked_v = True
                                        break
                        if not blocked_v:
                            if cl["is_curated"]:
                                if pv_i < N_poly and not orig_allowed_poly[pv_i]:
                                    primary_flood_seeds.add(pv_i)
                                allowed_poly[pv_i] = True
                            d_pv = max(0.005, att_factor * math.dist(p1_er, (cx[pv_i], cy[pv_i], cz[pv_i])))
                            cs_u.append(vt); cd_v.append(pv_i); cw_v.append(d_pv)

                    seg_len = sum(math.dist(u_p, v_p) for u_p, v_p in zip(cl["pts_w"], cl["pts_w"][1:]))
                    mult = 0.35 if cl["prioritized"] else (0.75 if cl["is_curated"] else 1.0)
                    diff_pen = float(cl.get("difficultyPenalty") or 0.0)
                    eff_c = float(cl.get("effort") or 0.0)
                    tf_c = float(cl.get("travel_factor") or 1.0)
                    if "ladder" in cl["seg_kinds"]:
                        w_edge = max(0.005, seg_len + float(cl.get("effort", 8.0)) + diff_pen)
                    else:
                        from traversal_preference import DIFFICULTY_COST
                        diff_eff = max(float(DIFFICULTY_COST.get(cl.get("difficulty"), 0.0)), diff_pen)
                        base_eff = max(0.0, eff_c - diff_eff)
                        pen_c = 0.0 if cl["is_curated"] else 2.0
                        w_edge = max(0.005, seg_len * mult * tf_c + mult * base_eff + diff_eff + pen_c)
                    cs_u.append(vf); cd_v.append(vt); cw_v.append(w_edge)
                    custom_edge_map[(vf, vt)] = k

                # Stitch consecutive curated link chains across off-mesh ledges/pillars/roofs ONLY when endpoints coincide (<=0.85m H, <=0.35m V)
                if M_cur > 1:
                    end_w_arr = np.asarray([cl["pts_w"][-1] for cl in cur_links], dtype=np.float64)
                    st_w_arr = np.asarray([cl["pts_w"][0] for cl in cur_links], dtype=np.float64)
                    ord_s = np.argsort(st_w_arr[:, 0])
                    sx_s = st_w_arr[ord_s, 0]
                    lo_s = np.searchsorted(sx_s, end_w_arr[:, 0] - 0.86, side="left")
                    hi_s = np.searchsorted(sx_s, end_w_arr[:, 0] + 0.86, side="right")
                    for k1 in range(M_cur):
                        a_s, b_s = int(lo_s[k1]), int(hi_s[k1])
                        if a_s >= b_s:
                            continue
                        vt1 = N_base + 2 * k1 + 1
                        end1_w = end_w_arr[k1]
                        c_idx = ord_s[a_s:b_s]
                        c_pts = st_w_arr[c_idx]
                        dh_a = np.hypot(end1_w[0] - c_pts[:, 0], end1_w[2] - c_pts[:, 2])
                        dv_a = np.abs(end1_w[1] - c_pts[:, 1])
                        hits_k2 = c_idx[(c_idx != k1) & (dh_a <= 0.85) & (dv_a <= 0.35)]
                        for k2_raw in hits_k2:
                            st2_w = st_w_arr[int(k2_raw)]
                            if not any(crosses_door(end1_w, st2_w, d) for d in near_ow_doors):
                                cs_u.append(vt1); cd_v.append(N_base + 2 * int(k2_raw)); cw_v.append(max(0.005, 0.5 * math.dist(end1_w, st2_w)))

            s_node = int(off[sb_i[0]] + sp_i[0]) if sb_i[0] >= 0 else _resolve_on_rev_nodes(a_er, r_lim=3.0, up_lim=4.0, down_lim=2.5)
            if s_node >= 0 and N_rev > 0:
                rv_s = _resolve_on_rev_nodes(a_er, r_lim=1.5, up_lim=1.8, down_lim=1.5)
                if rv_s >= 0:
                    x0_sn, z0_sn, x1_sn, z1_sn = rect[s_node]
                    sx_sn = min(max(float(a_er[0]), float(x0_sn)), float(x1_sn))
                    sz_sn = min(max(float(a_er[2]), float(z0_sn)), float(z1_sn))
                    x0_rv, z0_rv, x1_rv, z1_rv = rect[rv_s]
                    sx_rv = min(max(float(a_er[0]), float(x0_rv)), float(x1_rv))
                    sz_rv = min(max(float(a_er[2]), float(z0_rv)), float(z1_rv))
                    if math.dist((sx_rv, cy[rv_s], sz_rv), a_er) + 0.3 < math.dist((sx_sn, cy[s_node], sz_sn), a_er):
                        s_node = rv_s
            if M_cur > 0:
                best_vf, best_vfd = -1, 999.0
                for k in range(M_cur):
                    vf_k = N_base + 2 * k
                    p0_w_k = cur_links[k]["pts_w"][0]
                    dh_vf = math.hypot(start_w[0] - p0_w_k[0], start_w[2] - p0_w_k[2])
                    dv_vf = abs(start_w[1] - p0_w_k[1])
                    d3_vf = math.dist(start_w, p0_w_k)
                    if dh_vf <= 0.85 and dv_vf <= 0.45 and d3_vf < best_vfd and not any(crosses_door(start_w, p0_w_k, d) for d in near_ow_doors):
                        best_vfd, best_vf = d3_vf, vf_k
                if best_vf >= 0:
                    if s_node < 0:
                        s_node = best_vf
                    else:
                        x0_sn, z0_sn, x1_sn, z1_sn = rect[s_node]
                        sx_cl = min(max(float(a_er[0]), float(x0_sn)), float(x1_sn))
                        sz_cl = min(max(float(a_er[2]), float(z0_sn)), float(z1_sn))
                        sa_sn_w = [sx_cl - 128.0, float(cy[s_node]), sz_cl - 128.0]
                        d3_sn = math.dist(sa_sn_w, start_w)
                        if d3_sn > best_vfd + 0.45 or any(crosses_door(sa_sn_w, start_w, d) for d in near_ow_doors):
                            s_node = best_vf
            if s_node < 0 and M_cur > 0:
                best_sv, best_sd = -1, 999.0
                for vn in range(N_base, N):
                    dh_s = math.hypot(cx[vn] - a_er[0], cz[vn] - a_er[2])
                    dv_s = abs(cy[vn] - a_er[1])
                    d3_s = math.dist((cx[vn], cy[vn], cz[vn]), a_er)
                    vn_w = [cx[vn] - 128.0, cy[vn], cz[vn] - 128.0]
                    if dh_s <= 2.5 and dv_s <= 1.8 and d3_s < best_sd and not any(crosses_door(start_w, vn_w, d) for d in near_ow_doors):
                        best_sd, best_sv = d3_s, vn
                s_node = best_sv
            elif s_node >= 0 and M_cur > 0:
                # Direct walk attachment from s_node to curated takeoff when on the same polygon or nearly coincident
                for k in range(M_cur):
                    vf = N_base + 2 * k
                    if s_node == vf:
                        continue
                    p0_w = cur_links[k]["pts_w"][0]
                    pu_k, _ = cur_pu_pv[k]
                    same_start_poly = (s_node == pu_k and math.hypot(start_w[0] - p0_w[0], start_w[2] - p0_w[2]) <= 18.0)
                    close_start = (math.hypot(start_w[0] - p0_w[0], start_w[2] - p0_w[2]) <= 1.0 and abs(start_w[1] - p0_w[1]) <= 0.38)
                    if same_start_poly or close_start:
                        if not any(crosses_door(start_w, p0_w, d) for d in near_ow_doors):
                            w_sv = 0.35 * math.dist(start_w, p0_w) if cur_links[k]["prioritized"] else 0.8 * math.dist(start_w, p0_w)
                            cs_u.append(s_node); cd_v.append(vf); cw_v.append(max(0.005, w_sv))

            collar_start_snapped = False
            if s_node < 0 and req.get("_snapStartCollar") and N_poly > 0:
                dx_sc = np.maximum(0.0, np.maximum(rect[:N_poly, 0] - float(a_er[0]), float(a_er[0]) - rect[:N_poly, 2]))
                dz_sc = np.maximum(0.0, np.maximum(rect[:N_poly, 1] - float(a_er[2]), float(a_er[2]) - rect[:N_poly, 3]))
                dh_sc = np.hypot(dx_sc, dz_sc)
                dv_sc = np.abs(cy[:N_poly] - float(a_er[1]))
                cand_sc = np.flatnonzero((dh_sc <= 14.0) & (dv_sc <= 5.2) & gate_ok[:N_poly] & allowed_poly[:N_poly])
                if len(cand_sc):
                    sc_sc = dh_sc[cand_sc] + 3.0 * dv_sc[cand_sc] + np.where(orig_allowed_poly[cand_sc], 0.0, 8.0)
                    s_node = int(cand_sc[int(np.argmin(sc_sc))])
                    collar_start_snapped = True
            elif s_node < 0 and N_poly > 0:
                dx_sc = np.maximum(0.0, np.maximum(rect[:N_poly, 0] - float(a_er[0]), float(a_er[0]) - rect[:N_poly, 2]))
                dz_sc = np.maximum(0.0, np.maximum(rect[:N_poly, 1] - float(a_er[2]), float(a_er[2]) - rect[:N_poly, 3]))
                dh_sc = np.hypot(dx_sc, dz_sc)
                dv_sc = np.abs(cy[:N_poly] - float(a_er[1]))
                _sp_col_sc = _match_torrent_spring_drop_zone(tile_world, float(a_er[0]), float(a_er[1]), float(a_er[2]))
                _dv_lim_sc = min(20.0, max(1.45, float(_sp_col_sc["height"]) + 4.0)) if _sp_col_sc is not None else 1.45
                cand_sc = np.flatnonzero((dh_sc <= 6.8) & (dv_sc <= _dv_lim_sc) & gate_ok[:N_poly] & allowed_poly[:N_poly])
                if len(cand_sc):
                    if _sp_col_sc is not None and abs(float(a_er[1]) - float(_sp_col_sc["sy"])) > 3.0:
                        sc_sc = dh_sc[cand_sc] + 0.25 * np.abs(cy[cand_sc] - float(_sp_col_sc["sy"])) + np.where(orig_allowed_poly[cand_sc], 0.0, 4.0)
                    else:
                        sc_sc = dh_sc[cand_sc] + (0.6 if _sp_col_sc is not None else 3.0) * dv_sc[cand_sc] + np.where(orig_allowed_poly[cand_sc], 0.0, 4.0)
                    for sn_c in cand_sc[np.argsort(sc_sc)[:12]]:
                        sn_ci = int(sn_c)
                        sa_cw = [min(max(float(a_er[0]), float(rect[sn_ci, 0])), float(rect[sn_ci, 2])) - 128.0, float(cy[sn_ci]), min(max(float(a_er[2]), float(rect[sn_ci, 1])), float(rect[sn_ci, 3])) - 128.0]
                        if not any(crosses_door(start_w, sa_cw, d) for d in near_ow_doors):
                            s_node = sn_ci
                            collar_start_snapped = True
                            if _sp_col_sc is not None:
                                buried_start_snap = True
                            break

            if s_node < 0:
                _LAST_FAIL_STATE = "endpoint_off_navmesh"
                return None, len(sub_bids)

            live_snapped_w: list[float] | None = None
            goals_set = {int(off[b] + q) for b, q in zip(gb_i, gp_i) if b >= 0}
            if gb_dir[0] >= 0:
                goals_set.add(int(off[gb_dir[0]] + gp_dir[0]))
            if N_poly > 0:
                bx_e, by_e, bz_e = float(b_er[0]), float(b_er[1]), float(b_er[2])
                gn_found = 0
                for i_gn, (blk_gn, _) in enumerate(loaded):
                    bxi_gn = _get_blk_rx0_idx(blk_gn)
                    if not bxi_gn:
                        continue
                    if not (blk_gn.ox - 2.0 <= bx_e <= blk_gn.ox + blk_gn.bw * blk_gn.cs + 2.0 and blk_gn.oz - 2.0 <= bz_e <= blk_gn.oz + blk_gn.bh * blk_gn.cs + 2.0):
                        continue
                    ord_x, sx0, srx1, srz0, srz1, scy, _, max_w = bxi_gn
                    lo_g = int(np.searchsorted(sx0, bx_e - 1.9 - max_w, side="left"))
                    hi_g = int(np.searchsorted(sx0, bx_e + 1.9, side="right"))
                    if lo_g >= hi_g:
                        continue
                    sub_gn = np.flatnonzero(
                        (srx1[lo_g:hi_g] >= bx_e - 1.9)
                        & (srz0[lo_g:hi_g] <= bz_e + 1.9) & (srz1[lo_g:hi_g] >= bz_e - 1.9)
                        & (np.abs(scy[lo_g:hi_g] - by_e) <= 1.7)
                    )
                    if not len(sub_gn):
                        continue
                    o_gn = int(off[i_gn])
                    cand_loc = np.sort(ord_x[lo_g + sub_gn])
                    cand_glb = cand_loc + o_gn
                    cand_glb = cand_glb[gate_ok[cand_glb]]
                    if not len(cand_glb):
                        continue
                    dx_gn = np.maximum(0.0, np.maximum(rect[cand_glb, 0] - bx_e, bx_e - rect[cand_glb, 2]))
                    dz_gn = np.maximum(0.0, np.maximum(rect[cand_glb, 1] - bz_e, bz_e - rect[cand_glb, 3]))
                    dh_gn = np.hypot(dx_gn, dz_gn)
                    dv_gn = np.abs(cy[cand_glb] - by_e)
                    hits_gn = cand_glb[(dh_gn <= 1.85) & (dv_gn <= 1.65) & (np.hypot(dh_gn, dv_gn) <= 1.98)]
                    for gn_x in hits_gn[:32 - gn_found]:
                        goals_set.add(int(gn_x))
                        gn_found += 1
                    if gn_found >= 32:
                        break
            if N_rev > 0:
                rv_g = _resolve_on_rev_nodes(b_er, r_lim=1.95, up_lim=2.0, down_lim=2.0)
                if rv_g >= 0:
                    goals_set.add(rv_g)
            if req.get("_snapEntranceCollar") and N_poly > 0:
                dx_ec = np.maximum(0.0, np.maximum(rect[:N_poly, 0] - float(b_er[0]), float(b_er[0]) - rect[:N_poly, 2]))
                dz_ec = np.maximum(0.0, np.maximum(rect[:N_poly, 1] - float(b_er[2]), float(b_er[2]) - rect[:N_poly, 3]))
                dh_ec = np.hypot(dx_ec, dz_ec)
                dv_ec = np.abs(cy[:N_poly] - float(b_er[1]))
                cand_ec = np.flatnonzero((dh_ec <= 14.0) & (dv_ec <= 5.2) & gate_ok[:N_poly])
                if len(cand_ec):
                    sc_ec = dh_ec[cand_ec] + 3.0 * dv_ec[cand_ec] + np.where(orig_allowed_poly[cand_ec], 0.0, 8.0)
                    for gn_ec in cand_ec[np.argsort(sc_ec)[:48]]:
                        goals_set.add(int(gn_ec))
            # Filter goal polygons whose clamped point crosses a closed door to target_w
            ow_goal_door_blocked = False
            own_dfl = str(req.get("_ownDoorFlag") or "")
            goal_chk_doors = [d for d in near_ow_doors if not (own_dfl and str(d.get("openFlag") or "") == own_dfl)] if near_ow_doors else ()
            if goals_set and goal_chk_doors:
                clear_goals = set()
                for gn_c in goals_set:
                    xg0, zg0, xg1, zg1 = rect[gn_c]
                    clx_g = min(max(float(b_er[0]), float(xg0)), float(xg1)) - 128.0
                    clz_g = min(max(float(b_er[2]), float(zg0)), float(zg1)) - 128.0
                    gp_w = [clx_g, float(cy[gn_c]), clz_g]
                    if not any(crosses_door(gp_w, target_w, d) for d in goal_chk_doors):
                        clear_goals.add(gn_c)
                if not clear_goals:
                    ow_goal_door_blocked = True
                goals_set = clear_goals
            # R214r2 (Ticket 20261206-185458-c261df4a): Filter goal polygons separated from target by a solid wall
            # (e.g. exterior/cavity polys <=1.85m across a thin stone ruin wall) whenever wall-free goal polys exist.
            _wall_occluded_goals: set[int] = set()
            if len(goals_set) > 1 and not req.get("_snapEntranceCollar"):
                _blk_txz_g = {(int(round(b.ox / 256.0)), int(round(b.oz / 256.0))): b for b, _ in loaded}
                _wall_clear_goals = set()
                _tx_tgt, _ty_tgt, _tz_tgt = float(b_er[0]), float(b_er[1]), float(b_er[2])
                for gn_w in goals_set:
                    if gn_w >= N_poly:
                        _wall_clear_goals.add(gn_w)
                        continue
                    xg0, zg0, xg1, zg1 = rect[gn_w]
                    clx_e = min(max(_tx_tgt, float(xg0)), float(xg1))
                    clz_e = min(max(_tz_tgt, float(zg0)), float(zg1))
                    cly_e = float(cy[gn_w])
                    sh_gw = math.hypot(_tx_tgt - clx_e, _tz_tgt - clz_e)
                    if sh_gw < 0.30:
                        _wall_clear_goals.add(gn_w)
                        continue
                    ns_gw = max(2, int(math.ceil(sh_gw / 0.25)))
                    ts_gw = np.linspace(0.0, 1.0, ns_gw + 1)[1:-1]
                    xs_gw = clx_e + (_tx_tgt - clx_e) * ts_gw
                    ys_gw = cly_e + (_ty_tgt - cly_e) * ts_gw
                    zs_gw = clz_e + (_tz_tgt - clz_e) * ts_gw
                    blocked_gw = False
                    for ti_gw in range(len(ts_gw)):
                        blk_gw = _blk_txz_g.get((int(xs_gw[ti_gw] // 256.0), int(zs_gw[ti_gw] // 256.0)))
                        if blk_gw is not None and bool(_ow_points_hit_solid_wall(
                            blk_gw,
                            np.array([xs_gw[ti_gw]], dtype=np.float64),
                            np.array([ys_gw[ti_gw]], dtype=np.float64),
                            np.array([zs_gw[ti_gw]], dtype=np.float64),
                            floor_tol=0.95, wall_lo=1.2, wall_hi=60.0,
                        )[0]):
                            blocked_gw = True
                            break
                    if not blocked_gw:
                        _wall_clear_goals.add(gn_w)
                if _wall_clear_goals:
                    _wall_occluded_goals = goals_set - _wall_clear_goals
            goals = sorted(goals_set)
            if M_cur > 0:
                for k in range(M_cur):
                    vt = N_base + 2 * k + 1
                    p1_w = cur_links[k]["pts_w"][-1]
                    if math.hypot(target_w[0] - p1_w[0], target_w[2] - p1_w[2]) <= 1.95 and abs(target_w[1] - p1_w[1]) <= 1.6:
                        if not any(crosses_door(p1_w, target_w, d) for d in near_ow_doors):
                            goals.append(vt)
                            ow_goal_door_blocked = False
                goals = sorted(set(goals))
                if cs_u:
                    patch_s.append(np.asarray(cs_u, dtype=np.int64))
                    patch_d.append(np.asarray(cd_v, dtype=np.int64))
                    patch_w.append(np.asarray(cw_v, dtype=np.float64))

            if not goals and req.get("liveTarget"):
                lb_i, lp_i = _resolve_on_blocks(loaded, [[b_er[0], b_er[1] - 1.5, b_er[2]]], r=3.0, up=2.0, down=3.5, min_cells=1)
                if lb_i[0] >= 0:
                    gn_lv = int(off[lb_i[0]] + lp_i[0])
                    xl0, zl0, xl1, zl1 = rect[gn_lv]
                    lx_e = min(max(float(b_er[0]), float(xl0)), float(xl1))
                    lz_e = min(max(float(b_er[2]), float(zl0)), float(zl1))
                    ly_e = float(cy[gn_lv])
                    b_er[:] = [lx_e, ly_e, lz_e]
                    target_w[:] = [lx_e - 128.0, ly_e, lz_e - 128.0]
                    live_snapped_w = list(target_w)
                    goals = [gn_lv]

            if not goals:
                _LAST_FAIL_STATE = "target_across_closed_door" if ow_goal_door_blocked else "endpoint_off_navmesh"
                return None, len(sub_bids)

            if ow_bnd_er is not None:
                blo_e, bhi_e = ow_bnd_er
                oob_ow = (
                    (rect[:, 2] < blo_e[0] - 0.25) | (rect[:, 0] > bhi_e[0] + 0.25)
                    | (rect[:, 3] < blo_e[2] - 0.25) | (rect[:, 1] > bhi_e[2] + 0.25)
                    | (cy < blo_e[1] - 2.0) | (cy > bhi_e[1] + 2.0)
                )
                oob_ow[s_node] = False
                for gn_o in goals:
                    oob_ow[gn_o] = False
                gate_ok &= ~oob_ow
            dyn_blk_ow = req.get("blocked") or ()
            if dyn_blk_ow:
                bp_er_l = [[float(bp[0]) + 128.0, float(bp[1]), float(bp[2]) + 128.0] for bp in dyn_blk_ow if isinstance(bp, (list, tuple)) and len(bp) == 3]
                if bp_er_l:
                    bb_i, bp_q = _resolve_on_blocks(loaded, bp_er_l, r=1.4, up=1.8, down=1.8, min_cells=1)
                    goals_s_set = set(goals) | {s_node}
                    for b_bi, b_qi in zip(bb_i, bp_q):
                        if b_bi >= 0:
                            bn_id = int(off[b_bi] + b_qi)
                            if bn_id not in goals_s_set:
                                gate_ok[bn_id] = False

            for _gn_w, _gn_x, _gn_y, _gn_z, _gn_r, _gn_ylo, _gn_yhi in _STATIONARY_GIANT_NPC_EXCLUSIONS:
                if world != _gn_w:
                    continue
                if math.hypot(float(start_w[0]) - _gn_x, float(start_w[2]) - _gn_z) <= _gn_r - 1.0:
                    continue
                if math.hypot(float(target_w[0]) - _gn_x, float(target_w[2]) - _gn_z) <= _gn_r + 0.5:
                    continue
                _gn_ex, _gn_ez = _gn_x + 128.0, _gn_z + 128.0
                _clx = np.clip(_gn_ex, rect[:, 0], rect[:, 2])
                _clz = np.clip(_gn_ez, rect[:, 1], rect[:, 3])
                _hit_gn = ((_clx - _gn_ex) ** 2 + (_clz - _gn_ez) ** 2 < (_gn_r * _gn_r)) & (cy >= _gn_y + _gn_ylo) & (cy <= _gn_y + _gn_yhi)
                if np.any(_hit_gn):
                    if 0 <= s_node < len(_hit_gn):
                        _hit_gn[s_node] = False
                    for _gn_g in goals:
                        if 0 <= _gn_g < len(_hit_gn):
                            _hit_gn[_gn_g] = False
                    gate_ok &= ~_hit_gn
            if 0 <= s_node < N_poly and not orig_allowed_poly[s_node]:
                primary_flood_seeds.add(s_node)
            allowed_poly[s_node] = True
            for g_node in goals:
                if 0 <= g_node < N_poly and not orig_allowed_poly[g_node]:
                    primary_flood_seeds.add(g_node)
                allowed_poly[g_node] = True

            L = st["L"]
            shards = st.get("shards")
            types = st["types"]
            statuses = st["statuses"]
            conds = st["conds"]
            gbi_to_local = np.full(len(st["ids"]), -1, dtype=np.int64)
            for li, gbi in enumerate(sub_global_bis):
                gbi_to_local[gbi] = li

            def _cond_ok(c):
                if not c:
                    return True
                if c == "riding":
                    return "riding" in open_flags
                fls = [int(x) for x in c.split(":")[-1].split(",") if x.strip().isdigit()]
                return all(f in open_flags for f in fls)

            cok = np.array([_cond_ok(c) for c in conds], dtype=bool)
            mounted_both_codes = [i for i, t in enumerate(types) if t == "torrent_jump"]
            mounted_from_codes = [i for i, t in enumerate(types) if t in ("torrent_drop", "torrent_spring_drop") or br.RS_KIND.get(t) in ("mount_jump", "spring")]
            no_ride_upward_codes = [i for i, t in enumerate(types) if t in ("jump_up", "jump_gap", "native_jump", "field_jump", "y_jump", "y_step_jump")]
            upward_ceil_codes = [i for i, t in enumerate(types) if t in ("torrent_jump", "jump_up", "jump_gap", "native_jump")]
            policy = req.get("policy") or {}
            max_drop = policy.get("maxAutomaticDrop")
            has_max_drop = isinstance(max_drop, (int, float)) and math.isfinite(max_drop)
            non_walk_non_spring_codes = [
                i for i, t in enumerate(types)
                if t not in br.WALK_LIKE and t not in ("spiritspring", "y_spring", "torrent_spring_drop")
            ] if has_max_drop else []
            allowed_tr_ow = set(policy["allowedTransitions"]) if isinstance(policy.get("allowedTransitions"), list) else None
            if allowed_tr_ow is not None:
                disallowed_ty_mask = np.array([
                    (t not in br.WALK_LIKE) and (
                        (("lift_a" not in allowed_tr_ow and "lift_b" not in allowed_tr_ow) if br.RS_KIND.get(t) == "lift" else (br.RS_KIND.get(t) not in allowed_tr_ow))
                    )
                    for t in types
                ], dtype=bool)
            else:
                disallowed_ty_mask = None
            bad_ow_statuses = [i for i, s_n in enumerate(statuses) if s_n in ("y_release", "y_video_observed")] if _is_dev_strict() else []
            bad_ow_types = [i for i, t_n in enumerate(types) if t_n.startswith(("y_", "field_"))] if _is_dev_strict() else []
            cand_ow_code = statuses.index("candidate") if "candidate" in statuses else -1
            exempt_ow_drop_types = [i for i, t_n in enumerate(types) if t_n in ("spiritspring", "y_spring", "torrent_spring_drop", "ladder", "lift", "waygate", "collapse_floor")]
            ordinary_drop_type = np.asarray([t in ("drop", "torrent_drop", "native_drop") for t in types], dtype=bool)
            hard_drop_cap_type = np.asarray(
                [t not in ("spiritspring", "y_spring", "torrent_spring_drop", "ladder", "lift", "waygate", "collapse_floor") for t in types],
                dtype=bool,
            )
            n_ty_lut = max(1, len(types))
            n_st_lut = max(1, len(statuses))
            bad_st_mask = np.zeros(n_st_lut, dtype=bool)
            if bad_ow_statuses:
                bad_st_mask[bad_ow_statuses] = True
            bad_ty_mask = np.zeros(n_ty_lut, dtype=bool)
            if bad_ow_types:
                bad_ty_mask[bad_ow_types] = True
            ex_ty_mask = np.zeros(n_ty_lut, dtype=bool)
            if exempt_ow_drop_types:
                ex_ty_mask[exempt_ow_drop_types] = True
            mb_ty_mask = np.zeros(n_ty_lut, dtype=bool)
            if mounted_both_codes:
                mb_ty_mask[mounted_both_codes] = True
            mf_ty_mask = np.zeros(n_ty_lut, dtype=bool)
            if mounted_from_codes:
                mf_ty_mask[mounted_from_codes] = True
            nru_ty_mask = np.zeros(n_ty_lut, dtype=bool)
            if no_ride_upward_codes:
                nru_ty_mask[no_ride_upward_codes] = True
            dr_ty_mask = np.zeros(n_ty_lut, dtype=bool)
            if non_walk_non_spring_codes:
                dr_ty_mask[non_walk_non_spring_codes] = True
            uc_ty_mask = np.zeros(n_ty_lut, dtype=bool)
            if upward_ceil_codes:
                uc_ty_mask[upward_ceil_codes] = True

            all_b3 = bool(loaded) and all(_is_block3(blk) for blk, _ in loaded)
            if shards is not None:
                off32 = off.astype(np.int32)
                p_orig, p_fn, p_tn, p_ty, p_st, p_ax, p_ay, p_az, p_bx, p_by, p_bz = [], [], [], [], [], [], [], [], [], [], []
                for li, bid in enumerate(sub_bids):
                    sh = shards.get(bid)
                    if sh is None:
                        continue
                    l_tb_s = gbi_to_local[sh["tb"]]
                    m_s = l_tb_s >= 0
                    if not np.any(m_s):
                        continue
                    fp_raw_s = sh["fp"][m_s].astype(np.int32)
                    tp_raw_s = sh["tp"][m_s].astype(np.int32)
                    tb_loc_s = l_tb_s[m_s]
                    blk_src_s = loaded[li][0]
                    if blk_src_s.B.get("_sub_map") is not None:
                        fp_raw_s = _map_ow_poly_ids(blk_src_s, fp_raw_s, sh["ax"][m_s], sh["az"][m_s])
                    if any(loaded[int(ti_u)][0].B.get("_sub_map") is not None for ti_u in np.unique(tb_loc_s)):
                        bx_ms = sh["bx"][m_s]
                        bz_ms = sh["bz"][m_s]
                        tp_mapped_s = tp_raw_s.copy()
                        for ti_u in np.unique(tb_loc_s):
                            blk_dst_s = loaded[int(ti_u)][0]
                            if blk_dst_s.B.get("_sub_map") is not None:
                                dm_u = tb_loc_s == ti_u
                                tp_mapped_s[dm_u] = _map_ow_poly_ids(blk_dst_s, tp_raw_s[dm_u], bx_ms[dm_u], bz_ms[dm_u])
                        tp_raw_s = tp_mapped_s
                    fn_s = off32[li] + fp_raw_s
                    tn_s = off32[tb_loc_s] + tp_raw_s
                    ty_s = sh["type"][m_s]
                    st_s = sh["status"][m_s]
                    cond_s = sh["cond"][m_s]
                    keep_s = cok[cond_s] & gate_ok[fn_s] & gate_ok[tn_s]
                    if bad_ow_statuses:
                        keep_s &= ~bad_st_mask[st_s]
                    if bad_ow_types:
                        keep_s &= ~bad_ty_mask[ty_s]
                    if cand_ow_code >= 0:
                        is_cand_s = st_s == cand_ow_code
                        is_ex_s = ex_ty_mask[ty_s] if exempt_ow_drop_types else False
                        if _is_dev_strict() or all_b3:
                            keep_s &= (~is_cand_s) | is_ex_s | (sh["dz"][m_s] >= -19.50)
                        else:
                            on_b3_s = block3_mask[fn_s] | block3_mask[tn_s]
                            keep_s &= (~is_cand_s) | (on_b3_s & (is_ex_s | (sh["dz"][m_s] >= -19.50)))
                        ordinary = is_cand_s & ordinary_drop_type[ty_s]
                        keep_s &= ~ordinary | _ordinary_drop_allowed(sh["dz"][m_s], clr[tn_s])
                    _filter_torrent_jumps(keep_s, mb_ty_mask[ty_s], sh, np.flatnonzero(m_s), tn_s, clr, st["torrent_jump_limits"], is_candidate=(st_s == cand_ow_code) if cand_ow_code >= 0 else None)
                    if upward_ceil_codes:
                        uc_rows_s = np.flatnonzero(keep_s & uc_ty_mask[ty_s] & (sh["dz"][m_s] > 0.35))
                        if len(uc_rows_s):
                            uc_idx_s = np.flatnonzero(m_s)[uc_rows_s]
                            uc_hr_s = np.where(mb_ty_mask[ty_s[uc_rows_s]], 0.55, 0.35)
                            keep_s[uc_rows_s] &= _ow_upward_jump_ceiling_ok(
                                blk_src_s,
                                sh["ax"][uc_idx_s], sh["ay"][uc_idx_s], sh["az"][uc_idx_s],
                                sh["bx"][uc_idx_s], sh["by"][uc_idx_s], sh["bz"][uc_idx_s],
                                uc_hr_s,
                            )
                    if disallowed_ty_mask is not None:
                        keep_s &= ~disallowed_ty_mask[ty_s]
                    if mounted_both_codes:
                        mb_s = mb_ty_mask[ty_s]
                        keep_s &= ~(mb_s & (no_ride[fn_s] | no_ride[tn_s]))
                        if no_torrent:
                            keep_s &= ~mb_s
                        else:
                            mb_rows = np.flatnonzero(keep_s & mb_s)
                            if len(mb_rows):
                                mb_idx = np.flatnonzero(m_s)[mb_rows]
                                bad_ep = _torrent_zone_forbid_mask(sh["ax"][mb_idx], sh["ay"][mb_idx], sh["az"][mb_idx]) | _torrent_zone_forbid_mask(sh["bx"][mb_idx], sh["by"][mb_idx], sh["bz"][mb_idx])
                                if np.any(bad_ep):
                                    keep_s[mb_rows[bad_ep]] = False
                    if mounted_from_codes:
                        mf_s = mf_ty_mask[ty_s]
                        keep_s &= ~(mf_s & no_ride[fn_s])
                        if no_torrent:
                            keep_s &= ~mf_s
                        else:
                            mf_rows = np.flatnonzero(keep_s & mf_s)
                            if len(mf_rows):
                                mf_idx = np.flatnonzero(m_s)[mf_rows]
                                bad_ep_f = _torrent_zone_forbid_mask(sh["ax"][mf_idx], sh["ay"][mf_idx], sh["az"][mf_idx])
                                if np.any(bad_ep_f):
                                    keep_s[mf_rows[bad_ep_f]] = False
                    if no_ride_upward_codes:
                        nru_s = nru_ty_mask[ty_s]
                        keep_s &= ~(nru_s & (sh["dz"][m_s] > 1.65) & (no_ride[fn_s] | no_ride[tn_s]))
                        nru_rows = np.flatnonzero(keep_s & nru_s & (sh["dz"][m_s] > 1.65))
                        if len(nru_rows):
                            nru_idx = np.flatnonzero(m_s)[nru_rows]
                            bad_nru = _torrent_zone_forbid_mask(sh["ax"][nru_idx], sh["ay"][nru_idx], sh["az"][nru_idx]) | _torrent_zone_forbid_mask(sh["bx"][nru_idx], sh["by"][nru_idx], sh["bz"][nru_idx])
                            if np.any(bad_nru):
                                keep_s[nru_rows[bad_nru]] = False
                    if has_max_drop and non_walk_non_spring_codes:
                        dr_s = dr_ty_mask[ty_s]
                        keep_s &= ~(dr_s & (sh["dz"][m_s] < -float(max_drop)))
                    # R208 P0-1 / R215 QA-0222 P0-1: Hard lethal-fall cap (>15.05m) on ALL non-exempt baked overworld drops/jumps (incl. drop_move, step_jump, jump) even when policy=None.
                    keep_s &= ~(hard_drop_cap_type[ty_s] & (sh["dz"][m_s] < -15.05))
                    if not np.any(keep_s):
                        continue
                    idx_m = np.flatnonzero(m_s)[keep_s]
                    p_orig.append(sh["orig_idx"][idx_m])
                    p_fn.append(fn_s[keep_s])
                    p_tn.append(tn_s[keep_s])
                    p_ty.append(ty_s[keep_s])
                    p_st.append(st_s[keep_s])
                    p_ax.append(sh["ax"][idx_m])
                    p_ay.append(sh["ay"][idx_m])
                    p_az.append(sh["az"][idx_m])
                    p_bx.append(sh["bx"][idx_m])
                    p_by.append(sh["by"][idx_m])
                    p_bz.append(sh["bz"][idx_m])
                if p_fn:
                    orig_idx_k = np.concatenate(p_orig)
                    fn_k = np.concatenate(p_fn)
                    tn_k = np.concatenate(p_tn)
                    ty_k = np.concatenate(p_ty)
                    st_k = np.concatenate(p_st)
                    ax_k = np.concatenate(p_ax)
                    ay_k = np.concatenate(p_ay)
                    az_k = np.concatenate(p_az)
                    bx_k = np.concatenate(p_bx)
                    by_k = np.concatenate(p_by)
                    bz_k = np.concatenate(p_bz)
                else:
                    orig_idx_k = np.empty(0, dtype=np.int32)
                    fn_k = np.empty(0, dtype=np.int64)
                    tn_k = np.empty(0, dtype=np.int64)
                    ty_k = np.empty(0, dtype=np.int8)
                    st_k = np.empty(0, dtype=np.int8)
                    ax_k = ay_k = az_k = bx_k = by_k = bz_k = np.empty(0, dtype=np.float32)
            else:
                l_fb = gbi_to_local[L["fb"]]
                l_tb = gbi_to_local[L["tb"]]
                in_sub = (l_fb >= 0) & (l_tb >= 0)
                sub_idx = np.flatnonzero(in_sub)

                fb_loc_l = l_fb[sub_idx]
                tb_loc_l = l_tb[sub_idx]
                fp_raw_l = L["fp"][sub_idx].astype(np.int32)
                tp_raw_l = L["tp"][sub_idx].astype(np.int32)
                if any(b_l.B.get("_sub_map") is not None for b_l, _ in loaded):
                    ax_sub_l = L["ax"][sub_idx]
                    az_sub_l = L["az"][sub_idx]
                    bx_sub_l = L["bx"][sub_idx]
                    bz_sub_l = L["bz"][sub_idx]
                    fp_mapped_l = fp_raw_l.copy()
                    tp_mapped_l = tp_raw_l.copy()
                    for ti_u in range(len(loaded)):
                        blk_u = loaded[ti_u][0]
                        if blk_u.B.get("_sub_map") is None:
                            continue
                        dm_f = fb_loc_l == ti_u
                        if np.any(dm_f):
                            fp_mapped_l[dm_f] = _map_ow_poly_ids(blk_u, fp_raw_l[dm_f], ax_sub_l[dm_f], az_sub_l[dm_f])
                        dm_t = tb_loc_l == ti_u
                        if np.any(dm_t):
                            tp_mapped_l[dm_t] = _map_ow_poly_ids(blk_u, tp_raw_l[dm_t], bx_sub_l[dm_t], bz_sub_l[dm_t])
                    fp_raw_l = fp_mapped_l
                    tp_raw_l = tp_mapped_l
                fn = off[fb_loc_l] + fp_raw_l
                tn = off[tb_loc_l] + tp_raw_l
                ty = L["type"][sub_idx]
                st_arr = L["status"][sub_idx]
                cond_arr = L["cond"][sub_idx]

                keep = np.ones(len(st_arr), dtype=bool)
                if bad_ow_statuses:
                    keep &= ~np.isin(st_arr, bad_ow_statuses)
                if bad_ow_types:
                    keep &= ~np.isin(ty, bad_ow_types)
                if cand_ow_code >= 0:
                    is_cand_l = st_arr == cand_ow_code
                    is_ex_l = np.isin(ty, exempt_ow_drop_types) if exempt_ow_drop_types else np.zeros(len(st_arr), dtype=bool)
                    if _is_dev_strict():
                        keep &= (~is_cand_l) | is_ex_l | (L["dz"][sub_idx] >= -19.50)
                    else:
                        on_b3_l = block3_mask[fn] | block3_mask[tn]
                        keep &= (~is_cand_l) | (on_b3_l & (is_ex_l | (L["dz"][sub_idx] >= -19.50)))
                    ordinary = is_cand_l & ordinary_drop_type[ty]
                    keep &= ~ordinary | _ordinary_drop_allowed(L["dz"][sub_idx], clr[tn])
                _filter_torrent_jumps(keep, mb_ty_mask[ty], L, sub_idx, tn, clr, st["torrent_jump_limits"], is_candidate=(st_arr == cand_ow_code) if cand_ow_code >= 0 else None)
                if upward_ceil_codes:
                    uc_rows_l = np.flatnonzero(keep & uc_ty_mask[ty] & (L["dz"][sub_idx] > 0.35))
                    if len(uc_rows_l):
                        for ti_uc in np.unique(fb_loc_l[uc_rows_l]):
                            sub_u = uc_rows_l[fb_loc_l[uc_rows_l] == ti_uc]
                            idx_u = sub_idx[sub_u]
                            hr_u = np.where(mb_ty_mask[ty[sub_u]], 0.55, 0.35)
                            keep[sub_u] &= _ow_upward_jump_ceiling_ok(
                                loaded[int(ti_uc)][0],
                                L["ax"][idx_u], L["ay"][idx_u], L["az"][idx_u],
                                L["bx"][idx_u], L["by"][idx_u], L["bz"][idx_u],
                                hr_u,
                            )
                if disallowed_ty_mask is not None:
                    keep &= ~disallowed_ty_mask[ty]
                keep &= cok[cond_arr]

                mounted_both = np.isin(ty, mounted_both_codes)
                mounted_from = np.isin(ty, mounted_from_codes)
                keep &= ~(mounted_both & (no_ride[fn] | no_ride[tn]))
                keep &= ~(mounted_from & no_ride[fn])
                if no_torrent:
                    keep &= ~(mounted_both | mounted_from)
                else:
                    mb_rows_l = np.flatnonzero(keep & mounted_both)
                    if len(mb_rows_l):
                        mb_idx_l = sub_idx[mb_rows_l]
                        bad_ep_l = _torrent_zone_forbid_mask(L["ax"][mb_idx_l], L["ay"][mb_idx_l], L["az"][mb_idx_l]) | _torrent_zone_forbid_mask(L["bx"][mb_idx_l], L["by"][mb_idx_l], L["bz"][mb_idx_l])
                        if np.any(bad_ep_l):
                            keep[mb_rows_l[bad_ep_l]] = False
                    mf_rows_l = np.flatnonzero(keep & mounted_from)
                    if len(mf_rows_l):
                        mf_idx_l = sub_idx[mf_rows_l]
                        bad_ep_fl = _torrent_zone_forbid_mask(L["ax"][mf_idx_l], L["ay"][mf_idx_l], L["az"][mf_idx_l])
                        if np.any(bad_ep_fl):
                            keep[mf_rows_l[bad_ep_fl]] = False
                if no_ride_upward_codes:
                    nru = np.isin(ty, no_ride_upward_codes)
                    keep &= ~(nru & (L["dz"][sub_idx] > 1.65) & (no_ride[fn] | no_ride[tn]))
                    nru_rows_l = np.flatnonzero(keep & nru & (L["dz"][sub_idx] > 1.65))
                    if len(nru_rows_l):
                        nru_idx_l = sub_idx[nru_rows_l]
                        bad_nru_l = _torrent_zone_forbid_mask(L["ax"][nru_idx_l], L["ay"][nru_idx_l], L["az"][nru_idx_l]) | _torrent_zone_forbid_mask(L["bx"][nru_idx_l], L["by"][nru_idx_l], L["bz"][nru_idx_l])
                        if np.any(bad_nru_l):
                            keep[nru_rows_l[bad_nru_l]] = False

                if has_max_drop and non_walk_non_spring_codes:
                    dropish = np.isin(ty, non_walk_non_spring_codes)
                    keep &= ~(dropish & (L["dz"][sub_idx] < -float(max_drop)))
                # R208 P0-1 / R215 QA-0222 P0-1: Hard lethal-fall cap (>15.05m) on ALL non-exempt baked overworld drops/jumps (incl. drop_move, step_jump, jump) even when policy=None.
                keep &= ~(hard_drop_cap_type[ty] & (L["dz"][sub_idx] < -15.05))

                kept_sub = sub_idx[keep]
                orig_idx_k = kept_sub.astype(np.int32)
                fn_k = fn[keep]
                tn_k = tn[keep]
                ty_k = ty[keep]
                st_k = st_arr[keep]
                ax_k = L["ax"][kept_sub]
                ay_k = L["ay"][kept_sub]
                az_k = L["az"][kept_sub]
                bx_k = L["bx"][kept_sub]
                by_k = L["by"][kept_sub]
                bz_k = L["bz"][kept_sub]

            loaded_by_id = {blk.id: blk for blk, _ in loaded}
            keep_fn_all = None
            if use_curated_fusion and len(fn_k) and near_ow_doors:
                keep_dl = np.ones(len(fn_k), dtype=bool)
                d_rads_max = max(float(d_o.get("halfWidth", 2.0)) + float(d_o.get("height", 4.0)) + float(d_o.get("halfDepth", 0.3)) + 2.5 for d_o in near_ow_doors)
                ux0_d = min(d_o["position"][0] + 128.0 for d_o in near_ow_doors) - (d_rads_max + 40.0)
                ux1_d = max(d_o["position"][0] + 128.0 for d_o in near_ow_doors) + (d_rads_max + 40.0)
                uz0_d = min(d_o["position"][2] + 128.0 for d_o in near_ow_doors) - (d_rads_max + 40.0)
                uz1_d = max(d_o["position"][2] + 128.0 for d_o in near_ow_doors) + (d_rads_max + 40.0)
                pre_du = np.flatnonzero(
                    (ax_k >= ux0_d - 128.0) & (ax_k <= ux1_d + 128.0)
                    & (az_k >= uz0_d - 128.0) & (az_k <= uz1_d + 128.0)
                )
                if len(pre_du):
                    fn_pre = fn_k[pre_du]
                    cx_pre = cx[fn_pre]
                    cz_pre = cz[fn_pre]
                    in_du_box = pre_du[(cx_pre >= ux0_d) & (cx_pre <= ux1_d) & (cz_pre >= uz0_d) & (cz_pre <= uz1_d)]
                else:
                    in_du_box = pre_du
                if len(in_du_box):
                    fn_d, tn_d = fn_k[in_du_box], tn_k[in_du_box]
                    ax_d, ay_d, az_d = ax_k[in_du_box], ay_k[in_du_box], az_k[in_du_box]
                    bx_d, by_d, bz_d = bx_k[in_du_box], by_k[in_du_box], bz_k[in_du_box]
                    lk_x0 = np.minimum(np.minimum(cx[fn_d], cx[tn_d]), np.minimum(ax_d, bx_d))
                    lk_x1 = np.maximum(np.maximum(cx[fn_d], cx[tn_d]), np.maximum(ax_d, bx_d))
                    lk_z0 = np.minimum(np.minimum(cz[fn_d], cz[tn_d]), np.minimum(az_d, bz_d))
                    lk_z1 = np.maximum(np.maximum(cz[fn_d], cz[tn_d]), np.maximum(az_d, bz_d))
                    lk_y0 = np.minimum(np.minimum(cy[fn_d], cy[tn_d]), np.minimum(ay_d, by_d))
                    lk_y1 = np.maximum(np.maximum(cy[fn_d], cy[tn_d]), np.maximum(ay_d, by_d))
                    for d_ow in near_ow_doors:
                        dp_er_x, dp_er_y, dp_er_z = d_ow["position"][0] + 128.0, d_ow["position"][1], d_ow["position"][2] + 128.0
                        rad_d = float(d_ow.get("halfWidth", 2.0)) + float(d_ow.get("height", 4.0)) + float(d_ow.get("halfDepth", 0.3)) + 2.5
                        cand_li_sub = np.flatnonzero(
                            (lk_x0 <= dp_er_x + rad_d) & (lk_x1 >= dp_er_x - rad_d)
                            & (lk_z0 <= dp_er_z + rad_d) & (lk_z1 >= dp_er_z - rad_d)
                            & (lk_y0 <= dp_er_y + rad_d) & (lk_y1 >= dp_er_y - rad_d)
                        )
                        for li_sub in cand_li_sub:
                            li = int(in_du_box[li_sub])
                            if not keep_dl[li]:
                                continue
                            c1_w = [float(cx[fn_k[li]]) - 128.0, float(cy[fn_k[li]]), float(cz[fn_k[li]]) - 128.0]
                            a_w = [float(ax_k[li]) - 128.0, float(ay_k[li]), float(az_k[li]) - 128.0]
                            b_w = [float(bx_k[li]) - 128.0, float(by_k[li]), float(bz_k[li]) - 128.0]
                            c2_w = [float(cx[tn_k[li]]) - 128.0, float(cy[tn_k[li]]), float(cz[tn_k[li]]) - 128.0]
                            if (
                                crosses_door(a_w, b_w, d_ow)
                                or crosses_door(c1_w, a_w, d_ow) or crosses_door(b_w, c2_w, d_ow)
                                or crosses_door(c1_w, c2_w, d_ow)
                            ):
                                keep_dl[li] = False
                if not np.all(keep_dl):
                    keep_fn_all = keep_dl
            if len(fn_k):
                walk_codes = [types.index(t) for t in ("y_walk_gap", "y_video_walk", "field_walk") if t in types]
                if walk_codes:
                    limit = min(15.05, max(0.05, float(max_drop))) if has_max_drop else 15.05
                    lim_key = round(limit, 2)
                    w_mask = ty_k == walk_codes[0]
                    for _wc in walk_codes[1:]:
                        w_mask |= (ty_k == _wc)
                    walking = np.flatnonzero(w_mask)
                    rises = np.abs(by_k[walking] - ay_k[walking]) > limit
                    vias_map_sw = st.get("vias")
                    if vias_map_sw:
                        vp_arr = st.get("_vias_ptp_arr")
                        if vp_arr is None:
                            vk_sw = np.fromiter(vias_map_sw.keys(), dtype=np.int64, count=len(vias_map_sw))
                            vp_arr = np.zeros((int(vk_sw.max()) if len(vk_sw) else 0) + 1, dtype=np.float32)
                            for k_v, pts_v in vias_map_sw.items():
                                if pts_v:
                                    ys_v = [float(p_v[1]) for p_v in pts_v]
                                    vp_arr[int(k_v)] = max(ys_v) - min(ys_v) + 0.01
                            st["_vias_ptp_arr"] = vp_arr
                        oi_sw = orig_idx_k[walking]
                        in_vm_sw = oi_sw < len(vp_arr)
                        if np.any(in_vm_sw):
                            # Only edges whose endpoints+vias can possibly exceed limit vertically
                            iw_sub = np.flatnonzero(in_vm_sw)
                            v_span = vp_arr[oi_sw[iw_sub]]
                            # Conservative upper bound: via internal span + |ay-by| > 0 when via exists and (v_span > limit or |ay-by| + v_span > limit)
                            rises[iw_sub] |= (v_span > 0.0) & ((v_span + np.abs(by_k[walking[iw_sub]] - ay_k[walking[iw_sub]])) > limit)
                    sw_cache = st.setdefault("_supp_walk_cache", {})
                    loaded_sig = frozenset(loaded_by_id.keys())
                    for edge in walking[rises]:
                        if keep_fn_all is not None and not keep_fn_all[edge]:
                            continue
                        original = int(orig_idx_k[edge])
                        ck_sw = (original, lim_key, loaded_sig)
                        cached_bad = sw_cache.get(ck_sw)
                        if cached_bad is None:
                            begin = (ax_k[edge], ay_k[edge], az_k[edge])
                            end = (bx_k[edge], by_k[edge], bz_k[edge])
                            line = [begin, *st["vias"].get(original, ()), end]
                            cached_bad = _unsupported_supplemental_walk(line, loaded_by_id, limit)
                            sw_cache[ck_sw] = cached_bad
                        if cached_bad:
                            if keep_fn_all is None:
                                keep_fn_all = np.ones(len(fn_k), dtype=bool)
                            keep_fn_all[edge] = False
            if use_curated_fusion and len(fn_k) and "native_walk" in types:
                nw_code = types.index("native_walk")
                nw_cand0 = np.flatnonzero((ty_k == nw_code) & keep_fn_all) if keep_fn_all is not None else np.flatnonzero(ty_k == nw_code)
                if len(nw_cand0):
                    vias_map = st["vias"]
                    if vias_map:
                        vias_mask = st.get("_vias_bool_mask")
                        if vias_mask is None:
                            v_keys = np.fromiter(vias_map.keys(), dtype=np.int64, count=len(vias_map))
                            v_max = int(v_keys.max()) if len(v_keys) else 0
                            vias_mask = np.zeros(v_max + 1, dtype=bool)
                            if len(v_keys):
                                vias_mask[v_keys] = True
                            st["_vias_bool_mask"] = vias_mask
                        oi_nw = orig_idx_k[nw_cand0]
                        in_vm = oi_nw < len(vias_mask)
                        has_via_nw = np.zeros(len(nw_cand0), dtype=bool)
                        if np.any(in_vm):
                            has_via_nw[in_vm] = vias_mask[oi_nw[in_vm]]
                    else:
                        has_via_nw = np.zeros(len(nw_cand0), dtype=bool)
                    dh_nw0 = np.hypot(bx_k[nw_cand0] - ax_k[nw_cand0], bz_k[nw_cand0] - az_k[nw_cand0])
                    nw_cand = nw_cand0[(~has_via_nw) & (dh_nw0 >= 2.2) & (dh_nw0 <= 9.0)]
                    # R208 (Ticket 20261205-192005-d7c9714f): also reject short (<2.2m) flat interior native_walk
                    # links whose endpoints or midpoint pierce a solid masonry wall/bridge abutment.
                    # Exclude tile-seam border stitches (within 1.5m of a 256m block edge where adjacent tiles can have cnt==0 border cells).
                    _ax_mod = np.mod(ax_k[nw_cand0], 256.0)
                    _az_mod = np.mod(az_k[nw_cand0], 256.0)
                    _bx_mod = np.mod(bx_k[nw_cand0], 256.0)
                    _bz_mod = np.mod(bz_k[nw_cand0], 256.0)
                    _near_tile_seam = (
                        (_ax_mod < 1.5) | (_ax_mod > 254.5) | (_az_mod < 1.5) | (_az_mod > 254.5)
                        | (_bx_mod < 1.5) | (_bx_mod > 254.5) | (_bz_mod < 1.5) | (_bz_mod > 254.5)
                    )
                    dy_nw0 = np.abs(by_k[nw_cand0] - ay_k[nw_cand0])
                    # R212 (Ticket 20261206-142318-499fe588): preserve genuine sloped cellar/ruin staircases
                    # (|dy| >= 0.30m and slope >= 0.35) whose steps descend under an upper floor slab (ceil ~4m above),
                    # while continuing to reject flat (|dy| < 0.30m or shallow) masonry wall/abutment clips (Ticket d7c9714f).
                    # Keep dh_nw0 >= 0.20 and majority vote (>=2/3 at wall_hi=14m) on runtime nw_short so legacy
                    # ernav-block-2 ruin cellars, cliff overhangs, and dungeon entrances never regress; newly rebaked
                    # ernav-block-3 tiles (e.g. Sol Castle t51_57/t51_58) prune wall-piercing native_walk at patch time.
                    _is_sloped_stair = (dy_nw0 >= 0.30) & (dy_nw0 >= 0.35 * dh_nw0)
                    nw_short = nw_cand0[(~has_via_nw) & (~_near_tile_seam) & (~_is_sloped_stair) & (dh_nw0 >= 0.20) & (dh_nw0 < 2.2) & (dy_nw0 <= 0.9)]
                else:
                    nw_cand = np.empty(0, dtype=np.int64)
                    nw_short = np.empty(0, dtype=np.int64)
                if len(nw_short):
                    nws_orig = orig_idx_k[nw_short]
                    need_s_sz = max(0, int(nws_orig.max())) + 1
                    nws_state = st.get("_nw_short_wall_state")
                    if nws_state is None:
                        nws_state = np.zeros(max(need_s_sz, 524288), dtype=np.int8)
                        st["_nw_short_wall_state"] = nws_state
                    elif len(nws_state) < need_s_sz:
                        nws_new = np.zeros(max(need_s_sz + 65536, len(nws_state) * 2), dtype=np.int8)
                        nws_new[:len(nws_state)] = nws_state
                        nws_state = nws_new
                        st["_nw_short_wall_state"] = nws_state
                    nws_vals = nws_state[nws_orig]
                    nws_valid = nws_vals >= 0
                    unk_s_pos = np.flatnonzero(nws_vals == 0)
                    if len(unk_s_pos):
                        us_cand = nw_short[unk_s_pos]
                        ax_s = ax_k[us_cand].astype(np.float64)
                        ay_s = ay_k[us_cand].astype(np.float64)
                        az_s = az_k[us_cand].astype(np.float64)
                        bx_s_a = bx_k[us_cand].astype(np.float64)
                        by_s_a = by_k[us_cand].astype(np.float64)
                        bz_s_a = bz_k[us_cand].astype(np.float64)
                        mx_s = 0.5 * (ax_s + bx_s_a)
                        my_s = 0.5 * (ay_s + by_s_a)
                        mz_s = 0.5 * (az_s + bz_s_a)
                        tx_sa, tz_sa = np.floor(ax_s / 256.0).astype(np.int32), np.floor(az_s / 256.0).astype(np.int32)
                        tx_sb, tz_sb = np.floor(bx_s_a / 256.0).astype(np.int32), np.floor(bz_s_a / 256.0).astype(np.int32)
                        tx_sm, tz_sm = np.floor(mx_s / 256.0).astype(np.int32), np.floor(mz_s / 256.0).astype(np.int32)
                        cov_a = np.zeros(len(us_cand), dtype=bool)
                        cov_b = np.zeros(len(us_cand), dtype=bool)
                        cov_m = np.zeros(len(us_cand), dtype=bool)
                        bad_a = np.zeros(len(us_cand), dtype=bool)
                        bad_b = np.zeros(len(us_cand), dtype=bool)
                        bad_m = np.zeros(len(us_cand), dtype=bool)
                        for b_id, b_obj in loaded_by_id.items():
                            bxs, bzs = b_id[1:].split("_")
                            bxi, bzi = int(bxs), int(bzs)
                            ma = (tx_sa == bxi) & (tz_sa == bzi)
                            if np.any(ma):
                                cov_a |= ma
                                bad_a[ma] |= _ow_points_hit_solid_wall(b_obj, ax_s[ma], ay_s[ma], az_s[ma])
                            mb = (tx_sb == bxi) & (tz_sb == bzi)
                            if np.any(mb):
                                cov_b |= mb
                                bad_b[mb] |= _ow_points_hit_solid_wall(b_obj, bx_s_a[mb], by_s_a[mb], bz_s_a[mb])
                            mm = (tx_sm == bxi) & (tz_sm == bzi)
                            if np.any(mm):
                                cov_m |= mm
                                bad_m[mm] |= _ow_points_hit_solid_wall(b_obj, mx_s[mm], my_s[mm], mz_s[mm])
                        bad_w = (bad_a.astype(np.int8) + bad_b.astype(np.int8) + bad_m.astype(np.int8)) >= 2
                        all_cov_s = cov_a & cov_b & cov_m
                        if np.any(all_cov_s):
                            nws_state[nws_orig[unk_s_pos[all_cov_s]]] = np.where(bad_w[all_cov_s], -1, 1).astype(np.int8)
                        nws_valid[unk_s_pos] = ~bad_w
                    if not np.all(nws_valid):
                        if keep_fn_all is None:
                            keep_fn_all = np.ones(len(fn_k), dtype=bool)
                        keep_fn_all[nw_short[~nws_valid]] = False
                if len(nw_cand):
                    nw_orig = orig_idx_k[nw_cand]
                    need_sz = max(0, int(nw_orig.max())) + 1
                    nw_state = st.get("_nw_floor_state")
                    if nw_state is None:
                        nw_state = np.zeros(max(need_sz, 524288), dtype=np.int8)
                        st["_nw_floor_state"] = nw_state
                    elif len(nw_state) < need_sz:
                        nw_new = np.zeros(max(need_sz + 65536, len(nw_state) * 2), dtype=np.int8)
                        nw_new[:len(nw_state)] = nw_state
                        nw_state = nw_new
                        st["_nw_floor_state"] = nw_state
                    st_vals = nw_state[nw_orig]
                    nw_valid = st_vals >= 0
                    unk_pos = np.flatnonzero(st_vals == 0)
                    if len(unk_pos):
                        unk_cand = nw_cand[unk_pos]
                        unk_valid = np.ones(len(unk_cand), dtype=bool)
                        a_nw = np.stack([ax_k[unk_cand], ay_k[unk_cand], az_k[unk_cand]], 1).astype(np.float64)
                        b_nw = np.stack([bx_k[unk_cand], by_k[unk_cand], bz_k[unk_cand]], 1).astype(np.float64)
                        end_a_floor = np.zeros(len(unk_cand), dtype=bool)
                        end_b_floor = np.zeros(len(unk_cand), dtype=bool)
                        in_a_tile = np.zeros(len(unk_cand), dtype=bool)
                        in_b_tile = np.zeros(len(unk_cand), dtype=bool)
                        tx_a = np.floor(a_nw[:, 0] / 256.0).astype(np.int32)
                        tz_a = np.floor(a_nw[:, 2] / 256.0).astype(np.int32)
                        tx_b = np.floor(b_nw[:, 0] / 256.0).astype(np.int32)
                        tz_b = np.floor(b_nw[:, 2] / 256.0).astype(np.int32)
                        for b_id, b_obj in loaded_by_id.items():
                            bx_s, bz_s = b_id[1:].split("_")
                            bxi, bzi = int(bx_s), int(bz_s)
                            ma = (tx_a == bxi) & (tz_a == bzi)
                            if np.any(ma):
                                in_a_tile |= ma
                                end_a_floor[ma] = _ow_points_have_floor(b_obj, a_nw[ma, 0], a_nw[ma, 1], a_nw[ma, 2], tol=1.2)
                            mb = (tx_b == bxi) & (tz_b == bzi)
                            if np.any(mb):
                                in_b_tile |= mb
                                end_b_floor[mb] = _ow_points_have_floor(b_obj, b_nw[mb, 0], b_nw[mb, 1], b_nw[mb, 2], tol=1.2)
                        all_loaded_u = in_a_tile & in_b_tile
                        flat_walk = np.abs(a_nw[:, 1] - b_nw[:, 1]) <= 0.9
                        # Raw endpoints can sit in solid cells even when both snap to nearby polygons.
                        unk_valid &= ~(all_loaded_u & flat_walk) | (end_a_floor & end_b_floor)
                        strict_mask = flat_walk & end_a_floor & end_b_floor
                        if np.any(strict_mask):
                            for frac in (0.25, 0.5, 0.75):
                                sx_f = a_nw[:, 0] + (b_nw[:, 0] - a_nw[:, 0]) * frac
                                sy_f = a_nw[:, 1] + (b_nw[:, 1] - a_nw[:, 1]) * frac
                                sz_f = a_nw[:, 2] + (b_nw[:, 2] - a_nw[:, 2]) * frac
                                tx_f = np.floor(sx_f / 256.0).astype(np.int32)
                                tz_f = np.floor(sz_f / 256.0).astype(np.int32)
                                in_f_tile = np.zeros(len(unk_cand), dtype=bool)
                                for b_id, b_obj in loaded_by_id.items():
                                    bx_s, bz_s = b_id[1:].split("_")
                                    bm = strict_mask & unk_valid & (tx_f == int(bx_s)) & (tz_f == int(bz_s))
                                    if np.any(bm):
                                        in_f_tile |= bm
                                        unk_valid[bm] &= _ow_points_have_floor(b_obj, sx_f[bm], sy_f[bm], sz_f[bm], tol=2.6)
                                all_loaded_u &= (~(strict_mask & unk_valid)) | in_f_tile
                        if np.any(all_loaded_u):
                            nw_state[nw_orig[unk_pos[all_loaded_u]]] = np.where(unk_valid[all_loaded_u], 1, -1).astype(np.int8)
                        nw_valid[unk_pos] = unk_valid
                    if not np.all(nw_valid):
                        if keep_fn_all is None:
                            keep_fn_all = np.ones(len(fn_k), dtype=bool)
                        keep_fn_all[nw_cand[~nw_valid]] = False
                # R192 P0-2 (Ticket 20261203-235311-0143e89f): Reject headless baked y_walk_gap cliff-tunnel
                # ghosts (0 vias with large dh/|dy|); true multi-point goalIds-scoped walk_gap paths are
                # already injected via collect_overworld_curated_links.
                if "y_walk_gap" in types:
                    ywg_code_k = types.index("y_walk_gap")
                    ywg_cand = np.flatnonzero(ty_k == ywg_code_k)
                    if len(ywg_cand):
                        dh_ywg = np.hypot(bx_k[ywg_cand] - ax_k[ywg_cand], bz_k[ywg_cand] - az_k[ywg_cand])
                        dy_ywg = np.abs(by_k[ywg_cand] - ay_k[ywg_cand])
                        steep_ywg = (dy_ywg > 15.05) | ((dh_ywg > 15.0) & (dy_ywg > 0.45 * dh_ywg))
                        if np.any(steep_ywg):
                            vias_map_y = st.get("vias") or {}
                            bad_ywg = [
                                int(ywg_cand[pos_y])
                                for pos_y in np.flatnonzero(steep_ywg)
                                if not vias_map_y.get(int(orig_idx_k[ywg_cand[pos_y]]))
                            ]
                            if bad_ywg:
                                if keep_fn_all is None:
                                    keep_fn_all = np.ones(len(fn_k), dtype=bool)
                                keep_fn_all[bad_ywg] = False
                # R187 (Ticket 20261203-110616-04ce232e) + R197 P0-2 provenance & cairn-seal guard:
                # torrent_spring_drop edges must (1) land inside a verified MountJumpFall / LockedMountJumpFall
                # cylinder from spiritspring-sources.json (<= Radius + 0.5m, vertical envelope),
                # (2) satisfy EnableEventFlagID in open_flags for LockedMountJumpFall cairn-sealed springs,
                # and (3) have realistic horizontal jump reach (<= 14.5m) AND a solid-free takeoff ray.
                if "torrent_spring_drop" in types:
                    tsd_code_k = types.index("torrent_spring_drop")
                    tsd_cand = np.flatnonzero(ty_k == tsd_code_k)
                    if len(tsd_cand):
                        tsd_orig = orig_idx_k[tsd_cand]
                        need_tsd = int(tsd_orig.max()) + 1
                        tsd_state = st.get("_tsd_takeoff_state")
                        if tsd_state is None or len(tsd_state) < need_tsd:
                            tsd_new = np.zeros(max(need_tsd, 65536), dtype=np.int8)
                            if tsd_state is not None:
                                tsd_new[:len(tsd_state)] = tsd_state
                            st["_tsd_takeoff_state"] = tsd_state = tsd_new
                        tsd_anchor_cache = st.setdefault("_tsd_anchor_cache", {})
                        tsd_st = tsd_state[tsd_orig]
                        tsd_valid = tsd_st >= 0
                        # Enforce spiritspring-sources.json anchor + LockedMountJumpFall cairn-seal flag per request
                        for u_pos in range(len(tsd_cand)):
                            if not tsd_valid[u_pos]:
                                continue
                            oid_u = int(tsd_orig[u_pos])
                            if oid_u in tsd_anchor_cache:
                                zone_u = tsd_anchor_cache[oid_u]
                            else:
                                ci_u = int(tsd_cand[u_pos])
                                zone_u = _match_torrent_spring_drop_zone(
                                    tile_world,
                                    float(bx_k[ci_u]),
                                    float(by_k[ci_u]),
                                    float(bz_k[ci_u]),
                                )
                                tsd_anchor_cache[oid_u] = zone_u
                            if zone_u is None:
                                tsd_valid[u_pos] = False
                                tsd_state[oid_u] = -1
                            elif zone_u["unlockFlag"] and (zone_u["unlockFlag"] not in open_flags and str(zone_u["unlockFlag"]) not in open_flags):
                                tsd_valid[u_pos] = False
                        unk_tsd = np.flatnonzero((tsd_st == 0) & tsd_valid)
                        if len(unk_tsd):
                            b_by_txz = {}
                            for b_id, b_obj in loaded_by_id.items():
                                if getattr(b_obj, "first", None) is not None and getattr(b_obj, "cells", None) is not None and not getattr(b_obj, "_ceil_omitted", False):
                                    bx_s, bz_s = b_id[1:].split("_")
                                    b_by_txz[(int(bx_s), int(bz_s))] = b_obj
                            for u_pos in unk_tsd:
                                ci_k = int(tsd_cand[u_pos])
                                ax_v, ay_v, az_v = float(ax_k[ci_k]), float(ay_k[ci_k]), float(az_k[ci_k])
                                bx_v, bz_v = float(bx_k[ci_k]), float(bz_k[ci_k])
                                # R233 (Ticket 20261211-213300-b4e82f5a, localized to m61_46_47_00 outdoor spring):
                                # Reject floor-piercing torrent_spring_drop edges launching from the upper solid stone
                                # stories of Ancient Ruins of Rauh (ay >= 605.0m, above MountJumpFall top 594.59m)
                                # straight through the floor slab into outdoor spring [11660.42, 560.59, 12065.09].
                                if (
                                    tile_world == "m61"
                                    and ay_v >= 605.0
                                    and abs(float(by_k[ci_k]) - 560.59) <= 10.0
                                    and (bx_v - 11788.42) ** 2 + (bz_v - 12193.09) ** 2 <= 25.0 ** 2
                                ):
                                    tsd_valid[u_pos] = False
                                    tsd_state[int(tsd_orig[u_pos])] = -1
                                    continue
                                dh_v = math.hypot(bx_v - ax_v, bz_v - az_v)
                                if dh_v > 14.5:
                                    tsd_valid[u_pos] = False
                                    tsd_state[int(tsd_orig[u_pos])] = -1
                                    continue
                                if dh_v < 1.2:
                                    tsd_state[int(tsd_orig[u_pos])] = 1
                                    continue
                                ux_v, uz_v = (bx_v - ax_v) / dh_v, (bz_v - az_v) / dh_v
                                max_s_v = min(5.0, dh_v - 0.5)
                                ok_t = True
                                all_cov = True
                                s_v = 0.5
                                while s_v <= max_s_v + 1e-6:
                                    wx_v, wz_v = ax_v + ux_v * s_v, az_v + uz_v * s_v
                                    b_obj = b_by_txz.get((int(math.floor(wx_v / 256.0)), int(math.floor(wz_v / 256.0))))
                                    if b_obj is None:
                                        all_cov = False
                                    else:
                                        cx_i = int(math.floor((wx_v - b_obj.ox) / b_obj.cs))
                                        cz_i = int(math.floor((wz_v - b_obj.oz) / b_obj.cs))
                                        if 0 <= cx_i < b_obj.bw and 0 <= cz_i < b_obj.bh:
                                            cell_i = cz_i * b_obj.bw + cx_i
                                            f0_i, f1_i = int(b_obj.first[cell_i]), int(b_obj.first[cell_i + 1])
                                            span_ok = False
                                            fl_arr = b_obj.cells["floor"]
                                            ce_arr = b_obj.cells["ceil"]
                                            for k_sp in range(f0_i, f1_i):
                                                if float(fl_arr[k_sp]) <= ay_v + 0.65 and float(ce_arr[k_sp]) >= ay_v + 1.45:
                                                    span_ok = True
                                                    break
                                            if not span_ok:
                                                ok_t = False
                                                break
                                    s_v += 0.5
                                tsd_valid[u_pos] = ok_t
                                if not ok_t:
                                    tsd_state[int(tsd_orig[u_pos])] = -1
                                elif all_cov:
                                    tsd_state[int(tsd_orig[u_pos])] = 1
                        if not np.all(tsd_valid):
                            if keep_fn_all is None:
                                keep_fn_all = np.ones(len(fn_k), dtype=bool)
                            keep_fn_all[tsd_cand[~tsd_valid]] = False
            # Surgical per-edge exclusion support: honor reviewed-action-blocks.json / blockedTransitions
            # on directed overworld ERNav edges (matches exact from/to within 0.45m; zero global change).
            _bt_ow = [
                x for x in (req.get("blockedTransitions") or ())
                if isinstance(x, dict) and isinstance(x.get("from"), list) and len(x["from"]) == 3
                and isinstance(x.get("to"), list) and len(x["to"]) == 3
            ]
            if _bt_ow and len(fn_k):
                _ax_gw = ax_k.astype(np.float64) - 128.0
                _ay_gw = ay_k.astype(np.float64)
                _az_gw = az_k.astype(np.float64) - 128.0
                _bx_gw = bx_k.astype(np.float64) - 128.0
                _by_gw = by_k.astype(np.float64)
                _bz_gw = bz_k.astype(np.float64) - 128.0
                for _bad_ow in _bt_ow:
                    _bf = _bad_ow["from"]
                    _btp = _bad_ow["to"]
                    _m_ow = (
                        ((_ax_gw - float(_bf[0])) ** 2 + (_ay_gw - float(_bf[1])) ** 2 + (_az_gw - float(_bf[2])) ** 2 <= 0.45 * 0.45)
                        & ((_bx_gw - float(_btp[0])) ** 2 + (_by_gw - float(_btp[1])) ** 2 + (_bz_gw - float(_btp[2])) ** 2 <= 0.45 * 0.45)
                    )
                    if np.any(_m_ow):
                        if keep_fn_all is None:
                            keep_fn_all = np.ones(len(fn_k), dtype=bool)
                        keep_fn_all[_m_ow] = False
            # R233 (Ticket 20261211-220053-85878a33, localized to m61_44_45_00 solid ruin wall box):
            # Reject candidate jump/drop/torrent_jump edges piercing the two solid ruin walls
            # (X[11298..11312], Y[580..585], Z[11579..11588] gw -> +128 ERNav) so route uses real lift:2044451510:b.
            if tile_world == "m61" and cand_ow_code >= 0 and len(fn_k):
                _m_858 = (
                    (st_k == cand_ow_code)
                    & (ax_k >= 11426.0) & (ax_k <= 11440.0) & (ay_k >= 580.0) & (ay_k <= 585.0) & (az_k >= 11707.0) & (az_k <= 11716.0)
                    & (bx_k >= 11426.0) & (bx_k <= 11440.0) & (by_k >= 580.0) & (by_k <= 585.0) & (bz_k >= 11707.0) & (bz_k <= 11716.0)
                )
                if np.any(_m_858):
                    if keep_fn_all is None:
                        keep_fn_all = np.ones(len(fn_k), dtype=bool)
                    keep_fn_all[_m_858] = False
            if keep_fn_all is not None:
                orig_idx_k = orig_idx_k[keep_fn_all]
                fn_k, tn_k, ty_k, st_k = fn_k[keep_fn_all], tn_k[keep_fn_all], ty_k[keep_fn_all], st_k[keep_fn_all]
                ax_k, ay_k, az_k = ax_k[keep_fn_all], ay_k[keep_fn_all], az_k[keep_fn_all]
                bx_k, by_k, bz_k = bx_k[keep_fn_all], by_k[keep_fn_all], bz_k[keep_fn_all]
            if use_curated_fusion and len(fn_k):
                eff_pen_table = []
                for t_name in types:
                    if t_name in br.WALK_LIKE:
                        eff_pen_table.append(float(br.PENALTY.get(t_name, 0.0)))
                    elif t_name in ("spiritspring", "spirit_spring", "torrent_spring_drop"):
                        eff_pen_table.append(5.0)
                    elif br.RS_KIND.get(t_name) == "drop":
                        eff_pen_table.append(22.0)
                    elif br.RS_KIND.get(t_name) == "step_jump":
                        eff_pen_table.append(18.0)
                    elif br.RS_KIND.get(t_name) in ("jump", "mount_jump"):
                        eff_pen_table.append(26.0)
                    else:
                        eff_pen_table.append(max(8.0, float(br.PENALTY.get(t_name, 2.0))))
                pen = np.array(eff_pen_table, dtype=np.float64)[ty_k]
                nsjd_mask = np.array([
                    (t_n not in br.WALK_LIKE) and (t_n not in ("spiritspring", "y_spring", "torrent_spring_drop"))
                    for t_n in types
                ], dtype=bool)
                is_non_spring_jump_drop = nsjd_mask[ty_k]
                if np.any(is_non_spring_jump_drop):
                    dz_raw_drop = np.maximum(0.0, ay_k[is_non_spring_jump_drop].astype(np.float64) - by_k[is_non_spring_jump_drop].astype(np.float64))
                    dz_drop_sub = np.maximum(0.0, dz_raw_drop - 2.0)
                    # R187 (Ticket 20261203-105641-4824c952): heavily penalize dangerous >9m near-lethal drops
                    # so safe stairs/ramps/stepped ledges are always preferred over 12-15m cliff leaps.
                    pen_drop = np.minimum(80.0, 2.0 * (dz_drop_sub ** 2))
                    pen_drop += np.where(dz_raw_drop > 9.0, 220.0 + 25.0 * (dz_raw_drop - 9.0), np.where(dz_raw_drop > 6.0, 60.0 * (dz_raw_drop - 6.0) / 3.0, 0.0))
                    # R196 (Ticket 20261203-164208-6ae6a216 / 60404782): steeply penalize >12m near-lethal overworld drops
                    # (e.g. ernav:ow:1445114 -14.422m vertical plunge) so safe lifts + stepped descents always win.
                    pen_drop += np.where(dz_raw_drop > 12.0, 500.0 + 120.0 * (dz_raw_drop - 12.0), 0.0)
                    pen[is_non_spring_jump_drop] += pen_drop
                if cand_ow_code >= 0 and mounted_both_codes:
                    # R203 (Ticket 20261205-133656-c9692754): penalize steep upward unverified candidate
                    # torrent_jump climbs (>2.2m) so safe lower roads/slopes win over high cliff climbs.
                    cand_tj_mask = mb_ty_mask[ty_k] & (st_k == cand_ow_code)
                    if np.any(cand_tj_mask):
                        dz_up_tj = np.maximum(0.0, by_k[cand_tj_mask].astype(np.float64) - ay_k[cand_tj_mask].astype(np.float64))
                        dx_tj = bx_k[cand_tj_mask].astype(np.float64) - ax_k[cand_tj_mask].astype(np.float64)
                        dz_h_tj = bz_k[cand_tj_mask].astype(np.float64) - az_k[cand_tj_mask].astype(np.float64)
                        dxz_sq_tj = dx_tj * dx_tj + dz_h_tj * dz_h_tj
                        # R216 (Ticket 20261206-210216-5118ff74): Soft-penalize sheer near-vertical candidate mount wall
                        # climbs (dz > 1.5m with horizontal run < 0.75m, >63-deg slope, e.g. Sellia 19864883/19864898)
                        # and >2.0m upward candidate mount jumps so natural ramps/tree-roots win whenever an alternative
                        # exists, without severing connectivity where a steep jump is the sole passage.
                        pen_sheer_tj = np.where((dz_up_tj > 1.5) & (dxz_sq_tj < 0.75 * 0.75), 250.0, 0.0)
                        pen_up_tj = np.where(dz_up_tj > 2.0, 20.0 + 45.0 * ((dz_up_tj - 2.0) ** 2), 0.0)
                        pen[cand_tj_mask] += pen_sheer_tj + pen_up_tj
                if _is_dev_strict() or all_b3:
                    if cand_ow_code >= 0:
                        cand_jump_mask = is_non_spring_jump_drop & (st_k == cand_ow_code)
                        if np.any(cand_jump_mask):
                            pen[cand_jump_mask] += 14.0
                else:
                    on_b3_k = block3_mask[fn_k] | block3_mask[tn_k]
                    if cand_ow_code >= 0:
                        b3_cand_mask = is_non_spring_jump_drop & on_b3_k & (st_k == cand_ow_code)
                        if np.any(b3_cand_mask):
                            pen[b3_cand_mask] += 14.0
                    conf_st_mask = np.array([s_n in ("field", "video", "y_video_observed") for s_n in statuses], dtype=bool)
                    unconfirmed_mask = is_non_spring_jump_drop & (~on_b3_k) & (~conf_st_mask[st_k])
                    if np.any(unconfirmed_mask):
                        pen[unconfirmed_mask] += 95.0
            else:
                pen = np.array([br.PENALTY.get(t, 2.0) for t in types])[ty_k] if len(fn_k) else np.empty(0, dtype=np.float64)
            if len(fn_k) and no_ride_upward_codes:
                # R222r5 (Ticket ext-20261208-182817-e7900bbf): apply physics-calibrated tiered surcharge to
                # unverified baked upward jumps in no-ride / no-torrent overworld zones (never penalizes field/video links).
                _ow_unver_up_codes = [i for i, t in enumerate(types) if t in ("jump_up", "jump_gap", "native_jump", "y_jump", "y_step_jump")]
                if _ow_unver_up_codes:
                    _ow_conf_st = np.array([s_n in ("field", "video", "y_video_observed") for s_n in statuses], dtype=bool)
                    _ow_onfoot_edge = (no_ride[fn_k] | no_ride[tn_k]) if not no_torrent else np.ones(len(fn_k), dtype=bool)
                    _ow_up_mask = np.isin(ty_k, _ow_unver_up_codes) & (~_ow_conf_st[st_k]) & _ow_onfoot_edge
                    if np.any(_ow_up_mask):
                        _ow_rise = by_k[_ow_up_mask].astype(np.float64) - ay_k[_ow_up_mask].astype(np.float64)
                        _ow_pos = _ow_rise > 0.85
                        if np.any(_ow_pos):
                            _ow_idx = np.flatnonzero(_ow_up_mask)[_ow_pos]
                            _ow_dh = np.hypot(
                                bx_k[_ow_idx].astype(np.float64) - ax_k[_ow_idx].astype(np.float64),
                                bz_k[_ow_idx].astype(np.float64) - az_k[_ow_idx].astype(np.float64),
                            )
                            pen[_ow_idx] += onfoot_upward_jump_penalty(_ow_rise[_ow_pos], _ow_dh)
            if len(fn_k):
                walk_ty_mask = np.array([t in br.WALK_LIKE for t in types], dtype=bool)
                walk_mask = walk_ty_mask[ty_k]
                need_glw = max(0, int(orig_idx_k.max())) + 1
                geo_lw_cache = st.get("_link_geo_lw")
                if geo_lw_cache is None:
                    geo_lw_cache = np.full(max(need_glw, 524288), -1.0, dtype=np.float64)
                    st["_link_geo_lw"] = geo_lw_cache
                elif len(geo_lw_cache) < need_glw:
                    glw_new = np.full(max(need_glw + 65536, len(geo_lw_cache) * 2), -1.0, dtype=np.float64)
                    glw_new[:len(geo_lw_cache)] = geo_lw_cache
                    geo_lw_cache = glw_new
                    st["_link_geo_lw"] = geo_lw_cache
                lw_base = geo_lw_cache[orig_idx_k].copy()
                miss_glw = np.flatnonzero(lw_base < 0.0)
                if len(miss_glw):
                    fn_m, tn_m = fn_k[miss_glw], tn_k[miss_glw]
                    ax_m, ay_m, az_m = ax_k[miss_glw], ay_k[miss_glw], az_k[miss_glw]
                    bx_m, by_m, bz_m = bx_k[miss_glw], by_k[miss_glw], bz_k[miss_glw]
                    d_m = (
                        np.sqrt((cx[fn_m] - ax_m) ** 2 + (cy[fn_m] - ay_m) ** 2 + (cz[fn_m] - az_m) ** 2)
                        + np.sqrt((ax_m - bx_m) ** 2 + (ay_m - by_m) ** 2 + (az_m - bz_m) ** 2)
                        + np.sqrt((bx_m - cx[tn_m]) ** 2 + (by_m - cy[tn_m]) ** 2 + (bz_m - cz[tn_m]) ** 2)
                    )
                    wm_m = walk_mask[miss_glw]
                    if np.any(wm_m):
                        d_m[wm_m] *= (1.0 + (br.CLR_COST[clr[fn_m[wm_m]]] + br.CLR_COST[clr[tn_m[wm_m]]]) / 2.0)
                    geo_lw_cache[orig_idx_k[miss_glw]] = d_m
                    lw_base[miss_glw] = d_m
                lw = lw_base + pen
            else:
                lw = np.empty(0, dtype=np.float64)
                walk_mask = np.empty(0, dtype=bool)
            curated_cls = [cl for cl in cur_links if cl["is_curated"]] if (M_cur > 0 and len(lw)) else []
            if curated_cls:
                non_walk_lk = ~walk_mask
                c_mxs = [0.5 * (cl["pts_er"][0][0] + cl["pts_er"][-1][0]) for cl in curated_cls]
                c_mzs = [0.5 * (cl["pts_er"][0][2] + cl["pts_er"][-1][2]) for cl in curated_cls]
                c_xmin, c_xmax = min(c_mxs) - 12.1, max(c_mxs) + 12.1
                c_zmin, c_zmax = min(c_mzs) - 12.1, max(c_mzs) + 12.1
                mlk_x_all = 0.5 * (ax_k + bx_k)
                mlk_z_all = 0.5 * (az_k + bz_k)
                cand_lk = np.flatnonzero(
                    (non_walk_lk | (np.abs(by_k - ay_k) >= 0.15))
                    & (mlk_x_all >= c_xmin) & (mlk_x_all <= c_xmax)
                    & (mlk_z_all >= c_zmin) & (mlk_z_all <= c_zmax)
                )
                if len(cand_lk) > 4096:
                    gx0_g = int(math.floor(c_xmin / 16.0))
                    gz0_g = int(math.floor(c_zmin / 16.0))
                    gw_g = int(math.floor(c_xmax / 16.0)) - gx0_g + 1
                    gh_g = int(math.floor(c_zmax / 16.0)) - gz0_g + 1
                    if 1 <= gw_g <= 512 and 1 <= gh_g <= 512:
                        occ_g = np.zeros((gw_g, gh_g), dtype=bool)
                        for mx_ci, mz_ci in zip(c_mxs, c_mzs):
                            ix0 = max(0, int(math.floor((mx_ci - 12.1) / 16.0)) - gx0_g)
                            ix1 = min(gw_g - 1, int(math.floor((mx_ci + 12.1) / 16.0)) - gx0_g)
                            iz0 = max(0, int(math.floor((mz_ci - 12.1) / 16.0)) - gz0_g)
                            iz1 = min(gh_g - 1, int(math.floor((mz_ci + 12.1) / 16.0)) - gz0_g)
                            occ_g[ix0:ix1 + 1, iz0:iz1 + 1] = True
                        ix_l = np.floor(mlk_x_all[cand_lk] / 16.0).astype(np.int64) - gx0_g
                        iz_l = np.floor(mlk_z_all[cand_lk] / 16.0).astype(np.int64) - gz0_g
                        cand_lk = cand_lk[occ_g[ix_l, iz_l]]
                if len(cand_lk):
                    gx_c = np.floor(mlk_x_all[cand_lk] / 24.0).astype(np.int64)
                    mz_c_arr = mlk_z_all[cand_lk]
                    ord_2d = np.lexsort((mz_c_arr, gx_c))
                    cand_s = cand_lk[ord_2d]
                    gx_s = gx_c[ord_2d]
                    mx_s = mlk_x_all[cand_s]
                    my_s = 0.5 * (ay_k[cand_s] + by_k[cand_s])
                    mz_s = mz_c_arr[ord_2d]
                    nw_s = non_walk_lk[cand_s]
                    wm_s = walk_mask[cand_s]
                    dx_s = bx_k[cand_s] - ax_k[cand_s]
                    dy_s = by_k[cand_s] - ay_k[cand_s]
                    dz_s = bz_k[cand_s] - az_k[cand_s]
                    gx_u, gx_st, gx_cnt = np.unique(gx_s, return_index=True, return_counts=True)
                    gx_ranges = {int(gv): (int(gs), int(gs + gc)) for gv, gs, gc in zip(gx_u, gx_st, gx_cnt)}
                    for cl in curated_cls:
                        p0_e, p1_e = cl["pts_er"][0], cl["pts_er"][-1]
                        mx_c, my_c, mz_c = 0.5 * (p0_e[0] + p1_e[0]), 0.5 * (p0_e[1] + p1_e[1]), 0.5 * (p0_e[2] + p1_e[2])
                        dpen_c = float(cl.get("difficultyPenalty") or 0.0)
                        len_c = math.hypot(p1_e[0] - p0_e[0], p1_e[2] - p0_e[2])
                        dy_step = p1_e[1] - p0_e[1]
                        chk_walk = (
                            len(cl["pts_er"]) >= 2
                            and not all(k == "walk_gap" for k in cl["seg_kinds"])
                            and not cl.get("difficulty")
                            and dpen_c < 20.0
                            and 0.15 <= len_c <= 12.5
                            and 0.35 <= abs(dy_step) <= 6.0
                        )
                        if chk_walk:
                            ux_c, uz_c = (p1_e[0] - p0_e[0]) / len_c, (p1_e[2] - p0_e[2]) / len_c
                            rad_h = min(6.5, max(2.5, 0.55 * len_c + 1.2))
                            rad_v = min(3.2, max(1.4, 0.55 * abs(dy_step) + 0.8))
                        gx0_c = int(math.floor((mx_c - 12.01) / 24.0))
                        gx1_c = int(math.floor((mx_c + 12.01) / 24.0))
                        for g_val in range(gx0_c, gx1_c + 1):
                            gr = gx_ranges.get(g_val)
                            if gr is None:
                                continue
                            gs_b, ge_b = gr
                            lo_z = gs_b + int(np.searchsorted(mz_s[gs_b:ge_b], mz_c - 12.01, side="left"))
                            hi_z = gs_b + int(np.searchsorted(mz_s[gs_b:ge_b], mz_c + 12.01, side="right"))
                            if lo_z >= hi_z:
                                continue
                            dh_lk = np.hypot(mx_s[lo_z:hi_z] - mx_c, mz_s[lo_z:hi_z] - mz_c)
                            dv_lk = np.abs(my_s[lo_z:hi_z] - my_c)
                            hit_lk = nw_s[lo_z:hi_z] & (dh_lk <= 12.0) & (dv_lk <= 4.5)
                            if np.any(hit_lk):
                                lw[cand_s[lo_z + np.flatnonzero(hit_lk)]] += max(18.0, dpen_c + 12.0)
                            if chk_walk:
                                fwd_lk = dx_s[lo_z:hi_z] * ux_c + dz_s[lo_z:hi_z] * uz_c
                                dy_sub = dy_s[lo_z:hi_z]
                                hit_wlk = wm_s[lo_z:hi_z] & (dh_lk <= rad_h) & (dv_lk <= rad_v) & (fwd_lk > 0.05) & (dy_sub * dy_step > 0.0) & (np.abs(dy_sub) >= 0.15)
                                if np.any(hit_wlk):
                                    lw[cand_s[lo_z + np.flatnonzero(hit_wlk)]] += 36.0

            # Flood local walkable Format-2 islands around non-native start/goal/patch/curated anchors and connected capability steps
            sm_code = types.index("seam") if "seam" in types else -1
            ms = ty_k == sm_code
            if use_curated_fusion and (primary_flood_seeds or M_cur > 0) and not np.all(allowed_poly[:N_poly]):
                cap_u = np.asarray([p[0] for p in cur_all_pairs], dtype=np.int64) if cur_all_pairs else np.empty(0, dtype=np.int64)
                cap_v = np.asarray([p[1] for p in cur_all_pairs], dtype=np.int64) if cur_all_pairs else np.empty(0, dtype=np.int64)
                valid_cap = (cap_u >= 0) & (cap_u < N_base) & (cap_v >= 0) & (cap_v < N_base)
                cu_a, cv_a = cap_u[valid_cap], cap_v[valid_cap]
                need_fl = bool(primary_flood_seeds)
                if not need_fl and len(cu_a):
                    need_fl = bool(
                        np.any(
                            (allowed_poly[cu_a] & (cv_a < N_poly) & (~allowed_poly[cv_a]))
                            | (allowed_poly[cv_a] & (cu_a < N_poly) & (~allowed_poly[cu_a]))
                        )
                    )
                if need_fl:
                    import zlib as _zlib
                    _fl_d_sig = tuple(sorted(
                        (str(d.get("id") or ""), round(float(d["position"][0]), 2), round(float(d["position"][2]), 2), d.get("passFromSign"))
                        for d in near_ow_doors if d.get("position")
                    ))
                    _fl_key = (
                        tuple(sub_bids),
                        bool(_is_dev_strict()),
                        tuple(sorted(str(x) for x in open_flags)),
                        _fl_d_sig,
                        tuple(sorted(primary_flood_seeds)),
                        _zlib.crc32(cu_a.tobytes()) if len(cu_a) else 0,
                        _zlib.crc32(cv_a.tobytes()) if len(cv_a) else 0,
                        _zlib.crc32(allowed_poly[:N_base].tobytes()),
                        _zlib.crc32(gate_ok[:N_base].tobytes()),
                    )
                    _wg_fl_cache = st.setdefault("_wg_fl_cache", {})
                    _cached_ap = _wg_fl_cache.get(_fl_key)
                    if _cached_ap is not None:
                        allowed_poly[:N_poly] = np.unpackbits(_cached_ap, count=N_poly).astype(bool)
                    else:
                        all_pot_seeds = set(primary_flood_seeds)
                        if len(cu_a):
                            for nd_s in cu_a[(cu_a < N_poly) & (~allowed_poly[cu_a])]:
                                all_pot_seeds.add(int(nd_s))
                            for nd_s in cv_a[(cv_a < N_poly) & (~allowed_poly[cv_a])]:
                                all_pot_seeds.add(int(nd_s))
                        in_fl_box = np.zeros(N_base, dtype=bool)
                        fl_loc_by_tile: list[np.ndarray | None] = [None] * len(loaded)
                        if all_pot_seeds:
                            fl_cells = {
                                (int(math.floor(float(cx[s_i]) / 16.0)), int(math.floor(float(cy[s_i]) / 16.0)), int(math.floor(float(cz[s_i]) / 16.0)))
                                for s_i in all_pot_seeds
                            }
                            s_x_a = np.asarray([g[0] * 16.0 + 8.0 for g in fl_cells], dtype=np.float64)
                            s_y_a = np.asarray([g[1] * 16.0 + 8.0 for g in fl_cells], dtype=np.float64)
                            s_z_a = np.asarray([g[2] * 16.0 + 8.0 for g in fl_cells], dtype=np.float64)
                            fl_rad = 56.5
                            for i_f, (blk_f, _) in enumerate(loaded):
                                c16 = _get_blk_col16(blk_f)
                                if not c16:
                                    continue
                                hit_b_s = np.flatnonzero(
                                    (s_x_a >= blk_f.ox - fl_rad) & (s_x_a <= blk_f.ox + 256.0 + fl_rad)
                                    & (s_z_a >= blk_f.oz - fl_rad) & (s_z_a <= blk_f.oz + 256.0 + fl_rad)
                                )
                                if not len(hit_b_s):
                                    continue
                                col_ord, col_ptr, col_cx, col_cy, col_cz, col_x0, col_x1, col_y0, col_y1, col_z0, col_z1 = c16
                                hx_b, hy_b, hz_b = s_x_a[hit_b_s], s_y_a[hit_b_s], s_z_a[hit_b_s]
                                ch = (
                                    (hx_b[None, :] >= col_x0[:, None] - fl_rad) & (hx_b[None, :] <= col_x1[:, None] + fl_rad)
                                    & (hz_b[None, :] >= col_z0[:, None] - fl_rad) & (hz_b[None, :] <= col_z1[:, None] + fl_rad)
                                    & (hy_b[None, :] >= col_y0[:, None] - fl_rad) & (hy_b[None, :] <= col_y1[:, None] + fl_rad)
                                )
                                hit_cols = np.flatnonzero(np.any(ch, axis=1))
                                if not len(hit_cols):
                                    continue
                                is_full_col = (
                                    (col_x1[:, None] - hx_b[None, :] <= fl_rad) & (hx_b[None, :] - col_x0[:, None] <= fl_rad)
                                    & (col_z1[:, None] - hz_b[None, :] <= fl_rad) & (hz_b[None, :] - col_z0[:, None] <= fl_rad)
                                )
                                m_ord = np.zeros(blk_f.n, dtype=bool)
                                for ci_c in hit_cols:
                                    s_c, e_c = int(col_ptr[ci_c]), int(col_ptr[ci_c + 1])
                                    seeds_ci = np.flatnonzero(ch[ci_c])
                                    full_mask_ci = is_full_col[ci_c, seeds_ci]
                                    full_ci = seeds_ci[full_mask_ci]
                                    cy_slice = col_cy[s_c:e_c]
                                    m_col = m_ord[s_c:e_c]
                                    if len(full_ci):
                                        y_vals = np.sort(hy_b[full_ci])
                                        ylo_cur = float(y_vals[0]) - fl_rad
                                        yhi_cur = float(y_vals[0]) + fl_rad
                                        for yv in y_vals[1:]:
                                            yv_f = float(yv)
                                            if yv_f - fl_rad <= yhi_cur:
                                                if yv_f + fl_rad > yhi_cur:
                                                    yhi_cur = yv_f + fl_rad
                                            else:
                                                m_col |= (cy_slice >= ylo_cur) & (cy_slice <= yhi_cur)
                                                ylo_cur = yv_f - fl_rad
                                                yhi_cur = yv_f + fl_rad
                                        m_col |= (cy_slice >= ylo_cur) & (cy_slice <= yhi_cur)
                                    part_ci = seeds_ci[~full_mask_ci]
                                    if len(part_ci):
                                        cx_slice = col_cx[s_c:e_c]
                                        cz_slice = col_cz[s_c:e_c]
                                        for si_p in part_ci:
                                            m_col |= (
                                                (np.abs(cx_slice - float(hx_b[si_p])) <= fl_rad)
                                                & (np.abs(cz_slice - float(hz_b[si_p])) <= fl_rad)
                                                & (np.abs(cy_slice - float(hy_b[si_p])) <= fl_rad)
                                            )
                                m_fl_b = np.zeros(blk_f.n, dtype=bool)
                                m_fl_b[col_ord[m_ord]] = True
                                if np.any(m_fl_b):
                                    o_f = int(off[i_f])
                                    m_ok_b = m_fl_b & gate_ok[o_f:o_f + blk_f.n]
                                    fl_loc_i = np.flatnonzero(m_ok_b)
                                    if len(fl_loc_i):
                                        fl_loc_by_tile[i_f] = fl_loc_i
                                        in_fl_box[o_f:o_f + blk_f.n] = m_ok_b
                        if N_rev > 0:
                            in_fl_box[N_poly:N_base] = gate_ok[N_poly:N_base]
                        fl_nodes = np.flatnonzero(in_fl_box)
                        fl_remap = np.full(N_base, -1, dtype=np.int32)
                        fl_remap[fl_nodes] = np.arange(len(fl_nodes), dtype=np.int32)
                        fl_s_chunks, fl_d_chunks, fl_w_chunks = [], [], []
                        for sa_t, da_t, wa_t in zip(tile_adj_s, tile_adj_d, adj_w[:len(tile_adj_s)]):
                            if not len(sa_t):
                                continue
                            bi_t = int(np.searchsorted(off[1:], int(sa_t[0]), side="right"))
                            fl_loc_i = fl_loc_by_tile[bi_t]
                            if fl_loc_i is None:
                                continue
                            blk_f = loaded[bi_t][0]
                            _, _, du_s, dv_s, dw_s, u_ptr = _get_blk_dir_adj(blk_f, br)
                            o_f = int(off[bi_t])
                            blk_fl_map = fl_remap[o_f:o_f + blk_f.n]
                            if wa_t is dw_s:
                                if len(fl_loc_i) >= 0.35 * blk_f.n:
                                    ru_t = blk_fl_map[du_s]
                                    rv_t = blk_fl_map[dv_s]
                                    m_f = (ru_t >= 0) & (rv_t >= 0)
                                    if np.any(m_f):
                                        fl_s_chunks.append(ru_t[m_f]); fl_d_chunks.append(rv_t[m_f]); fl_w_chunks.append(dw_s[m_f])
                                else:
                                    starts = u_ptr[fl_loc_i]
                                    counts = u_ptr[fl_loc_i + 1] - starts
                                    tot_f = int(counts.sum())
                                    if tot_f > 0:
                                        g_st = np.repeat(np.cumsum(counts) - counts, counts)
                                        offs_f = np.repeat(starts, counts) + (np.arange(tot_f, dtype=np.int64) - g_st)
                                        ru_t = blk_fl_map[du_s[offs_f]]
                                        rv_t = blk_fl_map[dv_s[offs_f]]
                                        m_f = rv_t >= 0
                                        if np.any(m_f):
                                            fl_s_chunks.append(ru_t[m_f]); fl_d_chunks.append(rv_t[m_f]); fl_w_chunks.append(dw_s[offs_f[m_f]])
                            else:
                                ru_t, rv_t = fl_remap[sa_t], fl_remap[da_t]
                                m_f = (ru_t >= 0) & (rv_t >= 0)
                                if np.any(m_f):
                                    fl_s_chunks.append(ru_t[m_f]); fl_d_chunks.append(rv_t[m_f]); fl_w_chunks.append(wa_t[m_f])
                        for sa_p, da_p, wa_p in zip(patch_s, patch_d, patch_w):
                            m_f = (sa_p < N_base) & (da_p < N_base)
                            if np.any(m_f):
                                sa_pm, da_pm, wa_pm = sa_p[m_f], da_p[m_f], wa_p[m_f]
                                ru_p, rv_p = fl_remap[sa_pm], fl_remap[da_pm]
                                m_f2 = (ru_p >= 0) & (rv_p >= 0)
                                if np.any(m_f2):
                                    fl_s_chunks.append(ru_p[m_f2]); fl_d_chunks.append(rv_p[m_f2]); fl_w_chunks.append(wa_pm[m_f2])
                        if rev_int_tuple is not None:
                            ri_s, ri_d, ri_w = rev_int_tuple
                            ru_p, rv_p = fl_remap[ri_s], fl_remap[ri_d]
                            m_f2 = (ru_p >= 0) & (rv_p >= 0)
                            if np.any(m_f2):
                                fl_s_chunks.append(ru_p[m_f2]); fl_d_chunks.append(rv_p[m_f2]); fl_w_chunks.append(ri_w[m_f2])
                        if np.any(ms):
                            sm_u, sm_v, sm_w = fn_k[ms], tn_k[ms], lw[ms]
                            m_fs = (sm_u < N_base) & (sm_v < N_base)
                            if np.any(m_fs):
                                sm_u, sm_v, sm_w = sm_u[m_fs], sm_v[m_fs], sm_w[m_fs]
                                ru_s, rv_s = fl_remap[sm_u], fl_remap[sm_v]
                                m_fs2 = (ru_s >= 0) & (rv_s >= 0)
                                if np.any(m_fs2):
                                    fl_s_chunks.append(ru_s[m_fs2]); fl_d_chunks.append(rv_s[m_fs2]); fl_w_chunks.append(sm_w[m_fs2])
                        WG_fl = None
                        if fl_s_chunks and len(fl_nodes):
                            fl_tot = sum(len(x) for x in fl_s_chunks)
                            ws_fl = np.empty(fl_tot, dtype=np.int32)
                            wd_fl = np.empty(fl_tot, dtype=np.int32)
                            ww_fl = np.empty(fl_tot, dtype=np.float64)
                            fpos = 0
                            for cs_f, cd_f, cw_f in zip(fl_s_chunks, fl_d_chunks, fl_w_chunks):
                                cn_f = len(cs_f)
                                fend = fpos + cn_f
                                ws_fl[fpos:fend] = cs_f
                                wd_fl[fpos:fend] = cd_f
                                ww_fl[fpos:fend] = cw_f
                                fpos = fend
                            ww_fl += 1e-3
                            n_fl = len(fl_nodes)
                            WG_fl = csr_matrix((ww_fl, (ws_fl, wd_fl)), shape=(n_fl, n_fl))
                        if primary_flood_seeds and WG_fl is not None:
                            p_idx_fl = [int(fl_remap[s]) for s in sorted(primary_flood_seeds) if 0 <= s < N_base and fl_remap[s] >= 0]
                            if p_idx_fl:
                                d_fl1 = dijkstra(WG_fl, indices=p_idx_fl, min_only=True, limit=48.0)
                                allowed_poly[fl_nodes] |= np.isfinite(d_fl1) & (block3_mask[fl_nodes] | (not _is_dev_strict()) | (d_fl1 <= 3.5))
                        if WG_fl is not None and len(cu_a):
                            for hop_lim in (36.0, 24.0):
                                u_ok_a = allowed_poly[cu_a]
                                v_ok_a = allowed_poly[cv_a]
                                trig_v_nodes = cv_a[u_ok_a & (cv_a < N_poly) & (~v_ok_a)]
                                trig_u_nodes = cu_a[(~u_ok_a) & v_ok_a & (cu_a < N_poly)]
                                sec_arr = np.unique(np.concatenate([trig_v_nodes, trig_u_nodes])) if (len(trig_v_nodes) or len(trig_u_nodes)) else np.empty(0, dtype=np.int64)
                                if not len(sec_arr):
                                    break
                                allowed_poly[sec_arr] = True
                                sec_fl = fl_remap[sec_arr]
                                sec_fl = sec_fl[sec_fl >= 0]
                                if len(sec_fl):
                                    d_fl2 = dijkstra(WG_fl, indices=sec_fl.tolist(), min_only=True, limit=hop_lim)
                                    allowed_poly[fl_nodes] |= np.isfinite(d_fl2) & (block3_mask[fl_nodes] | (not _is_dev_strict()) | (d_fl2 <= 3.5))
                        if len(_wg_fl_cache) >= 8:
                            _wg_fl_cache.pop(next(iter(_wg_fl_cache)))
                        _wg_fl_cache[_fl_key] = np.packbits(allowed_poly[:N_poly])

            # Fast pre-sorted merge/dedup: intra-tile adjacency is already strictly sorted & unique in (u*N + v)
            node_ok = gate_ok & allowed_poly
            node_ok_b = node_ok[:N_base]
            ts_entries = []
            ts_by_bi: dict[int, list] = {}
            ts_tot = 0
            for sa_t, da_t, wa_t, k_loc_full in zip(tile_adj_s, tile_adj_d, tile_adj_w, tile_adj_kloc):
                if not len(sa_t):
                    continue
                bi_t = int(np.searchsorted(off[1:], int(sa_t[0]), side="right"))
                o_s, o_e = int(off[bi_t]), int(off[bi_t + 1])
                if np.all(node_ok_b[o_s:o_e]):
                    ent = [bi_t, sa_t, da_t, wa_t, False, k_loc_full]
                else:
                    m_t = node_ok_b[sa_t] & node_ok_b[da_t]
                    if not np.any(m_t):
                        continue
                    ent = [bi_t, sa_t[m_t], da_t[m_t], wa_t[m_t], False, k_loc_full[m_t] if k_loc_full is not None else None]
                ts_entries.append(ent)
                ts_by_bi.setdefault(bi_t, []).append(ent)
                ts_tot += len(ent[1])

            ex_s_list = list(patch_s) + ([fn_k] if len(fn_k) else [])
            ex_d_list = list(patch_d) + ([tn_k] if len(fn_k) else [])
            ex_w_list = list(patch_w) + ([lw] if len(fn_k) else [])
            all_node_ok = bool(np.all(node_ok))
            xs_parts, xd_parts, xw_parts = [], [], []
            for sa_x, da_x, wa_x in zip(ex_s_list, ex_d_list, ex_w_list):
                if not len(sa_x):
                    continue
                if all_node_ok:
                    xs_parts.append(sa_x); xd_parts.append(da_x); xw_parts.append(wa_x)
                else:
                    m_x = node_ok[sa_x] & node_ok[da_x]
                    if np.any(m_x):
                        xs_parts.append(sa_x[m_x]); xd_parts.append(da_x[m_x]); xw_parts.append(wa_x[m_x])
            xs_e = np.concatenate(xs_parts) if xs_parts else np.empty(0, dtype=np.int64)
            xd_e = np.concatenate(xd_parts) if xd_parts else np.empty(0, dtype=np.int64)
            xw_e = (np.concatenate(xw_parts).astype(np.float64) + 1e-3) if xw_parts else np.empty(0, dtype=np.float64)

            if not (ts_tot or len(xs_e) or rev_int_tuple is not None):
                return None, len(sub_bids)

            ri_keep_s = ri_keep_d = ri_keep_w = None
            n_ri = 0
            if rev_int_tuple is not None:
                ri_s, ri_d, ri_w = rev_int_tuple
                m_ri = node_ok[ri_s] & node_ok[ri_d]
                n_ri = int(np.count_nonzero(m_ri))
                if n_ri:
                    ri_keep_s = ri_s[m_ri]
                    ri_keep_d = ri_d[m_ri]
                    ri_keep_w = ri_w[m_ri]

            if int(N) * int(N) < (1 << 62):
                if len(xs_e) > 1:
                    kx = xs_e.astype(np.int64) * int(N) + xd_e.astype(np.int64)
                    ox = np.argsort(kx, kind="quicksort")
                    kxs = kx[ox]
                    dx_f = np.empty(len(kxs), dtype=bool)
                    dx_f[0] = True
                    dx_f[1:] = kxs[1:] != kxs[:-1]
                    kpx = np.flatnonzero(dx_f)
                    selx = ox[kpx]
                    sx_u, dx_u, wx_u, kx_u = xs_e[selx], xd_e[selx], xw_e[selx].copy(), kxs[kpx]
                    dupx = np.flatnonzero(~dx_f)
                    if len(dupx):
                        grpx = np.searchsorted(kpx, dupx, side="right") - 1
                        np.minimum.at(wx_u, grpx, xw_e[ox[dupx]])
                elif len(xs_e) == 1:
                    sx_u, dx_u, wx_u = xs_e, xd_e, xw_e
                    kx_u = xs_e.astype(np.int64) * int(N) + xd_e.astype(np.int64)
                else:
                    sx_u = dx_u = kx_u = np.empty(0, dtype=np.int64)
                    wx_u = np.empty(0, dtype=np.float64)
                keep_x = None
                n_kx = len(sx_u)
                if ts_tot and len(sx_u):
                    keep_x = np.ones(len(sx_u), dtype=bool)
                    end_p = int(np.searchsorted(sx_u, N_poly, side="left"))
                    if end_p > 0:
                        sx_p = sx_u[:end_p]
                        tile_bounds = np.searchsorted(sx_p, off, side="left")
                        for bi_vi, ents_bi in ts_by_bi.items():
                            s_bi = int(tile_bounds[bi_vi])
                            e_bi = int(tile_bounds[bi_vi + 1])
                            if s_bi >= e_bi:
                                continue
                            o_b = int(off[bi_vi])
                            o_e_b = int(off[bi_vi + 1])
                            dx_sl = dx_u[s_bi:e_bi]
                            same_t = (dx_sl >= o_b) & (dx_sl < o_e_b)
                            if not np.any(same_t):
                                continue
                            sub_c = s_bi + np.flatnonzero(same_t)
                            blk_bi = loaded[bi_vi][0]
                            n_b = int(blk_bi.n)
                            da_ent = blk_bi.B.get("_dir_adj")
                            dir_kloc_ref = blk_bi.B.get("_dir_k_loc")
                            u_loc_c = None
                            v_loc_c = None
                            kx_loc = None
                            kx_c = None
                            for ent in ents_bi:
                                k_loc = ent[5]
                                if k_loc is not None and da_ent is not None and k_loc is dir_kloc_ref and len(ent[1]) == len(da_ent[3]):
                                    if u_loc_c is None:
                                        u_loc_c = sx_u[sub_c].astype(np.int32) - np.int32(o_b)
                                        v_loc_c = dx_u[sub_c].astype(np.int32) - np.int32(o_b)
                                    dv_s_e, u_ptr_e = da_ent[3], da_ent[5]
                                    st_u = u_ptr_e[u_loc_c]
                                    deg_u = u_ptr_e[u_loc_c + 1] - st_u
                                    hit_pos = np.full(len(u_loc_c), -1, dtype=np.int64)
                                    for k_d in range(6):
                                        rem = (hit_pos < 0) & (deg_u > k_d)
                                        if not np.any(rem):
                                            break
                                        idx_r = np.flatnonzero(rem)
                                        p_r = st_u[idx_r] + k_d
                                        eq_r = dv_s_e[p_r] == v_loc_c[idx_r]
                                        if np.any(eq_r):
                                            hit_pos[idx_r[eq_r]] = p_r[eq_r]
                                    rem_hi = (hit_pos < 0) & (deg_u > 6)
                                    if np.any(rem_hi):
                                        idx_hi = np.flatnonzero(rem_hi)
                                        k_p_hi = u_loc_c[idx_hi].astype(np.int64) * n_b + v_loc_c[idx_hi].astype(np.int64)
                                        pos_hi = np.searchsorted(k_loc, k_p_hi)
                                        pos_hi_s = np.minimum(pos_hi, len(k_loc) - 1)
                                        eq_hi = (pos_hi < len(k_loc)) & (k_loc[pos_hi_s] == k_p_hi)
                                        if np.any(eq_hi):
                                            hit_pos[idx_hi[eq_hi]] = pos_hi[eq_hi]
                                    hit_m = hit_pos >= 0
                                    if np.any(hit_m):
                                        if not ent[4]:
                                            w_f64 = ent[3].astype(np.float64)
                                            w_f64 += 1e-3
                                            ent[3] = w_f64
                                            ent[4] = True
                                        np.minimum.at(ent[3], hit_pos[hit_m], wx_u[sub_c[hit_m]])
                                        keep_x[sub_c[hit_m]] = False
                                    continue
                                if k_loc is not None:
                                    if kx_loc is None:
                                        kx_loc = (sx_u[sub_c].astype(np.int64) - o_b) * n_b + (dx_u[sub_c].astype(np.int64) - o_b)
                                    k_sub, k_probe = k_loc, kx_loc
                                else:
                                    if kx_c is None:
                                        kx_c = kx_u[sub_c]
                                    k_sub = ent[1].astype(np.int64) * int(N) + ent[2].astype(np.int64)
                                    k_probe = kx_c
                                pos_m = np.searchsorted(k_sub, k_probe)
                                pos_safe = np.minimum(pos_m, len(k_sub) - 1)
                                hit_m = (pos_m < len(k_sub)) & (k_sub[pos_safe] == k_probe)
                                if np.any(hit_m):
                                    if not ent[4]:
                                        w_f64 = ent[3].astype(np.float64)
                                        w_f64 += 1e-3
                                        ent[3] = w_f64
                                        ent[4] = True
                                    np.minimum.at(ent[3], pos_m[hit_m], wx_u[sub_c[hit_m]])
                                    keep_x[sub_c[hit_m]] = False
                    n_kx = int(np.count_nonzero(keep_x))
                tot_u0 = ts_tot + n_kx + n_ri
                if not tot_u0:
                    return None, len(sub_bids)
                s_u0 = np.empty(tot_u0, dtype=np.int32)
                d_u0 = np.empty(tot_u0, dtype=np.int32)
                w_u0 = np.empty(tot_u0, dtype=np.float64)
                pos_w = 0
                for _, sa_sel, da_sel, wa_sel, has_eps, _ in ts_entries:
                    n_sel = len(sa_sel)
                    end_w = pos_w + n_sel
                    s_u0[pos_w:end_w] = sa_sel
                    d_u0[pos_w:end_w] = da_sel
                    w_u0[pos_w:end_w] = wa_sel
                    if not has_eps:
                        w_u0[pos_w:end_w] += 1e-3
                    pos_w = end_w
                if n_kx:
                    end_kx = pos_w + n_kx
                    if keep_x is not None and n_kx < len(sx_u):
                        s_u0[pos_w:end_kx] = sx_u[keep_x]
                        d_u0[pos_w:end_kx] = dx_u[keep_x]
                        w_u0[pos_w:end_kx] = wx_u[keep_x]
                    else:
                        s_u0[pos_w:end_kx] = sx_u
                        d_u0[pos_w:end_kx] = dx_u
                        w_u0[pos_w:end_kx] = wx_u
                    pos_w = end_kx
                if n_ri:
                    s_u0[pos_w:tot_u0] = ri_keep_s
                    d_u0[pos_w:tot_u0] = ri_keep_d
                    w_u0[pos_w:tot_u0] = ri_keep_w
                    w_u0[pos_w:tot_u0] += 1e-3
            else:
                if ts_tot:
                    ts_u = np.concatenate([e[1] for e in ts_entries])
                    td_u = np.concatenate([e[2] for e in ts_entries])
                    tw_u = np.concatenate([e[3] for e in ts_entries]).astype(np.float64) + 1e-3
                else:
                    ts_u = td_u = np.empty(0, dtype=np.int64)
                    tw_u = np.empty(0, dtype=np.float64)
                s_e = np.concatenate([ts_u, xs_e]) if (len(ts_u) and len(xs_e)) else (ts_u if len(ts_u) else xs_e)
                d_e = np.concatenate([td_u, xd_e]) if (len(ts_u) and len(xs_e)) else (td_u if len(ts_u) else xd_e)
                w_e = np.concatenate([tw_u, xw_e]) if (len(ts_u) and len(xs_e)) else (tw_u if len(ts_u) else xw_e)
                if len(s_e):
                    order = np.lexsort((w_e, d_e, s_e))
                    s_e, d_e, w_e = s_e[order], d_e[order], w_e[order]
                    first = np.ones(len(s_e), bool)
                    first[1:] = (s_e[1:] != s_e[:-1]) | (d_e[1:] != d_e[:-1])
                    s_u0, d_u0, w_u0 = s_e[first].astype(np.int32), d_e[first].astype(np.int32), w_e[first]
                else:
                    s_u0 = d_u0 = np.empty(0, dtype=np.int32)
                    w_u0 = np.empty(0, dtype=np.float64)
                if n_ri:
                    s_u0 = np.concatenate([s_u0, ri_keep_s]) if len(s_u0) else ri_keep_s
                    d_u0 = np.concatenate([d_u0, ri_keep_d]) if len(d_u0) else ri_keep_d
                    w_ri = ri_keep_w.astype(np.float64) + 1e-3
                    w_u0 = np.concatenate([w_u0, w_ri]) if len(w_u0) else w_ri
            if not len(s_u0):
                return None, len(sub_bids)

            if prioritized_poly_pairs and len(s_u0):
                pp_mask = np.zeros(N, dtype=bool)
                for pp_u, _ in prioritized_poly_pairs:
                    if 0 <= pp_u < N:
                        pp_mask[pp_u] = True
                cand_pp = np.flatnonzero(pp_mask[s_u0])
                if len(cand_pp):
                    sub_s, sub_d = s_u0[cand_pp], d_u0[cand_pp]
                    for pp_u, pp_v in prioritized_poly_pairs:
                        hit_pp = (sub_s == pp_u) & (sub_d == pp_v)
                        if np.any(hit_pp):
                            idx_pp = cand_pp[hit_pp]
                            w_u0[idx_pp] = w_u0[idx_pp] * 3.0 + 12.0

            def _portal(u, v):
                ra, rb = rect[u], rect[v]
                e = 1e-4
                ox0, ox1 = max(ra[0], rb[0]), min(ra[2], rb[2])
                oz0, oz1 = max(ra[1], rb[1]), min(ra[3], rb[3])
                if abs(ox1 - ox0) < e and oz1 - oz0 > e:
                    p, q = np.array([ox0, oz0]), np.array([ox0, oz1])
                elif abs(oz1 - oz0) < e and ox1 - ox0 > e:
                    p, q = np.array([ox0, oz0]), np.array([ox1, oz0])
                else:
                    return None
                ln = float(np.linalg.norm(q - p))
                u_v = (q - p) / ln
                s_r = min(max(br.RADIUS, 0.72), 0.42 * ln)
                return p + u_v * s_r, q - u_v * s_r

            def _clamp2(n, p2):
                x0, z0, x1, z1 = rect[n]
                return np.array([min(max(float(p2[0]), x0), x1), min(max(float(p2[1]), z0), z1)], float)

            def _goal_snap_pen(gn: int) -> float:
                if not use_curated_fusion:
                    return 0.0
                x0_g, z0_g, x1_g, z1_g = rect[gn]
                gx = min(max(float(b_er[0]), x0_g), x1_g)
                gz = min(max(float(b_er[2]), z0_g), z1_g)
                dh_g = math.hypot(gx - b_er[0], gz - b_er[2])
                dv_g = abs(float(cy[gn]) - b_er[1])
                if req.get("_snapEntranceCollar"):
                    return 3.0 * (dh_g + 3.0 * dv_g)
                return 12.0 * (dh_g + 1.5 * dv_g)

            loaded_by_txz = {(int(round(b.ox / 256.0)), int(round(b.oz / 256.0))): b for b, _ in loaded}

            def _sample_ow_floor(xw, y_hint, zw, up=1.0, down=1.0):
                blk_q = loaded_by_txz.get((int(xw // 256.0), int(zw // 256.0)))
                fl_q = blk_q.floor_at(xw, y_hint, zw, up=up, down=down) if blk_q is not None else None
                if fl_q is not None or N_rev <= 0:
                    return fl_q
                r_sl = slice(N_poly, N_base)
                hit_rq = np.flatnonzero(
                    (rect[r_sl, 0] <= xw + 0.08) & (rect[r_sl, 2] >= xw - 0.08)
                    & (rect[r_sl, 1] <= zw + 0.08) & (rect[r_sl, 3] >= zw - 0.08)
                    & (cy[r_sl] >= y_hint - down) & (cy[r_sl] <= y_hint + up)
                )
                if not len(hit_rq):
                    return None
                ys_rq = cy[r_sl][hit_rq]
                return float(ys_rq[int(np.argmin(np.abs(ys_rq - y_hint)))])

            def _seg_er_clear(x0_e, y0_e, z0_e, x1_e, y1_e, z1_e) -> bool:
                if not near_ow_doors:
                    return True
                pa_c = [float(x0_e) - 128.0, float(y0_e), float(z0_e) - 128.0]
                pb_c = [float(x1_e) - 128.0, float(y1_e), float(z1_e) - 128.0]
                return not any(crosses_door(pa_c, pb_c, d_c) or crosses_door(pb_c, pa_c, d_c) for d_c in near_ow_doors)

            buried_start_snap = bool(collar_start_snapped)
            banned_uv: set[tuple[int, int]] = set()
            _plan_ow_t0 = time.monotonic()
            for attempt_i in range(4):
                if attempt_i >= 1 and (time.monotonic() - _plan_ow_t0) > 0.35:
                    break
                if banned_uv:
                    keep_u0 = np.array([(int(u_x), int(v_x)) not in banned_uv for u_x, v_x in zip(s_u0, d_u0)], dtype=bool)
                    _rs_g, _cs_g, _ws_g = s_u0[keep_u0], d_u0[keep_u0], w_u0[keep_u0]
                else:
                    _rs_g, _cs_g, _ws_g = s_u0, d_u0, w_u0
                try:
                    from scipy.sparse import _sparsetools as _st_csr
                    _rs_i32 = np.ascontiguousarray(_rs_g, dtype=np.int32)
                    _cs_i32 = np.ascontiguousarray(_cs_g, dtype=np.int32)
                    _ws_f64 = np.ascontiguousarray(_ws_g, dtype=np.float64)
                    _nnz_g = len(_rs_i32)
                    _ip_g = np.empty(N + 1, dtype=np.int32)
                    _ix_g = np.empty(_nnz_g, dtype=np.int32)
                    _da_g = np.empty(_nnz_g, dtype=np.float64)
                    _st_csr.coo_tocsr(N, N, _nnz_g, _rs_i32, _cs_i32, _ws_f64, _ip_g, _ix_g, _da_g)
                    G = csr_matrix((_da_g, _ix_g, _ip_g), shape=(N, N), copy=False)
                    G._has_canonical_format = True
                except Exception:
                    G = csr_matrix((_ws_g, (_rs_g, _cs_g)), shape=(N, N))

                _planner_checkpoint()
                dist, pred = dijkstra(G, indices=s_node, return_predecessors=True)
                _planner_checkpoint()

                # Rescue s_node if it landed on an isolated <64-poly prop/grace cap, or inside a verified
                # spiritspring column (R220 Ticket 20261207-202436-88e8e056) on an isolated cliff pocket / mid-air speck.
                _sp_col_sr = _match_torrent_spring_drop_zone(tile_world, float(a_er[0]), float(a_er[1]), float(a_er[2])) if (attempt_i == 0 and N_poly > 0 and not any(np.isfinite(dist[g]) for g in goals)) else None
                _reach_cnt_sr = int(np.isfinite(dist[:N_poly]).sum()) if (attempt_i == 0 and N_poly > 0 and not any(np.isfinite(dist[g]) for g in goals)) else 999999
                if attempt_i == 0 and N_poly > 0 and not any(np.isfinite(dist[g]) for g in goals) and (_reach_cnt_sr < 64 or _sp_col_sr is not None):
                    dx_sr = np.maximum(0.0, np.maximum(rect[:N_poly, 0] - float(a_er[0]), float(a_er[0]) - rect[:N_poly, 2]))
                    dz_sr = np.maximum(0.0, np.maximum(rect[:N_poly, 1] - float(a_er[2]), float(a_er[2]) - rect[:N_poly, 3]))
                    dh_sr = np.hypot(dx_sr, dz_sr)
                    dv_sr = np.abs(cy[:N_poly] - float(a_er[1]))
                    max_dh_sr = 14.5 if req.get("_snapStartCollar") else (9.5 if _sp_col_sr is not None else 6.8)
                    max_try_sr = 18 if (req.get("_snapStartCollar") or _sp_col_sr is not None) else 12
                    _unreach_sr = ~np.isfinite(dist[:N_poly])
                    if _sp_col_sr is not None:
                        _dv_sp_lim = min(20.0, max(5.5, float(_sp_col_sr["height"]) + 4.0))
                        cand_sr = np.flatnonzero(_unreach_sr & (dh_sr <= max_dh_sr) & (dv_sr <= _dv_sp_lim) & gate_ok[:N_poly] & allowed_poly[:N_poly])
                    else:
                        cand_sr = np.flatnonzero(_unreach_sr & (dh_sr <= max_dh_sr) & ((dv_sr <= 5.5) if req.get("_snapStartCollar") else ((dh_sr <= 3.1) & (dv_sr <= 5.5)) | (dv_sr <= 1.65)) & gate_ok[:N_poly] & allowed_poly[:N_poly])
                    if len(cand_sr):
                        if _sp_col_sr is not None and abs(float(a_er[1]) - float(_sp_col_sr["sy"])) > 3.0:
                            sc_sr = dh_sr[cand_sr] + 0.25 * np.abs(cy[cand_sr] - float(_sp_col_sr["sy"])) + np.where(orig_allowed_poly[cand_sr], 0.0, 4.0)
                        else:
                            sc_sr = dh_sr[cand_sr] + 0.6 * dv_sr[cand_sr]
                        _tried_sr = np.isfinite(dist[:N_poly]).copy()
                        _tries_sr = 0
                        _sr_t0 = time.monotonic()
                        for sn_try in cand_sr[np.argsort(sc_sr)]:
                            if _tries_sr >= max_try_sr or (time.monotonic() - _sr_t0) > 0.18:
                                break
                            sn_int = int(sn_try)
                            if sn_int == s_node or _tried_sr[sn_int]:
                                continue
                            sa_t_w = [min(max(float(a_er[0]), float(rect[sn_int, 0])), float(rect[sn_int, 2])) - 128.0, float(cy[sn_int]), min(max(float(a_er[2]), float(rect[sn_int, 1])), float(rect[sn_int, 3])) - 128.0]
                            if any(crosses_door(start_w, sa_t_w, d) for d in near_ow_doors):
                                continue
                            _tries_sr += 1
                            d_try, p_try = dijkstra(G, indices=sn_int, return_predecessors=True)
                            if any(np.isfinite(d_try[g]) for g in goals) or (_sp_col_sr is None and int(np.isfinite(d_try[:N_poly]).sum()) >= 64):
                                s_node, dist, pred = sn_int, d_try, p_try
                                buried_start_snap = True
                                break
                            _tried_sr |= np.isfinite(d_try[:N_poly])

                _reach_clear_g = [n for n in goals if np.isfinite(dist[n]) and n not in _wall_occluded_goals]
                _g_cand = _reach_clear_g if _reach_clear_g else goals
                gbest = min(_g_cand, key=lambda n: float(dist[n]) + _goal_snap_pen(int(n)))
                if not np.isfinite(dist[gbest]) and not req.get("liveTarget") and N_poly > 0 and not ow_goal_door_blocked:
                    dx_gb = np.maximum(0.0, np.maximum(rect[:N_poly, 0] - float(b_er[0]), float(b_er[0]) - rect[:N_poly, 2]))
                    dz_gb = np.maximum(0.0, np.maximum(rect[:N_poly, 1] - float(b_er[2]), float(b_er[2]) - rect[:N_poly, 3]))
                    dh_gb = np.hypot(dx_gb, dz_gb)
                    dv_gb = np.abs(cy[:N_poly] - float(b_er[1]))
                    cand_gb = np.flatnonzero((dh_gb <= 1.96) & (dv_gb <= 6.5) & gate_ok[:N_poly] & allowed_poly[:N_poly] & np.isfinite(dist[:N_poly]))
                    for gn_b in cand_gb:
                        gn_bi = int(gn_b)
                        gp_bw = [min(max(float(b_er[0]), float(rect[gn_bi, 0])), float(rect[gn_bi, 2])) - 128.0, float(cy[gn_bi]), min(max(float(b_er[2]), float(rect[gn_bi, 1])), float(rect[gn_bi, 3])) - 128.0]
                        if not any(crosses_door(gp_bw, target_w, d) for d in goal_chk_doors):
                            goals.append(gn_bi)
                            buried_goal_snap = True
                    if goals:
                        gbest = min(goals, key=lambda n: float(dist[n]) + _goal_snap_pen(int(n)))
                if not np.isfinite(dist[gbest]):
                    return None, len(sub_bids)

                raw_path = [int(gbest)]
                while raw_path[-1] != s_node:
                    raw_path.append(int(pred[raw_path[-1]]))
                raw_path.reverse()

                _rp_mask = np.zeros(N, dtype=bool)
                _rp_mask[raw_path] = True
                _lk_map: dict[tuple[int, int], int] = {}
                if len(fn_k):
                    for _li_m in np.flatnonzero(_rp_mask[fn_k] & _rp_mask[tn_k]):
                        _lk_map.setdefault((int(fn_k[_li_m]), int(tn_k[_li_m])), int(_li_m))

                def _find_link(u, v):
                    return _lk_map.get((int(u), int(v)))

                exp_path = [raw_path[0]]
                vias = st["vias"]
                raw_wg_tasks: list[tuple[int, int, int, float]] = []
                for idx_rp, (u, v) in enumerate(zip(raw_path[:-1], raw_path[1:])):
                    li_k = _find_link(u, v)
                    if _portal(u, v) is None and li_k is not None and types[ty_k[li_k]] in br.WALK_LIKE and int(orig_idx_k[li_k]) not in vias:
                        lim = 3.0 * math.dist((cx[u], cy[u], cz[u]), (cx[v], cy[v], cz[v])) + 30.0
                        raw_wg_tasks.append((idx_rp, u, v, lim))
                wg_sub_paths: dict[int, list[int]] = {}
                if raw_wg_tasks:
                    in_wg = np.zeros(N, dtype=bool)
                    wg_ok_mask = gate_ok & allowed_poly
                    wg_loc_by_tile: list[np.ndarray | None] = [None] * len(loaded)
                    tasks_by_tile: list[list[tuple[float, float, float, float]]] = [[] for _ in range(len(loaded))]
                    wx_min = wy_min = wz_min = 1e18
                    wx_max = wy_max = wz_max = -1e18
                    for _, u_w, _, lim_w in raw_wg_tasks:
                        rad_w = lim_w + 2.0
                        ux, uy, uz = float(cx[u_w]), float(cy[u_w]), float(cz[u_w])
                        if ux - rad_w < wx_min: wx_min = ux - rad_w
                        if ux + rad_w > wx_max: wx_max = ux + rad_w
                        if uy - rad_w < wy_min: wy_min = uy - rad_w
                        if uy + rad_w > wy_max: wy_max = uy + rad_w
                        if uz - rad_w < wz_min: wz_min = uz - rad_w
                        if uz + rad_w > wz_max: wz_max = uz + rad_w
                        for i_w, (blk_w, _) in enumerate(loaded):
                            if blk_w.n and ux + rad_w >= blk_w.ox and ux - rad_w <= blk_w.ox + 256.0 and uz + rad_w >= blk_w.oz and uz - rad_w <= blk_w.oz + 256.0:
                                tasks_by_tile[i_w].append((ux, uy, uz, rad_w))
                    for i_w, t_list in enumerate(tasks_by_tile):
                        if not t_list:
                            continue
                        blk_w = loaded[i_w][0]
                        bxi_w = _get_blk_rx0_idx(blk_w)
                        if not bxi_w:
                            continue
                        ord_xw, sx0_w, _, srz0_w, srz1_w, scy_w, _, max_ww = bxi_w
                        m_w_b = np.zeros(blk_w.n, dtype=bool)
                        for ux, uy, uz, rad_w in t_list:
                            lo_xw = int(np.searchsorted(sx0_w, ux - rad_w - max_ww, side="left"))
                            hi_xw = int(np.searchsorted(sx0_w, ux + rad_w, side="right"))
                            if lo_xw >= hi_xw:
                                continue
                            sub_w = np.flatnonzero(
                                (srz1_w[lo_xw:hi_xw] >= uz - rad_w) & (srz0_w[lo_xw:hi_xw] <= uz + rad_w)
                                & (np.abs(scy_w[lo_xw:hi_xw] - uy) <= rad_w)
                            )
                            if len(sub_w):
                                c_w = ord_xw[lo_xw + sub_w]
                                h_w = c_w[(np.abs(blk_w.cx[c_w] - ux) <= rad_w) & (np.abs(blk_w.cz[c_w] - uz) <= rad_w)]
                                if len(h_w):
                                    m_w_b[h_w] = True
                        if np.any(m_w_b):
                            o_w = int(off[i_w])
                            m_w_ok = m_w_b & wg_ok_mask[o_w:o_w + blk_w.n]
                            w_loc_i = np.flatnonzero(m_w_ok)
                            if len(w_loc_i):
                                wg_loc_by_tile[i_w] = w_loc_i
                                in_wg[o_w:o_w + blk_w.n] = m_w_ok
                    if N_rev > 0:
                        r_sl_wg = slice(N_poly, N_base)
                        in_wg[r_sl_wg] = (
                            (cx[r_sl_wg] >= wx_min) & (cx[r_sl_wg] <= wx_max)
                            & (cz[r_sl_wg] >= wz_min) & (cz[r_sl_wg] <= wz_max)
                            & (cy[r_sl_wg] >= wy_min) & (cy[r_sl_wg] <= wy_max)
                        )
                    touched_wg_tiles: set[int] = set()
                    for _, u_w, v_w, _ in raw_wg_tasks:
                        in_wg[u_w] = True
                        in_wg[v_w] = True
                        for end_w in (u_w, v_w):
                            if end_w < N_poly and wg_ok_mask[end_w]:
                                touched_wg_tiles.add(int(np.searchsorted(off[1:], end_w, side="right")))
                    for bi_ew in touched_wg_tiles:
                        o_ew, e_ew = int(off[bi_ew]), int(off[bi_ew + 1])
                        wg_loc_by_tile[bi_ew] = np.flatnonzero(in_wg[o_ew:e_ew] & wg_ok_mask[o_ew:e_ew])
                    wg_nodes = np.flatnonzero(in_wg & wg_ok_mask)
                    wg_remap = np.full(N, -1, dtype=np.int32)
                    wg_remap[wg_nodes] = np.arange(len(wg_nodes), dtype=np.int32)
                    ws_parts, wd_parts, ww_parts = [], [], []
                    for idx_a, (sa_t, da_t, wa_t) in enumerate(zip(adj_s, adj_d, adj_w)):
                        if not len(sa_t):
                            continue
                        if idx_a < len(tile_adj_s):
                            bi_tw = int(np.searchsorted(off[1:], int(sa_t[0]), side="right"))
                            w_loc_i = wg_loc_by_tile[bi_tw]
                            if w_loc_i is None:
                                continue
                            blk_w = loaded[bi_tw][0]
                            _, _, du_sw, dv_sw, dw_sw, u_ptr_w = _get_blk_dir_adj(blk_w, br)
                            o_tw = int(off[bi_tw])
                            blk_wg_map = wg_remap[o_tw:o_tw + blk_w.n]
                            if wa_t is dw_sw:
                                if len(w_loc_i) >= 0.30 * blk_w.n:
                                    ru_a = blk_wg_map[du_sw]
                                    rv_a = blk_wg_map[dv_sw]
                                    m_wg = (ru_a >= 0) & (rv_a >= 0)
                                    if np.any(m_wg):
                                        ws_parts.append(ru_a[m_wg]); wd_parts.append(rv_a[m_wg]); ww_parts.append(dw_sw[m_wg])
                                else:
                                    st_w = u_ptr_w[w_loc_i]
                                    cn_w = u_ptr_w[w_loc_i + 1] - st_w
                                    tot_w = int(cn_w.sum())
                                    if tot_w > 0:
                                        g_sw = np.repeat(np.cumsum(cn_w) - cn_w, cn_w)
                                        offs_w = np.repeat(st_w, cn_w) + (np.arange(tot_w, dtype=np.int64) - g_sw)
                                        ru_a = blk_wg_map[du_sw[offs_w]]
                                        rv_a = blk_wg_map[dv_sw[offs_w]]
                                        m_wg = rv_a >= 0
                                        if np.any(m_wg):
                                            ws_parts.append(ru_a[m_wg]); wd_parts.append(rv_a[m_wg]); ww_parts.append(dw_sw[offs_w[m_wg]])
                                continue
                        ru_a, rv_a = wg_remap[sa_t], wg_remap[da_t]
                        m_wg = (ru_a >= 0) & (rv_a >= 0)
                        if np.any(m_wg):
                            ws_parts.append(ru_a[m_wg]); wd_parts.append(rv_a[m_wg]); ww_parts.append(wa_t[m_wg])
                    if rev_int_tuple is not None:
                        ri_sw, ri_dw, ri_ww = rev_int_tuple
                        ru_a, rv_a = wg_remap[ri_sw], wg_remap[ri_dw]
                        m_wg = (ru_a >= 0) & (rv_a >= 0)
                        if np.any(m_wg):
                            ws_parts.append(ru_a[m_wg]); wd_parts.append(rv_a[m_wg]); ww_parts.append(ri_ww[m_wg])
                    if np.any(ms):
                        sm_u, sm_v, sm_w = fn_k[ms], tn_k[ms], lw[ms]
                        ru_s, rv_s = wg_remap[sm_u], wg_remap[sm_v]
                        m_wgs = (ru_s >= 0) & (rv_s >= 0)
                        if np.any(m_wgs):
                            ws_parts.append(ru_s[m_wgs]); wd_parts.append(rv_s[m_wgs]); ww_parts.append(sm_w[m_wgs])
                    if ws_parts:
                        wg_tot = sum(len(x) for x in ws_parts)
                        ws_sub = np.empty(wg_tot, dtype=np.int32)
                        wd_sub = np.empty(wg_tot, dtype=np.int32)
                        ww_sub = np.empty(wg_tot, dtype=np.float64)
                        wpos = 0
                        for cs_w, cd_w, cw_w in zip(ws_parts, wd_parts, ww_parts):
                            cn_w2 = len(cs_w)
                            wend = wpos + cn_w2
                            ws_sub[wpos:wend] = cs_w
                            wd_sub[wpos:wend] = cd_w
                            ww_sub[wpos:wend] = cw_w
                            wpos = wend
                        ww_sub += 1e-3
                        n_sub = len(wg_nodes)
                        WG_sub = csr_matrix((ww_sub, (ws_sub, wd_sub)), shape=(n_sub, n_sub))
                        for idx_rp, u_w, v_w, lim_w in raw_wg_tasks:
                            ru_w, rv_w = int(wg_remap[u_w]), int(wg_remap[v_w])
                            if ru_w < 0 or rv_w < 0:
                                continue
                            wd_d, wd_p = dijkstra(WG_sub, indices=ru_w, return_predecessors=True, limit=lim_w)
                            if np.isfinite(wd_d[rv_w]):
                                sub_p = [int(wg_nodes[rv_w])]
                                cur_rp = rv_w
                                while cur_rp != ru_w:
                                    cur_rp = int(wd_p[cur_rp])
                                    sub_p.append(int(wg_nodes[cur_rp]))
                                wg_sub_paths[idx_rp] = list(reversed(sub_p[:-1]))
                for idx_rp, (u, v) in enumerate(zip(raw_path[:-1], raw_path[1:])):
                    sp_ex = wg_sub_paths.get(idx_rp)
                    if sp_ex is not None:
                        exp_path.extend(sp_ex)
                        continue
                    exp_path.append(v)
                if wg_sub_paths:
                    def _is_pure_walk_edge(a_n: int, b_n: int) -> bool:
                        if (a_n, b_n) in custom_edge_map:
                            return False
                        li_e = _find_link(a_n, b_n)
                        if li_e is None:
                            return True
                        return types[ty_k[li_e]] in br.WALK_LIKE
                    exp_path = _erase_walk_cycles(exp_path, _is_pure_walk_edge)
                path = exp_path

                sa_xy = _clamp2(s_node, [a_er[0], a_er[2]])
                sb_xy = _clamp2(gbest, [b_er[0], b_er[2]])
                sa = [float(sa_xy[0]), float(cy[s_node]), float(sa_xy[1])]
                sb = [float(sb_xy[0]), float(cy[gbest]), float(sb_xy[1])]
                snap_start = math.hypot(sa[0] - a_er[0], sa[2] - a_er[2]) if buried_start_snap else math.dist(sa, a_er)
                snap_target = math.hypot(sb[0] - b_er[0], sb[2] - b_er[2]) if buried_goal_snap else math.dist(sb, b_er)
                max_ss = 15.5 if req.get("_snapStartCollar") else (7.0 if buried_start_snap else 3.2)
                max_st = 15.5 if req.get("_snapEntranceCollar") else 2.0
                if snap_start > max_ss and not buried_start_snap:
                    # R220r2 (Ticket 20261207-202436-88e8e056): Airborne starts inside a verified spiritspring
                    # column (e.g. y=797..805 above sy=790.4) legitimately sit >3.2m vertically from snapped ground/ledge.
                    _sp_col_ss = _match_torrent_spring_drop_zone(tile_world, float(a_er[0]), float(a_er[1]), float(a_er[2]))
                    if _sp_col_ss is not None:
                        _dv_ss_lim = min(20.0, max(5.5, float(_sp_col_ss["height"]) + 4.0))
                        if math.hypot(sa[0] - a_er[0], sa[2] - a_er[2]) <= 7.0 and abs(sa[1] - a_er[1]) <= _dv_ss_lim:
                            snap_start = math.hypot(sa[0] - a_er[0], sa[2] - a_er[2])
                            max_ss = max(max_ss, 7.0)
                if snap_start > max_ss or snap_target > max_st:
                    return None, len(sub_bids)

                out_er = [[sa[0], sa[1], sa[2]]]
                seg_kind = {}
                seg_src = {}
                run = [(np.array([sa[0], sa[2]]), np.array([sa[0], sa[2]]), sa[1])]

                def _ow_chord_hits_solid_wall(ax_w: float, ay_w: float, az_w: float, bx_w: float, by_w: float, bz_w: float) -> bool:
                    """R214 (Tickets 20261206-185458-c261df4a / 20261206-001943-fa7521a4): 0.25m dense solid-wall check
                    for overworld funnel/string-pull chords, catching sub-0.75m low-wall corner clips."""
                    sh_w = math.hypot(bx_w - ax_w, bz_w - az_w)
                    if sh_w < 0.08:
                        return False
                    ns_w = min(256, max(2, int(math.ceil(sh_w / 0.25))))
                    ts_w = np.linspace(0.0, 1.0, ns_w + 1)[1:-1]
                    if len(ts_w) == 0:
                        return False
                    xs_w = ax_w + (bx_w - ax_w) * ts_w
                    ys_w = ay_w + (by_w - ay_w) * ts_w
                    zs_w = az_w + (bz_w - az_w) * ts_w
                    tx0, tz0 = int(ax_w // 256.0), int(az_w // 256.0)
                    tx1, tz1 = int(bx_w // 256.0), int(bz_w // 256.0)
                    if tx0 == tx1 and tz0 == tz1:
                        blk_w = loaded_by_txz.get((tx0, tz0))
                        if blk_w is None:
                            return False
                        hw = _ow_points_hit_solid_wall(blk_w, xs_w, ys_w, zs_w, floor_tol=0.95, wall_lo=1.2, wall_hi=60.0)
                        if not np.any(hw):
                            return False
                        if N_rev > 0:
                            for hi_idx in np.flatnonzero(hw):
                                if _sample_ow_floor(float(xs_w[hi_idx]), float(ys_w[hi_idx]), float(zs_w[hi_idx]), up=0.95, down=0.95) is None:
                                    return True
                            return False
                        return True
                    tx_a = np.floor(xs_w / 256.0).astype(np.int32)
                    tz_a = np.floor(zs_w / 256.0).astype(np.int32)
                    for ux in np.unique(tx_a):
                        for uz in np.unique(tz_a):
                            m_t = (tx_a == ux) & (tz_a == uz)
                            if not np.any(m_t):
                                continue
                            blk_w = loaded_by_txz.get((int(ux), int(uz)))
                            if blk_w is None:
                                continue
                            hw = _ow_points_hit_solid_wall(blk_w, xs_w[m_t], ys_w[m_t], zs_w[m_t], floor_tol=0.95, wall_lo=1.2, wall_hi=60.0)
                            if np.any(hw):
                                if N_rev > 0:
                                    idx_t = np.flatnonzero(m_t)[hw]
                                    for hi_idx in idx_t:
                                        if _sample_ow_floor(float(xs_w[hi_idx]), float(ys_w[hi_idx]), float(zs_w[hi_idx]), up=0.95, down=0.95) is None:
                                            return True
                                else:
                                    return True
                    return False

                def _trace_ow_chord(ax_c: float, ay_c: float, az_c: float, bx_c: float, by_c: float, bz_c: float, is_final: bool):
                    sh_c = math.hypot(bx_c - ax_c, bz_c - az_c)
                    if sh_c <= 0.75:
                        if is_final:
                            return True, [], by_c
                        if _ow_chord_hits_solid_wall(ax_c, ay_c, az_c, bx_c, by_c, bz_c):
                            return False, [], by_c
                        fe_c = _sample_ow_floor(bx_c, by_c, bz_c, up=0.85, down=0.85)
                        if fe_c is None:
                            _blk_sc = loaded_by_txz.get((int(bx_c // 256.0), int(bz_c // 256.0)))
                            if _blk_sc is not None and _is_block3(_blk_sc):
                                return False, [], by_c
                        ye_c = float(fe_c) if (fe_c is not None and abs(float(fe_c) - by_c) <= 0.60) else by_c
                        return True, [], ye_c
                    ns_c = min(256, max(2, int(math.ceil(sh_c / 0.75))))
                    if abs(by_c - ay_c) > ns_c * 0.85 + 2.35:
                        return False, [], by_c
                    if ns_c >= 8:
                        ks_m = ns_c >> 1
                        tm_c = ks_m / float(ns_c)
                        lo_m = max(ay_c - ks_m * 0.85, by_c - (ns_c - ks_m) * 0.85 - 2.35)
                        hi_m = min(ay_c + ks_m * 0.85, by_c + (ns_c - ks_m) * 0.85 + 2.35)
                        if lo_m > hi_m:
                            return False, [], by_c
                        hm_r = 0.5 * (hi_m - lo_m) + 0.15
                        if _sample_ow_floor(ax_c + (bx_c - ax_c) * tm_c, 0.5 * (lo_m + hi_m), az_c + (bz_c - az_c) * tm_c, up=hm_r, down=hm_r) is None:
                            return False, [], by_c
                    subs_c = []
                    yt_c = ay_c
                    for ks_c in range(1, ns_c):
                        ts_c = ks_c / float(ns_c)
                        xs_c = ax_c + (bx_c - ax_c) * ts_c
                        zs_c = az_c + (bz_c - az_c) * ts_c
                        yl_c = ay_c + (by_c - ay_c) * ts_c
                        yf_c = _sample_ow_floor(xs_c, yt_c, zs_c, up=0.95, down=0.95)
                        if yf_c is None:
                            yf_c = _sample_ow_floor(xs_c, yl_c, zs_c, up=1.1, down=1.1)
                        if yf_c is None or abs(float(yf_c) - yt_c) > 0.85:
                            return False, [], by_c
                        yt_c = float(yf_c)
                        subs_c.append((xs_c, yt_c, zs_c))
                    fe_c = _sample_ow_floor(bx_c, yt_c, bz_c, up=1.0, down=1.0)
                    if fe_c is None or abs(float(fe_c) - yt_c) > 0.95:
                        if is_final and abs(by_c - yt_c) <= 1.35:
                            if not _ow_chord_hits_solid_wall(ax_c, ay_c, az_c, bx_c, by_c, bz_c):
                                return True, subs_c, by_c
                        return False, [], by_c
                    if not is_final and abs(float(fe_c) - by_c) > 1.35:
                        return False, [], by_c
                    ye_c = by_c if (is_final and abs(by_c - float(fe_c)) <= 1.35) else float(fe_c)
                    # Dense 0.25m solid-wall check across each sub-segment so thin pillars/ruin walls cannot be straddled
                    px_chk, py_chk, pz_chk = ax_c, ay_c, az_c
                    for sx_c, sy_c, sz_c in subs_c:
                        if _ow_chord_hits_solid_wall(px_chk, py_chk, pz_chk, sx_c, sy_c, sz_c):
                            return False, [], by_c
                        px_chk, py_chk, pz_chk = sx_c, sy_c, sz_c
                    if _ow_chord_hits_solid_wall(px_chk, py_chk, pz_chk, bx_c, ye_c, bz_c):
                        return False, [], by_c
                    return True, subs_c, ye_c

                def _flush(end2, endy, *, preserve_exact_end=False):
                    run.append((end2, end2, endy))
                    pts_f = br.funnel(run)
                    if len(pts_f) < 2:
                        return
                    y_init = float(out_er[-1][1]) if out_er else float(pts_f[0][1])
                    # Check both door/fieldblock clearance AND continuous 3D floor support along funnel chords
                    need_portal_fallback = False
                    yc_chk = y_init
                    nf_chk = len(pts_f)
                    for k_f in range(nf_chk - 1):
                        ax_k, az_k = float(pts_f[k_f][0][0]), float(pts_f[k_f][0][1])
                        bx_k, bz_k = float(pts_f[k_f + 1][0][0]), float(pts_f[k_f + 1][0][1])
                        by_k = float(pts_f[k_f + 1][1])
                        if near_ow_doors and not _seg_er_clear(ax_k, yc_chk, az_k, bx_k, by_k, bz_k):
                            need_portal_fallback = True
                            break
                        ok_k, _, ye_k = _trace_ow_chord(ax_k, yc_chk, az_k, bx_k, by_k, bz_k, preserve_exact_end and (k_f == nf_chk - 2))
                        if not ok_k:
                            need_portal_fallback = True
                            break
                        yc_chk = ye_k

                    if need_portal_fallback and len(run) > 2:
                        wp_list = [(np.asarray(run[0][0], float), y_init)]
                        n_run_f = len(run)
                        for idx_r, (l_r, r_r, y_r) in enumerate(run[1:-1], start=1):
                            px_prev, pz_prev = float(wp_list[-1][0][0]), float(wp_list[-1][0][1])
                            py_prev = wp_list[-1][1]
                            seg_r = r_r - l_r
                            seg_len2 = float(seg_r[0] * seg_r[0] + seg_r[1] * seg_r[1])
                            frac_cands = []
                            if seg_len2 > 0.12:
                                lk_i = min(n_run_f - 1, idx_r + 10)
                                p_ah = 0.5 * (run[lk_i][0] + run[lk_i][1])
                                dx_pa = float(p_ah[0]) - px_prev
                                dz_pa = float(p_ah[1]) - pz_prev
                                det_pa = dx_pa * float(seg_r[1]) - dz_pa * float(seg_r[0])
                                if abs(det_pa) > 1e-6:
                                    dlx = float(l_r[0]) - px_prev
                                    dlz = float(l_r[1]) - pz_prev
                                    t_line = (dlz * dx_pa - dlx * dz_pa) / det_pa
                                    t_line = min(0.98, max(0.02, t_line))
                                    frac_cands.append(t_line)
                                t_proj = ((px_prev - float(l_r[0])) * float(seg_r[0]) + (pz_prev - float(l_r[1])) * float(seg_r[1])) / seg_len2
                                t_proj = min(0.98, max(0.02, t_proj))
                                if not frac_cands or abs(t_proj - frac_cands[0]) > 0.03:
                                    frac_cands.append(t_proj)
                            for fb_f in (0.5, 0.25, 0.75, 0.1, 0.9):
                                if all(abs(fb_f - fc) > 0.03 for fc in frac_cands):
                                    frac_cands.append(fb_f)
                            best_tp = 0.5 * (l_r + r_r)
                            best_ty = float(y_r)
                            _fb_walk_tp = None
                            for frac_p in frac_cands:
                                cand_tp = l_r + seg_r * frac_p
                                fy_tp = _sample_ow_floor(float(cand_tp[0]), float(y_r), float(cand_tp[1]), up=0.95, down=0.95)
                                if fy_tp is not None and _fb_walk_tp is None:
                                    _fb_walk_tp = (cand_tp, float(fy_tp))
                                cy_tp = float(fy_tp) if fy_tp is not None else float(y_r)
                                if (not near_ow_doors or _seg_er_clear(px_prev, py_prev, pz_prev, cand_tp[0], cy_tp, cand_tp[1])):
                                    ok_p, _, ye_p = _trace_ow_chord(px_prev, py_prev, pz_prev, float(cand_tp[0]), cy_tp, float(cand_tp[1]), False)
                                    if ok_p:
                                        best_tp = cand_tp
                                        best_ty = ye_p
                                        _fb_walk_tp = None
                                        break
                            if _fb_walk_tp is not None:
                                best_tp, best_ty = _fb_walk_tp
                            wp_list.append((np.asarray(best_tp, float), best_ty))
                        wp_list.append((np.asarray(end2, float), float(endy)))
                        # Greedy 3D-floor-verified & door-clear string-pulling (physical-distance + step lookahead)
                        sp_pts = [wp_list[0]]
                        cur_wp = 0
                        cur_wy = wp_list[0][1]
                        while cur_wp < len(wp_list) - 1:
                            nxt_wp = cur_wp + 1
                            nxt_wy = wp_list[nxt_wp][1]
                            cur_wx, cur_wz = float(wp_list[cur_wp][0][0]), float(wp_list[cur_wp][0][1])
                            hi_j = min(len(wp_list) - 1, cur_wp + 36)
                            max_hi_j = min(len(wp_list) - 1, cur_wp + 128)
                            while hi_j < max_hi_j and math.hypot(float(wp_list[hi_j][0][0]) - cur_wx, float(wp_list[hi_j][0][1]) - cur_wz) < 24.0:
                                hi_j += 1
                            for j_wp in range(hi_j, cur_wp + 1, -1):
                                ax_w, az_w = float(wp_list[cur_wp][0][0]), float(wp_list[cur_wp][0][1])
                                bx_w, bz_w = float(wp_list[j_wp][0][0]), float(wp_list[j_wp][0][1])
                                by_w = float(wp_list[j_wp][1])
                                if near_ow_doors and not _seg_er_clear(ax_w, cur_wy, az_w, bx_w, by_w, bz_w):
                                    continue
                                ok_w, _, ye_w = _trace_ow_chord(ax_w, cur_wy, az_w, bx_w, by_w, bz_w, preserve_exact_end and (j_wp == len(wp_list) - 1))
                                if ok_w:
                                    nxt_wp = j_wp
                                    nxt_wy = ye_w
                                    break
                            if nxt_wp == hi_j and hi_j < len(wp_list) - 1:
                                for step_j in range(hi_j + 12, len(wp_list) + 11, 12):
                                    j_ext = min(len(wp_list) - 1, step_j)
                                    ax_w, az_w = float(wp_list[cur_wp][0][0]), float(wp_list[cur_wp][0][1])
                                    bx_w, bz_w = float(wp_list[j_ext][0][0]), float(wp_list[j_ext][0][1])
                                    by_w = float(wp_list[j_ext][1])
                                    if near_ow_doors and not _seg_er_clear(ax_w, cur_wy, az_w, bx_w, by_w, bz_w):
                                        break
                                    ok_w, _, ye_w = _trace_ow_chord(ax_w, cur_wy, az_w, bx_w, by_w, bz_w, preserve_exact_end and (j_ext == len(wp_list) - 1))
                                    if not ok_w:
                                        break
                                    nxt_wp = j_ext
                                    nxt_wy = ye_w
                                    if j_ext == len(wp_list) - 1:
                                        break
                            a2_w, ay_w = wp_list[cur_wp][0], cur_wy
                            b2_w, by_w = wp_list[nxt_wp][0], wp_list[nxt_wp][1]
                            if near_ow_doors and not _seg_er_clear(a2_w[0], ay_w, a2_w[1], b2_w[0], by_w, b2_w[1]):
                                for d_obs in near_ow_doors:
                                    pa_3 = [float(a2_w[0]) - 128.0, ay_w, float(a2_w[1]) - 128.0]
                                    pb_3 = [float(b2_w[0]) - 128.0, by_w, float(b2_w[1]) - 128.0]
                                    if not (crosses_door(pa_3, pb_3, d_obs) or crosses_door(pb_3, pa_3, d_obs)):
                                        continue
                                    dp_x, dp_z = float(d_obs["position"][0]) + 128.0, float(d_obs["position"][2]) + 128.0
                                    yaw_o = math.radians(float(d_obs.get("yaw", 0.0)))
                                    tx_o, tz_o = math.cos(yaw_o), -math.sin(yaw_o)
                                    off_lat = float(d_obs.get("halfWidth", 1.0)) + 0.55
                                    best_byp = None
                                    best_byp_len = 1e9
                                    for sgn_o in (-1.0, 1.0):
                                        bx_o = dp_x + sgn_o * off_lat * tx_o
                                        bz_o = dp_z + sgn_o * off_lat * tz_o
                                        fy_o = _sample_ow_floor(bx_o, 0.5 * (ay_w + by_w), bz_o, up=1.1, down=1.1)
                                        if fy_o is None:
                                            continue
                                        if _seg_er_clear(a2_w[0], ay_w, a2_w[1], bx_o, fy_o, bz_o) and _seg_er_clear(bx_o, fy_o, bz_o, b2_w[0], by_w, b2_w[1]):
                                            bl_o = math.hypot(bx_o - a2_w[0], bz_o - a2_w[1]) + math.hypot(b2_w[0] - bx_o, b2_w[1] - bz_o)
                                            if bl_o < best_byp_len:
                                                best_byp_len = bl_o
                                                best_byp = (np.array([bx_o, bz_o], float), float(fy_o))
                                    if best_byp is not None:
                                        sp_pts.append(best_byp)
                                    break
                            sp_pts.append((wp_list[nxt_wp][0], nxt_wy))
                            cur_wp = nxt_wp
                            cur_wy = nxt_wy
                        pts_f = sp_pts

                    x0, z0 = float(pts_f[0][0][0]), float(pts_f[0][0][1])
                    y_cur = y_init
                    n_f = len(pts_f)
                    for idx_f, ((x1_r, z1_r), y1_r) in enumerate(pts_f[1:], 1):
                        x1, z1, y1 = float(x1_r), float(z1_r), float(y1_r)
                        is_final_goal = preserve_exact_end and (idx_f == n_f - 1)
                        ok_all, sub_samples, y_end = _trace_ow_chord(x0, y_cur, z0, x1, y1, z1, is_final_goal)
                        if ok_all and sub_samples:
                            ax, ay, az = x0, y_cur, z0
                            for xs, ys, zs in sub_samples:
                                d_tot = math.hypot(x1 - ax, z1 - az)
                                t_rem = (math.hypot(xs - ax, zs - az) / d_tot) if d_tot > 1e-6 else 0.0
                                y_chord = ay + (y_end - ay) * t_rem
                                if abs(ys - y_chord) >= 0.04 or math.hypot(xs - ax, zs - az) >= 5.0:
                                    out_er.append([xs, ys, zs])
                                    ax, ay, az = xs, ys, zs
                        elif not ok_all and not is_final_goal:
                            f_end = _sample_ow_floor(x1, y1, z1, up=1.0, down=1.0)
                            y_end = float(f_end) if (f_end is not None and abs(float(f_end) - y1) <= 0.75) else y1
                        out_er.append([x1, y_end, z1])
                        y_cur = y_end
                        x0, z0 = x1, z1

                tr_at = st["tr_at"]
                supplemental = any(N_poly <= node < N_base for node in path)
                seg_custom_meta: dict[int, dict] = {}
                for u, v in zip(path[:-1], path[1:]):
                    cur_k = custom_edge_map.get((u, v))
                    if cur_k is not None:
                        supplemental = True
                        cl_k = cur_links[cur_k]
                        A2_c = np.array([cl_k["pts_er"][0][0], cl_k["pts_er"][0][2]], float)
                        _flush(A2_c, float(cl_k["pts_er"][0][1]))
                        if math.dist(out_er[-1], cl_k["pts_er"][0]) > 0.02:
                            out_er.append([float(x) for x in cl_k["pts_er"][0]])
                        k0_c = len(out_er) - 1
                        for p_mid in cl_k["pts_er"][1:]:
                            out_er.append([float(x) for x in p_mid])
                        lid_c = cl_k["id"]
                        for s_idx, sk_c in enumerate(cl_k["seg_kinds"]):
                            k_seg = k0_c + s_idx
                            if k_seg >= len(out_er) - 1 or sk_c in (None, "", "walk"):
                                continue
                            seg_kind[k_seg] = sk_c
                            seg_src[k_seg] = lid_c
                            act_id_c = (
                                cl_k["seg_ids"][s_idx]
                                if (cl_k["seg_ids"] and s_idx < len(cl_k["seg_ids"]))
                                else (f"{lid_c}:{s_idx}" if cl_k["has_pts"] else lid_c)
                            )
                            m_c = {
                                "id": act_id_c,
                                "kind": sk_c,
                                "source": lid_c,
                                "ruleId": "",
                                "nonRule": bool(cl_k["is_curated"]),
                            }
                            if cl_k.get("interaction"):
                                m_c["interaction"] = cl_k["interaction"]
                            if cl_k.get("instruction"):
                                m_c["instruction"] = cl_k["instruction"]
                            if cl_k.get("difficulty"):
                                m_c["difficulty"] = cl_k["difficulty"]
                            if cl_k.get("scriptedFall"):
                                m_c["scriptedFall"] = True
                            if cl_k.get("nativeEdgeId"):
                                m_c["nativeEdgeId"] = cl_k["nativeEdgeId"]
                            if cl_k.get("transport"):
                                m_c["transport"] = cl_k["transport"]
                                m_c["transportState"] = cl_k.get("transportState", "unknown")
                                m_c["boardingState"] = cl_k.get("boardingState", "a")
                                m_c["points"] = list(cl_k["pts_w"])
                                m_c["twoWayCall"] = bool(cl_k.get("twoWayCall", False))
                                m_c["operatorControlled"] = bool(cl_k.get("operatorControlled", False))
                                if cl_k.get("instruction"):
                                    m_c["operation"] = cl_k["instruction"]
                            if cl_k.get("liftId"):
                                m_c["liftId"] = cl_k["liftId"]
                            seg_custom_meta[k_seg] = m_c
                        B2_c = np.array([cl_k["pts_er"][-1][0], cl_k["pts_er"][-1][2]], float)
                        run[:] = [(B2_c, B2_c, float(cl_k["pts_er"][-1][1]))]
                        continue

                    pr = _portal(u, v) if (u < N_base and v < N_base) else None
                    li_k = _find_link(u, v)
                    if li_k is not None and pr is not None and (types[ty_k[li_k]] in br.WALK_LIKE or abs(cy[u] - cy[v]) <= 0.6):
                        li_k = None
                    if li_k is None and pr is not None:
                        c_pt = np.array([cx[u], cz[u]])
                        d_v = np.array([cx[v], cz[v]]) - c_pt
                        p_pt, q_pt = pr
                        ym = float((cy[u] + cy[v]) / 2.0)
                        left, right = (p_pt, q_pt) if d_v[0] * (p_pt[1] - q_pt[1]) - d_v[1] * (p_pt[0] - q_pt[0]) > 0 else (q_pt, p_pt)
                        run.append((left, right, ym))
                    elif li_k is not None:
                        orig_j = int(orig_idx_k[li_k])
                        ax_j, ay_j, az_j = float(ax_k[li_k]), float(ay_k[li_k]), float(az_k[li_k])
                        bx_j, by_j, bz_j = float(bx_k[li_k]), float(by_k[li_k]), float(bz_k[li_k])
                        A2 = np.array([ax_j, az_j], float)
                        B2 = np.array([bx_j, bz_j], float)
                        Au = _clamp2(u, A2)
                        _flush(Au, float(cy[u]))
                        if float(np.hypot(*(Au - A2))) > 0.05:
                            out_er.append([ax_j, ay_j, az_j])
                        k0 = len(out_er) - 1
                        for vx, vy, vz in vias.get(orig_j, ()):
                            out_er.append([float(vx), float(vy), float(vz)])
                        out_er.append([bx_j, by_j, bz_j])
                        lt = types[ty_k[li_k]]
                        if lt.startswith(("field_", "y_")):
                            supplemental = True
                        rs_k = br.RS_KIND.get(lt)
                        if lt == "torrent_spring_drop":
                            rs_k = "spring"
                        elif rs_k == "lift":
                            rs_k = "lift_a" if by_j >= ay_j else "lift_b"
                        ka = (round(ax_j, 1), round(ay_j, 1), round(az_j, 1))
                        kb = (round(bx_j, 1), round(by_j, 1), round(bz_j, 1))
                        tid = tr_at.get((ka, kb))
                        src_name = tid[0] if tid else f"ernav:ow:{orig_j}"
                        if rs_k:
                            is_baked_sp = (not src_name) or str(src_name).startswith(("baked:", "ernav:"))
                            act_id_sp = f"ernav.{tile_world}.{str(src_name).replace(':', '.')}" if is_baked_sp else str(src_name)
                            sp_ok_emit, sp_zone_emit = (
                                _torrent_spring_drop_allowed(tile_world, bx_j, by_j, bz_j, open_flags)
                                if lt == "torrent_spring_drop"
                                else (False, None)
                            )
                            if lt == "torrent_spring_drop" and not sp_ok_emit:
                                rs_k = "drop"
                            for k_seg in range(k0, len(out_er) - 1):
                                seg_kind[k_seg] = rs_k
                                seg_src[k_seg] = src_name
                                if lt == "torrent_spring_drop" and sp_ok_emit and sp_zone_emit is not None:
                                    sp_meta = {
                                        "id": act_id_sp,
                                        "kind": "spring",
                                        "edgeType": "torrent_spring_drop",
                                        "protectedFall": True,
                                        "requiresTorrent": True,
                                        "springSourceId": sp_zone_emit["sourceId"],
                                        "springKind": sp_zone_emit["kind"],
                                        "instruction": "骑上托雷特跳入灵魂气流安全下落（免坠落伤害）。",
                                        "source": src_name or "ernav_baked",
                                        "ruleId": "ernav.format2.corridor" if is_baked_sp else "",
                                        "nonRule": False,
                                    }
                                    if sp_zone_emit["unlockFlag"]:
                                        sp_meta["unlockFlag"] = sp_zone_emit["unlockFlag"]
                                    seg_custom_meta[k_seg] = sp_meta
                                elif lt in ("spiritspring", "y_spring"):
                                    seg_custom_meta[k_seg] = {
                                        "id": act_id_sp,
                                        "kind": "spring",
                                        "edgeType": lt,
                                        "requiresTorrent": True,
                                        "instruction": "骑上托雷特使用灵魂气流跳跃。",
                                        "source": src_name or "ernav_baked",
                                        "ruleId": "ernav.format2.corridor" if is_baked_sp else "",
                                        "nonRule": False,
                                    }
                        Bv = _clamp2(v, B2)
                        if float(np.hypot(*(Bv - B2))) > 0.05:
                            out_er.append([float(Bv[0]), float(cy[v]), float(Bv[1])])
                            run[:] = [(Bv, Bv, float(cy[v]))]
                        else:
                            run[:] = [(B2, B2, by_j)]
                    else:
                        C_v = np.array([cx[v], cz[v]])
                        _flush(C_v, float(cy[v]))
                        run[:] = [(C_v, C_v, float(cy[v]))]
                _flush(np.array([sb[0], sb[2]]), sb[1], preserve_exact_end=True)

                pts_rs = []
                kinds_rs = []
                srcs_rs = []
                custom_rs = []
                for idx_p, p_er in enumerate(out_er):
                    p_rs = [round(p_er[0] - 128.0, 3), round(p_er[1], 3), round(p_er[2] - 128.0, 3)]
                    if pts_rs and math.dist(pts_rs[-1], p_rs) < 0.005:
                        continue
                    if pts_rs:
                        kinds_rs.append(seg_kind.get(idx_p - 1, "walk"))
                        srcs_rs.append(seg_src.get(idx_p - 1))
                        custom_rs.append(seg_custom_meta.get(idx_p - 1))
                    pts_rs.append(p_rs)

                # Exact terminal convergence when within safe <=1.98m horizontal & <=1.2m vertical and door-clear
                if use_curated_fusion and pts_rs and math.dist(pts_rs[-1], target_w) > 0.01:
                    dh_end = math.hypot(pts_rs[-1][0] - target_w[0], pts_rs[-1][2] - target_w[2])
                    dv_end = abs(pts_rs[-1][1] - target_w[1])
                    t_rs = [round(float(target_w[0]), 3), round(float(target_w[1]), 3), round(float(target_w[2]), 3)]
                    if dh_end <= 1.98 and dv_end <= 1.20 and not any(crosses_door(pts_rs[-1], t_rs, d) for d in goal_chk_doors):
                        pts_rs.append(t_rs)
                        kinds_rs.append("walk")
                        srcs_rs.append(None)
                        custom_rs.append(None)

                # Thread un-emitted curated micro-walk_gap seams (<=1.8m) when the smoothed walk passes right over them in the forward direction
                if use_curated_fusion and M_cur > 0 and len(pts_rs) >= 2:
                    emitted_ow_srcs = {s for s in srcs_rs if s}
                    for cl in cur_links:
                        if not cl["is_curated"] or cl["id"] in emitted_ow_srcs:
                            continue
                        if any(k != "walk_gap" for k in cl["seg_kinds"]) or len(cl["pts_w"]) != 2:
                            continue
                        p0_c, p1_c = cl["pts_w"][0], cl["pts_w"][1]
                        if math.dist(p0_c, p1_c) > 1.85:
                            continue
                        dir_xz = (p1_c[0] - p0_c[0], p1_c[2] - p0_c[2])
                        best_i, best_d = -1, 999.0
                        for idx_w, k_w in enumerate(kinds_rs):
                            if k_w != "walk" or idx_w + 1 >= len(pts_rs):
                                continue
                            pa_w, pb_w = pts_rs[idx_w], pts_rs[idx_w + 1]
                            seg_xz = (pb_w[0] - pa_w[0], pb_w[2] - pa_w[2])
                            if seg_xz[0] * dir_xz[0] + seg_xz[1] * dir_xz[1] <= 0.0:
                                continue
                            den_s = seg_xz[0] ** 2 + seg_xz[1] ** 2
                            t_proj = max(0.0, min(1.0, ((p0_c[0] - pa_w[0]) * seg_xz[0] + (p0_c[2] - pa_w[2]) * seg_xz[1]) / max(den_s, 1e-9)))
                            qx = pa_w[0] + seg_xz[0] * t_proj
                            qy = pa_w[1] + (pb_w[1] - pa_w[1]) * t_proj
                            qz = pa_w[2] + seg_xz[1] * t_proj
                            dh_q = math.hypot(qx - p0_c[0], qz - p0_c[2])
                            dv_q = abs(qy - p0_c[1])
                            if dh_q <= 2.6 and dv_q <= 1.1 and dh_q < best_d:
                                if not any(crosses_door(pa_w, p0_c, d) or crosses_door(p1_c, pb_w, d) for d in near_ow_doors):
                                    best_d, best_i = dh_q, idx_w
                        if best_i >= 0:
                            lid_sp = cl["id"]
                            act_id_sp = cl["seg_ids"][0] if cl["seg_ids"] else (f"{lid_sp}:0" if cl["has_pts"] else lid_sp)
                            m_sp = {"id": act_id_sp, "kind": "walk_gap", "source": lid_sp, "ruleId": "", "nonRule": True}
                            if cl.get("instruction"):
                                m_sp["instruction"] = cl["instruction"]
                            pts_rs[best_i + 1:best_i + 1] = [[round(v, 3) for v in p0_c], [round(v, 3) for v in p1_c]]
                            kinds_rs[best_i:best_i + 1] = ["walk", "walk_gap", "walk"]
                            srcs_rs[best_i:best_i + 1] = [None, lid_sp, None]
                            custom_rs[best_i:best_i + 1] = [None, m_sp, None]
                            emitted_ow_srcs.add(lid_sp)
                            supplemental = True

                if len(pts_rs) < 2:
                    return None, len(sub_bids)

                eff_reg = ernav_region
                if not eff_reg:
                    reg_map = load_regions()
                    t_lookup = reg_map["tile_m61_to_region"] if tile_world == "m61" else reg_map["tile_to_region"]
                    a_lookup = reg_map["all_m61_tile_titles"] if tile_world == "m61" else reg_map["all_tile_titles"]
                    eff_reg = (t_lookup.get(st_tile) or {}).get("title") or a_lookup.get(st_tile)

                actions = []
                for idx_s, kind_s in enumerate(kinds_rs):
                    if kind_s in (None, "", "walk") or idx_s + 1 >= len(pts_rs):
                        continue
                    cm = custom_rs[idx_s] if idx_s < len(custom_rs) else None
                    if cm is not None:
                        act_d = dict(cm)
                        act_d["from"] = [float(v) for v in pts_rs[idx_s]]
                        act_d["to"] = [float(v) for v in pts_rs[idx_s + 1]]
                        actions.append(act_d)
                    else:
                        src_s = srcs_rs[idx_s] if idx_s < len(srcs_rs) else None
                        src_str = str(src_s) if src_s else ""
                        is_baked = (not src_str) or src_str.startswith(("baked:", "ernav:"))
                        act_id = f"ernav.{tile_world}.{src_str.replace(':', '.')}" if is_baked else src_str
                        actions.append({
                            "id": act_id,
                            "kind": kind_s,
                            "from": [float(v) for v in pts_rs[idx_s]],
                            "to": [float(v) for v in pts_rs[idx_s + 1]],
                            "source": src_str or "ernav_baked",
                            "ruleId": "ernav.format2.corridor" if is_baked else "",
                            "nonRule": False,
                        })

                eff_target_w = list(pts_rs[-1]) if ((req.get("_snapEntranceCollar") or buried_goal_snap) and math.dist(pts_rs[-1], target_w) > 1.98) else target_w
                elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
                poly_len = round(sum(math.dist(a, b) for a, b in zip(pts_rs, pts_rs[1:])), 3)
                metrics = {
                    "graphCostMeters": round(float(dist[gbest]), 3),
                    "polylineMeters": poly_len,
                    "endError": round(math.dist(pts_rs[-1], eff_target_w), 4),
                    "snapStart": round(snap_start, 3),
                    "corridorTiles": len(loaded),
                }
                out = _finalize_ernav_route(
                    req,
                    expected_world,
                    eff_target_w,
                    pts_rs,
                    actions,
                    engine_tag=engine_tag,
                    elapsed_ms=elapsed_ms,
                    metrics=metrics,
                    ernav_region=eff_reg,
                    rescued_from=rescued_from,
                    check_doors=(preview_open_door_ids is None),
                )
                if out is not None:
                    _record_route_geometry(out, "supplemented" if supplemental else "baked")
                    if eff_target_w is not target_w:
                        out["finalTarget"] = [float(v) for v in target_w]
                    raw_doors_full = rs.project_doors(req_for_doors, expected_world, {})
                    if est.crosses_any_active_entry_fog(pts_rs, raw_doors_full, crosses_door):
                        out["_crossedEntryFog"] = True
                    if live_snapped_w is not None:
                        out["_liveSnapped"] = list(live_snapped_w)
                    return out, len(sub_bids)
                # If rejected by a closed door / fieldblock, ban the closest raw_path edge(s) and retry
                if preview_open_door_ids is None and near_ow_doors and attempt_i < 3 and len(raw_path) >= 2:
                    newly_banned = 0
                    for pa_p, pb_p in zip(pts_rs, pts_rs[1:]):
                        hit_doors = [d_x for d_x in near_ow_doors if crosses_door(pa_p, pb_p, d_x)]
                        if not hit_doors:
                            continue
                        dp_c = hit_doors[0]["position"]
                        best_rp = min(
                            zip(raw_path[:-1], raw_path[1:]),
                            key=lambda uv: math.hypot(0.5 * (cx[uv[0]] + cx[uv[1]]) - 128.0 - dp_c[0], 0.5 * (cz[uv[0]] + cz[uv[1]]) - 128.0 - dp_c[2]),
                        )
                        if best_rp not in banned_uv:
                            banned_uv.add(best_rp)
                            newly_banned += 1
                    if newly_banned > 0:
                        continue
                return None, len(sub_bids)
            return None, len(sub_bids)

        out_res = None
        n_tiles_used = 0
        straight_d = math.dist(start_w, target_w)
        # R213 (Ticket 20261206-163305-6ff27eb5): fast tight-bbox pass (1-4 tiles) for short local
        # overworld queries before loading the full 3x3 (9-tile) corridor; falls back if disconnected
        # or if the local route looks detoured around a tile edge.
        if tile_span <= 1 and straight_d <= 160.0 and not req.get("_collarProbe"):
            fast_res, fast_tiles = _plan_with_half_width(0)
            if fast_res is not None and fast_res.get("state") == "ready" and len(fast_res.get("points") or ()) >= 2:
                fpts = fast_res["points"]
                flen = sum(math.dist(fpts[i], fpts[i + 1]) for i in range(len(fpts) - 1))
                if flen <= max(180.0, 3.0 * straight_d + 45.0):
                    out_res, n_tiles_used = fast_res, fast_tiles
        if out_res is None:
            out_res, n_tiles_used = _plan_with_half_width(2)
        if (
            out_res is None
            and _LAST_FAIL_STATE != "endpoint_off_navmesh"
            and not req.get("_collarProbe")
            and req.get("regionalMargin") != 1
            and tile_span <= 8
            and n_tiles_used <= 28
        ):
            out_res, n_tiles_used = _plan_with_half_width(3)
        if (
            out_res is None
            and _LAST_FAIL_STATE != "endpoint_off_navmesh"
            and not req.get("_collarProbe")
            and req.get("regionalMargin") != 1
            and tile_span <= 6
            and n_tiles_used <= 38
        ):
            out_res, _ = _plan_with_half_width(4)
        return out_res
    except MemoryError:
        raise
    except Exception as _ex:
        if _ex.__class__.__name__ in ("Superseded", "DeadlineExceeded"):
            raise
        return None


def _erase_walk_cycles(seq: list[int], is_walk_edge) -> list[int]:
    """Erase repeated-node cycles whose interior edges are all pure walkable steps.

    R204 (ticket 20261205-153429-bb943b3d): walk_gap expansion (`wg_sub_paths`) can
    revisit a polygon already present in `raw_path`, producing reversed portal pairs
    (`u -> v -> u -> v`) that force `br.funnel` into 180-degree hairpins.
    """
    if len(seq) < 3:
        return list(seq)
    out: list[int] = [int(seq[0])]
    pos: dict[int, int] = {int(seq[0]): 0}
    for nxt_raw in seq[1:]:
        nxt = int(nxt_raw)
        prev_idx = pos.get(nxt)
        if prev_idx is not None:
            pure = True
            for k in range(prev_idx, len(out)):
                a = out[k]
                b = out[k + 1] if (k + 1) < len(out) else nxt
                if not is_walk_edge(a, b):
                    pure = False
                    break
            if pure:
                for removed in out[prev_idx + 1:]:
                    if pos.get(removed) is not None and pos[removed] > prev_idx:
                        del pos[removed]
                del out[prev_idx + 1:]
                continue
        pos[nxt] = len(out)
        out.append(nxt)
    return out


def _is_raw_pickup_off_native_mesh(tmap: str, target_loc) -> bool:
    """Return True iff target_loc has no baked Format-2 floor or native navmesh triangle within (1.5m H, 2.2m V)."""
    try:
        import route_server as rs
        p = np.asarray(target_loc, dtype=np.float64)
        px, py, pz = float(p[0]), float(p[1]), float(p[2])
        if not tmap.startswith(("m60_", "m61_")):
            mesh = _get_dungeon_mesh(tmap)
            if mesh is not None and int(mesh.block.resolve_many(np.asarray([[px, py, pz]]) + mesh.offset, r=1.5, up=2.2, down=2.2)[0]) >= 0:
                return False
        else:
            tw_k = "m61" if tmap.startswith("m61_") else "m60"
            st_ow = _load_overworld_static(tw_k)
            if st_ow is not None:
                _, pw = _normalize_world(tmap, [px, py, pz])
                per = [pw[0] + 128.0, pw[1], pw[2] + 128.0]
                bid_q = f"t{int(math.floor(per[0] / 256.0))}_{int(math.floor(per[2] / 256.0))}"
                bo = _get_ow_block(bid_q, st_ow)
                if bo is not None:
                    b_i, _ = _resolve_on_blocks([bo], [per], r=1.5, up=2.2, down=2.2, min_cells=1)
                    if b_i[0] >= 0:
                        return False
        import slim_formats as _sf
        nav_dir = _GUIDES_DIR.parent / "navmesh"
        nm_fp = _sf.resolve_navmesh_file(nav_dir / f"{tmap}.json")
        if nm_fp is None:
            return True
        doc = _sf.load_navmesh_doc(nm_fp) if nm_fp.suffix.lower() != ".json" else rs._json_cached(nm_fp)
        verts = np.asarray(doc.get("vertices") or (), dtype=np.float64)
        polys = doc.get("polygons") or ()
        if not len(verts) or not polys:
            return True
        v_near = (
            (verts[:, 0] >= px - 8.0) & (verts[:, 0] <= px + 8.0)
            & (verts[:, 1] >= py - 6.0) & (verts[:, 1] <= py + 6.0)
            & (verts[:, 2] >= pz - 8.0) & (verts[:, 2] <= pz + 8.0)
        )
        if not np.any(v_near):
            return True
        near_vids = set(np.flatnonzero(v_near).tolist())
        for poly in polys:
            if len(poly) < 3 or not any(vi in near_vids for vi in poly):
                continue
            pv = verts[poly]
            for k in range(1, len(pv) - 1):
                q = rs.closest_tri(p, pv[0], pv[k], pv[k + 1])
                if math.hypot(float(q[0]) - px, float(q[2]) - pz) <= 1.5 and abs(float(q[1]) - py) <= 2.2:
                    return False
        return True
    except Exception:
        return True


def _try_field_verified_fast_path(req, map_id, world, tmap, tw, start_w, target_w, engine_tag, reg_title, rules):
    """<50ms fast-path for released, goal-bound fieldVerified links (Ticket 20261206-141213-04eafb55).
    Avoids blocking on mega-dungeon cold load when start/target sit directly on a field-verified corridor,
    while attaching a background _prefetchHint so off-corridor fallback is already warm if the player deviates.
    """
    gid = str(req.get("goalId") or "").strip()
    if not gid or req.get("targetKind") == "exit" or req.get("blocked"):
        return None
    if world != tw and not _same_dungeon_frame(world, tw):
        return None
    fv_idx = rules.get("fv_fast_links_by_world_goal") or {}
    cands = list(fv_idx.get((world, gid)) or ())
    if tw != world:
        cands.extend(fv_idx.get((tw, gid)) or ())
    if not cands:
        return None
    t0 = time.monotonic()
    open_flags = {str(f) for f in (req.get("openEntranceFlags") or ())}
    no_torrent = _is_torrent_unavailable(req)
    policy = req.get("policy") or {}
    max_drop = policy.get("maxAutomaticDrop")
    drop_cap = min(15.05, float(max_drop) + 0.05) if isinstance(max_drop, (int, float)) and math.isfinite(max_drop) else 15.05
    allowed_tr = set(policy["allowedTransitions"]) if isinstance(policy.get("allowedTransitions"), list) else None
    bounds = req.get("bounds")
    if bounds is not None and (not _pt_in_bounds(start_w, bounds) or not _pt_in_bounds(target_w, bounds)):
        return None
    blocked_tr = req.get("blockedTransitions") or ()

    def _is_blocked_tr(c):
        for bt in blocked_tr:
            if not isinstance(bt, dict):
                continue
            if bt.get("id") == c["id"] or bt.get("source") == c["id"]:
                return True
            bf, bt_p = bt.get("from"), bt.get("to")
            if isinstance(bf, list) and len(bf) == 3 and isinstance(bt_p, list) and len(bt_p) == 3:
                if math.dist(bf, c["from"]) <= 0.6 and math.dist(bt_p, c["to"]) <= 0.6:
                    return True
        return False

    best = None
    for c in cands:
        if c["requiresFlags"] and not c["requiresFlags"].issubset(open_flags):
            continue
        if c["requiresTorrent"] and no_torrent:
            continue
        if c["max_seg_drop"] > drop_cap:
            continue
        if allowed_tr is not None and c["kind"] not in ("walk", "walk_gap", "field_walk") and c["kind"] not in allowed_tr:
            continue
        if _is_blocked_tr(c):
            continue
        d_start = math.dist(start_w, c["from"])
        if d_start > 3.0 or abs(float(start_w[1]) - float(c["from"][1])) > 1.8:
            continue
        d_target = math.dist(target_w, c["to"])
        if d_target > 6.0 or abs(float(target_w[1]) - float(c["to"][1])) > 1.5:
            continue
        if math.dist(start_w, target_w) < 2.5 and d_start > 1.5:
            continue
        pts = []
        if d_start > 0.15:
            pts.append([float(v) for v in start_w])
        for p in c["pts_w"]:
            if not pts or math.dist(pts[-1], p) > 0.01:
                pts.append([float(v) for v in p])
        if math.dist(pts[-1], target_w) > 0.05:
            pts.append([float(v) for v in target_w])
        if len(pts) < 2:
            continue
        poly_max_drop = max(max(0.0, float(pa[1]) - float(pb[1])) for pa, pb in zip(pts, pts[1:]))
        if poly_max_drop > drop_cap:
            continue
        # R220r2 (Bucket-4 P0 safety): Reject floating single-segment upward walk_gap teleports (>10m)
        # AND enforce _curated_drop_segment_safe on overworld fast-path links so 20-FPS sampled cliff plunges
        # (e.g. 1040537030) cannot bypass the >15.05m unsupported/steep lethal-drop hard guard.
        if c["kind"] in ("walk", "walk_gap", "field_walk"):
            poly_max_climb = max(max(0.0, float(pb[1]) - float(pa[1])) for pa, pb in zip(pts, pts[1:]))
            if poly_max_climb > 10.0:
                continue
        if world.startswith(("m60_", "m61_")):
            import ernav_stages as _es_fv
            _sk_fv = c.get("segmentKinds") if isinstance(c.get("segmentKinds"), list) and len(c.get("segmentKinds")) == len(c["pts_w"]) - 1 else [c["kind"]] * (len(c["pts_w"]) - 1)
            _meta_fv = {
                "id": c["id"],
                "kind": c["kind"],
                "fieldVerified": True,
                "protectedFall": c.get("protectedFall"),
            }
            if not _es_fv._curated_drop_segment_safe(world, _meta_fv, c["pts_w"], _sk_fv, open_flags):
                continue
        score = d_start + 0.5 * d_target
        if best is None or score < best[0]:
            best = (score, c, pts, d_target, poly_max_drop)

    if best is None:
        return None
    _, c, pts, d_target, poly_max_drop = best
    poly_len = sum(math.dist(pa, pb) for pa, pb in zip(pts, pts[1:]))
    action = {
        "id": c["id"],
        "kind": c["kind"],
        "from": [float(v) for v in c["from"]],
        "to": [float(v) for v in c["to"]],
        "source": c["id"],
        "ruleId": "",
        "nonRule": True,
        "fieldVerified": True,
    }
    if c.get("instruction"):
        action["instruction"] = c["instruction"]
    if c.get("interaction"):
        action["interaction"] = c["interaction"]
    if c.get("difficulty"):
        action["difficulty"] = c["difficulty"]
    extra_worlds = (tw,) if (tw != world and _same_dungeon_frame(world, tw)) else ()
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
    metrics = {
        "graphCostMeters": round(poly_len, 3),
        "polylineMeters": round(poly_len, 3),
        "endError": 0.0,
        "closedDoors": [],
        "geometryWarnings": 0,
        "fastPath": "field_verified",
        "maxSegmentDrop": round(poly_max_drop, 3),
    }
    out = _finalize_ernav_route(
        req,
        world,
        [float(v) for v in target_w],
        pts,
        [action],
        engine_tag=engine_tag,
        elapsed_ms=elapsed_ms,
        metrics=metrics,
        ernav_region=reg_title,
        check_doors=True,
        extra_worlds=extra_worlds,
    )
    if out is None:
        return None
    _record_route_geometry(out, "supplemented")
    out["fastPath"] = "field_verified"
    out["fastPathLinkId"] = c["id"]
    if c.get("instruction"):
        out["operation"] = c["instruction"]
    if not world.startswith(("m60_", "m61_")) and (world, _is_dev_strict()) not in _CACHE:
        out["_prefetchHint"] = {"map": world, "currentMap": world}
    return out


def plan_ernav_primary(req, *, mode="primary"):
    """Authoritative ERNav router in 'primary' mode (never falling back to legacy _plan); conservative in 'whitelist' mode."""
    global _LAST_FAIL_STATE
    if not isinstance(req, dict) or mode not in ("primary", "whitelist"):
        return None
    map_id = str(req.get("map") or "").strip()
    start = req.get("start")
    target = req.get("target")
    if (
        not map_id
        or not isinstance(start, (list, tuple)) or len(start) != 3
        or not isinstance(target, (list, tuple)) or len(target) != 3
    ):
        return None
    tmap = str(req.get("targetMap") or map_id).strip()
    try:
        world, start_w = _normalize_world(map_id, start)
        tw, target_w = _normalize_world(tmap, target)
    except MemoryError:
        raise
    except Exception as _ex:
        if _ex.__class__.__name__ in ("Superseded", "DeadlineExceeded"):
            raise
        return None

    if mode == "whitelist" and _should_defer_primary(req, map_id, world, start_w, target_w):
        return None

    if os.environ.get("WITCHERGUIDE_AUTO_BAKE_NAV") == "1":
        if not map_id.startswith(("m60_", "m61_")) and map_id not in available_maps():
            _maybe_auto_bake_dungeon(map_id)
        if tmap and not tmap.startswith(("m60_", "m61_")) and tmap != map_id and tmap not in available_maps():
            _maybe_auto_bake_dungeon(tmap)
        if map_id.startswith(("m60_", "m61_")):
            tw_p = "m61" if map_id.startswith("m61_") else "m60"
            av_p = available_overworld_blocks(tw_p)
            tx0_p, tz0_p = int(math.floor((start_w[0] + 128.0) / 256.0)), int(math.floor((start_w[2] + 128.0) / 256.0))
            need_p = [f"t{tx0_p}_{tz0_p}"]
            if tmap.startswith(map_id[:4]):
                tx1_p, tz1_p = int(math.floor((target_w[0] + 128.0) / 256.0)), int(math.floor((target_w[2] + 128.0) / 256.0))
                need_p.append(f"t{tx1_p}_{tz1_p}")
            miss_p = [b for b in sorted(set(need_p)) if b not in av_p]
            if not av_p or miss_p:
                _maybe_auto_bake_ow(tw_p, miss_p or sorted(set(need_p)))

    reg_map = load_regions()

    def _resolve_region_and_tag(m_id, s_w, t_id, t_w):
        if not m_id.startswith(("m60_", "m61_")):
            if mode == "whitelist":
                if m_id not in WHITELIST_MAPS:
                    return None, None
                r_t = (reg_map["dungeon_to_region"].get(m_id) or {}).get("title") or reg_map["all_dungeon_titles"].get(m_id)
                return "ernav_whitelist", r_t
            r_inf = reg_map["dungeon_to_region"].get(m_id)
            r_t_pri = (r_inf or {}).get("title") or reg_map["all_dungeon_titles"].get(m_id)
            return "ernav_primary", r_t_pri
        if mode != "primary":
            return None, None
        t_lookup = reg_map["tile_m61_to_region"] if m_id.startswith("m61_") else reg_map["tile_to_region"]
        a_lookup = reg_map["all_m61_tile_titles"] if m_id.startswith("m61_") else reg_map["all_tile_titles"]
        tx0, tz0 = int(math.floor((s_w[0] + 128.0) / 256.0)), int(math.floor((s_w[2] + 128.0) / 256.0))
        tk0 = f"t{tx0}_{tz0}"
        r0 = t_lookup.get(tk0)
        r_title_ow = (r0 or {}).get("title") or a_lookup.get(tk0)
        if not r_title_ow and t_id.startswith(m_id[:4]):
            tx1_r, tz1_r = int(math.floor((t_w[0] + 128.0) / 256.0)), int(math.floor((t_w[2] + 128.0) / 256.0))
            tk1_r = f"t{tx1_r}_{tz1_r}"
            r_title_ow = (t_lookup.get(tk1_r) or {}).get("title") or a_lookup.get(tk1_r)
        if not r_title_ow:
            for dtx, dtz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                tkn = f"t{tx0 + dtx}_{tz0 + dtz}"
                r_title_ow = (t_lookup.get(tkn) or {}).get("title") or a_lookup.get(tkn)
                if r_title_ow:
                    break
        return "ernav_overworld_primary", r_title_ow

    tag, reg_title = _resolve_region_and_tag(map_id, start_w, tmap, target_w)
    if tag is None:
        return None

    ernav_meta = {"engine": tag, **({"region": reg_title} if reg_title else {})}
    # R235 (Ticket c41c4021, localized to m10_00_00_00 cliff-lift lower landing):
    # ERNav shaft box caused a 180-deg detour behind the lever and back wall (39 pts) when stepping onto the
    # lower pressure plate; classic navmesh walks straight onto the plate (11 pts) with zero change to unlock logic.
    if str(req.get("goalId") or "") == "stormveil.shortcut.cliff-lift" and str(req.get("map") or "") == "m10_00_00_00":
        _st_c4 = req.get("start")
        if isinstance(_st_c4, (list, tuple)) and len(_st_c4) >= 2 and float(_st_c4[1]) < 0.0:
            return None
    # R236 (Ticket 6cee78c3, localized to m12_02_00_00 Four Belfries isolated cliff ledge):
    # ERNav rebuilds the giant m12_02_00_00 dungeon graph (~5.9s cold / ~1.3s warm per replan) for this
    # isolated 22m cliff ledge, causing HUD replan stalls; classic navmesh solves in ~44ms warm with 0 actions.
    if str(req.get("goalId") or "") == "native.pickup.12027000" and str(req.get("map") or "") == "m12_02_00_00":
        return None
    # R236 (P1 0be662e2, localized to m14_00_00_00 Church of the Cuckoo -> Mimic's Grace):
    # ERNav cand_sp snaps through the solid church wall/floor onto exterior poly 179357 (dy=-1.8m);
    # classic navmesh walks cleanly out the church corridor & side exit stairs (187 pts, zero clipping)
    # with zero spillover to any other dungeon route.
    if str(req.get("goalId") or "") == "liurnia.academy.14007070" and str(req.get("map") or "") == "m14_00_00_00":
        return None
    # v0.2.31 (Tickets #514/#515, localized to m10_00_00_00 upper broken-wall Smithing Stone [2]):
    # 10007150 requires Classic NAV-SURF-1/NAV-DROP-1 wall-climb links absent from ERNav;
    # skipping the doomed 7-23s ERNav search goes straight to Classic (~2.1s warm) with identical route output.
    if str(req.get("goalId") or "") == "native.pickup.10007150" and str(req.get("map") or "") == "m10_00_00_00":
        return None

    if mode == "primary":
        if (req.get("policy") or {}).get("mode", "local") != "local":
            return {
                "state": "visit_navigation_unreleased",
                "points": [],
                "map": world,
                "target": [float(v) for v in target_w],
                "ernavAuthoritative": True,
                "ernav": dict(ernav_meta),
            }
        rules = _load_guide_rules()
        gid = str(req.get("goalId") or "")
        if "1048572309" in {str(x) for x in (req.get("openEntranceFlags") or ())} and gid in {
            "native.pickup.1048577810",
            "native.pickup.1048577010",
            "native.pickup.1048577090",
            "native.pickup.1048577080",
            "native.pickup.1048577000",
            "native.pickup.1048577050",
        }:
            return {
                "state": "navmesh_disconnected",
                "points": [],
                "map": world,
                "target": [float(v) for v in target_w],
                "ernavAuthoritative": True,
                "ernavHardBlock": True,
                "ernav": dict(ernav_meta),
            }
        if req.get("targetKind") != "pickup_approach" and (world == tw or _same_dungeon_frame(world, tw)):
            if not _is_dev_strict():
                for pr in rules["pickup_raw_by_world"].get(tw, ()):
                    if (not gid or pr["stepId"] == gid) and math.dist(target_w, pr["pickup"]) <= 0.1:
                        if tw not in _PROD_BLOCK3_DUNGEONS or _is_raw_pickup_off_native_mesh(tmap, target):
                            return None
            else:
                has_authored_term = any(
                    t.get("goalId") == gid and math.dist(target_w, t["landing"]) < 1.0
                    for t in rules["terminals_by_world"].get(tw, ())
                )
                if not has_authored_term:
                    for pr in rules["pickup_raw_by_world"].get(tw, ()):
                        if (not gid or pr["stepId"] == gid) and math.dist(target_w, pr["pickup"]) <= 0.1 and _is_raw_pickup_off_native_mesh(tmap, target):
                            return {
                                "state": "endpoint_off_navmesh",
                                "points": [],
                                "map": world,
                                "target": [float(v) for v in target_w],
                                "automaticTraversalLinks": 0,
                                "ernavAuthoritative": True,
                                "ernav": dict(ernav_meta),
                            }

    if mode == "primary":
        fv_fast = _try_field_verified_fast_path(req, map_id, world, tmap, tw, start_w, target_w, tag, reg_title, rules)
        if fv_fast is not None:
            return fv_fast

    def _core_plan(sub_req, *, preview_open_door_ids=None, preview_door_flags=None, preview_moving_link_ids=None):
        global _LAST_FAIL_STATE
        sm = str(sub_req.get("map") or "").strip()
        stm = str(sub_req.get("targetMap") or sm).strip()
        if not sm.startswith(("m60_", "m61_")):
            if sm not in available_maps():
                _maybe_auto_bake_dungeon(sm)
            if sm not in available_maps():
                _LAST_FAIL_STATE = "cache_missing"
                return None
            max_cold = _PRIMARY_FAST_MAX_POLYS if mode == "whitelist" else _PRIMARY_REGION_MAX_POLYS
            check_mids = (sm, stm) if (stm != sm and _same_dungeon_frame(sm, stm)) else (sm,)
            uncached_polys = 0
            for cm_id in check_mids:
                if (cm_id, _is_dev_strict()) not in _CACHE and not _has_dungeon_npz_cache(cm_id):
                    polys = _dungeon_poly_count(cm_id)
                    if polys > max_cold:
                        _LAST_FAIL_STATE = "navmesh_disconnected"
                        return None
                    uncached_polys += polys
            if uncached_polys > 0 and not _has_budget_for_cold_load(uncached_polys):
                _LAST_FAIL_STATE = "navmesh_disconnected"
                return None
            sub_tag = "ernav_whitelist" if mode == "whitelist" else "ernav_primary"
            sub_reg = (reg_map["dungeon_to_region"].get(sm) or {}).get("title") or reg_map["all_dungeon_titles"].get(sm)
            return plan_ernav_corridor(
                sub_req,
                engine_tag=sub_tag,
                ernav_region=sub_reg,
                allow_curated_bypass=False,
                preview_open_door_ids=preview_open_door_ids,
                preview_door_flags=preview_door_flags,
                preview_moving_link_ids=preview_moving_link_ids,
            )
        if mode != "primary":
            return None
        return plan_ernav_overworld(
            sub_req,
            engine_tag="ernav_overworld_primary",
            ernav_region=reg_title if sm.startswith(map_id[:4]) else None,
            allow_curated_bypass=False,
            preview_open_door_ids=preview_open_door_ids,
            preview_door_flags=preview_door_flags,
        )

    import ernav_stages as est
    auth_fail = mode == "primary"
    res = est.plan_with_ernav_stages(
        req,
        _core_plan,
        engine_tag=tag,
        ernav_region=reg_title,
        authoritative_failures=auth_fail,
        fail_state_fn=lambda: _LAST_FAIL_STATE,
    )
    # NAV-CORRIDOR-1: widen bounds to full map when constrained corridor fails
    if (
        auth_fail
        and req.get("bounds") is not None
        and isinstance(res, dict)
        and res.get("state") in ("outside_selected_corridor", "navmesh_disconnected")
    ):
        wide = est.plan_with_ernav_stages(
            dict(req, bounds=None),
            _core_plan,
            engine_tag=tag,
            ernav_region=reg_title,
            authoritative_failures=True,
            fail_state_fn=lambda: _LAST_FAIL_STATE,
        )
        if isinstance(wide, dict) and wide.get("state") == "ready":
            wide["corridorWidened"] = res["state"]
            return wide
    return res


def plan_ernav_rescue(req, *, mode="primary", rescued_from=None):
    """Rescue a disconnected/off-mesh legacy result inside taken-over regions (or any baked map in explicit fallback/whitelist mode)."""
    if not isinstance(req, dict):
        return None
    map_id = str(req.get("map") or "").strip()
    if not map_id:
        return None
    reg_map = load_regions()
    rules = _load_guide_rules()
    gid = str(req.get("goalId") or "")
    if rescued_from == "endpoint_off_navmesh" and isinstance(req.get("target"), (list, tuple)) and len(req["target"]) == 3:
        try:
            tw_chk, tpt_chk = _normalize_world(str(req.get("targetMap") or map_id).strip(), req["target"])
            for pr in rules["pickup_raw_by_world"].get(tw_chk, ()):
                if (not gid or pr["stepId"] == gid) and math.dist(tpt_chk, pr["pickup"]) <= 0.1:
                    return None
        except Exception:
            pass

    if not map_id.startswith(("m60_", "m61_")):
        if map_id not in available_maps():
            return None
        tmap_d = str(req.get("targetMap") or map_id).strip()
        if mode == "primary":
            if map_id not in reg_map["dungeon_to_region"]:
                return None
            if tmap_d != map_id and not tmap_d.startswith(("m60_", "m61_")) and tmap_d not in reg_map["dungeon_to_region"]:
                return None
        if (map_id, _is_dev_strict()) not in _CACHE and not _has_dungeon_npz_cache(map_id) and not _has_budget_for_cold_load(_dungeon_poly_count(map_id), map_id):
            return None
        reg_title = (reg_map["dungeon_to_region"].get(map_id) or {}).get("title") or reg_map["all_dungeon_titles"].get(map_id)
        return plan_ernav_corridor(
            req,
            engine_tag="ernav_fallback",
            ernav_region=reg_title,
            rescued_from=rescued_from,
            allow_curated_bypass=True,
        )

    if map_id.startswith(("m60_", "m61_")):
        t_lookup = reg_map["tile_m61_to_region"] if map_id.startswith("m61_") else reg_map["tile_to_region"]
        a_lookup = reg_map["all_m61_tile_titles"] if map_id.startswith("m61_") else reg_map["all_tile_titles"]
        start = req.get("start")
        target = req.get("target")
        tmap = str(req.get("targetMap") or map_id).strip()
        if not (isinstance(start, (list, tuple)) and len(start) == 3 and isinstance(target, (list, tuple)) and len(target) == 3):
            return None
        try:
            _, start_w = _normalize_world(map_id, start)
            _, target_w = _normalize_world(tmap, target)
        except Exception:
            return None
        tx0, tz0 = int(math.floor((start_w[0] + 128.0) / 256.0)), int(math.floor((start_w[2] + 128.0) / 256.0))
        tx1, tz1 = int(math.floor((target_w[0] + 128.0) / 256.0)), int(math.floor((target_w[2] + 128.0) / 256.0))
        r0 = t_lookup.get(f"t{tx0}_{tz0}")
        r1 = t_lookup.get(f"t{tx1}_{tz1}")
        if mode == "primary" and (r0 is None or r1 is None):
            return None
        reg_title = (r0 or {}).get("title") or a_lookup.get(f"t{tx0}_{tz0}")
        return plan_ernav_overworld(
            req,
            engine_tag="ernav_overworld_fallback",
            ernav_region=reg_title,
            rescued_from=rescued_from,
            allow_curated_bypass=True,
        )
    return None


# ===========================================================================
# R192 P0-1: Dungeon Voxel Distance-Field Wall Clearance & Anti-Corner-Cutting Funnel
# ===========================================================================
DUNGEON_CLEARANCE_COST = np.array([0.0, 0.65, 2.25, 5.00], dtype=np.float64)
# R221/R223 (QA P0-2): General cliff-edge clearance cost for >5.0m open-air drop-offs
# tier 0 = >1.10m from lethal drop, tier 1 = 0.60..1.10m, tier 2 = <=0.60m
DUNGEON_CLIFF_CLEARANCE_COST = np.array([0.0, 6.50, 24.00], dtype=np.float64)
_CLIFF_RING_CACHE: dict[tuple[float, float], tuple[tuple[int, int, float], ...]] = {}
_CLIFF_DISK_TIER_CACHE: dict[float, tuple[tuple[tuple[int, int], ...], tuple[tuple[int, int], ...]]] = {}


def _get_block_voxel_arrays(block):
    """Return cached plain numpy ndarray views (first, floor, poly, ceil) so hot loops avoid memmap.__array_finalize__."""
    cached = getattr(block, "_r223_voxel_arrays", None)
    if cached is not None:
        return cached
    first_arr = np.asarray(block.first)
    flr_arr = np.asarray(block.cells["floor"])
    poly_arr = np.asarray(block.cells["poly"])
    names = getattr(block.cells.dtype, "names", None) or ()
    ceil_arr = np.asarray(block.cells["ceil"]) if "ceil" in names else None
    out = (first_arr, flr_arr, poly_arr, ceil_arr)
    try:
        block._r223_voxel_arrays = out
    except Exception:
        pass
    return out


def _get_block_cliff_arrays(block):
    """Return cached plain numpy ndarray views (first, floor, ceil) so hot loops avoid memmap.__array_finalize__."""
    first_arr, flr_arr, _, ceil_arr = _get_block_voxel_arrays(block)
    return (first_arr, flr_arr, ceil_arr)


def _cliff_ring_offsets(cs: float, max_dist_m: float) -> tuple[tuple[int, int, float], ...]:
    """Return all (dx, dz, dist_m) offsets with dist_m < max_dist_m sorted by ascending Euclidean distance."""
    key = (round(float(cs), 4), round(float(max_dist_m), 4))
    cached = _CLIFF_RING_CACHE.get(key)
    if cached is not None:
        return cached
    max_r = int(math.ceil(max_dist_m / cs + 0.5))
    offs = []
    for dz in range(-max_r, max_r + 1):
        for dx in range(-max_r, max_r + 1):
            if dx == 0 and dz == 0:
                continue
            dm = max(0.0, (math.hypot(dx, dz) - 0.5) * cs)
            if dm < max_dist_m - 1e-9:
                offs.append((dm, dx, dz))
    offs.sort(key=lambda t: (t[0], abs(t[1]) + abs(t[2])))
    res = tuple((dx, dz, dm) for dm, dx, dz in offs)
    _CLIFF_RING_CACHE[key] = res
    return res


def _cliff_disk_tier_offsets(cs: float) -> tuple[tuple[tuple[int, int], ...], tuple[tuple[int, int], ...]]:
    """Return COMPLETE Euclidean disks (tier2 <=0.60m, tier1 0.60..1.10m) with zero blind-spot offsets."""
    key = round(float(cs), 4)
    cached = _CLIFF_DISK_TIER_CACHE.get(key)
    if cached is not None:
        return cached
    all_offs = _cliff_ring_offsets(cs, 1.1001)
    t2 = tuple((dx, dz) for dx, dz, dm in all_offs if dm <= 0.60 + 1e-6)
    t1 = tuple((dx, dz) for dx, dz, dm in all_offs if dm > 0.60 + 1e-6)
    res = (t2, t1)
    _CLIFF_DISK_TIER_CACHE[key] = res
    return res


def _cell_is_open_cliff_drop(block, gx: int, gz: int, wy: float, drop_thresh: float = 5.0) -> bool:
    """Return True iff grid cell (gx, gz) is an open-air >drop_thresh drop-off from elevation wy."""
    bw = block.bw
    if gx < 0 or gx >= bw or gz < 0 or gz >= block.bh:
        return False
    first_arr, flr_arr, ceil_arr = _get_block_cliff_arrays(block)
    c = gz * bw + gx
    f0 = int(first_arr[c])
    f1 = int(first_arr[c + 1])
    if f0 == f1:
        return False
    if f1 - f0 == 1:
        fl = float(flr_arr[f0])
        if fl >= wy - drop_thresh:
            return False
        ce = float(ceil_arr[f0]) if ceil_arr is not None else (fl + 100.0)
        return ce >= wy + 1.45
    has_open_torso = False
    for k in range(f0, f1):
        fl = float(flr_arr[k])
        if fl <= wy + 1.50 and (wy - fl) <= drop_thresh:
            return False
        if fl <= wy + 0.35:
            ce = float(ceil_arr[k]) if ceil_arr is not None else (fl + 100.0)
            if ce >= wy + 1.45:
                has_open_torso = True
    return has_open_torso


def voxel_cliff_edge_dist_at_world(
    block,
    wx: float,
    wy: float,
    wz: float,
    *,
    drop_thresh: float = 5.0,
    max_dist_m: float = 1.50,
) -> float:
    """Compute exact horizontal Euclidean voxel distance (m) from (wx, wy, wz) to nearest open-air >5.0m drop-off cell."""
    if hasattr(block, "sub_entries"):
        for sb, off_sb, _ in block.sub_entries:
            sx, sy, sz = wx + float(off_sb[0]), wy + float(off_sb[1]), wz + float(off_sb[2])
            if sb.ox <= sx < sb.ox + sb.bw * sb.cs and sb.oz <= sz < sb.oz + sb.bh * sb.cs:
                return voxel_cliff_edge_dist_at_world(
                    sb, sx, sy, sz, drop_thresh=drop_thresh, max_dist_m=max_dist_m
                )
        return float(max_dist_m)
    bw = getattr(block, "bw", 0)
    bh = getattr(block, "bh", 0)
    if not hasattr(block, "first") or bw <= 0 or bh <= 0:
        return float(max_dist_m)
    cs = float(block.cs)
    gx = int(math.floor((wx - block.ox) / cs))
    gz = int(math.floor((wz - block.oz) / cs))
    fl_c, _ = voxel_walkable_floor_at(block, wx, wy, wz, up=0.95, down=0.95)
    y_ref = float(fl_c) if fl_c is not None else float(wy)
    cache = getattr(block, "_r221_cliff_dist_cache", None)
    if cache is None:
        cache = {}
        try:
            block._r221_cliff_dist_cache = cache
        except Exception:
            pass
    ckey = (gx, gz, int(round(y_ref * 4.0)), drop_thresh, max_dist_m)
    hit_v = cache.get(ckey)
    if hit_v is not None:
        return hit_v
    first_arr, flr_arr, ceil_arr = _get_block_cliff_arrays(block)
    y_drop_lim = y_ref - drop_thresh
    y_hi_near = y_ref + 1.50
    y_torso_fl = y_ref + 0.35
    y_torso_ce = y_ref + 1.45
    res = float(max_dist_m)
    for dx, dz, dm in _cliff_ring_offsets(cs, max_dist_m):
        nx = gx + dx
        nz = gz + dz
        if nx < 0 or nx >= bw or nz < 0 or nz >= bh:
            continue
        c = nz * bw + nx
        f0 = int(first_arr[c])
        f1 = int(first_arr[c + 1])
        if f0 == f1:
            continue
        if f1 - f0 == 1:
            fl = float(flr_arr[f0])
            if fl < y_drop_lim:
                ce = float(ceil_arr[f0]) if ceil_arr is not None else (fl + 100.0)
                if ce >= y_torso_ce:
                    res = dm
                    break
        else:
            has_near = False
            has_open = False
            for k in range(f0, f1):
                fl = float(flr_arr[k])
                if fl <= y_hi_near and fl >= y_drop_lim:
                    has_near = True
                    break
                if fl <= y_torso_fl:
                    ce = float(ceil_arr[k]) if ceil_arr is not None else (fl + 100.0)
                    if ce >= y_torso_ce:
                        has_open = True
            if (not has_near) and has_open:
                res = dm
                break
    if len(cache) < 65536:
        cache[ckey] = res
    return res


def _compute_poly_cliff_tiers(block, drop_thresh: float = 5.0) -> np.ndarray:
    """Vectorized per-poly cliff-edge proximity tier using COMPLETE Euclidean disks (0=>1.10m, 1=0.60..1.10m, 2=<=0.60m)."""
    cached = getattr(block, "_r221_cliff_tier", None)
    if cached is not None:
        return cached
    if not hasattr(block, "cx") or not hasattr(block, "first") or getattr(block, "bw", 0) <= 0 or getattr(block, "bh", 0) <= 0:
        out_empty = np.zeros(0, dtype=np.uint8)
        try:
            block._r221_cliff_tier = out_empty
        except Exception:
            pass
        return out_empty
    n_p = len(block.cx)
    tier = np.zeros(n_p, dtype=np.uint8)
    if n_p == 0:
        try:
            block._r221_cliff_tier = tier
        except Exception:
            pass
        return tier
    cs = float(block.cs)
    bw, bh = int(block.bw), int(block.bh)
    first, flr_c, ceil_c = _get_block_cliff_arrays(block)
    gx0 = np.floor((np.asarray(block.cx[:n_p]) - block.ox) / cs).astype(np.int64)
    gz0 = np.floor((np.asarray(block.cz[:n_p]) - block.oz) / cs).astype(np.int64)
    cy0 = np.asarray(block.cy[:n_p], dtype=np.float32)

    # Pre-index per-cell span counts and single-span floor/ceil once for O(1) lookup across all disk offsets
    n_cells = bw * bh
    cnt_all = first[1:] - first[:-1]
    single_mask = cnt_all == 1
    multi_mask = cnt_all > 1
    s_flr = np.full(n_cells, np.float32(1e9), dtype=np.float32)
    s_ceil = np.full(n_cells, np.float32(-1e9), dtype=np.float32)
    if np.any(single_mask):
        s_k = first[:-1][single_mask]
        s_flr[single_mask] = flr_c[s_k]
        s_ceil[single_mask] = ceil_c[s_k] if ceil_c is not None else (flr_c[s_k] + np.float32(100.0))

    d_thr = np.float32(drop_thresh)
    c_off = np.float32(1.45)

    def _check_offset(dgx: int, dgz: int, active_idx: np.ndarray) -> np.ndarray:
        gx = gx0[active_idx] + dgx
        gz = gz0[active_idx] + dgz
        inb = (gx >= 0) & (gx < bw) & (gz >= 0) & (gz < bh)
        hit = np.zeros(len(active_idx), dtype=bool)
        in_i = np.flatnonzero(inb)
        if not len(in_i):
            return hit
        cid = gz[in_i] * bw + gx[in_i]
        ym_in = cy0[active_idx[in_i]]
        is_s = single_mask[cid]
        if np.any(is_s):
            sp = np.flatnonzero(is_s)
            cid_s = cid[sp]
            ys = ym_in[sp]
            is_cliff = (s_flr[cid_s] < ys - d_thr) & (s_ceil[cid_s] >= ys + c_off)
            if np.any(is_cliff):
                hit[in_i[sp[is_cliff]]] = True
        is_m = multi_mask[cid]
        if np.any(is_m):
            mp = np.flatnonzero(is_m)
            cid_m = cid[mp]
            f0_mp = first[cid_m]
            cnt_mp = cnt_all[cid_m]
            y_mp = ym_in[mp]
            has_near = np.zeros(len(mp), dtype=bool)
            has_open = np.zeros(len(mp), dtype=bool)
            max_d = int(cnt_mp.max())
            act = np.arange(len(mp), dtype=np.int64)
            for d_m in range(max_d):
                if d_m > 0:
                    act = act[cnt_mp[act] > d_m]
                    if not len(act):
                        break
                km = f0_mp[act] + d_m
                fl = flr_c[km]
                ce = ceil_c[km] if ceil_c is not None else (fl + np.float32(100.0))
                ya = y_mp[act]
                has_near[act] |= (fl <= ya + np.float32(1.50)) & ((ya - fl) <= d_thr)
                has_open[act] |= (fl <= ya + np.float32(0.35)) & (ce >= ya + c_off)
            is_cliff_m = (~has_near) & has_open
            if np.any(is_cliff_m):
                hit[in_i[mp[is_cliff_m]]] = True
        return hit

    t2_offs, t1_offs = _cliff_disk_tier_offsets(cs)
    rem = np.arange(n_p, dtype=np.int64)
    for dgx, dgz in t2_offs:
        if not len(rem):
            break
        h = _check_offset(dgx, dgz, rem)
        if np.any(h):
            tier[rem[h]] = 2
            rem = rem[~h]
    for dgx, dgz in t1_offs:
        if not len(rem):
            break
        h = _check_offset(dgx, dgz, rem)
        if np.any(h):
            tier[rem[h]] = 1
            rem = rem[~h]
    try:
        block._r221_cliff_tier = tier
    except Exception:
        pass
    return tier


def voxel_walkable_floor_at(block, wx: float, wy: float, wz: float, *, up: float = 0.95, down: float = 0.95) -> tuple[float | None, int]:
    """Return (floor_y, poly_id) ONLY for walkable poly >= 0 voxel cells (never poly == -1 wall/eroded cells)."""
    if hasattr(block, "sub_entries"):
        best_f = None
        best_p = -1
        for sb, off_sb, base_p in block.sub_entries:
            sx, sy, sz = wx + float(off_sb[0]), wy + float(off_sb[1]), wz + float(off_sb[2])
            if sb.ox <= sx < sb.ox + sb.bw * sb.cs and sb.oz <= sz < sb.oz + sb.bh * sb.cs:
                f_sub, p_sub = voxel_walkable_floor_at(sb, sx, sy, sz, up=up, down=down)
                if f_sub is not None and (best_f is None or abs(f_sub - sy) < abs(best_f - wy)):
                    best_f = f_sub - float(off_sb[1])
                    best_p = (base_p + p_sub) if p_sub >= 0 else p_sub
        return best_f, best_p
    best_f = None
    best_p = -1
    has_baked_wall = False
    if hasattr(block, "first") and getattr(block, "bw", 0) > 0 and getattr(block, "bh", 0) > 0:
        cx = int(math.floor((wx - block.ox) / block.cs))
        cz = int(math.floor((wz - block.oz) / block.cs))
        if 0 <= cx < block.bw and 0 <= cz < block.bh:
            first_arr, flr_arr, poly_arr, _ = _get_block_voxel_arrays(block)
            c = cz * block.bw + cx
            f0, f1 = int(first_arr[c]), int(first_arr[c + 1])
            for k in range(f0, f1):
                pv = int(poly_arr[k])
                fl = float(flr_arr[k])
                if -down <= fl - wy <= up:
                    if pv < 0:
                        has_baked_wall = True
                        continue
                    if best_f is None or abs(fl - wy) < abs(best_f - wy):
                        best_f = fl
                        best_p = pv
    if best_f is None and not has_baked_wall and getattr(block, "_rev_grid", None) is not None and getattr(block, "_rev_tris", None) is not None:
        if block._rev_xmin <= wx <= block._rev_xmax and block._rev_zmin <= wz <= block._rev_zmax:
            cand_ks = block._rev_grid.get((int(math.floor(wx * 0.5)), int(math.floor(wz * 0.5))))
            if cand_ks:
                f_rev = block.floor_at(wx, wy, wz, up=up, down=down)
                if f_rev is not None:
                    best_f = float(f_rev)
                    best_p = getattr(block, "_rev_n0", 0)
    return best_f, best_p


def _cell_has_walkable_poly(block, gx: int, gz: int, wy: float, y_tol: float) -> bool:
    if not (0 <= gx < block.bw and 0 <= gz < block.bh):
        return False
    first_arr, flr_arr, poly_arr, _ = _get_block_voxel_arrays(block)
    c = gz * block.bw + gx
    f0, f1 = int(first_arr[c]), int(first_arr[c + 1])
    for k in range(f0, f1):
        if int(poly_arr[k]) >= 0 and abs(float(flr_arr[k]) - wy) <= y_tol:
            return True
    return False


def voxel_clearance_at_world(block, wx: float, wy: float, wz: float, *, max_rings: int = 3, y_tol: float = 0.95) -> float:
    """Compute local Euclidean voxel distance (meters) from (wx, wy, wz) to nearest non-walkable/wall cell."""
    if hasattr(block, "sub_entries"):
        for sb, off_sb, _ in block.sub_entries:
            sx, sy, sz = wx + float(off_sb[0]), wy + float(off_sb[1]), wz + float(off_sb[2])
            if sb.ox <= sx < sb.ox + sb.bw * sb.cs and sb.oz <= sz < sb.oz + sb.bh * sb.cs:
                c_sub = voxel_clearance_at_world(sb, sx, sy, sz, max_rings=max_rings, y_tol=y_tol)
                if c_sub > 0.0:
                    return c_sub
        return 0.0
    if not hasattr(block, "first") or getattr(block, "bw", 0) <= 0 or getattr(block, "bh", 0) <= 0:
        return float(max_rings + 1) * 0.25
    cs = float(block.cs)
    gx = int(math.floor((wx - block.ox) / cs))
    gz = int(math.floor((wz - block.oz) / cs))
    fl_c, p_c = voxel_walkable_floor_at(block, wx, wy, wz, up=y_tol, down=y_tol)
    if fl_c is None or p_c < 0:
        return 0.0
    # O(1) fast path: if poly already has open clearance tier 0 and point is inset >= 0.48m inside its rectangle
    clr_arr = getattr(block, "clr", None)
    if clr_arr is not None and 0 <= p_c < len(clr_arr) and int(clr_arr[p_c]) == 0 and hasattr(block, "rx0"):
        margin_need = min(0.50, float(max_rings) * cs * 0.75)
        if (
            wx >= float(block.rx0[p_c]) + margin_need
            and wx <= float(block.rx1[p_c]) - margin_need
            and wz >= float(block.rz0[p_c]) + margin_need
            and wz <= float(block.rz1[p_c]) - margin_need
        ):
            return float(max_rings) * cs
    y_ref = float(fl_c)
    min_d2 = float((max_rings + 1) ** 2)
    for r in range(1, max_rings + 1):
        r2 = float(r * r)
        if r2 >= min_d2:
            break
        # Check 4 cardinal cells first — earliest exit when adjacent to a wall!
        for dx, dz in ((-r, 0), (r, 0), (0, -r), (0, r)):
            if not _cell_has_walkable_poly(block, gx + dx, gz + dz, y_ref, y_tol):
                return max(0.0, (float(r) - 0.5) * cs)
        for dz in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if max(abs(dx), abs(dz)) != r or dx == 0 or dz == 0:
                    continue
                d2 = float(dx * dx + dz * dz)
                if d2 >= min_d2:
                    continue
                if not _cell_has_walkable_poly(block, gx + dx, gz + dz, y_ref, y_tol):
                    min_d2 = d2
    return max(0.0, (math.sqrt(min_d2) - 0.5) * cs)


def compute_dungeon_clearance_edge_cost(
    block,
    src: np.ndarray,
    dst: np.ndarray,
    base_cost: np.ndarray,
    *,
    nwalk: int | None = None,
    clr_cost=None,
) -> np.ndarray:
    """Apply monotonic voxel distance-field clearance penalties and anti-corner-squeeze penalties to dungeon walk edges."""
    out = np.array(base_cost, dtype=np.float64, copy=True)
    nw = len(src) if nwalk is None else int(nwalk)
    if nw <= 0 or block is None:
        return out
    eff_clr_cost = DUNGEON_CLEARANCE_COST if clr_cost is None else np.asarray(clr_cost, dtype=np.float64)
    if not np.any(eff_clr_cost):
        return out
    su = src[:nw]
    dv = dst[:nw]
    clr_arr = getattr(block, "clr", None)
    if clr_arr is not None and len(clr_arr) > 0:
        n_clr = len(clr_arr)
        in_clr = (su < n_clr) & (dv < n_clr)
        if np.any(in_clr):
            su_c = np.where(in_clr, su, 0)
            dv_c = np.where(in_clr, dv, 0)
            c_pen = 0.5 * (
                eff_clr_cost[np.clip(clr_arr[su_c], 0, 3)]
                + eff_clr_cost[np.clip(clr_arr[dv_c], 0, 3)]
            )
            out[:nw] = np.where(in_clr, out[:nw] * (1.0 + c_pen), out[:nw])
        rev_touch = (~in_clr) & ((su >= n_clr) | (dv >= n_clr))
        if np.any(rev_touch):
            rev_mult = float(eff_clr_cost[2]) if len(eff_clr_cost) > 2 else 2.25
            out[:nw] = np.where(rev_touch, out[:nw] * (1.0 + rev_mult), out[:nw])

    # Penalize diagonal corner-touching arcs that squeeze past a solid wall corner cell (fast vectorized check)!
    if hasattr(block, "rx0") and hasattr(block, "first") and getattr(block, "bw", 0) > 0 and getattr(block, "bh", 0) > 0:
        ox0 = np.maximum(block.rx0[su], block.rx0[dv])
        ox1 = np.minimum(block.rx1[su], block.rx1[dv])
        oz0 = np.maximum(block.rz0[su], block.rz0[dv])
        oz1 = np.minimum(block.rz1[su], block.rz1[dv])
        corner_m = (
            (np.abs(ox1 - ox0) <= 0.02) & (np.abs(oz1 - oz0) <= 0.02)
            & (ox0 <= ox1 + 0.02) & (oz0 <= oz1 + 0.02)
        )
        # Only corner arcs touching near-wall polys (clr >= 1) can squeeze past a wall corner
        if clr_arr is not None and len(clr_arr) > 0:
            in_c = (su < len(clr_arr)) & (dv < len(clr_arr))
            corner_m &= in_c & ((clr_arr[np.where(in_c, su, 0)] >= 1) | (clr_arr[np.where(in_c, dv, 0)] >= 1))
        corner_idx = np.flatnonzero(corner_m)
        if len(corner_idx):
            cs = float(block.cs)
            cx_arr = 0.5 * (ox0[corner_idx] + ox1[corner_idx])
            cz_arr = 0.5 * (oz0[corner_idx] + oz1[corner_idx])
            cy_arr = 0.5 * (block.cy[su[corner_idx]] + block.cy[dv[corner_idx]])
            bw, bh = int(block.bw), int(block.bh)
            first = block.first
            flanks = np.zeros(len(corner_idx), dtype=np.int32)
            for sx_off in (-0.5 * cs, 0.5 * cs):
                for sz_off in (-0.5 * cs, 0.5 * cs):
                    gx = np.floor((cx_arr + sx_off - block.ox) / cs).astype(np.int64)
                    gz = np.floor((cz_arr + sz_off - block.oz) / cs).astype(np.int64)
                    inb = (gx >= 0) & (gx < bw) & (gz >= 0) & (gz < bh)
                    flanks += (~inb).astype(np.int32)
                    in_i = np.flatnonzero(inb)
                    if len(in_i):
                        cid = gz[in_i] * bw + gx[in_i]
                        f0 = first[cid]
                        f1 = first[cid + 1]
                        empty_m = (f0 == f1)
                        flanks[in_i[empty_m]] += 1
                        ne_pos = np.flatnonzero(~empty_m)
                        if len(ne_pos):
                            f0_ne = f0[ne_pos]
                            f1_ne = f1[ne_pos]
                            single = (f1_ne == f0_ne + 1)
                            s_i = in_i[ne_pos[single]]
                            if len(s_i):
                                k0 = f0_ne[single]
                                bad_s = (block.cells["poly"][k0] < 0) | (np.abs(block.cells["floor"][k0] - cy_arr[s_i]) > 1.05)
                                flanks[s_i[bad_s]] += 1
                            # Vectorized check for 2-span cells too (covers ~98% of remaining cells!)
                            two = (f1_ne == f0_ne + 2)
                            t_i = in_i[ne_pos[two]]
                            if len(t_i):
                                k0 = f0_ne[two]
                                k1 = k0 + 1
                                ok0 = (block.cells["poly"][k0] >= 0) & (np.abs(block.cells["floor"][k0] - cy_arr[t_i]) <= 1.05)
                                ok1 = (block.cells["poly"][k1] >= 0) & (np.abs(block.cells["floor"][k1] - cy_arr[t_i]) <= 1.05)
                                flanks[t_i[~(ok0 | ok1)]] += 1
                            multi_pos = np.flatnonzero(~single & ~two)
                            if len(multi_pos):
                                m_i = in_i[ne_pos[multi_pos]]
                                f0_m = f0_ne[multi_pos]
                                cnt_m = f1_ne[multi_pos] - f0_m
                                max_dm = int(cnt_m.max())
                                found_m = np.zeros(len(m_i), dtype=bool)
                                cy_m = cy_arr[m_i]
                                poly_c = block.cells["poly"]
                                flr_c = block.cells["floor"]
                                act_m = np.arange(len(m_i), dtype=np.int64)
                                for d_m in range(max_dm):
                                    if not len(act_m):
                                        break
                                    if d_m > 0:
                                        act_m = act_m[(cnt_m[act_m] > d_m) & (~found_m[act_m])]
                                        if not len(act_m):
                                            break
                                    km = f0_m[act_m] + d_m
                                    hit_m = (poly_c[km] >= 0) & (np.abs(flr_c[km] - cy_m[act_m]) <= 1.05)
                                    if np.any(hit_m):
                                        found_m[act_m[hit_m]] = True
                                flanks[m_i[~found_m]] += 1
            hit_c = flanks >= 1
            if np.any(hit_c):
                out[corner_idx[hit_c]] += 48.0 * flanks[hit_c]

        # R219 (Ticket d45333e5): Penalize 1-voxel pinch slits bounded by non-walkable obstacles on BOTH opposite
        # cardinal sides ((-X & +X) or (-Z & +Z)), where a player capsule (~0.60m wide) physically gets wedged.
        # Soft penalty (+55m) keeps genuinely sole narrow passages reachable while routing around wide alternate paths.
        if clr_arr is not None and len(clr_arr) > 0:
            n_clr = len(clr_arr)
            c3_polys = np.flatnonzero(clr_arr == 3)
            if len(c3_polys):
                cs = float(block.cs)
                bw, bh = int(block.bw), int(block.bh)
                first = block.first
                poly_c = block.cells["poly"]
                flr_c = block.cells["floor"]
                ceil_c = block.cells["ceil"] if "ceil" in block.cells.dtype.names else None
                dx_w = block.rx1[c3_polys] - block.rx0[c3_polys]
                dz_w = block.rz1[c3_polys] - block.rz0[c3_polys]
                narrow_x = dx_w <= cs * 1.55
                narrow_z = dz_w <= cs * 1.55
                cand_m = narrow_x | narrow_z
                if np.any(cand_m):
                    cp = c3_polys[cand_m]
                    nx_m = narrow_x[cand_m]
                    nz_m = narrow_z[cand_m]
                    mx = 0.5 * (block.rx0[cp] + block.rx1[cp])
                    mz = 0.5 * (block.rz0[cp] + block.rz1[cp])
                    my = block.cy[cp]
                    gx0 = np.floor((mx - block.ox) / cs).astype(np.int64)
                    gz0 = np.floor((mz - block.oz) / cs).astype(np.int64)

                    def _has_open_torso_or_walkable_offset(dgx: int, dgz: int) -> np.ndarray:
                        gx = gx0 + dgx
                        gz = gz0 + dgz
                        inb = (gx >= 0) & (gx < bw) & (gz >= 0) & (gz < bh)
                        ok = np.zeros(len(cp), dtype=bool)
                        in_i = np.flatnonzero(inb)
                        if not len(in_i):
                            return ok
                        cid = gz[in_i] * bw + gx[in_i]
                        f0 = first[cid]
                        f1 = first[cid + 1]
                        ne_pos = np.flatnonzero(f1 > f0)
                        if not len(ne_pos):
                            return ok
                        m_i = in_i[ne_pos]
                        f0_m = f0[ne_pos]
                        cnt_m = f1[ne_pos] - f0_m
                        max_dm = int(cnt_m.max())
                        found = np.zeros(len(m_i), dtype=bool)
                        ym = my[m_i]
                        act = np.arange(len(m_i), dtype=np.int64)
                        for d_m in range(max_dm):
                            if not len(act):
                                break
                            if d_m > 0:
                                act = act[(cnt_m[act] > d_m) & (~found[act])]
                                if not len(act):
                                    break
                            km = f0_m[act] + d_m
                            if ceil_c is not None:
                                # R219r2: Open-air drop-offs/parapets (span covering torso height [ym+0.45, ym+1.55])
                                # do not physically pinch a player capsule; only solid walls on BOTH opposite sides do.
                                hit = ((flr_c[km] <= ym[act] + 0.45) & (ceil_c[km] >= ym[act] + 1.55)) | (
                                    (poly_c[km] >= 0) & (np.abs(flr_c[km] - ym[act]) <= 0.65)
                                )
                            else:
                                hit = (poly_c[km] >= 0) & (np.abs(flr_c[km] - ym[act]) <= 0.65)
                            if np.any(hit):
                                found[act[hit]] = True
                        ok[m_i] = found
                        return ok

                    pinch_x = nx_m & (~_has_open_torso_or_walkable_offset(-1, 0)) & (~_has_open_torso_or_walkable_offset(1, 0))
                    pinch_z = nz_m & (~_has_open_torso_or_walkable_offset(0, -1)) & (~_has_open_torso_or_walkable_offset(0, 1))
                    pinch_local = pinch_x | pinch_z
                    if np.any(pinch_local):
                        is_pinch = np.zeros(n_clr, dtype=bool)
                        is_pinch[cp[pinch_local]] = True
                        in_c = (su < n_clr) & (dv < n_clr)
                        touch_pinch = in_c & (
                            is_pinch[np.where(in_c, su, 0)] | is_pinch[np.where(in_c, dv, 0)]
                        )
                        if np.any(touch_pinch):
                            out[:nw] = np.where(touch_pinch, out[:nw] + 55.0, out[:nw])

    # R221 (QA 06:17 P0-2): General cliff-edge clearance cost for >5.0m open-air drop-offs.
    # Soft monotonic penalty keeps narrow structural ledges (<2m wide) reachable while routing
    # wide walkways >=1.0m away from lethal drop edges (zero coordinate hardcoding).
    if hasattr(block, "cx") and hasattr(block, "first") and getattr(block, "bw", 0) > 0 and getattr(block, "bh", 0) > 0:
        cliff_tier = _compute_poly_cliff_tiers(block)
        n_ct = len(cliff_tier)
        if n_ct > 0:
            in_ct = (su < n_ct) & (dv < n_ct)
            if np.any(in_ct):
                su_ct = np.where(in_ct, su, 0)
                dv_ct = np.where(in_ct, dv, 0)
                cp = 0.5 * (DUNGEON_CLIFF_CLEARANCE_COST[cliff_tier[su_ct]] + DUNGEON_CLIFF_CLEARANCE_COST[cliff_tier[dv_ct]])
                out[:nw] = np.where(in_ct & (cp > 0.0), out[:nw] * (1.0 + cp) + 1.2 * cp, out[:nw])
    return out


def penalize_wall_piercing_walk_ledges(
    block,
    offset: np.ndarray,
    anchors: np.ndarray,
    kinds: np.ndarray,
    doors,
    base_cost: np.ndarray,
) -> np.ndarray:
    """Penalize synthetic ledge:walk bridges whose midpoints pierce solid walls/assets (fast vectorized check)."""
    out = np.array(base_cost, dtype=np.float64, copy=True)
    if block is None or len(anchors) == 0 or not hasattr(block, "first") or getattr(block, "bw", 0) <= 0:
        return out
    walk_idx = np.flatnonzero(kinds == "walk")
    if len(walk_idx) == 0:
        return out
    pa = anchors[walk_idx, 0].astype(np.float64)
    pb = anchors[walk_idx, 1].astype(np.float64)
    dh = np.hypot(pb[:, 0] - pa[:, 0], pb[:, 2] - pa[:, 2])
    long_m = dh >= 0.08
    if not np.any(long_m):
        return out
    walk_idx = walk_idx[long_m]
    pa = pa[long_m]
    pb = pb[long_m]
    off = np.asarray(offset, dtype=np.float64)
    # Exclude edges within 3.2m of any known door (real doorway bridges!)
    door_pts = []
    for dr in (doors or ()):
        if isinstance(dr, dict):
            for k in ("position", "from", "to", "center"):
                p = dr.get(k)
                if isinstance(p, (list, tuple)) and len(p) == 3:
                    door_pts.append([float(p[0]), float(p[1]), float(p[2])])
    if door_pts:
        dp_arr = np.asarray(door_pts, dtype=np.float64)
        mid_loc = 0.5 * (pa + pb)
        # Keep only edges > 3.2m from all door points
        near_d = np.zeros(len(walk_idx), dtype=bool)
        for dp in dp_arr:
            near_d |= ((mid_loc[:, 0] - dp[0]) ** 2 + (mid_loc[:, 1] - dp[1]) ** 2 + (mid_loc[:, 2] - dp[2]) ** 2) <= (3.2 * 3.2)
        if np.any(near_d):
            keep_nd = ~near_d
            if not np.any(keep_nd):
                return out
            walk_idx = walk_idx[keep_nd]
            pa = pa[keep_nd]
            pb = pb[keep_nd]
    # Vectorized walkability check along full bridge (endpoints + interior)
    bw, bh, cs = int(block.bw), int(block.bh), float(block.cs)
    first = block.first
    blocked = np.zeros(len(walk_idx), dtype=np.int32)
    for frac in (0.0, 0.25, 0.50, 0.75, 1.0):
        pw = pa + (pb - pa) * frac + off
        gx = np.floor((pw[:, 0] - block.ox) / cs).astype(np.int64)
        gz = np.floor((pw[:, 2] - block.oz) / cs).astype(np.int64)
        inb = (gx >= 0) & (gx < bw) & (gz >= 0) & (gz < bh)
        blocked += (~inb).astype(np.int32)
        in_i = np.flatnonzero(inb)
        if len(in_i):
            cid = gz[in_i] * bw + gx[in_i]
            f0 = first[cid]
            f1 = first[cid + 1]
            empty_m = (f0 == f1)
            blocked[in_i[empty_m]] += 1
            ne_pos = np.flatnonzero(~empty_m)
            if len(ne_pos):
                f0_ne = f0[ne_pos]
                f1_ne = f1[ne_pos]
                single = (f1_ne == f0_ne + 1)
                s_idx = in_i[ne_pos[single]]
                if len(s_idx):
                    k0 = f0_ne[single]
                    bad_s = (block.cells["poly"][k0] < 0) | (np.abs(block.cells["floor"][k0] - pw[s_idx, 1]) > 1.05)
                    blocked[s_idx[bad_s]] += 1
                two = (f1_ne == f0_ne + 2)
                t_idx = in_i[ne_pos[two]]
                if len(t_idx):
                    k0 = f0_ne[two]
                    k1 = k0 + 1
                    ok0 = (block.cells["poly"][k0] >= 0) & (np.abs(block.cells["floor"][k0] - pw[t_idx, 1]) <= 1.05)
                    ok1 = (block.cells["poly"][k1] >= 0) & (np.abs(block.cells["floor"][k1] - pw[t_idx, 1]) <= 1.05)
                    blocked[t_idx[~(ok0 | ok1)]] += 1
                three = (f1_ne == f0_ne + 3)
                th_idx = in_i[ne_pos[three]]
                if len(th_idx):
                    k0 = f0_ne[three]
                    ok0 = (block.cells["poly"][k0] >= 0) & (np.abs(block.cells["floor"][k0] - pw[th_idx, 1]) <= 1.05)
                    ok1 = (block.cells["poly"][k0 + 1] >= 0) & (np.abs(block.cells["floor"][k0 + 1] - pw[th_idx, 1]) <= 1.05)
                    ok2 = (block.cells["poly"][k0 + 2] >= 0) & (np.abs(block.cells["floor"][k0 + 2] - pw[th_idx, 1]) <= 1.05)
                    blocked[th_idx[~(ok0 | ok1 | ok2)]] += 1
                for mp in np.flatnonzero(~single & ~two & ~three):
                    ii = int(in_i[ne_pos[mp]])
                    if not _cell_has_walkable_poly(block, int(gx[ii]), int(gz[ii]), float(pw[ii, 1]), 1.05):
                        blocked[ii] += 1
    hit_b = blocked > 0
    if np.any(hit_b):
        out[walk_idx[hit_b]] += 240.0 + 40.0 * blocked[hit_b]
    return out


def trim_portal_by_clearance(
    block,
    offset: np.ndarray,
    left2: np.ndarray,
    right2: np.ndarray,
    y_loc: float,
    *,
    min_clearance_m: float = 0.50,
    min_cliff_m: float = 1.12,
) -> tuple[np.ndarray, np.ndarray]:
    """Trim portal endpoints away from walls AND >5.0m open cliff edges so funnel string-pull stays safely centered."""
    seg = right2 - left2
    plen = float(np.linalg.norm(seg))
    if plen <= 0.12 or block is None:
        return left2, right2
    off_x, off_y, off_z = float(offset[0]), float(offset[1]), float(offset[2])
    wy = float(y_loc) + off_y
    cs_blk = float(getattr(block, "cs", 0.35) or 0.35)
    mr = max(2, min(3, int(math.ceil(min_clearance_m / cs_blk + 0.5))))
    c0 = voxel_clearance_at_world(block, float(left2[0]) + off_x, wy, float(left2[1]) + off_z, max_rings=mr, y_tol=0.95)
    c1 = voxel_clearance_at_world(block, float(right2[0]) + off_x, wy, float(right2[1]) + off_z, max_rings=mr, y_tol=0.95)
    use_cliff = float(min_cliff_m) > 0.0
    k0 = voxel_cliff_edge_dist_at_world(block, float(left2[0]) + off_x, wy, float(left2[1]) + off_z, max_dist_m=min_cliff_m) if use_cliff else 0.0
    k1 = voxel_cliff_edge_dist_at_world(block, float(right2[0]) + off_x, wy, float(right2[1]) + off_z, max_dist_m=min_cliff_m) if use_cliff else 0.0
    if c0 >= min_clearance_m and c1 >= min_clearance_m and (not use_cliff or (k0 >= min_cliff_m and k1 >= min_cliff_m)):
        return left2, right2
    step_p = max(0.25, cs_blk)
    n_samp = max(3, min(17, int(math.ceil(plen / step_p)) + 1))
    ts = np.linspace(0.0, 1.0, n_samp)
    clrs = [c0]
    cliffs = [k0]
    for t in ts[1:-1]:
        wx = float(left2[0] + seg[0] * t) + off_x
        wz = float(left2[1] + seg[1] * t) + off_z
        clrs.append(voxel_clearance_at_world(block, wx, wy, wz, max_rings=mr, y_tol=0.95))
        if use_cliff:
            cliffs.append(voxel_cliff_edge_dist_at_world(block, wx, wy, wz, max_dist_m=min_cliff_m))
    clrs.append(c1)
    if use_cliff:
        cliffs.append(k1)
        both = [i for i in range(len(ts)) if clrs[i] >= min_clearance_m and cliffs[i] >= min_cliff_m]
        if both:
            return left2 + seg * float(ts[both[0]]), left2 + seg * float(ts[both[-1]])
        if any(k < min_cliff_m for k in cliffs):
            scores = [min(cliffs[i], min_cliff_m) * 2.5 + min(clrs[i], min_clearance_m) for i in range(len(ts))]
            mx_s = max(scores)
            if mx_s > 0.0:
                band = [i for i, sc in enumerate(scores) if sc >= mx_s - 0.06]
                return left2 + seg * float(ts[band[0]]), left2 + seg * float(ts[band[-1]])
    good = [i for i, c in enumerate(clrs) if c >= min_clearance_m]
    if good:
        i0, i1 = good[0], good[-1]
        return left2 + seg * float(ts[i0]), left2 + seg * float(ts[i1])
    mx_c = max(clrs)
    if mx_c <= 0.0:
        mid = 0.5 * (left2 + right2)
        return mid, mid
    best_band = [i for i, c in enumerate(clrs) if c >= mx_c - 0.05]
    return left2 + seg * float(ts[best_band[0]]), left2 + seg * float(ts[best_band[-1]])


def chord_has_wall_clearance(
    block,
    offset: np.ndarray,
    pa2: np.ndarray,
    ya: float,
    pb2: np.ndarray,
    yb: float,
    *,
    min_clearance_m: float = 0.48,
    min_cliff_m: float = 1.15,
    extra_guard=None,
) -> bool:
    """Return True iff chord pa2->pb2 stays on walkable poly>=0 floor with lateral wall clearance (anti-corner-cut)."""
    pa3 = np.array([float(pa2[0]), float(ya), float(pa2[1])], dtype=np.float64)
    pb3 = np.array([float(pb2[0]), float(yb), float(pb2[1])], dtype=np.float64)
    if extra_guard is not None and not extra_guard(pa3, pb3):
        return False
    dh = float(np.linalg.norm(pb2 - pa2))
    if dh <= 0.14:
        return True
    off_x, off_y, off_z = float(offset[0]), float(offset[1]), float(offset[2])
    ux, uz = float(pb2[0] - pa2[0]) / dh, float(pb2[1] - pa2[1]) / dh
    px, pz = -uz, ux
    # Determine required lateral clearance based on endpoint environment (don't reject already-narrow passages)
    ca = voxel_clearance_at_world(block, float(pa2[0]) + off_x, float(ya) + off_y, float(pa2[1]) + off_z, max_rings=2)
    cb = voxel_clearance_at_world(block, float(pb2[0]) + off_x, float(yb) + off_y, float(pb2[1]) + off_z, max_rings=2)
    need_lat = min(min_clearance_m, max(0.26, min(ca, cb))) if dh > 0.14 else 0.0
    n_c = max(2, int(math.ceil(dh / 0.32)))
    y_prev = float(ya) + off_y
    f0, p0 = voxel_walkable_floor_at(block, float(pa2[0]) + off_x, y_prev, float(pa2[1]) + off_z, up=0.95, down=0.95)
    if f0 is not None and p0 >= 0:
        y_prev = float(f0)
    prev_loc = pa3
    for kc in range(1, n_c + 1):
        tc = kc / float(n_c)
        lx = float(pa2[0] + (pb2[0] - pa2[0]) * tc)
        lz = float(pa2[1] + (pb2[1] - pa2[1]) * tc)
        wx, wz = lx + off_x, lz + off_z
        fl, pv = voxel_walkable_floor_at(block, wx, y_prev, wz, up=0.85, down=0.85)
        if fl is None or pv < 0 or abs(float(fl) - y_prev) > 0.55:
            return False
        if need_lat > 0.0 and 0 < kc < n_c:
            for side in (-1.0, 1.0):
                fl_s, pv_s = voxel_walkable_floor_at(
                    block, wx + side * px * need_lat, float(fl), wz + side * pz * need_lat, up=0.85, down=0.85
                )
                if fl_s is None or pv_s < 0:
                    return False
        cur_loc = np.array([lx, float(fl) - off_y, lz], dtype=np.float64)
        if extra_guard is not None and not extra_guard(prev_loc, cur_loc):
            return False
        y_prev = float(fl)
        prev_loc = cur_loc
    # R226r3 (P1 ext-20261210-114658-926802f0): In multi-story buildings (e.g. Ashen Capital m11_05),
    # a 2D chord can descend/ascend onto a different floor directly under/over pb2 and arrive meters off yb.
    # Require the tracked walkable floor at the chord end (kc == n_c) to match yb's floor!
    if abs(y_prev - (float(yb) + off_y)) > 0.95:
        return False
    # R221: prevent string-pull chords from dipping closer to a >5.0m open cliff edge than endpoints
    if float(min_cliff_m) > 0.0 and dh > 0.30 and block is not None:
        ka = voxel_cliff_edge_dist_at_world(block, float(pa2[0]) + off_x, float(ya) + off_y, float(pa2[1]) + off_z, max_dist_m=min_cliff_m)
        kb = voxel_cliff_edge_dist_at_world(block, float(pb2[0]) + off_x, float(yb) + off_y, float(pb2[1]) + off_z, max_dist_m=min_cliff_m)
        if max(ka, kb) >= 0.40:
            n_ck = max(2, int(math.ceil(dh / 0.45)))
            y_ck = float(ya) + off_y
            for kc in range(1, n_ck):
                tc = kc / float(n_ck)
                exp_c = min(1.12, ka * (1.0 - tc) + kb * tc)
                if exp_c < 0.38:
                    continue
                wx_k = float(pa2[0] + (pb2[0] - pa2[0]) * tc) + off_x
                wz_k = float(pa2[1] + (pb2[1] - pa2[1]) * tc) + off_z
                fl_k, _ = voxel_walkable_floor_at(block, wx_k, y_ck, wz_k, up=0.85, down=0.85)
                if fl_k is not None:
                    y_ck = float(fl_k)
                if voxel_cliff_edge_dist_at_world(block, wx_k, y_ck, wz_k, max_dist_m=exp_c) + 0.02 < exp_c:
                    return False
    return True


def pick_max_clearance_portal_point(
    block,
    offset: np.ndarray,
    left2: np.ndarray,
    right2: np.ndarray,
    y_loc: float,
    ref2: np.ndarray,
    *,
    min_cliff_m: float = 1.20,
    extra_guard=None,
) -> np.ndarray:
    """Choose the portal split point maximizing wall clearance (tie-breaking toward ref2), avoiding corner hugs."""
    seg = right2 - left2
    plen = float(np.linalg.norm(seg))
    if plen <= 1e-4 or block is None:
        return 0.5 * (left2 + right2)
    off_x, off_y, off_z = float(offset[0]), float(offset[1]), float(offset[2])
    wy = float(y_loc) + off_y
    n_s = max(5, min(21, int(math.ceil(plen / 0.25)) + 1))
    d_norm = seg / plen
    n_perp = np.array([-float(d_norm[1]) * 0.18, 0.0, float(d_norm[0]) * 0.18], dtype=np.float64)
    # R224: On wide portals (>8m, e.g. circular arenas / broad halls), also sample densely around the
    # orthogonal projection of ref2 onto [left2, right2] and cap clearance bonus so split points stay
    # near the corridor centerline instead of jumping 20-30m sideways chasing marginal clearance.
    t_cands = list(np.linspace(0.0, 1.0, n_s))
    if plen > 8.0:
        t_proj = float(np.clip(np.dot(ref2 - left2, seg) / max(plen * plen, 1e-9), 0.0, 1.0))
        for off_m in (0.0, -0.5, 0.5, -1.0, 1.0, -2.0, 2.0, -3.5, 3.5):
            t_cands.append(float(np.clip(t_proj + off_m / plen, 0.0, 1.0)))
    best_pt = 0.5 * (left2 + right2)
    best_score = -1e9
    for t in t_cands:
        c2 = left2 + seg * float(t)
        if extra_guard is not None:
            p3 = np.array([float(c2[0]), float(y_loc), float(c2[1])], dtype=np.float64)
            if not extra_guard(p3 - n_perp, p3 + n_perp):
                continue
        wx_p, wz_p = float(c2[0]) + off_x, float(c2[1]) + off_z
        clr = voxel_clearance_at_world(block, wx_p, wy, wz_p, max_rings=3, y_tol=0.95)
        k_clr = voxel_cliff_edge_dist_at_world(block, wx_p, wy, wz_p, max_dist_m=min_cliff_m) if float(min_cliff_m) > 0.0 else 0.0
        dist_ref = float(np.linalg.norm(c2 - ref2))
        # Prioritize both wall clearance AND >5.0m cliff-edge clearance strongly; cap bonus on wide portals
        sc = min(clr, 0.75) * 4.0 + min(k_clr, float(min_cliff_m)) * 8.0 - (0.35 if plen > 8.0 else 0.15) * dist_ref
        if sc > best_score:
            best_score = sc
            best_pt = c2
    return best_pt


def smooth_walk_run_by_chord(
    pts_list: list[tuple[np.ndarray, float]],
    is_chord_safe,
    *,
    max_lookahead: int = 128,
    max_flat_dy: float = 1.25,
) -> list[tuple[np.ndarray, float]]:
    """R224: General greedy line-of-sight string-pull across flat continuous walk runs.
    Eliminates zigzags caused by centroid-stepping across thin/wide mesh strips (e.g. flat circular
    boss arenas) while strictly validating every shortcut chord with is_chord_safe (wall clearance,
    cliff-edge clearance, walkable poly>=0 floor, and closed-door guards)."""
    if len(pts_list) <= 2:
        return pts_list
    dense: list[tuple[np.ndarray, float]] = [pts_list[0]]
    for (p0, y0), (p1, y1) in zip(pts_list, pts_list[1:]):
        d = float(np.linalg.norm(p1 - p0))
        if d > 2.5:
            ns = min(12, int(math.ceil(d / 2.0)))
            for k in range(1, ns):
                t = k / float(ns)
                dense.append((p0 + (p1 - p0) * t, float(y0 + (y1 - y0) * t)))
        dense.append((p1, float(y1)))
    n = len(dense)
    cum_len = [0.0] * n
    for k in range(1, n):
        cum_len[k] = cum_len[k - 1] + float(np.linalg.norm(dense[k][0] - dense[k - 1][0]))
    out: list[tuple[np.ndarray, float]] = [dense[0]]
    i = 0
    while i < n - 1:
        pi, yi = dense[i]
        best_j = i + 1
        hi = min(n - 1, i + int(max_lookahead))
        # Fast coarse-to-fine probe (max ~19 raycasts vs 128, finds longest unobstructed chord even past pillars)
        if hi > i + 1:
            step_c = max(4, (hi - i) // 16)
            probes = list(range(hi, i + 1, -step_c))
            if (i + 2) not in probes and (i + 2) <= hi:
                probes.append(i + 2)
            hit_j = -1
            prev_fail = hi
            for j in probes:
                pj, yj = dense[j]
                if abs(yj - yi) > float(max_flat_dy):
                    prev_fail = j
                    continue
                cd = float(np.linalg.norm(pj - pi))
                if (cum_len[j] - cum_len[i]) <= cd * 1.05 + 0.35:
                    prev_fail = j
                    continue
                if is_chord_safe(pi, yi, pj, yj):
                    hit_j = j
                    break
                prev_fail = j
            if hit_j > i + 1:
                lo_b = hit_j
                hi_b = min(hi, prev_fail)
                while lo_b + 1 < hi_b:
                    mid_b = (lo_b + hi_b) // 2
                    pm, ym = dense[mid_b]
                    if abs(ym - yi) <= float(max_flat_dy) and is_chord_safe(pi, yi, pm, ym):
                        lo_b = mid_b
                    else:
                        hi_b = mid_b
                best_j = lo_b
        out.append(dense[best_j])
        i = best_j
    return out


def funnel_string_pull_safe(
    portals: list,
    p_s2: np.ndarray,
    y_s: float,
    p_e2: np.ndarray,
    y_e: float,
    *,
    is_chord_safe,
    pick_split_pt,
    funnel_fn=None,
    arcs: list | None = None,
    emit_point=None,
    _smooth_top: bool = True,
) -> list[tuple[np.ndarray, float]]:
    """Anti-corner-cutting funnel/string-pull: pulls path tight ONLY where every chord preserves wall clearance."""
    if not portals:
        if emit_point is not None:
            emit_point(p_e2, float(y_e), arcs[0] if arcs else None, False)
        return [(p_s2, float(y_s)), (p_e2, float(y_e))]
    # R224: Only invoke wide-arena post-funnel chord smoothing on broad thin-strip arenas (>=6 portals wider
    # than 12m, e.g. Maliketh circular arena), leaving narrow dungeon corridors (Stormveil etc.) on the exact
    # per-arc recursive emit path with zero overhead and exact arc_codes attribution.
    do_wide_smooth = bool(
        _smooth_top
        and len(portals) >= 8
        and sum(1 for lp, rp, _ in portals if float(np.linalg.norm(rp - lp)) > 12.0) >= 6
    )
    if funnel_fn is None:
        try:
            from ernav.blockroute import funnel as funnel_fn
        except Exception:
            funnel_fn = None
    if funnel_fn is not None:
        frun = [(p_s2, p_s2, float(y_s)), *portals, (p_e2, p_e2, float(y_e))]
        fpts = funnel_fn(frun)
        if len(fpts) >= 2:
            all_clear = True
            prev2, prev_y = np.asarray(fpts[0][0], dtype=np.float64), float(fpts[0][1])
            for nxt2_raw, nxt_y_raw in fpts[1:]:
                nxt2 = np.asarray(nxt2_raw, dtype=np.float64)
                nxt_y = float(nxt_y_raw)
                if not is_chord_safe(prev2, prev_y, nxt2, nxt_y):
                    all_clear = False
                    break
                prev2, prev_y = nxt2, nxt_y
            if all_clear:
                out_pts = [(np.asarray(pt, dtype=np.float64), float(yv)) for pt, yv in fpts]
                if do_wide_smooth and len(out_pts) > 2:
                    out_pts = smooth_walk_run_by_chord(out_pts, is_chord_safe)
                arc_first = arcs[0] if arcs else None
                if emit_point is not None:
                    for nxt2, nxt_y in out_pts[1:]:
                        emit_point(nxt2, float(nxt_y), arc_first, True)
                return out_pts
    mid_i = len(portals) // 2
    lp_m, rp_m, ym_m = portals[mid_i]
    pt_m2 = pick_split_pt(lp_m, rp_m, float(ym_m), 0.5 * (p_s2 + p_e2))
    left_arcs = arcs[: max(1, mid_i)] if arcs else None
    right_arcs = arcs[mid_i:] if arcs else None
    sub_emit = None if do_wide_smooth else emit_point
    left_pts = funnel_string_pull_safe(
        portals[:mid_i], p_s2, y_s, pt_m2, float(ym_m),
        is_chord_safe=is_chord_safe, pick_split_pt=pick_split_pt, funnel_fn=funnel_fn,
        arcs=left_arcs, emit_point=sub_emit, _smooth_top=False,
    )
    right_pts = funnel_string_pull_safe(
        portals[mid_i + 1 :], pt_m2, float(ym_m), p_e2, y_e,
        is_chord_safe=is_chord_safe, pick_split_pt=pick_split_pt, funnel_fn=funnel_fn,
        arcs=right_arcs, emit_point=sub_emit, _smooth_top=False,
    )
    merged = left_pts + right_pts[1:]
    if do_wide_smooth:
        if len(merged) > 2:
            merged = smooth_walk_run_by_chord(merged, is_chord_safe)
        if emit_point is not None:
            portal_mids = [0.5 * (lp + rp) for lp, rp, _ in portals] if arcs else []
            n_arcs = len(arcs) if arcs else 0
            for nxt2, nxt_y in merged[1:]:
                arc_sel = arcs[0] if arcs else None
                if n_arcs > 1 and portal_mids:
                    best_ai = min(range(len(portal_mids)), key=lambda k: float(np.linalg.norm(portal_mids[k] - nxt2)))
                    arc_sel = arcs[min(best_ai, n_arcs - 1)]
                emit_point(nxt2, float(nxt_y), arc_sel, True)
    return merged
