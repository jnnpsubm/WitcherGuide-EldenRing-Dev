"""Per-tile lazy-loading shard cache for ERNav overworld links.npz (m60 / m61).

Never modifies read-only prototypes/ERNav/data/* directories.
Stores derived per-source-tile uncompressed .npz shards under:
  <repo_root>/work/ernav-ow-link-shards/<tile_world>-<sig16>/

Each tile shard stores ONLY non-candidate links whose source block (fb) equals
that tile, together with their original row index (orig_idx) so vias.json lookup
and ernav:ow:<j> provenance remain 100% bit-identical to full links.npz loading.
"""
from __future__ import annotations

from collections import OrderedDict
import gzip
import hashlib
import json
import math
import os
import pathlib
import time
import uuid

import numpy as np
import slim_formats as _sf

SHARD_SCHEMA = "ernav-ow-shards-v5-lossless"
BLOCK_SCHEMA = "ernav-ow-blocks-v4-ceil"
_DEFAULT_MAX_CACHED_SHARDS = 48


def _cache_base_dir(repo_root: pathlib.Path) -> pathlib.Path:
    nav_dir = pathlib.Path(__file__).resolve().parent
    portable_root = nav_dir.parents[1] if len(nav_dir.parents) > 1 else nav_dir
    if (portable_root / "manifest" / "features-and-mods.json").is_file():
        return portable_root / "runtime" / "cache"
    if (repo_root / "manifest" / "features-and-mods.json").is_file():
        return repo_root / "runtime" / "cache"
    return repo_root / "work"


def _source_signature(nb: pathlib.Path, tile_world: str) -> str:
    ld = nb / "links" / "foot-default"
    lp = ld / "links.elkz" if (ld / "links.elkz").is_file() else ld / "links.npz"
    mp = nb / "manifest.json"
    h = hashlib.sha256(f"{SHARD_SCHEMA}:{tile_world}".encode("utf-8"))
    h.update(mp.read_bytes())
    st = lp.stat()
    h.update(f"{st.st_size}:{st.st_mtime_ns}".encode("utf-8"))
    return h.hexdigest()[:16]


def shard_dir_for(repo_root: pathlib.Path, nb: pathlib.Path, tile_world: str) -> pathlib.Path:
    sig = _source_signature(nb, tile_world)
    return _cache_base_dir(repo_root) / "ernav-ow-link-shards" / f"{tile_world}-{sig}"


def shards_ready(sdir: pathlib.Path) -> bool:
    return (sdir / "ready.json").is_file() and (sdir / "meta.json").is_file() and (sdir / "tiles").is_dir()


def build_shards(repo_root: pathlib.Path, nb: pathlib.Path, tile_world: str, *, force: bool = False) -> pathlib.Path:
    """Build per-tile uncompressed .npz shards from read-only links.npz (non-candidate links only)."""
    sdir = shard_dir_for(repo_root, nb, tile_world)
    if not force and shards_ready(sdir):
        return sdir

    t0 = time.monotonic()
    _prev_stage = ""
    try:
        import planner_jobs as _pj
        _prev_stage = _pj.get_stage()
        _pj.set_stage("building_ow_shards")
    except Exception:
        _pj = None
    try:
        return _build_shards_inner(sdir, nb, tile_world, t0, force=force)
    finally:
        if _pj is not None:
            _pj.set_stage(_prev_stage)


def _build_shards_inner(sdir: pathlib.Path, nb: pathlib.Path, tile_world: str, t0: float, *, force: bool = False) -> pathlib.Path:
    ld = nb / "links" / "foot-default"
    elkz_p = ld / "links.elkz"
    if elkz_p.is_file():
        z = _sf.decode_links_elkz(elkz_p)
    else:
        z = np.load(ld / "links.npz", allow_pickle=False)
    blocks = [str(x) for x in z["blocks"]]
    types = [str(x) for x in z["types"]]
    statuses = [str(x) for x in z["statuses"]]
    conds = [str(x) for x in z["conds"]]

    cand_code = statuses.index("candidate") if "candidate" in statuses else -1
    spring_like_codes = [
        i for i, t_n in enumerate(types)
        if t_n in ("spiritspring", "torrent_spring_drop", "ladder", "lift", "waygate", "collapse_floor")
    ]
    mf_doc = json.loads((nb / "manifest.json").read_text(encoding="utf-8"))
    raw_mb = mf_doc.get("blocks")
    b_schemas: dict[str, str] = {}
    if isinstance(raw_mb, list):
        for it_m in raw_mb:
            if isinstance(it_m, dict) and "id" in it_m:
                b_schemas[str(it_m["id"])] = str(it_m.get("schema") or "")
    elif isinstance(raw_mb, dict):
        for k_m, it_m in raw_mb.items():
            if isinstance(it_m, dict):
                b_schemas[str(k_m)] = str(it_m.get("schema") or "")
    b3_bis = [bi for bi, b in enumerate(blocks) if b_schemas.get(b) == "ernav-block-3"]

    st_all = z["status"]
    ty_all = z["type"]
    dz_all = z["dz"]
    if cand_code >= 0:
        is_cand = st_all == cand_code
        is_exempt_drop = np.isin(ty_all, spring_like_codes) if spring_like_codes else np.zeros(len(st_all), dtype=bool)
        if len(b3_bis) == len(blocks):
            keep = (~is_cand) | is_exempt_drop | (dz_all >= -19.50)
        elif b3_bis:
            on_b3 = np.isin(z["fb"], b3_bis) | np.isin(z["tb"], b3_bis)
            keep = (~is_cand) | (on_b3 & (is_exempt_drop | (dz_all >= -19.50)))
        else:
            keep = ~is_cand
    else:
        keep = np.ones(len(st_all), dtype=bool)
    orig_idx = np.flatnonzero(keep).astype(np.int32)

    fb = z["fb"][orig_idx].astype(np.uint16)
    tb = z["tb"][orig_idx].astype(np.uint16)
    fp = z["fp"][orig_idx].astype(np.int32)
    tp = z["tp"][orig_idx].astype(np.int32)
    ty = ty_all[orig_idx].astype(np.int8)
    st = st_all[orig_idx].astype(np.int8)
    cond = z["cond"][orig_idx].astype(np.int16)
    dz = dz_all[orig_idx].astype(np.float32)
    ax = z["ax"][orig_idx].astype(np.float32)
    ay = z["ay"][orig_idx].astype(np.float32)
    az = z["az"][orig_idx].astype(np.float32)
    bx = z["bx"][orig_idx].astype(np.float32)
    by = z["by"][orig_idx].astype(np.float32)
    bz = z["bz"][orig_idx].astype(np.float32)
    if hasattr(z, "close"):
        z.close()

    # Stable argsort by fb so each tile slice is contiguous (preserves original row order inside each tile)
    order = np.argsort(fb, kind="mergesort")
    fb_s = fb[order]
    n_blocks = len(blocks)
    counts = np.bincount(fb_s, minlength=n_blocks)
    offsets = np.zeros(n_blocks + 1, dtype=np.int64)
    np.cumsum(counts, out=offsets[1:])

    tmp_dir = sdir.parent / f".{sdir.name}.tmp-{uuid.uuid4().hex[:8]}"
    tiles_dir = tmp_dir / "tiles"
    tiles_dir.mkdir(parents=True, exist_ok=True)

    tile_counts = {}
    for bi, bid in enumerate(blocks):
        a, b = int(offsets[bi]), int(offsets[bi + 1])
        cnt = b - a
        tile_counts[bid] = cnt
        if cnt == 0:
            continue
        sl = order[a:b]
        np.savez(
            tiles_dir / f"{bid}.npz",
            orig_idx=orig_idx[sl],
            tb=tb[sl],
            fp=fp[sl],
            tp=tp[sl],
            type=ty[sl],
            status=st[sl],
            cond=cond[sl],
            dz=dz[sl],
            ax=ax[sl],
            ay=ay[sl],
            az=az[sl],
            bx=bx[sl],
            by=by[sl],
            bz=bz[sl],
        )

    meta = {
        "schema": SHARD_SCHEMA,
        "tile_world": tile_world,
        "source_nb": str(nb),
        "total_non_cand": int(len(orig_idx)),
        "blocks": blocks,
        "types": types,
        "statuses": statuses,
        "conds": conds,
        "tile_counts": tile_counts,
        "built_seconds": round(time.monotonic() - t0, 2),
    }
    (tmp_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    (tmp_dir / "ready.json").write_text(json.dumps({"ok": True, "schema": SHARD_SCHEMA}), encoding="utf-8")

    import shutil
    sdir.parent.mkdir(parents=True, exist_ok=True)
    if sdir.exists():
        if shards_ready(sdir) and not force:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return sdir
        shutil.rmtree(sdir, ignore_errors=True)
    try:
        os.replace(tmp_dir, sdir)
    except OSError:
        if shards_ready(sdir):
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return sdir
        raise
    return sdir


class OverworldLinkShardCache:
    """Bounded LRU reader for per-tile link shards."""

    def __init__(self, sdir: pathlib.Path, max_shards: int = _DEFAULT_MAX_CACHED_SHARDS):
        self.sdir = sdir
        self.tiles_dir = sdir / "tiles"
        self.meta = json.loads((sdir / "meta.json").read_text(encoding="utf-8"))
        self.tile_counts = self.meta.get("tile_counts") or {}
        self.max_shards = max(8, int(max_shards))
        self._cache: OrderedDict[str, dict[str, np.ndarray] | None] = OrderedDict()

    def clear(self) -> None:
        self._cache.clear()

    def get(self, bid: str) -> dict[str, np.ndarray] | None:
        if int(self.tile_counts.get(bid, 0)) <= 0:
            return None
        if bid in self._cache:
            self._cache.move_to_end(bid)
            return self._cache[bid]
        p = self.tiles_dir / f"{bid}.npz"
        if not p.is_file():
            self._cache[bid] = None
            return None
        with np.load(p, allow_pickle=False) as z:
            data = {k: z[k] for k in z.files}
        self._cache[bid] = data
        while len(self._cache) > self.max_shards:
            self._cache.popitem(last=False)
        return data


def block_cache_dir_for(repo_root: pathlib.Path, nb: pathlib.Path, tile_world: str) -> pathlib.Path:
    mp = nb / "manifest.json"
    h = hashlib.sha256(f"{BLOCK_SCHEMA}:{tile_world}".encode("utf-8"))
    h.update(mp.read_bytes())
    return _cache_base_dir(repo_root) / "ernav-ow-block-cache" / f"{tile_world}-{h.hexdigest()[:16]}"


class CompactOwBlock:
    """Drop-in compact NumPy replacement for ernav.blocks.Block (~3MB vs ~180MB JSON dict, 300x faster load)."""

    __slots__ = (
        "id", "ox", "oz", "cs", "bw", "bh", "n",
        "cx", "cy", "cz", "rx0", "rx1", "rz0", "rz1",
        "clr", "native", "schema", "region_cells", "gate", "_gate_items", "B",
        "first", "cells_floor", "cells_ceil",
    )

    def __init__(self, bid: str, npz_path: pathlib.Path):
        self.id = bid
        with np.load(npz_path, allow_pickle=False) as z:
            hdr = z["hdr"]
            self.ox = float(hdr[0])
            self.oz = float(hdr[1])
            self.cs = float(hdr[2])
            self.bw = int(hdr[3])
            self.bh = int(hdr[4])
            self.n = int(hdr[5])
            self.cx = z["cx"].astype(np.float64, copy=False)
            self.cy = z["cy"].astype(np.float64, copy=False)
            self.cz = z["cz"].astype(np.float64, copy=False)
            self.rx0 = z["rx0"].astype(np.float64, copy=False)
            self.rx1 = z["rx1"].astype(np.float64, copy=False)
            self.rz0 = z["rz0"].astype(np.float64, copy=False)
            self.rz1 = z["rz1"].astype(np.float64, copy=False)
            self.clr = z["clr"]
            self.native = z["native"]
            self.schema = str(z["schema"].item()) if "schema" in z else "ernav-block-1"
            self.region_cells = z["region_cells"]
            adj = z["adjacency"]
            self.B = {"adjacency": adj}
            g_pos = z["gate_pos"]
            g_str = z["gate_str"]
            gate = [None] * self.n
            gate_items = []
            for p_i, gs in zip(g_pos, g_str):
                pi_int = int(p_i)
                gs_s = str(gs)
                gate[pi_int] = gs_s
                if gs_s and gs_s != "breakable":
                    gate_items.append((pi_int, gs_s))
            self.gate = gate
            self._gate_items = gate_items
            self.first = z["first"]
            self.cells_floor = z["cells_floor"]
            self.cells_ceil = z["cells_ceil"] if "cells_ceil" in z else None

    def floor_at(self, x: float, y: float, z: float, up: float = 0.45, down: float = 0.45):
        best = None
        cx = int(math.floor((x - self.ox) / self.cs))
        cz = int(math.floor((z - self.oz) / self.cs))
        if 0 <= cx < self.bw and 0 <= cz < self.bh:
            c = cz * self.bw + cx
            k0 = int(self.first[c])
            k1 = int(self.first[c + 1])
            cf = self.cells_floor
            for k in range(k0, k1):
                f = float(cf[k])
                if -down <= f - y <= up and (best is None or abs(f - y) < abs(best - y)):
                    best = f
        return best


def ensure_compact_block(
    repo_root: pathlib.Path,
    nb: pathlib.Path,
    tile_world: str,
    bid: str,
    BlockCls,
    *,
    fallback_nb: pathlib.Path | None = None,
) -> CompactOwBlock | None:
    """Return CompactOwBlock from binary .npz cache, converting block.json.gz lazily on first miss."""
    src_root = nb if _sf.has_ernav_block(nb / "blocks" / bid) else (fallback_nb if fallback_nb is not None else nb)
    eb_p = src_root / "blocks" / bid / "block.eblk"
    ec_p = src_root / "blocks" / bid / "cellmap.ecmp"
    if eb_p.is_file() and ec_p.is_file():
        dec = _sf.decode_block_eblk(eb_p.read_bytes())
        _ec_raw = ec_p.read_bytes()
        _ceil_omitted = bool(len(_ec_raw) >= 36 and (__import__("struct").unpack_from("<I", _ec_raw, 32)[0] & _sf.ECMP_FLAG_OMIT_CEIL))
        _, _, first_c, cells_c = _sf.decode_cellmap_ecmp(_ec_raw, need_poly=False)
        obj = object.__new__(CompactOwBlock)
        obj.id = bid
        obj.ox, obj.oz, obj.cs = dec["ox"], dec["oz"], dec["cs"]
        obj.bw, obj.bh, obj.n = dec["bw"], dec["bh"], dec["n"]
        obj.cx, obj.cy, obj.cz = dec["cx"], dec["cy"], dec["cz"]
        obj.rx0, obj.rx1, obj.rz0, obj.rz1 = dec["rx0"], dec["rx1"], dec["rz0"], dec["rz1"]
        obj.clr = dec["clr"]
        obj.native = dec["native"]
        obj.schema = dec["meta"]["schema"]
        obj.region_cells = dec["region_cells"].astype(np.int32, copy=False)
        obj.B = {"adjacency": dec["adjacency"]}
        obj.gate = dec["gate"]
        obj._gate_items = dec["gate_items"]
        obj.first = first_c
        obj.cells_floor = np.ascontiguousarray(cells_c["floor"], dtype=np.float32)
        obj.cells_ceil = None if _ceil_omitted else np.ascontiguousarray(cells_c["ceil"], dtype=np.float32)
        return obj
    src_p = src_root / "blocks" / bid / "block.json.gz"
    if not src_p.is_file():
        return None
    st_src = src_p.stat()
    src_sig = hashlib.sha256(f"{st_src.st_size}:{st_src.st_mtime_ns}".encode("utf-8")).hexdigest()[:10]
    cdir = block_cache_dir_for(repo_root, nb, tile_world)
    out_p = cdir / f"{bid}-{src_sig}.npz"
    if not out_p.is_file():
        blk = BlockCls(bid, root=src_root)
        cdir.mkdir(parents=True, exist_ok=True)
        adj = np.array(blk.B["adjacency"], dtype=np.int32).reshape(-1, 2) if blk.B.get("adjacency") else np.zeros((0, 2), dtype=np.int32)
        g_pos = [i for i, g in enumerate(blk.gate) if g]
        g_str = [str(blk.gate[i]) for i in g_pos]
        tmp_p = cdir / f".{bid}.{uuid.uuid4().hex[:8]}.tmp.npz"
        np.savez(
            tmp_p,
            hdr=np.array([blk.ox, blk.oz, blk.cs, blk.bw, blk.bh, blk.n], dtype=np.float64),
            cx=blk.cx.astype(np.float64),
            cy=blk.cy.astype(np.float64),
            cz=blk.cz.astype(np.float64),
            rx0=blk.rx0.astype(np.float64),
            rx1=blk.rx1.astype(np.float64),
            rz0=blk.rz0.astype(np.float64),
            rz1=blk.rz1.astype(np.float64),
            clr=blk.clr.astype(np.int8),
            native=blk.native.astype(bool),
            schema=np.array(str(blk.B.get("schema") or "ernav-block-1")),
            region_cells=blk.region_cells.astype(np.int32),
            adjacency=adj,
            gate_pos=np.array(g_pos, dtype=np.int32),
            gate_str=np.array(g_str, dtype=str) if g_str else np.array([], dtype="<U1"),
            first=np.ascontiguousarray(blk.first, dtype=np.int32),
            cells_floor=np.ascontiguousarray(blk.cells["floor"], dtype=np.float32),
            cells_ceil=np.ascontiguousarray(blk.cells["ceil"], dtype=np.float32),
        )
        try:
            os.replace(tmp_p, out_p)
        except OSError:
            if tmp_p.exists():
                tmp_p.unlink(missing_ok=True)
            if not out_p.is_file():
                raise
    return CompactOwBlock(bid, out_p)

