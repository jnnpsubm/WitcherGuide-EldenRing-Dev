"""NAV-FIELD-BLOCK-1 (Claude 2026-10-20, user feedback 20261020-231142 "当前这个高度跳不上去").

Some walls the player collides with are absent from every staged collision source (map hkx and placed asset hkx):
at Stormveil the crenellated parapet between two merlons above the Lump of Flesh ledge decodes as a 0.2 m lip, so
the generators drew a walk/drop across it, while the recorder shows the player's jump stopped dead against it.
The registry data/guides/field-blockers.json is mined by claude/tools/navsurf/mine_field_blocks.py from passive
recordings: an AIRBORNE stop (horizontal speed collapses while the player is still rising, i.e. not a landing) where
the staged collision shows no wall is an unseen blocker. It is emitted here as a static barrier (door-links
staticBarrier semantics, door_gates.crosses_door) spanning the collision opening it was recorded in.
Goal-scoped blockers (non-empty "goalIds") are emitted ONLY when req carries a matching goalId.
"""
import json,pathlib
_cache={}
def barriers(ROOT,req=None):
 p=pathlib.Path(ROOT).parent/'guides/field-blockers.json'
 if not p.exists():return []
 k=(str(p),p.stat().st_mtime_ns)
 if k not in _cache:
  d=json.loads(p.read_text(encoding='utf-8-sig'));out=[]
  for b in d.get('blockers',[]):
   if b.get('status','released')=='disabled':continue
   gids=frozenset(b.get('goalIds') or ())
   item=dict(id='fieldblock:%s:%s'%(b['map'],b['id']),map=b['map'],position=b['position'],yaw=b['yaw'],halfWidth=b['halfWidth'],
     halfDepth=b['halfDepth'],height=b['height'],openFlag='0',staticBarrier=True,state='closed',rule='NAV-FIELD-BLOCK-1',source=b.get('evidence'))
   out.append((gids,item))
  _cache.clear();_cache[k]=out
 gid=req.get('goalId') if isinstance(req,dict) else None
 return [item for gids,item in _cache[k] if not gids or (gid and gid in gids)]
