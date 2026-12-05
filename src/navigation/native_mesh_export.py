"""Convert installed Havok navigation polygons to a local, versioned cache."""
import sys,os,json,pathlib,importlib,hashlib,time
import numpy as np
import soulstruct.havok.types.hk2018 as hk
# The upstream package ships these classes but omits several from its exports.
for f in pathlib.Path(hk.__file__).parent.rglob('*.py'):
 if f.name in ('__init__.py','core.py'):continue
 module=importlib.import_module('soulstruct.havok.types.hk2018.'+'.'.join(f.relative_to(pathlib.Path(hk.__file__).parent).with_suffix('').parts))
 if hasattr(module,f.stem):setattr(hk,f.stem,getattr(module,f.stem))
from soulstruct.havok.fromsoft.eldenring import NavmeshHKX
ROOT=pathlib.Path('outputs/elden-guide-lab/data/navmesh');ROOT.mkdir(parents=True,exist_ok=True)
def bake(mapid):
 directory=pathlib.Path('work/offline-nav-tools/raw')/mapid
 files=sorted(directory.glob('n*.hkx'));meshes=[];sources=[];native_setups=[]
 def collect_setups(f,obj):
  for variant in obj.root.namedVariants:
   if variant.className!='hkaiUserEdgeSetupArray':continue
   for index,e in enumerate(variant.variant.edgeSetups):
    box=lambda b:dict(transform=list(b.transform),halfExtents=list(b.halfExtents))
    native_setups.append(dict(file=f.name,index=index,obbA=box(e.obbA),obbB=box(e.obbB),userDataA=e.userDataA,userDataB=e.userDataB,costAtoB=e.costAtoB,costBtoA=e.costBtoA,worldUpA=list(e.worldUpA),worldUpB=list(e.worldUpB),direction=int(e.direction),space=int(e.space),forceAlign=e.forceAlign,status='semantics_unresolved'))
 for f in files:
  obj=NavmeshHKX.from_path(f);m=obj.get_variant(0,hk.hkaiNavMesh);collect_setups(f,obj)
  if len(m.faces):meshes.append((f,m))
 if not meshes:
  for f in sorted(directory.glob('q*.hkx')):
   obj=NavmeshHKX.from_path(f);m=obj.get_variant(0,hk.hkaiNavMesh);collect_setups(f,obj)
   if len(m.faces):meshes.append((f,m))
 vertices=[];polys=[];adj=[];portals=[];boundary=[];faceflags=[];native_user_edges=[];mesh_metadata=[]
 for f,m in meshes:
  vo=len(vertices);fo=len(polys);vertices.extend(m.vertices[:,:3].tolist());sources.append(dict(file=f.name,sha256=hashlib.sha256(f.read_bytes()).hexdigest()))
  mesh_metadata.append(dict(file=f.name,faceOffset=fo,erosionRadius=m.erosionRadius,flags=int(m.flags),streamingSetCount=len(m.streamingSets),edgeDataStriding=m.edgeDataStriding,edgeData=list(m.edgeData)))
  for i,face in enumerate(m.faces):
   edges=m.edges[face.startEdgeIndex:face.startEdgeIndex+face.numEdges]
   polys.append([vo+e.a for e in edges]);adj.append([]);portals.append([])
   faceflags.append(m.faceData[i*m.faceDataStriding:i*m.faceDataStriding+m.faceDataStriding])
   for index in range(face.startUserEdgeIndex,face.startUserEdgeIndex+face.numUserEdges):
    e=m.edges[index];o=m.edges[e.oppositeEdge] if 0<=e.oppositeEdge<len(m.edges) else None
    native_user_edges.append(dict(file=f.name,sourceFace=fo+i,sourceEdge=index,oppositeFaceRaw=e.oppositeFace,oppositeEdgeRaw=e.oppositeEdge,targetFace=fo+e.oppositeFace if 0<=e.oppositeFace<len(m.faces) else None,flags=int(e.flags),edgeData=list(m.edgeData[index*m.edgeDataStriding:(index+1)*m.edgeDataStriding]),fromEdge=[vo+e.a,vo+e.b],toEdge=[vo+o.a,vo+o.b] if o else None,status='semantics_unresolved'))
   for e in edges:
    if 0<=e.oppositeFace<len(m.faces):adj[-1].append(fo+e.oppositeFace);portals[-1].append([vo+e.a,vo+e.b])
    else:boundary.append([fo+i,vo+e.a,vo+e.b])
 data=dict(schema=1,nativeTopologySchema=1,map=mapid,source='Installed nvmhktbnd hkaiNavMesh polygons and original adjacency',sources=sources,vertices=vertices,polygons=polys,adjacency=adj,portals=portals,boundaries=boundary,faceData=faceflags,nativeUserEdges=native_user_edges,nativeUserEdgeSetups=native_setups,meshMetadata=mesh_metadata)
 out=ROOT/(mapid+'.json');tmp=out.with_suffix('.tmp');tmp.write_text(json.dumps(data,separators=(',',':')),encoding='utf8');tmp.replace(out)
 print(mapid,len(vertices),len(polys),flush=True)
if __name__=='__main__':
 for mid in sys.argv[1:]:
  try:bake(mid)
  except Exception as e:print('FAILED',mid,repr(e),file=sys.stderr)
