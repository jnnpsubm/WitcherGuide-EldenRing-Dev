"""NAV-KILL-1 generic kill-zone gate for rule-generated jump/drop/gap links (read-only on map data).

A link is REJECTED when either holds (no goal ids, no coordinates, no per-link lists):
  1. trajectory_crosses_kill: the movement trajectory (project model: drop = step off then fall, jump = parabola apex +0.6 m,
     explicit `points` when present), swept as a body column (radius 0.4 foot / 0.6 Torrent, heights 0.1/0.9/1.7 m),
     crosses a Kill (HitFilter 15) or FallDeathCam (HitFilter 13) collision sheet;
  2. endpoint_below_sea_kill: an endpoint lies more than 0.3 m below the LOWEST Kill sheet of its vertical column (it is under
     the death plane, not standing above one) and that sheet is the overworld sea-level kill plane: an m60/m61 Kill triangle that
     is horizontal (|normal.y| >= 0.999) at SEA_KILL_Y (-5.0 m) +- 0.5. That plane is a world-wide fact of the map data (every
     coastal overworld tile carries it at -5.0; NAV-KILL-1a found it under all 83 sea-floor links); it is not a per-link or
     per-goal coordinate. Navmesh under it is NPC/sea-floor navmesh the player cannot reach alive.
     Other Kill sheets above an endpoint are only REPORTED (`belowOtherKill`), never rejected: NAV-KILL-1a showed they cover
     basements, tunnels, mines and canyon floors that are normal ground (sheets 30-200 m overhead), and a vertical shelter
     test over the collision cache could not separate them reliably (caves/tunnel roofs are missing from the cache).
Data: work/navigation-collision-cache/<map>/record.json + collision-filters.json (same as claude/tools/nav_kill_1a.py).
Maps without a collision cache are not judged (gate returns no reasons; callers keep their own missing-collision policy).
"""
import json, math, pathlib, numpy as np

ROOT = pathlib.Path(__file__).resolve()
while ROOT.parent != ROOT and not (ROOT / 'work/navigation-collision-cache').exists(): ROOT = ROOT.parent
CACHE = ROOT / 'work/navigation-collision-cache'
SPECIAL = {13: 'FallDeathCam', 15: 'Kill'}
BELOW_MARGIN = 0.3
SEA_KILL_Y = -5.0

def trajectory(l):
    a, b = l['from'], l['to']
    if l.get('points'): return [list(map(float, p)) for p in l['points']]
    k = l.get('kind')
    if k in ('drop', 'drop_move'): return [a, [b[0], a[1], b[2]], b]
    if k in ('jump', 'mount_jump', 'spring'):
        hi = max(a[1], b[1]) + (3.0 if k == 'spring' else 0.6); pts = []
        for i in range(9):
            t = i / 8; base = a[1] + (b[1] - a[1]) * t; y = base + 4 * t * (1 - t) * (hi - (a[1] + b[1]) / 2)
            pts.append([a[0] + (b[0] - a[0]) * t, y, a[2] + (b[2] - a[2]) * t])
        return pts
    return [a, b]

def world(l):
    pts = np.asarray(trajectory(l), float); mid = l['map']
    if mid.startswith(('m60', 'm61')) and not mid.endswith('_00_00_00') and abs(pts[:, [0, 2]]).max() < 200:
        pts = pts + [int(mid[4:6]) * 256, 0, int(mid[7:9]) * 256]
    return pts

def neighbours(mid, pts):
    if not mid.startswith(('m60', 'm61')): return [mid]
    a = mid[:3]; tiles = set()
    for px, _, pz in pts:
        x, z = int((px + 128) // 256), int((pz + 128) // 256)
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1): tiles.add(f'{a}_{x+dx:02d}_{z+dz:02d}_00')
    return sorted(tiles)

def _rot(r):  # same convention as work/audit-oct14-foggate-link-collision-hkx.py rot()
    x, y, z = [math.radians(v) for v in r]; cx, sx, cy, sy, cz, sz = math.cos(x), math.sin(x), math.cos(y), math.sin(y), math.cos(z), math.sin(z)
    RX = np.array([[1, 0, 0], [0, cx, sx], [0, -sx, cx]]); RZ = np.array([[cz, sz, 0], [-sz, cz, 0], [0, 0, 1]]); RY = np.array([[cy, 0, -sy], [0, 1, 0], [sy, 0, cy]])
    return RX @ RZ @ RY
_vec = lambda v: [v['X'], v['Y'], v['Z']] if isinstance(v, dict) else list(v)

_maps = {}
def collision(mid):
    """{'special': [(name, kind, T)]} Kill/FallDeathCam sheets in world coordinates; None when no cache."""
    if mid in _maps: return _maps[mid]
    rec = CACHE / mid / 'record.json'; fp = CACHE / mid / 'collision-filters.json'
    if not (rec.exists() and fp.exists()): _maps[mid] = None; return None
    flt = {r['Name']: r['hitFilter'] for r in json.load(open(fp, encoding='utf-8-sig'))}
    off = np.array([int(mid[4:6]) * 256, 0, int(mid[7:9]) * 256], float) if mid.startswith(('m60', 'm61')) else np.zeros(3)
    out = dict(special=[])
    for m in json.load(open(rec, encoding='utf-8-sig')).get('meshes', []):
        p = m['part']; hf = flt.get(p['Name']) if p['kind'] == 'Collision' else None
        if p['kind'] != 'Collision' or hf not in SPECIAL: continue
        f = ROOT / m['path']
        if not f.exists(): continue
        v = np.fromfile(f, dtype=np.float32).reshape(-1, 3, 3).astype(float)
        if not len(v): continue
        M = np.diag(_vec(p.get('Scale', [1, 1, 1]))) @ _rot(_vec(p.get('Rotation', [0, 0, 0])))
        T = v @ M + np.asarray(_vec(p['Position']), float) + off
        out['special'].append((p['Name'], SPECIAL[hf], T))
    _maps[mid] = out; return out

def _ray(p, d, T):
    """Moller-Trumbore segment p -> p+d vs triangles T; returns parameter t of hits in [0,1]."""
    a, b, c = T[:, 0], T[:, 1], T[:, 2]; e1, e2 = b - a, c - a; h = np.cross(d, e2); det = (e1 * h).sum(1)
    ok = np.abs(det) > 1e-9; f = np.where(ok, 1 / np.where(ok, det, 1), 0); s = p - a
    u = f * (s * h).sum(1); q = np.cross(s, e1); v = f * (d * q).sum(1); t = f * (e2 * q).sum(1)
    m = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t >= 0) & (t <= 1)
    return t[m]

def _is_sea_plane_tri(mid, T):
    if not mid.startswith(('m60', 'm61')): return np.zeros(len(T), dtype=bool)
    nrm = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    ny = np.abs(nrm[:, 1]) / np.maximum(np.linalg.norm(nrm, axis=1), 1e-12)
    return (ny >= 0.999) & (np.abs(T[:, :, 1].mean(1) - SEA_KILL_Y) <= 0.5)

def _crosses(pts, r, maps):
    offs = [np.array([dx, dy, dz]) for dy in (0.1, 0.9, 1.7) for dx, dz in ((0, 0), (r, 0), (-r, 0), (0, r), (0, -r))]
    hits = []
    for mid, col in maps:
        for name, kind, T in col['special']:
            lo, hi = T.min((0, 1)), T.max((0, 1))
            if (pts.max(0) + r + 1.7 < lo - 1).any() or (pts.min(0) - r > hi + 1).any(): continue
            sea_mask = _is_sea_plane_tri(mid, T) if kind == 'Kill' else None
            for i in range(len(pts) - 1):
                if any(len(_ray(pts[i] + o, pts[i + 1] - pts[i], T)) for o in offs):
                    sea_hit = bool(sea_mask is not None and sea_mask.any() and any(len(_ray(pts[i] + o, pts[i + 1] - pts[i], T[sea_mask])) for o in offs))
                    hits.append(dict(sheetMap=mid, part=name, sheet=kind, segment=i, seaPlane=sea_hit)); break
    return hits

def _below_kill(pts, maps):
    """(sea, other): endpoints under the lowest Kill crossing of their column; sea = that crossing is the sea-level plane."""
    sea, other = [], []
    for tag, p in (('from', pts[0]), ('to', pts[-1])):
        cross = []
        for mid, col in maps:
            for name, kind, T in col['special']:
                if kind != 'Kill': continue
                up = p + [0, 500, 0]; d = np.array([0, -1000.0, 0])
                a, b, c = T[:, 0], T[:, 1], T[:, 2]; e1, e2 = b - a, c - a; h = np.cross(d, e2); det = (e1 * h).sum(1)
                ok = np.abs(det) > 1e-9; f = np.where(ok, 1 / np.where(ok, det, 1), 0); s_ = up - a
                u = f * (s_ * h).sum(1); q = np.cross(s_, e1); v = f * (d * q).sum(1); t = f * (e2 * q).sum(1)
                m = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t >= 0) & (t <= 1)
                n = np.cross(e1[m], e2[m]); ny = np.abs(n[:, 1]) / np.maximum(np.linalg.norm(n, axis=1), 1e-12)
                for y, nyy in zip(up[1] + t[m] * d[1], ny): cross.append((float(y), float(nyy), mid, name))
        if not cross: continue
        y, ny, mid, name = min(cross)
        if y <= p[1] + BELOW_MARGIN: continue          # a kill sheet at/below the endpoint: it stands above the death plane
        row = dict(end=tag, endY=round(float(p[1]), 2), sheetY=round(y, 2), sheetMap=mid, part=name)
        if mid.startswith(('m60', 'm61')) and ny >= 0.999 and abs(y - SEA_KILL_Y) <= 0.5: sea.append(row)
        else: other.append(row)
    return sea, other

def check(link):
    """Returns dict(judged, reasons, crosses, belowSeaKill, belowOtherKill). reasons empty -> passes the gate."""
    pts = world(link)
    maps = [(m, c) for m in neighbours(link['map'], pts) for c in [collision(m)] if c]
    if not maps: return dict(judged=False, reasons=[], crosses=[], belowSeaKill=[], belowOtherKill=[])
    r = 0.6 if link.get('kind') == 'mount_jump' or link.get('requiresTorrent') else 0.4
    cr = _crosses(pts, r, maps); sea, other = _below_kill(pts, maps)
    # User-walked fieldVerified field_walk links survive non-sea-level collision sheets (e.g. m60_51_43_00 h514350/h514351 across Bestial Sanctum roots).
    # Sea-level kill planes and all rule-generated / unverified links remain strictly rejected.
    field_walk_exempt = bool(cr) and bool(link.get('fieldVerified')) and link.get('evidenceTier') == 'field_walk' and all(not c.get('seaPlane') for c in cr)
    reasons = (['trajectory_crosses_kill'] if (cr and not field_walk_exempt) else []) + (['endpoint_below_sea_kill'] if sea else [])
    return dict(judged=True, reasons=reasons, crosses=cr, belowSeaKill=sea, belowOtherKill=other, fieldWalkExempt=field_walk_exempt)

def reject_reason(link):
    """Generator hook: None when the link may be emitted, else a short reason string."""
    res = check(link)
    return ('kill_zone:' + '+'.join(res['reasons'])) if res['reasons'] else None
