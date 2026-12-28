"""Compare the base bake and state-filtered same-map connectivity on Format-2 dungeons."""
import argparse
import collections
import hashlib
import json
import pathlib
import sys
import time

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import breadth_first_order

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from ernav import blocks as bk

Y_GUIDES = (ROOT.parent / 'outputs/elden-guide-lab/data/guides') if (ROOT.parent / 'outputs/elden-guide-lab/data/guides').is_dir() else (ROOT.parent / 'data/guides')
CAVE_NB = ROOT / 'data/navblocks-cave'
OUT_REPORT = ROOT / 'reports/data/phase2-dungeon-audit.json'


CATALOG = ROOT / 'data/imports/ernav-catalog/v-fad1b14540be'
sys.path.insert(0, str(Y_GUIDES.parents[1] / 'navigation'))
from door_gates import crosses_door
from dungeon_connections import closed_doors, crossing_indices, load_connections, read_json, restriction


def load_production_targets():
    lib = read_json(Y_GUIDES / 'library.json')
    wmt = read_json(Y_GUIDES / 'world-marker-targets.json')
    t_by_step = {}
    for t in wmt['targets']:
        t_by_step.setdefault(t['stepId'], t)

    per_map = collections.defaultdict(list)
    graces_by_map = collections.defaultdict(list)
    seen = set()
    for m in lib['modules']:
        for s in m['steps']:
            sid = s['id']
            if sid in seen or sid not in t_by_step:
                continue
            seen.add(sid)
            t = t_by_step[sid]
            mid = t['map']
            pos = t['position']
            p = s.get('plan') or {}
            is_grace = (
                p.get('mode') == 'flag_true'
                and isinstance(p.get('target'), str)
                and p['target'].isdigit()
                and 70000 <= int(p['target']) <= 79999
            )
            if is_grace:
                graces_by_map[mid].append((sid, pos))
            if s.get('status') == 'ready':
                per_map[mid].append((sid, pos, is_grace))
    return per_map, graces_by_map


def _diagonal_corner_arcs(block):
    """Pairs of Format-2 rectangles sharing a diagonal grid corner within climb<=0.55m (0.718m solid-free lens)."""
    if block.n < 2:
        return np.empty((0, 2), dtype=np.int32)
    ix0 = np.rint((block.rx0 - block.ox) / block.cs).astype(np.int64)
    ix1 = np.rint((block.rx1 - block.ox) / block.cs).astype(np.int64)
    iz0 = np.rint((block.rz0 - block.oz) / block.cs).astype(np.int64)
    iz1 = np.rint((block.rz1 - block.oz) / block.cs).astype(np.int64)
    ne, sw, nw, se = collections.defaultdict(list), collections.defaultdict(list), collections.defaultdict(list), collections.defaultdict(list)
    for p in range(block.n):
        sw[(int(ix0[p]), int(iz0[p]))].append(p)
        se[(int(ix1[p]), int(iz0[p]))].append(p)
        nw[(int(ix0[p]), int(iz1[p]))].append(p)
        ne[(int(ix1[p]), int(iz1[p]))].append(p)
    half = 0.5 * block.cs
    out = []
    for (gx, gz), ps in ne.items():
        qs = sw.get((gx, gz))
        if not qs:
            continue
        px, pz = block.ox + gx * block.cs, block.oz + gz * block.cs
        for p in ps:
            fp = block.floor_at(px - half, float(block.cy[p]), pz - half, up=1.5, down=1.5)
            if fp is None:
                continue
            for q in qs:
                if p == q or abs(block.cy[p] - block.cy[q]) > 2.0:
                    continue
                fq = block.floor_at(px + half, float(block.cy[q]), pz + half, up=1.5, down=1.5)
                if fq is not None and abs(fp - fq) <= 0.55:
                    out.append((p, q))
                    out.append((q, p))
    for (gx, gz), ps in nw.items():
        qs = se.get((gx, gz))
        if not qs:
            continue
        px, pz = block.ox + gx * block.cs, block.oz + gz * block.cs
        for p in ps:
            fp = block.floor_at(px + half, float(block.cy[p]), pz - half, up=1.5, down=1.5)
            if fp is None:
                continue
            for q in qs:
                if p == q or abs(block.cy[p] - block.cy[q]) > 2.0:
                    continue
                fq = block.floor_at(px - half, float(block.cy[q]), pz + half, up=1.5, down=1.5)
                if fq is not None and abs(fp - fq) <= 0.55:
                    out.append((p, q))
                    out.append((q, p))
    return np.asarray(out, dtype=np.int32).reshape(-1, 2) if out else np.empty((0, 2), dtype=np.int32)


def _clamp_world_in_poly(block, poly, wx, wy, wz, inset=0.05):
    if hasattr(block, 'clamp_in_poly_world'):
        return block.clamp_in_poly_world(poly, wx, wy, wz, inset=inset)
    x0, x1 = float(block.rx0[poly]), float(block.rx1[poly])
    z0, z1 = float(block.rz0[poly]), float(block.rz1[poly])
    ix = min(inset, max(0.0, (x1 - x0) * 0.25))
    iz = min(inset, max(0.0, (z1 - z0) * 0.25))
    cx = min(max(wx, x0 + ix), x1 - ix)
    cz = min(max(wz, z0 + iz), z1 - iz)
    fl = block.floor_at(cx, wy, cz, up=1.5, down=1.5)
    if fl is None:
        fl = block.floor_at(cx, float(block.cy[poly]), cz, up=1.5, down=1.5)
    return [cx, float(block.cy[poly]) if fl is None else float(fl), cz]


def _filter_cellmap_passages(block, anchors_w, kinds):
    """Reject native doorway bridges whose 0.25m uneroded cellmap column lacks a continuous solid-free passage across +-0.32m lateral offsets."""
    m_cnt = len(anchors_w)
    if m_cnt == 0:
        return np.ones(0, dtype=bool)
    anc = np.asarray(anchors_w, dtype=np.float64)
    a = anc[:, 0]
    b = anc[:, 1]
    dx = b[:, 0] - a[:, 0]
    dy = b[:, 1] - a[:, 1]
    dz = b[:, 2] - a[:, 2]
    dist = np.hypot(dx, dz)
    safe_d = np.where(dist > 1e-4, dist, 1.0)
    px = -dz / safe_d
    pz = dx / safe_d
    is_walk = np.array([k == 'walk' for k in kinds], dtype=bool)
    ylo_drop = np.minimum(a[:, 1], b[:, 1]) - 0.75
    yhi_drop = np.maximum(a[:, 1], b[:, 1]) + 0.65

    ox_b, oz_b, cs, bw, bh = block.ox, block.oz, block.cs, block.bw, block.bh
    first = block.first
    floors = block.cells['floor']
    ceils = block.cells['ceil']
    max_col_depth = min(16, int((first[1:] - first[:-1]).max())) if len(first) > 1 else 0
    if max_col_depth <= 0:
        return np.zeros(m_cnt, dtype=bool)

    ts = np.linspace(1.0 / 16.0, 15.0 / 16.0, 15)
    keep = np.zeros(m_cnt, dtype=bool)
    for lat in (0.0, -0.18, 0.18, -0.32, 0.32):
        need = ~keep
        if not need.any():
            break
        idx = np.flatnonzero(need)
        ax, ay, az = a[idx, 0] + lat * px[idx], a[idx, 1], a[idx, 2] + lat * pz[idx]
        ddx, ddy, ddz = dx[idx], dy[idx], dz[idx]
        by = b[idx, 1]
        wk = is_walk[idx]
        ylo_d, yhi_d = ylo_drop[idx], yhi_drop[idx]

        prev_f = ay.copy()
        ok = np.ones(len(idx), dtype=bool)
        for t in ts:
            wx = ax + ddx * t
            wy = ay + ddy * t
            wz = az + ddz * t
            cx = np.floor((wx - ox_b) / cs).astype(np.int64)
            cz = np.floor((wz - oz_b) / cs).astype(np.int64)
            in_b = ok & (cx >= 0) & (cz >= 0) & (cx < bw) & (cz < bh)
            ok &= in_b
            if not ok.any():
                break
            c = np.where(in_b, cz * bw + cx, 0)
            f0 = first[c]
            cnt = np.where(in_b, first[c + 1] - f0, 0)
            best_f = np.full(len(idx), np.nan, dtype=np.float64)
            best_err = np.full(len(idx), 1e9, dtype=np.float64)
            for k in range(max_col_depth):
                has_k = ok & (cnt > k)
                if not has_k.any():
                    break
                ci = np.where(has_k, f0 + k, 0)
                fl = floors[ci].astype(np.float64)
                ce = ceils[ci].astype(np.float64)
                valid_w = wk & ((ce - fl) >= 1.68) & (np.abs(fl - wy) <= 0.85) & (np.abs(fl - prev_f) <= 0.65)
                valid_d = (~wk) & ((ce - fl) >= 1.68) & (fl >= ylo_d) & (fl <= yhi_d) & (ce >= prev_f + 1.55)
                valid = has_k & (valid_w | valid_d)
                err = np.abs(fl - wy)
                better = valid & (err < best_err)
                best_err = np.where(better, err, best_err)
                best_f = np.where(better, fl, best_f)
            ok &= np.isfinite(best_f)
            prev_f = np.where(ok, best_f, prev_f)
            if not ok.any():
                break
        ok &= (~wk) | (np.abs(prev_f - by) <= 0.68)
        keep[idx[ok]] = True
    keep[dist <= 1e-4] = True
    return keep


def _native_doorway_bridges(mid, block, offset, existing_adj, all_doors=()):
    """Short <=1.05m doorway throat bridges backed by both Format-2 floor on both sides and native navmesh adjacency."""
    from ernav import slim_formats as _sf
    nm_path = _sf.resolve_navmesh_file(Y_GUIDES.parent / 'navmesh' / f'{mid}.json')
    if nm_path is None or block.n < 2:
        return [], [], [], [], []
    doc = _sf.load_navmesh_doc(nm_path)
    verts = np.asarray(doc.get('vertices') or (), dtype=np.float64)
    polys = doc.get('polygons') or ()
    adj = doc.get('adjacency') or ()
    portals = doc.get('portals') or ()
    if not len(verts) or not len(polys) or len(adj) != len(polys):
        return [], [], [], [], []

    def _near_door(wx, wy, wz):
        lx, ly, lz = wx - float(offset[0]), wy - float(offset[1]), wz - float(offset[2])
        for d in all_doors:
            dp = d.get('position')
            if not dp:
                continue
            rad = float(d.get('halfWidth', 1.5)) + float(d.get('halfDepth', 0.25)) + 1.8
            if abs(ly - float(dp[1])) <= float(d.get('height', 3.0)) + 1.5 and float(np.hypot(lx - float(dp[0]), lz - float(dp[2]))) <= rad:
                return True
        return False
    fc = np.array([verts[p].mean(axis=0) for p in polys], dtype=np.float64)
    fpoly = block.resolve_many(fc + offset, r=0.4, up=0.8, down=0.8)
    adj_set = set(map(tuple, existing_adj.tolist())) if len(existing_adj) else set()
    seen = set()
    a_out, b_out, anchors_out, kinds_out = [], [], [], []
    for fa, nbrs in enumerate(adj):
        u = int(fpoly[fa])
        if u < 0:
            continue
        prow = portals[fa] if fa < len(portals) else ()
        for idx_n, fb in enumerate(nbrs):
            v = int(fpoly[fb])
            if v < 0 or u == v or (u, v) in adj_set or (u, v) in seen:
                continue
            gx = max(0.0, max(float(block.rx0[u] - block.rx1[v]), float(block.rx0[v] - block.rx1[u])))
            gz = max(0.0, max(float(block.rz0[u] - block.rz1[v]), float(block.rz0[v] - block.rz1[u])))
            gap = float(np.hypot(gx, gz))
            if gap > 1.05 or abs(fc[fa, 1] - fc[fb, 1]) > 0.65:
                continue
            pm = verts[prow[idx_n]].mean(axis=0) if idx_n < len(prow) and prow[idx_n] else 0.5 * (fc[fa] + fc[fb])
            wm = pm + offset
            pa_w = _clamp_world_in_poly(block, u, float(wm[0]), float(wm[1]), float(wm[2]), inset=0.05)
            pb_w = _clamp_world_in_poly(block, v, float(wm[0]), float(wm[1]), float(wm[2]), inset=0.05)
            if abs(pa_w[1] - pb_w[1]) > 0.65 or float(np.hypot(pa_w[0] - pb_w[0], pa_w[2] - pb_w[2])) > 1.65:
                continue
            seen.add((u, v))
            a_out.append(u)
            b_out.append(v)
            anchors_out.append([pa_w, pb_w])
            kinds_out.append('walk')
    # Also bridge <=1.05m capsule pinches along native navmesh edges (including subdivided long edges)
    vpoly = block.resolve_many(verts + offset, r=0.45, up=0.8, down=0.8)
    seen_undir_edges = set()
    sub_pts_w = []
    sub_Meta = []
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
            if u >= 0 and v >= 0 and u != v and elen <= 2.2:
                gx = max(0.0, max(float(block.rx0[u] - block.rx1[v]), float(block.rx0[v] - block.rx1[u])))
                gz = max(0.0, max(float(block.rz0[u] - block.rz1[v]), float(block.rz0[v] - block.rz1[u])))
                if float(np.hypot(gx, gz)) <= 1.05 and abs(float(pa3[1] - pb3[1])) <= 0.65:
                    wm = 0.5 * (pa3 + pb3) + offset
                    if not _near_door(float(wm[0]), float(wm[1]), float(wm[2])):
                        pa_w = _clamp_world_in_poly(block, u, float(wm[0]), float(wm[1]), float(wm[2]), inset=0.05)
                        pb_w = _clamp_world_in_poly(block, v, float(wm[0]), float(wm[1]), float(wm[2]), inset=0.05)
                        if abs(pa_w[1] - pb_w[1]) <= 0.65 and float(np.hypot(pa_w[0] - pb_w[0], pa_w[2] - pb_w[2])) <= 1.65:
                            bridged_direct = True
                            for p_u, p_v, anc_a, anc_b in ((u, v, pa_w, pb_w), (v, u, pb_w, pa_w)):
                                if (p_u, p_v) not in adj_set and (p_u, p_v) not in seen:
                                    seen.add((p_u, p_v))
                                    a_out.append(p_u); b_out.append(p_v); anchors_out.append([anc_a, anc_b]); kinds_out.append('walk')
            if not bridged_direct and 1.2 <= elen <= 12.0:
                nsub = min(14, max(3, int(np.ceil(elen / 0.70))))
                bidx = len(sub_pts_w)
                for s_i in range(nsub + 1):
                    sub_pts_w.append(pa3 + (pb3 - pa3) * (s_i / nsub) + offset)
                sub_Meta.append((bidx, nsub))

    if sub_pts_w:
        sp_arr = np.asarray(sub_pts_w, dtype=np.float64)
        sp_poly = block.resolve_many(sp_arr, r=0.45, up=0.8, down=0.8)
        for bidx, nsub in sub_Meta:
            prev_s = None
            for s_i in range(nsub + 1):
                ib = bidx + s_i
                v = int(sp_poly[ib])
                if v < 0:
                    continue
                if prev_s is not None and (s_i - prev_s) <= 3:
                    ia = bidx + prev_s
                    u = int(sp_poly[ia])
                    if u != v:
                        gx = max(0.0, max(float(block.rx0[u] - block.rx1[v]), float(block.rx0[v] - block.rx1[u])))
                        gz = max(0.0, max(float(block.rz0[u] - block.rz1[v]), float(block.rz0[v] - block.rz1[u])))
                        if float(np.hypot(gx, gz)) <= 1.45 and abs(float(sp_arr[ia, 1] - sp_arr[ib, 1])) <= 1.25:
                            wm = 0.5 * (sp_arr[ia] + sp_arr[ib])
                            if not _near_door(float(wm[0]), float(wm[1]), float(wm[2])):
                                pa_w = _clamp_world_in_poly(block, u, float(wm[0]), float(wm[1]), float(wm[2]), inset=0.05)
                                pb_w = _clamp_world_in_poly(block, v, float(wm[0]), float(wm[1]), float(wm[2]), inset=0.05)
                                d_xz = float(np.hypot(pa_w[0] - pb_w[0], pa_w[2] - pb_w[2]))
                                dy_ab = float(pa_w[1] - pb_w[1])
                                if abs(dy_ab) <= 0.85 and d_xz <= 1.75:
                                    for p_u, p_v, anc_a, anc_b in ((u, v, pa_w, pb_w), (v, u, pb_w, pa_w)):
                                        if (p_u, p_v) not in adj_set and (p_u, p_v) not in seen:
                                            seen.add((p_u, p_v))
                                            a_out.append(p_u); b_out.append(p_v); anchors_out.append([anc_a, anc_b]); kinds_out.append('walk')
                                elif 0.85 < abs(dy_ab) <= 2.25 and d_xz <= 1.75:
                                    hi_u, lo_v, anc_hi, anc_lo = (u, v, pa_w, pb_w) if dy_ab > 0 else (v, u, pb_w, pa_w)
                                    if (hi_u, lo_v) not in adj_set and (hi_u, lo_v) not in seen:
                                        seen.add((hi_u, lo_v))
                                        a_out.append(hi_u); b_out.append(lo_v); anchors_out.append([anc_hi, anc_lo]); kinds_out.append('drop')
                prev_s = s_i
    if anchors_out:
        keep_dw = _filter_cellmap_passages(block, anchors_out, kinds_out)
        if not keep_dw.all():
            a_out = [x for x, ok in zip(a_out, keep_dw) if ok]
            b_out = [x for x, ok in zip(b_out, keep_dw) if ok]
            anchors_out = [x for x, ok in zip(anchors_out, keep_dw) if ok]
            kinds_out = [x for x, ok in zip(kinds_out, keep_dw) if ok]
    drops_out = [max(0.0, anc[0][1] - anc[1][1]) for anc in anchors_out]
    return a_out, b_out, anchors_out, drops_out, kinds_out


class DungeonGraph:
    """Directed Format-2 topology; coordinates in public requests are map-local."""

    def __init__(self, mid, links, doors, *, root=None, map_layer=None, route_geometry=False):
        data_root=CAVE_NB if root is None else root
        baked_layer=(read_json(data_root/'blocks'/mid/'meta.json').get('mapStudioLayers') or {}).get(mid)
        self.map_layer=baked_layer if map_layer is None else map_layer
        self.block = block = bk.Block(mid, root=data_root)
        self.offset = np.array((block.B.get('frame') or {}).get('worldOffset') or [0., 0., 0.])
        rev_adj = block.attach_reviewed_surfaces(Y_GUIDES, self.offset)
        self.centres = np.column_stack((block.cx, block.cy, block.cz)) - self.offset
        self.doors = doors
        self.mid = mid
        raw_adj = np.asarray(block.B['adjacency'], dtype=np.int32).reshape(-1, 2)
        both_adj = np.vstack((raw_adj, raw_adj[:, ::-1])) if len(raw_adj) else np.empty((0, 2), dtype=np.int32)
        if len(rev_adj):
            both_adj = np.vstack((both_adj, rev_adj)) if len(both_adj) else rev_adj
        diag_adj = _diagonal_corner_arcs(block)
        walk_adj = np.vstack((both_adj, diag_adj)) if len(diag_adj) else both_adj
        ledges = [lg for lg in block.B.get('ledges', ()) if len(lg) >= 10 and
                  ((-8 <= lg[8] <= 1.25 and lg[9] <= 3.5) or
                   (lg[0] == 'drop' and -14 <= lg[8] < -8 and lg[9] <= 2.5))]
        a = np.asarray([lg[1] for lg in ledges], dtype=np.int32)
        to = block.resolve_many(np.asarray([lg[5:8] for lg in ledges]), r=.5, up=.8, down=.8,
                                prefer_big=False) if ledges else a
        valid = (to >= 0) & (a != to)
        dw_a, dw_b, dw_anc, dw_drop, dw_kinds = _native_doorway_bridges(mid, block, self.offset, walk_adj, all_doors=doors)
        l_a = np.concatenate((a[valid], np.asarray(dw_a, dtype=np.int32))) if dw_a else a[valid]
        l_to = np.concatenate((to[valid], np.asarray(dw_b, dtype=np.int32))) if dw_b else to[valid]
        self.ledges_used = int(len(l_a))
        base_drop = np.asarray([-lg[8] for lg in ledges], dtype=float)[valid]
        self.ledge_drop = np.concatenate((base_drop, np.asarray(dw_drop, dtype=float))) if dw_drop else base_drop
        base_kind = [str(lg[0]) for lg, ok in zip(ledges, valid) if ok]
        self.ledge_kind = np.asarray(base_kind + dw_kinds, dtype=object)
        if route_geometry:
            base_anc = (np.asarray([lg[2:8] for lg in ledges], dtype=float).reshape(-1, 2, 3)[valid] - self.offset) if int(valid.sum()) else np.empty((0, 2, 3), dtype=float)
            dw_anc_arr = (np.asarray(dw_anc, dtype=float).reshape(-1, 2, 3) - self.offset) if dw_anc else np.empty((0, 2, 3), dtype=float)
            self.ledge_anchors = np.concatenate((base_anc, dw_anc_arr), axis=0)
        self.src = np.concatenate((walk_adj[:, 0], l_a))
        self.dst = np.concatenate((walk_adj[:, 1], l_to)).astype(np.int32)
        self.links = links
        sa = self.snap([e.start for e in links])
        sb = self.snap([e.end for e in links])
        if len(links):
            miss_a = [i for i, e in enumerate(links) if sa[i] < 0 and e.kind != 'door']
            if miss_a:
                sa[miss_a] = block.resolve_many(np.asarray([links[i].start for i in miss_a]) + self.offset, r=3.0, up=2.5, down=2.0)
            miss_b = [i for i, e in enumerate(links) if sb[i] < 0 and e.kind != 'door']
            if miss_b:
                sb[miss_b] = block.resolve_many(np.asarray([links[i].end for i in miss_b]) + self.offset, r=3.0, up=2.5, down=2.0)
            # Promote mechanism endpoints snapped onto small (<256-cell) call-lever alcoves across <=1.1m post pinches onto the main floor
            n_static = getattr(block, '_rev_n0', block.n)
            for arr_s, get_pt in ((sa, lambda e: e.start), (sb, lambda e: e.end)):
                for i, e in enumerate(links):
                    if e.kind == 'door':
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
                    p_loc = self.centres[ps]
                    for q in cand_q:
                        qi = int(q)
                        gx = max(0.0, max(float(block.rx0[ps] - block.rx1[qi]), float(block.rx0[qi] - block.rx1[ps])))
                        gz = max(0.0, max(float(block.rz0[ps] - block.rz1[qi]), float(block.rz0[qi] - block.rz1[ps])))
                        gp = float(np.hypot(gx, gz))
                        if gp <= 1.10 and gp < best_g and not any(crosses_door(p_loc, self.centres[qi], d) for d in doors):
                            best_g = gp
                            best_q = qi
                    if best_q >= 0:
                        arr_s[i] = best_q
        self.pairs = list(zip(sa, sb))

    def snap(self, pts, radius=2.0):
        if not pts:
            return np.empty(0, dtype=np.int32)
        return self.block.resolve_many(np.asarray(pts) + self.offset, r=radius, up=2., down=1.5)

    def graph(self, src, dst):
        return csr_matrix((np.ones(len(src), dtype=bool), (src, dst)),
                          shape=(self.block.n, self.block.n))

    def base_barriers(self, req):
        closed = closed_doors(self.doors, req)
        blocked = crossing_indices(self.centres, self.src, self.dst, closed, crosses_door)
        policy = req.get('policy') or {}
        if self.ledges_used and policy:
            denied = blocked[-self.ledges_used:]
            if policy.get('maxAutomaticDrop') is not None:
                denied |= self.ledge_drop > policy['maxAutomaticDrop']
            if 'allowedTransitions' in policy:
                kinds = {'drop': 'drop', 'jump_gap': 'jump', 'jump_up': 'step_jump'}
                allowed = ['walk', *(k for k, action in kinds.items() if action in policy['allowedTransitions'])]
                denied |= ~np.isin(self.ledge_kind, allowed)
        return closed,blocked

    def scenario(self, req):
        closed,blocked = self.base_barriers(req)
        general = []
        scoped = collections.defaultdict(list)
        reasons = collections.Counter()
        stats = collections.defaultdict(collections.Counter)
        details = []
        for edge, (a, b) in zip(self.links, self.pairs):
            row = edge.row
            count = stats[edge.kind]
            count['read'] += 1
            snapped = a >= 0 and b >= 0
            if snapped:
                count['snapped'] += 1
            reason = restriction(edge, req, map_layer=self.map_layer)
            if not reason and not snapped:
                reason = 'endpoint off mesh'
            if not reason and a == b:
                reason = 'same polygon'
            if not reason and edge.kind == 'door':
                pa, pb = self.centres[a], self.centres[b]
                normal = np.asarray(edge.end) - edge.start
                centre = np.asarray(row['position'])
                if ((pa-centre) @ normal >= 0 or (pb-centre) @ normal <= 0 or
                        abs(pa[1]-pb[1]) > 1.25 or not crosses_door(pa, pb, row)):
                    reason = 'door sides unresolved'
            if not reason and edge.kind not in ('transport', 'waygate'):
                points = [self.centres[a], *(row.get('points') or [edge.start, edge.end]), self.centres[b]]
                if any(crosses_door(p, q, door) for p, q in zip(points, points[1:]) for door in closed):
                    reason = 'closed door'
            if reason:
                reasons[reason] += 1
            else:
                count['eligible'] += 1
                directions = [(int(a), int(b), edge)]
                if edge.both:
                    directions.append((int(b), int(a), edge))
                if row.get('goalIds'):
                    count['goalScoped'] += 1
                    for goal in row['goalIds']:
                        scoped[goal].extend(directions)
                else:
                    general.extend(directions)
            if edge.kind not in ('traversal', 'capability'):
                details.append(dict(id=row['id'], kind=edge.kind, fromPoly=int(a), toPoly=int(b),
                                    disposition=reason or 'eligible', goalIds=row.get('goalIds', [])))
        src = np.concatenate((self.src[~blocked], np.asarray([a for a, _, _ in general], dtype=np.int32)))
        dst = np.concatenate((self.dst[~blocked], np.asarray([b for _, b, _ in general], dtype=np.int32)))
        report = dict(byKind=dict(stats), excluded=dict(reasons), mechanisms=details,
                      closedDoors=[r['id'] for r in closed], doorBlockedBaseArcs=int(blocked.sum()))
        return self.graph(src, dst), scoped, general, report


def add_scoped(graph, links):
    if not links:
        return graph
    a, b, _ = zip(*links)
    return graph.maximum(csr_matrix((np.ones(len(a), dtype=bool), (a, b)), shape=graph.shape))


def reachable(graph, seeds):
    visited = np.zeros(graph.shape[0], dtype=bool)
    for seed in seeds:
        if seed >= 0 and not visited[seed]:
            visited[breadth_first_order(graph, int(seed), return_predecessors=False)] = True
    return visited


def pickup_stands(mid, targets):
    markers = {sid: p for sid, p, _ in targets}
    stands = {}
    for row in read_json(Y_GUIDES / 'pickup-approaches.json')['records']:
        sid = row['stepId']
        if sid not in markers or row['map'] != mid or (row.get('targetMap') or mid) != mid:
            continue
        if row.get('whenFlag') or row.get('terminalPath') or row.get('terminalRadius'):
            continue
        if row.get('targetKind', 'item') == 'item' and np.linalg.norm(np.subtract(row['pickupPosition'], markers[sid])) < .05:
            stands.setdefault(sid, row['position'])
    return stands


def classify_targets(dungeon, targets, tpoly, seeds, req, stand_polys=None):
    graph, scoped, _, stats = dungeon.scenario(req)
    common = reachable(graph, seeds)
    missing = collections.defaultdict(list)
    reached = []
    stand_results = {}
    for (sid, _, _), poly in zip(targets, tpoly):
        def can_reach(p):
            return p >= 0 and (common[p] or bool(scoped.get(sid) and reachable(add_scoped(graph, scoped[sid]), seeds)[p]))

        if stand_polys and sid in stand_polys:
            stand_results[sid] = bool(can_reach(stand_polys[sid]))
        if poly < 0:
            missing['target_off_mesh'].append(sid)
        elif not np.any(seeds >= 0):
            missing['no_grace_seed'].append(sid)
        elif can_reach(poly):
            reached.append(sid)
        else:
            missing['snapped_disconnected'].append(sid)
    if stand_polys:
        stats['pickupStandReach'] = stand_results
        stats['navigationEndpointsReached'] = len(set(reached) - set(stand_results)) + sum(stand_results.values())
    return reached, dict(missing), stats


def recheck_unseeded(rows, targets, links, doors):
    """Keep the Wave 98 denominator comparable; retest independently identified graces separately."""
    checks = []
    for row in rows:
        if not row['targets'] or row['snappedGraces']:
            continue
        mid = row['map']
        named = [(sid, p) for sid, p, _ in targets[mid] if sid.startswith('native.grace.')
                 and sid.removeprefix('native.grace.').isdigit()]
        if named:
            result = audit_one(mid, targets[mid], named, links[mid], doors[mid])
            checks.append(dict(map=mid, seedIds=[sid for sid, _ in named], snappedGraces=result['snappedGraces'],
                               reached=result['reached'], missing=result['missing']))
    return checks


def audit_one(mid, targets, graces, links, doors):
    dungeon = DungeonGraph(mid, links, doors)
    tpoly = dungeon.snap([p for _, p, _ in targets], 1.5)
    seeds = dungeon.snap([p for _, p in graces])
    stands = pickup_stands(mid, targets)
    stand_polys = dict(zip(stands, dungeon.snap(list(stands.values()), 1.5)))
    baseline = reachable(dungeon.graph(dungeon.src, dungeon.dst), seeds)
    reached, missing, stats = classify_targets(dungeon, targets, tpoly, seeds, {}, stand_polys)
    # Sensitivity test for registered mechanisms only. This is not a reachable save state.
    flags = {str(e.row[k]) for e in links for k in ('unlockFlag', 'requiredOpenFlag', 'requiresFlag')
             if e.row.get(k) and str(e.row[k]) != '0'}
    flags.update(str(f) for e in links for f in e.row.get('requiredOpenFlags', ()))
    # This positive control explicitly models the permanent seal already open and the temporary encounter defeated.
    for door in doors:
        if door.get('kind') in ('automatic_asset_disable','automatic_objact_open'):
            flags.add(door['openFlag'])
            if door.get('invasionDefeatedFlag'):flags.add(door['invasionDefeatedFlag'])
    opened = dict(openEntranceFlags=sorted(flags), doors=[dict(id=d['id'], state='open') for d in doors],
                  ladders=[dict(id=e.row['id']) for e in links if e.kind == 'ladder'],
                  lifts=[dict(id=e.row['id'], state='a') for e in links if e.kind == 'lift'])
    after, gaps, open_stats = classify_targets(dungeon, targets, tpoly, seeds, opened, stand_polys)
    return dict(map=mid, targets=len(targets), snappedTargets=int((tpoly >= 0).sum()),
                graces=len(graces), snappedGraces=int((seeds >= 0).sum()), ledgesUsed=dungeon.ledges_used,
                baselineReach=sum(int(p >= 0 and baseline[p]) for p in tpoly), reachableFromGrace=len(reached),
                reached=reached, missing=missing, unlockedReach=len(after),
                unlockedOnly=sorted(set(after)-set(reached)), unlockedMissing=gaps,
                unlockedConnections=open_stats, **stats)


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog', type=pathlib.Path, default=CATALOG)
    parser.add_argument('--map', help='Audit only this baked block')
    parser.add_argument('--output', type=pathlib.Path)
    field_options=parser.add_mutually_exclusive_group()
    field_options.add_argument('--local-passages-dir',type=pathlib.Path,help='Use a frozen field registry for a controlled audit')
    field_options.add_argument('--without-local-passages', action='store_true', help='Reproduce the release-only connection baseline')
    parser.add_argument('--without-native-event-barriers',action='store_true',help='Controlled comparison with the same sources but native event barriers omitted')
    args = parser.parse_args()
    targets, graces = load_production_targets()
    local_registry = None if args.without_local_passages else (args.local_passages_dir or CAVE_NB / 'field-passages')
    links, doors, inventory = load_connections(Y_GUIDES, args.catalog, local_passages=local_registry)
    if args.without_native_event_barriers:
        from dungeon_connections import NativeEventBarrier
        for mid in doors:doors[mid]=[r for r in doors[mid] if not isinstance(r,NativeEventBarrier)]

    maps = sorted(p.name for p in (CAVE_NB / 'blocks').glob('m*') if (p / 'meta.json').is_file())
    if args.map:
        if args.map not in maps:
            parser.error('map has no baked block')
        maps = [args.map]
    output = args.output or OUT_REPORT.with_name(f'phase2-{args.map or "dungeons"}-mechanisms.json')
    start = time.monotonic()
    rows = []
    for mid in maps:
        row = audit_one(mid, targets[mid], graces[mid], links[mid], doors[mid])
        rows.append(row)
        print(mid, row['baselineReach'], '->', row['reachableFromGrace'], '/', row['targets'], flush=True)
    totals = {k: sum(r[k] for r in rows) for k in
              ('targets', 'snappedTargets', 'graces', 'snappedGraces', 'baselineReach', 'reachableFromGrace', 'unlockedReach')}
    totals['targetsInGraceDungeons'] = sum(r['targets'] for r in rows if r['snappedGraces'])
    inputs = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (
        args.catalog / 'mechanisms.jsonl.gz', *(Y_GUIDES / name for name in
        ('traversal-links.json', 'capability-links.json', 'library.json', 'world-marker-targets.json', 'pickup-approaches.json', 'native-event-barriers.json')))}
    if local_registry is not None:
        inputs.update({'field-passages/'+p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in local_registry.glob('*.json')})
    summary = dict(nativeEventBarriersEnabled=not args.without_native_event_barriers,catalog=read_json(args.catalog / 'import-report.json')['inputVersion'],
                   profile='On foot; positive unlock flags absent, doors closed, unknown conditional ladders excluded. '
                           'Reach from any mapped grace; goal-specific arcs only for their named target. Static graph.',
                   dungeonsAudited=len(rows), totals=totals, mechanismInventory=inventory,
                   additionalGraceChecks=recheck_unseeded(rows, targets, links, doors),
                   inputSha256=inputs, elapsedSeconds=round(time.monotonic()-start, 1), dungeons=rows)
    tmp = output.with_suffix('.tmp')
    tmp.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf8')
    tmp.replace(output)
    print(totals)


if __name__ == '__main__':
    run()
