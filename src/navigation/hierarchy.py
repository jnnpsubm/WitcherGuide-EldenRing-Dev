"""Cluster/portal search, fine-mesh refinement and checked local corridor repair.

Abstraction selects a search corridor only. Every emitted edge still passes the
same native adjacency, directional-link, door and policy checks as full A*.
"""
import heapq,math
from planner_jobs import checkpoint
import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

class Hierarchy:
 def __init__(self,graph):
  cells=np.floor(graph.centers/np.array([32.,12.,32.])).astype(np.int32)
  keys=np.column_stack((cells,graph.component_labels))
  _,cells=np.unique(keys,axis=0,return_inverse=True)
  # A spatial cell may contain two rooms whose connection leaves that cell.
  # Split it into genuinely connected native subregions before abstraction.
  rows=np.repeat(np.arange(len(graph.polys)),[len(v) for v in graph.adj]);cols=np.asarray([v for vs in graph.adj for v in vs],dtype=np.int32)
  same=cells[rows]==cells[cols]
  native=csr_matrix((np.ones(int(same.sum()),dtype=np.uint8),(rows[same],cols[same])),shape=(len(graph.polys),len(graph.polys)))
  _,self.labels=connected_components(native,directed=True,connection='strong')
  n=int(self.labels.max())+1;self.centers=np.zeros((n,3));counts=np.bincount(self.labels)
  np.add.at(self.centers,self.labels,graph.centers);self.centers/=counts[:,None]
  self.borders={};self.neighbors={}
  for u,vs in enumerate(graph.adj):
   if u%1024==0:checkpoint()
   a=int(self.labels[u])
   for v in vs:
    b=int(self.labels[v])
    if a==b:continue
    self.borders.setdefault((a,b),[]).append((u,v))
    self.neighbors.setdefault(a,set()).add(b)
  self.repairs={};self.abstracts={}

 def corridor(self,src,dst,extra,static,edge_cost,signature):
  a,b=int(self.labels[src]),int(self.labels[dst]);adj=self.abstracts.get(signature)
  if adj is None:adj=self.build_abstract(extra,static,edge_cost);self.abstracts[signature]=adj
  if len(self.abstracts)>8:self.abstracts.pop(next(iter(self.abstracts)))
  q=[(0.,a)];cost={a:0.};parents={};seen=set()
  while q:
   checkpoint()
   _,u=heapq.heappop(q)
   if u in seen:continue
   seen.add(u)
   if u==b:break
   for v,w in adj.get(u,{}).items():
    nc=cost[u]+w
    if nc<cost.get(v,float('inf')):cost[v]=nc;parents[v]=u;heapq.heappush(q,(nc,v))
  if b not in seen:return None,len(seen)
  chain=[b]
  while chain[-1]!=a:chain.append(parents[chain[-1]])
  allowed=set(chain)
  for c in chain:allowed.update(self.neighbors.get(c,()))
  return allowed,len(seen)

 def build_abstract(self,extra,static,edge_cost):
  adj={}
  for (u,v),pairs in self.borders.items():
   checkpoint()
   best=float('inf')
   for x,y in pairs:
    cost=edge_cost(x,y,None)
    if cost is not None:best=min(best,cost)
   if math.isfinite(best):adj.setdefault(u,{})[v]=best+math.dist(self.centers[u],self.centers[v])
  for table in (static,extra):
   for x,links in table.items():
    u=int(self.labels[x])
    for y,link in links:
     v=int(self.labels[y]);cost=edge_cost(x,y,link)
     if u==v or cost is None:continue
     edges=adj.setdefault(u,{});edges[v]=min(edges.get(v,float('inf')),cost)
  return adj

 def remember(self,key,chain,used):
  if len(self.repairs)>=8:self.repairs.pop(next(iter(self.repairs)))
  self.repairs[key]=(tuple(chain),dict(used))

 def repair_corridor(self,key,src,centers):
  previous=self.repairs.get(key)
  if not previous:return None
  chain,used=previous
  dist=np.linalg.norm(centers[np.asarray(chain)]-centers[src],axis=1);i=int(np.argmin(dist))
  if dist[i]>35:return None
  join=min(len(chain)-1,i+12)
  if np.linalg.norm(centers[chain[join]]-centers[src])>60:join=i
  keep={int(self.labels[x]) for x in chain[max(0,i-8):join+1]};keep.add(int(self.labels[src]))
  expanded=set(keep)
  for c in keep:expanded.update(self.neighbors.get(c,()))
  return expanded,chain[join:],used
