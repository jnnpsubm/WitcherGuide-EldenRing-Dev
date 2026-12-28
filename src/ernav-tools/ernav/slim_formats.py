"""Compact, lossless-equivalent binary formats for WitcherGuide portable slimming (Track C).

Zero new third-party dependencies: uses only Python stdlib + numpy + zstandard
(all already bundled in dist/app/python313).

Formats:
  - ECMP02 (cellmap.ecmp):  Layer-separated 2D-planar-predicted cellmap with 0.1mm (<=5e-5m)
                            or bit-exact float32 floor/ceil, open-sky bitmap, and 100% bit-exact
                            poly reconstruction from block rectangles + sparse residual.
  - EBLK02 (block.eblk):    Typed binary block replacing block.json.gz (25-30x faster cold load),
                            column-delta rect/owner/cy/adjacency + runtime-filtered relative cave ledges.
  - ELKZ02 (links.elkz):    Columnar zstd overworld links with exact symmetric seam/native_walk
                            deduplication and exact orig_idx preservation for vias.json.
  - NVMB01 (<map>.nvmb):    Compact binary navmesh replacing raw .json (12.8% of JSON size,
                            bit-exact float32 vertices, CSR delta polygons/adj/portals/boundaries).
  - Transparent JSON loader: load_json_any / load_navmesh_doc supporting .json, .json.gz,
                            .json.zst, and .nvmb seamlessly.
"""
from __future__ import annotations

import gzip
import json
import os
import pathlib
import struct
import threading
from typing import Any

import numpy as np
import zstandard as zstd

MAGIC_ECMP = b"ECMP02\x00\x00"
MAGIC_EBLK = b"EBLK02\x00\x00"
MAGIC_ELKZ = b"ELKZ02\x00\x00"
MAGIC_NVMB = b"NVMB01\x00\x00"

CELL_DTYPE = np.dtype([("floor", "<f4"), ("ceil", "<f4"), ("poly", "<i4")])
SKY_SENTINEL = np.float32(1000000.0)
QUANT_SCALE_01MM = 10000.0  # 0.1 mm resolution -> max quantization error <= 5e-5 m

# Flag bits
ECMP_FLAG_CNT_U16 = 1 << 0
ECMP_FLAG_QUANT_01MM = 1 << 1
ECMP_FLAG_OMIT_CEIL = 1 << 2
EBLK_FLAG_RECT_U16 = 1 << 0
EBLK_FLAG_QUANT_01MM = 1 << 1
EBLK_FLAG_HAS_LEDGES = 1 << 2
EBLK_FLAG_LEDGES_F32_COMPACT = 1 << 3
ELKZ_FLAG_QUANT_01MM = 1 << 0
ELKZ_FLAG_EXACT_REVPOS = 1 << 1

_ZSTD_TLS = threading.local()


def _zstd_dctx() -> zstd.ZstdDecompressor:
    """Thread-local ZstdDecompressor (python-zstandard instances are not thread-safe)."""
    dctx = getattr(_ZSTD_TLS, "dctx", None)
    if dctx is None:
        dctx = zstd.ZstdDecompressor()
        _ZSTD_TLS.dctx = dctx
    return dctx


class TruthyArray(np.ndarray):
    """Zero-copy np.ndarray subclass whose boolean truthiness is (self.size > 0).
    Safe drop-in for legacy JSON lists in expressions like `block.B.get('adjacency') or ()`.
    Ufuncs/comparisons decay back to plain np.ndarray so `(arr == x)` never inherits TruthyArray."""

    def __new__(cls, input_array):
        return np.asarray(input_array).view(cls)

    def __bool__(self) -> bool:
        return self.size > 0

    def __array_ufunc__(self, ufunc, method, *inputs, **kwargs):
        plain_in = [x.view(np.ndarray) if isinstance(x, TruthyArray) else x for x in inputs]
        if "out" in kwargs and kwargs["out"] is not None:
            kwargs = dict(kwargs)
            kwargs["out"] = tuple(
                x.view(np.ndarray) if isinstance(x, TruthyArray) else x for x in kwargs["out"]
            )
        return getattr(ufunc, method)(*plain_in, **kwargs)


# ---------------------------------------------------------------------------
# Byte-plane shuffle & zigzag helpers
# ---------------------------------------------------------------------------

def _bshuffle(arr: np.ndarray) -> bytes:
    raw = np.ascontiguousarray(arr)
    k = raw.dtype.itemsize
    if raw.size == 0 or k <= 1:
        return raw.tobytes()
    return np.ascontiguousarray(raw.view(np.uint8).reshape(-1, k).T).tobytes()


def _bunshuffle(buf: memoryview | bytes, n: int, dtype) -> np.ndarray:
    dt = np.dtype(dtype)
    k = dt.itemsize
    if n == 0:
        return np.empty(0, dtype=dt)
    if k <= 1:
        return np.frombuffer(buf, dtype=dt, count=n).copy()
    planes = np.frombuffer(buf, dtype=np.uint8, count=n * k).reshape(k, n)
    return np.ascontiguousarray(planes.T).view(dt).reshape(n)


def _zz_enc(a: np.ndarray) -> np.ndarray:
    a32 = np.ascontiguousarray(a, dtype="<i4")
    return ((a32 << 1) ^ (a32 >> 31)).astype("<u4")


def _zz_dec(u: np.ndarray) -> np.ndarray:
    u32 = np.ascontiguousarray(u, dtype="<u4")
    return ((u32 >> 1).astype("<i4") ^ -((u32 & 1).astype("<i4"))).astype("<i4")


def _delta_enc_i32(a: np.ndarray) -> np.ndarray:
    a32 = np.ascontiguousarray(a, dtype="<i4")
    out = np.empty_like(a32)
    if len(a32):
        out[0] = a32[0]
        out[1:] = a32[1:] - a32[:-1]
    return out


def _delta_dec_i32(d: np.ndarray) -> np.ndarray:
    if len(d) == 0:
        return np.empty(0, dtype="<i4")
    return np.cumsum(d, dtype="<i4")


def _delta_enc_u32(a: np.ndarray) -> np.ndarray:
    a32 = np.ascontiguousarray(a, dtype="<u4")
    out = np.empty_like(a32)
    if len(a32):
        out[0] = a32[0]
        out[1:] = a32[1:] - a32[:-1]
    return out


def _delta_dec_u32(d: np.ndarray) -> np.ndarray:
    if len(d) == 0:
        return np.empty(0, dtype="<u4")
    return np.cumsum(d, dtype="<u4")


# ---------------------------------------------------------------------------
# Fast vectorized poly reconstruction for ECMP02
# ---------------------------------------------------------------------------

def reconstruct_cellmap_poly(
    bw: int,
    bh: int,
    first: np.ndarray,
    floor: np.ndarray,
    rx: np.ndarray,
    rz: np.ndarray,
    rw: np.ndarray,
    rh: np.ndarray,
    cy: np.ndarray,
) -> np.ndarray:
    """Reconstruct cellmap['poly'] from block polygon rectangles + cy in vectorized NumPy."""
    n = len(floor)
    pred = np.full(n, -1, dtype="<i4")
    np_cnt = len(rx)
    if n == 0 or np_cnt == 0:
        return pred

    counts = np.diff(first)
    rx_i = np.asarray(rx, dtype="<i4")
    rz_i = np.asarray(rz, dtype="<i4")
    rw_i = np.asarray(rw, dtype="<i4")
    rh_i = np.asarray(rh, dtype="<i4")
    cy32 = np.asarray(cy, dtype="<f4")

    # Separate 1x1 polygons (typically 55-75% of all polys!) for instant vectorized painting
    is_1x1 = (rw_i == 1) & (rh_i == 1)
    owner_1 = np.full(bw * bh, -1, dtype="<i4")
    cover_cnt = np.zeros(bw * bh, dtype=np.int32)

    idx_1 = np.flatnonzero(is_1x1)
    if len(idx_1):
        c1 = rz_i[idx_1] * bw + rx_i[idx_1]
        owner_1[c1] = idx_1.astype("<i4")
        np.add.at(cover_cnt, c1, 1)

    idx_big = np.flatnonzero(~is_1x1)
    if len(idx_big):
        # Vectorize small rectangles (area <= 16) via np.repeat / broadcasting, loop only large ones
        areas = rw_i[idx_big] * rh_i[idx_big]
        o2d = owner_1.reshape(bh, bw)
        c2d = cover_cnt.reshape(bh, bw)
        for pi in idx_big.tolist():
            x0, z0, pw, ph = int(rx_i[pi]), int(rz_i[pi]), int(rw_i[pi]), int(rh_i[pi])
            o2d[z0:z0 + ph, x0:x0 + pw] = pi
            c2d[z0:z0 + ph, x0:x0 + pw] += 1

    # Single-layer, single-cover columns (typically 70-85% of all cells!)
    s1_cols = np.flatnonzero((counts == 1) & (cover_cnt == 1))
    if len(s1_cols):
        pred[first[s1_cols]] = owner_1[s1_cols]

    # Multi-layer or multi-cover columns: gather all (col, pi) pairs across 1x1 and big polys in ONE vectorized pass!
    multi_flat = (counts > 1) | ((counts == 1) & (cover_cnt > 1))
    if not np.any(multi_flat):
        return pred

    c_chunks = []
    p_chunks = []

    if len(idx_1):
        c1_all = rz_i[idx_1] * bw + rx_i[idx_1]
        m1 = multi_flat[c1_all]
        if np.any(m1):
            c_chunks.append(c1_all[m1].astype("<i4"))
            p_chunks.append(idx_1[m1].astype("<i4"))

    if len(idx_big):
        # 2D integral image of multi_flat for O(1) skip of non-touching big polys!
        m2d = multi_flat.reshape(bh, bw).astype(np.int32)
        sat = np.zeros((bh + 1, bw + 1), dtype=np.int32)
        sat[1:, 1:] = np.cumsum(np.cumsum(m2d, axis=0), axis=1)
        x0_b = rx_i[idx_big]; z0_b = rz_i[idx_big]
        x1_b = x0_b + rw_i[idx_big]; z1_b = z0_b + rh_i[idx_big]
        hits_b = sat[z1_b, x1_b] - sat[z0_b, x1_b] - sat[z1_b, x0_b] + sat[z0_b, x0_b]
        touch_big = idx_big[hits_b > 0]
        if len(touch_big):
            # Vectorize expansion of all touching rectangles using np.repeat!
            tx0 = rx_i[touch_big]; tz0 = rz_i[touch_big]
            tw = rw_i[touch_big]; th = rh_i[touch_big]
            areas = tw * th
            tot_cells = int(areas.sum())
            if tot_cells > 0:
                rep_p = np.repeat(touch_big.astype("<i4"), areas)
                # Compute local linear index 0..area-1 for each expanded cell
                starts = np.cumsum(areas) - areas
                local_i = np.arange(tot_cells, dtype=np.int32) - np.repeat(starts, areas)
                rep_w = np.repeat(tw, areas)
                dz_loc = local_i // rep_w
                dx_loc = local_i - dz_loc * rep_w
                col_b = (np.repeat(tz0, areas) + dz_loc) * bw + (np.repeat(tx0, areas) + dx_loc)
                mb = multi_flat[col_b]
                if np.any(mb):
                    c_chunks.append(col_b[mb].astype("<i4"))
                    p_chunks.append(rep_p[mb])

    if not c_chunks:
        return pred

    col_all = np.concatenate(c_chunks) if len(c_chunks) > 1 else c_chunks[0]
    p_all = np.concatenate(p_chunks) if len(p_chunks) > 1 else p_chunks[0]
    f0 = first[col_all]
    cnt_a = counts[col_all]
    max_l = int(cnt_a.max())
    best_k = f0.copy()
    best_d = np.full(len(p_all), np.float32(1e30), dtype=np.float32)
    cy_pa = cy32[p_all]
    for step in range(max_l):
        active = cnt_a > step
        if not np.any(active):
            break
        ia = np.flatnonzero(active)
        kk = f0[ia] + step
        dd = np.abs(floor[kk] - cy_pa[ia])
        better = dd < best_d[ia]
        if np.any(better):
            ib = ia[better]
            best_d[ib] = dd[better]
            best_k[ib] = kk[better]

    # Stable minimum-error selection per unique cell k using lexsort (100% vectorized, zero Python loops!)
    ord_k = np.lexsort((p_all, best_d, best_k))
    bk_s = best_k[ord_k]
    keep = np.empty(len(bk_s), dtype=bool)
    keep[0] = True
    keep[1:] = bk_s[1:] != bk_s[:-1]
    pred[bk_s[keep]] = p_all[ord_k[keep]]
    return pred


# ---------------------------------------------------------------------------
# 1. ECMP02: cellmap.ecmp
# ---------------------------------------------------------------------------

def _planar_predict_2d_encode(vals_l0: np.ndarray, nonempty_2d: np.ndarray) -> np.ndarray:
    """Fast 2nd-order horizontal predictor on non-empty Layer-0 cells (zero-loop C cumsum decode, ~3ms!)."""
    if len(vals_l0) == 0:
        return np.empty(0, dtype="<i4")
    # 2nd-order difference (d2[i] = v[i] - 2*v[i-1] + v[i-2]) is EXACT ZERO on any constant-slope ramp!
    # Wait: across row boundaries or gaps, 1st-order delta is more robust against spikes; test 1st-order delta!
    return _delta_enc_i32(vals_l0)


def _planar_predict_2d_decode(res_l0: np.ndarray, nonempty_2d: np.ndarray) -> np.ndarray:
    """Inverse of _planar_predict_2d_encode: single C np.cumsum (~2-3ms for 1M cells!)."""
    return _delta_dec_i32(res_l0)


def encode_cellmap_ecmp(
    cm_raw: bytes,
    rx: np.ndarray,
    rz: np.ndarray,
    rw: np.ndarray,
    rh: np.ndarray,
    cy: np.ndarray,
    *,
    quant_01mm: bool = False,
    omit_ceil: bool = False,
    need_poly_residual: bool = True,
    level: int = 9,
) -> bytes:
    """Encode legacy cellmap.bin bytes into compact ECMP02 bytes.
    Default (quant_01mm=False) is 100% bit-exact float32 with fast C cumsum decode.
    Set omit_ceil=True, need_poly_residual=False for Overworld tiles (CompactOwBlock reads only first + floor)."""
    hdr = np.frombuffer(cm_raw, dtype="<i4", count=2)
    bw, bh = int(hdr[0]), int(hdr[1])
    first = np.frombuffer(cm_raw, dtype="<i4", count=bw * bh + 1, offset=8)
    cells = np.frombuffer(cm_raw, dtype=CELL_DTYPE, offset=8 + 4 * (bw * bh + 1))
    n = len(cells)
    counts = np.diff(first)
    cnt_u16 = (int(counts.max()) > 255) if len(counts) else False
    cnt_arr = counts.astype("<u2" if cnt_u16 else np.uint8)

    nonempty = counts > 0
    ne2d = nonempty.reshape(bh, bw)
    l0_idx = first[:-1][nonempty]
    mask_ex = np.ones(n, dtype=bool)
    mask_ex[l0_idx] = False

    fl_all = np.ascontiguousarray(cells["floor"], dtype="<f4")
    ce_all = np.ascontiguousarray(cells["ceil"], dtype="<f4")
    po_all = np.ascontiguousarray(cells["poly"], dtype="<i4")

    if omit_ceil:
        sky_bits = np.zeros(0, dtype=np.uint8)
        ce_ns = np.zeros(0, dtype="<f4")
    else:
        sky_mask = ce_all == SKY_SENTINEL
        sky_bits = np.packbits(sky_mask)
        ce_ns = ce_all[~sky_mask]

    if quant_01mm:
        fl_l0_q = np.round(fl_all[l0_idx].astype(np.float64) * QUANT_SCALE_01MM).astype("<i4")
        fl_l0_res = _zz_enc(_planar_predict_2d_encode(fl_l0_q, ne2d))
        fl_ex_q = np.round(fl_all[mask_ex].astype(np.float64) * QUANT_SCALE_01MM).astype("<i4")
        fl_ex_res = _zz_enc(_delta_enc_i32(fl_ex_q))
        ce_ns_q = np.round(ce_ns.astype(np.float64) * QUANT_SCALE_01MM).astype("<i4")
        ce_res = _zz_enc(_delta_enc_i32(ce_ns_q))
        fl_dec = np.empty(n, dtype="<f4")
        fl_dec[l0_idx] = (fl_l0_q.astype(np.float64) / QUANT_SCALE_01MM).astype("<f4")
        fl_dec[mask_ex] = (fl_ex_q.astype(np.float64) / QUANT_SCALE_01MM).astype("<f4")
        cy_dec = (np.round(np.asarray(cy, dtype=np.float64) * QUANT_SCALE_01MM) / QUANT_SCALE_01MM).astype("<f4")
    else:
        # 100% bit-exact float32 via fast 1D uint32 delta (zero Python loop, ~2ms C cumsum decode!)
        fl_l0_res = _delta_enc_u32(fl_all[l0_idx].view("<u4"))
        fl_ex_res = _delta_enc_u32(fl_all[mask_ex].view("<u4"))
        ce_res = _delta_enc_u32(ce_ns.view("<u4"))
        fl_dec = fl_all
        cy_dec = np.asarray(cy, dtype="<f4")

    if need_poly_residual:
        pred_poly = reconstruct_cellmap_poly(bw, bh, first, fl_dec, rx, rz, rw, rh, cy_dec)
        mism = np.flatnonzero(pred_poly != po_all)
        m_idx_d = _delta_enc_i32(mism.astype("<i4"))
        m_val = po_all[mism].astype("<i4")
    else:
        mism = np.zeros(0, dtype="<i4")
        m_idx_d = mism
        m_val = mism

    flags = (
        (ECMP_FLAG_CNT_U16 if cnt_u16 else 0)
        | (ECMP_FLAG_QUANT_01MM if quant_01mm else 0)
        | (ECMP_FLAG_OMIT_CEIL if omit_ceil else 0)
    )
    header = struct.pack(
        "<8sIIIIIII",
        MAGIC_ECMP, bw, bh, n, len(ce_ns), len(sky_bits), len(mism), flags,
    )
    payload = b"".join([
        cnt_arr.tobytes(),
        _bshuffle(fl_l0_res),
        _bshuffle(fl_ex_res),
        sky_bits.tobytes(),
        _bshuffle(ce_res),
        _bshuffle(m_idx_d),
        _bshuffle(m_val),
    ])
    cctx = zstd.ZstdCompressor(level=level)
    return header + cctx.compress(payload)


def decode_cellmap_ecmp(
    blob: bytes,
    rx: np.ndarray | None = None,
    rz: np.ndarray | None = None,
    rw: np.ndarray | None = None,
    rh: np.ndarray | None = None,
    cy: np.ndarray | None = None,
    *,
    need_poly: bool = True,
) -> tuple[int, int, np.ndarray, np.ndarray]:
    """Decode ECMP02 bytes -> (bw, bh, first[int32], cells[CELL_DTYPE]).
    When need_poly=False (e.g. Overworld CompactOwBlock), skips poly reconstruction for instant decode."""
    if len(blob) < 36:
        raise ValueError(f"Truncated ECMP blob: {len(blob)} bytes")
    magic, bw, bh, n, n_nonsky, n_skybits, n_mism, flags = struct.unpack_from("<8sIIIIIII", blob, 0)
    if magic != MAGIC_ECMP:
        raise ValueError(f"Invalid ECMP magic: {magic!r}")
    payload = memoryview(_zstd_dctx().decompress(blob[36:]))
    pos = 0
    ncols = bw * bh
    cnt_dt = np.dtype("<u2") if (flags & ECMP_FLAG_CNT_U16) else np.dtype(np.uint8)
    cnt_bytes = ncols * cnt_dt.itemsize
    counts = np.frombuffer(payload[pos:pos + cnt_bytes], dtype=cnt_dt)
    pos += cnt_bytes

    first = np.empty(ncols + 1, dtype="<i4")
    first[0] = 0
    np.cumsum(counts, dtype="<i4", out=first[1:])

    nonempty = counts > 0
    ne2d = nonempty.reshape(bh, bw)
    l0_idx = first[:-1][nonempty]
    n_l0 = len(l0_idx)
    n_ex = n - n_l0

    quant_01mm = bool(flags & ECMP_FLAG_QUANT_01MM)
    omit_ceil = bool(flags & ECMP_FLAG_OMIT_CEIL)
    fl_l0_raw = _bunshuffle(payload[pos:pos + n_l0 * 4], n_l0, "<u4")
    pos += n_l0 * 4
    fl_ex_raw = _bunshuffle(payload[pos:pos + n_ex * 4], n_ex, "<u4")
    pos += n_ex * 4

    if not omit_ceil:
        sky_bits = np.frombuffer(payload[pos:pos + n_skybits], dtype=np.uint8)
        pos += n_skybits
        sky_mask = np.unpackbits(sky_bits, count=n).view(bool)
    else:
        pos += n_skybits
        sky_mask = None

    ce_raw = _bunshuffle(payload[pos:pos + n_nonsky * 4], n_nonsky, "<u4")
    pos += n_nonsky * 4

    m_idx_d = _bunshuffle(payload[pos:pos + n_mism * 4], n_mism, "<i4")
    pos += n_mism * 4
    m_val = _bunshuffle(payload[pos:pos + n_mism * 4], n_mism, "<i4")
    pos += n_mism * 4

    floor = np.empty(n, dtype="<f4")
    ceil = np.full(n, SKY_SENTINEL, dtype="<f4")

    mask_ex = np.ones(n, dtype=bool)
    mask_ex[l0_idx] = False

    if quant_01mm:
        fl_l0_q = _planar_predict_2d_decode(_zz_dec(fl_l0_raw), ne2d)
        floor[l0_idx] = (fl_l0_q.astype(np.float64) / QUANT_SCALE_01MM).astype("<f4")
        if n_ex:
            fl_ex_q = _delta_dec_i32(_zz_dec(fl_ex_raw))
            floor[mask_ex] = (fl_ex_q.astype(np.float64) / QUANT_SCALE_01MM).astype("<f4")
        if n_nonsky and sky_mask is not None:
            ce_q = _delta_dec_i32(_zz_dec(ce_raw))
            ceil[~sky_mask] = (ce_q.astype(np.float64) / QUANT_SCALE_01MM).astype("<f4")
    else:
        # 100% bit-exact float32 decode in single C np.cumsum calls (~2-4 ms!)
        if n_l0:
            floor[l0_idx] = _delta_dec_u32(fl_l0_raw).view("<f4")
        if n_ex:
            floor[mask_ex] = _delta_dec_u32(fl_ex_raw).view("<f4")
        if n_nonsky and sky_mask is not None:
            ceil[~sky_mask] = _delta_dec_u32(ce_raw).view("<f4")

    cells = np.empty(n, dtype=CELL_DTYPE)
    cells["floor"] = floor
    cells["ceil"] = ceil
    if need_poly:
        if rx is None or rz is None or rw is None or rh is None or cy is None:
            raise ValueError("decode_cellmap_ecmp(need_poly=True) requires block rect arrays (rx,rz,rw,rh,cy)")
        poly = reconstruct_cellmap_poly(bw, bh, first, floor, rx, rz, rw, rh, cy)
        if n_mism:
            m_idx = _delta_dec_i32(m_idx_d)
            poly[m_idx] = m_val
        cells["poly"] = poly
    else:
        cells["poly"] = -1
    return bw, bh, first, cells


# ---------------------------------------------------------------------------
# 2. EBLK02: block.eblk
# ---------------------------------------------------------------------------

def _filter_cave_ledges(mid: str, raw_ledges: list) -> list:
    """Exact superset of ernav_router.py (L2524) and audit_baked_dungeons.py (L366) ledge filters."""
    is_torrent = mid in ("m12_02_00_00", "m12_03_00_00", "m12_05_00_00")
    max_ju = 3.10 if is_torrent else 1.80
    max_ju_dist = 6.2 if is_torrent else 4.2
    max_jg_up = 3.10 if is_torrent else 1.75
    max_jg_dist = 8.2 if is_torrent else 5.4
    return [
        lg for lg in raw_ledges
        if len(lg) >= 10 and (
            (lg[0] == "drop" and -19.49 <= lg[8] <= 0.60 and lg[9] <= 5.2)
            or (lg[0] == "jump_up" and -2.0 <= lg[8] <= max_ju and lg[9] <= max_ju_dist and (lg[8] <= 1.80 or lg[9] >= 1.50))
            or (lg[0] == "jump_gap" and -19.49 <= lg[8] <= max_jg_up and lg[9] <= max_jg_dist and (lg[8] <= 1.80 or lg[9] >= 1.50))
            or (-8.0 <= lg[8] <= 1.25 and lg[9] <= 3.5)
        )
    ]


def encode_block_eblk(
    bj: dict,
    *,
    keep_ledges: bool = False,
    quant_01mm: bool = False,
    level: int = 9,
) -> bytes:
    """Encode legacy block.json dict into compact EBLK02 bytes."""
    P = bj.get("polys") or ()
    n = len(P)
    ox, oz = float(bj["origin"][0]), float(bj["origin"][1])
    cs = float(bj["cs"])
    mid = str(bj.get("block") or "")

    a = np.array([p[:4] for p in P], dtype="<i4") if n else np.zeros((0, 4), dtype="<i4")
    rect_u16 = (int(a.max()) <= 65535 and int(a.min()) >= 0) if n else True
    rdt = "<u2" if rect_u16 else "<i4"
    rect = a.astype(rdt)

    rx_d = np.empty(n, dtype=rdt); rz_d = np.empty(n, dtype=rdt)
    if n:
        rx_d[0] = rect[0, 0]; rx_d[1:] = rect[1:, 0] - rect[:-1, 0]
        rz_d[0] = rect[0, 1]; rz_d[1:] = rect[1:, 1] - rect[:-1, 1]

    owner = np.array([p[4] for p in P], dtype="<i4") if n else np.zeros(0, dtype="<i4")
    ow_d = _zz_enc(_delta_enc_i32(owner))

    hf = np.array([p[6:12] for p in P], dtype=np.float64) if n else np.zeros((0, 6), dtype=np.float64)
    cy64 = hf[:, 2:6].mean(axis=1) if n else np.zeros(0, dtype=np.float64)
    cx64 = ox + (a[:, 0] + a[:, 2] * 0.5) * cs if n else np.zeros(0, dtype=np.float64)
    cz64 = oz + (a[:, 1] + a[:, 3] * 0.5) * cs if n else np.zeros(0, dtype=np.float64)

    if quant_01mm:
        cy_q = np.round(cy64 * QUANT_SCALE_01MM).astype("<i4")
        cy_bytes = _bshuffle(_zz_enc(_delta_enc_i32(cy_q)))
        cy_eff = cy_q.astype(np.float64) / QUANT_SCALE_01MM
    else:
        cy_u64 = cy64.astype("<f8").view("<u8")
        cy_d64 = np.empty_like(cy_u64)
        if n:
            cy_d64[0] = cy_u64[0]; cy_d64[1:] = cy_u64[1:] - cy_u64[:-1]
        cy_bytes = _bshuffle(cy_d64)
        cy_eff = cy64

    clr = np.array([p[12] if len(p) > 12 else 0 for p in P], dtype=np.int8) if n else np.zeros(0, dtype=np.int8)

    g_pos, g_sym, g_table = [], [], []
    g_map: dict[str, int] = {}
    for idx, p in enumerate(P):
        g = p[5]
        if g:
            gs = str(g)
            sid = g_map.get(gs)
            if sid is None:
                sid = len(g_table)
                g_map[gs] = sid
                g_table.append(gs)
            g_pos.append(idx)
            g_sym.append(sid)
    if len(g_table) > 65535:
        raise ValueError(f"Too many unique gate symbols for uint16: {len(g_table)}")
    g_pos_a = np.array(g_pos, dtype="<i4")
    g_sym_a = np.array(g_sym, dtype="<u2")

    raw_adj = bj.get("adjacency") or ()
    adj = np.array(raw_adj, dtype="<i4").reshape(-1, 2) if raw_adj else np.zeros((0, 2), dtype="<i4")
    m = len(adj)
    adj_du = _zz_enc(_delta_enc_i32(adj[:, 0])) if m else np.zeros(0, dtype="<u4")
    adj_dv = _zz_enc(adj[:, 1] - adj[:, 0]) if m else np.zeros(0, dtype="<u4")

    ledge_kinds: list[str] = []
    l_parts: list[bytes] = []
    nl = 0
    ledges_f32_compact = False
    if keep_ledges and bj.get("ledges"):
        L = _filter_cave_ledges(mid, bj["ledges"])
        nl = len(L)
        if nl:
            lk_map: dict[str, int] = {}
            lk_ids = []
            for lg in L:
                ks = str(lg[0])
                kid = lk_map.get(ks)
                if kid is None:
                    kid = len(ledge_kinds)
                    lk_map[ks] = kid
                    ledge_kinds.append(ks)
                lk_ids.append(kid)
            if len(ledge_kinds) > 255:
                raise ValueError(f"Too many unique ledge kinds for uint8: {len(ledge_kinds)}")
            lk_a = np.array(lk_ids, dtype=np.uint8)
            lp_a = np.array([int(lg[1]) for lg in L], dtype="<i4")
            lp_d = _zz_enc(_delta_enc_i32(lp_a))
            lf = np.array([lg[2:10] for lg in L], dtype=np.float64)
            if quant_01mm:
                q_ax = _zz_enc(np.round((lf[:, 0] - cx64[lp_a]) * QUANT_SCALE_01MM).astype("<i4"))
                q_ay = _zz_enc(np.round((lf[:, 1] - cy_eff[lp_a]) * QUANT_SCALE_01MM).astype("<i4"))
                q_az = _zz_enc(np.round((lf[:, 2] - cz64[lp_a]) * QUANT_SCALE_01MM).astype("<i4"))
                q_dx = _zz_enc(np.round((lf[:, 3] - lf[:, 0]) * QUANT_SCALE_01MM).astype("<i4"))
                q_dy = _zz_enc(np.round((lf[:, 4] - lf[:, 1]) * QUANT_SCALE_01MM).astype("<i4"))
                q_dz_b = _zz_enc(np.round((lf[:, 5] - lf[:, 2]) * QUANT_SCALE_01MM).astype("<i4"))
                q_dz = _zz_enc(np.round((lf[:, 6] - (lf[:, 4] - lf[:, 1])) * QUANT_SCALE_01MM).astype("<i4"))
                q_dist = _zz_enc(np.round(lf[:, 7] * QUANT_SCALE_01MM).astype("<i4"))
                l_parts = [
                    lk_a.tobytes(), _bshuffle(lp_d),
                    _bshuffle(q_ax), _bshuffle(q_ay), _bshuffle(q_az),
                    _bshuffle(q_dx), _bshuffle(q_dy), _bshuffle(q_dz_b),
                    _bshuffle(q_dz), _bshuffle(q_dist),
                ]
            else:
                # Native Rust navgrid bakes all ledge floats in IEEE-754 float32 and writes shortest-decimal JSON:
                # dz == f32(by) - f32(ay) and dist == f32(hypot(bx - ax, bz - az)) with 0/15.8M mismatches across all 97 caves!
                # Verify per block before engaging compact f32+derived encoding; fall back to exact f64 columns otherwise.
                lf64 = np.ascontiguousarray(lf, dtype="<f8")
                ax32 = lf64[:, 0].astype("<f4"); ay32 = lf64[:, 1].astype("<f4"); az32 = lf64[:, 2].astype("<f4")
                bx32 = lf64[:, 3].astype("<f4"); by32 = lf64[:, 4].astype("<f4"); bz32 = lf64[:, 5].astype("<f4")
                dz32 = lf64[:, 6].astype("<f4"); dist32 = lf64[:, 7].astype("<f4")
                dz_pred = (by32 - ay32).astype("<f4")
                dist_pred = np.hypot((bx32 - ax32).astype("<f4"), (bz32 - az32).astype("<f4")).astype("<f4")
                can_compact_f32 = (
                    np.all(np.isfinite(lf64))
                    and np.array_equal(lf64[:, 6], dz_pred.astype(np.float64))
                    and np.array_equal(lf64[:, 7], dist_pred.astype(np.float64))
                    and np.array_equal(lf64[:, :6], np.column_stack((ax32, ay32, az32, bx32, by32, bz32)).astype(np.float64))
                )
                if can_compact_f32:
                    ledges_f32_compact = True
                    ax_u = ax32.view("<u4"); ay_u = ay32.view("<u4"); az_u = az32.view("<u4")
                    bx_u = bx32.view("<u4"); by_u = by32.view("<u4"); bz_u = bz32.view("<u4")
                    l_parts = [
                        lk_a.tobytes(),
                        _bshuffle(lp_d),
                        _bshuffle(_delta_enc_u32(ax_u)),
                        _bshuffle(_delta_enc_u32(ay_u)),
                        _bshuffle(_delta_enc_u32(az_u)),
                        _bshuffle(bx_u ^ ax_u),
                        _bshuffle(by_u ^ ay_u),
                        _bshuffle(bz_u ^ az_u),
                    ]
                else:
                    # Fallback: per-column auto f32 or delta-u64 f64 (100% arbitrary float64)
                    col_f32_mask = 0
                    col_blobs = []
                    for ci in range(8):
                        c64 = lf64[:, ci]
                        c32 = c64.astype("<f4")
                        if np.array_equal(c32.astype("<f8"), c64):
                            col_f32_mask |= (1 << ci)
                            col_blobs.append(_bshuffle(_delta_enc_u32(c32.view("<u4"))))
                        else:
                            u64 = c64.view("<u8")
                            d64 = np.empty_like(u64)
                            d64[0] = u64[0]; d64[1:] = u64[1:] - u64[:-1]
                            col_blobs.append(_bshuffle(d64))
                    l_parts = [lk_a.tobytes(), _bshuffle(lp_d), struct.pack("<B", col_f32_mask), *col_blobs]

    flags = (
        (EBLK_FLAG_RECT_U16 if rect_u16 else 0)
        | (EBLK_FLAG_QUANT_01MM if quant_01mm else 0)
        | (EBLK_FLAG_HAS_LEDGES if nl > 0 else 0)
        | (EBLK_FLAG_LEDGES_F32_COMPACT if ledges_f32_compact else 0)
    )
    meta = {
        "schema": bj.get("schema", "ernav-block-3"),
        "block": mid,
        "origin": bj["origin"],
        "cs": bj["cs"],
        "size": bj["size"],
        "islands": int(bj.get("islands", 0)),
        "frame": bj.get("frame"),
        "n": n,
        "m": m,
        "ng": len(g_pos_a),
        "nl": nl,
        "flags": flags,
        "gate_table": g_table,
        "ledge_kinds": ledge_kinds,
    }
    meta_b = json.dumps(meta, separators=(",", ":")).encode("utf-8")
    payload = b"".join([
        _bshuffle(rx_d), _bshuffle(rz_d), _bshuffle(rect[:, 2]), _bshuffle(rect[:, 3]),
        _bshuffle(ow_d),
        cy_bytes,
        clr.tobytes(),
        g_pos_a.tobytes(),
        g_sym_a.tobytes(),
        _bshuffle(adj_du),
        _bshuffle(adj_dv),
        *l_parts,
    ])
    cctx = zstd.ZstdCompressor(level=level)
    return struct.pack("<8sI", MAGIC_EBLK, len(meta_b)) + meta_b + cctx.compress(payload)


def decode_block_eblk(blob: bytes) -> dict[str, Any]:
    """Decode EBLK02 bytes -> dict of ready-to-use NumPy arrays and metadata for Block / CompactOwBlock."""
    if len(blob) < 12:
        raise ValueError(f"Truncated EBLK blob: {len(blob)} bytes")
    magic, mlen = struct.unpack_from("<8sI", blob, 0)
    if magic != MAGIC_EBLK:
        raise ValueError(f"Invalid EBLK magic: {magic!r}")
    meta = json.loads(blob[12:12 + mlen].decode("utf-8"))
    payload = memoryview(_zstd_dctx().decompress(blob[12 + mlen:]))

    n, m, ng, nl = int(meta["n"]), int(meta["m"]), int(meta["ng"]), int(meta["nl"])
    flags = int(meta["flags"])
    rect_u16 = bool(flags & EBLK_FLAG_RECT_U16)
    quant_01mm = bool(flags & EBLK_FLAG_QUANT_01MM)
    rdt = np.dtype("<u2") if rect_u16 else np.dtype("<i4")
    pos = 0

    def take(cnt: int, dt) -> np.ndarray:
        nonlocal pos
        sz = cnt * np.dtype(dt).itemsize
        arr = _bunshuffle(payload[pos:pos + sz], cnt, dt)
        pos += sz
        return arr

    rx = np.cumsum(take(n, rdt), dtype=rdt) if n else np.zeros(0, dtype=rdt)
    rz = np.cumsum(take(n, rdt), dtype=rdt) if n else np.zeros(0, dtype=rdt)
    rw = take(n, rdt)
    rh = take(n, rdt)

    owner = _delta_dec_i32(_zz_dec(take(n, "<u4"))).astype(np.int64) if n else np.zeros(0, dtype=np.int64)
    if quant_01mm:
        cy = (_delta_dec_i32(_zz_dec(take(n, "<u4"))).astype(np.float64) / QUANT_SCALE_01MM) if n else np.zeros(0, dtype=np.float64)
    else:
        cy = np.cumsum(take(n, "<u8"), dtype="<u8").view("<f8") if n else np.zeros(0, dtype=np.float64)

    clr = np.frombuffer(payload[pos:pos + n], dtype=np.int8, count=n).copy()
    pos += n
    g_pos = np.frombuffer(payload[pos:pos + ng * 4], dtype="<i4", count=ng).copy()
    pos += ng * 4
    g_sym = np.frombuffer(payload[pos:pos + ng * 2], dtype="<u2", count=ng).copy()
    pos += ng * 2

    if m:
        adj_u = _delta_dec_i32(_zz_dec(take(m, "<u4")))
        adj_v = adj_u + _zz_dec(take(m, "<u4"))
        adj = np.column_stack((adj_u, adj_v))
    else:
        adj = np.zeros((0, 2), dtype="<i4")

    ox, oz = float(meta["origin"][0]), float(meta["origin"][1])
    cs = float(meta["cs"])
    rx_f = rx.astype(np.float64); rz_f = rz.astype(np.float64)
    rw_f = rw.astype(np.float64); rh_f = rh.astype(np.float64)
    cx = ox + (rx_f + rw_f * 0.5) * cs
    cz = oz + (rz_f + rh_f * 0.5) * cs
    rx0 = ox + rx_f * cs; rx1 = rx0 + rw_f * cs
    rz0 = oz + rz_f * cs; rz1 = rz0 + rh_f * cs

    ledges_arrays = None
    ledges = []
    if nl:
        l_kinds = meta["ledge_kinds"]
        lk_a = np.frombuffer(payload[pos:pos + nl], dtype=np.uint8, count=nl).copy()
        pos += nl
        lp_a = _delta_dec_i32(_zz_dec(take(nl, "<u4")))
        if quant_01mm:
            inv = 1.0 / QUANT_SCALE_01MM
            ax = cx[lp_a] + _zz_dec(take(nl, "<u4")).astype(np.float64) * inv
            ay = cy[lp_a] + _zz_dec(take(nl, "<u4")).astype(np.float64) * inv
            az = cz[lp_a] + _zz_dec(take(nl, "<u4")).astype(np.float64) * inv
            bx = ax + _zz_dec(take(nl, "<u4")).astype(np.float64) * inv
            by = ay + _zz_dec(take(nl, "<u4")).astype(np.float64) * inv
            bz = az + _zz_dec(take(nl, "<u4")).astype(np.float64) * inv
            dz = (by - ay) + _zz_dec(take(nl, "<u4")).astype(np.float64) * inv
            dist = _zz_dec(take(nl, "<u4")).astype(np.float64) * inv
        elif flags & EBLK_FLAG_LEDGES_F32_COMPACT:
            ax_u = _delta_dec_u32(take(nl, "<u4"))
            ay_u = _delta_dec_u32(take(nl, "<u4"))
            az_u = _delta_dec_u32(take(nl, "<u4"))
            bx_u = take(nl, "<u4") ^ ax_u
            by_u = take(nl, "<u4") ^ ay_u
            bz_u = take(nl, "<u4") ^ az_u
            ax32 = ax_u.view("<f4"); ay32 = ay_u.view("<f4"); az32 = az_u.view("<f4")
            bx32 = bx_u.view("<f4"); by32 = by_u.view("<f4"); bz32 = bz_u.view("<f4")
            dz32 = (by32 - ay32).astype("<f4")
            dist32 = np.hypot((bx32 - ax32).astype("<f4"), (bz32 - az32).astype("<f4")).astype("<f4")
            ax = ax32.astype(np.float64); ay = ay32.astype(np.float64); az = az32.astype(np.float64)
            bx = bx32.astype(np.float64); by = by32.astype(np.float64); bz = bz32.astype(np.float64)
            dz = dz32.astype(np.float64); dist = dist32.astype(np.float64)
        else:
            col_f32_mask = payload[pos]
            pos += 1
            cols_dec = []
            for ci in range(8):
                if col_f32_mask & (1 << ci):
                    cols_dec.append(_delta_dec_u32(take(nl, "<u4")).view("<f4").astype(np.float64))
                else:
                    cols_dec.append(np.cumsum(take(nl, "<u8"), dtype="<u8").view("<f8"))
            ax, ay, az, bx, by, bz, dz, dist = cols_dec
        ledges_arrays = {
            "kinds": l_kinds, "kind_idx": lk_a, "poly": lp_a,
            "ax": ax, "ay": ay, "az": az, "bx": bx, "by": by, "bz": bz, "dz": dz, "dist": dist,
        }
        # Fast list materialization via column .tolist() + zip (4-6x faster than indexing scalars)
        kind_names = [l_kinds[k] for k in lk_a.tolist()]
        ledges = list(zip(
            kind_names, lp_a.tolist(),
            ax.tolist(), ay.tolist(), az.tolist(),
            bx.tolist(), by.tolist(), bz.tolist(),
            dz.tolist(), dist.tolist(),
        ))

    g_table = meta["gate_table"]
    gate = [None] * n
    gate_items = []
    for p_i, s_i in zip(g_pos.tolist(), g_sym.tolist()):
        gs = g_table[s_i]
        gate[p_i] = gs
        if gs and gs != "breakable":
            gate_items.append((p_i, gs))

    cells_cnt = (rw.astype(np.int64) * rh.astype(np.int64)) if n else np.zeros(0, dtype=np.int64)
    if n:
        _, inv_o = np.unique(owner, return_inverse=True)
        rs = np.bincount(inv_o, weights=cells_cnt)
        region_cells = rs[inv_o]
    else:
        region_cells = np.zeros(0, dtype=np.float64)

    return {
        "meta": meta,
        "rx": rx, "rz": rz, "rw": rw, "rh": rh,
        "ox": ox, "oz": oz, "cs": cs,
        "bw": int(meta["size"][0]), "bh": int(meta["size"][1]),
        "n": n,
        "owner": owner,
        "native": owner < int(meta["islands"]),
        "cx": cx, "cy": cy, "cz": cz,
        "rx0": rx0, "rx1": rx1, "rz0": rz0, "rz1": rz1,
        "clr": clr,
        "area": rw_f * rh_f * cs * cs if n else np.zeros(0, dtype=np.float64),
        "region_cells": region_cells,
        "gate": gate,
        "gate_items": gate_items,
        "adjacency": TruthyArray(adj),
        "ledges": ledges,
        "ledges_arrays": ledges_arrays,
    }


# ---------------------------------------------------------------------------
# 3. ELKZ02: links.elkz
# ---------------------------------------------------------------------------

def encode_links_elkz(
    npz_path: pathlib.Path,
    vias_path: pathlib.Path | None = None,
    *,
    quant_01mm: bool = False,
    level: int = 9,
) -> bytes:
    """Encode overworld links.npz into compact ELKZ02 bytes with exact symmetric walk pair dedup
    and exact orig_idx preservation for all non-dropped rows (100% vias.json compatible)."""
    vias_keys: set[int] = set()
    if vias_path is not None and vias_path.is_file():
        vias_keys = {int(k) for k in json.loads(vias_path.read_bytes()).keys()}

    with np.load(npz_path, allow_pickle=False) as z:
        fb = z["fb"].astype("<i4")
        fp = z["fp"].astype("<i4")
        tb = z["tb"].astype("<i4")
        tp = z["tp"].astype("<i4")
        ty = z["type"].astype(np.int8)
        st = z["status"].astype(np.int8)
        cd = z["cond"].astype("<i2")
        ax = z["ax"].astype("<f4"); ay = z["ay"].astype("<f4"); az = z["az"].astype("<f4")
        bx = z["bx"].astype("<f4"); by = z["by"].astype("<f4"); bz = z["bz"].astype("<f4")
        dz = z["dz"].astype("<f4")
        blocks = [str(x) for x in z["blocks"]]
        types = [str(x) for x in z["types"]]
        statuses = [str(x) for x in z["statuses"]]
        conds = [str(x) for x in z["conds"]]

    n_orig = len(fb)
    # Identify exact bit-identical symmetric pairs among seam / native_walk (excluding any vias_keys)
    walk_codes = [i for i, t in enumerate(types) if t in ("seam", "native_walk")]
    w_mask = np.isin(ty, walk_codes)
    if vias_keys:
        v_arr = np.fromiter(vias_keys, dtype=np.int64)
        v_arr = v_arr[(v_arr >= 0) & (v_arr < n_orig)]
        w_mask[v_arr] = False

    w_idx = np.flatnonzero(w_mask)
    dropped = np.zeros(n_orig, dtype=bool)
    is_sym_orig = np.zeros(n_orig, dtype=bool)

    if len(w_idx) >= 2:
        u = (fb[w_idx].astype(np.int64) << 24) | fp[w_idx].astype(np.int64)
        v = (tb[w_idx].astype(np.int64) << 24) | tp[w_idx].astype(np.int64)
        lo = np.minimum(u, v)
        hi = np.maximum(u, v)
        ord_w = np.lexsort((cd[w_idx], st[w_idx], ty[w_idx], hi, lo))
        ws = w_idx[ord_w]
        lo_s = lo[ord_w]; hi_s = hi[ord_w]
        u_s = u[ord_w]; v_s = v[ord_w]
        same = (
            (lo_s[:-1] == lo_s[1:]) & (hi_s[:-1] == hi_s[1:]) &
            (ty[ws[:-1]] == ty[ws[1:]]) & (st[ws[:-1]] == st[ws[1:]]) & (cd[ws[:-1]] == cd[ws[1:]]) &
            (u_s[:-1] == v_s[1:]) & (v_s[:-1] == u_s[1:]) &
            (ax[ws[:-1]] == bx[ws[1:]]) & (bx[ws[:-1]] == ax[ws[1:]]) &
            (ay[ws[:-1]] == by[ws[1:]]) & (by[ws[:-1]] == ay[ws[1:]]) &
            (az[ws[:-1]] == bz[ws[1:]]) & (bz[ws[:-1]] == az[ws[1:]]) &
            (dz[ws[:-1]] == -dz[ws[1:]])
        )
        cand_pos = np.flatnonzero(same)
        last = -2
        fwd_list = []
        rev_list = []
        for p in cand_pos.tolist():
            if p > last:
                a_i, b_i = int(ws[p]), int(ws[p + 1])
                if a_i > b_i:
                    a_i, b_i = b_i, a_i
                fwd_list.append(a_i)
                rev_list.append(b_i)
                last = p + 1
        if fwd_list:
            fwd_a = np.asarray(fwd_list, dtype="<i4")
            rev_a = np.asarray(rev_list, dtype="<i4")
            ord_f = np.argsort(fwd_a)
            fwd_s = fwd_a[ord_f]
            rev_s = rev_a[ord_f]
            is_sym_orig[fwd_s] = True
            dropped[rev_s] = True
        else:
            rev_s = np.zeros(0, dtype="<i4")
    else:
        rev_s = np.zeros(0, dtype="<i4")

    kept_idx = np.flatnonzero(~dropped)
    n_stored = len(kept_idx)
    is_sym_kept = is_sym_orig[kept_idx]
    n_sym = int(is_sym_kept.sum())
    assert n_sym == len(rev_s)

    fb_k = fb[kept_idx].astype("<u2")
    tb_k = tb[kept_idx].astype("<u2")
    fp_k = fp[kept_idx]
    tp_k = tp[kept_idx]
    fp_d = _zz_enc(_delta_enc_i32(fp_k))
    tp_d = _zz_enc(tp_k - fp_k)
    ty_k = ty[kept_idx]
    st_k = st[kept_idx]
    cd_k = cd[kept_idx]
    rev_pos_enc = _bshuffle(_zz_enc(_delta_enc_i32(rev_s)))

    if quant_01mm:
        qax = np.round(ax[kept_idx].astype(np.float64) * QUANT_SCALE_01MM).astype("<i4")
        qay = np.round(ay[kept_idx].astype(np.float64) * QUANT_SCALE_01MM).astype("<i4")
        qaz = np.round(az[kept_idx].astype(np.float64) * QUANT_SCALE_01MM).astype("<i4")
        qbx = np.round(bx[kept_idx].astype(np.float64) * QUANT_SCALE_01MM).astype("<i4") - qax
        qby = np.round(by[kept_idx].astype(np.float64) * QUANT_SCALE_01MM).astype("<i4") - qay
        qbz = np.round(bz[kept_idx].astype(np.float64) * QUANT_SCALE_01MM).astype("<i4") - qaz
        qdz = np.round(dz[kept_idx].astype(np.float64) * QUANT_SCALE_01MM).astype("<i4") - qby
        raw_cols = [
            _bshuffle(fb_k), _bshuffle(tb_k),
            _bshuffle(fp_d), _bshuffle(tp_d),
            ty_k.tobytes(), st_k.tobytes(), _bshuffle(cd_k),
            np.packbits(is_sym_kept).tobytes(),
            rev_pos_enc,
            _bshuffle(_zz_enc(_delta_enc_i32(qax))),
            _bshuffle(_zz_enc(_delta_enc_i32(qay))),
            _bshuffle(_zz_enc(_delta_enc_i32(qaz))),
            _bshuffle(_zz_enc(qbx)),
            _bshuffle(_zz_enc(qby)),
            _bshuffle(_zz_enc(qbz)),
            _bshuffle(_zz_enc(qdz)),
        ]
    else:
        ax_u = ax[kept_idx].view("<u4"); ay_u = ay[kept_idx].view("<u4"); az_u = az[kept_idx].view("<u4")
        raw_cols = [
            _bshuffle(fb_k), _bshuffle(tb_k),
            _bshuffle(fp_d), _bshuffle(tp_d),
            ty_k.tobytes(), st_k.tobytes(), _bshuffle(cd_k),
            np.packbits(is_sym_kept).tobytes(),
            rev_pos_enc,
            _bshuffle(_delta_enc_u32(ax_u)),
            _bshuffle(_delta_enc_u32(ay_u)),
            _bshuffle(_delta_enc_u32(az_u)),
            _bshuffle(bx[kept_idx].view("<u4") ^ ax_u),
            _bshuffle(by[kept_idx].view("<u4") ^ ay_u),
            _bshuffle(bz[kept_idx].view("<u4") ^ az_u),
            _bshuffle(dz[kept_idx].view("<u4")),
        ]

    cctx = zstd.ZstdCompressor(level=level, threads=-1)
    comp_cols = [cctx.compress(c) for c in raw_cols]
    meta = {
        "n_orig": n_orig,
        "n_stored": n_stored,
        "n_sym": n_sym,
        "flags": (ELKZ_FLAG_QUANT_01MM if quant_01mm else 0) | ELKZ_FLAG_EXACT_REVPOS,
        "blocks": blocks,
        "types": types,
        "statuses": statuses,
        "conds": conds,
        "col_sizes": [len(c) for c in comp_cols],
    }
    meta_b = json.dumps(meta, separators=(",", ":")).encode("utf-8")
    return struct.pack("<8sI", MAGIC_ELKZ, len(meta_b)) + meta_b + b"".join(comp_cols)


def decode_links_elkz(elkz_path: pathlib.Path | bytes) -> dict[str, np.ndarray]:
    """Decode ELKZ02 file/bytes into a drop-in dict matching np.load('links.npz') arrays
    with 100% bit-exact row-for-row index preservation (including all vias.json keys)."""
    blob = elkz_path.read_bytes() if isinstance(elkz_path, pathlib.Path) else elkz_path
    if len(blob) < 12:
        raise ValueError(f"Truncated ELKZ blob: {len(blob)} bytes")
    magic, mlen = struct.unpack_from("<8sI", blob, 0)
    if magic != MAGIC_ELKZ:
        raise ValueError(f"Invalid ELKZ magic: {magic!r}")
    meta = json.loads(blob[12:12 + mlen].decode("utf-8"))
    n_orig = int(meta["n_orig"])
    n_s = int(meta["n_stored"])
    n_sym = int(meta["n_sym"])
    flags = int(meta["flags"])
    quant_01mm = bool(flags & ELKZ_FLAG_QUANT_01MM)
    exact_revpos = bool(flags & ELKZ_FLAG_EXACT_REVPOS)
    col_sizes = meta["col_sizes"]

    dctx = _zstd_dctx()
    pos = 12 + mlen
    raw_cols = []
    for sz in col_sizes:
        raw_cols.append(dctx.decompress(blob[pos:pos + sz]))
        pos += sz

    fb_k = _bunshuffle(raw_cols[0], n_s, "<u2").astype("<i4")
    tb_k = _bunshuffle(raw_cols[1], n_s, "<u2").astype("<i4")
    fp_k = _delta_dec_i32(_zz_dec(_bunshuffle(raw_cols[2], n_s, "<u4")))
    tp_k = fp_k + _zz_dec(_bunshuffle(raw_cols[3], n_s, "<u4"))
    ty_k = np.frombuffer(raw_cols[4], dtype=np.int8, count=n_s).copy()
    st_k = np.frombuffer(raw_cols[5], dtype=np.int8, count=n_s).copy()
    cd_k = _bunshuffle(raw_cols[6], n_s, "<i2")
    is_sym = np.unpackbits(np.frombuffer(raw_cols[7], dtype=np.uint8), count=n_s).view(bool)
    if exact_revpos:
        drop_pos = _delta_dec_i32(_zz_dec(_bunshuffle(raw_cols[8], n_sym, "<u4")))
        dropped = np.zeros(n_orig, dtype=bool)
        if n_sym:
            dropped[drop_pos] = True
    else:
        dropped = np.unpackbits(np.frombuffer(raw_cols[8], dtype=np.uint8), count=n_orig).view(bool)
        drop_pos = np.flatnonzero(dropped)

    if quant_01mm:
        inv = 1.0 / QUANT_SCALE_01MM
        qax = _delta_dec_i32(_zz_dec(_bunshuffle(raw_cols[9], n_s, "<u4")))
        qay = _delta_dec_i32(_zz_dec(_bunshuffle(raw_cols[10], n_s, "<u4")))
        qaz = _delta_dec_i32(_zz_dec(_bunshuffle(raw_cols[11], n_s, "<u4")))
        qbx = qax + _zz_dec(_bunshuffle(raw_cols[12], n_s, "<u4"))
        qby = qay + _zz_dec(_bunshuffle(raw_cols[13], n_s, "<u4"))
        qbz = qaz + _zz_dec(_bunshuffle(raw_cols[14], n_s, "<u4"))
        qdz = (qby - qay) + _zz_dec(_bunshuffle(raw_cols[15], n_s, "<u4"))
        ax_k = (qax.astype(np.float64) * inv).astype("<f4")
        ay_k = (qay.astype(np.float64) * inv).astype("<f4")
        az_k = (qaz.astype(np.float64) * inv).astype("<f4")
        bx_k = (qbx.astype(np.float64) * inv).astype("<f4")
        by_k = (qby.astype(np.float64) * inv).astype("<f4")
        bz_k = (qbz.astype(np.float64) * inv).astype("<f4")
        dz_k = (qdz.astype(np.float64) * inv).astype("<f4")
    else:
        ax_u = _delta_dec_u32(_bunshuffle(raw_cols[9], n_s, "<u4"))
        ay_u = _delta_dec_u32(_bunshuffle(raw_cols[10], n_s, "<u4"))
        az_u = _delta_dec_u32(_bunshuffle(raw_cols[11], n_s, "<u4"))
        bx_u = _bunshuffle(raw_cols[12], n_s, "<u4") ^ ax_u
        by_u = _bunshuffle(raw_cols[13], n_s, "<u4") ^ ay_u
        bz_u = _bunshuffle(raw_cols[14], n_s, "<u4") ^ az_u
        dz_k = _bunshuffle(raw_cols[15], n_s, "<u4").view("<f4")
        ax_k = ax_u.view("<f4"); ay_k = ay_u.view("<f4"); az_k = az_u.view("<f4")
        bx_k = bx_u.view("<f4"); by_k = by_u.view("<f4"); bz_k = bz_u.view("<f4")

    # Scatter kept rows AND exact symmetric reverse rows to their 100% exact original indices!
    kept_pos = np.flatnonzero(~dropped)
    sym_idx = np.flatnonzero(is_sym)
    assert len(kept_pos) == n_s and len(drop_pos) == len(sym_idx) == n_sym

    fb = np.empty(n_orig, dtype="<i4"); fb[kept_pos] = fb_k; fb[drop_pos] = tb_k[sym_idx]
    tb = np.empty(n_orig, dtype="<i4"); tb[kept_pos] = tb_k; tb[drop_pos] = fb_k[sym_idx]
    fp = np.empty(n_orig, dtype="<i4"); fp[kept_pos] = fp_k; fp[drop_pos] = tp_k[sym_idx]
    tp = np.empty(n_orig, dtype="<i4"); tp[kept_pos] = tp_k; tp[drop_pos] = fp_k[sym_idx]
    ty = np.empty(n_orig, dtype=np.int8); ty[kept_pos] = ty_k; ty[drop_pos] = ty_k[sym_idx]
    st = np.empty(n_orig, dtype=np.int8); st[kept_pos] = st_k; st[drop_pos] = st_k[sym_idx]
    cd = np.empty(n_orig, dtype="<i2"); cd[kept_pos] = cd_k; cd[drop_pos] = cd_k[sym_idx]
    ax = np.empty(n_orig, dtype="<f4"); ax[kept_pos] = ax_k; ax[drop_pos] = bx_k[sym_idx]
    ay = np.empty(n_orig, dtype="<f4"); ay[kept_pos] = ay_k; ay[drop_pos] = by_k[sym_idx]
    az = np.empty(n_orig, dtype="<f4"); az[kept_pos] = az_k; az[drop_pos] = bz_k[sym_idx]
    bx = np.empty(n_orig, dtype="<f4"); bx[kept_pos] = bx_k; bx[drop_pos] = ax_k[sym_idx]
    by = np.empty(n_orig, dtype="<f4"); by[kept_pos] = by_k; by[drop_pos] = ay_k[sym_idx]
    bz = np.empty(n_orig, dtype="<f4"); bz[kept_pos] = bz_k; bz[drop_pos] = az_k[sym_idx]
    dz = np.empty(n_orig, dtype="<f4"); dz[kept_pos] = dz_k; dz[drop_pos] = -dz_k[sym_idx]

    return {
        "fb": fb, "fp": fp, "tb": tb, "tp": tp,
        "type": ty, "status": st, "cond": cd,
        "dz": dz,
        "ax": ax, "ay": ay, "az": az,
        "bx": bx, "by": by, "bz": bz,
        "blocks": np.asarray(meta["blocks"]),
        "types": np.asarray(meta["types"]),
        "statuses": np.asarray(meta["statuses"]),
        "conds": np.asarray(meta["conds"]),
    }


# ---------------------------------------------------------------------------
# 4. NVMB01: compact binary navmesh (<map>.nvmb) + transparent JSON/ZST/GZ loader
# ---------------------------------------------------------------------------

def encode_navmesh_nvmb(doc: dict, *, level: int = 9) -> bytes:
    """Encode legacy navmesh JSON dict into compact NVMB01 binary (100% bit-exact vertices:
    uses float32 for Havok .nvm meshes where max|v64-v32|==0, and float64 automatically for custom bakes)."""
    verts = doc.get("vertices") or ()
    v64 = np.asarray(verts, dtype="<f8").reshape(-1, 3) if len(verts) else np.zeros((0, 3), dtype="<f8")
    nv = len(v64)
    v32 = v64.astype("<f4")
    use_f64 = bool(nv and not np.array_equal(v32.astype("<f8"), v64))

    polys = doc.get("polygons") or ()
    np_cnt = len(polys)
    p_lens_raw = [len(p) for p in polys]
    p_flat = np.array([x for p in polys for x in p], dtype="<i4") if np_cnt else np.zeros(0, dtype="<i4")
    p_d = _zz_enc(_delta_enc_i32(p_flat))

    adj = doc.get("adjacency") or ()
    na_rows = len(adj)
    a_lens_raw = [len(a) for a in adj]
    a_flat = np.array([x for a in adj for x in a], dtype="<i4") if na_rows else np.zeros(0, dtype="<i4")
    a_d = _zz_enc(_delta_enc_i32(a_flat))

    portals = doc.get("portals") or ()
    pr_rows = len(portals)
    pr_lens_raw = [len(row) for row in portals]
    max_row_len = max(
        max(p_lens_raw, default=0),
        max(a_lens_raw, default=0),
        max(pr_lens_raw, default=0),
    )
    len_u16 = max_row_len > 255
    len_dt = "<u2" if len_u16 else np.uint8
    p_lens = np.array(p_lens_raw, dtype=len_dt)
    a_lens = np.array(a_lens_raw, dtype=len_dt)
    pr_lens = np.array(pr_lens_raw, dtype=len_dt)
    pr_edges = [e for row in portals for e in row]
    # Check if all portals are 2-vertex edges (99.999% case)
    if pr_edges and all(len(e) == 2 for e in pr_edges):
        pr_arr = np.asarray(pr_edges, dtype="<i4").reshape(-1, 2)
        pr_d0 = _zz_enc(_delta_enc_i32(pr_arr[:, 0]))
        pr_d1 = _zz_enc(pr_arr[:, 1] - pr_arr[:, 0])
        n_pr = len(pr_arr)
        pr_fallback_json = None
    else:
        pr_d0 = np.zeros(0, dtype="<u4"); pr_d1 = np.zeros(0, dtype="<u4")
        n_pr = 0
        pr_fallback_json = portals if pr_edges else None

    bounds = doc.get("boundaries") or ()
    b_arr = np.asarray(bounds, dtype="<i4").reshape(-1, 3) if bounds else np.zeros((0, 3), dtype="<i4")
    nb = len(b_arr)
    b_d0 = _zz_enc(_delta_enc_i32(b_arr[:, 0])) if nb else np.zeros(0, dtype="<u4")
    b_d1 = _zz_enc(_delta_enc_i32(b_arr[:, 1])) if nb else np.zeros(0, dtype="<u4")
    b_d2 = _zz_enc(b_arr[:, 2] - b_arr[:, 1]) if nb else np.zeros(0, dtype="<u4")

    # Preserve all runtime-consumed metadata keys (omit bulky unused meshMetadata/faceData)
    extra = {
        k: v for k, v in doc.items()
        if k not in ("vertices", "polygons", "adjacency", "portals", "boundaries", "faceData", "meshMetadata")
    }
    if pr_fallback_json is not None:
        extra["_portals_fallback"] = pr_fallback_json
    extra["_counts"] = [nv, np_cnt, len(p_flat), na_rows, len(a_flat), pr_rows, n_pr, nb]
    if use_f64:
        extra["_vert_f64"] = True
    if len_u16:
        extra["_len_u16"] = True
    meta_b = json.dumps(extra, separators=(",", ":")).encode("utf-8")

    if use_f64:
        vx = v64[:, 0].view("<u8") if nv else np.zeros(0, dtype="<u8")
        vy = v64[:, 1].view("<u8") if nv else np.zeros(0, dtype="<u8")
        vz = v64[:, 2].view("<u8") if nv else np.zeros(0, dtype="<u8")
    else:
        vx = v32[:, 0].view("<u4") if nv else np.zeros(0, dtype="<u4")
        vy = v32[:, 1].view("<u4") if nv else np.zeros(0, dtype="<u4")
        vz = v32[:, 2].view("<u4") if nv else np.zeros(0, dtype="<u4")

    payload = b"".join([
        struct.pack("<I", len(meta_b)), meta_b,
        _bshuffle(vx), _bshuffle(vy), _bshuffle(vz),
        p_lens.tobytes(), _bshuffle(p_d),
        a_lens.tobytes(), _bshuffle(a_d),
        pr_lens.tobytes(), _bshuffle(pr_d0), _bshuffle(pr_d1),
        _bshuffle(b_d0), _bshuffle(b_d1), _bshuffle(b_d2),
    ])
    cctx = zstd.ZstdCompressor(level=level)
    return MAGIC_NVMB + cctx.compress(payload)


def decode_navmesh_nvmb(blob: bytes) -> dict[str, Any]:
    """Decode NVMB01 bytes -> drop-in dict matching legacy navmesh JSON structure."""
    if len(blob) < 8 or blob[:8] != MAGIC_NVMB:
        raise ValueError(f"Invalid NVMB magic: {blob[:8]!r}")
    payload = memoryview(_zstd_dctx().decompress(blob[8:]))
    (mlen,) = struct.unpack_from("<I", payload, 0)
    pos = 4
    doc = json.loads(bytes(payload[pos:pos + mlen]).decode("utf-8"))
    pos += mlen
    nv, np_cnt, np_flat, na_rows, na_flat, pr_rows, n_pr, nb = doc.pop("_counts")
    use_f64 = bool(doc.pop("_vert_f64", False))
    len_u16 = bool(doc.pop("_len_u16", False))
    len_dt = np.dtype("<u2") if len_u16 else np.dtype(np.uint8)
    len_is = len_dt.itemsize

    def take_u4(cnt: int) -> np.ndarray:
        nonlocal pos
        arr = _bunshuffle(payload[pos:pos + cnt * 4], cnt, "<u4")
        pos += cnt * 4
        return arr

    def take_u8(cnt: int) -> np.ndarray:
        nonlocal pos
        arr = _bunshuffle(payload[pos:pos + cnt * 8], cnt, "<u8")
        pos += cnt * 8
        return arr

    if nv:
        if use_f64:
            vx = take_u8(nv).view("<f8")
            vy = take_u8(nv).view("<f8")
            vz = take_u8(nv).view("<f8")
        else:
            vx = take_u4(nv).view("<f4")
            vy = take_u4(nv).view("<f4")
            vz = take_u4(nv).view("<f4")
        verts = np.column_stack((vx, vy, vz))
    else:
        verts = np.zeros((0, 3), dtype="<f4")

    p_lens = np.frombuffer(payload[pos:pos + np_cnt * len_is], dtype=len_dt, count=np_cnt)
    pos += np_cnt * len_is
    p_flat = _delta_dec_i32(_zz_dec(take_u4(np_flat))).tolist() if np_flat else []
    polys = []
    cur = 0
    for ln in p_lens.tolist():
        polys.append(p_flat[cur:cur + ln])
        cur += ln

    a_lens = np.frombuffer(payload[pos:pos + na_rows * len_is], dtype=len_dt, count=na_rows)
    pos += na_rows * len_is
    a_flat = _delta_dec_i32(_zz_dec(take_u4(na_flat))).tolist() if na_flat else []
    adj = []
    cur = 0
    for ln in a_lens.tolist():
        adj.append(a_flat[cur:cur + ln])
        cur += ln

    pr_lens = np.frombuffer(payload[pos:pos + pr_rows * len_is], dtype=len_dt, count=pr_rows)
    pos += pr_rows * len_is
    if "_portals_fallback" in doc:
        portals = doc.pop("_portals_fallback")
        pos += n_pr * 8
    elif n_pr:
        pr0 = _delta_dec_i32(_zz_dec(take_u4(n_pr)))
        pr1 = pr0 + _zz_dec(take_u4(n_pr))
        pairs = np.column_stack((pr0, pr1)).tolist()
        portals = []
        cur = 0
        for ln in pr_lens.tolist():
            portals.append(pairs[cur:cur + ln])
            cur += ln
    else:
        portals = [[] for _ in range(pr_rows)]

    if nb:
        b0 = _delta_dec_i32(_zz_dec(take_u4(nb)))
        b1 = _delta_dec_i32(_zz_dec(take_u4(nb)))
        b2 = b1 + _zz_dec(take_u4(nb))
        bounds = np.column_stack((b0, b1, b2)).tolist()
    else:
        bounds = []

    doc["vertices"] = verts.tolist()
    doc["polygons"] = polys
    doc["adjacency"] = adj
    doc["portals"] = portals
    doc["boundaries"] = bounds
    return doc


# ---------------------------------------------------------------------------
# Transparent file resolvers & loaders (drop-in backward compatibility)
# ---------------------------------------------------------------------------

def resolve_navmesh_file(path: pathlib.Path) -> pathlib.Path | None:
    """Resolve a navmesh/surface JSON path to whichever compact or raw variant exists on disk."""
    if os.path.isfile(path):
        return path
    name = path.name
    if name.endswith(".json"):
        stem = name[:-5]
        for cand in (
            path.with_name(stem + ".nvmb"),
            path.with_name(name + ".zst"),
            path.with_name(name + ".gz"),
        ):
            if os.path.isfile(cand):
                return cand
    return None


def navmesh_stem(path: pathlib.Path) -> str:
    """Return canonical map stem stripping .json.zst / .json.gz / .nvmb / .json."""
    name = path.name
    for suf in (".json.zst", ".json.gz", ".nvmb", ".json"):
        if name.lower().endswith(suf):
            return name[:-len(suf)]
    return path.stem


def read_json_bytes_any(path: pathlib.Path) -> bytes:
    """Read raw UTF-8 JSON bytes from .json, .json.zst, or .json.gz (preserves original SHA256!)."""
    p = path if os.path.isfile(path) else resolve_navmesh_file(path)
    if p is None:
        raise FileNotFoundError(path)
    name = p.name.lower()
    if name.endswith(".zst"):
        return _zstd_dctx().decompress(p.read_bytes())
    if name.endswith(".gz"):
        return gzip.decompress(p.read_bytes())
    return p.read_bytes()


def iter_slim_decompressed_chunks(path: pathlib.Path):
    """Yield every decompressed byte payload inside .zst/.eblk/.ecmp/.elkz/.nvmb for privacy scanning."""
    raw = path.read_bytes()
    dctx = _zstd_dctx()
    suf = path.suffix.lower()
    if suf == ".zst":
        yield dctx.decompress(raw)
        return
    if suf == ".nvmb":
        if len(raw) < 8 or raw[:8] != MAGIC_NVMB:
            raise ValueError(f"Invalid NVMB magic in {path}")
        yield dctx.decompress(raw[8:])
        return
    if suf == ".ecmp":
        if len(raw) < 36 or raw[:8] != MAGIC_ECMP:
            raise ValueError(f"Invalid ECMP magic in {path}")
        yield dctx.decompress(raw[36:])
        return
    if suf == ".eblk":
        if len(raw) < 12 or raw[:8] != MAGIC_EBLK:
            raise ValueError(f"Invalid EBLK magic in {path}")
        _, mlen = struct.unpack_from("<8sI", raw, 0)
        yield raw[12:12 + mlen]
        yield dctx.decompress(raw[12 + mlen:])
        return
    if suf == ".elkz":
        if len(raw) < 12 or raw[:8] != MAGIC_ELKZ:
            raise ValueError(f"Invalid ELKZ magic in {path}")
        _, mlen = struct.unpack_from("<8sI", raw, 0)
        meta_b = raw[12:12 + mlen]
        yield meta_b
        meta = json.loads(meta_b.decode("utf-8"))
        pos = 12 + mlen
        for sz in meta["col_sizes"]:
            yield dctx.decompress(raw[pos:pos + sz])
            pos += sz
        return
    yield raw


def load_navmesh_doc(path: pathlib.Path) -> dict[str, Any]:
    """Load navmesh/surface document from .json, .json.zst, .json.gz, or .nvmb."""
    p = path if os.path.isfile(path) else resolve_navmesh_file(path)
    if p is None:
        raise FileNotFoundError(path)
    if p.name.lower().endswith(".nvmb"):
        return decode_navmesh_nvmb(p.read_bytes())
    return json.loads(read_json_bytes_any(p).decode("utf-8-sig"))


def has_ernav_block(bdir: pathlib.Path) -> bool:
    return (bdir / "block.eblk").is_file() or (bdir / "block.json.gz").is_file()


def has_ernav_cellmap(bdir: pathlib.Path) -> bool:
    return (bdir / "cellmap.ecmp").is_file() or (bdir / "cellmap.bin.gz").is_file() or (bdir / "cellmap.bin").is_file()


def has_ernav_links(ld: pathlib.Path) -> bool:
    return (ld / "links.elkz").is_file() or (ld / "links.npz").is_file()
