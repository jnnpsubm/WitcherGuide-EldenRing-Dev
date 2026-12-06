"""Source-bound cross-map shafts. Never replace a shaft by a diagonal call-point edge."""
import json,math

def route(req,root,plan,normalize):
 if req.get('_linkedLiftLeg'):return None
 path=root.parent/'guides/linked-lift-routes.json'
 if not path.exists():return None
 data=json.loads(path.read_text(encoding='utf8'))
 expected=json.loads((root/'source-manifest.json').read_text(encoding='utf8'))['exeHash']
 if data.get('exeHash','').lower()!=expected.lower():raise ValueError('Cross-map lift build mismatch')
 world,start=normalize(req['map'],req['start']);tw,target=normalize(req['targetMap'],req['target'])
 states={x['id']:x.get('state','unknown') for x in req.get('lifts',[])}
 def box(p,b):return all(b['min'][i]<=p[i]<=b['max'][i] for i in range(3))
 for row in data['routes']:
  if req.get('goalId') not in row['goalIds'] or tw!=row['toMap'] or world not in (row['fromMap'],row['toMap']) or not box(target,row['targetBounds']):continue
  if not row.get('source') or len(row['points'])!=4:raise ValueError('Cross-map shaft lacks source geometry')
  off=row['toOffset'];shift=[0,0,0] if world==row['fromMap'] else [-v for v in off]
  pts=[[p[i]+shift[i] for i in range(3)] for p in row['points']]
  lo=min(pts[1][1],pts[2][1]);hi=max(pts[1][1],pts[2][1]);onshaft=math.hypot(start[0]-pts[1][0],start[2]-pts[1][2])<=row['shaftRadius'] and lo-1<=start[1]<=hi+1
  state=states.get(row['liftId'],'unknown')
  if row.get('requireKnownShaftState') and onshaft and state not in ('a','b','moving'):
   return dict(state='mechanism_state_unknown',map=world,points=[],operation='升降机状态尚未读到，暂不指引跨越井道。',waitingForLift=row['liftId'],linkedLift=row['id'])
  dock_here=state==row['boardingState'] and abs(start[1]-pts[1][1])<=1
  dock_there=state in ('a','b') and state!=row['boardingState'] and abs(start[1]-pts[2][1])<=1
  onshaft=onshaft and (state=='moving' or dock_here or dock_there)
  # Some native connected collisions switch the coordinate map before boarding.
  # Opt in only inside the same bounded source landing, translated to its frame.
  destination_boarding=bool(row.get('boardingInDestinationMap') and world==row['toMap'] and row.get('fromBounds') and box([float(start[i])+off[i] for i in range(3)],row['fromBounds']))
  can_approach=world==row['fromMap'] or destination_boarding
  if world==row['toMap'] and not onshaft and not destination_boarding:continue
  if world==row['fromMap'] and not onshaft and row.get('fromBounds') and not box(start,row['fromBounds']):continue
  if world==row['fromMap'] and onshaft and abs(start[1]-pts[1][1])<=1 and state!=row['boardingState'] and state!='moving':onshaft=False
  if can_approach and not onshaft:
   # Calling a missing platform and boarding a docked one are distinct places.
   # An optional native interaction point keeps unknown/away states off the shaft
   # without forcing a lever detour when the platform is already available.
   approach=pts[0]
   if state=='locked' and row.get('unlockPoint') is not None:
    approach=[float(row['unlockPoint'][i])+shift[i] for i in range(3)]
   elif state!=row['boardingState'] and row.get('waitingPoint') is not None:
    approach=[float(row['waitingPoint'][i])+shift[i] for i in range(3)]
   head=plan(dict(req,_linkedLiftLeg=True,map=world,start=start.tolist(),targetMap=world,target=approach,continuation=None))
   if head.get('state')!='ready':return head
   # A portal or closed-door operation is a complete current stage, not arrival
   # at the lift. Appending the shaft here would draw across the sealed lake gap.
   if head.get('waygate') or head.get('gateOperation') or not head.get('points') or math.dist(head['points'][-1],approach)>2:
    return head
   if state!=row['boardingState']:
    if state=='locked' and row.get('unlockInstruction'):
     hint=row['unlockInstruction']
    else:
     hint='升降机状态尚未读到，只指引到当前侧机关。' if state=='unknown' else '在箭头尽头呼叫电梯，等待平台停稳再登上。'
    head.update(operation=hint,waitingForLift=row['liftId'],linkedLift=row['id']);return head
   points=head['points']+pts[1:];actions=head.get('actions',[])
  else:
   if state not in ('a','b','moving'):return dict(state='mechanism_state_unknown',map=world,points=[],operation='升降机状态尚未读到，暂不指引跨越井道。')
   points=[start.tolist(),pts[2],pts[3]];actions=[];head={}
  # Capture the shaft segment list before destination walking points are added.
  # Sharing the list would label every tail segment as an elevator action.
  action=dict(kind='lift_a' if row['boardingState']=='a' else 'lift_b',**{'from':points[0] if onshaft else pts[0],'to':pts[-1]},points=list(points) if onshaft else pts,transport=row['liftId'])
  # Only solve the destination floor once that coordinate map is active.
  # Before streaming switches, the shaft stays continuous in the current frame.
  tail_actions=[]
  if world==row['toMap']:
   tail=plan(dict(req,_linkedLiftLeg=True,map=world,start=pts[-1],targetMap=world,target=target.tolist()))
   if tail.get('state')!='ready':return tail
   points+=tail['points'][1:];tail_actions=tail.get('actions',[]);head=tail
  shaft_actions=[dict(action,**{'from':a,'to':b}) for a,b in zip(action['points'],action['points'][1:]) if math.dist(a,b)>.01]
  frame_target=[float(target[i])+(off[i] if world==row['fromMap'] else 0) for i in range(3)]
  head.setdefault('searchMs',0.);head.setdefault('loadMs',0.)
  navigation_target=head.get('target',frame_target) if world==row['toMap'] else pts[-1]
  head.update(state='ready',map=world,points=points,actions=actions+shaft_actions+tail_actions,linkedLift=row['id'],operation=row['instruction'],target=navigation_target,topology='source_bound_cross_map_lift',automaticTraversalLinks=0)
  if world==row['fromMap']:head.update(finalTarget=frame_target,streamingDestinationMap=row['toMap'])
  return head
 return None
