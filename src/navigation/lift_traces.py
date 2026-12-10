"""Authored shaft geometry; live docking decides whether a player may board."""
import math,json,pathlib

# Claude 2026-11-04 (user: "如果是上下都可开的电梯，可以算作无条件可通的通路"): a lift the player can call from both landings (lift-links.json
# callFrom and callTo, no unlock flag or an open one) is an unconditional passage. Its trace links carry twoWayCall; gate_boarding then keeps
# the whole ride whatever the platform position and only tells the player to call it first. One-sided or locked lifts keep the gating.
_LIFTS={}
def two_way(lift_id,flags=()):
 f=pathlib.Path(__file__).resolve().parents[1]/'data/guides/lift-links.json'
 key=(str(f),f.stat().st_mtime_ns) if f.exists() else None
 if key not in _LIFTS:
  rows=json.loads(f.read_text(encoding='utf-8-sig')) if key else []
  rows=rows.get('links',rows) if isinstance(rows,dict) else rows
  _LIFTS.clear();_LIFTS[key]={r.get('id'):r for r in rows if isinstance(r,dict)}
 r=_LIFTS[key].get(lift_id)
 if not r or not r.get('callFrom') or not r.get('callTo'):return False
 unlock=str(r.get('unlockFlag') or '0')
 return unlock=='0' or unlock in set(flags)

_TRACES={}
def load(root):
 """Resolve ordinary boarding/landing links; their geometry stays authoritative."""
 f=root.parent/'guides/lift-traces.json'
 if not f.exists():return []
 tl=root.parent/'guides/traversal-links.json'
 st=f.stat();tlst=tl.stat() if tl.exists() else None
 key=(str(f.resolve()),st.st_mtime_ns,st.st_size,tlst.st_mtime_ns if tlst else 0,tlst.st_size if tlst else 0)
 if key in _TRACES:return _TRACES[key]
 rows=json.loads(f.read_text(encoding='utf8'))['traces'];links=None
 for row in rows:
  refs=row.get('endpointLinkIds')
  if not refs:continue
  if len(refs)!=2 or row.get('bidirectional',True) or len(row['points'])!=2:raise ValueError('Directed transport endpoint contract invalid')
  if links is None:links={l['id']:l for l in json.loads(tl.read_text(encoding='utf8'))['links']}
  entry,exit=(links.get(ref) for ref in refs)
  if any(l is None or l.get('status')!='released' or l.get('map')!=row['map'] or l.get('transportOnly')!=row['id'] or l.get('bidirectional') for l in [entry,exit]):raise ValueError('Transport endpoint link is missing or mismatched')
  if math.dist(entry['to'],row['points'][0])>.001 or math.dist(exit['from'],row['points'][1])>.001:raise ValueError('Transport endpoints do not meet the native ride')
  row['points']=[entry['from']]+row['points']+[exit['to']]
  row['segmentKinds']=[entry['kind'],'lift_'+row.get('boardingState','a'),exit['kind']]
  row['segmentLinkIds']=[entry['id'],row['id']+':ride',exit['id']]
 if len(_TRACES)>16:_TRACES.clear()
 _TRACES[key]=rows
 return rows

def manual_continuation(row,start,req,world,plan):
 """A manually operated pillar is one through-route, with no switch objective."""
 radius=row.get('platformRejoin',{}).get('radius',0)
 if not 0<radius<=.5:return None
 points=row['points'];a,b=points[1:3];tolerance=row['platformRejoin']['verticalTolerance']
 if not min(a[1],b[1])-tolerance<=start[1]<=max(a[1],b[1])+tolerance or math.hypot(start[0]-a[0],start[2]-a[2])>radius:return None
 tail=plan(dict(req,_movingLiftLeg=True,map=world,start=points[-1]))
 if tail.get('state')!='ready' or any(x.get('transport')==row['id'] for x in tail.get('actions',[])):return None
 trace=[start.tolist()];kinds=[];ids=[]
 if abs(start[1]-b[1])>tolerance:trace.append([float(start[0]),b[1],float(start[2])]);kinds.append(row['segmentKinds'][1]);ids.append(row['segmentLinkIds'][1])
 trace.append(points[-1]);kinds.append(row['segmentKinds'][-1]);ids.append(row['segmentLinkIds'][-1])
 actions=[dict(id=ids[i],kind=kinds[i],**{'from':a,'to':b},transport=row['id'],operation=row['instruction']) for i,(a,b) in enumerate(zip(trace,trace[1:])) if math.dist(a,b)>.01]
 tail.update(map=world,points=trace+tail['points'][1:],actions=actions+tail.get('actions',[]),operation=row['instruction'],movingPlatformContinuation=row['id'])
 return tail

def moving_route(req,root,plan,normalize):
 """A player riding a live platform need not snap to a stationary floor."""
 if req.get('_movingLiftLeg'):return None
 f=root.parent/'guides/lift-traces.json'
 if not f.exists():return None
 world,start=normalize(req['map'],req['start']);rows=load(root);lifts={l['id']:l for l in req.get('lifts',[])};choices=[]
 for row in rows:
  if row.get('operatorControlled') and row['map']==world and (not row.get('goalIds') or req.get('goalId') in row['goalIds']):
   result=manual_continuation(row,start,req,world,plan)
   if result is not None:choices.append((sum(math.dist(a,b) for a,b in zip(result['points'],result['points'][1:])),result))
   continue
  live=lifts.get(row['liftId'],{})
  if row['map']!=world or (live.get('dockState') or live.get('state'))!='moving' or row.get('goalIds') and req.get('goalId') not in row['goalIds']:continue
  if row.get('phase') and row['phase'] not in req.get('openEntranceFlags',[]):continue
  if not row.get('source'):continue
  for reverse in ([False,True] if row.get('bidirectional',True) else [False]):
   points=list(reversed(row['points'])) if reverse else row['points'];vertical=next((i for i,(a,b) in enumerate(zip(points,points[1:])) if abs(a[1]-b[1])>2 and math.hypot(a[0]-b[0],a[2]-b[2])<.5 and min(a[1],b[1])-.5<=start[1]<=max(a[1],b[1])+.5 and math.hypot(start[0]-a[0],start[2]-a[2])<row.get('shaftRadius',2.8)),None)
   if vertical is None:continue
   trace=[start.tolist()]+points[vertical+1:];tail=plan(dict(req,_movingLiftLeg=True,map=world,start=points[-1]))
   related={r['id'] for r in rows if r['liftId']==row['liftId']}
   if tail.get('state')!='ready' or tail.get('waitingForLift') in related|{row['liftId']} or any(a.get('transport') in related for a in tail.get('actions',[])):continue
   boarding=row.get('boardingState','a');boarding=('b' if boarding=='a' else 'a') if reverse else boarding;action=dict(kind='lift_'+boarding,**{'from':trace[0],'to':trace[-1]},points=trace,transport=row['id'],transportState='moving',boardingState=boarding,operation=row['instruction']);combined=trace+tail['points'][1:];cost=sum(math.dist(a,b) for a,b in zip(combined,combined[1:]));tail.update(map=world,points=combined,actions=[dict(action,**{'from':a,'to':b}) for a,b in zip(trace,trace[1:]) if math.dist(a,b)>.01]+tail.get('actions',[]),operation=row['instruction'],movingPlatformContinuation=row['id']);choices.append((cost,tail))
 return min(choices,key=lambda x:x[0])[1] if choices else None
def links(rows,req,world):
 states={x['id']:x.get('state','unknown') for x in req.get('lifts',[])}
 flags=set(req.get('openEntranceFlags',[]));out=[]
 for row in rows:
  if row['map']!=world or row.get('goalIds') and req.get('goalId') not in row['goalIds']:continue
  if states.get(row['liftId'])=='locked':continue
  if row.get('phase') and row['phase'] not in flags:continue
  if not row.get('source') or len(row['points'])<2:raise ValueError('Lift trace missing source')
  for reverse in ([False,True] if row.get('bidirectional',True) else [False]):
   points=list(reversed(row['points'])) if reverse else list(row['points'])
   boarding=row.get('boardingState','a');boarding=('b' if boarding=='a' else 'a') if reverse else boarding
   seg_kinds=list(reversed(row.get('segmentKinds',[]))) if reverse and row.get('segmentKinds') else list(row.get('segmentKinds',['lift_b' if boarding=='b' else 'lift_a']*(len(points)-1)))
   seg_ids=(list(reversed(row['segmentLinkIds'])) if reverse else list(row['segmentLinkIds'])) if row.get('segmentLinkIds') else None
   call_pt=row.get('callToApproach') if reverse else row.get('callFromApproach')
   if isinstance(call_pt,(list,tuple)) and len(call_pt)==3 and states.get(row['liftId'],'unknown') not in (boarding,'moving') and math.dist(call_pt,points[0])>.25:
    points=[[float(v) for v in call_pt]]+points;seg_kinds=['lift_b' if boarding=='b' else 'lift_a']+seg_kinds
    if seg_ids is not None:seg_ids=[row['id']+':call']+seg_ids
   out.append(dict(id=row['id']+(':return' if reverse else ':forward'),kind='lift_b' if boarding=='b' else 'lift_a',points=points,**{'from':points[0],'to':points[-1]},segmentKinds=seg_kinds,segmentLinkIds=seg_ids,operatorControlled=row.get('operatorControlled',False),transport=row['id'],transportState=states.get(row['liftId'],'unknown'),boardingState=boarding,operation=row['instruction'],_preferred=True,liftId=row['liftId'],twoWayCall=two_way(row['liftId'],flags)))
 return out
def gate_boarding(result,start):
 if result.get('state')!='ready':return result
 first=next((a for a in result.get('actions',[]) if a.get('transport')),None)
 if first is None:return result
 if first.get('operatorControlled'):
  result['operation']=first['operation'];return result
 if first['transportState']==first['boardingState']:
  result['operation']=first['operation'];return result
 # R218 (Ticket ext-20261207-150014-a245c265): every unlocked/passable lift emits the unified full polyline
 # [entry_lever -> entry_pad -> vertical shaft -> exit_pad -> exit_lever] regardless of platform state (a/b/moving/unknown).
 if first['transportState']=='moving':
  result['operation']='电梯正在运行，请等平台停稳再登上。'+(first.get('operation') or '');return result
 if first['transportState']!='locked':
  result['operation']='平台不在这层时，先按这层的呼叫机关，等平台停稳再上。'+(first.get('operation') or '');return result
 points=first['points'];shaft=points[1:-1]
 aboard=first['transportState']=='moving' and any(math.hypot(start[0]-p[0],start[2]-p[2])<3 for p in shaft)
 if aboard:result['operation']=first['operation'];return result
 entry=points[0];path=result['points'];at=min(range(len(path)),key=lambda i:math.dist(path[i],entry))
 result['points']=path[:at+1]
 result['actions']=[a for a in result['actions'] if not a.get('transport') and any(math.dist(a['from'],p)<.03 for p in result['points'])]
 result['operation']='先在箭头尽头呼叫电梯，等平台停稳再登上；当前不绘制跨越空井的登梯箭头。'
 if first['transportState']=='unknown':result['operation']='升降机状态尚未读到：只指引到当前侧机关，等待状态恢复，不绘制跨越井道的登梯箭头。'
 result['waitingForLift']=first['transport'];result['stageTarget']=entry;return result

def _in_lift_footprint(start,cx,cz,fp,fallback_radius=3.5):
 if fp:
  yaw=math.radians(float(fp.get('yaw',0.0)));c,s=math.cos(yaw),math.sin(yaw)
  dx,dz=float(start[0])-float(fp['center'][0]),float(start[2])-float(fp['center'][1])
  lx,lz=c*dx-s*dz,s*dx+c*dz
  return abs(lx)<=float(fp['half'][0])+.6 and abs(lz)<=float(fp['half'][1])+.6
 return math.hypot(float(start[0])-cx,float(start[2])-cz)<=fallback_radius

def shaft_continuation(graph,start,target,req,transitions,doors,world,root,normalize):
 """Continue navigation cleanly when riding inside an elevator shaft off stationary navmesh."""
 import numpy as _np
 if graph.nearest(start) is not None:return None
 low_snap=graph.nearest(_np.asarray([float(start[0]),float(start[1])-2.0,float(start[2])],float),horizontal=3.0,vertical=6.0)
 live_lifts={str(l.get('id')):l for l in req.get('lifts',[]) if l.get('id')}
 fp_map={}
 try:
  from lift_shafts import footprint as _lift_fp,_json as _lift_json
  _rows=_lift_json(root.parents[3]/'outputs/elden-guide-lab/data/guides/lift-links.json') or []
  _rows=_rows.get('links',_rows) if isinstance(_rows,dict) else _rows
  for _r in _rows:
   if isinstance(_r,dict) and _r.get('id') and _r.get('fromMap')==world:
    fp_map[_r['id']]=(_r,_lift_fp(root.parents[3],_r))
 except Exception:pass
 choices=[]
 for tr in transitions:
  if tr.get('kind') not in ('lift_a','lift_b'):continue
  tid=str(tr.get('id') or '')
  base_id=str(tr.get('liftId') or (tid.rsplit(':',1)[0] if ':' in tid else tid))
  live=live_lifts.get(base_id,{})
  if live.get('state')=='locked':continue
  is_moving=(live.get('dockState')=='moving' or live.get('state')=='moving')
  if not is_moving and low_snap is not None:continue
  pts=tr.get('points') or [tr['from'],tr['to']]
  _,fp=fp_map.get(base_id,(None,None))
  matched_idx=None
  for idx,(p0,p1) in enumerate(zip(pts,pts[1:])):
   dy=abs(float(p1[1])-float(p0[1]));dh=math.hypot(float(p1[0])-float(p0[0]),float(p1[2])-float(p0[2]))
   if dy<2.5 or dh>(1.5 if len(pts)>2 else 8.5):continue
   ylo,yhi=min(float(p0[1]),float(p1[1])),max(float(p0[1]),float(p1[1]))
   if is_moving:
    if not (ylo-.8<=float(start[1])<=yhi+.8):continue
   else:
    if not ((ylo-1.2<=float(start[1])<=yhi+1.2) if low_snap is None else (ylo+1.5<=float(start[1])<=yhi-1.5)):continue
   cx,cz=(float(p0[0])+float(p1[0]))*.5,(float(p0[2])+float(p1[2]))*.5
   fb_rad=float(tr.get('shaftRadius') or 3.5)
   if _in_lift_footprint(start,cx,cz,fp,fallback_radius=fb_rad):
    matched_idx=idx;break
  if matched_idx is None:continue
  landing=pts[-1]
  other=[x for x in transitions if not (x.get('kind') in ('lift_a','lift_b') and (x.get('liftId')==base_id or str(x.get('id','')).startswith(base_id+':') or x.get('id')==base_id))]
  tail=graph.route(_np.asarray(landing,float),target,other,req.get('blocked',[]),req.get('blockedTransitions',[]),req.get('bounds'),req.get('policy'),doors)
  if tail.get('state')!='ready' or tail.get('partialRoute'):continue
  trace=[[float(start[0]),float(start[1]),float(start[2])]]+[list(map(float,p)) for p in pts[matched_idx+1:]]
  actions=[dict(id=f"{base_id or 'lift'}:shaft:{k}",kind=tr['kind'],**{'from':u,'to':v}) for k,(u,v) in enumerate(zip(trace,trace[1:])) if math.dist(u,v)>.01]+tail.get('actions',[])
  combined=trace+tail['points'][1:]
  if len(combined)>2048 or sum(1 for a in actions if a.get('kind') not in ('walk_gap','entrance'))>128:continue
  cost=sum(math.dist(u,v) for u,v in zip(combined,combined[1:]))
  cand=dict(tail,points=combined,actions=actions,liftShaftContinuation=base_id or 'lift',operation=tr.get('operation') or tail.get('operation') or '正在乘坐升降机：到达停靠层后沿地面箭头继续前进。')
  choices.append((cost,cand))
 return min(choices,key=lambda x:x[0])[1] if choices else None
