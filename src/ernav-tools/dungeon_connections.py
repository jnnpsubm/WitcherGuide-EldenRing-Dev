"""Typed inputs for the single-map, on-foot topology audit."""
from collections import Counter, defaultdict
from dataclasses import dataclass
import gzip
import json
from pathlib import Path

import numpy as np


def read_json(path):
    from ernav import slim_formats as _sf
    p = Path(path)
    res = _sf.resolve_navmesh_file(p)
    return _sf.load_navmesh_doc(res if res is not None else p)


def link_rows(data):
    rows = data if isinstance(data, list) else data['links']
    if not isinstance(rows, list):
        raise ValueError('Expected an array of links')
    return rows


@dataclass
class Connection:
    kind: str
    row: dict
    start: list
    end: list
    both: bool


class NativeEventBarrier(dict):
    """Immutable catalog geometry; the production event evaluator resolves the state on each request."""
    def __init__(self,row,navmesh_root):
        super().__init__(row)
        self.navmesh_root=navmesh_root


def load_connections(guides, catalog, *, local_passages=None):
    by_map = defaultdict(list)
    doors = defaultdict(list)
    inventory = Counter()
    for kind in ('traversal', 'capability'):
        for row in link_rows(read_json(guides / (kind + '-links.json'))):
            by_map[row['map']].append(Connection(kind, row, row['from'], row['to'], row['bidirectional']))

    formats = {
        ('lift-links', 'links'): ('lift', 'fromPosition', 'toPosition', True),
        ('ladder-links', 'links'): ('ladder', 'from', 'to', True),
        ('indoor-transports', 'transports'): ('transport', 'entry', 'arrival', False),
        ('waygate-routes', 'gates'): ('waygate', 'entry', 'arrival', False),
        ('cyclic-transports', 'rides'): ('cyclic', 'from', 'to', False),
    }
    live_overrides = {}
    live_seen = set()
    for stem, list_key in [('door-links', 'links'), *formats.keys()]:
        gp = guides / f'{stem}.json'
        if gp.is_file():
            raw_doc = read_json(gp)
            rows_list = raw_doc if isinstance(raw_doc, list) else raw_doc.get(list_key, ())
            live_overrides[(stem, list_key)] = {r['id']: r for r in rows_list if isinstance(r, dict) and r.get('id')}

    def _ingest_mechanism(source, row):
        mid = row.get('map') or row.get('fromMap')
        if source == ('door-links', 'links'):
            doors[mid].append(row)
            # Only a live open state can use this short aperture, never a remote lever-to-door edge.
            # Tilted barriers need native 3D landing anchors before a passage can be inferred.
            rx, _, rz = row.get('rotation') or (0, row['yaw'], 0)
            if not row.get('staticBarrier') and abs(rx) < .1 and abs(rz) < .1:
                yaw = np.radians(row['yaw'])
                normal = np.array([np.sin(yaw), 0., np.cos(yaw)])
                delta = normal * (row.get('halfDepth', .25) + .9)
                pos = np.asarray(row['position'])
                by_map[mid].append(Connection('door', row, (pos-delta).tolist(), (pos+delta).tolist(), True))
            disposition = 'door barrier'
        elif source in formats:
            kind, a, b, both = formats[source]
            if row.get('toMap', mid) != mid:
                disposition = 'cross-map'
            elif not mid or a not in row or b not in row:
                disposition = 'missing same-map endpoints'
            else:
                by_map[mid].append(Connection(kind, row, row[a], row[b], both))
                disposition = 'connection'
        else:
            disposition = 'not a direct connection in this audit'
        inventory[f'{source[0]}/{source[1]} | {disposition}'] += 1

    with gzip.open(catalog / 'mechanisms.jsonl.gz', 'rt', encoding='utf8') as stream:
        for line in stream:
            record = json.loads(line)
            row, meta = record['raw'], record['ernav']
            source = Path(meta['file']).stem, meta['list']
            rid = row.get('id')
            if rid and source in live_overrides and rid in live_overrides[source]:
                row = live_overrides[source][rid]
                live_seen.add((source, rid))
            _ingest_mechanism(source, row)
    for source, rmap in live_overrides.items():
        for rid, row in rmap.items():
            if (source, rid) not in live_seen:
                _ingest_mechanism(source, row)
    if (guides/'lift-traces.json').is_file():
        import sys as _sys
        _nav_dir = str(guides.parent / 'navigation')
        if _nav_dir not in _sys.path:
            _sys.path.insert(0, _nav_dir)
        from lift_traces import load as load_lift_traces
        for row in load_lift_traces(guides.parent / 'navigation'):
            pts = row.get('points') or []
            if row.get('map') and len(pts) >= 2:
                by_map[row['map']].append(Connection('trace_lift', row, pts[0], pts[-1], bool(row.get('bidirectional', True))))
                inventory['lift-traces/traces | connection'] += 1
    if (guides/'auto-bridges.json').is_file():
        for row in read_json(guides/'auto-bridges.json').get('bridges', ()):
            if (row.get('map') and row.get('autoBridge') and row.get('kind') == 'walk_gap'
                    and row.get('status') == 'released'
                    and (row.get('collisionAudit') or {}).get('state') in ('clear', 'low_obstacle')):
                by_map[row['map']].append(Connection('traversal', row, row['from'], row['to'], True))
                inventory['auto-bridges/bridges | connection'] += 1
    if (guides/'authored-terminal-routes.json').is_file():
        for row in read_json(guides/'authored-terminal-routes.json').get('routes', ()):
            if row.get('map') and row.get('goalId') and row.get('status') in ('released', 'source_reviewed'):
                pts = row.get('points') or [row['anchor'], row['landing']]
                trow = dict(row, status='released', goalIds=[row['goalId']], points=pts,
                            segmentKinds=row.get('segmentKinds') or [row.get('kind', 'walk_gap')] * (len(pts) - 1))
                by_map[row['map']].append(Connection('traversal', trow, pts[0], pts[-1], False))
                inventory['authored-terminal-routes/routes | connection'] += 1
    if (guides/'native-event-barriers.json').is_file():
        from native_event_barriers import barriers as event_barriers
        root=guides.parent/'navmesh'
        for row in event_barriers(root,{}):
            doors[row['map']].append(NativeEventBarrier(row,root))
            inventory['native-event-barriers/barriers | event-controlled barrier']+=1
    if local_passages is not None:
        from ernav.local_passages import load
        for row in load(local_passages):
            points = row['points']
            by_map[row['map']].append(Connection('local_geometry', row, points[0], points[-1], False))
    for grp in (('m12_02_00_00', 'm12_07_00_00'), ('m21_00_00_00', 'm21_01_00_00', 'm21_02_00_00')):
        pooled = []
        seen_ids = set()
        for gm in grp:
            for c in by_map.get(gm, ()):
                if c.kind == 'door':
                    continue
                cid = (c.kind, c.row.get('id'), tuple(round(float(v), 3) for v in c.start), tuple(round(float(v), 3) for v in c.end))
                if cid not in seen_ids:
                    seen_ids.add(cid)
                    pooled.append(c)
        for gm in grp:
            own_doors = [c for c in by_map.get(gm, ()) if c.kind == 'door']
            by_map[gm] = own_doors + list(pooled)
    return by_map, doors, dict(sorted(inventory.items()))


def restriction(edge, req, *, map_layer=None):
    """Walk profile. Bulk starts with no positive progression flags or known ladder states."""
    row = edge.row
    if 'requiredMapStudioLayer' in row:
        layer=row['requiredMapStudioLayer']
        if type(layer) is not int or not 0<=layer<32:raise ValueError('Invalid required map layer')
        if layer!=map_layer:return 'different or unknown ceremony layer'
    excluded = row.get('requiresInactivePlacement')
    if excluded is not None:
        if type(map_layer) is not int or not 0 <= map_layer < 32:
            return 'ceremony layer unknown'
        if excluded['map'] != row['map'] or not 0 < excluded['layerMask'] <= 0xffffffff:
            raise ValueError('Invalid map placement constraint on ' + row['id'])
        if excluded['layerMask'] & (1 << map_layer):
            return 'encounter wall active'
    flags = set(req.get('openEntranceFlags', ()))
    if edge.kind=='observed_descent':
        if map_layer!=0:return 'ordinary world required'
    states = {item['id']: item['state'] for item in req.get('lifts', ())}
    if edge.kind == 'trace_lift':
        if not row.get('source'):
            return 'unreviewed traced lift'
        phase = row.get('phase')
        if phase and phase not in flags:
            return 'wrong lift phase'
        aliases = (row.get('liftId'), 'lift:'+str(row.get('platformEntity')))
        if any(ident and states.get(ident)=='locked' for ident in aliases):
            return 'traced lift locked'
    if edge.kind == 'door' and not any(d['id'] == row['id'] and d.get('state') == 'open' for d in req.get('doors', ())):
        return 'closed or unknown door'
    if edge.kind in ('traversal', 'capability') and row.get('status') != 'released':
        return 'unreleased'
    if row.get('collisionCheck') == 'blocked' or (row.get('collisionAudit') or {}).get('state') == 'blocked':
        return 'blocked collision'
    if row.get('requiresMounted') or row.get('requiresTorrent') or row.get('kind') in ('mount_jump', 'spring'):
        if req.get('torrentUnavailable') or row.get('torrentForbidden'):
            return 'mounted'
    if any(row.get(k) for k in ('transportOnly', 'requiredMovingPassage', 'requiresGesture', 'postCollapseOnly')):
        return 'special state'
    required = [row.get(k) for k in ('unlockFlag', 'requiredOpenFlag', 'requiresFlag')]
    required.extend(row.get('requiredOpenFlags', ()))
    prerequisites={str(f) for f in required if f and str(f)!='0'}
    if not prerequisites.issubset(flags):
        return 'locked or unknown'
    if any((f[1:] if f.startswith('!') else '!'+f) in flags for f in prerequisites):
        return 'conflicting mechanism state'
    if edge.kind == 'ladder' and row['id'] not in {r['id'] for r in req.get('ladders', ())}:
        if any(str(row.get(k) or '0') != '0' for k in ('disableTopFlag', 'disableBottomFlag')):
            return 'ladder state unknown'
    if edge.kind == 'lift':
        if row['id'] == 'lift:34101510':
            return 'explicit shaft route required'
        state = states.get(row['id'], 'unknown')
        if state == 'locked' or (state not in ('a', 'b', 'moving') and not (row.get('callFrom') and row.get('callTo'))):
            return 'lift state unknown or locked'
    if row.get('exitOnly') or row.get('completionGoalIds'):
        return 'completion state required'
    return None


def closed_doors(rows, req):
    live = {r['id']: r.get('state') for r in req.get('doors', ())}
    roots={r.navmesh_root for r in rows if isinstance(r,NativeEventBarrier)}
    if roots:
        from native_event_barriers import barriers as event_barriers
        for root in roots:
            live.update({r['id']:r['state'] for r in event_barriers(root,req)})
    return [r for r in rows if r.get('staticBarrier') or live.get(r['id']) != 'open']


def crossing_indices(centres, src, dst, doors, crosses):
    """Broad phase on segment AABBs, then production's exact rotated door-box predicate."""
    denied = np.zeros(len(src), dtype=bool)
    for door in doors:
        radius = door['halfWidth'] + door['height'] + door.get('halfDepth', .25) + .5
        indices = np.arange(len(src))
        for axis, value in enumerate(door['position']):
            a = centres[src[indices], axis]
            b = centres[dst[indices], axis]
            keep = (np.minimum(a, b) <= value + radius) & (np.maximum(a, b) >= value - radius)
            indices = indices[keep]
        for i in indices:
            if crosses(centres[src[i]], centres[dst[i]], door):
                denied[i] = True
    return denied
