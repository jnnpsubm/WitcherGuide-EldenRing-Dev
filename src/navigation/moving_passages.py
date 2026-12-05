"""Source-bound passages whose clearance is observed from a rigid asset pose.

An activation flag is useful for the instruction, but is never clearance.
Unknown/unloaded poses keep the descent closed. A falling player can rejoin
only the already registered descent, inside its audited column.
"""
import json, math
import numpy as np
from tactical_routes import route_tactically


def load(root, req, world):
    path = root.parent / 'guides/moving-passages.json'
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    expected = json.loads((root / 'source-manifest.json').read_text(encoding='utf-8-sig'))['exeHash']
    if data.get('schemaVersion') != 1 or len(data['passages']) > 64 or data.get('exeHash', '').lower() != expected.lower():
        raise ValueError('Moving passage catalog version/capacity invalid')
    out = {}
    for row in data['passages']:
        if row.get('status') != 'released' or row['map'] != world or req.get('goalId') not in row['goalIds']:
            continue
        if not row.get('source') or not row.get('assetPart') or not row.get('assetEntity'):
            raise ValueError('Moving passage source/identity missing')
        if row['id'] in out:
            raise ValueError('Duplicate moving passage identity')
        out[row['id']] = row
    return out


def state(req, row):
    matches = [p for p in req.get('movingPassages', []) if p.get('id') == row['id']]
    if len(matches) != 1 or matches[0].get('map') != row['map']:
        return 'unknown'
    value = matches[0].get('state')
    if value in ('clear', 'moving') and row['activationFlag'] not in req.get('openEntranceFlags', []):
        return 'unknown'
    return value if value in ('clear', 'blocked', 'moving') else 'unknown'


def permit(link, rows, req):
    id = link.get('requiredMovingPassage')
    if id is None:
        return True
    row = rows.get(id)
    if row is None:
        return False
    if link['id'] not in row['linkIds'] or link['map'] != row['map']:
        raise ValueError('Moving passage and traversal registry disagree')
    return state(req, row) == link.get('requiredMovingState', 'clear')


def continuation(graph, start, target, req, transitions, doors, rows, links):
    for row in rows.values():
        drop = next((l for l in links if l['id'] == row['descentLinkId']), None)
        if drop is None:
            continue
        a, b = np.asarray(drop['from']), np.asarray(drop['to'])
        trigger = next((l for l in links if l['id'] == row['triggerLinkId']), None)
        if trigger is not None and state(req, row) in ('moving', 'clear') and start[1] > a[1] + .6 and math.hypot(start[0] - trigger['to'][0], start[2] - trigger['to'][2]) < 1.2:
            return dict(state='moving_platform_requires_retreat', points=[], operation=row['instructions']['retreat'], movingPassage=row['id'])
        if not b[1] + .25 < start[1] < a[1] - .45:
            continue
        if state(req, row) != 'clear' and start[1] > row['belowClearanceY']:
            continue
        # Exact registered fall column, not a general enlarged mesh snap.
        t = float((a[1] - start[1]) / (a[1] - b[1]))
        horizontal = math.hypot(b[0] - a[0], b[2] - a[2])
        if drop['kind'] == 'drop_move' and 1.2 < horizontal <= 3.5:
            lip = min(.6 / horizontal, .5)
            t = lip + (1 - lip) * math.sqrt(t)
        elif drop['kind'] == 'drop':
            t = 1.0
        expected = a + (b - a) * t
        if math.hypot(start[0] - expected[0], start[2] - expected[2]) > row['fallRejoinRadius']:
            continue
        tail = graph.route(b, target, transitions, req.get('blocked', []), req.get('blockedTransitions', []), req.get('bounds'), req.get('policy'), doors)
        if tail.get('state') != 'ready' or tail.get('partialRoute'):
            continue
        action = dict(drop, **{'from': start.tolist()}, resumedRegisteredDescent=True)
        points = [start.tolist(), b.tolist()] + tail['points'][1:]
        if len(points) > 2048 or len(tail.get('actions', [])) >= 128:
            continue
        tail.update(points=points, actions=[action] + tail.get('actions', []), movingPassageContinuation=row['id'], operation=row['instructions']['descent'])
        return tail
    return None


def before_closed_passage(graph, start, target, req, transitions, doors, rules, result, rows, links):
    if result.get('state') == 'ready' or not rows:
        return result
    by_id = {l['id']: l for l in links}
    previews = [by_id[r['descentLinkId']] for r in rows.values() if r['descentLinkId'] in by_id and state(req, r) != 'clear']
    if not previews:
        return result
    # This complete route is only a connectivity query. Never publish its points
    # while the physical moving surface blocks the descent.
    preview = route_tactically(graph, start, target, req, list(transitions) + previews, doors, rules)
    if preview.get('state') != 'ready' or preview.get('partialRoute'):
        return result
    action = next((a for a in preview.get('actions', []) if a.get('requiredMovingPassage') in rows and state(req, rows[a['requiredMovingPassage']]) != 'clear'), None)
    if action is None:
        return result
    row = rows[action['requiredMovingPassage']]
    entry = np.asarray(row['entry'], float)
    current = state(req, row)
    activation = row['activationFlag'] in req.get('openEntranceFlags', [])
    inactive = '!' + row['activationFlag'] in req.get('openEntranceFlags', [])
    touch = by_id.get(row['triggerLinkId'])
    if touch is None or touch.get('kind') != 'walk_gap':
        raise ValueError('Moving floor trigger lacks standard walking link')
    near_touch = math.hypot(start[0] - touch['to'][0], start[2] - touch['to'][2]) < 1.2
    if near_touch and start[1] > entry[1] + .6 and current != 'blocked':
        return dict(state='moving_platform_requires_retreat', points=[], operation=row['instructions']['retreat'], movingPassage=row['id'])
    head = route_tactically(graph, start, entry, req, transitions, doors, rules)
    if head.get('state') != 'ready' or head.get('partialRoute'):
        return head
    phase = 'unknown' if current == 'unknown' else 'retreat' if activation or current == 'moving' else 'trigger' if current == 'blocked' and inactive else 'unknown'
    endpoint = entry.tolist()
    if phase == 'trigger':
        if math.dist(touch['from'], entry) > .03:
            raise ValueError('Moving floor trigger is not joined to safe entry')
        endpoint = touch['to']
        head['points'] += [endpoint]
        head['actions'] += [touch]
    head.update(waitingForMovingPassage=row['id'], movingPassagePhase=phase, stageTarget=endpoint, operation=row['instructions'][phase])
    return head
