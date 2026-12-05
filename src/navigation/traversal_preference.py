"""Global route preference: physical eligibility is handled elsewhere."""
import math
# Extra effort measured in equivalent route metres; finite costs keep hard-only routes usable.
BASE_COST={'walk_gap':1.,'entrance':1.,'recorded_walk':0.,'step_jump':18.,'jump':28.,'mount_jump':32.,'drop':24.,'drop_move':20.,'spring':5.,'ladder':8.,'lift_a':5.,'lift_b':5.}
DIFFICULTY_COST={'narrow_wall':80.,'narrow_ledge':45.,'precision_jump':45.,'steep_drop':50.}
# Claude 2026-11-12 (user: springs are very fast, count less distance; 「按偏好，算三成」): travel length of a spirit spring, up or down
# (a drop marked protectedFall: the cushion of a spring), counts 0.3 of its metres. Preference only.
SPRING_TRAVEL_FACTOR=.3
def travel_factor(link):
 return SPRING_TRAVEL_FACTOR if link and (link.get('kind')=='spring' or (link.get('protectedFall') and link.get('kind') in ('drop','drop_move'))) else 1.
def _step_effort(kind,a,b):
 cost=BASE_COST.get(kind,0.)
 if kind in ('jump','step_jump','mount_jump'):
  cost+=min(24.,8.*max(0.,b[1]-a[1]))
 elif kind in ('drop','drop_move'):
  cost+=min(80.,2.*max(0.,a[1]-b[1]-2.)**2)
 return cost
def traversal_effort(link):
 if not link:return 0.
 pts=link.get('points');sks=link.get('segmentKinds')
 # Ticket 20261123-145204-e3ef9a6f: multi-segment NAV-SURF-1 links often wrap jump/drop_move inside outer kind='walk_gap'.
 # Group consecutive identical non-walk segmentKinds into one action run so hidden jumps/drops pay their real effort
 # without over-counting multi-sample drop traces.
 if pts and sks and len(sks)==len(pts)-1 and any(k not in ('walk_gap','entrance','recorded_walk') for k in sks):
  cost=0.;i=0
  while i<len(sks):
   k=sks[i]
   if k in ('walk_gap','entrance','recorded_walk'):i+=1;continue
   j=i+1
   while j<len(sks) and sks[j]==k:j+=1
   cost+=_step_effort(k,pts[i],pts[j]);i=j
 else:
  cost=_step_effort(link['kind'],link['from'],link['to'])
 # Reviewed/released means authorized, not easy: never waive effort for _preferred.
 return cost+max(DIFFICULTY_COST.get(link.get('difficulty'),0.),link.get('difficultyPenalty',0.))
