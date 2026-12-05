"""Join a direction actually travelled by a player. Never constructs a reverse or marks a pickup."""
import math
import time

def _blocked(points, obstacles):
    for obstacle in obstacles:
        if not isinstance(obstacle, (list, tuple)) or len(obstacle) != 3:
            continue
        for p, q in zip(points, points[1:]):
            v = [b-a for a,b in zip(p,q)]
            w = [b-a for a,b in zip(p,obstacle)]
            t = max(0., min(1., sum(a*b for a,b in zip(v,w))/max(1e-9, sum(a*a for a in v))))
            if sum((a-t*b)**2 for a,b in zip(w,v)) < 1.0:
                return True
    return False


def _closed_door(req, door_id, world):
    matches=[d for d in req.get('doors',()) if d.get('id')==door_id and d.get('map')==world]
    return len(matches)!=1 or matches[0].get('state')!='open'


def _transition_blocked(blocks, actions, route_id):
    for block in blocks:
        if isinstance(block,str):
            if block==route_id or any(block in (a['id'],a['source']) for a in actions):
                return True
        elif isinstance(block,dict):
            start,end=block.get('from'),block.get('to')
            if isinstance(start,(list,tuple)) and len(start)==3 and isinstance(end,(list,tuple)) and len(end)==3:
                if any(block.get('kind')==a['kind'] and math.dist(start,a['from'])<.2 and math.dist(end,a['to'])<.2 for a in actions):
                    return True
    return False


def pending_pose(root, req, result):
    """A pure/baked or legacy fallback must obey the same rotating-structure state."""
    if not result or result.get('state') != 'ready' or result.get('recordedApproach'):
        return None
    import route_server as rs
    file = root.parent/'guides/recorded-approaches.json'
    if not file.is_file():
        return None
    rows=[r for r in rs._json_cached(file).get('routes',()) if r['goalId']==req.get('goalId') and r['targetKind']==req.get('targetKind')]
    gated=[r for r in rows if r.get('poseGate') and r['map']==result.get('map')]
    if not gated:
        return None
    world,start=rs.normalize(req['map'],req['start'])
    tw,target=rs.normalize(req.get('targetMap') or req['map'],req['target'])
    if tw!=world or world!=gated[0]['map'] or math.dist(target,gated[0]['target'])>1.25:
        return None
    flags=set(req.get('openEntranceFlags') or ())
    if all(fl in flags and '!'+fl not in flags for fl in gated[0]['requiredOpenFlags']):
        return None
    near=lambda r: min(math.dist(start,r['points'][i]) for i in r['standingIndices'])
    # A listener can legitimately be in the fixed study without a fresh pose sample.
    if any(not r.get('poseGate') and near(r)<=r['joinRadius'] for r in rows):
        return None
    protected={lid for r in gated for lid in r.get('gatedLinkIds',())}
    uses_structure=any(a.get('source') in protected for a in result.get('actions',()))
    if not uses_structure and not any(near(r)<=r['joinRadius'] for r in gated):
        return None
    return dict(state='travel_handoff',points=[],map=world,target=target.tolist(),
                reason='mechanism_completion_unconfirmed',
                operation='六楼标本尚未确认停稳；确认已拉动六楼拉杆，等中央标本转动结束后再从高层进入书房。')


def route(req, root, core):
    import route_server as rs
    import ernav_router as er
    if req.get('_recordedJoin') or req.get('_crossWorldLeg') or req.get('targetKind') not in ('item','entrance_operation','door_operation','npc','grace'):
        return None
    file = root.parent/'guides/recorded-approaches.json'
    if not file.is_file():
        return None
    rows = rs._json_cached(file).get('routes', ())
    goal = req.get('goalId')
    candidates = [r for r in rows if r['goalId']==goal and r['targetKind']==req.get('targetKind')]
    if not candidates:
        return None
    tick = time.monotonic()
    world, start_np = rs.normalize(req['map'],req['start'])
    end_world, end_np = rs.normalize(req.get('targetMap') or req['map'],req['target'])
    if world != end_world:
        return None
    start, target = start_np.tolist(), end_np.tolist()
    if req.get('targetKind') == 'grace':
        candidates = [r for r in candidates if r.get('graceFlag') and goal=='native.grace.'+r['graceFlag']
                      and not req.get('liveTarget') and math.dist(target,r['target'])<=0.1
                      and r['graceFlag'] not in (req.get('openEntranceFlags') or ())]
        if not candidates:return None
    if req.get('targetKind') == 'npc':
        # An NPC trace is valid only for its source-bound stationary actor in the original quest phase.
        # A live tracking request, including a relocated actor, stays in the normal dynamic pipeline.
        if req.get('liveTarget') is not False:
            return None
        candidates = [r for r in candidates if r.get('npcContract') and world==r['npcContract']['map']
                      and req.get('targetMap')==r['npcContract']['map'] and math.dist(target,r['target'])<=.15]
        if not candidates:
            return None
        if len(candidates)!=1:
            raise ValueError('Ambiguous recorded NPC approach')
        npc=candidates[0]['npcContract']
        def pause(reason,message):
            return dict(state='travel_handoff',points=[],map=world,target=target,reason=reason,operation=message)
        markers=rs._json_cached(root.parent/'guides/world-marker-targets.json').get('targets',())
        matches=[m for m in markers if m.get('stepId')==goal and m.get('kind')=='npc']
        if (len(matches)!=1 or matches[0].get('sourceId')!=npc['sourceId'] or matches[0].get('map')!=world
                or matches[0].get('flag')!=npc['completeFlag'] or math.dist(matches[0]['position'],target)>.15
                or ('actorEntity' in req and req['actorEntity']!=npc['actorEntity'])):
            return pause('npc_identity_changed','角色位置记录已变化，等待当前目标重新定位。')
        library=rs._json_cached(root.parent/'guides/library.json')
        module=next((m for m in library.get('modules',()) if m['id']==npc['moduleId']),None)
        step=next((s for s in module['steps'] if s['id']==goal),None) if module else None
        if (not step or step.get('actorEntity')!=npc['actorEntity'] or (step.get('plan') or {}).get('target')!=npc['completeFlag']
                or not set(step.get('unavailableIf') or ()).issubset(npc['negative'])):
            return pause('npc_identity_changed','角色任务绑定已变化，等待当前目标重新定位。')
        flags=set(req.get('openEntranceFlags') or ())
        if npc['completeFlag'] in flags:
            return pause('npc_goal_already_complete','这段对话已经完成，等待向导派发下一步。')
        if any(flag in flags for flag in npc['negative']) or any('!'+flag in flags for flag in npc['positive']):
            return pause('npc_phase_unavailable','当前剧情阶段不适用这段门房对话。')
        if not all(flag in flags for flag in npc['positive']) or not all('!'+flag in flags for flag in npc['negative']):
            return pause('npc_phase_unknown','正在核对葛托克的位置和当前对话进度。')
    gated=False
    flags=set(req.get('openEntranceFlags') or ())
    ranked=[]
    for r in candidates:
        if r['map']!=world or math.dist(target,r['target'])>1.25:
            continue
        indices=r['standingIndices'];points=r['points']
        join=min(indices,key=lambda i:math.dist(start,points[i]))
        # A known fixed-room walk wins over the two moving-structure routes at the same sample.
        ranked.append((math.dist(start,points[join]),bool(r.get('poseGate')),r['id'],join,r))
    for distance,is_pose,_,join,r in sorted(ranked):
        if r['map'] != world or math.dist(target,r['target']) > 1.25:
            continue
        pts = r['points']
        if not 2 <= len(pts) <= 1024 or math.dist(pts[-1],target) > 1.95:
            continue
        if distance > r['joinRadius'] or join == len(pts)-1:
            continue
        if r.get('requiredOperationFlag') and req.get('_ownDoorFlag')!=r['requiredOperationFlag']:
            continue
        if any(_closed_door(req,door_id,world) for door_id in r.get('requiredOpenDoors',())):
            continue
        if any(flag not in flags or '!'+flag in flags for flag in r.get('requiredOpenFlags',())):
            gated|=is_pose
            continue
        actions = []
        needs_mount = False
        forbidden = req.get('blockedTransitions') or ()
        for a in r['actions']:
            if a['startIndex'] < join:
                continue
            needs_mount |= bool(a.get('requiresTorrent') or a['kind'] in ('spring','mount_jump'))
            t = a['kind'];source = a.get('source', r['id'])
            frm,to = pts[a['startIndex']],pts[a['endIndex']]
            actions.append(dict(kind=t,id=source+':'+str(a['startIndex']),source=source,
                                **{'from':frm,'to':to}, nonRule=True))
        if _transition_blocked(forbidden,actions,r['id']):
            continue
        if needs_mount and er._is_torrent_unavailable(req):
            continue
        if distance <= .25 and abs(start[1]-pts[join][1]) <= .15:
            head = [start,pts[join]]
            ingress='same_standing_point'
        else:
            import ernav_stages as est
            join_map,join_local = est._to_world_frame_req(world,pts[join])
            sub = dict(req,map=req['map'],start=req['start'],targetMap=join_map,target=join_local,
                       goalId='',targetKind='point',_recordedJoin=True,_skipEagerHandoff=True)
            result = core(sub)
            head = (result or {}).get('points') or []
            if (result or {}).get('state') != 'ready' or result.get('map') != world or not head:
                continue
            if math.dist(head[0],start)>1.8 or math.dist(head[-1],pts[join])>.75:
                continue
            if sum(math.dist(a,b) for a,b in zip(head,head[1:])) > max(6.,distance*2.5+4.):
                continue
            actions = (result.get('actions') or []) + actions
            ingress=result.get('engine') or 'native_mesh'
        path = head+pts[join+1:]
        if _blocked(path,req.get('blocked') or ()):
            continue
        length = sum(math.dist(a,b) for a,b in zip(path,path[1:]))
        result = er._finalize_ernav_route(req,world,target,path,actions,engine_tag='ernav_recorded_approach',
                    elapsed_ms=round((time.monotonic()-tick)*1e3,2),metrics={'polylineMeters':round(length,3),'endError':round(math.dist(path[-1],target),3)})
        if result is not None:
            if needs_mount:
                result['operation']='骑乘灵马沿已记录的正向路径前进，按实际落脚点接续。'
            er._record_route_geometry(result,"supplemented")
            result.update(pathEvidence='field_trace',recordedApproach=r['id'],recordedJoinIndex=join,recordedIngress=ingress)
            return result
    if gated:
        msg='六楼标本尚未确认停稳；确认已拉动六楼拉杆，等中央标本转动结束后再从高层进入书房。'
        return dict(state='travel_handoff',points=[],map=world,target=target,reason='mechanism_completion_unconfirmed',operation=msg)
    return None
