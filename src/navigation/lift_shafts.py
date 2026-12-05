"""Dynamic lift-shaft gating (ISS-NAV-1019-DYNAMIC-STATE-LIFT-BAKE).

FromSoftware bakes the NPC navmesh with every entity lift platform resting at its
upper landing, so native polygons span the shaft opening. Whether that opening is
floor or a drop depends on the live platform position. For every entity lift in
lift-links.json whose platform part is in the installed collision cache, this
module emits a shaft-opening barrier at the UPPER landing unless the live request
reports the platform docked at that landing (dockState == the upper side, 'a' =
fromPosition side, 'b' = toPosition side). Unknown or moving state keeps the
barrier only for lifts that are locked (cannot be called); otherwise unknown
state leaves the baked navmesh as is. Footprint = platform deck (largest horizontal up-facing
collision level of the platform model) as an oriented box in the MSB part yaw (+0.3 m). No per-goal data.
"""
import json,math,pathlib
# Footprint margin around the platform deck. 0.3 -> 0.6 m (Claude 2026-10-20, user 13:53): at Stormveil lift 10001520 the 0.3 m box left a
# 0.3-0.4 m sliver of navmesh along the south shaft edge that the planner used, but a pillar blocks it in game; the walked route is the
# north walkway 1.5-2.6 m outside the deck. A real walkway beside a shaft is wider than the margin, a sliver is not.
MARGIN=0.6
_cache={}
def _json(path):
 path=pathlib.Path(path)
 if not path.exists():return None
 key=(str(path),path.stat().st_mtime_ns)
 if key not in _cache:_cache[key]=json.loads(path.read_text(encoding='utf-8-sig'))
 return _cache[key]
def _parts(Y,map_id):
 d=_json(Y/'work/navigation-collision-cache'/map_id/'parts.json')
 if d is None:return {}
 rows=d.get('parts',d) if isinstance(d,dict) else d
 key=('byEntity',map_id,id(d))
 if key not in _cache:_cache[key]={int(p.get('EntityID') or 0):p for p in rows if p.get('EntityID')}
 return _cache[key]
def _deck(Y,model):
 """Platform deck in model space: the largest-area horizontal up-facing level of the platform collision."""
 key=('deck',model)
 if key in _cache:return _cache[key]
 import numpy as np
 f=Y/'work/navigation-collision-cache/models'/model/f'{model}.f32'
 if not f.exists():_cache[key]=None;return None
 T=np.fromfile(f,dtype=np.float32).reshape(-1,3,3).astype(float)
 n=np.cross(T[:,1]-T[:,0],T[:,2]-T[:,0]);area=np.linalg.norm(n,axis=1)/2;up=n[:,1]/(2*area+1e-12)>.9
 levels={}
 for y,a in zip(np.round(T[up][:,:,1].mean(1),1),area[up]):levels[float(y)]=levels.get(float(y),0.)+float(a)
 if not levels:_cache[key]=None;return None
 y=max(levels,key=levels.get);D=T[up&(np.abs(T[:,:,1].mean(1)-y)<.15)]
 _cache[key]=dict(y=y,x=(float(D[:,:,0].min()),float(D[:,:,0].max())),z=(float(D[:,:,2].min()),float(D[:,:,2].max())),area=levels[y])
 return _cache[key]
def footprint(Y,link):
 part=_parts(Y,link['fromMap']).get(int(link.get('platformEntity') or 0))
 if not part:return None
 d=_deck(Y,part['ModelName'])
 if not d:return None
 t=math.radians(float(part['Rotation']['Y']));c,s=math.cos(t),math.sin(t);P=part['Position']
 lx=(d['x'][0]+d['x'][1])/2;lz=(d['z'][0]+d['z'][1])/2
 # MSB yaw convention (validated on the Stormveil ring): world = R(yaw)*local + position; door_gates.local() inverts it.
 return dict(part=part['Name'],model=part['ModelName'],yaw=float(part['Rotation']['Y']),center=(P['X']+c*lx+s*lz,P['Z']-s*lx+c*lz),
  half=((d['x'][1]-d['x'][0])/2+MARGIN,(d['z'][1]-d['z'][0])/2+MARGIN))
def barriers(Y,req):
 Y=pathlib.Path(Y);links=_json(Y/'outputs/elden-guide-lab/data/guides/lift-links.json') or []
 links=links.get('links',links) if isinstance(links,dict) else links
 live={l.get('id'):l for l in req.get('lifts',[])}
 out=[]
 for link in links:
  if link.get('fromMap')!=link.get('toMap') or not link.get('platformEntity'):continue
  state=live.get(link['id'])
  if not state:continue
  a,b=link['fromPosition'],link['toPosition'];upper='a' if a[1]>=b[1] else 'b';top=a if upper=='a' else b
  dock=state.get('dockState');locked=state.get('state')=='locked'
  if dock==upper:continue
  if dock not in ('a','b') and not locked:continue
  fp=footprint(Y,link)
  if fp is None:continue
  out.append(dict(id=f"liftshaft:{link['fromMap']}:{link['platformEntity']}:upper",map=link['fromMap'],
   position=[fp['center'][0],float(top[1])-.55,fp['center'][1]],yaw=fp['yaw'],rotation=None,
   halfWidth=fp['half'][0],height=3.2,halfDepth=fp['half'][1],openFlag='0',staticBarrier=True,
   state='closed',dynamicLift=dict(liftId=link['id'],upperSide=upper,dockState=dock,locked=locked,callAt=top),
   assetPart=fp['part'],model=fp['model'],source=f"lift_shafts.py: {link['id']} platform {fp['part']} not docked at upper landing (dockState={dock}, state={state.get('state')})"))
 return out
