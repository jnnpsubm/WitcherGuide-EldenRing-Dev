"""Route to one source-bound transport at a time; never draw a teleport segment."""
import json,math,heapq
from planner_jobs import checkpoint
_legs={}
_jcache={}
def _jread(p):
 st=p.stat();k=(str(p.resolve()),st.st_mtime_ns,st.st_size)
 if k not in _jcache:
  if len(_jcache)>32:_jcache.clear()
  _jcache[k]=json.loads(p.read_text(encoding='utf8'))
 return _jcache[k]

def route(req,root,planner):
 if req.get('_skipIndoorTransports'):return None
 file=root.parent/'guides/indoor-transports.json'
 if not file.exists() or req['map']!=req['targetMap']:return None
 data=_jread(file);flags=set(req.get('openEntranceFlags',[]))
 ports=[p for p in data['transports'] if p['map']==req['map'] and (not p.get('requiredOpenFlag') or p['requiredOpenFlag'] in flags) and all(f in flags for f in p.get('requiredOpenFlags',[])) and (not p.get('exitOnly') or req.get('targetKind')=='exit')]
 if not ports:return None
 expected=_jread(root/'source-manifest.json')['exeHash']
 if data['exeHash'].lower()!=expected.lower():raise ValueError('Indoor transport build mismatch')
 if any(not p.get('source') or not p.get('entity') or not p.get('destinationEntity') or len(p['entry'])!=3 or len(p['arrival'])!=3 for p in ports):raise ValueError('Indoor transport source identity missing')
 base=planner(dict(req,_skipIndoorTransports=True))
 if base.get('state')!='navmesh_disconnected':return base
 context=[(name,(root.parent/'guides'/name).stat().st_mtime_ns) for name in ('traversal-links.json','door-links.json','door-operations.json','ladder-links.json','lift-links.json','lift-traces.json','source-reviewed-surfaces.json') if (root.parent/'guides'/name).exists()]
 topo_req={k:v for k,v in req.items() if k not in ('id','progress','start','target','goalId','targetKind','continuation','bounds','policy','_indoorProbe')}
 signature=json.dumps([str(root.absolute()),file.stat().st_mtime_ns,context,topo_req],sort_keys=True)
 def leg(start,target,cache=False,probe=True):
  checkpoint();key=(signature,tuple(round(float(v),3) for v in start),tuple(round(float(v),3) for v in target),bool(probe))
  if cache and key in _legs:return _legs[key]
  call_req=dict(req,start=start,target=target,_skipIndoorTransports=True)
  if probe:call_req['_indoorProbe']=True
  result=planner(call_req)
  complete=result.get('state')=='ready' and not result.get('partialRoute') and bool(result.get('points')) and math.dist(result['points'][-1],target)<=2 and not result.get('gateOperation') and not result.get('waitingForLift')
  value=(result,complete)
  if cache:
   if len(_legs)>=1024:_legs.pop(next(iter(_legs)))
   _legs[key]=value
  return value
 queue=[(0.,-1,[])];best={-1:0.};checks=[];bad_heads=set()
 while queue:
  cost,index,chain=heapq.heappop(queue);checkpoint()
  if cost!=best[index]:continue
  point=req['start'] if index<0 else ports[index]['arrival']
  if index>=0:
   finish,ok=leg(point,req['target'],True,probe=True);checks.append(dict(fromEntity=ports[index]['destinationEntity'],goalState=finish['state']))
   if ok:
    first_idx=chain[0];first=ports[first_idx]
    if first_idx not in bad_heads:
     head,head_ok=leg(req['start'],first['entry'],False,probe=False)
     if head_ok:
      result=dict(head);result.update(target=first['entry'],finalTarget=req['target'],operation=first['instruction'],indoorTransport=first['id'],transportPlan=[ports[i]['id'] for i in chain],transportDestination=first['arrival'],transportEvidence=first['source'],transportChecks=checks);return result
     bad_heads.add(first_idx)
     continue
  for i,port in enumerate(ports):
   if i in chain or (index<0 and i in bad_heads):continue
   ground,ok=leg(point,port['entry'],index>=0,probe=True)
   if not ok:continue
   walking=float(ground['probeDistance']) if isinstance(ground.get('probeDistance'),(int,float)) else sum(math.dist(a,b) for a,b in zip(ground['points'],ground['points'][1:]))
   newcost=cost+walking+20
   if newcost<best.get(i,float('inf')):best[i]=newcost;heapq.heappush(queue,(newcost,i,chain+[i]))
 return dict(base,transportChecks=checks)
