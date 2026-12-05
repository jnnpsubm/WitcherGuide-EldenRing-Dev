"""Join collinear overlapping baked boundary segments, never nearby gaps."""
import numpy as np
from scipy.spatial import cKDTree
from planner_jobs import checkpoint

def tile_seams(vertices,boundaries,face_maps):
 """Pair only coplanar boundary strips on opposite sides of one world tile.

 Native chunks can stop a few centimetres short of the nominal tile border.
 This never joins two surfaces within a tile, two floors, a point contact, or
 a jump. Retain full segment overlap and height checks at BOTH overlap ends.
 """
 groups={};result=[];seen=set()
 for face,x,y in boundaries:
  checkpoint()
  mid=face_maps[face]
  if not mid.startswith(('m60_','m61_')) or not mid.endswith('_00'):continue
  area,mx,mz,_=map(int,mid[1:].split('_'));a,b=vertices[x],vertices[y]
  for axis,tile,other in ((0,mx,mz),(2,mz,mx)):
   for direction in (-1,1):
    border=tile*256+direction*128
    if max(abs(a[axis]-border),abs(b[axis]-border))>.12:continue
    along=2 if axis==0 else 0
    if abs(a[along]-b[along])<.02:continue
    # Pair only the adjacent native tiles sharing this exact border.
    key=(area,axis,border,other);side=0 if direction==1 else 1
    groups.setdefault(key,[[],[]])[side].append((face,a,b,along))
 for sides in groups.values():
  checkpoint()
  for fa,a,b,along in sides[0]:
   for fb,c,d,_ in sides[1]:
    pair=(min(fa,fb),max(fa,fb))
    if pair in seen:continue
    lo=max(min(a[along],b[along]),min(c[along],d[along]));hi=min(max(a[along],b[along]),max(c[along],d[along]))
    if hi-lo<.02:continue
    def at(p,q,t):return p+(q-p)*(t-p[along])/(q[along]-p[along])
    qa,qb=at(a,b,lo),at(a,b,hi);qc,qd=at(c,d,lo),at(c,d,hi)
    if max(abs(qa[1]-qc[1]),abs(qb[1]-qd[1]))>.03:continue
    # Both source edges must describe the same walking slope, not a ledge.
    if max(abs(qb[1]-qa[1]),abs(qd[1]-qc[1]))>1.0*(hi-lo):continue
    result.append((fa,fb,(qa+qb+qc+qd)/4));seen.add(pair)
 return result

def overlapping_seams(vertices,boundaries):
 groups={};seen=set();result=[]
 for face,x,y in boundaries:
  checkpoint()
  a,b=vertices[x],vertices[y];u=b-a;length=np.linalg.norm(u)
  if length<.005:continue
  u=u/length
  if u[np.argmax(np.abs(u))]<0:u=-u
  origin=a-u*(a@u)
  key=tuple(np.round(u*1000).astype(int))+tuple(np.round(origin*50).astype(int))
  for other,oa,ob in groups.get(key,[]):
   if face==other or (min(face,other),max(face,other)) in seen:continue
   if max(np.linalg.norm(np.cross(oa-a,u)),np.linalg.norm(np.cross(ob-a,u)))>.002:continue
   low=max(min(a@u,b@u),min(oa@u,ob@u));high=min(max(a@u,b@u),max(oa@u,ob@u))
   if high-low<.005:continue
   result.append((face,other,origin+u*(low+high)/2));seen.add((min(face,other),max(face,other)))
  groups.setdefault(key,[]).append((face,a,b))
 # Identical seams from separate mesh chunks can differ by fractions of a
 # millimetre, putting their line origins in different quantization buckets.
 # Pair incident edges at near-identical vertices, then repeat the full 3-D
 # collinearity/positive-overlap test. Point contacts and real gaps still fail.
 incident={}
 for index,(_,a,b) in enumerate(boundaries):
  incident.setdefault(a,[]).append(index);incident.setdefault(b,[]).append(index)
 ids=list(incident)
 if ids:
  pairs=cKDTree(vertices[ids]).query_pairs(.002,output_type='ndarray')
  checked=set()
  for x,y in pairs:
   checkpoint()
   for i in incident[ids[x]]:
    for j in incident[ids[y]]:
     key=(min(i,j),max(i,j))
     if i==j or key in checked:continue
     checked.add(key);face,ai,bi=boundaries[i];other,aj,bj=boundaries[j]
     if face==other or (min(face,other),max(face,other)) in seen:continue
     a,b,oa,ob=vertices[ai],vertices[bi],vertices[aj],vertices[bj];u=b-a;length=np.linalg.norm(u)
     if length<.005:continue
     u=u/length
     if max(np.linalg.norm(np.cross(oa-a,u)),np.linalg.norm(np.cross(ob-a,u)))>.002:continue
     low=max(0.,min((oa-a)@u,(ob-a)@u));high=min(length,max((oa-a)@u,(ob-a)@u))
     if high-low<.005:continue
     result.append((face,other,a+u*(low+high)/2));seen.add((min(face,other),max(face,other)))
 return result
