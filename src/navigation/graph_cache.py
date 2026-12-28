"""Versioned, data-only compiled navmesh graphs. No pickle or invented edges."""
import hashlib,json,pathlib,os,zipfile,ast
import numpy as np
from scipy.spatial import cKDTree
from planner_jobs import checkpoint
_DEPS=[pathlib.Path(__file__),pathlib.Path(__file__).with_name('route_server.py'),pathlib.Path(__file__).with_name('mesh_seams.py'),pathlib.Path(__file__).with_name('encounter_cost.py'),pathlib.Path(__file__).with_name('hierarchy.py'),pathlib.Path(__file__).with_name('entrance_overlaps.py')]
# Bind compiled graphs to the code actually imported by this worker. A long-
# running old worker must not label its output with an edited source-file hash.
def topology_code(path):
 if path.name!='route_server.py':return path.read_bytes()
 # Dispatch, hints and portal staging do not change a serialized native graph.
 # Bind to the actual Graph implementation and its geometry/frame helpers so
 # adding a new itinerary no longer discards every regional compiled graph.
 tree=ast.parse(path.read_text(encoding='utf8'))
 nodes=[n for n in tree.body if isinstance(n,(ast.ClassDef,ast.FunctionDef)) and n.name in ('Graph','normalize','closest_tri')]
 if len(nodes)!=3:raise ValueError('Incomplete native graph code signature')
 return ast.dump(ast.Module(body=nodes,type_ignores=[]),include_attributes=False).encode()
_CODE_SIGNATURE=[(p.name,hashlib.sha256(topology_code(p)).hexdigest()) for p in _DEPS]

class NativeMeshes(dict):
 def __init__(self,files):super().__init__(files);self.loaded={}
 def __getitem__(self,key):
  if key not in self.loaded:
   import slim_formats as _sf
   d=_sf.load_navmesh_doc(pathlib.Path(super().__getitem__(key)))
   self.loaded[key]={k:d[k] for k in ('map','vertices','sources','nativeUserEdges')}
  return self.loaded[key]

def location(root,key,transforms):
 data=[5,key,sorted((str(k),[float(x) for x in v]) for k,v in transforms.items()),_CODE_SIGNATURE]
 ident=hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
 return root/'compiled-graphs'/(ident+'.npz')

def ragged(rows):
 lengths=np.asarray([len(x) for x in rows],dtype=np.int32)
 return np.asarray([v for x in rows for v in x],dtype=np.int32),np.concatenate(([0],np.cumsum(lengths))).astype(np.int32)

def save(path,g):
 checkpoint()
 path.parent.mkdir(exist_ok=True)
 poly,pi=ragged(g.polys);adj,ai=ragged(g.adj)
 maps=list(dict.fromkeys(g.face_maps));mi={m:i for i,m in enumerate(maps)}
 meta=dict(maps=maps,nativeFiles=dict(g.native_meshes),staticEdges=g.static_edges,separated=list(g.separated_components),stitched=g.stitched,overlapStitched=g.overlap_stitched)
 pairs=list(g.portals)
 from hierarchy import Hierarchy
 h=getattr(g,'hierarchy',None)
 checkpoint()
 if h is None and len(g.polys)>512:h=Hierarchy(g);g.hierarchy=h
 hierarchy=dict(hLabels=np.asarray([],dtype=np.int32),hCenters=np.empty((0,3)),hBorders=np.empty((0,4),dtype=np.int32)) if h is None else dict(hLabels=h.labels,hCenters=h.centers,hBorders=np.asarray([(a,b,u,v) for (a,b),pairs in h.borders.items() for u,v in pairs],dtype=np.int32).reshape(-1,4))
 checkpoint()
 temp=path.with_suffix('.'+str(os.getpid())+'.tmp')
 try:
  with temp.open('wb') as f:
   np.savez(f,vertices=g.v,poly=poly,polyOffsets=pi,adj=adj,adjOffsets=ai,centers=g.centers,low=g.face_low,high=g.face_high,boundaries=np.asarray(g.boundaries,dtype=np.int32).reshape(-1,3),portalKeys=np.asarray(pairs,dtype=np.int32).reshape(-1,2),portalValues=np.asarray([g.portals[k] for k in pairs],dtype=np.float64).reshape(-1,3),components=g.component_labels,exposure=g.exposure,faceMaps=np.asarray([mi[m] for m in g.face_maps],dtype=np.int16),metadata=np.asarray(json.dumps(meta,separators=(',',':'))),**hierarchy)
  checkpoint()
  temp.replace(path)
 finally:
  if temp.exists():temp.unlink()

def load(path,graph_type):
 checkpoint()
 if not path.exists():return None
 try:
  with np.load(path,allow_pickle=False) as z:
   checkpoint()
   m=json.loads(str(z['metadata']));g=graph_type.__new__(graph_type)
   g.v=z['vertices'];po=z['polyOffsets'];ad=z['adjOffsets'];p=z['poly'];a=z['adj'];n=len(po)-1
   if len(ad)!=n+1 or po[0]!=0 or ad[0]!=0 or po[-1]!=len(p) or ad[-1]!=len(a) or np.any(np.diff(po)<3) or np.any(np.diff(ad)<0):return None
   if (len(p) and (p.min()<0 or p.max()>=len(g.v))) or (len(a) and (a.min()<0 or a.max()>=n)):return None
   g.polys=[p[po[i]:po[i+1]] for i in range(n)];g.adj=[a[ad[i]:ad[i+1]].tolist() for i in range(n)]
   g.centers=z['centers'];g.face_low=z['low'];g.face_high=z['high'];g.component_labels=z['components'];g.exposure=z['exposure']
   if g.centers.shape!=(n,3) or g.face_low.shape!=(n,3) or g.face_high.shape!=(n,3) or len(g.component_labels)!=n or len(g.exposure)!=n:return None
   g.boundaries=z['boundaries'].tolist();g.portals={(int(k[0]),int(k[1])):v for k,v in zip(z['portalKeys'],z['portalValues'])}
   g.face_maps=[m['maps'][int(i)] for i in z['faceMaps']]
   if len(g.face_maps)!=n:return None
   checkpoint()
   g.native_meshes=NativeMeshes(m['nativeFiles']);g.static_edges={int(k):[(int(v),link) for v,link in rows] for k,rows in m['staticEdges'].items()}
   g.separated_components={tuple(x) for x in m['separated']};g.stitched=m['stitched'];g.overlap_stitched=m['overlapStitched'];g.drop_links=0;g.smoothing_clearance=[];g.tree=cKDTree(g.centers)
   if len(z['hLabels']):
    checkpoint()
    from hierarchy import Hierarchy
    h=Hierarchy.__new__(Hierarchy);h.labels=z['hLabels'];h.centers=z['hCenters'];h.borders={};h.neighbors={};h.repairs={};h.abstracts={}
    if len(h.labels)!=n or h.labels.min()<0 or h.labels.max()>=len(h.centers):return None
    for bi,(a,b,u,v) in enumerate(z['hBorders']):
     if (bi&2047)==0:checkpoint()
     a,b,u,v=map(int,(a,b,u,v));h.borders.setdefault((a,b),[]).append((u,v));h.neighbors.setdefault(a,set()).add(b)
    g.hierarchy=h
   checkpoint()
   return g
 except (OSError,ValueError,KeyError,IndexError,TypeError,zipfile.BadZipFile):return None
