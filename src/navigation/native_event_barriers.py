"""Native event-controlled seals, separate from manually operated doors.

The actual disable flag is read through the HUD passage flag watch list. Missing,
conflicting or unreadable state remains blocked; prerequisite flags are never
used to infer completion. Geometry is authoritative over client door rows.
"""
import json
import math
import pathlib
import re

_cache = {}


def _read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def _catalog(root):
    root = pathlib.Path(root)
    guides = root.parent / 'guides'
    source = guides / 'native-event-barriers.json'
    if not source.exists():
        return []
    files = [source, root / 'source-manifest.json',
             root.parent / 'detection-catalog.json', guides / 'traversal-links.json']
    handoffs = guides / 'travel-handoffs.json'
    if handoffs.exists():
        files.append(handoffs)
    stamp = tuple((p.stat().st_mtime_ns, p.stat().st_size) for p in files)
    key = str(root.resolve())
    if key in _cache and _cache[key][0] == stamp:
        return _cache[key][1]
    doc, manifest, detection, traversal = [_read(p) for p in files[:4]]
    if doc.get('schema') != 1 or doc.get('exeHash', '').lower() != manifest['exeHash'].lower():
        raise ValueError('Native event barrier schema/build mismatch')
    flags = {str(r['id']) for r in detection['flags']}
    # Existing HUD LoadPassageFlags watches this field and includes its state in
    # the request signature. Requiring the binding prevents silently unwatched seals.
    watched = {str(r.get('requiredOpenFlag', '')) for r in traversal['links']}
    if handoffs.exists():
        for handoff in _read(handoffs)['handoffs']:
            watched.update(handoff.get('watchFlags') or [])
    rows = doc['barriers']
    ids = set()
    for row in rows:
        ident = row['id']
        if ident in ids or not ident.startswith('event-seal:'):
            raise ValueError('Duplicate/invalid native event barrier id')
        ids.add(ident)
        flag = row['openFlag']
        if not isinstance(flag, str) or not flag.isdecimal() or flag not in flags or flag not in watched:
            raise ValueError('Native event barrier flag lacks detection/watch binding')
        if row.get('kind') not in ('automatic_asset_disable', 'automatic_objact_open', 'event_raised_portcullis') or not row.get('source') or not re.fullmatch('[0-9a-f]{64}', row.get('sourceSha256', '')):
            raise ValueError('Native event barrier lacks reviewed event evidence')
        if row['kind'] == 'event_raised_portcullis':
            openings = row.get('openAnyFlags')
            if not isinstance(openings, list) or len(openings) < 2 or flag not in openings or any(f not in flags or f not in watched for f in openings):
                raise ValueError('Portcullis lacks registered alternative opening flags')
            if not isinstance(row.get('poseId'), str) or not row['poseId']:
                raise ValueError('Portcullis lacks a bound raised pose')
        if row['kind'] == 'automatic_objact_open':
            for fkey in ('invasionPendingFlag', 'invasionDefeatedFlag'):
                fid = row.get(fkey)
                if not isinstance(fid, str) or not fid.isdecimal() or fid not in flags or fid not in watched:
                    raise ValueError('Automatic door phase lacks detection/watch binding')
        if not all(isinstance(row.get(k), int) and row[k] > 0 for k in ('eventId', 'assetEntity')):
            raise ValueError('Native event barrier lacks event/asset identity')
        if not re.fullmatch(r'm\d{2}_\d{2}_\d{2}_\d{2}', row['map']) or len(row['position']) != 3:
            raise ValueError('Native event barrier map/position invalid')
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                   for v in [*row['position'], row['yaw'], row['halfWidth'], row['halfDepth'], row['height']]):
            raise ValueError('Native event barrier geometry invalid')
        if any(row[k] <= 0 for k in ('halfWidth', 'halfDepth', 'height')):
            raise ValueError('Native event barrier dimensions invalid')
    _cache[key] = (stamp, rows)
    return rows


def barriers(root, req):
    raw = req.get('openEntranceFlags', [])
    flags = {v for v in raw if isinstance(v, str)} if isinstance(raw, list) else set()
    result = []
    for row in _catalog(root):
        flag = row['openFlag']
        yes, no = flag in flags, '!' + flag in flags
        state = 'unknown' if yes == no else 'open' if yes else 'closed'
        if row['kind'] == 'event_raised_portcullis':
            openings = row['openAnyFlags']
            conflict = any(f in flags and '!' + f in flags for f in openings)
            if conflict:
                state = 'unknown'
            elif any(f in flags for f in openings):
                poses = [p for p in (req.get('movingPassages') or []) if isinstance(p, dict) and p.get('id') == row['poseId']]
                pose = poses[0].get('state') if len(poses) == 1 and poses[0].get('map') == row['map'] else None
                state = 'open' if pose == 'clear' else 'closed' if pose in ('blocked','moving') else 'unknown'
            else:
                state = 'closed' if all('!' + f in flags for f in openings) else 'unknown'
            # Never treat this as a locally openable leaf in the connectivity preview.
            # project_doors drops open rows entirely, so the barrier is reversible on state change.
            result.append(dict(row, state=state, staticBarrier=state!='open'))
            continue
        if state == 'open' and row['kind'] == 'automatic_objact_open':
            # An invasion can force the closed animation without clearing the
            # permanent door flag. A pending invasion alone cannot prove the
            # current ceremony. Keep the passage blocked while that is unresolved.
            pending = row['invasionPendingFlag']
            defeated = row['invasionDefeatedFlag']
            conflicting = any(fid in flags and '!' + fid in flags for fid in (pending, defeated))
            if conflicting or (defeated not in flags and '!' + pending not in flags):
                state = 'unknown'
        # Return open entries too, overriding a stale/spoofed client barrier.
        result.append(dict(row, state=state))
    return result
