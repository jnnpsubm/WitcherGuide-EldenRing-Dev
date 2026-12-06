"""Read-only door state gates over authored door asset poses."""
import math
def crosses_door(a,b,door):
 if door.get('state')=='open':return False
 # Boss-arena seal records (arenaFaces) are not physical walls: Graph.route enforces them as a face set, and their
 # entry fog is a separate bossfog-entry door. Callers outside Graph.route (e.g. before_locked_gate) must skip them.
 if door.get('arenaFaces') is not None:return False
 min_y=float(door.get('minYOffset',-.5))
 radius=door['halfWidth']+max(door['height'],abs(min_y))+door.get('halfDepth',.25)+.5
 if any(min(a[i],b[i])>door['position'][i]+radius or max(a[i],b[i])<door['position'][i]-radius for i in (0,1,2)):return False
 c=door['position'];yaw=math.radians(door['yaw']);s=math.sin(yaw);co=math.cos(yaw)
 def local(p):
  x,y,z=[p[i]-c[i] for i in range(3)]
  x,z=co*x-s*z,s*x+co*z
  if door.get('rotation'):
   rx,_,rz=map(math.radians,door['rotation']);x,y=math.cos(rz)*x+math.sin(rz)*y,-math.sin(rz)*x+math.cos(rz)*y;y,z=math.cos(rx)*y+math.sin(rx)*z,-math.sin(rx)*y+math.cos(rx)*z
  return [x,y,z]
 depth=door.get('halfDepth',.25)
 a=local(a);b=local(b)
 # One-way boss entry fog: passing from the recorded outside side inward is the
 # real fog interaction; any other crossing (leaving the arena) stays blocked.
 pass_sign=door.get('passFromSign')
 # Only an outward crossing of the fog plane (arena side -> recorded outside side) is blocked. Segments that stay on
 # one side (e.g. navmesh portals/centres that lie inside the thin fog slab) do not pass through the fog.
 if pass_sign and not (a[2]*pass_sign<=0 and b[2]*pass_sign>0):return False
 low=[-door['halfWidth'],min_y,-depth];high=[door['halfWidth'],door['height'],depth];enter=0.;leave=1.
 for i in range(3):
  delta=b[i]-a[i]
  if abs(delta)<1e-9:
   if a[i]<low[i] or a[i]>high[i]:return False
  else:
   t0=(low[i]-a[i])/delta;t1=(high[i]-a[i])/delta
   enter=max(enter,min(t0,t1));leave=min(leave,max(t0,t1))
   if enter>leave:return False
 return True
