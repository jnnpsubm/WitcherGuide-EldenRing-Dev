"""Pull straight segments only through the chosen native polygon corridor.
No enlarged adjacency, proximity links, or traversal-capability inference.
"""
import math
import numpy as np
from door_gates import crosses_door

class Corridor(list):
 def __init__(self,items):
  super().__init__(items);self.low=np.asarray([r[-2] for r in items]);self.high=np.asarray([r[-1] for r in items])

def prepare_corridor(vertices,polygons,faces):
 out=[]
 for f in dict.fromkeys(faces):
  v=vertices[polygons[f]];xz=v[:,[0,2]];edges=np.roll(xz,-1,axis=0)-xz
  shifted=xz-xz[0];area=sum(shifted[i,0]*shifted[(i+1)%len(xz),1]-shifted[i,1]*shifted[(i+1)%len(xz),0] for i in range(len(xz)))
  if abs(area)<1e-9:continue
  normal=None
  for k in range(1,len(v)-1):
   n=np.cross(v[k]-v[0],v[k+1]-v[0])
   if abs(n[1])>1e-6:normal=n;break
  if normal is None or abs(normal[1])/np.linalg.norm(normal)<.35:continue
  out.append((xz,edges,1 if area>0 else -1,normal,v[0],xz.min(0),xz.max(0)))
 return Corridor(out)

def covered(a,b,corridor,doors=(),clearance=0.):
 if clearance>0:
  aa=np.asarray(a,dtype=float);bb=np.asarray(b,dtype=float);dx,dz=(bb-aa)[[0,2]];length=math.hypot(dx,dz)
  if length>1e-6:
   side=np.array([-dz/length*clearance,0.,dx/length*clearance])
   if not covered(aa+side,bb+side,corridor,doors) or not covered(aa-side,bb-side,corridor,doors):return False
 if any(crosses_door(a,b,d) for d in doors):return False
 a=np.asarray(a);b=np.asarray(b);delta=b-a;axz=a[[0,2]];dxz=delta[[0,2]];loxy=np.minimum(axz,b[[0,2]]);hixy=np.maximum(axz,b[[0,2]]);intervals=[]
 if not corridor:return False
 candidates=np.flatnonzero(np.all(corridor.high>=loxy-.00001,axis=1)&np.all(corridor.low<=hixy+.00001,axis=1))
 for index in candidates:
  xz,e,sign,n,base,low,high=corridor[index]
  rel=axz-xz;g0=sign*(e[:,0]*rel[:,1]-e[:,1]*rel[:,0]);gd=sign*(e[:,0]*dxz[1]-e[:,1]*dxz[0]);flat=np.abs(gd)<1e-10
  if np.any(g0[flat]<-1e-7):continue
  positive=gd>1e-10;negative=gd<-1e-10
  lo=max(0.,float(np.max((-1e-7-g0[positive])/gd[positive])) if np.any(positive) else 0.)
  hi=min(1.,float(np.min((-1e-7-g0[negative])/gd[negative])) if np.any(negative) else 1.)
  if lo>hi:continue
  valid=True
  for t in (lo,hi):
   p=a+delta*t;y=base[1]-(n[0]*(p[0]-base[0])+n[2]*(p[2]-base[2]))/n[1]
   if abs(y-p[1])>.08:valid=False;break
  if valid:intervals.append((lo,hi))
 end=0.
 for lo,hi in sorted(intervals):
  if lo>end+1e-6:break
  end=max(end,hi)
  if end>=1-1e-6:return True
 return False

def straighten(points,actions,vertices,polygons,faces,doors=(),clearance_zones=()):
 if len(points)<3:return points
 corridor=prepare_corridor(vertices,polygons,faces)
 protected={0,len(points)-1};locked=set()
 for i,p in enumerate(points):
  if any(math.dist(p,a[k])<.04 for a in actions for k in ('from','to')):protected.add(i)
 for i,(p,q) in enumerate(zip(points,points[1:])):
  if any(math.dist(p,a['from'])<.04 and math.dist(q,a['to'])<.04 for a in actions):locked.add(i)
 result=[points[0]];i=0
 while i<len(points)-1:
  if i in locked:j=i+1
  else:
   stop=min(next(p for p in sorted(protected) if p>i),i+32,len(points)-1);j=i+1
   # A bounded geometric lookahead avoids testing every far corner of a
   # winding stair corridor. Every accepted shortcut still gets full coverage.
   distance=stop-i
   offsets=sorted({distance,max(2,distance//2),max(2,distance//4),4,2},reverse=True)
   for offset in offsets:
    candidate=i+offset
    if candidate>stop or candidate<=i+1:continue
    a=np.asarray(points[i]);b=np.asarray(points[candidate]);low=np.minimum(a,b);high=np.maximum(a,b)
    clearance=max((z['radius'] for z in clearance_zones if np.all(high>=z['min']) and np.all(low<=z['max'])),default=0.)
    if math.dist(points[i],points[candidate])<=40 and covered(points[i],points[candidate],corridor,doors,clearance):j=candidate;break
  result.append(points[j]);i=j
 return result
