"""Router over the tiled player navmesh: polygons of all blocks + links of one capability profile.

Modes: confirmed  -> walk on native-navmesh polygons and video/field-confirmed regions; links walk/native/game/video/field
       candidates -> everything the geometry allows within the capability profile
Flags: 'all' (every door / gate / condition satisfiable) or a set of event flags.
"""
import json, math
import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from .blocks import Store, NB
from . import gamefs as g
from . import slim_formats as _sf

PENALTY = dict(seam=0.0, native_walk=0.0, drop=2.0, jump_up=2.0, jump_gap=3.0, native_drop=2.0, native_jump=2.0, ladder=5.0, lift=8.0,
               collapse_floor=5.0, torrent_jump=4.0, torrent_drop=4.0, field_walk=0.0, field_drop=2.0, field_jump=2.0,
               y_walk_gap=0.0, y_drop=2.0, y_jump=3.0, y_step_jump=2.0, y_mount_jump=4.0, y_video_walk=0.0,
               y_spring=2.0, torrent_spring_drop=2.0, waygate=3.0)

BREAK_COST = 0.0     # user decision 2026-10-25: breakables never affect routes (hint only)
# capsule clearance tiers (block format 2): extra cost per metre walked; 0 open, 1 near an unbreakable solid, 2/3 narrow passage
CLR_COST = np.array([0.0, 0.5, 2.0, 4.0])
WALK_LIKE = ('seam', 'native_walk', 'field_walk', 'y_walk_gap', 'y_video_walk')
RADIUS = 0.4         # player capsule radius: portals are shrunk by it at both ends when the line is pulled tight
# ERNav link type -> route_server action kind (walking types have none)
RS_KIND = dict(drop='drop', native_drop='drop', field_drop='drop', torrent_drop='drop', torrent_spring_drop='spring', collapse_floor='drop', jump_up='step_jump', native_jump='step_jump',
               field_jump='step_jump', jump_gap='jump', torrent_jump='mount_jump', ladder='ladder', lift='lift', spiritspring='spring',
               y_drop='drop', y_jump='jump', y_step_jump='step_jump', y_mount_jump='mount_jump', y_spring='spring', waygate='waygate')

class Router:
    def __init__(self, profile='foot-default', mode='confirmed', flags='all', doors=None, allowed_kinds=None, max_drop=None, torrent_zones=True):
        """flags: 'all' or the set of flags KNOWN true (everything else, including unknown, is closed); doors: {id: 'open'|'closed'}
        (a door absent from the dict follows its flags); allowed_kinds: route_server action kinds allowed (None = all);
        max_drop: drop links deeper than this are removed; torrent_zones: Torrent links (mount jumps, mounted drops) that start
        or end on a no-ride polygon (MSB DisableTorrent collision / HorseRideOverride, data/navblocks/torrent) are removed."""
        self.S = S = Store(); self.mode = mode; self.flags = flags; self.doors = doors or {}
        ld = NB / 'links' / profile
        if (ld / 'links.elkz').is_file():
            self.L = _sf.decode_links_elkz(ld / 'links.elkz')
        else:
            Z = np.load(ld / 'links.npz', allow_pickle=False)
            self.L = {k: Z[k] for k in Z.files}
        ids = list(self.L['blocks'])
        vf = ld / 'vias.json'; self.vias = {int(k): v for k, v in json.load(open(vf)).items()} if vf.exists() else {}
        assert ids == S.ids, 'links were generated for a different block set: rerun navlinks.py'
        # topology check: the links must have been generated from exactly these block files (polygon numbering changes on rebuild)
        summ = json.load(open(ld / 'summary.json')) if (ld / 'summary.json').exists() else {}
        cur = __import__('hashlib').sha256((NB / 'manifest.json').read_bytes()).hexdigest()
        if summ.get('blocksManifestSha') != cur:
            raise RuntimeError(f'links/{profile} were generated for other block files (blocksManifestSha {str(summ.get("blocksManifestSha"))[:12]} != {cur[:12]}): rerun navlinks.py before routing')
        self.types = list(self.L['types']); self.statuses = list(self.L['statuses']); self.conds = list(self.L['conds'])
        RG = json.load(open(ld / 'regions.json'))
        if isinstance(RG, dict):      # poly-level evidence layers (schema 2)
            self.field_polys = {tuple(x) for x in RG['field']}; self.video_polys = {tuple(x) for x in RG['video']}; owner_level = None
        else: self.field_polys = self.video_polys = set(); owner_level = {tuple(x) for x in RG}
        fby, vby = {}, {}
        for bb, p in self.field_polys: fby.setdefault(bb, []).append(p)
        for bb, p in self.video_polys: vby.setdefault(bb, []).append(p)
        tr = {t['id']: t for t in json.load(open(g.EXPORT / 'transitions.json', encoding='utf8'))}
        # transition endpoints -> id, so ladder / lift / collapse actions carry their game id
        self.tr_at = {}
        for t in tr.values():
            if t.get('a') and t.get('b'):
                self.tr_at[(tuple(round(v, 1) for v in t['a']), tuple(round(v, 1) for v in t['b']))] = (t['id'], 'a->b')
                self.tr_at[(tuple(round(v, 1) for v in t['b']), tuple(round(v, 1) for v in t['a']))] = (t['id'], 'b->a')
        self.off = np.zeros(len(ids) + 1, np.int64)
        for i, b in enumerate(ids): self.off[i + 1] = self.off[i] + S.get(b).n
        N = int(self.off[-1]); self.N = N
        cx = np.zeros(N); cy = np.zeros(N); cz = np.zeros(N); allowed = np.ones(N, bool); gate_ok = np.ones(N, bool); breakable = np.zeros(N, bool)
        rect = np.zeros((N, 4)); clr = np.zeros(N, np.int8); layer = np.zeros(N, np.int8)   # 0 geometry only, 1 native AI, 2 video, 3 field
        src, dst, w = [], [], []; adj_s, adj_d, adj_w = [], [], []      # adjacency only (walking between touching polygons)
        for i, b in enumerate(ids):
            B = S.get(b); o = self.off[i]
            cx[o:o + B.n] = B.cx; cy[o:o + B.n] = B.cy; cz[o:o + B.n] = B.cz
            rect[o:o + B.n] = np.stack([B.rx0, B.rz0, B.rx1, B.rz1], 1) if B.n else np.zeros((0, 4)); clr[o:o + B.n] = B.clr
            fl = np.zeros(B.n, bool); vi = np.zeros(B.n, bool)
            fl[fby.get(b, [])] = True; vi[vby.get(b, [])] = True
            layer[o:o + B.n] = np.where(fl, 3, np.where(vi, 2, np.where(B.native, 1, 0)))
            if mode == 'confirmed':
                reg = np.array([(b, int(x)) in owner_level for x in B.owner]) if owner_level is not None and B.n else (fl | vi)
                allowed[o:o + B.n] = B.native | reg
            for p, gid in enumerate(B.gate):
                if gid == 'breakable':
                    breakable[o + p] = True
                    if flags != 'all' and 'break' not in flags: gate_ok[o + p] = False
                elif flags != 'all' and gid and not self._gate_open(tr.get(gid)): gate_ok[o + p] = False
            A = np.array(B.B['adjacency'], np.int64).reshape(-1, 2)
            if len(A):
                a, c = A[:, 0] + o, A[:, 1] + o
                d = np.sqrt((B.cx[A[:, 0]] - B.cx[A[:, 1]]) ** 2 + (B.cy[A[:, 0]] - B.cy[A[:, 1]]) ** 2 + (B.cz[A[:, 0]] - B.cz[A[:, 1]]) ** 2)
                d = d * (1 + (CLR_COST[B.clr[A[:, 0]]] + CLR_COST[B.clr[A[:, 1]]]) / 2)
                src += [a, c]; dst += [c, a]; w += [d, d]
                adj_s += [a, c]; adj_d += [c, a]; adj_w += [d, d]
        self.cx, self.cy, self.cz, self.allowed, self.gate_ok, self.rect, self.clr, self.layer = cx, cy, cz, allowed, gate_ok, rect, clr, layer
        L = self.L
        fn = self.off[L['fb']] + L['fp']; tn = self.off[L['tb']] + L['tp']
        st = L['status']; ty = L['type']
        keep = np.ones(len(fn), bool)
        if mode == 'confirmed': keep &= st != self.statuses.index('candidate')
        if flags != 'all':
            cok = np.array([self._cond_ok(c) for c in self.conds]); keep &= cok[L['cond']]
        if allowed_kinds is not None:
            tok = np.array([bool(RS_KIND.get(t) is None or RS_KIND[t] in allowed_kinds or (RS_KIND[t] == 'lift' and ({'lift_a', 'lift_b'} & set(allowed_kinds)))
                                 or (RS_KIND[t] == 'drop' and 'drop_move' in allowed_kinds)) for t in self.types], dtype=bool); keep &= tok[ty]
        self.no_ride = np.zeros(N, bool)
        if torrent_zones:
            for i, b in enumerate(ids):
                f = NB / 'torrent' / f'{b}.npz'
                if f.exists():
                    zr = np.load(f)['noRide']
                    if len(zr) == S.get(b).n: self.no_ride[self.off[i]:self.off[i + 1]] = zr
            mounted_both = np.isin(ty, [self.types.index(t) for t in self.types if t == 'torrent_jump'])
            mounted_from = np.isin(ty, [self.types.index(t) for t in self.types if t in ('torrent_drop', 'torrent_spring_drop') or RS_KIND.get(t) in ('mount_jump', 'spring')])
            keep &= ~(mounted_both & (self.no_ride[fn] | self.no_ride[tn]))
            keep &= ~(mounted_from & self.no_ride[fn])
        if max_drop is not None:
            dropish = np.isin(ty, [self.types.index(t) for t in self.types if RS_KIND.get(t) == 'drop' and t != 'torrent_spring_drop'])
            keep &= ~(dropish & (L['dz'] < -max_drop))
        pen = np.array([PENALTY.get(t, 2.0) for t in self.types])[ty] + np.where(st == self.statuses.index('candidate'), 8.0, 0.0)
        A_ = np.stack([L['ax'], L['ay'], L['az']], 1).astype(np.float64); B_ = np.stack([L['bx'], L['by'], L['bz']], 1).astype(np.float64)
        C1 = np.stack([cx[fn], cy[fn], cz[fn]], 1); C2 = np.stack([cx[tn], cy[tn], cz[tn]], 1)
        lw = np.linalg.norm(C1 - A_, axis=1) + np.linalg.norm(A_ - B_, axis=1) + np.linalg.norm(B_ - C2, axis=1)
        walk = np.isin(ty, [self.types.index(t) for t in WALK_LIKE if t in self.types])
        lw = np.where(walk, lw * (1 + (CLR_COST[clr[fn]] + CLR_COST[clr[tn]]) / 2), lw) + pen
        src.append(fn[keep]); dst.append(tn[keep]); w.append(lw[keep])
        self.link_src, self.link_dst, self.link_idx = fn[keep], tn[keep], np.where(keep)[0]
        self._lk = None
        src = np.concatenate(src); dst = np.concatenate(dst); w = np.concatenate(w).astype(np.float64) + 1e-3
        w = w + np.where(breakable[dst] & ~breakable[src], BREAK_COST, 0.0)      # entering a crate / sack: avoid unless needed
        self.breakable = breakable
        # walking restriction (confirmed mode) and closed gates: drop edges entering forbidden polygons
        ok = gate_ok[dst] & gate_ok[src]
        self.base_src, self.base_dst, self.base_w, self.base_ok = src, dst, w, ok
        self.G = None
        # walking-only graph: polygon adjacency + block seams (used to draw walk links through the corridor, not as straight lines)
        sm = self.types.index('seam') if 'seam' in self.types else -1
        ms = (ty == sm)
        ws = np.concatenate([*adj_s, fn[ms]]) if adj_s else fn[ms]; wd = np.concatenate([*adj_d, tn[ms]]) if adj_d else tn[ms]
        ww = np.concatenate([*adj_w, lw[ms]]) if adj_w else lw[ms]
        okw = gate_ok[ws] & gate_ok[wd]
        self.WG = csr_matrix((ww[okw].astype(np.float64) + 1e-3, (ws[okw], wd[okw])), shape=(N, N))

    LAYERS = ('geometry', 'native', 'video', 'field')

    def evidence(self, path):
        """Walked length (m, centroid to centroid) per evidence layer of the polygons, and link counts per status."""
        out = {k: 0.0 for k in self.LAYERS}; links = {}
        for u, v in zip(path[:-1], path[1:]):
            d = float(np.sqrt((self.cx[u] - self.cx[v]) ** 2 + (self.cz[u] - self.cz[v]) ** 2)); out[self.LAYERS[self.layer[v]]] += d
            j = self._link(u, v)
            if j is not None and self.types[self.L['type'][j]] not in WALK_LIKE:
                k = self.types[self.L['type'][j]] + ':' + self.statuses[self.L['status'][j]]; links[k] = links.get(k, 0) + 1
        return dict(lengthByLayer={k: round(v, 1) for k, v in out.items()}, links=links)

    def _gate_open(self, t):
        if t is not None and t.get('id') in self.doors: return self.doors[t['id']] == 'open'
        if t is None or self.flags == 'all': return True
        if t['type'] == 'boss_fog': return True
        for c in t.get('conditions', []):
            if c.get('kind') == 'flag' and c['flag'] not in self.flags: return False
            if c.get('kind') == 'flag_any' and not any(f in self.flags for f in c['flags']): return False
        return True

    def _cond_ok(self, c):
        if not c or self.flags == 'all': return True
        if c == 'riding': return 'riding' in self.flags
        fl = [int(x) for x in c.split(':')[-1].split(',') if x.strip().isdigit()]
        return all(f in self.flags for f in fl)

    def graph(self, extra_allowed=()):
        allowed = self.allowed.copy()
        for n in extra_allowed: allowed[n] = True
        ok = self.base_ok & allowed[self.base_dst] & allowed[self.base_src]
        s, d, w = self.base_src[ok], self.base_dst[ok], self.base_w[ok]
        o = np.lexsort((w, d, s)); s, d, w = s[o], d[o], w[o]
        first = np.ones(len(s), bool); first[1:] = (s[1:] != s[:-1]) | (d[1:] != d[:-1])
        return csr_matrix((w[first], (s[first], d[first])), shape=(self.N, self.N))

    def node_of(self, p, r=3.0):
        bi, pi = self.S.resolve([p], r=r, up=4.0, down=1.0)
        return int(self.off[bi[0]] + pi[0]) if bi[0] >= 0 else -1

    def goal_nodes(self, p, r=1.6):
        pts = [p] + [[p[0] + r * math.cos(a) * f, p[1], p[2] + r * math.sin(a) * f] for f in (0.5, 1.0) for a in np.linspace(0, 2 * math.pi, 8, endpoint=False)]
        bi, pi = self.S.resolve(pts, r=0.5, up=2.0, down=2.0)
        return sorted({int(self.off[b] + q) for b, q in zip(bi, pi) if b >= 0})

    def route(self, a, b, G=None):
        s = self.node_of(a); goals = self.goal_nodes(b)
        if s < 0 or not goals: return dict(ok=False, reason='start/goal not on navmesh')
        G = G if G is not None else self.graph(extra_allowed=[s] + goals)
        dist, pred = dijkstra(G, indices=s, return_predecessors=True)
        gbest = min(goals, key=lambda n: dist[n])
        if not np.isfinite(dist[gbest]): return dict(ok=False, reason='unreachable')
        path = [gbest]
        while path[-1] != s: path.append(int(pred[path[-1]]))
        path.reverse()
        path = self.expand(path)
        sa, sb = self.snap(s, a), self.snap(gbest, b)
        line, air = self.line(path, sa, sb)
        return dict(ok=True, cost=float(dist[gbest]), polys=len(path), path=[self.describe(n) for n in path], steps=self.steps(path),
                    line=line, lineLinkSegments=air, lineSegmentTypes=self.last_segment_types, evidence=self.evidence(path),
                    snapStart=round(math.dist(sa, a), 3), snapTarget=round(math.dist(sb, b), 3))

    def expand(self, path):
        """Replace walk links between non-touching polygons (native AI adjacency, field / video walks without recorded points)
        by the chain of touching polygons between them, so the pulled line stays inside the walkable corridor instead of
        cutting a straight line through walls.  Kept as a straight link only if no such chain exists nearby."""
        out = [path[0]]
        for u, v in zip(path[:-1], path[1:]):
            j = self._link(u, v)
            if self.portal(u, v) is None and j is not None and self.types[self.L['type'][j]] in WALK_LIKE and j not in self.vias:
                lim = 3.0 * math.dist((self.cx[u], self.cy[u], self.cz[u]), (self.cx[v], self.cy[v], self.cz[v])) + 30.0
                dist, pred = dijkstra(self.WG, indices=u, return_predecessors=True, limit=lim)
                if np.isfinite(dist[v]):
                    sub = [v]
                    while sub[-1] != u: sub.append(int(pred[sub[-1]]))
                    out.extend(reversed(sub[:-1])); continue
            out.append(v)
        return out

    def snap(self, n, p):
        """Closest point of polygon n's rectangle to p (floor height of the polygon): the line starts/ends on the navmesh, never
        reconnected to the raw target, so snapTarget is the real end error."""
        x0, z0, x1, z1 = self.rect[n]
        return [float(min(max(p[0], x0), x1)), float(self.cy[n]), float(min(max(p[2], z0), z1))]

    def _link(self, a, b):
        if self._lk is None:
            k = self.link_src.astype(np.int64) * self.N + self.link_dst; o = np.argsort(k); self._lk = (k[o], self.link_idx[o])
        keys, idx = self._lk; q = a * self.N + b; i = np.searchsorted(keys, q)
        return int(idx[i]) if i < len(keys) and keys[i] == q else None

    def _clamp(self, n, p2):
        x0, z0, x1, z1 = self.rect[n]
        return np.array([min(max(p2[0], x0), x1), min(max(p2[1], z0), z1)], float)

    def portal(self, a, b):
        """Shared edge of two touching rectangles (x/z), shrunk by the capsule radius at both ends; None if they do not touch."""
        A, B = self.rect[a], self.rect[b]; e = 1e-4
        ox0, ox1, oz0, oz1 = max(A[0], B[0]), min(A[2], B[2]), max(A[1], B[1]), min(A[3], B[3])
        if abs(ox1 - ox0) < e and oz1 - oz0 > e: p, q = np.array([ox0, oz0]), np.array([ox0, oz1])
        elif abs(oz1 - oz0) < e and ox1 - ox0 > e: p, q = np.array([ox0, oz0]), np.array([ox1, oz0])
        else: return None
        L = np.linalg.norm(q - p); u = (q - p) / L; s = min(RADIUS, L / 2)
        return p + u * s, q - u * s

    def line(self, path, a, b):
        """(line, linkSegments): route polyline [[x,y,z],...] pulled tight inside the polygon corridor (funnel over the portals); links (jumps, drops,
        ladders, lifts...) and non-touching walk links are fixed waypoints.  Never leaves the corridor, so it never cuts through an
        unbreakable solid, and keeps the capsule radius at portal ends."""
        L = self.L; out = [[float(a[0]), float(a[1]), float(a[2])]]; air = []; segtype = {}      # segment index -> ERNav link type
        run = [(np.array([a[0], a[2]]), np.array([a[0], a[2]]), float(a[1]))]
        def flush(end2, endy):
            run.append((end2, end2, endy)); pts = funnel(run)
            out.extend([[float(x), float(y), float(z)] for (x, z), y in pts[1:]])
        for u, v in zip(path[:-1], path[1:]):
            pr = self.portal(u, v); j = self._link(u, v)
            # a jump / drop / ladder / lift link between touching polygons at clearly different heights is drawn as the link
            if j is not None and pr is not None and (self.types[L['type'][j]] in WALK_LIKE or abs(self.cy[u] - self.cy[v]) <= 0.6): j = None
            if j is None and pr is not None:
                c = np.array([self.cx[u], self.cz[u]]); d = np.array([self.cx[v], self.cz[v]]) - c
                p, q = pr; y = float((self.cy[u] + self.cy[v]) / 2)
                # left/right as seen travelling from u to v
                left, right = (p, q) if d[0] * (p[1] - c[1]) - d[1] * (p[0] - c[0]) > 0 else (q, p)
                if getattr(self, 'centerline', False):      # corridor centre line: through every portal's midpoint (each piece inside one rectangle)
                    m = (left + right) / 2; left = right = m
                run.append((left, right, y))
            elif j is not None:
                A2 = np.array([L['ax'][j], L['az'][j]], float); B2 = np.array([L['bx'][j], L['bz'][j]], float)
                # end the pulled run inside polygon u (a link's take-off point can lie just outside it; pulling the line
                # straight to it would leave the corridor), then step to the take-off point
                Au = self._clamp(u, A2)
                flush(Au, float(self.cy[u]))
                if np.hypot(*(Au - A2)) > 0.05: out.append([float(L['ax'][j]), float(L['ay'][j]), float(L['az'][j])])
                k0 = len(out) - 1
                out.extend([[float(x), float(y), float(z)] for x, y, z in self.vias.get(j, [])])      # the walked / seen path, not a straight line
                out.append([float(L['bx'][j]), float(L['by'][j]), float(L['bz'][j])])
                if self.types[L['type'][j]] not in WALK_LIKE: air.extend(range(k0, len(out) - 1))     # every sub-segment of the link itself
                for k in range(k0, len(out) - 1): segtype[k] = self.types[L['type'][j]]
                Bv = self._clamp(v, B2)      # continue from inside the landing polygon
                if np.hypot(*(Bv - B2)) > 0.05:
                    out.append([float(Bv[0]), float(self.cy[v]), float(Bv[1])]); run[:] = [(Bv, Bv, float(self.cy[v]))]
                else: run[:] = [(B2, B2, float(L['by'][j]))]
            else:
                C = np.array([self.cx[v], self.cz[v]]); flush(C, float(self.cy[v])); run[:] = [(C, C, float(self.cy[v]))]
        flush(np.array([b[0], b[2]]), float(b[1]))
        self.last_segment_types = [segtype.get(k, 'walk') for k in range(len(out) - 1)]
        return [[round(x, 2), round(y, 2), round(z, 2)] for x, y, z in out], air

    def steps(self, path):
        """Link steps along a polygon path (walking between adjacent polygons is implicit)."""
        if self._lk is None:
            k = self.link_src.astype(np.int64) * self.N + self.link_dst; o = np.argsort(k); self._lk = (k[o], self.link_idx[o])
        keys, idx = self._lk; L = self.L; out = []
        for a, b in zip(path[:-1], path[1:]):
            q = a * self.N + b; i = np.searchsorted(keys, q)
            if i < len(keys) and keys[i] == q:
                j = idx[i]; t = self.types[L['type'][j]]
                if t in ('seam', 'native_walk', 'field_walk'): continue
                A = [round(float(L['ax'][j]), 3), round(float(L['ay'][j]), 3), round(float(L['az'][j]), 3)]
                B = [round(float(L['bx'][j]), 3), round(float(L['by'][j]), 3), round(float(L['bz'][j]), 3)]
                tid = self.tr_at.get((tuple(round(v, 1) for v in A), tuple(round(v, 1) for v in B)))
                out.append(dict(type=t, status=self.statuses[L['status'][j]], dz=round(float(L['dz'][j]), 2), cond=self.conds[L['cond'][j]],
                                at=[round(v, 1) for v in A], frm=A, to=B, id=tid[0] if tid else None, direction=tid[1] if tid else None))
        return out

    def describe(self, n):
        bi = int(np.searchsorted(self.off, n, side='right') - 1)
        return [self.S.ids[bi], int(n - self.off[bi]), round(float(self.cx[n]), 2), round(float(self.cy[n]), 2), round(float(self.cz[n]), 2)]


def funnel(portals):
    """Simple stupid funnel algorithm (Mononen) on x/z.  portals: [(left2, right2, y)], first and last are points.
    Returns [((x, z), y)] corners including both ends."""
    def area(a, b, c): return (c[0] - a[0]) * (b[1] - a[1]) - (b[0] - a[0]) * (c[1] - a[1])
    eq = lambda p, q: abs(p[0] - q[0]) < 1e-6 and abs(p[1] - q[1]) < 1e-6
    apex, left, right = portals[0][0], portals[0][0], portals[0][1]
    ai = li = ri = 0; out = [(apex, portals[0][2])]; i = 1; n = len(portals)
    while i < n:
        l, r, y = portals[i]
        if area(apex, right, r) <= 0:
            if eq(apex, right) or area(apex, left, r) > 0: right, ri = r, i
            else:
                out.append((left, portals[li][2])); apex, ai = left, li; left = right = apex; li = ri = ai; i = ai + 1; continue
        if area(apex, left, l) >= 0:
            if eq(apex, left) or area(apex, right, l) < 0: left, li = l, i
            else:
                out.append((right, portals[ri][2])); apex, ai = right, ri; left = right = apex; li = ri = ai; i = ai + 1; continue
        i += 1
    if not eq(out[-1][0], portals[-1][0]): out.append((portals[-1][0], portals[-1][2]))
    return out
