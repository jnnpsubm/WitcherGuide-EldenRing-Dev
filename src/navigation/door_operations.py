"""Insert a real, source-bound opening interaction before the interrupted goal."""
import json,numpy as np
from door_gates import crosses_door
from tactical_routes import route_tactically

def before_locked_gate(graph,start,target,req,transitions,doors,rules,result,catalog,project,preview_transitions=()):
 # Keep ordinary short detours. A very long detour can instead justify the
 # real opening interaction; this never publishes the open-door preview.
 already_ready=result.get('state')=='ready'
 length=lambda row:sum(float(np.linalg.norm(np.asarray(b)-np.asarray(a))) for a,b in zip(row.get('points',[]),row.get('points',[])[1:]))
 if already_ready and length(result)<=100:return result
 if not req.get('goalId') or req['goalId'].startswith('navigation.door.'):return result
 skipped=set(req.get('suppressedDoorOperations',[]));by_id={x['doorId']:x for x in catalog if x['stepId'] not in skipped};closed=[d for d in doors if not d.get('staticBarrier') and d['id'] in by_id]
 if not closed:return result
 # Preview only to identify the blocking interaction. This path is never
 # published: the actual route to the opening side keeps every gate closed.
 preview=route_tactically(graph,start,target,req,list(transitions)+list(preview_transitions),[d for d in doors if d.get('staticBarrier')],rules)
 if preview.get('state')!='ready':return result
 if already_ready and (length(result)<=2*length(preview) or length(result)-length(preview)<=50):return result
 candidates=[]
 for i,(a,b) in enumerate(zip(preview['points'],preview['points'][1:])):
  for d in closed:
   if d['id'] not in [x[1]['id']for x in candidates] and crosses_door(a,b,d):candidates.append((i,d))
 for _,d in candidates:
  op=by_id[d['id']]
  from door_contracts import runtime_error
  import route_server
  if runtime_error(route_server.ROOT.parent/'guides',op):continue
  if op['stepId']==req['goalId']:continue
  point=project(op)
  if point is None:continue
  head=route_tactically(graph,start,np.asarray(point),dict(req,goalId=op['stepId'],bounds=None),transitions,doors,rules)
  if head.get('state')!='ready':continue
  # Claude 2026-11-02 (feedback 20261102-142728, generic): opening a door from its far side is a shortcut only when the operable side
  # is nearer than the goal; when the walk there is at least as long as the ready route to the goal, keep the ready route.
  if already_ready and length(head)>=length(result):continue
  if any(crosses_door(a,b,door) for a,b in zip(head['points'],head['points'][1:]) for door in doors):continue
  head['gateOperation']=dict(stepId=op['stepId'],doorId=d['id'],ownerGoal=req['goalId'],openFlag=op['openFlag'],instruction=op['instruction'])
  head['operation']=op['instruction'];head['stageTarget']=point;return head
 return result
