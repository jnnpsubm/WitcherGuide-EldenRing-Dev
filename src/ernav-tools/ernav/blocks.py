"""Access to the tiled player navmesh (data/navblocks/blocks/<id>/block.json.gz + cellmap.bin[.gz])."""
import json, gzip, math, pathlib, sys
import numpy as np
from . import gamefs as g
from . import slim_formats as _sf

NB = g.ROOT / 'data' / 'navblocks'
TILE = 256.0

def block_of(x, z): return f't{int(math.floor(x / TILE))}_{int(math.floor(z / TILE))}'

def _closest_pt_tri_3d(p, a, b, c):
    ab = b - a; ac = c - a; ap = p - a
    d1 = float(ab @ ap); d2 = float(ac @ ap)
    if d1 <= 0.0 and d2 <= 0.0:
        return a
    bp = p - b; d3 = float(ab @ bp); d4 = float(ac @ bp)
    if d3 >= 0.0 and d4 <= d3:
        return b
    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        return a + (d1 / (d1 - d3)) * ab
    cp = p - c; d5 = float(ab @ cp); d6 = float(ac @ cp)
    if d6 >= 0.0 and d5 <= d6:
        return c
    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        return a + (d2 / (d2 - d6)) * ac
    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        return b + ((d4 - d3) / ((d4 - d3) + (d5 - d6))) * (c - b)
    denom = va + vb + vc
    if abs(denom) < 1e-12:
        return a
    return a + ab * (vb / denom) + ac * (vc / denom)


def _closest_pt_tri_3d_scalar(px, py, pz, ax, ay, az, bx, by, bz, cx, cy, cz):
    """Pure-float64 scalar equivalent of _closest_pt_tri_3d (zero temporary ndarray allocations)."""
    abx = bx - ax; aby = by - ay; abz = bz - az
    acx = cx - ax; acy = cy - ay; acz = cz - az
    apx = px - ax; apy = py - ay; apz = pz - az
    d1 = abx * apx + aby * apy + abz * apz
    d2 = acx * apx + acy * apy + acz * apz
    if d1 <= 0.0 and d2 <= 0.0:
        return ax, ay, az
    bpx = px - bx; bpy = py - by; bpz = pz - bz
    d3 = abx * bpx + aby * bpy + abz * bpz
    d4 = acx * bpx + acy * bpy + acz * bpz
    if d3 >= 0.0 and d4 <= d3:
        return bx, by, bz
    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        v = d1 / (d1 - d3)
        return ax + v * abx, ay + v * aby, az + v * abz
    cpx = px - cx; cpy = py - cy; cpz = pz - cz
    d5 = abx * cpx + aby * cpy + abz * cpz
    d6 = acx * cpx + acy * cpy + acz * cpz
    if d6 >= 0.0 and d5 <= d6:
        return cx, cy, cz
    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        w = d2 / (d2 - d6)
        return ax + w * acx, ay + w * acy, az + w * acz
    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        w = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        return bx + w * (cx - bx), by + w * (cy - by), bz + w * (cz - bz)
    denom = va + vb + vc
    if abs(denom) < 1e-12:
        return ax, ay, az
    v = vb / denom
    w = vc / denom
    return ax + abx * v + acx * w, ay + aby * v + acy * w, az + abz * v + acz * w


_CELLMAP_CACHE_RESOLVER = None


def _load_cellmap_from_bin(cm_path):
    """Memory-map an uncompressed cellmap.bin without allocating a full RAM copy (saves ~1 GB on m12_02)."""
    hdr = np.memmap(cm_path, dtype='<i4', mode='r', shape=(2,))
    bw, bh = int(hdr[0]), int(hdr[1])
    first = np.memmap(cm_path, dtype='<i4', mode='r', offset=8, shape=(bw * bh + 1,))
    rec = np.dtype([('floor', '<f4'), ('ceil', '<f4'), ('poly', '<i4')])
    cells_off = 8 + 4 * (bw * bh + 1)
    n_cells = max(0, (cm_path.stat().st_size - cells_off) // rec.itemsize)
    cells = np.memmap(cm_path, dtype=rec, mode='r', offset=cells_off, shape=(n_cells,))
    return first, cells


class Block:
    def __init__(self, bid, *, root=None, cellmap_bin=None):
        d = (NB if root is None else root) / 'blocks' / bid; self.id = bid
        eb_p = d / 'block.eblk'
        ec_p = d / 'cellmap.ecmp'
        if eb_p.is_file():
            dec = _sf.decode_block_eblk(eb_p.read_bytes())
            meta = dec['meta']
            self.B = {
                'schema': meta['schema'], 'block': meta['block'], 'origin': meta['origin'],
                'cs': meta['cs'], 'size': meta['size'], 'islands': meta['islands'],
                'adjacency': dec['adjacency'], 'ledges': dec['ledges'],
            }
            if meta.get('frame') is not None:
                self.B['frame'] = meta['frame']
            self.ox, self.oz, self.cs = dec['ox'], dec['oz'], dec['cs']
            self.bw, self.bh, self.n = dec['bw'], dec['bh'], dec['n']
            self.owner = dec['owner']; self.gate = dec['gate']
            self.cx, self.cy, self.cz = dec['cx'], dec['cy'], dec['cz']
            self.rx0, self.rx1, self.rz0, self.rz1 = dec['rx0'], dec['rx1'], dec['rz0'], dec['rz1']
            self.clr = dec['clr']; self.area = dec['area']; self.native = dec['native']
            self.region_cells = dec['region_cells']
            if ec_p.is_file():
                _ec_raw = ec_p.read_bytes()
                self._ceil_omitted = bool(len(_ec_raw) >= 36 and (__import__('struct').unpack_from('<I', _ec_raw, 32)[0] & _sf.ECMP_FLAG_OMIT_CEIL))
                _, _, self.first, self.cells = _sf.decode_cellmap_ecmp(
                    _ec_raw, dec['rx'], dec['rz'], dec['rw'], dec['rh'], dec['cy'], need_poly=True,
                )
            else:
                cm = pathlib.Path(cellmap_bin) if (cellmap_bin and pathlib.Path(cellmap_bin).is_file()) else (d / 'cellmap.bin')
                if not cm.is_file() and _CELLMAP_CACHE_RESOLVER is not None:
                    _res_cm = _CELLMAP_CACHE_RESOLVER(d, bid)
                    if _res_cm is not None and pathlib.Path(_res_cm).is_file():
                        cm = pathlib.Path(_res_cm)
                if cm.is_file():
                    self.first, self.cells = _load_cellmap_from_bin(cm)
                else:
                    raw = gzip.open(d / 'cellmap.bin.gz', 'rb').read()
                    hdr = np.frombuffer(raw, dtype='<i4', count=2); bw, bh = int(hdr[0]), int(hdr[1])
                    self.first = np.frombuffer(raw, dtype='<i4', count=bw * bh + 1, offset=8)
                    rec = np.dtype([('floor', '<f4'), ('ceil', '<f4'), ('poly', '<i4')])
                    self.cells = np.frombuffer(raw, dtype=rec, offset=8 + 4 * (bw * bh + 1))
        else:
            self.B = json.load(gzip.open(d / 'block.json.gz', 'rt', encoding='utf8'))
            self.ox, self.oz = self.B['origin']; self.cs = self.B['cs']; self.bw, self.bh = self.B['size']
            P = self.B['polys']; self.n = len(P)
            a = np.array([p[:4] for p in P], dtype=np.float64) if P else np.zeros((0, 4))
            self.owner = np.array([p[4] for p in P], dtype=np.int64) if P else np.zeros(0, np.int64)
            self.gate = [p[5] for p in P]
            hf = np.array([p[6:12] for p in P], dtype=np.float64) if P else np.zeros((0, 6))
            self.cx = self.ox + (a[:, 0] + a[:, 2] / 2) * self.cs; self.cz = self.oz + (a[:, 1] + a[:, 3] / 2) * self.cs
            self.cy = hf[:, 2:6].mean(axis=1) if len(hf) else np.zeros(0)
            # rectangle bounds (world x/z) and capsule-clearance tier (block format 2; 0 for format-1 blocks)
            self.rx0 = self.ox + a[:, 0] * self.cs; self.rx1 = self.rx0 + a[:, 2] * self.cs
            self.rz0 = self.oz + a[:, 1] * self.cs; self.rz1 = self.rz0 + a[:, 3] * self.cs
            self.clr = np.array([p[12] if len(p) > 12 else 0 for p in P], dtype=np.int8) if P else np.zeros(0, np.int8)
            self.area = a[:, 2] * a[:, 3] * self.cs * self.cs if len(a) else np.zeros(0)
            self.native = self.owner < self.B['islands']
            # cells per walk region inside this block (tiny pockets under floors / on crates are never the intended spot)
            cells = (a[:, 2] * a[:, 3]).astype(np.int64) if len(a) else np.zeros(0, np.int64)
            if len(cells):
                u, inv = np.unique(self.owner, return_inverse=True); rs = np.bincount(inv, weights=cells)
                self.region_cells = rs[inv]
            else: self.region_cells = np.zeros(0)
            cm = pathlib.Path(cellmap_bin) if (cellmap_bin and pathlib.Path(cellmap_bin).is_file()) else (d / 'cellmap.bin')
            if not cm.is_file() and _CELLMAP_CACHE_RESOLVER is not None:
                _res_cm = _CELLMAP_CACHE_RESOLVER(d, bid)
                if _res_cm is not None and pathlib.Path(_res_cm).is_file():
                    cm = pathlib.Path(_res_cm)
            if cm.is_file():
                self.first, self.cells = _load_cellmap_from_bin(cm)
            else:
                raw = gzip.open(d / 'cellmap.bin.gz', 'rb').read()
                hdr = np.frombuffer(raw, dtype='<i4', count=2); bw, bh = int(hdr[0]), int(hdr[1])
                self.first = np.frombuffer(raw, dtype='<i4', count=bw * bh + 1, offset=8)
                rec = np.dtype([('floor', '<f4'), ('ceil', '<f4'), ('poly', '<i4')])
                self.cells = np.frombuffer(raw, dtype=rec, offset=8 + 4 * (bw * bh + 1))
        self._rev_n0 = self.n
        self._rev_grid = None
        self._rev_tris = None
        self.invalidate_fast_caches()

    def invalidate_fast_caches(self):
        """Clear all derived fast-lookup views/grids and voxel array aliases after mutating geometry or cellmap bindings."""
        self._fast_floor_ready = False
        self._rev_grid_fast = None
        self._fast_floor_bytes = 0
        self._first_arr = None
        self._cells_floor_arr = None
        for _attr in ("_r223_voxel_arrays", "_voxel_arrays_cache"):
            if hasattr(self, _attr):
                try:
                    delattr(self, _attr)
                except Exception:
                    setattr(self, _attr, None)

    def _reset_reviewed_surfaces(self):
        """Idempotently truncate previously attached reviewed surfaces back to static _rev_n0 and invalidate derived caches."""
        n0 = int(getattr(self, "_rev_n0", self.n))
        if n0 < self.n:
            for attr in ("cx", "cy", "cz", "rx0", "rx1", "rz0", "rz1", "region_cells"):
                arr = getattr(self, attr, None)
                if isinstance(arr, np.ndarray) and len(arr) > n0:
                    setattr(self, attr, arr[:n0])
            self.n = n0
        self._rev_n0 = self.n
        self._rev_grid = None
        self._rev_tris = None
        self.invalidate_fast_caches()

    def _static_floor_at(self, x, y, z, up=0.45, down=0.45):
        best = None
        cx = int(math.floor((x - self.ox) / self.cs)); cz = int(math.floor((z - self.oz) / self.cs))
        if 0 <= cx < self.bw and 0 <= cz < self.bh:
            c = cz * self.bw + cx
            for k in range(self.first[c], self.first[c + 1]):
                f = float(self.cells['floor'][k])
                if -down <= f - y <= up and (best is None or abs(f - y) < abs(best - y)):
                    best = f
        return best

    def attach_reviewed_surfaces(self, guides_dir, offset):
        """Append non-redundant triangulated source-reviewed floor patches into in-memory Block geometry using O(1) 2m spatial buckets."""
        self._reset_reviewed_surfaces()
        srs_path = pathlib.Path(guides_dir) / 'source-reviewed-surfaces.json'
        if not srs_path.is_file():
            return np.empty((0, 2), dtype=np.int32)
        shared_groups = (
            {'m21_00_00_00', 'm21_01_00_00', 'm21_02_00_00'},
            {'m12_02_00_00', 'm12_07_00_00'},
        )
        allowed_maps = {self.id}
        for grp in shared_groups:
            if self.id in grp:
                allowed_maps |= grp
        srs = json.loads(srs_path.read_text(encoding='utf-8-sig')).get('surfaces', ())
        entries = [dict(s) for s in srs if s.get('status') == 'source_reviewed' and s.get('map') in allowed_maps and s.get('file')]
        # Movable inclined screw/rod assets in Ruined Forges (m42_00 / m42_03) and encounter/foyer native patches
        # (m21_01 Messmer Dark Chamber doorway; m34_14 Omen Twins dark arena) are baked in native/phase navmesh
        # rather than static MSB voxel geometry; attach uncovered <=44 deg triangles subdivided to <=3.2m grid cells.
        movable_nav_files = {
            'm42_00_00_00': ({'file': '../navmesh/m42_00_00_00.json', '_subdivide_long': True},),
            'm42_03_00_00': (
                {'file': '../navmesh/m42_03_00_00.json', '_subdivide_long': True},
                {'file': '../navmesh/m42_03_00_00_p36flip2.json', '_subdivide_long': True},
            ),
            'm21_01_00_00': ({'file': '../navmesh/m21_01_00_00.json', '_subdivide_long': True, '_bbox_local': (78.0, 350.5, 368.0, 89.0, 354.5, 383.0)},),
            'm34_14_00_00': ({'file': '../navmesh/m34_14_00_00.json', '_subdivide_long': True, '_bbox_local': (440.0, -400.0, -520.0, 650.0, 40.0, -250.0)},),
        }
        for m_id in sorted(allowed_maps):
            if m_id != self.id and m_id in ('m21_01_00_00', 'm34_14_00_00'):
                continue
            for spec in movable_nav_files.get(m_id, ()):
                if _sf.resolve_navmesh_file(pathlib.Path(guides_dir) / spec['file']) is not None:
                    entries.append(dict(spec, map=m_id))
        if not entries:
            return np.empty((0, 2), dtype=np.int32)

        off = np.asarray(offset, dtype=np.float64)
        n0 = self.n
        cur_base = n0
        cx_l, cy_l, cz_l, rx0_l, rx1_l, rz0_l, rz1_l, fidx_l = [], [], [], [], [], [], [], []
        tris_l = []
        extra_arcs = []
        cos_max_slope = math.cos(math.radians(44.0))

        for file_i, s in enumerate(entries):
            fp = _sf.resolve_navmesh_file(pathlib.Path(guides_dir) / s['file'])
            if fp is None:
                continue
            subdiv_long = bool(s.get('_subdivide_long'))
            bbox_loc = s.get('_bbox_local')
            doc = _sf.load_navmesh_doc(fp)
            verts = np.asarray(doc.get('vertices') or (), dtype=np.float64)
            polys = doc.get('polygons') or ()
            adj = doc.get('adjacency') or ()
            if not len(verts) or not len(polys):
                continue
            wverts = verts + off
            poly_tris = {}
            vert_to_tris = {}
            qvert_to_tris = {}
            local_cnt = 0
            for p_idx, poly in enumerate(polys):
                if len(poly) < 3:
                    continue
                if bbox_loc is not None:
                    pv = verts[poly]
                    if (pv[:, 0].max() < bbox_loc[0] or pv[:, 0].min() > bbox_loc[3] or
                            pv[:, 1].max() < bbox_loc[1] or pv[:, 1].min() > bbox_loc[4] or
                            pv[:, 2].max() < bbox_loc[2] or pv[:, 2].min() > bbox_loc[5]):
                        continue
                t_ids = []
                v0 = int(poly[0])
                for ti in range(1, len(poly) - 1):
                    v1, v2 = int(poly[ti]), int(poly[ti + 1])
                    ta0, tb0, tc0 = wverts[v0], wverts[v1], wverts[v2]
                    nrm = np.cross(tb0 - ta0, tc0 - ta0)
                    ln = float(np.linalg.norm(nrm))
                    if ln < 1e-6 or abs(float(nrm[1])) / ln < cos_max_slope:
                        continue
                    max_edge = max(float(np.linalg.norm(tb0 - ta0)), float(np.linalg.norm(tc0 - tb0)), float(np.linalg.norm(ta0 - tc0)))
                    dy_t = float(max(ta0[1], tb0[1], tc0[1]) - min(ta0[1], tb0[1], tc0[1]))
                    if not subdiv_long and (max_edge > 16.0 or dy_t > 3.2):
                        continue
                    k_div = max(1, min(36, int(math.ceil(max_edge / 3.2)))) if (subdiv_long and (max_edge > 4.0 or dy_t > 2.0)) else 1
                    if k_div == 1:
                        sub_list = [(ta0, tb0, tc0, (v0, v1, v2))]
                    else:
                        sub_list = []
                        e_ab = (tb0 - ta0) / k_div
                        e_ac = (tc0 - ta0) / k_div
                        for i_u in range(k_div):
                            for j_v in range(k_div - i_u):
                                p00 = ta0 + i_u * e_ab + j_v * e_ac
                                p10 = p00 + e_ab
                                p01 = p00 + e_ac
                                sub_list.append((p00, p10, p01, None))
                                if i_u + j_v + 1 < k_div:
                                    p11 = p10 + e_ac
                                    sub_list.append((p10, p11, p01, None))
                    for ta, tb, tc, orig_vs in sub_list:
                        mcx = float((ta[0] + tb[0] + tc[0]) / 3.0)
                        mcy = float((ta[1] + tb[1] + tc[1]) / 3.0)
                        mcz = float((ta[2] + tb[2] + tc[2]) / 3.0)
                        if n0 > 0 and (subdiv_long or len(polys) > 250):
                            if (self._static_floor_at(mcx, mcy, mcz) is not None and
                                    self._static_floor_at(float(ta[0]), float(ta[1]), float(ta[2])) is not None and
                                    self._static_floor_at(float(tb[0]), float(tb[1]), float(tb[2])) is not None and
                                    self._static_floor_at(float(tc[0]), float(tc[1]), float(tc[2])) is not None):
                                continue
                        gid = cur_base + local_cnt
                        local_cnt += 1
                        t_ids.append(gid)
                        tris_l.append([ta, tb, tc])
                        rx0_l.append(float(min(ta[0], tb[0], tc[0])))
                        rx1_l.append(float(max(ta[0], tb[0], tc[0])))
                        rz0_l.append(float(min(ta[2], tb[2], tc[2])))
                        rz1_l.append(float(max(ta[2], tb[2], tc[2])))
                        cx_l.append(mcx); cy_l.append(mcy); cz_l.append(mcz)
                        fidx_l.append(file_i)
                        if orig_vs is not None:
                            for vv in orig_vs:
                                vert_to_tris.setdefault(vv, []).append(gid)
                        if subdiv_long:
                            for qpt in (ta, tb, tc):
                                qk = (int(round(float(qpt[0]) * 50.0)), int(round(float(qpt[1]) * 50.0)), int(round(float(qpt[2]) * 50.0)))
                                qvert_to_tris.setdefault(qk, []).append(gid)
                if t_ids and not subdiv_long:
                    poly_tris[p_idx] = t_ids
                    for i_a in range(len(t_ids) - 1):
                        extra_arcs.append((t_ids[i_a], t_ids[i_a + 1]))
                        extra_arcs.append((t_ids[i_a + 1], t_ids[i_a]))
            for shared_list in vert_to_tris.values():
                if len(shared_list) <= 16:
                    for i_a in range(len(shared_list)):
                        for i_b in range(i_a + 1, len(shared_list)):
                            if shared_list[i_a] != shared_list[i_b]:
                                extra_arcs.append((shared_list[i_a], shared_list[i_b]))
                                extra_arcs.append((shared_list[i_b], shared_list[i_a]))
            for shared_list in qvert_to_tris.values():
                if len(shared_list) <= 20:
                    for i_a in range(len(shared_list)):
                        for i_b in range(i_a + 1, len(shared_list)):
                            if shared_list[i_a] != shared_list[i_b]:
                                extra_arcs.append((shared_list[i_a], shared_list[i_b]))
                                extra_arcs.append((shared_list[i_b], shared_list[i_a]))
            if not subdiv_long:
                for u, nbrs in enumerate(adj):
                    if u not in poly_tris:
                        continue
                    for v in nbrs:
                        if v in poly_tris and u != v:
                            for gu in poly_tris[u]:
                                for gv in poly_tris[v]:
                                    extra_arcs.append((gu, gv))
                                    extra_arcs.append((gv, gu))
            cur_base += local_cnt

        m_cnt = len(cx_l)
        if m_cnt == 0:
            return np.empty((0, 2), dtype=np.int32)

        rcx = np.asarray(cx_l, dtype=np.float64)
        rcy = np.asarray(cy_l, dtype=np.float64)
        rcz = np.asarray(cz_l, dtype=np.float64)
        rrx0 = np.asarray(rx0_l, dtype=np.float64)
        rrx1 = np.asarray(rx1_l, dtype=np.float64)
        rrz0 = np.asarray(rz0_l, dtype=np.float64)
        rrz1 = np.asarray(rz1_l, dtype=np.float64)
        rtris = np.asarray(tris_l, dtype=np.float64)

        # Build O(1) 2.0m spatial bucket grid over reviewed triangles (with 0.6m padding)
        rev_grid = {}
        for k in range(m_cnt):
            gx0 = int(math.floor((rrx0[k] - 0.6) * 0.5))
            gx1 = int(math.floor((rrx1[k] + 0.6) * 0.5))
            gz0 = int(math.floor((rrz0[k] - 0.6) * 0.5))
            gz1 = int(math.floor((rrz1[k] + 0.6) * 0.5))
            for gx in range(gx0, gx1 + 1):
                for gz in range(gz0, gz1 + 1):
                    rev_grid.setdefault((gx, gz), []).append(k)

        # Stitch reviewed triangles onto nearby static Format-2 polygons via O(1) static cellmap lookup at sample points!
        if n0 > 0:
            for k in range(m_cnt):
                ta, tb, tc = rtris[k]
                sample_pts = (
                    ta, tb, tc,
                    0.5 * (ta + tb), 0.5 * (tb + tc), 0.5 * (tc + ta),
                    np.array([rcx[k], rcy[k], rcz[k]]),
                )
                joined_sp = set()
                for spt in sample_pts:
                    sx, sy, sz = float(spt[0]), float(spt[1]), float(spt[2])
                    c0_x = int(math.floor((sx - self.ox) / self.cs))
                    c0_z = int(math.floor((sz - self.oz) / self.cs))
                    for d_z in (-2, -1, 0, 1, 2):
                        cz_i = c0_z + d_z
                        if cz_i < 0 or cz_i >= self.bh:
                            continue
                        for d_x in (-2, -1, 0, 1, 2):
                            cx_i = c0_x + d_x
                            if cx_i < 0 or cx_i >= self.bw:
                                continue
                            cell_idx = cz_i * self.bw + cx_i
                            for ci in range(self.first[cell_idx], self.first[cell_idx + 1]):
                                sp = int(self.cells['poly'][ci])
                                if sp < 0 or sp >= n0 or sp in joined_sp:
                                    continue
                                fl_v = float(self.cells['floor'][ci])
                                if abs(fl_v - sy) <= 0.65:
                                    joined_sp.add(sp)
                                    extra_arcs.append((n0 + k, sp))
                                    extra_arcs.append((sp, n0 + k))

        # Cross-file stitching via O(1) 2.0m rev_grid (only between different surface files!)
        seen_rev_pairs = set()
        for bucket in rev_grid.values():
            if len(bucket) < 2:
                continue
            for i_a in range(len(bucket)):
                k = bucket[i_a]
                fk = fidx_l[k]
                for i_b in range(i_a + 1, len(bucket)):
                    j = bucket[i_b]
                    if fk == fidx_l[j]:
                        continue
                    pk = (k, j) if k < j else (j, k)
                    if pk in seen_rev_pairs:
                        continue
                    seen_rev_pairs.add(pk)
                    if rrx0[j] - rrx1[k] > 0.35 or rrx0[k] - rrx1[j] > 0.35 or rrz0[j] - rrz1[k] > 0.35 or rrz0[k] - rrz1[j] > 0.35:
                        continue
                    ta, tb, tc = rtris[k]
                    ja, jb, jc = rtris[j]
                    for spt in (ta, tb, tc, 0.5 * (ta + tb), 0.5 * (tb + tc), 0.5 * (tc + ta)):
                        qj = _closest_pt_tri_3d(spt, ja, jb, jc)
                        if math.hypot(float(qj[0] - spt[0]), float(qj[2] - spt[2])) <= 0.30 and abs(float(qj[1] - spt[1])) <= 0.45:
                            extra_arcs.append((n0 + k, n0 + j))
                            extra_arcs.append((n0 + j, n0 + k))
                            break

        self.invalidate_fast_caches()
        self._rev_n0 = n0
        self._rev_grid = rev_grid
        self._rev_tris = rtris
        self._rev_cx, self._rev_cy, self._rev_cz = rcx, rcy, rcz
        self._rev_rx0, self._rev_rx1, self._rev_rz0, self._rev_rz1 = rrx0, rrx1, rrz0, rrz1
        self._rev_xmin, self._rev_xmax = float(rrx0.min()) - 0.3, float(rrx1.max()) + 0.3
        self._rev_zmin, self._rev_zmax = float(rrz0.min()) - 0.3, float(rrz1.max()) + 0.3

        self.cx = np.concatenate((self.cx, rcx))
        self.cy = np.concatenate((self.cy, rcy))
        self.cz = np.concatenate((self.cz, rcz))
        self.rx0 = np.concatenate((self.rx0, rrx0))
        self.rx1 = np.concatenate((self.rx1, rrx1))
        self.rz0 = np.concatenate((self.rz0, rrz0))
        self.rz1 = np.concatenate((self.rz1, rrz1))
        self.region_cells = np.concatenate((self.region_cells, np.full(m_cnt, 64, dtype=self.region_cells.dtype)))
        self.n = n0 + m_cnt

        return np.asarray(extra_arcs, dtype=np.int32).reshape(-1, 2) if extra_arcs else np.empty((0, 2), dtype=np.int32)

    def clamp_in_poly_world(self, poly, wx, wy, wz, inset=0.05):
        if poly >= self._rev_n0 and self._rev_tris is not None:
            k = int(poly - self._rev_n0)
            ta, tb, tc = self._rev_tris[k]
            q = _closest_pt_tri_3d(np.array([wx, wy, wz], dtype=np.float64), ta, tb, tc)
            cen = np.array([self._rev_cx[k], self._rev_cy[k], self._rev_cz[k]], dtype=np.float64)
            q_in = q + min(0.08, inset) * (cen - q)
            return [float(q_in[0]), float(q_in[1]), float(q_in[2])]
        x0, x1 = float(self.rx0[poly]), float(self.rx1[poly])
        z0, z1 = float(self.rz0[poly]), float(self.rz1[poly])
        ix = min(inset, max(0.0, (x1 - x0) * 0.25))
        iz = min(inset, max(0.0, (z1 - z0) * 0.25))
        cx = min(max(wx, x0 + ix), x1 - ix)
        cz = min(max(wz, z0 + iz), z1 - iz)
        fl = self.floor_at(cx, wy, cz, up=1.5, down=1.5)
        if fl is None:
            fl = self.floor_at(cx, float(self.cy[poly]), cz, up=1.5, down=1.5)
        return [cx, float(self.cy[poly]) if fl is None else float(fl), cz]

    def centroid(self, p): return (float(self.cx[p]), float(self.cy[p]), float(self.cz[p]))

    def _ensure_fast_floor_index(self, checkpoint_fn=None):
        """Lazily build zero-copy ndarray views + 0.5m sub-grid with Y bounds over _rev_tris (bit-exact with floor_at)."""
        if getattr(self, "_fast_floor_ready", False):
            return
        self._first_arr = self.first.view(np.ndarray) if hasattr(self.first, "view") else self.first
        self._cells_floor_arr = self.cells.view(np.ndarray)["floor"] if hasattr(self.cells, "view") else self.cells["floor"]
        rg = getattr(self, "_rev_grid", None)
        rt = getattr(self, "_rev_tris", None)
        if rg is not None and rt is not None and len(rt) > 0:
            rx0 = self._rev_rx0; rx1 = self._rev_rx1
            rz0 = self._rev_rz0; rz1 = self._rev_rz1
            sub = {}
            for k in range(len(rt)):
                if checkpoint_fn is not None and (k & 511) == 0:
                    checkpoint_fn()
                ta, tb, tc = rt[k]
                ax, ay, az = float(ta[0]), float(ta[1]), float(ta[2])
                bx, by, bz = float(tb[0]), float(tb[1]), float(tb[2])
                cx, cy, cz = float(tc[0]), float(tc[1]), float(tc[2])
                ry0 = min(ay, by, cy)
                ry1 = max(ay, by, cy)
                x0e = float(rx0[k]) - 0.25; x1e = float(rx1[k]) + 0.25
                z0e = float(rz0[k]) - 0.25; z1e = float(rz1[k]) + 0.25
                pack = (x0e, x1e, ry0, ry1, z0e, z1e, ax, ay, az, bx, by, bz, cx, cy, cz, k)
                gx0 = int(math.floor(x0e * 4.0)); gx1 = int(math.floor(x1e * 4.0))
                gz0 = int(math.floor(z0e * 4.0)); gz1 = int(math.floor(z1e * 4.0))
                for gx in range(gx0, gx1 + 1):
                    for gz in range(gz0, gz1 + 1):
                        sub.setdefault((gx, gz), []).append(pack)
            fg = {}
            for bi, (gk, items) in enumerate(sub.items()):
                if checkpoint_fn is not None and (bi & 511) == 0:
                    checkpoint_fn()
                fg[gk] = (min(it[2] for it in items), max(it[3] for it in items), tuple(items))
            if checkpoint_fn is not None:
                checkpoint_fn()
            fast_bytes = (
                sys.getsizeof(fg)
                + sum(sys.getsizeof(k_b) + sys.getsizeof(v_b) + sys.getsizeof(v_b[2]) for k_b, v_b in fg.items())
                + len(rt) * 640
            )
            if checkpoint_fn is not None:
                checkpoint_fn()
            self._rev_grid_fast = fg
            self._fast_floor_bytes = fast_bytes
        else:
            self._rev_grid_fast = None
            self._fast_floor_bytes = 0
        self._fast_floor_ready = True

    def _floor_at_reference(self, x, y, z, up=1.0, down=1.0):
        """Exact reference floor_at preserving NumPy low-precision scalar (e.g. np.float32) semantics."""
        best = None
        cx = int(math.floor((x - self.ox) / self.cs)); cz = int(math.floor((z - self.oz) / self.cs))
        if 0 <= cx < self.bw and 0 <= cz < self.bh:
            c = cz * self.bw + cx
            for k in range(self.first[c], self.first[c + 1]):
                f = float(self.cells['floor'][k])
                if -down <= f - y <= up and (best is None or abs(f - y) < abs(best - y)):
                    best = f
        if best is None and getattr(self, '_rev_grid', None) is not None and self._rev_xmin <= x <= self._rev_xmax and self._rev_zmin <= z <= self._rev_zmax:
            cand = self._rev_grid.get((int(math.floor(x * 0.5)), int(math.floor(z * 0.5))))
            if cand:
                p = np.array([x, y, z], dtype=np.float64)
                for k in cand:
                    if x < self._rev_rx0[k] - 0.25 or x > self._rev_rx1[k] + 0.25 or z < self._rev_rz0[k] - 0.25 or z > self._rev_rz1[k] + 0.25:
                        continue
                    ta, tb, tc = self._rev_tris[k]
                    q = _closest_pt_tri_3d(p, ta, tb, tc)
                    if math.hypot(float(q[0]) - x, float(q[2]) - z) <= 0.22:
                        f = float(q[1])
                        if -down <= f - y <= up and (best is None or abs(f - y) < abs(best - y)):
                            best = f
        return best

    def floor_at(self, x, y, z, up=1.0, down=1.0):
        """Walkable cell floor in the column under (x, z) closest to y (within -down..+up), or None."""
        if not (
            isinstance(x, (float, int))
            and isinstance(y, (float, int))
            and isinstance(z, (float, int))
            and isinstance(up, (float, int))
            and isinstance(down, (float, int))
        ):
            return self._floor_at_reference(x, y, z, up=up, down=down)
        if not getattr(self, "_fast_floor_ready", False):
            self._ensure_fast_floor_index()
        best = None
        best_d = 1e30
        cx = int(math.floor((x - self.ox) / self.cs)); cz = int(math.floor((z - self.oz) / self.cs))
        if 0 <= cx < self.bw and 0 <= cz < self.bh:
            c = cz * self.bw + cx
            fa = self._first_arr
            k0 = int(fa[c]); k1 = int(fa[c + 1])
            if k0 < k1:
                cfa = self._cells_floor_arr
                for k in range(k0, k1):
                    f = float(cfa[k])
                    df = f - y
                    if -down <= df <= up:
                        d = -df if df < 0.0 else df
                        if best is None or d < best_d:
                            best_d = d
                            best = f
        if best is None:
            fg = self._rev_grid_fast
            if fg is not None and self._rev_xmin <= x <= self._rev_xmax and self._rev_zmin <= z <= self._rev_zmax:
                bkt = fg.get((int(math.floor(x * 4.0)), int(math.floor(z * 4.0))))
                if bkt is not None:
                    b_ry0, b_ry1, items = bkt
                    eps_y = 1e-9 + 1e-12 * (abs(y) + abs(down) + abs(up))
                    y_lo = y - down - eps_y
                    y_hi = y + up + eps_y
                    if b_ry1 >= y_lo and b_ry0 <= y_hi:
                        rt = self._rev_tris
                        p_arr = None
                        for it in items:
                            if x < it[0] or x > it[1] or z < it[4] or z > it[5] or it[3] < y_lo or it[2] > y_hi:
                                continue
                            qx, qy, qz = _closest_pt_tri_3d_scalar(
                                x, y, z, it[6], it[7], it[8], it[9], it[10], it[11], it[12], it[13], it[14]
                            )
                            hd = math.hypot(qx - x, qz - z)
                            if hd <= 0.22 + 1e-9:
                                df = qy - y
                                if -down - 1e-9 <= df <= up + 1e-9:
                                    d = -df if df < 0.0 else df
                                    if best is not None and d > best_d + 1e-9:
                                        continue
                                    # Only invoke NumPy _closest_pt_tri_3d on boundary-critical triangles
                                    # (within 1e-9 of 0.22m radius, -down/+up cutoff, or distinct-value tie-break with best_d)
                                    # so coplanar hits incur zero allocations while threshold flips are impossible.
                                    if (
                                        hd >= 0.22 - 1e-9
                                        or df <= -down + 1e-9
                                        or df >= up - 1e-9
                                        or (best is not None and qy != best and abs(d - best_d) <= 1e-9)
                                    ):
                                        if p_arr is None:
                                            p_arr = np.array([x, y, z], dtype=np.float64)
                                        ta, tb, tc = rt[it[15]]
                                        q = _closest_pt_tri_3d(p_arr, ta, tb, tc)
                                        if math.hypot(float(q[0]) - x, float(q[2]) - z) <= 0.22:
                                            f = float(q[1])
                                            df = f - y
                                            if -down <= df <= up:
                                                d = -df if df < 0.0 else df
                                                if best is None or d < best_d:
                                                    best_d = d
                                                    best = f
                                                    if y - best_d - eps_y > y_lo:
                                                        y_lo = y - best_d - eps_y
                                                    if y + best_d + eps_y < y_hi:
                                                        y_hi = y + best_d + eps_y
                                    elif best is None or d < best_d:
                                        best_d = d
                                        best = qy
                                        if y - best_d - eps_y > y_lo:
                                            y_lo = y - best_d - eps_y
                                        if y + best_d + eps_y < y_hi:
                                            y_hi = y + best_d + eps_y
        return best

    def resolve_many(self, pts, r=0.75, up=1.0, down=0.6, prefer_big=True):
        """World points (N,3) inside this block -> polygon index (or -1)."""
        pts = np.asarray(pts, dtype=np.float64); N = len(pts)
        best = np.full(N, -1, np.int64); bcost = np.full(N, np.inf)
        n_static = self._rev_n0
        cx0 = np.floor((pts[:, 0] - self.ox) / self.cs).astype(np.int64); cz0 = np.floor((pts[:, 2] - self.oz) / self.cs).astype(np.int64)
        rc = int(math.ceil(r / self.cs))
        for dz in range(-rc, rc + 1):
            for dx in range(-rc, rc + 1):
                cx = cx0 + dx; cz = cz0 + dz
                ok = (cx >= 0) & (cz >= 0) & (cx < self.bw) & (cz < self.bh)
                if not ok.any(): continue
                c = np.where(ok, cz * self.bw + cx, 0)
                f0 = self.first[c]; cnt = np.where(ok, self.first[c + 1] - f0, 0)
                h = (dx * dx + dz * dz) * self.cs * self.cs
                for k in range(int(cnt.max()) if len(cnt) else 0):
                    m = cnt > k; idx = f0 + k
                    fl = self.cells['floor'][np.where(m, idx, 0)].astype(np.float64)
                    dy = pts[:, 1] - fl
                    cost = h + np.where(dy < 0, 4 * dy * dy, np.where(dy <= 1, 0.3 * dy * dy, 0.3 + 2 * (dy - 1) ** 2))
                    m &= (dy >= -down) & (dy <= up) & (cost < bcost)
                    poly = self.cells['poly'][np.where(m, idx, 0)]
                    m &= poly >= 0
                    if prefer_big and n_static:
                        small = self.region_cells[np.clip(poly, 0, n_static - 1)] < 8
                        cost = cost + np.where(small, 3.0, 0.0); m &= cost < bcost
                    bcost = np.where(m, cost, bcost); best = np.where(m, poly, best)
        if self._rev_grid is not None and self._rev_tris is not None and N > 0:
            px_all, py_all, pz_all = pts[:, 0], pts[:, 1], pts[:, 2]
            for k in range(len(self._rev_tris)):
                cand_i = np.flatnonzero(
                    (px_all >= self._rev_rx0[k] - r) & (px_all <= self._rev_rx1[k] + r) &
                    (pz_all >= self._rev_rz0[k] - r) & (pz_all <= self._rev_rz1[k] + r) &
                    (py_all >= self._rev_cy[k] - 4.0 - down) & (py_all <= self._rev_cy[k] + 4.0 + up)
                )
                if not len(cand_i):
                    continue
                ta, tb, tc = self._rev_tris[k]
                poly_id = n_static + k
                for idx_pt in cand_i:
                    i = int(idx_pt)
                    p3 = pts[i]
                    q = _closest_pt_tri_3d(p3, ta, tb, tc)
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

class Store:
    def __init__(self, ids=None):
        man = json.load(open(NB / 'manifest.json'))
        self.ids = sorted(ids or man['blocks'].keys()); self.cache = {}
        self.index = {b: i for i, b in enumerate(self.ids)}
    def get(self, bid):
        if bid not in self.index: return None
        if bid not in self.cache: self.cache[bid] = Block(bid)
        return self.cache[bid]
    def resolve(self, pts, **kw):
        """World points -> (block index, poly) arrays; -1 when unresolved."""
        pts = np.asarray(pts, dtype=np.float64).reshape(-1, 3)
        bi = np.full(len(pts), -1, np.int64); pi = np.full(len(pts), -1, np.int64)
        keys = np.array([block_of(x, z) for x, z in zip(pts[:, 0], pts[:, 2])])
        for bid in set(keys.tolist()):
            B = self.get(bid)
            if B is None: continue
            m = keys == bid; p = B.resolve_many(pts[m], **kw)
            bi[m] = np.where(p >= 0, self.index[bid], -1); pi[m] = p
        return bi, pi
