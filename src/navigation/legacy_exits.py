"""Plan both sides of a source-bound cave exit in the player's coordinate frame."""
import json,math

def route(req,root,plan,normalize):
 if req.get('_exitLeg') or req.get('targetKind')!='exit':return None
 path=root.parent/'guides/dungeon-entrances.json'
 if not path.exists():return None
 entry=next((e for e in json.loads(path.read_text(encoding='utf8')) if e['interiorMap']==req['map'] and e.get('exitEnabled',True) and e.get('exteriorExitPosition') and e['map']==req['targetMap'] and math.dist(e['exteriorExitPosition'],req['target'])<.01),None)
 if entry is None:return None
 if not entry.get('evidence') or not entry.get('interiorPosition'):raise ValueError('Exit frame lacks native source')
 world,mouth=normalize(entry['map'],entry['position']);_,outside=normalize(entry['map'],entry['exteriorExitPosition']);offset=mouth-normalize(entry['interiorMap'],entry['interiorPosition'])[1]
 head=plan(dict(req,_exitLeg=True,targetMap=entry['interiorMap'],target=entry['interiorPosition'],continuation=None))
 if head.get('state')!='ready' or any(head.get(k) for k in ('waitingForLift','gateOperation','waygate','indoorTransport')):return head
 tail=plan(dict(req,_exitLeg=True,goalId='',map=world,start=mouth.tolist(),targetMap=world,target=outside.tolist(),continuation=None,bounds=None))
 if tail.get('state')!='ready':return dict(tail,state='exit_'+tail['state'],map=req['map'],points=[])
 def point(p):return [p[i]-float(offset[i]) for i in range(3)]
 points=head['points']+[point(p) for p in tail['points'][1:]];actions=list(head.get('actions',[]))
 for act in tail.get('actions',[]):
  a=dict(act)
  for key in ['from','to']:
   if key in a:a[key]=point(a[key])
  if 'points' in a:a['points']=[point(p) for p in a['points']]
  actions.append(a)
 head.update(points=points,actions=actions,map=req['map'],target=point(outside),exitFrameVerified=True,operation='沿完整出口通道走到室外，越过洞口后自动接续当前目标。',graphSources={**head.get('graphSources',{}),**tail.get('graphSources',{})})
 return head
