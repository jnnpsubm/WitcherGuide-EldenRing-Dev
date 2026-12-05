"""Reuse complete native-ground corridors; no inferred edges or completion state."""
import json,pathlib,hashlib,math,time
ROOT=pathlib.Path(__file__).resolve().parents[1]/'data/navmesh'
DIR=ROOT/'regional-roads'
_digest_cache={}
CONTEXT_FILES=('native-event-barriers.json','door-links.json','door-operations.json','capability-links.json','auto-bridges.json','traversal-links.json','tactical-routes.json','authored-terminal-routes.json','dungeon-entrances.json','phase-navmesh.json','travel-handoffs.json','waygate-routes.json','indoor-transports.json','cyclic-transports.json','lift-traces.json','visit-plans.json','encounter-spawns.json','source-reviewed-surfaces.json','linked-lift-routes.json','platform-approaches.json','field-blockers.json','corner-clearance-zones.json')

def source_path(root,name):
 p=pathlib.PurePosixPath(name)
 if p.is_absolute() or '..' in p.parts:return None
 if name.startswith(('navmesh/','guides/surfaces/')):return root.parent/name
 return root/name if len(p.parts)==1 else None

def digest(path):
 if not path.exists():return None
 token=(str(path.absolute()),path.stat().st_mtime_ns,path.stat().st_size)
 if token not in _digest_cache:
  if len(_digest_cache)>256:_digest_cache.clear()
  _digest_cache[token]=hashlib.sha256(path.read_bytes()).hexdigest()
 return _digest_cache[token]

def context(req,root):
 # A ground-only route still depends on authored entrances, tactics and dynamic
 # blockers. Preserve the caller's stage directory instead of using live data.
 guides=root.parent/'guides'
 return dict(version=4,collisionRevision=digest(root/'collision-revalidation/revision.json'),handoffs=sorted(req.get('completedHandoffs',[])),goal=req.get('goalId'),policy=req.get('policy'),doors=req.get('doors',[]),openFlags=sorted(req.get('openEntranceFlags',[])),suppressed=sorted(req.get('suppressedDoorOperations',[])),rules={n:digest(guides/n) for n in CONTEXT_FILES},separations=digest(root/'surface-separations.json'),code={p.name:digest(p) for p in pathlib.Path(__file__).parent.glob('*.py')})

def tactical_goal(req,root):
 p=root.parent/'guides/tactical-routes.json'
 return p.exists() and any(req.get('goalId') in r.get('goalIds',[]) for r in json.loads(p.read_text(encoding='utf8'))['rules'])
def key(req):
 return hashlib.sha256(json.dumps([req['targetMap'],req['target']],sort_keys=True).encode()).hexdigest()[:24]
def ground_only(result):
 return all(a.get('kind') in ('walk_gap','entrance','recorded_walk') and not a.get('transport') for a in result.get('actions',[]))
def save(req,result,root=ROOT):
 if tactical_goal(req,root) or result.get('tacticalApproach'):return
 if result.get('state')!='ready' or not ground_only(result) or result.get('gateOperation') or result.get('operation') or len(result.get('points',[]))<150:return
 # Cache only complete corridors reaching the real destination.
 if math.dist(result['points'][-1],result['target'])>2:return
 files=result.get('graphSources')
 if not files:return
 data=dict(targetMap=req['targetMap'],target=req['target'],result=result,sources=files,context=context(req,root),created=time.time(),evidence='Complete native polygon route with matching authored policies and closed-door tests; not a player walk trace.')
 directory=root/'regional-roads';directory.mkdir(exist_ok=True);p=directory/(key(req)+'.json');tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(data,separators=(',',':')),encoding='utf8');tmp.replace(p)
def load(req,world,start,local_plan,root=ROOT):
 if req.get('blocked') or req.get('blockedTransitions') or req.get('bounds'):return None
 if tactical_goal(req,root):return None
 p=root/'regional-roads'/(key(req)+'.json')
 if not p.exists():return None
 data=json.loads(p.read_text(encoding='utf8'));r=data['result']
 if world!=r.get('map') or data.get('context')!=context(req,root):return None
 if any((f:=source_path(root,name)) is None or not f.exists() or f.stat().st_mtime_ns!=stamp for name,stamp in data['sources'].items()):return None
 points=r['points'];index=min(range(len(points)),key=lambda i:math.dist(start,points[i]));distance=math.dist(start,points[index])
 # A cached road is a corridor, not permission to cut across another cliff.
 if distance>100 or abs(start[1]-points[index][1])>8:return None
 if distance<=.25:head=dict(state='ready',points=[start.tolist()],actions=[])
 else:
  join=dict(req,map=world,start=start.tolist(),targetMap=world,target=points[index],regionalMargin=1)
  head=local_plan(join)
  if head.get('state')!='ready' or not ground_only(head) or head.get('operation'):return None
 path=head['points']+points[index:]
 if len(path)>2048:return None
 actions=head.get('actions',[])+r.get('actions',[])
 if len(actions)>128:return None
 return dict(r,points=path,actions=actions,regionalCached=True,loadMs=0,searchMs=0,operation='大区块导航：沿已缓存的地面通路换区；顺路赐福另以真实激活标志验收。')
