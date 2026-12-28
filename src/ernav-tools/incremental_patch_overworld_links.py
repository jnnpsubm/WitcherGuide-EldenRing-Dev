"""Incremental links.npz patcher for rebaked overworld tiles (m61 / m60).

Preserves 100% of links not touching changed tiles bit-identically, recomputes seams &
ledges (drop/jump_up/jump_gap/torrent_jump) for changed tiles using capability.json,
and re-resolves native/ladder/lift/spring links touching changed tiles against the
newly rebaked block cellmaps (automatically pruning links blocked by newly restored walls).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import sys
import time
from collections import Counter

import numpy as np

SCRIPT_PATH = pathlib.Path(__file__).resolve()
ERNAV_DIR = SCRIPT_PATH.parents[1]
WS_ROOT = ERNAV_DIR.parents[2]
PROTO_TOOLS = WS_ROOT / "prototypes" / "ERNav" / "tools"


def _sha256(p: pathlib.Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("world", choices=("m61", "m60"))
    ap.add_argument("tiles", nargs="+")
    args = ap.parse_args()

    stage_root = ERNAV_DIR / "work" / f"ow-rebake-{args.world}"
    if args.world == "m61":
        live_nb = ERNAV_DIR / "data" / "navblocks-m61"
        staged_nb = stage_root / "navblocks-m61"
    else:
        live_nb = ERNAV_DIR / "data" / "navblocks"
        staged_nb = stage_root / "navblocks"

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
    from ernav import blocks as _blocks

    t0 = time.time()
    cap = json.loads((staged_nb / "capability.json").read_text(encoding="utf-8"))
    foot = cap["foot"]
    tor = cap["torrent"]

    live_links_dir = live_nb / "links" / "foot-default"
    z = np.load(live_links_dir / "links.npz", allow_pickle=False)
    block_ids = [str(x) for x in z["blocks"]]
    types = [str(x) for x in z["types"]]
    statuses = [str(x) for x in z["statuses"]]
    conds = [str(x) for x in z["conds"]]
    bid_to_i = {b: i for i, b in enumerate(block_ids)}
    ty_to_i = {t: i for i, t in enumerate(types)}
    st_to_i = {s: i for i, s in enumerate(statuses)}
    cd_to_i = {c: i for i, c in enumerate(conds)}

    changed_bids = list(args.tiles)
    changed_set = {bid_to_i[b] for b in changed_bids}
    changed_arr = np.array(sorted(changed_set), dtype=np.int64)

    fb_old = z["fb"]
    tb_old = z["tb"]
    ty_old = z["type"]
    touch = np.isin(fb_old, changed_arr) | np.isin(tb_old, changed_arr)
    keep = ~touch
    print(f"[patch-links] {args.world}: total={len(fb_old):,} untouched={int(keep.sum()):,} touching={int(touch.sum()):,}", flush=True)

    # Load only the changed blocks + their 8-neighbors via Store(root=staged_nb)
    _blocks.NB = staged_nb
    S = _blocks.Store()

    COLS = ("fb", "fp", "tb", "tp", "type", "status", "dz", "dist", "ax", "ay", "az", "bx", "by", "bz", "cond")
    keep_orig = np.flatnonzero(keep)
    keep_n = int(len(keep_orig))
    chunks = {c: [z[c][keep]] for c in COLS}

    def add_chunk(fb, fp, tb, tp, ty, st, dz, dist, A, Bp, cond):
        n = len(fb)
        if n == 0:
            return
        chunks["fb"].append(np.asarray(fb, dtype=z["fb"].dtype))
        chunks["fp"].append(np.asarray(fp, dtype=z["fp"].dtype))
        chunks["tb"].append(np.asarray(tb, dtype=z["tb"].dtype))
        chunks["tp"].append(np.asarray(tp, dtype=z["tp"].dtype))
        chunks["type"].append(np.broadcast_to(np.asarray(ty, dtype=z["type"].dtype), (n,)).copy())
        chunks["status"].append(np.broadcast_to(np.asarray(st, dtype=z["status"].dtype), (n,)).copy())
        chunks["dz"].append(np.asarray(dz, dtype=np.float32))
        chunks["dist"].append(np.asarray(dist, dtype=np.float32))
        A = np.asarray(A, dtype=np.float32).reshape(-1, 3)
        Bp = np.asarray(Bp, dtype=np.float32).reshape(-1, 3)
        chunks["ax"].append(A[:, 0]); chunks["ay"].append(A[:, 1]); chunks["az"].append(A[:, 2])
        chunks["bx"].append(Bp[:, 0]); chunks["by"].append(Bp[:, 1]); chunks["bz"].append(Bp[:, 2])
        chunks["cond"].append(np.broadcast_to(np.asarray(cond, dtype=z["cond"].dtype), (n,)).copy())

    # 1. Re-resolve preserved non-geometry links touching changed tiles (native_walk/drop/jump, ladder, lift, spring, waygate, collapse_floor, y_*, field_*)
    geo_types = {ty_to_i[t] for t in ("seam", "drop", "jump_up", "jump_gap", "torrent_jump") if t in ty_to_i}
    t_idx = np.flatnonzero(touch & ~np.isin(ty_old, list(geo_types)))
    v_idx = np.empty(0, dtype=np.int64)
    if len(t_idx):
        A_t = np.stack([z["ax"][t_idx], z["ay"][t_idx], z["az"][t_idx]], axis=1).astype(np.float64)
        B_t = np.stack([z["bx"][t_idx], z["by"][t_idx], z["bz"][t_idx]], axis=1).astype(np.float64)
        dz_t = z["dz"][t_idx].astype(np.float32).copy()
        # Re-resolve endpoints on the new block meshes (tighter radius 0.6m so points now inside newly solid walls are dropped!)
        n_fb, n_fp = S.resolve(A_t, r=0.6, up=1.0, down=0.6)
        n_tb, n_tp = S.resolve(B_t, r=0.6, up=1.0, down=0.6)
        # Preserve curated / game / spring-drop / field links with wider snap radius
        wide_names = (
            "torrent_spring_drop", "ladder", "lift", "waygate", "collapse_floor",
            "y_walk_gap", "y_drop", "y_jump", "y_step_jump", "y_mount_jump", "y_video_walk", "y_spring",
            "field_drop", "field_jump",
        )
        wide_codes = [ty_to_i[t] for t in wide_names if t in ty_to_i]
        tsd_code = ty_to_i.get("torrent_spring_drop", -1)
        if wide_codes:
            w_mask = np.isin(ty_old[t_idx], wide_codes) & ((n_fb < 0) | (n_tb < 0))
            if w_mask.any():
                wi = np.flatnonzero(w_mask)
                need_a = n_fb[wi] < 0
                if need_a.any():
                    wa_i = wi[need_a]
                    fb2, fp2 = S.resolve(A_t[wa_i], r=2.2, up=3.5, down=3.5)
                    ok2 = fb2 >= 0
                    n_fb[wa_i[ok2]] = fb2[ok2]
                    n_fp[wa_i[ok2]] = fp2[ok2]
                need_b = n_tb[wi] < 0
                if need_b.any():
                    wb_i = wi[need_b]
                    tb2, tp2 = S.resolve(B_t[wb_i], r=2.2, up=3.5, down=3.5)
                    ok2 = tb2 >= 0
                    n_tb[wb_i[ok2]] = tb2[ok2]
                    n_tp[wb_i[ok2]] = tp2[ok2]
                    if tsd_code >= 0 and ok2.any():
                        for k_ok in np.flatnonzero(ok2):
                            pos = int(wb_i[k_ok])
                            if int(ty_old[t_idx[pos]]) == tsd_code:
                                blk_b = S.get(S.ids[int(tb2[k_ok])])
                                new_y = float(blk_b.cy[int(tp2[k_ok])])
                                if abs(new_y - float(B_t[pos, 1])) > 1.0:
                                    B_t[pos, 1] = new_y
                                    dz_t[pos] = np.float32(new_y - float(A_t[pos, 1]))
        # Also verify native_walk links touching newly-rebaked ernav-block-3 tiles are NOT piercing solid walls!
        nw_code = ty_to_i.get("native_walk", -1)
        valid = (n_fb >= 0) & (n_tb >= 0) & ((n_fb != n_tb) | (n_fp != n_tp))
        is_nw = (ty_old[t_idx] == nw_code) & valid
        if is_nw.any():
            nw_positions = np.flatnonzero(is_nw)
            A_nw = A_t[nw_positions]
            B_nw = B_t[nw_positions]
            mid = 0.5 * (A_nw + B_nw)
            mb, _ = S.resolve(mid, r=0.25, up=0.9, down=0.9)
            blocked_mask = mb < 0

            # R224 review-fix: On newly rebaked ernav-block-3 tiles, also reject flat non-seam native_walk links
            # whose endpoints (a, b), midpoint (m), or polygon-snap midpoints (p_u->a, b->p_v) pierce a solid wall
            # in the rebaked cellmap (including 19-25m tall Sol Castle walls up to wall_hi=60m), while preserving
            # sloped staircases (dy>=0.30 & dy>=0.35*dh) and tile seams.
            def _cells_hit_wall(blk, sx, sy, sz, floor_tol=0.95, wall_lo=1.5, wall_hi=60.0):
                n = len(sx)
                if n == 0 or blk.bw <= 0 or blk.bh <= 0:
                    return np.zeros(n, dtype=bool)
                cf = blk.cells["floor"]
                cxi = np.floor((sx - blk.ox) / blk.cs).astype(np.int32)
                czi = np.floor((sz - blk.oz) / blk.cs).astype(np.int32)
                inb = (cxi >= 0) & (cxi < blk.bw) & (czi >= 0) & (czi < blk.bh)
                hit = np.zeros(n, dtype=bool)
                idx_in = np.flatnonzero(inb)
                if not len(idx_in):
                    return hit
                c = czi[idx_in] * blk.bw + cxi[idx_in]
                k0 = blk.first[c]
                cnt = blk.first[c + 1] - k0
                max_l = int(cnt.max()) if len(cnt) else 0
                has_fl = np.zeros(len(idx_in), dtype=bool)
                has_ov = np.zeros(len(idx_in), dtype=bool)
                sy_i = sy[idx_in]
                for step_i in range(max_l):
                    rem = cnt > step_i
                    if not np.any(rem):
                        break
                    ir = np.flatnonzero(rem)
                    dy = cf[k0[ir] + step_i] - sy_i[ir]
                    has_fl[ir] |= np.abs(dy) <= floor_tol
                    has_ov[ir] |= (dy >= wall_lo) & (dy <= wall_hi)
                hit[idx_in] = (~has_fl) & ((cnt == 0) | has_ov)
                return hit

            dh_nw = np.hypot(B_nw[:, 0] - A_nw[:, 0], B_nw[:, 2] - A_nw[:, 2])
            dy_nw = np.abs(B_nw[:, 1] - A_nw[:, 1])
            ax_m = np.mod(A_nw[:, 0], 256.0); az_m = np.mod(A_nw[:, 2], 256.0)
            bx_m = np.mod(B_nw[:, 0], 256.0); bz_m = np.mod(B_nw[:, 2], 256.0)
            near_seam = (
                (ax_m < 1.5) | (ax_m > 254.5) | (az_m < 1.5) | (az_m > 254.5)
                | (bx_m < 1.5) | (bx_m > 254.5) | (bz_m < 1.5) | (bz_m > 254.5)
            )
            is_stair = (dy_nw >= 0.30) & (dy_nw >= 0.35 * dh_nw)
            flat_chk = (~blocked_mask) & (~near_seam) & (~is_stair) & (dh_nw < 2.2) & (dy_nw <= 0.9)
            if np.any(flat_chk):
                fi = np.flatnonzero(flat_chk)
                fb_f = n_fb[nw_positions[fi]]; fp_f = n_fp[nw_positions[fi]]
                tb_f = n_tb[nw_positions[fi]]; tp_f = n_tp[nw_positions[fi]]
                # Build polygon rect cache for blocks referenced by flat_chk
                _rect_cache = {}
                def _get_rects(bi_int):
                    if bi_int not in _rect_cache:
                        bobj = S.get(S.ids[bi_int])
                        ps = bobj.B["polys"]
                        arr = np.empty((len(ps), 4), dtype=np.float64)
                        ox_b, oz_b, cs_b = float(bobj.ox), float(bobj.oz), float(bobj.cs)
                        for pi_i, pr in enumerate(ps):
                            arr[pi_i, 0] = ox_b + pr[0] * cs_b
                            arr[pi_i, 1] = oz_b + pr[1] * cs_b
                            arr[pi_i, 2] = ox_b + (pr[0] + pr[2]) * cs_b
                            arr[pi_i, 3] = oz_b + (pr[1] + pr[3]) * cs_b
                        _rect_cache[bi_int] = (bobj, arr)
                    return _rect_cache[bi_int]

                pu_x = np.empty(len(fi), dtype=np.float64)
                pu_y = np.empty(len(fi), dtype=np.float64)
                pu_z = np.empty(len(fi), dtype=np.float64)
                pv_x = np.empty(len(fi), dtype=np.float64)
                pv_y = np.empty(len(fi), dtype=np.float64)
                pv_z = np.empty(len(fi), dtype=np.float64)
                for bi_u in np.unique(fb_f):
                    bobj, r_arr = _get_rects(int(bi_u))
                    mk = fb_f == bi_u
                    ps_k = fp_f[mk]
                    pu_x[mk] = np.clip(A_nw[fi[mk], 0], r_arr[ps_k, 0], r_arr[ps_k, 2])
                    pu_z[mk] = np.clip(A_nw[fi[mk], 2], r_arr[ps_k, 1], r_arr[ps_k, 3])
                    pu_y[mk] = bobj.cy[ps_k].astype(np.float64)
                for bi_v in np.unique(tb_f):
                    bobj, r_arr = _get_rects(int(bi_v))
                    mk = tb_f == bi_v
                    ps_k = tp_f[mk]
                    pv_x[mk] = np.clip(B_nw[fi[mk], 0], r_arr[ps_k, 0], r_arr[ps_k, 2])
                    pv_z[mk] = np.clip(B_nw[fi[mk], 2], r_arr[ps_k, 1], r_arr[ps_k, 3])
                    pv_y[mk] = bobj.cy[ps_k].astype(np.float64)

                ax_f, ay_f, az_f = A_nw[fi, 0], A_nw[fi, 1], A_nw[fi, 2]
                bx_f, by_f, bz_f = B_nw[fi, 0], B_nw[fi, 1], B_nw[fi, 2]
                mx_f, my_f, mz_f = mid[fi, 0], mid[fi, 1], mid[fi, 2]
                has_ua = np.hypot(ax_f - pu_x, az_f - pu_z) > 0.12
                has_bv = np.hypot(bx_f - pv_x, bz_f - pv_z) > 0.12
                uax_f, uay_f, uaz_f = 0.5 * (pu_x + ax_f), 0.5 * (pu_y + ay_f), 0.5 * (pu_z + az_f)
                bvx_f, bvy_f, bvz_f = 0.5 * (bx_f + pv_x), 0.5 * (by_f + pv_y), 0.5 * (bz_f + pv_z)

                # Evaluate exact cellmap wall check ONLY on changed ernav-block-3 tiles!
                changed_objs = []
                s_id_set = set(S.ids)
                for cb in changed_bids:
                    if cb in s_id_set:
                        bobj = S.get(cb)
                        tx_c, tz_c = (int(v) for v in cb[1:].split("_"))
                        changed_objs.append((tx_c, tz_c, bobj))

                wall_bad = np.zeros(len(fi), dtype=bool)
                for px_a, py_a, pz_a, cond_a in (
                    (ax_f, ay_f, az_f, None),
                    (bx_f, by_f, bz_f, None),
                    (mx_f, my_f, mz_f, None),
                    (uax_f, uay_f, uaz_f, has_ua),
                    (bvx_f, bvy_f, bvz_f, has_bv),
                ):
                    tx_p = np.floor(px_a / 256.0).astype(np.int32)
                    tz_p = np.floor(pz_a / 256.0).astype(np.int32)
                    for tx_c, tz_c, bobj in changed_objs:
                        mk = (tx_p == tx_c) & (tz_p == tz_c)
                        if cond_a is not None:
                            mk &= cond_a
                        if np.any(mk):
                            wall_bad[mk] |= _cells_hit_wall(bobj, px_a[mk], py_a[mk], pz_a[mk])
                blocked_mask[fi[wall_bad]] = True

            blocked_nw = nw_positions[blocked_mask]
            valid[blocked_nw] = False
            print(f"[patch-links] Re-resolved preserved links: {int(valid.sum())}/{len(t_idx)} kept (pruned {len(blocked_nw)} wall-crossing native_walk)", flush=True)
        # Map Store block indices to links.npz block indices
        s_to_z = np.array([bid_to_i[b] for b in S.ids], dtype=np.int64)
        v_idx = t_idx[valid]
        add_chunk(
            s_to_z[n_fb[valid]], n_fp[valid], s_to_z[n_tb[valid]], n_tp[valid],
            z["type"][v_idx], z["status"][v_idx], dz_t[valid], z["dist"][v_idx],
            A_t[valid], B_t[valid], z["cond"][v_idx],
        )

    # 2. Recompute geometry seams & ledges for:
    #    - seams/ledges FROM changed tiles (all of them)
    #    - seams/ledges FROM 8-neighbors INTO changed tiles (so incoming cross-block seams/ledges point to new poly IDs!)
    def neighbor_bids(bids):
        out = set(bids)
        for b in bids:
            tx, tz = (int(v) for v in b[1:].split("_"))
            for dx in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    nb_id = f"t{tx+dx}_{tz+dz}"
                    if nb_id in bid_to_i:
                        out.add(nb_id)
        return sorted(out)

    s_to_z = np.array([bid_to_i[b] for b in S.ids], dtype=np.int64)
    riding_cd = cd_to_i.get("riding", 0)
    empty_cd = cd_to_i.get("", 0)
    walk_st = st_to_i["walk"]
    cand_st = st_to_i["candidate"]
    seam_ty = ty_to_i["seam"]

    eval_bids = neighbor_bids(changed_bids)
    print(f"[patch-links] Recomputing seams/ledges across {len(eval_bids)} tiles (changed + neighbors)...", flush=True)
    added_geo = Counter()
    for bid in eval_bids:
        B = S.get(bid)
        z_bi = bid_to_i[bid]
        is_changed = bid in changed_bids

        if B.B.get("seams"):
            sm = np.array(B.B["seams"], dtype=np.float64)
            tb_s, tp_s = S.resolve(sm[:, 4:7], r=0.3, up=0.6, down=0.6)
            m = tb_s >= 0
            if m.any():
                tb_z = s_to_z[tb_s[m]]
                if not is_changed:
                    # Only keep seams INTO changed tiles (outbound from neighbor to unchanged already in keep!)
                    sub = np.isin(tb_z, changed_arr)
                    m_idx = np.flatnonzero(m)[sub]
                    tb_z = tb_z[sub]
                    tp_sel = tp_s[m][sub]
                else:
                    m_idx = np.flatnonzero(m)
                    tp_sel = tp_s[m]
                if len(m_idx):
                    add_chunk(
                        np.full(len(m_idx), z_bi), sm[m_idx, 0].astype(np.int64), tb_z, tp_sel,
                        seam_ty, walk_st, sm[m_idx, 5] - sm[m_idx, 2], np.full(len(m_idx), 0.25),
                        sm[m_idx, 1:4], sm[m_idx, 4:7], empty_cd,
                    )
                    added_geo["seam"] += len(m_idx)

        if B.B.get("ledges"):
            L = B.B["ledges"]
            typ = np.array([l[0] for l in L])
            arr = np.array([l[1:] for l in L], dtype=np.float64)
            tb_s, tp_s = S.resolve(arr[:, 4:7], r=0.3, up=0.3, down=0.3)
            dz = arr[:, 7]
            dist = arr[:, 8]
            for t in ("drop", "jump_up", "jump_gap"):
                m = (typ == t) & (tb_s >= 0)
                if not m.any():
                    continue
                if t == "drop":
                    lim = foot["damageDrop"] if cap.get("allowDamageDrops") else foot["safeDrop"]
                    ok = m & (-dz <= lim)
                elif t == "jump_up":
                    ok = m & (dz <= foot["jumpUp"])
                else:
                    ok = m & (dist <= foot["jumpGap"]) & (dz <= foot["jumpUp"]) & (-dz <= foot["safeDrop"])
                if ok.any():
                    tb_z = s_to_z[tb_s[ok]]
                    if not is_changed:
                        sub = np.isin(tb_z, changed_arr)
                        idx = np.flatnonzero(ok)[sub]
                        tb_z = tb_z[sub]
                        tp_sel = tp_s[ok][sub]
                    else:
                        idx = np.flatnonzero(ok)
                        tp_sel = tp_s[ok]
                    if len(idx):
                        add_chunk(
                            np.full(len(idx), z_bi), arr[idx, 0].astype(np.int64), tb_z, tp_sel,
                            ty_to_i[t], cand_st, dz[idx], dist[idx], arr[idx, 1:4], arr[idx, 4:7], empty_cd,
                        )
                        added_geo[t] += len(idx)

                if tor.get("enabled") and t in ("jump_up", "jump_gap"):
                    okr = m & ~ok & (dz <= tor["doubleJumpUp"]) & ((t == "jump_up") | (dist <= tor["jumpGap"]))
                    if okr.any():
                        tb_z = s_to_z[tb_s[okr]]
                        if not is_changed:
                            sub = np.isin(tb_z, changed_arr)
                            idx = np.flatnonzero(okr)[sub]
                            tb_z = tb_z[sub]
                            tp_sel = tp_s[okr][sub]
                        else:
                            idx = np.flatnonzero(okr)
                            tp_sel = tp_s[okr]
                        if len(idx):
                            add_chunk(
                                np.full(len(idx), z_bi), arr[idx, 0].astype(np.int64), tb_z, tp_sel,
                                ty_to_i["torrent_jump"], cand_st, dz[idx], dist[idx], arr[idx, 1:4], arr[idx, 4:7], riding_cd,
                            )
                            added_geo["torrent_jump"] += len(idx)

    print("[patch-links] Added geo links:", dict(added_geo), flush=True)
    L = {c: np.concatenate(chunks[c]) for c in COLS}
    out_dir = staged_nb / "links" / "foot-default"
    out_dir.mkdir(parents=True, exist_ok=True)
    # Remap vias.json keys from old links.npz row indices to new row indices
    vias_src = live_links_dir / "vias.json"
    new_vias = {}
    if vias_src.is_file():
        old_vias = json.loads(vias_src.read_text(encoding="utf-8"))
        for k_str, pts in old_vias.items():
            old_k = int(k_str)
            new_k = -1
            pos = int(np.searchsorted(keep_orig, old_k))
            if pos < keep_n and int(keep_orig[pos]) == old_k:
                new_k = pos
            elif len(v_idx):
                pos2 = int(np.searchsorted(v_idx, old_k))
                if pos2 < len(v_idx) and int(v_idx[pos2]) == old_k:
                    new_k = keep_n + pos2
            if new_k < 0:
                continue
            old_ax, old_ay, old_az = float(z["ax"][old_k]), float(z["ay"][old_k]), float(z["az"][old_k])
            new_ax, new_ay, new_az = float(L["ax"][new_k]), float(L["ay"][new_k]), float(L["az"][new_k])
            if abs(new_ax - old_ax) > 1e-2 or abs(new_ay - old_ay) > 1e-2 or abs(new_az - old_az) > 1e-2:
                raise RuntimeError(f"vias.json remap coordinate mismatch: old={old_k} ({old_ax},{old_ay},{old_az}) -> new={new_k} ({new_ax},{new_ay},{new_az})")
            new_vias[str(new_k)] = pts
        (out_dir / "vias.json").write_text(json.dumps(new_vias, separators=(",", ":")), encoding="utf-8")

    # Clean regions.json: drop stale polygon IDs on ernav-block-3 tiles and any out-of-bounds poly IDs
    mf_doc = json.loads((staged_nb / "manifest.json").read_text(encoding="utf-8"))
    b3_tiles = {bid for bid, binfo in (mf_doc.get("blocks") or {}).items() if isinstance(binfo, dict) and binfo.get("schema") == "ernav-block-3"}
    reg_src = live_links_dir / "regions.json"
    if reg_src.is_file():
        reg_doc = json.loads(reg_src.read_text(encoding="utf-8"))
        if isinstance(reg_doc, dict):
            for rk in ("field", "video"):
                if isinstance(reg_doc.get(rk), list):
                    reg_doc[rk] = [
                        item for item in reg_doc[rk]
                        if str(item[0]) not in b3_tiles
                        and str(item[0]) in (mf_doc.get("blocks") or {})
                        and 0 <= int(item[1]) < int(mf_doc["blocks"][str(item[0])]["polys"])
                    ]
        (out_dir / "regions.json").write_text(json.dumps(reg_doc, separators=(",", ":")), encoding="utf-8")

    ib_src = live_links_dir / "inter-block.json"
    if ib_src.is_file():
        (out_dir / "inter-block.json").write_bytes(ib_src.read_bytes())

    np.savez_compressed(
        out_dir / "links.npz",
        **L,
        blocks=z["blocks"],
        types=z["types"],
        statuses=z["statuses"],
        conds=z["conds"],
    )
    mf_sha = _sha256(staged_nb / "manifest.json")
    by_type = {types[t]: int(n) for t, n in Counter(L["type"].tolist()).items()}
    summ = {
        "profile": "foot-default",
        "schema": "ernav-block-3",
        "blocksManifestSha": mf_sha,
        "blocks": len(block_ids),
        "rebakedBlocks": len(b3_tiles),
        "incrementalPatchedTiles": changed_bids,
        "links": int(len(L["type"])),
        "byType": by_type,
        "linksWithVia": len(new_vias),
        "seconds": round(time.time() - t0, 2),
    }
    (out_dir / "summary.json").write_text(json.dumps(summ, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[patch-links] DONE in {summ['seconds']}s: total={summ['links']:,} sha={mf_sha[:12]} byType={by_type}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
