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
def platform_center_xz(Y, row, a=None, b=None):
 """Resolve native platform step/pad center (cx, cz) from baked platformCenter, platformBottomPosition, collision footprint, or midpoint."""
 if isinstance(row, dict):
  pc = row.get('platformCenter')
  if isinstance(pc, (list, tuple)) and len(pc) >= 2:
   return float(pc[0]), float(pc[1])
  pb = row.get('platformBottomPosition')
  if isinstance(pb, (list, tuple)) and len(pb) >= 3:
   return float(pb[0]), float(pb[2])
  if Y is not None and row.get('fromMap') and row.get('platformEntity'):
   fp = footprint(Y, row)
   if fp:
    return float(fp['center'][0]), float(fp['center'][1])
 if a is not None and b is not None:
  return 0.5 * (float(a[0]) + float(b[0])), 0.5 * (float(a[2]) + float(b[2]))
 return None


def canonical_lift_polyline(Y, row, a, b, *, reverse=False, normalize=None, map_a=None, map_b=None, frame_shift=None):
 """Unified canonical polyline for every passable lift regardless of platform state:
 [entry_lever -> entry_platform_pad -> exit_platform_pad -> exit_lever].
 Consecutive points closer than 0.05m are collapsed cleanly when a side has no separate call switch.
 """
 a_loc = [float(a[0]), float(a[1]), float(a[2])]
 b_loc = [float(b[0]), float(b[1]), float(b[2])]
 pad_a_y_loc = float(row['platformTopY']) if isinstance(row, dict) and row.get('platformTopY') is not None else a_loc[1]
 pad_b_y_loc = float(row['platformBottomY']) if isinstance(row, dict) and row.get('platformBottomY') is not None else b_loc[1]
 cx_cz = platform_center_xz(Y, row, None, None)
 if normalize is not None and map_a:
  mb = map_b or map_a
  _, a_n = normalize(map_a, a_loc)
  _, b_n = normalize(mb, b_loc)
  a_w = [float(v) for v in a_n]
  b_w = [float(v) for v in b_n]
  if cx_cz is not None:
   cx, cz = cx_cz
   if frame_shift is not None:
    cx += float(frame_shift[0])
    cz += float(frame_shift[1])
   _, c_a = normalize(map_a, [cx, pad_a_y_loc, cz])
   _, c_b = normalize(map_a, [cx, pad_b_y_loc, cz])
   pad_a = [float(c_a[0]), float(c_a[1]), float(c_a[2])]
   pad_b = [float(c_b[0]), float(c_b[1]), float(c_b[2])]
   raw = [a_w, pad_a, pad_b, b_w]
  else:
   cx_w = 0.5 * (a_w[0] + b_w[0])
   cz_w = 0.5 * (a_w[2] + b_w[2])
   raw = [a_w, [cx_w, a_w[1], cz_w], [cx_w, b_w[1], cz_w], b_w]
 else:
  if cx_cz is None:
   cx_cz = platform_center_xz(Y, None, a_loc, b_loc)
  if cx_cz is None:
   raw = [a_loc, b_loc]
  else:
   cx, cz = cx_cz
   if frame_shift is not None:
    cx += float(frame_shift[0])
    cz += float(frame_shift[1])
   raw = [a_loc, [cx, pad_a_y_loc, cz], [cx, pad_b_y_loc, cz], b_loc]
 if reverse:
  raw = list(reversed(raw))
 dedup = [raw[0]]
 for pt in raw[1:]:
  if math.dist(dedup[-1], pt) >= 0.05:
   dedup.append(pt)
 return dedup if len(dedup) >= 2 else [raw[0], raw[-1]]


def is_lift_passable_unknown(row, open_flags):
 """True when an unknown-state lift has all unlock/open flags satisfied (never bypasses locked/unmet unlockFlag)."""
 if not isinstance(row, dict):
  return False
 flags = {str(f) for f in (open_flags or ())}
 for fk in ('unlockFlag', 'requiredOpenFlag', 'requiresFlag'):
  fv = str(row.get(fk) or '0').strip()
  if fv and fv != '0':
   if fv not in flags or ('!' + fv) in flags:
    return False
 for fl in (row.get('requiredOpenFlags') or ()):
  fs = str(fl).strip()
  if fs and (fs not in flags or ('!' + fs) in flags):
   return False
 return True
