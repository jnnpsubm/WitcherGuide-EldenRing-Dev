"""Generic boss fog blockers derived from installed EMEVD (data/guides/boss-fog-gates.json).

Exit/secondary fogs bound by common9005811 to a boss stay closed while that boss's
defeat flag is false OR unknown. The entry fog (common9005800/9005801 entity) is the
only crossing; it is never modelled as a blocker here (entry staging is handled by
entrance-operations stages, only when the entry fog is actually active).
Arena seal: while the entry fog is active and the boss is not defeated, the derived arena
(gate.arena.faceCentroids, see work/build-oct14-boss-arena-seals.py) may only be ENTERED through the
entry fog; route_server rejects every other edge into it (emitted here as an "arenaFaces" record).
State source: request openEntranceFlags ("f" = true, "!f" = false, absent = unknown).
"""
import json,math
def flag_state(req,flag):
 flags=req.get('openEntranceFlags') or []
 if isinstance(flags,str):flags=[flags]
 if flag in flags:return True
 if '!'+flag in flags:return False
 return None
def blockers(root,req):
 source=root.parent/'guides/boss-fog-gates.json'
 if not source.exists():return []
 data=json.loads(source.read_text(encoding='utf8'));out=[]
 height=float(data.get('fogBandHeight',5));depth=float(data.get('fogHalfDepth',.08))
 for g in data['gates']:
  if flag_state(req,g['defeatFlag']) is True:continue
  e=g.get('entryFog');front=g.get('entryFront')
  active=g.get('behavior')=='fog_from_start' or (g.get('behavior')=='fog_after_first_encounter' and flag_state(req,g.get('entryActiveFlag') or g.get('firstEncounterFlag') or '')) is True
  if e and front and e.get('halfWidth') and active:
   rot=e.get('rotation') or [0,0,0];yaw=math.radians(rot[1]);dx=front[0]-e['position'][0];dz=front[2]-e['position'][2]
   side=math.sin(yaw)*dx+math.cos(yaw)*dz
   ar=g.get('arena') or {}
   if ar.get('faceCentroids'):
    out.append(dict(id=f"bossarena:{g['id']}",map=g['map'],position=e['position'],state='closed',bossFog=True,source=g['id'],
     arenaFaces=ar['faceCentroids'],entryDoor=dict(position=e['position'],yaw=rot[1],halfWidth=e['halfWidth'],height=height,halfDepth=.3,state='closed')))
   out.append(dict(id=f"bossfog-entry:{e['entityId']}",map=g['map'],position=e['position'],yaw=rot[1],rotation=None,halfWidth=e['halfWidth'],height=height,halfDepth=depth,state='closed',openFlag=g['defeatFlag'],bossFog=True,passFromSign=1 if side>0 else -1,source=g['id']))
  for e in g.get('exitFogs',[]):
   if not e.get('halfWidth'):continue
   # Exit fogs are EMEVD-driven by their own activeFlag (e.g. 10010801 at m10_01 EVS line 404): when the live
   # snapshot reports that flag FALSE the exit fog is not present and must not block (feedback 2026-10-14 scion).
   if e.get('activeFlag') and flag_state(req,e['activeFlag']) is False:continue
   rot=e.get('rotation') or [0,0,0]
   out.append(dict(id=f"bossfog-exit:{e['entityId']}",map=g['map'],position=e['position'],yaw=rot[1],
    rotation=[rot[0],0,rot[2]] if abs(rot[0])>.01 or abs(rot[2])>.01 else None,halfWidth=e['halfWidth'],height=height,halfDepth=depth,
    state='closed',openFlag=g['defeatFlag'],bossFog=True,source=g['id']))
 return out
