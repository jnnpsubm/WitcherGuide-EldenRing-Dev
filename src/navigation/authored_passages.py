"""Resume a source-audited passage at an explicitly reviewed standing waypoint."""
import math
import numpy as np


def continuation(graph, start, target, req, transitions, doors):
    for link in transitions:
        proof = link.get('standingRejoin')
        if not proof or not proof.get('evidence') or link.get('status') != 'released' or link.get('authoredPassageId') != link.get('id'):
            continue
        radius = proof.get('radius', 0)
        points = link.get('points', [])
        kinds = link.get('segmentKinds', [])
        if not 0 < radius <= .25 or len(kinds) != len(points) - 1:
            raise ValueError('Authored standing rejoin contract invalid')
        for index in proof['indices']:
            if not 0 < index < len(points) - 1 or kinds[index] not in ('walk_gap', 'step_jump', 'jump', 'mount_jump', 'drop', 'drop_move'):
                raise ValueError('Standing rejoin must precede a standard reviewed action')
            mid = points[index]
            if math.hypot(start[0] - mid[0], start[2] - mid[2]) > radius or abs(start[1] - mid[1]) > .15:
                continue
            tail = graph.route(np.asarray(points[-1]), target, transitions, req.get('blocked', []), req.get('blockedTransitions', []), req.get('bounds'), req.get('policy'), doors)
            if tail.get('state') != 'ready' or tail.get('partialRoute'):
                continue
            trace = [start.tolist()] + points[index + 1:]
            actions = [dict(link, id=link['id'] + ':' + str(index + i), kind=kinds[index + i], **{'from': a, 'to': b}, resumedStandingWaypoint=index) for i, (a, b) in enumerate(zip(trace, trace[1:]))]
            combined = trace + tail['points'][1:]
            if len(combined) > 2048 or len(actions) + len(tail.get('actions', [])) > 128:
                continue
            tail.update(points=combined, actions=actions + tail.get('actions', []), authoredPassageContinuation=link['id'], operation=link.get('instruction'))
            return tail
    return None
