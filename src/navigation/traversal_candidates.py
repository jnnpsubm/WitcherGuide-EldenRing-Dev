"""Offline proposals only. These are NOT navigation edges or capability claims.

The broad geometric search envelope finds places worth checking. Publishing a
proposal requires a separate geometry/agent validation result in traversal-links.
This module never mutates a Graph and is not called by the runtime planner.
"""
import numpy as np
from scipy.spatial import cKDTree

def generate(graph,bounds=None):
 if not graph.boundaries:return []
 mids=np.array([(graph.v[a]+graph.v[b])/2 for _,a,b in graph.boundaries])
 tree=cKDTree(mids[:,[0,2]]);rows=[];seen=set()
 inside=lambda p:bounds is None or all(bounds['min'][i]<=p[i]<=bounds['max'][i] for i in range(3))
 for x,neighbors in enumerate(tree.query_ball_point(mids[:,[0,2]],3.0)):
  u=graph.boundaries[x][0];a=mids[x].copy()
  if not inside(a):continue
  outward=a-graph.centers[u];outward[1]=0;length=np.linalg.norm(outward)
  if length<.01:continue
  outward/=length;a-=outward*min(.3,length*.7)
  for y in neighbors:
   v=graph.boundaries[y][0]
   if graph.component_labels[u]==graph.component_labels[v] or (u,v) in seen:continue
   b=mids[y].copy()
   if not inside(b):continue
   inward=graph.centers[v]-b;inward[1]=0;length=np.linalg.norm(inward)
   if length<.01:continue
   inward/=length;b+=inward*min(.3,length*.7);delta=b-a;horizontal=np.linalg.norm(delta[[0,2]])
   if horizontal<.25 or delta@outward<.15 or delta@inward<.15:continue
   # Proposal classes describe geometry, not the player's actual limits.
   if abs(delta[1])<=.65 and horizontal<=1.1:kind='walk_gap'
   elif -2<=delta[1]<=1.2 and horizontal<=3.5:kind='jump'
   elif -15.5<=delta[1]<-.65 and horizontal<=3.5:kind='drop' if horizontal<=1.2 else 'drop_move'
   else:continue
   rows.append(dict(kind=kind,**{'from':a.tolist(),'to':b.tolist()},status='candidate',validation=dict(geometry='unknown',capability='unknown')));seen.add((u,v))
 return rows
