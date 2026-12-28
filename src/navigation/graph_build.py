"""Fast construction of route_server.Graph with identical results.

Graph.__init__ in route_server.py stays the specification.  This module fills
the same fields with the same values, the same order and the same
floating-point bits; it only batches with numpy what the original computes one
polygon or one edge at a time.  It never changes which faces are joined.

Rules that keep it identical (measured on numpy 2.x, see the equivalence test):
- dot products use np.vecdot and norms np.sqrt(np.vecdot(x, x)): the same
  kernel as the scalar `a @ b` / np.linalg.norm.  Sums of products and einsum
  are NOT identical and must not be used here.
- batched code only decides which candidates can be skipped; every value that
  is stored (portal points) is computed with the original scalar expression.
- spatial queries use the same trees built from the same arrays.

Anything unusual raises _Fallback; the caller then builds with
Graph(files, transforms).
"""
import itertools, json, math, os, time
import numpy as np
from scipy.spatial import cKDTree
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components
from mesh_seams import tile_seams
from graph_cache import NativeMeshes
from planner_jobs import checkpoint, Superseded, DeadlineExceeded
import slim_formats as _sf

LAST_TIMINGS = {}
_SCOPES = ('walkthrough_identified_stationary_collectible_floor', 'video_observed_structure_floor')


class _Fallback(Exception):
    """This input is outside what the fast builder reproduces exactly."""


def _portals(g, v, fo, adjacency, portals):
    # Original: self.portals[fo+i,fo+n]=np.mean(v[portal],axis=0) for n,portal in zip(neighbors,d['portals'][i])
    fast = len(portals) >= len(adjacency)
    flat = []
    if fast:
        for neighbors, row in zip(adjacency, portals):
            if len(neighbors) != len(row):
                fast = False
                break
            flat.extend(row)
    if fast and flat:
        try:
            P = np.asarray(flat)
        except ValueError:
            fast = False
        else:
            fast = P.ndim == 2 and P.shape[1] == 2 and P.dtype.kind in 'iu'
    if fast:
        if flat:
            mids = (v[P[:, 0]] + v[P[:, 1]]) / 2
            keys = [(fo + i, fo + n) for i, neighbors in enumerate(adjacency) for n in neighbors]
            g.portals.update(zip(keys, mids))
        return
    for i, neighbors in enumerate(adjacency):  # unusual file: the original statement
        if i % 1024 == 0:
            checkpoint()
        for n, portal in zip(neighbors, portals[i]):
            g.portals[fo + i, fo + n] = np.mean(v[portal], axis=0)


def _load(g, files, transforms, normalize):
    parts = []
    nv = 0
    bounds = []
    supplemental = set()
    groups = []
    ranges = []
    for file in files:
        checkpoint()
        d = _sf.load_navmesh_doc(file)
        vo = nv
        fo = len(g.polys)
        v = np.asarray(d['vertices'], dtype=float)
        if d.get('nativeUserEdges'):
            g.native_meshes[d['map']] = str(file.resolve())
        if len(v) == 0:
            continue
        if v.ndim != 2 or v.shape[1] != 3:
            raise _Fallback('vertex array shape')
        if d.get('evidence', {}).get('scope') in _SCOPES:
            group = set(range(fo, fo + len(d['polygons'])))
            supplemental.update(group)
            groups.append(group)
            ranges.append((fo, fo + len(d['polygons'])))
        _, offset = normalize(d['map'], [0, 0, 0])
        offset = (transforms or {}).get(d['map'], offset)
        v += offset
        parts.append(v)
        nv += len(v)
        g.polys.extend([[n + vo for n in poly] for poly in d['polygons']])
        g.face_maps.extend([d['map']] * len(d['polygons']))
        adjacency = d['adjacency']
        g.adj.extend([[n + fo for n in neighbors] for neighbors in adjacency])
        _portals(g, v, fo, adjacency, d['portals'])
        bounds.extend((i + fo, a + vo, b + vo) for i, a, b in d['boundaries'])
    if not parts or not g.polys:
        raise _Fallback('empty graph')
    g.v = np.concatenate(parts)
    if not np.isfinite(g.v).all():
        raise _Fallback('non-finite vertex')
    return bounds, supplemental, groups, ranges


def _faces(g):
    # Original: centers / face_low / face_high = self.v[p].mean / .min / .max (axis=0) per polygon.
    v = g.v
    n = len(g.polys)
    lens = np.fromiter(map(len, g.polys), dtype=np.int64, count=n)
    flat = np.fromiter(itertools.chain.from_iterable(g.polys), dtype=np.int64, count=int(lens.sum()))
    offs = np.cumsum(lens) - lens
    centers = np.empty((n, 3))
    low = np.empty((n, 3))
    high = np.empty((n, 3))
    negative_zero = bool((np.signbit(v) & (v == 0)).any())
    for k in np.unique(lens).tolist():
        checkpoint()
        rows = np.flatnonzero(lens == k)
        if 2 <= k <= 9 and not negative_zero:
            G = v[flat[offs[rows][:, None] + np.arange(k)]]
            acc = G[:, 0].copy()
            lo = G[:, 0].copy()
            hi = G[:, 0].copy()
            for j in range(1, k):
                acc += G[:, j]
                np.minimum(lo, G[:, j], out=lo)
                np.maximum(hi, G[:, j], out=hi)
            centers[rows] = acc / k
            low[rows] = lo
            high[rows] = hi
        else:
            for i in rows.tolist():
                p = g.polys[i]
                centers[i] = v[p].mean(axis=0)
                low[i] = v[p].min(axis=0)
                high[i] = v[p].max(axis=0)
    g.centers = centers
    g.tree = cKDTree(g.centers)
    g.face_low = low
    g.face_high = high
    return lens, flat, offs


_MARGIN = 1e-4


def _shape(g, index):
    """Per polygon: box diagonal and the squared distance up to which closest_tri is well conditioned.

    closest_tri returns a point of the triangle, so a point outside the polygon's
    box by more than a tolerance cannot pass the tolerance test - provided the
    floating-point result stays near the triangle.  Its error is below
    1e-12*s^3*D^2/N (s box diagonal, D distance of the point from the vertices,
    N smallest squared fan-triangle cross product; the analytic bound has a
    constant of about 320 machine epsilons).  Within `reach` that error is under
    _MARGIN; beyond it the batched code never skips the polygon.
    """
    lens, flat, offs = index
    v = g.v
    n = len(lens)
    diff = g.face_high - g.face_low
    diag = np.sqrt(np.vecdot(diff, diff))
    nmin = np.full(n, np.inf)
    for k in np.unique(lens).tolist():
        if k < 3:
            continue
        checkpoint()
        rows = np.flatnonzero(lens == k)
        G = v[flat[offs[rows][:, None] + np.arange(k)]]
        best = np.full(len(rows), np.inf)
        for j in range(1, k - 1):
            c = np.cross(G[:, j] - G[:, 0], G[:, j + 1] - G[:, 0])
            np.minimum(best, np.vecdot(c, c), out=best)
        nmin[rows] = best
    with np.errstate(divide='ignore', invalid='ignore', over='ignore'):
        reach = np.minimum(nmin * _MARGIN / (1e-12 * diag * diag * diag), nmin / (1e-12 * diag * diag))
    reach[np.isnan(reach)] = 0.
    return diag, reach


def _frame_codes(face_maps):
    # same_support_frame(a, b) of Graph.__init__  <=>  code[a] == code[b]
    codes = {}
    by_map = {}
    for m in dict.fromkeys(face_maps):
        by_map[m] = codes.setdefault(m[:4] if m.startswith(('m60_', 'm61_')) else m, len(codes))
    return np.fromiter((by_map[m] for m in face_maps), dtype=np.int64, count=len(face_maps))


def _same_support_frame(a, b):  # Graph.__init__, verbatim
    return a == b or a.startswith(('m60_', 'm61_')) and b.startswith(a[:4])


def _cannot_match(P, cand, g, shape, tol_xz, tol_y):
    """True where polygon cand[i, j] cannot pass the closest-point test of midpoint P[i]."""
    diag, reach = shape
    p = P[:, None, :]
    gap = np.maximum(np.maximum(g.face_low[cand] - p, p - g.face_high[cand]), 0.)
    outside = (gap[..., 0] > tol_xz + _MARGIN) | (gap[..., 2] > tol_xz + _MARGIN) | (gap[..., 1] > tol_y + _MARGIN)
    far = np.sqrt(np.vecdot(gap, gap)) + diag[cand]
    return outside & (far * far < reach[cand])


def _coincident(g, bounds):
    # Original: boundary edges whose two endpoints round to the same 2 cm keys are stitched.
    v = g.v
    adj = g.adj
    portals = g.portals
    seams = {}
    g.stitched = 0
    if not bounds:
        return
    B = np.asarray(bounds, dtype=np.int64)
    ka = np.round(v[B[:, 1]] * 50).astype(int).tolist()
    kb = np.round(v[B[:, 2]] * 50).astype(int).tolist()
    for n, (face, a, b) in enumerate(bounds):
        if n % 4096 == 0:
            checkpoint()
        pa = tuple(ka[n])
        pb = tuple(kb[n])
        key = (pa, pb) if pa <= pb else (pb, pa)
        found = seams.get(key)
        if found is None:
            seams[key] = [face]
            continue
        for other in found:
            if face == other:
                continue
            adj[face].append(other)
            adj[other].append(face)
            mid = (v[a] + v[b]) / 2
            portals[face, other] = mid
            portals[other, face] = mid
            g.stitched += 1
        found.append(face)


# Batched tests may only skip a candidate that is this far outside a threshold;
# everything nearer is decided by the original scalar statements.
_GUARD = 1e-7
_CHUNK = 1 << 20
_MAX_PAIRS = 20_000_000


def _near_half(x):
    return np.abs(x - np.floor(x) - .5) < 1e-6


def _line_key(vertices, x, y):
    # mesh_seams.overlapping_seams, first pass, verbatim.
    a, b = vertices[x], vertices[y]
    u = b - a
    length = np.linalg.norm(u)
    if length < .005:
        return None
    u = u / length
    if u[np.argmax(np.abs(u))] < 0:
        u = -u
    origin = a - u * (a @ u)
    return tuple(np.round(u * 1000).astype(int)) + tuple(np.round(origin * 50).astype(int))


def _bucket_pairs(keys):
    """Every (later, earlier) pair of rows with equal keys; rows are in boundary order."""
    empty = np.empty(0, dtype=np.int64)
    if not len(keys):
        return empty, empty
    _, inv = np.unique(keys, axis=0, return_inverse=True)
    inv = inv.ravel()
    sizes = np.bincount(inv).astype(np.int64)
    order = np.argsort(inv, kind='stable')
    starts = np.cumsum(sizes) - sizes
    total = int((sizes * (sizes - 1) // 2).sum())
    if total > _MAX_PAIRS:
        raise _Fallback('seam bucket pairs %d' % total)
    later = []
    earlier = []
    for m in np.unique(sizes[sizes > 1]).tolist():
        ti, tj = np.triu_indices(m, 1)
        base = starts[sizes == m][:, None]
        earlier.append(order[base + ti].ravel())
        later.append(order[base + tj].ravel())
    if not later:
        return empty, empty
    return np.concatenate(later), np.concatenate(earlier)


def _overlapping(vertices, bounds, stats):
    """mesh_seams.overlapping_seams: the same result list in the same order."""
    seen = set()
    result = []
    if not bounds:
        return result
    B = np.asarray(bounds, dtype=np.int64)
    F = B[:, 0]
    A = vertices[B[:, 1]]
    Bv = vertices[B[:, 2]]
    U = Bv - A
    L = np.sqrt(np.vecdot(U, U))
    valid = ~(L < .005)
    for n in np.flatnonzero(np.abs(L - .005) < _GUARD).tolist():  # at the threshold: the original statement decides
        valid[n] = not (np.linalg.norm(vertices[bounds[n][2]] - vertices[bounds[n][1]]) < .005)
    rows = np.flatnonzero(valid)
    Ar = A[rows]
    Br = Bv[rows]
    Un = U[rows] / L[rows][:, None]
    flip = Un[np.arange(len(rows)), np.argmax(np.abs(Un), axis=1)] < 0
    Uf = np.where(flip[:, None], -Un, Un)
    Og = Ar - Uf * np.vecdot(Ar, Uf)[:, None]
    raw = np.concatenate([Uf * 1000, Og * 50], axis=1)
    keys = np.round(raw).astype(int)
    risky = np.flatnonzero(_near_half(raw).any(axis=1))  # a rounding tie: take the key from the original statements
    stats['seamKeysScalar'] = int(len(risky))
    for r in risky.tolist():
        if r % 4096 == 0:
            checkpoint()
        n = int(rows[r])
        key = _line_key(vertices, bounds[n][1], bounds[n][2])
        if key is None:
            raise _Fallback('seam key at the length threshold')
        keys[r] = key
    checkpoint()
    later, earlier = _bucket_pairs(keys)
    stats['seamPairs1'] = int(len(later))
    keep = []
    for s in range(0, len(later), _CHUNK):
        checkpoint()
        li = later[s:s + _CHUNK]
        ei = earlier[s:s + _CHUNK]
        a = Ar[li]
        u = Uf[li]
        oa = Ar[ei]
        ob = Br[ei]
        ok = F[rows[li]] != F[rows[ei]]
        c1 = np.cross(oa - a, u)
        c2 = np.cross(ob - a, u)
        d = np.maximum(np.sqrt(np.vecdot(c1, c1)), np.sqrt(np.vecdot(c2, c2)))
        ok &= ~(d > .002 + _GUARD)
        au = np.vecdot(a, u)
        bu = np.vecdot(Br[li], u)
        oau = np.vecdot(oa, u)
        obu = np.vecdot(ob, u)
        low = np.maximum(np.minimum(au, bu), np.minimum(oau, obu))
        high = np.minimum(np.maximum(au, bu), np.maximum(oau, obu))
        ok &= ~(high - low < .005 - _GUARD)
        keep.append(np.flatnonzero(ok) + s)
    idx = np.concatenate(keep) if keep else np.empty(0, dtype=np.int64)
    idx = idx[np.lexsort((earlier[idx], later[idx]))]  # the original visits edges in order, earlier edges in order
    stats['seamChecks1'] = int(len(idx))
    current = -1
    for n, m in zip(rows[later[idx]].tolist(), rows[earlier[idx]].tolist()):
        if n != current:
            checkpoint()
            current = n
            face, x, y = bounds[n]
            a, b = vertices[x], vertices[y]
            u = b - a
            length = np.linalg.norm(u)
            u = u / length
            if u[np.argmax(np.abs(u))] < 0:
                u = -u
            origin = a - u * (a @ u)
        other, ox, oy = bounds[m]
        oa, ob = vertices[ox], vertices[oy]
        if face == other or (min(face, other), max(face, other)) in seen:
            continue
        if max(np.linalg.norm(np.cross(oa - a, u)), np.linalg.norm(np.cross(ob - a, u))) > .002:
            continue
        low = max(min(a @ u, b @ u), min(oa @ u, ob @ u))
        high = min(max(a @ u, b @ u), max(oa @ u, ob @ u))
        if high - low < .005:
            continue
        result.append((face, other, origin + u * (low + high) / 2))
        seen.add((min(face, other), max(face, other)))
    _overlapping_second(vertices, bounds, B, seen, result, stats)
    return result


def _overlapping_second(vertices, bounds, B, seen, result, stats):
    """mesh_seams.overlapping_seams, second pass: edges meeting at near-identical vertices."""
    nb = len(bounds)
    F = B[:, 0]
    S = B[:, 1:3].ravel()
    uniq, first, counts = np.unique(S, return_index=True, return_counts=True)
    rank = np.argsort(first, kind='stable')
    ids = uniq[rank]  # == list(incident): vertices in order of first appearance
    pairs = cKDTree(vertices[ids]).query_pairs(.002, output_type='ndarray')
    stats['seamPairs2'] = int(len(pairs))
    stats['seamChecks2'] = 0
    if not len(pairs):
        return
    inc = np.argsort(S, kind='stable') // 2  # incident edges of each vertex, in edge order
    starts = np.cumsum(counts) - counts
    ux = rank[pairs[:, 0]]
    uy = rank[pairs[:, 1]]
    cx = counts[ux]
    cy = counts[uy]
    per = cx * cy
    total = int(per.sum())
    if total > _MAX_PAIRS:
        raise _Fallback('seam vertex pairs %d' % total)
    pidx = np.repeat(np.arange(len(pairs)), per)
    local = np.arange(total) - np.repeat(np.cumsum(per) - per, per)
    cyp = cy[pidx]
    I = inc[starts[ux][pidx] + local // cyp]
    J = inc[starts[uy][pidx] + local % cyp]
    differ = I != J
    I = I[differ]
    J = J[differ]
    _, firsts = np.unique(np.minimum(I, J) * nb + np.maximum(I, J), return_index=True)
    firsts.sort()  # the original keeps the first visit of each unordered edge pair
    I = I[firsts]
    J = J[firsts]
    keep = []
    for s in range(0, len(I), _CHUNK):
        checkpoint()
        i = I[s:s + _CHUNK]
        j = J[s:s + _CHUNK]
        a = vertices[B[i, 1]]
        u = vertices[B[i, 2]] - a
        oa = vertices[B[j, 1]] - a
        ob = vertices[B[j, 2]] - a
        ln = np.sqrt(np.vecdot(u, u))
        ok = (F[i] != F[j]) & ~(ln < .005 - _GUARD)
        un = u / np.where(ln > 0, ln, 1.)[:, None]
        c1 = np.cross(oa, un)
        c2 = np.cross(ob, un)
        d = np.maximum(np.sqrt(np.vecdot(c1, c1)), np.sqrt(np.vecdot(c2, c2)))
        ok &= ~(d > .002 + _GUARD)
        t1 = np.vecdot(oa, un)
        t2 = np.vecdot(ob, un)
        low = np.maximum(0., np.minimum(t1, t2))
        high = np.minimum(ln, np.maximum(t1, t2))
        ok &= ~(high - low < .005 - _GUARD)
        keep.append(np.flatnonzero(ok) + s)
    idx = np.concatenate(keep) if keep else np.empty(0, dtype=np.int64)
    stats['seamChecks2'] = int(len(idx))
    for n, (i, j) in enumerate(zip(I[idx].tolist(), J[idx].tolist())):
        if n % 1024 == 0:
            checkpoint()
        face, ai, bi = bounds[i]
        other, aj, bj = bounds[j]
        if face == other or (min(face, other), max(face, other)) in seen:
            continue
        a, b, oa, ob = vertices[ai], vertices[bi], vertices[aj], vertices[bj]
        u = b - a
        length = np.linalg.norm(u)
        if length < .005:
            continue
        u = u / length
        if max(np.linalg.norm(np.cross(oa - a, u)), np.linalg.norm(np.cross(ob - a, u))) > .002:
            continue
        low = max(0., min((oa - a) @ u, (ob - a) @ u))
        high = min(length, max((oa - a) @ u, (ob - a) @ u))
        if high - low < .005:
            continue
        result.append((face, other, a + u * (low + high) / 2))
        seen.add((min(face, other), max(face, other)))


_EDGE_CHUNK = 1 << 15


def _patch_native(g, bounds, B, supplemental, shape, codes, closest_tri, stats):
    """Graph.__init__: a patch face joins the native face lying under the midpoint of its boundary edge.

    Returns False when the original skips this block (no patch, or nothing but patches).
    """
    n = len(g.polys)
    stats['patchNativeEdges'] = 0
    stats['patchNativeChecks'] = 0
    if not (supplemental and len(supplemental) < n):
        return False
    v = g.v
    polys = g.polys
    adj = g.adj
    portals = g.portals
    face_maps = g.face_maps
    is_patch = np.zeros(n, dtype=bool)
    is_patch[np.fromiter(supplemental, dtype=np.int64, count=len(supplemental))] = True
    native = np.flatnonzero(~is_patch)  # == [i for i in range(n) if i not in supplemental]
    native_tree = cKDTree(g.centers[native])
    K = min(32, len(native))
    joined = set()
    rows = np.flatnonzero(is_patch[B[:, 0]]) if len(B) else np.empty(0, dtype=np.int64)
    stats['patchNativeEdges'] = int(len(rows))
    for s in range(0, len(rows), _EDGE_CHUNK):
        checkpoint()
        r = rows[s:s + _EDGE_CHUNK]
        P = (v[B[r, 1]] + v[B[r, 2]]) / 2
        _, near = native_tree.query(P, k=K)
        cand = native[near.reshape(len(r), -1)]  # k=1 returns one column
        skip = _cannot_match(P, cand, g, shape, .005, .10) | (codes[cand] != codes[B[r, 0]][:, None])
        ei, ci = np.nonzero(~skip)  # edge order, then nearest-first: the order of the original loops
        stats['patchNativeChecks'] += int(len(ei))
        for count, (e, other) in enumerate(zip(r[ei].tolist(), cand[ei, ci].tolist())):
            if count % 1024 == 0:
                checkpoint()
            face, a, b = bounds[e]
            p = (v[a] + v[b]) / 2
            if (face, other) in joined or not _same_support_frame(face_maps[face], face_maps[other]):
                continue
            poly = v[polys[other]]
            for k in range(1, len(poly) - 1):
                q = closest_tri(p, poly[0], poly[k], poly[k + 1])
                if math.hypot(q[0] - p[0], q[2] - p[2]) < .005 and abs(q[1] - p[1]) < .10:
                    adj[face].append(other)
                    adj[other].append(face)
                    portals[face, other] = portals[other, face] = (p + q) / 2
                    joined.add((face, other))
                    break
    return True


def _patch_patch(g, bounds, B, supplemental, groups, ranges, shape, codes, frame_ready, closest_tri, stats):
    """Graph.__init__: a patch face joins the face of ANOTHER patch lying under the midpoint of its boundary edge.

    The 16 nearest faces come from the same tree as in the original (same `others` list, same order).
    A patch whose edges all lie clear of every other patch box needs no tree at all.
    """
    stats['patchGroups'] = len(groups)
    stats['patchTrees'] = 0
    stats['patchPatchEdges'] = 0
    stats['patchPatchChecks'] = 0
    if not groups or not len(B):
        return
    v = g.v
    polys = g.polys
    adj = g.adj
    portals = g.portals
    face_maps = g.face_maps
    diag, reach = shape
    F = B[:, 0]
    count = len(ranges)
    glow = np.zeros((count, 3))
    ghigh = np.zeros((count, 3))
    greach = np.zeros(count)
    empty = np.ones(count, dtype=bool)
    for gi, (lo, hi) in enumerate(ranges):
        if hi > lo:
            empty[gi] = False
            glow[gi] = g.face_low[lo:hi].min(axis=0)
            ghigh[gi] = g.face_high[lo:hi].max(axis=0)
            greach[gi] = reach[lo:hi].min()  # the worst conditioned face of the patch
    span = ghigh - glow
    gdiag = np.sqrt(np.vecdot(span, span))
    for gi, (group, (lo, hi)) in enumerate(zip(groups, ranges)):
        checkpoint()
        if hi <= lo or len(supplemental) == hi - lo:  # no edge of its own / `if not others:continue`
            continue
        rows = np.flatnonzero((F >= lo) & (F < hi))
        if not len(rows):
            continue
        if not frame_ready:  # the original has no same_support_frame here (patch-only window)
            raise _Fallback('patch-to-patch join without the native join')
        need = np.zeros(len(rows), dtype=bool)
        for s in range(0, len(rows), _EDGE_CHUNK):
            r = rows[s:s + _EDGE_CHUNK]
            p = ((v[B[r, 1]] + v[B[r, 2]]) / 2)[:, None, :]
            gap = np.maximum(np.maximum(glow[None] - p, p - ghigh[None]), 0.)
            outside = (gap[..., 0] > .005 + _MARGIN) | (gap[..., 2] > .005 + _MARGIN) | (gap[..., 1] > .03 + _MARGIN)
            far = np.sqrt(np.vecdot(gap, gap)) + gdiag[None]  # >= distance to any vertex of that patch
            cannot = outside & (far * far < greach[None])
            cannot[:, empty] = True
            cannot[:, gi] = True
            need[s:s + _EDGE_CHUNK] = ~cannot.all(axis=1)
        rows = rows[need]
        if not len(rows):
            continue
        stats['patchPatchEdges'] += int(len(rows))
        others = list(supplemental - group)  # the original statement: the tree depends on this order
        tree = cKDTree(g.centers[others])
        stats['patchTrees'] += 1
        K = min(16, len(others))
        others = np.asarray(others, dtype=np.int64)
        for s in range(0, len(rows), _EDGE_CHUNK):
            checkpoint()
            r = rows[s:s + _EDGE_CHUNK]
            P = (v[B[r, 1]] + v[B[r, 2]]) / 2
            _, near = tree.query(P, k=K)
            cand = others[near.reshape(len(r), -1)]  # k=1 returns one column
            skip = _cannot_match(P, cand, g, shape, .005, .03) | (codes[cand] != codes[B[r, 0]][:, None])
            ei, ci = np.nonzero(~skip)  # edge order, then nearest-first: the order of the original loops
            stats['patchPatchChecks'] += int(len(ei))
            for n, (e, other) in enumerate(zip(r[ei].tolist(), cand[ei, ci].tolist())):
                if n % 1024 == 0:
                    checkpoint()
                face, a, b = bounds[e]
                p = (v[a] + v[b]) / 2
                if other in adj[face] or not _same_support_frame(face_maps[face], face_maps[other]):
                    continue
                poly = v[polys[other]]
                for k in range(1, len(poly) - 1):  # any(...) with the walrus: q of the first passing triangle
                    q = closest_tri(p, poly[0], poly[k], poly[k + 1])
                    if math.hypot(q[0] - p[0], q[2] - p[2]) < .005 and abs(q[1] - p[1]) < .03:
                        adj[face].append(other)
                        adj[other].append(face)
                        portals[face, other] = portals[other, face] = (p + q) / 2
                        break


def _components(g):
    n = len(g.polys)
    lens = np.fromiter(map(len, g.adj), dtype=np.int64, count=n)
    rows = np.repeat(np.arange(n), lens)
    cols = np.fromiter(itertools.chain.from_iterable(g.adj), dtype=np.int64, count=int(lens.sum()))
    _, g.component_labels = connected_components(csr_matrix((np.ones(len(rows)), (rows, cols)), shape=(n, n)), directed=False)


def _stitch(g, seams):
    count = 0
    adj = g.adj
    portals = g.portals
    for face, other, mid in seams:
        if other in adj[face]:
            continue
        adj[face].append(other)
        adj[other].append(face)
        portals[face, other] = mid
        portals[other, face] = mid
        count += 1
    return count


def build(Graph, files, transforms, normalize, closest_tri):
    """The fields of Graph(files, transforms), filled in the same order with the same values."""
    marks = [('start', time.perf_counter())]
    stats = {}
    g = Graph.__new__(Graph)
    g.polys = []
    g.adj = []
    g.portals = {}
    g.face_maps = []
    g.static_edges = {}
    g.native_meshes = NativeMeshes({})
    bounds, supplemental, groups, ranges = _load(g, files, transforms, normalize)
    marks.append(('load', time.perf_counter()))
    index = _faces(g)
    marks.append(('faces', time.perf_counter()))
    g.boundaries = bounds
    g.drop_links = 0
    _coincident(g, bounds)
    marks.append(('coincident', time.perf_counter()))
    g.overlap_stitched = 0
    g.overlap_stitched = _stitch(g, _overlapping(g.v, bounds, stats))
    marks.append(('overlapping', time.perf_counter()))
    g.tile_stitched = 0
    g.tile_stitched = _stitch(g, tile_seams(g.v, bounds, g.face_maps))
    marks.append(('tile', time.perf_counter()))
    B = np.asarray(bounds, dtype=np.int64).reshape(-1, 3)
    shape = _shape(g, index)
    codes = _frame_codes(g.face_maps)
    marks.append(('shape', time.perf_counter()))
    frame_ready = _patch_native(g, bounds, B, supplemental, shape, codes, closest_tri, stats)
    marks.append(('patchNative', time.perf_counter()))
    _patch_patch(g, bounds, B, supplemental, groups, ranges, shape, codes, frame_ready, closest_tri, stats)
    marks.append(('patchPatch', time.perf_counter()))
    _components(g)
    g.separated_components = set()
    g.exposure = np.zeros(len(g.polys))
    g.smoothing_clearance = []
    marks.append(('components', time.perf_counter()))
    LAST_TIMINGS.clear()
    for (_, before), (name, after) in zip(marks, marks[1:]):
        LAST_TIMINGS[name] = round(after - before, 3)
    LAST_TIMINGS['total'] = round(marks[-1][1] - marks[0][1], 3)
    LAST_TIMINGS['polygons'] = len(g.polys)
    LAST_TIMINGS['stats'] = stats
    return g


def build_graph(Graph, files, transforms, normalize, closest_tri):
    """Graph(files, transforms).  GRAPH_BUILDER=reference, or any doubt in the fast builder, uses the constructor."""
    if os.environ.get('GRAPH_BUILDER') != 'reference':
        try:
            return build(Graph, files, transforms, normalize, closest_tri)
        except (Superseded, DeadlineExceeded, MemoryError):
            raise
        except Exception as error:  # includes _Fallback
            LAST_TIMINGS.clear()
            LAST_TIMINGS['fallback'] = repr(error)
    return Graph(files, transforms)
