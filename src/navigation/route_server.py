"""Local-only polygon A*. Reads project cache, never opens game memory."""
import sys,json,pathlib,heapq,time,math,re
# Embedded Python's isolated ._pth omits the script directory. Bootstrap before
# importing sibling modules, not only after reaching the __main__ loop.
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent))
import numpy as np
from scipy.spatial import cKDTree
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components
from native_topology import validate_native_reference
from mesh_seams import overlapping_seams,tile_seams
from door_gates import crosses_door
from door_operations import before_locked_gate
from tactical_routes import route_tactically
from encounter_cost import static_exposure
from tower_lift import route_tower_lift
from ground_corridor import straighten
from traversal_preference import traversal_effort,travel_factor
from graph_cache import NativeMeshes,location as graph_location,load as load_graph,save as save_graph
from planner_jobs import checkpoint
from graph_build import build_graph
from marker_hints import handoff_instruction
ROOT=pathlib.Path(__file__).resolve().parents[1]/'data/navmesh'
# MSB ConnectCollision h010000/h010300 connects these streamed blocks.
# Their native XYZ coordinate frames are identical; keep output in the player's block.
# Maps streamed in one shared coordinate frame (planned as one graph). m10/m34_10: Stormveil <-> Divine Tower of Limgrave bridge,
# the passive recorder shows identical XYZ across the stream switch (2026-10-20 10:37:31 and 10:38:48, user feedback 18:38).
SHARED_FRAMES=(('m12_02_00_00','m12_07_00_00'),('m10_00_00_00','m34_10_00_00'),('m11_00_00_00','m35_00_00_00','m34_14_00_00'),('m21_00_00_00','m21_01_00_00','m21_02_00_00'))  # m21_00/m21_01 (+ m21_02 Claude 2026-11-08, 紫雨 p13.a: same map points) (Claude 2026-11-06, 紫雨 p12): one frame (map points u = x + 5298.25 for both; the rampart lift lift:21001515 of m21_00 tops out 1.28 m from the m21_01 mesh)
  # m11_00/m35_00/m34_14: WorldMapLegacyConvParam identity rows (Claude 2026-10-29, ticket 20261029-223313; m34_14 2026-10-30, ticket 20261030-111522)
# Claude 2026-11-01 (ticket 20261101-211027): the Ashen Capital m11_05 has the same identity frame as the sewers m35_00 (the slot-3 fall
# through the well 13:09:46Z crosses m11_05 -> m35_00 with continuous coordinates), but it is a variant of m11_00 and must never be loaded
# with it. These pairs are one frame and are loaded together only for a plan that crosses between them (start map != target map).
CROSS_ONLY_FRAMES=(('m11_05_00_00','m35_00_00_00'),('m11_05_00_00','m34_14_00_00'))   # m34_14: Claude 2026-11-02 fix_ashen_east_frame.py
_SIOFRA_PAIRS={(x,y) for g in SHARED_FRAMES+CROSS_ONLY_FRAMES for x in g for y in g}
_BOX_PAIRS={(x,y) for g in SHARED_FRAMES for x in g for y in g}
def same_siofra_frame(a,b):return (a,b) in _SIOFRA_PAIRS
# Claude 2026-11-06 (紫雨 p12, 保藏库（一楼） 72111): the grace stands where m21_00 and m21_01 meet, and a player at it in the m21_00 frame was
# sent to warp to it; an arrival box of one map holds the same place in every map of its SHARED_FRAMES group (one coordinate frame)
def in_box_frame(world,box_map):return world==box_map or (world,box_map) in _BOX_PAIRS
_JSON_CACHE={}
def _json_cached(path,encoding='utf-8-sig'):
 st=path.stat();k=(str(path.resolve()),st.st_mtime_ns,st.st_size)
 if k not in _JSON_CACHE:
  if len(_JSON_CACHE)>64:_JSON_CACHE.clear()
  _JSON_CACHE[k]=json.loads(path.read_text(encoding=encoding))
 return _JSON_CACHE[k]
# Claude 2026-11-06 (紫雨 p12: from the m21_00 side the storehouse floor patches of m21_01 were not loaded, 72111 -> 21017020
# endpoint_off_navmesh): the groups listed here also load the source-reviewed patches of every map of the group, not only the native
# meshes; tried on this one pair first (CLAUDE.md 5), the older groups keep their per-map patches
SHARED_PATCH_FRAMES=(('m21_00_00_00','m21_01_00_00','m21_02_00_00'),)

def on_authored_beam(p,t):
 if t.get('surfaceKind') not in ('stone_beam','tree_roots') or t.get('kind')!='walk_gap':return False
 if t.get('points'):
  return any(on_authored_beam(p,dict(t,points=None,anchor=a,landing=b)) for a,b in zip(t['points'],t['points'][1:]))
 a=np.asarray(t['anchor']);b=np.asarray(t['landing']);d=b-a;den=float(d@d)
 if den<.01:return False
 f=float((np.asarray(p)-a)@d/den)
 return -.05<=f<=1.05 and np.linalg.norm(np.asarray(p)-(a+np.clip(f,0,1)*d))<=1.0

def terminal_trace(t,start,reverse=False):
 points=list(t.get('points') or [t['anchor'],t['landing']])
 if reverse:points.reverse()
 if not on_authored_beam(start,t):return [start.tolist()]+points
 choices=[]
 for i,(a,b) in enumerate(zip(points,points[1:])):
  a=np.asarray(a);d=np.asarray(b)-a;f=float(np.clip((start-a)@d/max(float(d@d),1e-9),0,1));q=a+f*d
  choices.append((float(np.linalg.norm(start-q)),i,q.tolist()))
 _,i,q=min(choices)
 return [start.tolist(),q]+points[i+1:]

def terminal_limit(t):
 # Named, collision-audited drop terminals (e.g. roof edge -> off-navmesh wall top): long vertical, short horizontal.
 if t.get('kind') in ('drop','drop_move') and t.get('dropReviewed') and abs(t['anchor'][1]-t['landing'][1])<=12 and math.dist(t['anchor'][::2],t['landing'][::2])<=4:return 12.
 # Claude 2026-10-28 (ticket 20261024-201944): 'field_walk' = a terminal traced from the user's own recorder walk; accepted only with
 # fieldVerified and the same evidence/segment rules below.
 if t.get('surfaceKind')=='field_walk' and not t.get('fieldVerified'):return 4.
 if t.get('surfaceKind') not in ('stone_beam','tree_roots','field_walk') or t['kind']!='walk_gap':return 4.
 p=t.get('points');e=t.get('geometryEvidence',{})
 if p and (len(t.get('segmentKinds',[t['kind']]*(len(p)-1)))!=len(p)-1 or any(k not in ('walk_gap','jump','step_jump','drop_move','drop') for k in t.get('segmentKinds',[]))):return 4.
 if p and e.get('sha256') and e.get('source') and len(p)>=2 and math.dist(p[0],t['anchor'])<.01 and math.dist(p[-1],t['landing'])<.01 and all(len(v)==3 and all(math.isfinite(x) for x in v) for v in p) and all(math.dist(a,b)<=6 and abs(a[1]-b[1])<=1.2 for a,b in zip(p,p[1:])):return 30.
 return 8. if abs(t['anchor'][1]-t['landing'][1])<.6 else 4.

def terminal_actions(t,trace,reverse=False):
 points=t.get('points') or [t['anchor'],t['landing']];kinds=t.get('segmentKinds',[t['kind']]*(len(points)-1));out=[]
 for a,b in zip(trace,trace[1:]):
  if math.dist(a,b)<.01:continue
  kind=t['returnKind'] if reverse else t['kind']
  for i,(p,q) in enumerate(zip(points,points[1:])):
   if math.dist(a,p if not reverse else q)<.04 and math.dist(b,q if not reverse else p)<.04:
    kind=kinds[i];break
  out.append(dict(id=t['id']+(':return' if reverse else ''),kind=kind,**{'from':a,'to':b}))
 return out

def terminal_exit_anchor(t):
 return t.get('exitAnchor') or t['anchor']

def terminal_exit_trace(t,start):
 if not t.get('exitPoints'):return terminal_trace(t,start,True)
 points=list(t['exitPoints'])
 choices=[]
 for i,(a,b) in enumerate(zip(points,points[1:])):
  a=np.asarray(a);d=np.asarray(b)-a;f=float(np.clip((start-a)@d/max(float(d@d),1e-9),0,1));q=a+f*d
  choices.append((float(np.linalg.norm(start-q)),i,q.tolist()))
 _,i,q=min(choices)
 return [start.tolist(),q]+points[i+1:]

def terminal_exit_actions(t,trace):
 if not t.get('exitPoints'):return terminal_actions(t,trace,True)
 points=list(t['exitPoints']);kinds=t.get('exitSegmentKinds',[t.get('returnKind',t['kind'])]*(len(points)-1));out=[]
 for a,b in zip(trace,trace[1:]):
  if math.dist(a,b)<.01:continue
  kind=t.get('returnKind',t['kind'])
  for i,(p,q) in enumerate(zip(points,points[1:])):
   if math.dist(a,p)<.04 and math.dist(b,q)<.04:
    kind=kinds[i];break
  out.append(dict(id=t['id']+':exit',kind=kind,**{'from':a,'to':b}))
 return out

def normalize(mid,p):
 p=np.array(p,dtype=float)
 if mid.startswith(('m60_','m61_')):
  a,x,z,l=map(int,mid[1:].split('_'));l=(l&15) if l>=16 else l;
  if l not in (0,1,2):raise ValueError('Unsupported outdoor map scale')
  scale=2**l;p+=np.array([(x+.5)*scale*256-128,0,(z+.5)*scale*256-128]);return f'm{a}_00_00_00',p
 return mid,p
def closest_tri(p,a,b,c):
 # Closest point on a triangle, including its edges; never flatten Y/floors.
 ab=b-a;ac=c-a;ap=p-a;d1=ab@ap;d2=ac@ap
 if d1<=0 and d2<=0:return a
 bp=p-b;d3=ab@bp;d4=ac@bp
 if d3>=0 and d4<=d3:return b
 vc=d1*d4-d3*d2
 if vc<=0 and d1>=0 and d3<=0:return a+(d1/(d1-d3))*ab
 cp=p-c;d5=ab@cp;d6=ac@cp
 if d6>=0 and d5<=d6:return c
 vb=d5*d2-d1*d6
 if vb<=0 and d2>=0 and d6<=0:return a+(d2/(d2-d6))*ac
 va=d3*d6-d5*d4
 if va<=0 and d4-d3>=0 and d5-d6>=0:return b+((d4-d3)/((d4-d3)+(d5-d6)))*(c-b)
 denom=va+vb+vc
 if abs(denom)<1e-12:return a
 return a+ab*(vb/denom)+ac*(vc/denom)
_CAP_CACHE={}
def _capability_links(path):
 key=(str(path),path.stat().st_mtime_ns)
 if key not in _CAP_CACHE:_CAP_CACHE.clear();_CAP_CACHE[key]=json.loads(path.read_text(encoding='utf8')).get('links',[])
 return _CAP_CACHE[key]
def capability_collision_ready(link):
 # Unknown geometry cannot authorize a new traversal. Existing clear checks
 # remain usable; a later explicit blocked audit always wins.
 audit=link.get('collisionAudit') or {}
 if audit.get('state')=='blocked':return False
 return link.get('collisionCheck')=='clear' or (audit.get('source')=='hkx' and audit.get('state')=='clear' and bool(audit.get('trace')))
class Graph:
 def __init__(self,files,transforms=None):
  verts=[];self.polys=[];self.adj=[];bounds=[];self.portals={};self.face_maps=[];self.static_edges={};self.native_meshes=NativeMeshes({});supplemental=set();supplemental_groups=[]
  for file in files:
   checkpoint()
   import slim_formats as _sf;d=_sf.load_navmesh_doc(file);vo=len(verts);fo=len(self.polys);v=np.asarray(d['vertices'],dtype=float)
   if d.get('nativeUserEdges'):self.native_meshes[d['map']]=str(file.resolve())
   if len(v)==0:continue
   if d.get('evidence',{}).get('scope') in ('walkthrough_identified_stationary_collectible_floor','video_observed_structure_floor'):
    group=set(range(fo,fo+len(d['polygons'])));supplemental.update(group);supplemental_groups.append(group)
   _,offset=normalize(d['map'],[0,0,0]);offset=(transforms or {}).get(d['map'],offset);v+=offset;verts.extend(v)
   self.polys.extend([[n+vo for n in poly] for poly in d['polygons']])
   self.face_maps.extend([d['map']]*len(d['polygons']))
   for i,neighbors in enumerate(d['adjacency']):
    if i%1024==0:checkpoint()
    self.adj.append([n+fo for n in neighbors])
    for n,portal in zip(neighbors,d['portals'][i]):self.portals[fo+i,fo+n]=np.mean(v[portal],axis=0)
   bounds.extend((i+fo,a+vo,b+vo) for i,a,b in d['boundaries'])
  self.v=np.asarray(verts);self.centers=np.asarray([self.v[p].mean(axis=0) for p in self.polys]);self.tree=cKDTree(self.centers)
  self.face_low=np.asarray([self.v[p].min(axis=0) for p in self.polys]);self.face_high=np.asarray([self.v[p].max(axis=0) for p in self.polys])
  self.boundaries=bounds;self.drop_links=0
  # Stitch only coincident 3D boundary edges, never nearby floors or map icons.
  seams={};self.stitched=0
  for face,a,b in bounds:
   checkpoint()
   pa=tuple(np.round(self.v[a]*50).astype(int));pb=tuple(np.round(self.v[b]*50).astype(int));key=tuple(sorted((pa,pb)))
   for other in seams.get(key,[]):
    if face==other:continue
    self.adj[face].append(other);self.adj[other].append(face);mid=(self.v[a]+self.v[b])/2;self.portals[face,other]=mid;self.portals[other,face]=mid;self.stitched+=1
   seams.setdefault(key,[]).append(face)
  # Mesh chunks can subdivide the very same boundary differently. Shared
  # segments remain walking portals; they are not inferred jump/gap actions.
  self.overlap_stitched=0
  for face,other,mid in overlapping_seams(self.v,bounds):
   if other in self.adj[face]:continue
   self.adj[face].append(other);self.adj[other].append(face)
   self.portals[face,other]=mid;self.portals[other,face]=mid;self.overlap_stitched+=1
  self.tile_stitched=0
  for face,other,mid in tile_seams(self.v,bounds,self.face_maps):
   if other in self.adj[face]:continue
   self.adj[face].append(other);self.adj[other].append(face);self.portals[face,other]=mid;self.portals[other,face]=mid;self.tile_stitched+=1
  # A reviewed floor patch may overlap native floor but have different
  # tessellation. Join only the SAME horizontal location and height; this
  # cannot span a gap, connect through a wall, or create a jump/drop.
  if supplemental and len(supplemental)<len(self.polys): # Claude 2026-10-31: a patch-only map (m34_15) has no native face to join
   same_support_frame=lambda a,b:a==b or a.startswith(('m60_','m61_')) and b.startswith(a[:4])
   native_ids=[i for i in range(len(self.polys)) if i not in supplemental];native_tree=cKDTree(self.centers[native_ids]);joined=set()
   for face,a,b in bounds:
    checkpoint()
    if face not in supplemental:continue
    p=(self.v[a]+self.v[b])/2;_,near=native_tree.query(p,k=min(32,len(native_ids)))
    for ni in np.atleast_1d(near):
     other=native_ids[ni]
     if (face,other) in joined or not same_support_frame(self.face_maps[face],self.face_maps[other]):continue
     poly=self.v[self.polys[other]]
     for k in range(1,len(poly)-1):
      q=closest_tri(p,poly[0],poly[k],poly[k+1])
      if math.hypot(q[0]-p[0],q[2]-p[2])<.005 and abs(q[1]-p[1])<.10:
       self.adj[face].append(other);self.adj[other].append(face);self.portals[face,other]=self.portals[other,face]=(p+q)/2;joined.add((face,other));break
  # Two separately clipped, reviewed patches can cover the same physical
  # surface. Join only coincident support, using other patches' tessellation.
  # No nearby-gap connection or new player capability is inferred.
  for group in supplemental_groups:
   others=list(supplemental-group)
   if not others:continue
   tree=cKDTree(self.centers[others])
   for face,a,b in bounds:
    checkpoint()
    if face not in group:continue
    p=(self.v[a]+self.v[b])/2;_,near=tree.query(p,k=min(16,len(others)))
    for ni in np.atleast_1d(near):
     other=others[ni]
     if other in self.adj[face] or not same_support_frame(self.face_maps[face],self.face_maps[other]):continue
     poly=self.v[self.polys[other]]
     if any(math.hypot((q:=closest_tri(p,poly[0],poly[k],poly[k+1]))[0]-p[0],q[2]-p[2])<.005 and abs(q[1]-p[1])<.03 for k in range(1,len(poly)-1)):
      self.adj[face].append(other);self.adj[other].append(face);self.portals[face,other]=self.portals[other,face]=(p+q)/2
  rows=[];cols=[]
  for i,ns in enumerate(self.adj):
   for j in ns:rows.append(i);cols.append(j)
  _,self.component_labels=connected_components(csr_matrix((np.ones(len(rows)),(rows,cols)),shape=(len(self.polys),len(self.polys))),directed=False)
  self.separated_components=set()
  self.exposure=np.zeros(len(self.polys))
  self.smoothing_clearance=[]
 def separate_surfaces(self,rules):
  """Authored wall separations override proximity-generated links, for every goal.

  Seeds identify native connected surfaces, not a particular failed jump. This
  prevents replanning through the next edge of the same wall. Real registered
  mechanisms/entrances remain separate from automatically invented gap links.
  """
  for rule in rules:
   a=self.nearest(np.asarray(rule['a']),horizontal=.2,vertical=.2)
   b=self.nearest(np.asarray(rule['b']),horizontal=.2,vertical=.2)
   if not a or not b:raise ValueError('Wall separation seed outside mesh: '+rule['id'])
   x=int(self.component_labels[a[1]]);y=int(self.component_labels[b[1]])
   if x==y:raise ValueError('Wall separation no longer identifies distinct surfaces: '+rule['id'])
   self.separated_components.update(((x,y),(y,x)))
  for u,links in self.static_edges.items():
   self.static_edges[u]=[(v,l) for v,l in links if (int(self.component_labels[u]),int(self.component_labels[v])) not in self.separated_components or l['kind'] not in ('walk_gap','jump','drop','drop_move')]
 def outward_cos(self,p,comp,d):
  # Outward direction of a mesh-piece boundary point: from the mean centre of ALL faces of that piece touching the point
  # (a single nearest face is a poor proxy at corners). Returns cos(angle) between outward and d (horizontal).
  p=np.asarray(p,float);ids=[i for i in self.tree.query_ball_point(p,4.0) if int(self.component_labels[i])==comp and np.min(np.linalg.norm(self.v[self.polys[i]]-p,axis=1))<.06]
  if not ids:return 1.0
  o=(p-self.centers[ids].mean(axis=0))[[0,2]];n=float(np.linalg.norm(o))*float(np.linalg.norm(d))
  return 1.0 if n<1e-9 else float(o@d)/n
 def near35(self,p):
  snap=self.__dict__.setdefault('_snap35',{});k=tuple(round(float(v),3) for v in p)
  if k not in snap:snap[k]=self.nearest(np.asarray(p,float),horizontal=.35,vertical=.35)
  return snap[k]
 def nearest(self,p,allowed=None,horizontal=1.5,vertical=2.2):
  _,ids=self.tree.query(p,k=min(256 if allowed else 64,len(self.polys)));best=None
  for i in np.atleast_1d(ids):
   if allowed and not allowed(self.face_maps[i]):continue
   poly=self.v[self.polys[i]]
   for k in range(1,len(poly)-1):
    q=closest_tri(p,poly[0],poly[k],poly[k+1]);delta=q-p
    # Limited horizontal snap. A point behind a wall is not a replacement goal.
    if math.hypot(delta[0],delta[2])>horizontal or abs(delta[1])>vertical:continue
    score=float(delta@delta)
    if best is None or score<best[0]:best=(score,int(i),q)
  return best
 def connect_entrance(self,mid,p):
  from entrance_overlaps import connect
  connect(self,mid,p)
  a=self.nearest(p,lambda m:m.startswith(('m60_','m61_')),horizontal=6,vertical=1.25)
  b=self.nearest(p,lambda m:m==mid)
  if not a or not b or abs(a[2][1]-b[2][1])>1.25:return
  for x,y in [(a,b),(b,a)]:
   link=dict(kind='entrance',**{'from':x[2].tolist(),'to':y[2].tolist()})
   self.static_edges.setdefault(x[1],[]).append((y[1],link))
 def connect_recorded(self,world):
  expected=json.loads((ROOT/'source-manifest.json').read_text(encoding='utf8'))['exeHash'].lower()
  for file in (ROOT/'verified-links').glob('*.json'):
   d=json.loads(file.read_text(encoding='utf8'));p=d.get('points',[])
   if d.get('exeHash','').lower()!=expected or d.get('map')!=world or len(p)<2:continue
   # Retain forward walking only; never infer traversal actions or reverse
   # traversability or manufacture an elevator/jump from a recorded vertical gap.
   if any(abs(b[1]-a[1])>.65 for a,b in zip(p,p[1:])):continue
   a=self.nearest(np.asarray(p[0]));b=self.nearest(np.asarray(p[-1]))
   if not a or not b:continue
   self.static_edges.setdefault(a[1],[]).append((b[1],dict(kind='recorded_walk',points=p,**{'from':p[0],'to':p[-1]})))
 def route(self,start,target,transitions=(),blocked=(),blocked_transitions=(),bounds=None,policy=None,doors=()):
  partial_meters=None
  # Remove legacy request state if this graph survived a prior failed search.
  self.__dict__.pop('_partial',None);self.__dict__.pop('_target_snapped',None)
  a=self.nearest(start);b=self.nearest(target)
  # Claude 2026-10-20 (user 16:48): a request taken mid-jump/fall or on a prop (player 4 m above the floor) failed as
  # endpoint_off_navmesh and the guide stayed dead until the next replan. The START only may snap to the walkable surface
  # below/near the player (3 m around, 8 m down); the target keeps the strict snap.
  if a is None:a=self.nearest(np.asarray(start,float)-[0,2.0,0],horizontal=3.0,vertical=6.0)
  if a is None or b is None:return dict(state='endpoint_off_navmesh',points=[])
  src,dst=a[1],b[1];extra={};blocked_faces=set()
  arenas=[d for d in doors if d.get('arenaFaces')];doors=[d for d in doors if not d.get('arenaFaces')]
  arena_sets=[]
  for ar in arenas:
   key=(ar['id'],len(ar['arenaFaces']),tuple(np.round(ar['entryDoor']['position'],2)))
   cache=self.__dict__.setdefault('_arena_cache',{})
   if key not in cache:
    ids=set()
    for c in ar['arenaFaces']:
     h=self.nearest(np.asarray(c),horizontal=.6,vertical=.8)
     if h:ids.add(h[1])
    cache[key]=ids
   arena_sets.append((cache[key],ar['entryDoor']))
  if any(crosses_door(b[2],target,d) for d in doors):return dict(state='target_across_closed_door',points=[])
  inside=lambda p:bounds is None or all(bounds["min"][i]<=p[i]<=bounds["max"][i] for i in range(3))
  if not inside(start) or not inside(target):return dict(state="outside_selected_corridor",points=[])
  for p in blocked:
   hit=self.nearest(np.asarray(p))
   if hit and hit[1] not in (src,dst):blocked_faces.add(hit[1])
  # 17:02 perf: endpoint->face lookups are memoised per graph (same transitions are re-snapped on every route call).
  snap=self.__dict__.setdefault('_snap35',{})
  def near35(p):
   k=tuple(round(float(v),3) for v in p)
   if k not in snap:snap[k]=self.nearest(np.asarray(p),horizontal=.35,vertical=.35)
   return snap[k]
  for link in transitions:
   x=near35(link['from']);y=near35(link['to'])
   if x and y:extra.setdefault(x[1],[]).append((y[1],link))
  # Reject disconnected components before expanding tens of thousands of faces.
  # Include all registered links here (even ones later rejected by gates/policy):
  # this is a conservative impossibility check, never permission to traverse.
  cs,ct=int(self.component_labels[src]),int(self.component_labels[dst])
  if cs!=ct:
   component_edges={}
   for edges in (self.static_edges,extra):
    for u,neighbors in edges.items():
     for v,_ in neighbors:component_edges.setdefault(int(self.component_labels[u]),set()).add(int(self.component_labels[v]))
   seen={cs};pending=[cs]
   while pending:
    checkpoint()
    for v in component_edges.get(pending.pop(),()):
     if v not in seen:seen.add(v);pending.append(v)
   if ct not in seen:
    # A nearby disconnected patch is still disconnected. Only the explicit
    # partial-route fallback may stop on a different surface, with the remainder
    # reported and never drawn as a connecting segment.
    if not PARTIAL_ROUTES:return dict(state='navmesh_disconnected',points=[],expanded=0,componentPrecheck=True)
    tp=np.asarray(target,dtype=float);dh=np.linalg.norm(self.centers[:,[0,2]]-tp[[0,2]],axis=1);dv=np.abs(self.centers[:,1]-tp[1])
    permitted=np.ones(len(self.centers),dtype=bool) if bounds is None else np.all((self.centers>=np.asarray(bounds['min']))&(self.centers<=np.asarray(bounds['max'])),axis=1)
    cand=[i for i in np.where((dh<=TARGET_SNAP_H)&(dv<=TARGET_SNAP_V)&permitted)[0] if int(self.component_labels[i]) in seen]
    if cand:dst=int(min(cand,key=lambda i:dh[i]))
    else:
     reach=np.isin(self.component_labels,list(seen))&permitted;d3=np.linalg.norm((self.centers-tp)*[1,2,1],axis=1);d3[~reach]=np.inf
     k=int(np.argmin(d3))
     if not np.isfinite(d3[k]):return dict(state='navmesh_disconnected',points=[],expanded=0,componentPrecheck=True)
     dst=k
    ct=int(self.component_labels[dst]);target=np.array(self.centers[dst],dtype=float)
    partial_meters=round(float(np.linalg.norm(target-tp)),1);b=(0.0,dst,target.copy())
  # Native center/portal segments lie inside their two convex polygons. Index
  # potentially intersecting door volumes once, not every world door per edge.
  face_doors={}
  for d in doors:
   radius=d['halfWidth']+d['height']+d.get('halfDepth',.25)+.5;c=np.asarray(d['position'])
   ids=np.flatnonzero(np.all(self.face_high>=c-radius,axis=1)&np.all(self.face_low<=c+radius,axis=1))
   for i in ids:face_doors.setdefault(int(i),[]).append(d)
  def edge_cost(u,v,link):
   for faces,entry in arena_sets:
    # Boss alive + entry fog present: the arena is enterable only through its entry fog.
    if v in faces and u not in faces:
     seg=[a[2] if u==src else self.centers[u],*(link.get('points',[link['from'],link['to']]) if link else [self.portals[u,v]]),b[2] if v==dst else self.centers[v]]
     if not any(crosses_door(p,q,entry) for p,q in zip(seg,seg[1:])):return None
   nearby_doors=doors if link else face_doors.get(u,[])+face_doors.get(v,[])
   # Claude 2026-10-20 (user 21:33): a lift's own shaft barrier (door-links 'liftshaft:<map>:<platform>:*') keeps walkers out of the open
   # shaft; the ride itself goes through it. Exempt only that lift's barriers for that lift's ride.
   if link and link.get('kind') in ('lift_a','lift_b') and link.get('id'):
    _pid=str(link['id']).split(':')[1] if str(link['id']).startswith('lift:') else None
    if _pid:nearby_doors=[d for d in nearby_doors if not (str(d.get('id','')).startswith('liftshaft:') and str(d.get('id','')).split(':')[2:3]==[_pid])]
   if nearby_doors:
    # A door can split an otherwise convex nav polygon. Its centroid may lie
    # behind the closed leaf even when the interaction point is in front.
    # Attach endpoints using their actual supported positions; all connecting
    # segments still pass the same physical door-intersection test.
    segment=[a[2] if u==src else self.centers[u],*(link.get('points',[link['from'],link['to']]) if link else [self.portals[u,v]]),b[2] if v==dst else self.centers[v]]
    if any(crosses_door(p,q,d) for p,q in zip(segment,segment[1:]) for d in nearby_doors):return None
   if link and policy:
    kind=link['kind']
    if kind=='recorded_walk':kind='drop' if any(a[1]-b[1]>.65 for a,b in zip(link['points'],link['points'][1:])) else 'walk_gap'
    if kind not in policy['allowedTransitions']:return None
    if kind in ('drop','drop_move') and not link.get('_preferred') and not link.get('scriptedFall') and link['from'][1]-link['to'][1]>policy['maxAutomaticDrop']:return None  # NAV-COLLAPSE-1: scripted damage-free falls are exempt
   if v in blocked_faces or not inside(self.centers[v]):return None
   if link and (not inside(link["from"]) or not inside(link["to"])):return None
   if link and any(link["kind"]==bad["kind"] and math.dist(link["from"],bad["from"])<.08 and math.dist(link["to"],bad["to"])<.08 for bad in blocked_transitions):return None
   travel=sum(math.dist(a,b) for a,b in zip(link['points'],link['points'][1:])) if link and link.get('points') else float(np.linalg.norm(self.centers[u]-self.centers[v]))
   # Prefer ramps and intermediate landings over an otherwise shorter cliff drop.
   # Physical feasibility/direction has already been validated; cost is preference only.
   travel*=travel_factor(link)
   exposure_cost=travel*(self.exposure[u]+self.exposure[v])*.5
   # Static enemy avoidance must not make a voluntary jump/drop a free shortcut.
   movement_cost=traversal_effort(link)
   return travel+exposure_cost+movement_cost+(15 if link and not link.get('_preferred') else 0)
  def search(allowed=None,end=dst):
   queue=[(0.,src)];cost={src:0.};parent={};settled=set();used={};expanded=0
   while queue:
    checkpoint()
    _,u=heapq.heappop(queue)
    if u in settled:continue
    settled.add(u);expanded+=1
    if u==end:break
    for v,link in [(v,None) for v in self.adj[u]]+self.static_edges.get(u,[])+extra.get(u,[]):
     if allowed is not None and int(hierarchy.labels[v]) not in allowed:continue
     weight=edge_cost(u,v,link)
     if weight is None:continue
     g=cost[u]+weight
     if g>=cost.get(v,float('inf')):continue
     cost[v]=g;parent[v]=u;used[v]=link;heapq.heappush(queue,(g+float(np.linalg.norm(self.centers[v]-self.centers[end])),v))
   if end not in settled:return None,used,expanded
   chain=[end]
   while chain[-1]!=src:chain.append(parent[chain[-1]])
   return chain,used,expanded
  hierarchy=None;mode='full_astar';coarse_expanded=0;expanded=0;chain=None
  if len(self.polys)>512 and (math.dist(start,target)>80 or hasattr(self,'hierarchy')) and not getattr(self,'disable_hierarchy',False):
   from hierarchy import Hierarchy
   if not hasattr(self,'hierarchy'):self.hierarchy=Hierarchy(self)
   hierarchy=self.hierarchy
   signature=json.dumps([dst,policy,bounds,doors,transitions],sort_keys=True)
   repair=hierarchy.repair_corridor(signature,src,self.centers)
   if repair is not None:
    corridor,tail,old_used=repair
    if all(edge_cost(u,v,old_used[v]) is not None for u,v in zip(tail,tail[1:])):
     head,head_used,count=search(corridor,tail[0]);expanded+=count
     if head is not None:
      forward=list(reversed(head));indices={v:i for i,v in enumerate(forward)}
      k=max(i for i,v in enumerate(tail) if v in indices);forward=forward[:indices[tail[k]]+1];tail=tail[k:]
      chain=list(reversed(forward+list(tail[1:])));used={v:old_used[v] for v in tail[1:]};used.update({v:head_used[v] for v in forward[1:]});mode='local_prefix_replan'
      # A reused corridor must remain valid edge-by-edge under the CURRENT doors/fogs/policy.
      if any(edge_cost(u,v,used[v]) is None for u,v in zip(chain[::-1],chain[::-1][1:])):chain=None;mode='full_astar'
   if chain is None and math.dist(start,target)>80:
    corridor,coarse_expanded=hierarchy.corridor(src,dst,extra,self.static_edges,edge_cost,json.dumps([policy,bounds,doors,transitions,sorted(blocked_faces),blocked_transitions],sort_keys=True))
    if corridor is not None:
     chain,used,count=search(corridor);expanded+=count
     if chain is not None:mode='hierarchical_portal_refinement'
  if chain is None:
   chain,used,count=search();expanded+=count
  if chain is None:return dict(state='navmesh_disconnected',points=[],expanded=expanded,searchMode=mode,coarseExpanded=coarse_expanded)
  if hierarchy is not None:hierarchy.remember(signature,list(reversed(chain)),used)
  chain.reverse();points=[start.tolist(),a[2].tolist()];actions=[]
  for u,v in zip(chain,chain[1:]):
   # Center -> shared portal -> next center remains within convex source polygons.
   link=used[v]
   if link:
    if link['kind']=='recorded_walk':
     trace=link['points'];points.extend(trace)
     # Walking traces cannot implicitly create a traversal action.
    elif link.get('points'):
     trace=link['points'];points.extend(trace)
     actions.extend(dict(link,id=link['segmentLinkIds'][i] if link.get('segmentLinkIds') else link['id']+':'+str(i),kind=link.get('segmentKinds',[link['kind']]*(len(trace)-1))[i],**{'from':a,'to':b}) for i,(a,b) in enumerate(zip(trace,trace[1:])))
    else:points.extend([link['from'],link['to']]);actions.append(link)
   else:
    if doors:points.append((a[2] if u==src else self.centers[u]).tolist())
    points.append(self.portals[u,v].tolist())
    if doors:points.append((b[2] if v==dst else self.centers[v]).tolist())
  points.append(b[2].tolist());compact=[]
  _rides={str(x.get('id','')).split(':')[1] for x in actions if x.get('kind') in ('lift_a','lift_b') and str(x.get('id','')).startswith('lift:')}
  _doors=[d for d in doors if not (str(d.get('id','')).startswith('liftshaft:') and str(d.get('id','')).split(':')[2:3] and str(d.get('id','')).split(':')[2] in _rides)]
  if any(crosses_door(p,q,d) for p,q in zip(points,points[1:]) for d in _doors):return dict(state='door_path_obstructed',points=[],expanded=expanded)
  for p in points:
   if not compact or math.dist(p,compact[-1])>.03:compact.append(p)
  corners_before=len(compact);smooth_started=time.perf_counter()
  compact=straighten(compact,actions,self.v,self.polys,chain,doors,self.smoothing_clearance)
  corners_after=len(compact);smoothing_ms=(time.perf_counter()-smooth_started)*1000
  # Small floor-following segments for local live checks. Never interpolate a
  # ladder, elevator or jump as walkable support in midair.
  # Preserve every native corridor corner/action endpoint. Reduce redundant
  # straight-line samples on long routes instead of dropping the entire route.
  segments=[]
  for p,q in zip(compact,compact[1:]):
   action=any(l['kind'] not in ('entrance','walk_gap') and math.dist(p,l['from'])<.03 and math.dist(q,l['to'])<.03 for l in actions)
   segments.append((p,q,action,math.dist(p,q)))
  spacing=.6
  count=lambda step:1+sum(1 if action else max(1,math.ceil(length/step)) for p,q,action,length in segments)
  while len(compact)<=2048 and count(spacing)>2048:spacing*=1.25
  dense=[compact[0]]
  for p,q,action,length in segments:
   n=1 if action else max(1,math.ceil(length/spacing))
   dense.extend([[p[j]+(q[j]-p[j])*i/n for j in range(3)] for i in range(1,n+1)])
  compact=dense
  if partial_meters is not None and any(not inside(p) for p in compact):
   return dict(state='navmesh_disconnected',points=[],expanded=expanded,partialRouteRejected='outside_selected_corridor')
  # Claude 2026-11-09 (route_server_action_cap.py): walk_gap / entrance segments of multi-point links are walking, not actions
  if sum(1 for a in actions if a.get('kind') not in ('walk_gap','entrance'))>128:return dict(state='too_many_actions',points=[])
  if len(compact)>2048:return dict(state='route_too_long',points=[])
  part=partial_meters
  if part is not None:return dict(state='ready',partialRoute=True,remainingMeters=part,operation=f'导航只画到已验证通路的尽头，离目标还有约{round(part)}米；前方这段尚未验证，请朝目标方向自行前进。',points=compact,expanded=expanded,searchMode=mode,faces=len(chain),actions=actions,safetyVerified=False)
  return dict(state='ready',points=compact,expanded=expanded,searchMode=mode,coarseExpanded=coarse_expanded,faces=len(chain),actions=actions,snapStart=math.sqrt(a[0]),snapTarget=math.sqrt(b[0]),staticExposureCostEnabled=bool(np.any(self.exposure)),safetyVerified=False,groundCornersBefore=corners_before,groundCornersAfter=corners_after,smoothingMs=smoothing_ms)
cache={}
_LAST_ACTIVE_CLASSIC_KEY=None
builder=None
collision_refresher=None

def _classic_apply_phase_and_reviewed(world,files,transforms,open_flags):
 import slim_formats as _sf
 _res_nm=lambda name:_sf.resolve_navmesh_file(ROOT/name)
 phase_file=ROOT.parent/'guides/phase-navmesh.json'
 if phase_file.exists():
  variants=json.loads(phase_file.read_text(encoding='utf8'))['variants']
  open_set=set(open_flags or ())
  for variant in variants:
   if variant['requiredOpenFlag'] not in open_set:continue
   replacement=_res_nm(variant['cache'])
   if any(_sf.navmesh_stem(f)==variant['map'] for f in files):
    if replacement is None:return None
    files=[replacement if _sf.navmesh_stem(f)==variant['map'] else f for f in files]
 from reviewed_surfaces import files as reviewed_files
 # Claude 2026-10-31 (AF13 孤立神授塔 m34_15): a map with no native navmesh archive (no enemies, so none was baked) but with
 # source-reviewed floor patches plans on the patches alone; before this it returned cache_missing and the HUD drew nothing.
 files=list(files)+reviewed_files(ROOT,{world,*transforms.keys(),*(m for g in SHARED_PATCH_FRAMES if world in g for m in g)},{_sf.navmesh_stem(f) for f in files})
 return files

def _classic_graph_key(world,files,transforms):
 separation_file=ROOT/'surface-separations.json'
 encounter_file=ROOT.parent/'guides/encounter-spawns.json'
 norm_tf=tuple((str(k),tuple(float(x) for x in v)) for k,v in sorted(transforms.items()))
 return (
  tuple((str(f.resolve()),f.stat().st_mtime_ns) for f in files)
  +(
   ('verified-links',tuple((f.name,f.stat().st_mtime_ns) for f in sorted((ROOT/'verified-links').glob('*.json')))),
   ('surface-separations',separation_file.stat().st_mtime_ns if separation_file.exists() else 0),
   ('encounters',encounter_file.stat().st_mtime_ns if encounter_file.exists() else 0),
   ('world',world),
   ('transforms',norm_tf),
  )
 )

def _classic_cache_touch(key):
 val=cache.pop(key,None)
 if val is not None:cache[key]=val
 return val

def _classic_cache_insert(key,val,*,is_prefetch=False,protect_key=None):
 if cache.pop(key,None) is not None:
  cache[key]=val
  return True
 while len(cache)>=2:
  victim=None
  for k_c in list(cache.keys()):
   if protect_key is not None and k_c==protect_key:continue
   victim=k_c
   break
  if victim is None:
   if is_prefetch:return False
   victim=next(iter(cache))
  cache.pop(victim,None)
 cache[key]=val
 return True

def requested_maps(world,start,target,req):
 # Prioritize both endpoints, then their neighbors and a bounded corridor.
 if not world.startswith(('m60_','m61_')):return [world]
 a=np.floor(start[[0,2]]/256).astype(int);b=np.floor(target[[0,2]]/256).astype(int)
 tiles=[tuple(a),tuple(b)];margin=max(1,min(3,int(req.get('regionalMargin',1))))
 offsets=range(-margin,margin+1)
 for p in (a,b):tiles.extend((p[0]+dx,p[1]+dz) for dx in offsets for dz in offsets)
 steps=min(64,int(np.max(np.abs(b-a)))+1)
 for t in np.linspace(0,1,steps):
  p=np.rint(a+(b-a)*t).astype(int)
  # A road can bend into the adjacent tile midway between its endpoints.
  # Request a narrow corridor, not only the diagonal centerline or the whole rectangle.
  tiles.extend((p[0]+dx,p[1]+dz) for dx in offsets for dz in offsets)
 mids=[f'{world[:3]}_{x:02}_{z:02}_00' for x,z in tiles if 0<=x<=99 and 0<=z<=99]
 # Geometry streaming includes coarse visual LOD blocks with no navmesh archive.
 mids.extend(m for m in req.get('loadedMaps',[])[:32] if isinstance(m,str) and (not m.startswith(('m60_','m61_')) or m.endswith('_00')))
 return list(dict.fromkeys(mids))
def project_doors(req,world,transforms):
 # Native adjacency can span streamed Siofra blocks and outdoor/interior
 # entrance transforms. Gate geometry must use the very same graph frame.
 source=ROOT.parent/'guides/door-links.json'
 authored=_json_cached(source,'utf-8-sig')['links'] if source.exists() else []
 live={d['id']:d for d in req.get('doors',[])}
 merged={d['id']:dict(d,state='closed' if d.get('staticBarrier') else 'unknown') for d in authored}
 for ident,d in live.items():
  if merged.get(ident,{}).get('staticBarrier'):continue
  # Bound native door geometry is immutable input, not live state. A stale HUD
  # request must not restore an old/mirrored pose after a content correction.
  if merged.get(ident,{}).get('nativeBindingId'):
   merged[ident]['state']=d.get('state','unknown') if d.get('state') in ('open','closed','unknown') else 'unknown'
   continue
  merged[ident]=dict(merged.get(ident,{}),**d)
 from boss_fogs import blockers as boss_fog_blockers
 for d in boss_fog_blockers(ROOT,req):
  if d['id'] not in merged:merged[d['id']]=d
 from native_event_barriers import barriers as native_event_barriers
 for d in native_event_barriers(ROOT,req):merged[d['id']]=d
 # Claude 2026-10-20 (NAV-LIFT-SHAFT-1, generic): entity lifts whose platform is not docked at the upper landing
 # get a shaft-opening barrier from the live lift state (lift_shafts.py), replacing per-lift hand barriers.
 from lift_shafts import barriers as lift_shaft_barriers
 for d in lift_shaft_barriers(ROOT.parents[3],req):
  if d['id'] not in merged:merged[d['id']]=d
 # Claude 2026-10-20 (NAV-FIELD-BLOCK-1, generic): walls the recorder proved solid (airborne stop) but no staged collision has.
 from field_blockers import barriers as field_barriers
 for d in field_barriers(ROOT,req):
  if d['id'] not in merged:merged[d['id']]=d
 result=[]
 for d in merged.values():
  if d.get('state')=='open':continue
  if d['map'] in transforms:dw,dp=world,np.asarray(d['position'])+transforms[d['map']]
  else:dw,dp=normalize(d['map'],d['position'])
  if dw==world or same_siofra_frame(dw,world):
   item=dict(d,map=world,position=dp.tolist())
   if d.get('arenaFaces'):
    # Boss-arena seal: shift the derived arena faces and its entry fog into the same graph frame.
    delta=dp-np.asarray(d['position'],float)
    item['arenaFaces']=(np.asarray(d['arenaFaces'],float)+delta).tolist();item['entryDoor']=dict(d['entryDoor'],position=(np.asarray(d['entryDoor']['position'],float)+delta).tolist())
   result.append(item)
 return result

def _check_preempt():
 import planner_jobs as _pj_p
 if _pj_p._cancel is not None and _pj_p._cancel.is_set():raise _pj_p.Superseded()

def plan_once(req, native_gap_recovery=None):
 global _LAST_ACTIVE_CLASSIC_KEY
 checkpoint()
 if (req.get("policy") or {}).get("mode","local")!="local":return dict(state="visit_navigation_unreleased",points=[])
 from indoor_transports import route as route_indoor_transport
 transported=route_indoor_transport(req,ROOT,plan_once)
 if transported is not None:return transported
 from platform_approaches import route as route_platform_approach
 platform=route_platform_approach(req,ROOT,plan_once)
 if platform is not None:return platform
 from lift_traces import moving_route
 riding=moving_route(req,ROOT,plan_once,normalize)
 if riding is not None:return riding
 from legacy_exits import route as route_legacy_exit
 exiting=route_legacy_exit(req,ROOT,plan_once,normalize)
 if exiting is not None:return exiting
 from linked_lifts import route as route_linked_lift
 linked=route_linked_lift(req,ROOT,plan_once,normalize)
 if linked is not None:return linked
 began=time.perf_counter();world,start=normalize(req['map'],req['start']);tw,target=normalize(req['targetMap'],req['target'])
 from reviewed_action_blocks import apply as apply_reviewed_action_blocks
 req=apply_reviewed_action_blocks(ROOT,req,world)
 handoff_file=ROOT.parent/'guides/travel-handoffs.json'
 if handoff_file.exists():
  handoffs=_json_cached(handoff_file,'utf8')['handoffs']
  # Claude 2026-11-03 (Codex ACC-C30 20261102T211723Z, liurnia.cliffbottom: standing at grace 76221 after its own hand-over, this loop
  # skipped that one and returned the sibling 76244): a player already inside the arrival region of one grace hand-over of this goal is
  # not sent to another grace before the walk from here is planned; only a disconnected walk may offer another (_grace_handoff_after_disconnect)
  warp=lambda h:str(h.get('id','')).startswith(('grace.','marker.','agy.handoff.'))
  arrived=any(warp(h) and req.get('goalId') in h['goalIds'] and not (h.get('requiredOpenFlag') and h['requiredOpenFlag'] not in req.get('openEntranceFlags',[]))
              and in_box_frame(world,h['arrivalRegion']['map']) and all(h['arrivalRegion']['min'][i]<=start[i]<=h['arrivalRegion']['max'][i] for i in range(3)) for h in handoffs)
  for handoff in handoffs:
   if req.get('goalId') not in handoff['goalIds']:continue
   if _no_map_warp_active(req) and warp(handoff):continue
   if arrived and warp(handoff):continue
   # Claude 2026-10-28 (ticket 20261025-103505): an afterDisconnectOnly handoff is warp advice for a region where the real walk usually
   # exists; it is offered only after that walk fails, like the grace.* handoffs (_grace_handoff_after_disconnect).
   if handoff.get('afterDisconnectOnly'):continue
   if handoff.get('id') in req.get('completedHandoffs',[]):continue
   if handoff.get('fromRegion'):
    source_region=handoff['fromRegion']
    if world!=source_region['map'] or any(start[i]<source_region['min'][i] or start[i]>source_region['max'][i] for i in range(3)):continue
   if handoff.get('requiredOpenFlag') and handoff['requiredOpenFlag'] not in req.get('openEntranceFlags',[]):continue
   # Collection-complete exits require every real source flag. Missing/unknown flags cannot authorize a warp.
   if any(flag not in req.get('openEntranceFlags',[]) for flag in handoff.get('requiredOpenFlags',[])):continue
   if world in handoff.get('arrivalMaps',[]):continue
   box=handoff['arrivalRegion']
   if not in_box_frame(world,box['map']) or any(start[i]<box['min'][i] or start[i]>box['max'][i] for i in range(3)):
    # 2026-10-15 Kenneth: player 68 m outside a hand-drawn arrival box, 125 m from the target, got text only.
    # A grace-return hint is advice for far starts; within walking range plan the real route.
    # An evidenced one-way exit can be close in horizontal distance but disconnected vertically.
    one_way=bool(handoff.get('fromRegion') and handoff.get('oneWayExit',{}).get('linkId') and handoff.get('oneWayExit',{}).get('evidence'))
    # Claude 2026-11-06 (Codex ACC-C30 20261105T224232Z, QinXin in Shadow Keep for Freyja at Three-Path Cross): inside a dungeon the HUD asks
    # for the dungeon's exit, so the test below measures the exit (30 m away), not the goal (1.3 km beyond it); a hand-over that names the
    # interior maps it serves (exitWarp: maps + evidence of how far the goal lies beyond that exit) is offered there however near the exit is
    exit_warp=req.get('targetKind')=='exit' and world in (handoff.get('exitWarp') or {}).get('maps',[]) and bool((handoff.get('exitWarp') or {}).get('evidence'))
    # Claude 2026-11-06 (紫雨 p12 物种保藏库: the video warps 7F <-> 1F for Freyja / Ansbach; the floors are stacked, 67 m apart in plan and
    # a long climb apart on foot): a hand-over carrying walkRadiusExempt evidence is offered outside its arrival box however near in plan
    near_ok=bool((handoff.get('walkRadiusExempt') or {}).get('evidence'))
    if not one_way and not exit_warp and not near_ok and world==tw and math.hypot(float(start[0])-float(target[0]),float(start[2])-float(target[2]))<=HANDOFF_WALK_RADIUS:continue
    op=handoff_instruction(handoff,req)
    reply=dict(state='travel_handoff',points=[],operation=op)
    hg=_handoff_grace(handoff,op)
    if hg:reply['handoffGrace']=hg
    return reply
 if world!=tw and not same_siofra_frame(world,tw):return dict(state='different_coordinate_world',points=[])
 original_target=target.copy();operation=None;waygate=None
 gate_file=ROOT.parent/'guides/waygate-routes.json'
 if gate_file.exists():
  gates=_json_cached(gate_file,'utf8')
  expected=_json_cached(ROOT/'source-manifest.json','utf8')['exeHash']
  if gates['exeHash'].lower()!=expected.lower():raise ValueError('Waygate build mismatch')
  within=lambda p,b:all(b['min'][i]<=p[i]<=b['max'][i] for i in range(3))
  for gate in gates['gates']:
   if gate['map']==world and req.get('goalId') in gate['goalIds'] and within(start,gate['sourceBounds']) and not (gate.get('excludeSourceBounds') and within(start,gate['excludeSourceBounds'])) and within(target,gate['destinationBounds']):
    if gate.get('requiredOpenFlag') and gate['requiredOpenFlag'] not in req.get('openEntranceFlags',[]):
     return dict(state='travel_handoff',points=[],operation=gate.get('closedInstruction','传送门尚未开放，先完成本步骤之前的剧情。'))
    target=np.asarray(gate['entry']);operation=gate['instruction'];waygate=gate['id'];break

 if builder is not None:builder.request(requested_maps(world,start,target,req))
 transforms={};entrances=[]
 import slim_formats as _sf
 _res_nm=lambda name:_sf.resolve_navmesh_file(ROOT/name)
 if world.startswith(('m60_','m61_')):
  margin=max(1,min(3,int(req.get('regionalMargin',1))))
  lo=np.floor(np.minimum(start,target)[[0,2]]/256).astype(int)-margin;hi=np.floor(np.maximum(start,target)[[0,2]]/256).astype(int)+margin
  files=[f for x in range(lo[0],hi[0]+1) for z in range(lo[1],hi[1]+1) if (f:=_res_nm(f'{world[:3]}_{x:02}_{z:02}_00.json')) is not None]
  for entry in _json_cached(ROOT.parent/'guides/dungeon-entrances.json','utf8'):
   if not entry.get('interiorPosition'):continue
   w,p=normalize(entry['map'],entry['position']);tile=np.floor(p[[0,2]]/256).astype(int)
   file=_res_nm(entry['interiorMap']+'.json')
   if w==world and np.all(tile>=lo) and np.all(tile<=hi) and file is not None:
    offset=p-np.asarray(entry['interiorPosition'])
    if entry['interiorMap'] in transforms and np.linalg.norm(transforms[entry['interiorMap']]-offset)>.1:raise ValueError('Conflicting dungeon entrance coordinate frames')
    transforms[entry['interiorMap']]=offset
    if file not in files:files.append(file)
    entrances.append((entry['interiorMap'],p))
 elif world!=tw and any(world in g and tw in g for g in CROSS_ONLY_FRAMES):files=[f for m in next(g for g in CROSS_ONLY_FRAMES if world in g and tw in g) if (f:=_res_nm(m+'.json')) is not None]
 elif any(world in g for g in SHARED_FRAMES):files=[f for g in SHARED_FRAMES if world in g for m in g if (f:=_res_nm(m+'.json')) is not None]
 else:files=[f] if (f:=_res_nm(world+'.json')) is not None else []
 files=_classic_apply_phase_and_reviewed(world,files,transforms,req.get('openEntranceFlags',[]))
 if files is None or not files:return dict(state='cache_missing',points=[])
 separation_file=ROOT/'surface-separations.json'
 encounter_file=ROOT.parent/'guides/encounter-spawns.json'
 key=_classic_graph_key(world,files,transforms)
 if key not in cache:
  checkpoint()
  disk=graph_location(ROOT,key,transforms);candidate=load_graph(disk,Graph)
  _check_preempt()
  disk_hit=candidate is not None
  if candidate is None:
   _check_preempt()
   candidate=build_graph(Graph,files,transforms,normalize,closest_tri)
   checkpoint()
   for mid,p in entrances:candidate.connect_entrance(mid,p)
   candidate.connect_recorded(world)
   _check_preempt()
   if encounter_file.exists():
    encounters=json.loads(encounter_file.read_text(encoding='utf8'))
    expected=json.loads((ROOT/'source-manifest.json').read_text(encoding='utf8'))['exeHash']
    if encounters.get('exeHash','').lower()!=expected.lower():raise ValueError('Static encounter build mismatch')
    actors=[a for a in encounters['actors'] if a['map']==world]
    candidate.exposure=static_exposure(candidate.centers,actors)
    _check_preempt()
   if separation_file.exists():
    separations=json.loads(separation_file.read_text(encoding='utf8'))
    expected=json.loads((ROOT/'source-manifest.json').read_text(encoding='utf8'))['exeHash']
    if separations['exeHash'].lower()!=expected.lower():raise ValueError('Wall separation build mismatch')
    candidate.separate_surfaces([r for r in separations['rules'] if r['map']==world])
    _check_preempt()
   try:save_graph(disk,candidate)
   except OSError:pass # Disk full/read-only must not stop navigation.
   _check_preempt()
  candidate.compiled_cache_hit=disk_hit
  _classic_cache_insert(key,candidate,is_prefetch=False)
 else:
  _classic_cache_touch(key)
 _LAST_ACTIVE_CLASSIC_KEY=key
 graph=cache[key];loaded=time.perf_counter();transitions=[];door_preview_transitions=[]
 if collision_refresher is not None:
  try:collision_refresher.request([f.stem for f in files])
  except (OSError,ValueError):pass # Refresh failure must not interrupt ordinary routes.
 clearance_file=ROOT.parent/'guides/corner-clearance-zones.json'
 graph.smoothing_clearance=[z for z in json.loads(clearance_file.read_text(encoding='utf8'))['zones'] if z['map']==world] if clearance_file.exists() else []

 scoped_goals={req.get('goalId')}
 if str(req.get('goalId','')).startswith('visit.return:'):
  anchor=req['goalId'][len('visit.return:'):]
  visits=ROOT.parent/'guides/visit-plans.json'
  if visits.exists():
   for visit in json.loads(visits.read_text(encoding='utf8'))['plans']:
    if visit.get('exit',{}).get('anchorStepId')==anchor:scoped_goals.update(visit['stepIds'])
 from moving_passages import load as load_moving_passages,permit as permit_moving_passage,continuation as moving_continuation,before_closed_passage
 moving_rows=load_moving_passages(ROOT,req,world);moving_links=[]
 registry=ROOT.parent/'guides/traversal-links.json'
 if registry.exists():
  data=_json_cached(registry,'utf8')
  expected=_json_cached(ROOT/'source-manifest.json','utf8')['exeHash']
  if data.get('schemaVersion')!=1 or data.get('exeHash','').lower()!=expected.lower():raise ValueError('Traversal registry version mismatch')
  for link in data['links']:
   if (link['map']!=world and not same_siofra_frame(link['map'],world)) or link.get('status')!='released':continue
   # Plan-time collision guard: a released link whose physical trace is 'blocked' by INSTALLED normal
   # map collision (hkx, HitFilterID 8; work/audit-oct14-foggate-link-collision-hkx.py) is never used.
   if (link.get('collisionAudit') or {}).get('source')=='hkx' and link['collisionAudit'].get('state')=='blocked':continue
   if link.get('goalIds') and not scoped_goals.intersection(link['goalIds']):continue
   # 10-27 (user: no-ride areas come from game data): torrentForbidden marks a Torrent link whose takeoff stands on an MSB
   # DisableTorrent collision or inside a HorseRideOverride type-1 region (ERNav y-torrent-forbidden.json); never used.
   if (link['kind']=='spring' or link.get('requiresTorrent') or link.get('requiresMounted')) and (req.get('torrentUnavailable') or link.get('torrentForbidden') or _ow_torrent_zone_forbidden(world,link.get('from'))):continue
   if any(str(fl) not in req.get('openEntranceFlags',[]) or '!'+str(fl) in req.get('openEntranceFlags',[]) for fl in (link.get('requiredOpenFlags') or ())):continue
   inactive_gate=bool(link.get('requiredOpenFlag') and link['requiredOpenFlag'] not in req.get('openEntranceFlags',[]))
   if not link.get('id') or not link.get('evidence') or link['kind'] not in ('walk_gap','jump','step_jump','mount_jump','drop','drop_move','spring'):raise ValueError('Undefined traversal link')
   if type(link.get('bidirectional')) is not bool:raise ValueError('Traversal direction is undefined')
   if any(not isinstance(link.get(k),list) or len(link[k])!=3 or not all(isinstance(x,(int,float)) and math.isfinite(x) for x in link[k]) for k in ('from','to')):raise ValueError('Traversal endpoints are undefined')
   if link.get('points'):
    p=link['points'];kinds=link.get('segmentKinds',[link['kind']]*(len(p)-1))
    if len(p)<2 or len(p)>64 or any(len(v)!=3 or not all(isinstance(x,(int,float)) and math.isfinite(x) for x in v) for v in p) or math.dist(p[0],link['from'])>.01 or math.dist(p[-1],link['to'])>.01 or len(kinds)!=len(p)-1 or any(k not in ('walk_gap','jump','step_jump','mount_jump','drop_move','drop','spring') for k in kinds):raise ValueError('Authored passage trace is invalid')
    if link['bidirectional']:raise ValueError('Multi-segment return requires a separately authored direction')
   if str(world).startswith(('m60','m61')):
    _pts_g=link['points'] if link.get('points') else [link['from'],link['to']]
    _sk_g=link.get('segmentKinds',[link['kind']]*(len(_pts_g)-1))
    import ernav_stages as _es_drop_guard
    if any(k not in _es_drop_guard._CURATED_DROP_EXEMPT_KINDS for k in _sk_g):
     if not _es_drop_guard._curated_drop_segment_safe(world,link,_pts_g,_sk_g,{str(x) for x in (req.get('openEntranceFlags') or ())}):continue
   penalty=link.get('difficultyPenalty',0)
   if not isinstance(penalty,(int,float)) or not math.isfinite(penalty) or not 0<=penalty<=1000:raise ValueError('Invalid traversal difficulty cost')
   validation=link.get('validation',{});review=link.get('capabilityReview',{})
   reviewed=validation.get('capability')=='source_reviewed' and bool(link.get('nativeEdgeId')) and review.get('scope')=='this_native_link_only' and bool(review.get('sources')) and bool(review.get('reason'))
   authored=validation.get('capability')=='source_reviewed' and validation.get('geometry')=='source_reviewed' and link.get('authoredPassageId')==link.get('id') and review.get('scope')=='this_authored_passage_only' and bool(review.get('sources')) and bool(review.get('reason'))
   if not authored and (validation.get('geometry')!='verified' or not (validation.get('capability')=='verified' or reviewed)):raise ValueError('Released traversal lacks geometry/capability evidence')
   if link.get('nativeEdgeId'):
    native_map=link.get('nativeMap',world)
    if native_map not in graph.native_meshes:continue # This physical passage lies outside the loaded map set.
    local_link=link
    if native_map!=world:
     nw,offset=normalize(native_map,[0,0,0])
     if nw!=world and not same_siofra_frame(nw,world):raise ValueError('Native edge coordinate world mismatch')
     local_link=dict(link,**{k:(np.asarray(link[k])-offset).tolist() for k in ('from','to')})
    validate_native_reference(local_link,graph.native_meshes[native_map])
   if link.get('goalIds') and not scoped_goals.intersection(link['goalIds']):continue
   if inactive_gate:
    # Private connectivity preview can identify the corresponding opening
    # operation. It must never become a published path through a closed door.
    if link.get('reusablePhysicalPassage') and link['kind']=='walk_gap':
     door_preview_transitions.append(dict(link,_preferred=True))
     if link['bidirectional']:door_preview_transitions.append(dict(link,**{'from':link['to'],'to':link['from']},_preferred=True))
    continue
   if link.get('requiredMovingPassage'):
    moving_links.append(dict(link,_preferred=True))
    if not permit_moving_passage(link,moving_rows,req):continue
   if link.get('transportOnly'):continue # Only emitted as part of its complete native transport.
   transitions.append(dict(link,_preferred=True))
   if link.get('bidirectional',False):
    if link['kind'] in ('drop','drop_move','spring'):raise ValueError('Directed traversal cannot be automatically reversed')
    transitions.append(dict(link,**{'from':link['to'],'to':link['from']},_preferred=True))
 # Auto-bridges (work/build-oct14-auto-bridges.py): tiny gaps between native navmesh components, sized from real
 # player/Torrent capsule dims and HKX-audited with the conservative Torrent capsule. Never across separated
 # surfaces; door/fog crossings are still rejected by the normal door test on every transition segment.
 bridge_file=ROOT.parent/'guides/auto-bridges.json'
 if bridge_file.exists() and not req.get('disableAutoBridges'):
  for link in _json_cached(bridge_file,'utf8').get('bridges',[]):
   if link.get('map')!=world or not link.get('autoBridge') or link.get('kind')!='walk_gap' or link.get('status')!='released':continue
   if (link.get('collisionAudit') or {}).get('state') not in ('clear','low_obstacle'):continue
   fa=graph.near35(link['from']);fb=graph.near35(link['to'])
   if not fa or not fb:continue
   ca,cb=int(graph.component_labels[fa[1]]),int(graph.component_labels[fb[1]])
   if ca==cb or (ca,cb) in graph.separated_components:continue
   transitions.append(dict(link,_preferred=True));transitions.append(dict(link,**{'from':link['to'],'to':link['from']},_preferred=True))
 # Capability links (work/build-capability-links-oct15.py): seams between disconnected navmesh components closed by the
 # movement capability rules (foot step/jump/drop, Torrent mount_jump only on DisableTorrent=false collision). Used only while
 # the two endpoints are still in different components here, never across an authored wall separation, landing face <=50 deg (baked navmesh surface; the slippery-ledge lesson is about non-navmesh computed ledges).
 cap_file=ROOT.parent/'guides/capability-links.json'
 if cap_file.exists() and not req.get('disableCapabilityLinks'):
  # 17:02 perf: only links inside the loaded mesh bounds are tested (15970 global links, nearest() each was ~12 s).
  from automatic_collision_links import effective
  rows=[l for l in effective(_capability_links(cap_file),[f.stem for f in files]) if (l.get('map')==world or same_siofra_frame(l.get('map',''),world)) and l.get('autoCapability') and l.get('status')=='released' and capability_collision_ready(l)]
  near=[]
  if rows:
   d,_=graph.tree.query(np.asarray([l['from'] for l in rows]+[l['to'] for l in rows],float),distance_upper_bound=6)
   n=len(rows);near=[rows[i] for i in range(n) if np.isfinite(d[i]) and np.isfinite(d[n+i])]
  for link in near:
   if link.get('kind') not in ('step_jump','jump','drop','mount_jump') or link.get('bidirectional'):continue
   if link.get('requiresTorrent') and (req.get('torrentUnavailable') or link.get('torrentForbidden') or _ow_torrent_zone_forbidden(world,link.get('from'))):continue
   fa=graph.near35(link['from']);fb=graph.near35(link['to'])
   if not fa or not fb:continue
   ca,cb=int(graph.component_labels[fa[1]]),int(graph.component_labels[fb[1]])
   if ca==cb or (ca,cb) in graph.separated_components:continue
   # Edge facing: each endpoint must lie on the side of its face that looks toward the other mesh piece.
   fv=np.asarray(link['from'],float);tv=np.asarray(link['to'],float);d=(tv-fv)[[0,2]];dn=float(np.linalg.norm(d))
   if dn>.05 and (graph.outward_cos(fv,ca,d)<-.25 or graph.outward_cos(tv,cb,-d)<-.25) and not link.get('_collisionRevalidated'):continue
   poly=graph.v[graph.polys[fb[1]]];nrm=np.cross(poly[1]-poly[0],poly[2]-poly[0]);ln=float(np.linalg.norm(nrm))
   if ln<1e-9 or abs(nrm[1])/ln<math.cos(math.radians(50)):continue
   transitions.append(dict(link,_preferred=True))
 # Authored cyclic ride paths describe a mechanism, never a player jump.
 # They do not assert that a moving platform is currently safe to board.
 cyclic_operations={};cyclic_rows=[]
 cyclic_file=ROOT.parent/'guides/cyclic-transports.json'
 if cyclic_file.exists():
  cyclic=json.loads(cyclic_file.read_text(encoding='utf8'))
  expected=json.loads((ROOT/'source-manifest.json').read_text(encoding='utf8'))['exeHash']
  if cyclic.get('exeHash','').lower()!=expected.lower():raise ValueError('Cyclic transport build mismatch')
  for ride in cyclic['rides']:
   if ride['map']!=world or req.get('goalId') not in ride['goalIds']:continue
   if ride.get('requiredOpenFlag') and ride['requiredOpenFlag'] not in req.get('openEntranceFlags',[]):continue
   if ride.get('status')!='source_reviewed' or not (ride.get('assetEntity') or ride.get('assetPart') and ride.get('model') and ride['assetPart'].startswith(ride['model']+'_')) or not ride.get('source'):raise ValueError('Unreviewed cyclic transport')
   trace=ride.get('points')
   if trace and (len(trace)<2 or len(trace)>64 or any(len(p)!=3 or not all(math.isfinite(v) for v in p) for p in trace) or math.dist(trace[0],ride['from'])>.01 or math.dist(trace[-1],ride['to'])>.01):raise ValueError('Invalid cyclic transport trace')
   transition=dict(kind='lift_b',id=ride['id'],**{'from':ride['from'],'to':ride['to']},operation=ride['instruction'])
   if trace:transition.update(points=trace,segmentKinds=['lift_b']*(len(trace)-1))
   transitions.append(transition)
   cyclic_operations[ride['id']]=ride['instruction']
   cyclic_rows.append(ride)
 trace_file=ROOT.parent/'guides/lift-traces.json'
 from lift_traces import load as load_traces,links as trace_links,gate_boarding,shaft_continuation
 trace_rows=load_traces(ROOT)
 transitions.extend(trace_links(trace_rows,req,world))
 traced={r['liftId'] for r in trace_rows if r['map']==world and (not r.get('goalIds') or req.get('goalId') in r['goalIds']) and (not r.get('phase') or r['phase'] in req.get('openEntranceFlags',[]))}
 for lift in req.get('lifts',[]):
  if lift.get('stateOnly'):continue
  if lift.get('id') in traced:continue
  if lift.get('id')=='lift:34101510':continue # explicit shaft path, never a diagonal call-switch link
  _row_meta=None
  try:
   from lift_shafts import canonical_lift_polyline as _lift_poly,is_lift_passable_unknown as _lift_unk_ok,_json as _lift_json
   _rows=_lift_json(ROOT.parents[3]/'outputs/elden-guide-lab/data/guides/lift-links.json') or []
   _rows=_rows.get('links',_rows) if isinstance(_rows,dict) else _rows
   _row_meta=next((r for r in _rows if isinstance(r,dict) and r.get('id')==lift.get('id')),None)
  except Exception:_row_meta=None;_lift_poly=None;_lift_unk_ok=None
  _ufl_meta=str((_row_meta or {}).get('unlockFlag') or '0').strip()
  _req_flags={str(x) for x in req.get('openEntranceFlags',[])}
  _unlock_unmet=bool(_ufl_meta and _ufl_meta!='0' and (_ufl_meta not in _req_flags or ('!'+_ufl_meta) in _req_flags))
  _one_way_b=bool(_row_meta and _row_meta.get('unlockFromSide')=='b' and ((lift.get('state')=='locked' and lift.get('dockState')=='b') or (lift.get('state')=='unknown' and _unlock_unmet)))
  # R218 (Ticket ext-20261207-150014-a245c265): every unlocked/passable lift routes identically across a/b/moving/unknown; locked lifts remain strictly blocked.
  _unk_pass=bool(lift.get('state')=='unknown' and (__import__('lift_traces').two_way(lift.get('id'),req.get('openEntranceFlags',[])) or (_lift_unk_ok is not None and _lift_unk_ok(_row_meta,req.get('openEntranceFlags',[])))))
  if not _one_way_b and lift.get('state') not in ('a','b','moving') and not _unk_pass:continue
  lw,a=normalize(lift['map'],lift['from']);_,b=normalize(lift['map'],lift['to'])
  # Claude 2026-11-02 (fix_ashen_east_frame.py): in a cross-map plan of a CROSS_ONLY_FRAMES pair the other map's lifts count too
  # Claude 2026-11-06 (紫雨 p12 catch-up from the storehouse m21_01 to the main gate door in m21_00: the planner went without the m21_00 rampart
  # lift lift:21001515 and the leg fell to the collision fallback): a SHARED_PATCH_FRAMES pair is one place, so its lifts count both ways
  if lw!=world and not (tw!=world and any(lw in g and world in g for g in CROSS_ONLY_FRAMES)) and not any(lw in g and world in g for g in SHARED_PATCH_FRAMES):continue
  # R218 unified canonical lift polyline: [entry_lever -> entry_platform_pad -> exit_platform_pad -> exit_lever] regardless of platform state or collision-cache availability.
  ride=None
  try:
   if _lift_poly is not None:
    ride=_lift_poly(ROOT.parents[3],_row_meta or lift,lift['from'],lift['to'],normalize=normalize,map_a=lift['map'])
  except Exception:ride=None
  if not ride or len(ride)<2:
   cx,cz=0.5*(float(a[0])+float(b[0])),0.5*(float(a[2])+float(b[2]))
   ride=[a.tolist(),[cx,float(a[1]),cz],[cx,float(b[1]),cz],b.tolist()]
  _nseg=max(1,len(ride)-1)
  if _one_way_b:
   transitions.append(dict(kind='lift_b',id=str(lift.get('id'))+':b',**{'from':ride[-1],'to':ride[0]},points=ride[::-1],segmentKinds=['lift_b']*_nseg))
  else:
   transitions.extend([dict(kind='lift_a',id=str(lift.get('id'))+':a',**{'from':ride[0],'to':ride[-1]},points=ride,segmentKinds=['lift_a']*_nseg),dict(kind='lift_b',id=str(lift.get('id'))+':b',**{'from':ride[-1],'to':ride[0]},points=ride[::-1],segmentKinds=['lift_b']*_nseg)])
 for ladder in req.get('ladders',[]):
  if ladder.get('requiredOpenFlag') and ladder['requiredOpenFlag'] not in req.get('openEntranceFlags',[]):continue
  lw,a=normalize(ladder['map'],ladder['from']);_,b=normalize(ladder['map'],ladder['to'])
  if lw==world or any(lw in g and world in g for g in SHARED_PATCH_FRAMES):transitions.extend([dict(kind='ladder',**{'from':a.tolist(),'to':b.tolist()}),dict(kind='ladder',**{'from':b.tolist(),'to':a.tolist()})])
 doors=project_doors(req,world,transforms)
 # A step whose own goal is opening a registered, still-closed door navigates to that door's
 # source-bound operation point (operable side) with the door kept closed. Arrival is not opening.
 own_operation=None
 own_file=ROOT.parent/'guides/door-operations.json'
 if req.get('goalId') and own_file.exists() and not waygate:
  for op in json.loads(own_file.read_text(encoding='utf-8'))['operations']:
   if op.get('stepId')!=req['goalId']:continue
   from door_contracts import runtime_error as door_runtime_error
   contract_error=door_runtime_error(ROOT.parent/'guides',op)
   if contract_error:return dict(state='door_operation_unavailable',points=[],map=world,target=original_target.tolist(),reason=contract_error,operation='开门类别或可操作侧配置不一致，停止错误引导；不能把到达门边当作可以开门。')
   if not any(d['id']==op.get('doorId') for d in doors):continue
   if op['map'] in transforms:point=np.asarray(op['position'],float)+transforms[op['map']]
   else:
    ow,point=normalize(op['map'],op['position'])
    if ow!=world and not same_siofra_frame(ow,world):continue
   target=np.asarray(point,float);own_operation=op;break
 live_snapped=None
 if req.get('liveTarget') and own_operation is None and not waygate and graph.nearest(target) is None:
  _live_hit=graph.nearest(np.asarray(target,float)-[0.0,1.5,0.0],horizontal=3.0,vertical=3.5)
  if _live_hit is not None:
   target=np.asarray(_live_hit[2],float);live_snapped=target.tolist()
 cross_file=ROOT.parent/'guides/cross-map-transports.json'
 if cross_file.exists():
  from cross_map_transports import route as cross_transport
  ride=cross_transport(json.loads(cross_file.read_text(encoding='utf8'))['transports'],graph,world,start,target,req,transitions,doors)
  if ride is not None:
   ride.update(map=world,target=ride.get('target',original_target.tolist()),searchMs=(time.perf_counter()-loaded)*1000,loadMs=(loaded-began)*1000,topology='native_cross_map_transport');return ride
 tactical_file=ROOT.parent/'guides/tactical-routes.json'
 tactical=json.loads(tactical_file.read_text(encoding='utf8'))['rules'] if tactical_file.exists() else []
 lift_route=route_tower_lift(graph,start,target,dict(req,map=world),transitions,doors)
 if lift_route is not None:
  lift_route.update(map=world,target=original_target.tolist(),loadMs=(loaded-began)*1000,searchMs=(time.perf_counter()-loaded)*1000,topology='native_mesh_with_scripted_tower_lift')
  return lift_route
 # Explicit video-reviewed terminal surfaces omitted from NPC navmesh.
 # These are named collectible-specific segments, never nearest-gap generation.
 terminal_file=ROOT.parent/'guides/authored-terminal-routes.json'
 terminals=json.loads(terminal_file.read_text(encoding='utf8'))['routes'] if terminal_file.exists() else []
 terminals=[t for t in terminals if (t['map']==world or same_siofra_frame(t['map'],world)) and t['status']=='source_reviewed' and t.get('source') and math.dist(t['anchor'],t['landing'])<=t['maxTerminalLength']<=terminal_limit(t) and graph.nearest(np.asarray(t['anchor']),horizontal=.35,vertical=.35)]
 # Claude 2026-10-19 (NAV-TERMINAL-MATCH, generic): a goal target may be re-located a little after its terminal route was authored
 # (Waypoint Ruins lily: 0.7 m). Match by goalId within TERMINAL_TARGET_TOLERANCE instead of 5 cm; the gap landing->target is
 # appended below as a short walk_gap so the route still ends at the target.
 terminal=next((t for t in terminals if t['goalId']==req.get('goalId') and math.dist(target,t['landing'])<TERMINAL_TARGET_TOLERANCE),None)
 start_hit=graph.nearest(start)
 # Grok fix 2026-10-17, pending Codex review: a drop/drop_move authored terminal whose landing island the player
 # already stands on (anchor on a different navmesh component) must not route back up to the anchor; skip it and plan normally.
 if terminal and terminal.get('kind') in ('drop','drop_move') and start_hit is not None:
  _lh=graph.nearest(np.asarray(terminal['landing'],float),horizontal=.35,vertical=.35);_ah=graph.nearest(np.asarray(terminal['anchor'],float),horizontal=.35,vertical=.35)
  if _lh and _ah:
   _cl=int(graph.component_labels[_lh[1]]);_ca=int(graph.component_labels[_ah[1]]);_cs=int(graph.component_labels[start_hit[1]])
   if _cs==_cl and _cl!=_ca:terminal=None
 exit_terminal=next((t for t in terminals if (t.get('surfaceKind')=='tree_roots' and on_authored_beam(start,t) and math.dist(start,t['anchor'])>.5) or (start_hit is None and (on_authored_beam(start,t) or (math.dist(start,t['landing'])<1.5 and 0<t['landing'][1]-t['anchor'][1]<=3)))),None)
 if terminal and (math.dist(start,terminal['landing'])<1.5 or on_authored_beam(start,terminal)):
  trace=terminal_trace(terminal,start);r=dict(state='ready',points=trace,actions=terminal_actions(terminal,trace),expanded=0,safetyVerified=False)
 else:
  from cyclic_transports import continuation as cyclic_continuation
  r=None if exit_terminal or terminal else moving_continuation(graph,start,target,req,transitions,doors,moving_rows,moving_links)
  from authored_passages import continuation as authored_continuation
  if r is None and not exit_terminal and not terminal:r=authored_continuation(graph,start,target,req,transitions,doors)
  if r is None:r=None if exit_terminal or terminal else cyclic_continuation(graph,start,target,req,transitions,doors,cyclic_rows,world)
  if r is None and not exit_terminal and not terminal and start_hit is None:r=shaft_continuation(graph,start,target,req,transitions,doors,world,ROOT,normalize)
  if r is None:r=route_tactically(graph,np.asarray(terminal_exit_anchor(exit_terminal)) if exit_terminal else start,np.asarray(terminal['anchor']) if terminal else target,dict(req,map=world),transitions,doors,tactical)
  if native_gap_recovery is not None and not exit_terminal and not terminal and r.get('state')=='navmesh_disconnected':
   extra=native_gap_recovery(graph,dict(req,map=world,start=start.tolist(),target=target.tolist()),transitions)
   if extra:
    transitions=transitions+extra
    r=route_tactically(graph,start,target,dict(req,map=world),transitions,doors,tactical)
  if exit_terminal and r['state']=='ready':
   trace=terminal_exit_trace(exit_terminal,start);r['points']=trace+r['points'][1:]
   r['actions'][0:0]=terminal_exit_actions(exit_terminal,trace)
 if terminal and r['state']=='ready' and math.dist(start,terminal['landing'])>=1.5 and not on_authored_beam(start,terminal):
  trace=terminal.get('points') or [terminal['anchor'],terminal['landing']];r['points'] += trace
  r['actions'] += terminal_actions(terminal,trace)
  if .1<math.dist(terminal['landing'],target)<TERMINAL_TARGET_TOLERANCE:
   r['points'].append(target.tolist());r['actions'].append(dict(id=terminal['id']+':to-target',kind='walk_gap',**{'from':list(terminal['landing']),'to':target.tolist()}))
 # The first guide goal may require a landing before its pickup. Plan both
 # legs so arrows remain visible on the walkway while the player is above it.
 continuation=req.get('continuation')
 if r['state']=='ready' and continuation:
  cw,cp=normalize(continuation['map'],continuation['position'])
  if cw!=world:return dict(state='continuation_world_mismatch',points=[])
  tail=graph.route(target,cp,transitions,req.get('blocked',[]),req.get('blockedTransitions',[]),req.get('bounds'),req.get('policy'),doors)
  if tail['state']!='ready':return dict(state='continuation_'+tail['state'],points=[])
  r['points']+=tail['points'][1:];r['actions']+=tail['actions']
  if len(r['points'])>2048 or len(r['actions'])>128:return dict(state='route_too_long',points=[])
 if not terminal and not exit_terminal and not continuation:
  r=before_closed_passage(graph,start,target,req,transitions,doors,tactical,r,moving_rows,moving_links)
  operation_file=ROOT.parent/'guides/door-operations.json'
  if operation_file.exists():
   def project_operation(op):
    if op['map'] in transforms:return (np.asarray(op['position'])+transforms[op['map']]).tolist()
    ow,point=normalize(op['map'],op['position'])
    return point.tolist() if ow==world or same_siofra_frame(ow,world) else None
   r=before_locked_gate(graph,start,target,dict(req,map=world),transitions,doors,tactical,r,json.loads(operation_file.read_text(encoding='utf-8'))['operations'],project_operation,door_preview_transitions)
   if r.get('gateOperation'):operation=r['operation']
 if not operation:
  # Claude 2026-10-23: a ride's per-segment actions carry ids '<ride>:<k>', so match the ride id with the suffix removed as well
  operation=next((cyclic_operations.get(a['id']) or cyclic_operations.get(str(a['id']).rsplit(':',1)[0]) for a in r.get('actions',[]) if a.get('id') and (a['id'] in cyclic_operations or str(a['id']).rsplit(':',1)[0] in cyclic_operations)),None)
 if not operation:operation=next((a['instruction'] for a in r.get('actions',[]) if a.get('regionalLink') and a.get('instruction')),None)
 if not operation:operation=_damage_expected_operation(r)
 if not operation:operation=next((a.get('instruction') for a in r.get('actions',[]) if a.get('requiredMovingPassage') and a.get('instruction')),None)
 if not operation and any(a.get('difficulty')=='narrow_wall' for a in r.get('actions',[])):operation='当前采用较难的窄墙备选通路，请留意脚下并确认落脚位置。'
 if not operation and any(a.get('interaction')=='traverse_fog' for a in r.get('actions',[])):operation='前方是头目雾门：准备好后手动穿过雾门，再按当前目标挑战头目；箭头不会代替开门操作。'
 if not operation:operation=next((a['instruction'] for a in r.get('actions',[]) if a.get('interaction')=='break_prop' and a.get('instruction')),None)
 r=gate_boarding(r,start)
 if r.get('operation'):operation=r['operation']
 # A source-bound interaction is the current navigation destination. Keep the
 # eventual goal separate; never infer a stage from an arbitrary partial end.
 stage_target=r.pop('stageTarget',None)
 if stage_target is None and own_operation is not None:
  stage_target=target.tolist();r['doorOperationTarget']=dict(doorId=own_operation['doorId'],openFlag=own_operation.get('openFlag'),stepId=own_operation['stepId'])
  if not operation:operation=own_operation.get('instruction')
 if stage_target is None and waygate:stage_target=target.tolist()
 if stage_target is None and live_snapped is not None:stage_target=live_snapped
 navigation_target=stage_target if stage_target is not None else (cp.tolist() if continuation and r['state']=='ready' else original_target.tolist())
 r.update(topology='native_adjacency_and_defined_links',automaticTraversalLinks=0,map=world,target=navigation_target,operation=operation,loadMs=(loaded-began)*1000,searchMs=(time.perf_counter()-loaded)*1000,polygons=len(graph.polys),cacheFiles=len(files),graphSources={f.absolute().relative_to(ROOT.parent.absolute()).as_posix():f.stat().st_mtime_ns for f in files},compiledGraph=bool(getattr(graph,'compiled_cache_hit',False)),stitched=graph.stitched)
 if stage_target is not None:r['finalTarget']=original_target.tolist()
 if waygate:
  r['waygate']=waygate
  if gate.get('arrival') is not None:r['transportDestination']=gate['arrival']
 return r
HANDOFF_WALK_RADIUS=300.0
TARGET_SNAP_H=6.0;TARGET_SNAP_V=1.0;TERMINAL_TARGET_TOLERANCE=1.5;PARTIAL_ROUTES=False;PARTIAL_NEAR_METERS=150.0
PLAN_BUDGET=float(__import__("os").environ.get("PLAN_BUDGET","20"))
def _try_midlink_rejoin(req,world,start,target,plan_once_fn):
 """When start lies off-navmesh along a released multi-point traversal-link (e.g. Z6 coffin descent), rejoin midway."""
 if req.get('_inMidlinkRejoin') or req.get('liveTarget'):return None
 tmap=str(req.get('targetMap') or req.get('map') or '')
 if not tmap:return None
 tw,_=normalize(tmap,req['target'])
 if tw!=world and not same_siofra_frame(tw,world):return None
 registry=ROOT.parent/'guides/traversal-links.json'
 if not registry.exists():return None
 data=_json_cached(registry,'utf8')
 gid=str(req.get('goalId') or '')
 open_flags=set(req.get('openEntranceFlags') or ())
 blocked_ids={x.get('id') if isinstance(x,dict) else x for x in (req.get('blockedTransitions') or ()) if (x.get('id') if isinstance(x,dict) else x) is not None}
 policy=req.get('policy') or {}
 allowed_tr=policy.get('allowedTransitions')
 allowed_set=set(allowed_tr) if isinstance(allowed_tr,list) else None
 max_drop=policy.get('maxAutomaticDrop')
 best=None
 for link in data.get('links',()):
  if (link.get('map')!=world and not same_siofra_frame(link.get('map',''),world)) or link.get('status')!='released':continue
  if link.get('id') in blocked_ids:continue
  lkind=str(link.get('kind') or 'walk_gap')
  if allowed_set is not None and lkind not in allowed_set:continue
  if isinstance(max_drop,(int,float)) and math.isfinite(max_drop) and lkind in ('drop','drop_move'):
   lf,lt=link.get('from'),link.get('to')
   if isinstance(lf,list) and isinstance(lt,list) and len(lf)==3 and len(lt)==3 and (lf[1]-lt[1])>float(max_drop)+0.05:continue
  if (link.get('collisionAudit') or {}).get('source')=='hkx' and link['collisionAudit'].get('state')=='blocked':continue
  if link.get('goalIds') and (not gid or gid not in link['goalIds']):continue
  if link.get('requiredOpenFlag') and link['requiredOpenFlag'] not in open_flags:continue
  if any(str(fl) not in open_flags or '!'+str(fl) in open_flags for fl in (link.get('requiredOpenFlags') or ())):continue
  if (link.get('kind')=='spring' or link.get('requiresTorrent') or link.get('requiresMounted')) and (req.get('torrentUnavailable') or link.get('torrentForbidden') or _ow_torrent_zone_forbidden(world,link.get('from'))):continue
  pts=link.get('points')
  if not isinstance(pts,list) or len(pts)<4:continue
  if str(world).startswith(('m60','m61')):
   _sk_ml=list(link.get('segmentKinds') or [lkind]*(len(pts)-1))
   import ernav_stages as _es_drop_guard
   if len(_sk_ml)!=len(pts)-1 or any(k not in _es_drop_guard._CURATED_DROP_EXEMPT_KINDS for k in _sk_ml):
    if not _es_drop_guard._curated_drop_segment_safe(world,link,pts,_sk_ml,{str(x) for x in open_flags}):continue
  # Find closest point along intermediate polyline pts[0..len-2]
  s_arr=np.asarray(start,float)
  for i in range(len(pts)-1):
   p0=np.asarray(pts[i],float);p1=np.asarray(pts[i+1],float)
   ab=p1-p0;d2=float(ab@ab)
   t_seg=0.0 if d2<1e-9 else max(0.0,min(1.0,float((s_arr-p0)@ab)/d2))
   q=p0+ab*t_seg
   dh=float(math.hypot(q[0]-s_arr[0],q[2]-s_arr[2]))
   dv=float(abs(q[1]-s_arr[1]))
   d3=float(np.linalg.norm(q-s_arr))
   if dh<=4.5 and dv<=2.5 and d3<=5.0:
    prio=(0 if link.get('fieldVerified') else 1,0 if (gid and gid in (link.get('goalIds') or ())) else 1,d3)
    if best is None or prio<best[0]:best=(prio,link,i,q.tolist())
 if best is None:return None
 _,link,seg_i,q_pt=best
 pts=link['points']
 prefix=[[float(start[0]),float(start[1]),float(start[2])]]
 if math.dist(prefix[-1],q_pt)>=0.15:prefix.append([round(v,3) for v in q_pt])
 for p in pts[seg_i+1:]:
  pf=[float(p[0]),float(p[1]),float(p[2])]
  if math.dist(prefix[-1],pf)>=0.05:prefix.append(pf)
 doors=project_doors(req,world,{})
 if any(crosses_door(a0,b0,d) for a0,b0 in zip(prefix,prefix[1:]) for d in doors):return None
 link_end=list(link['to'])
 if math.dist(link_end,target)<=1.5:
  tail_pts=[link_end,[float(target[0]),float(target[1]),float(target[2])]]
  if any(crosses_door(tail_pts[0],tail_pts[1],d) for d in doors):return None
  tail_acts=[]
 else:
  tail_req=dict(req,map=world,start=link_end,bounds=None,_inMidlinkRejoin=True)
  tail=plan_once_fn(tail_req)
  if not isinstance(tail,dict) or tail.get('state')!='ready' or not tail.get('points'):return None
  tail_pts=list(tail['points'])
  tail_acts=list(tail.get('actions') or ())
 full_pts=list(prefix)
 for p in tail_pts[1:]:
  pf=[float(p[0]),float(p[1]),float(p[2])]
  if math.dist(full_pts[-1],pf)>=0.05:full_pts.append(pf)
 if len(full_pts)<2 or math.dist(full_pts[-1],target)>2.0:return None
 act=dict(kind=link.get('kind','walk_gap'),id=link['id'],source=link['id'],**{'from':prefix[0],'to':prefix[-1]})
 if link.get('instruction'):act['instruction']=link['instruction']
 if link.get('damageExpected') is True:act['damageExpected']=True
 return dict(state='ready',topology='native_adjacency_and_defined_links',automaticTraversalLinks=0,
             map=world,target=[float(target[0]),float(target[1]),float(target[2])],
             points=full_pts,actions=[act,*tail_acts],operation=link.get('instruction') or None,midlinkRejoin=link['id'])

def _plan(req):
 checkpoint()
 try:
  from ernav_router import ERNAV_PRIMARY_TELEMETRY, resolve_ernav_mode
  if resolve_ernav_mode(req)=='primary':ERNAV_PRIMARY_TELEMETRY['legacyPlanCalls']+=1
 except Exception:pass
 from regional_roads import load as load_road,save as save_road
 world,a=normalize(req['map'],req['start'])
# 2026-10-15 Fort Haight: a disconnected result went on to margin widening + grace recovery for minutes.
 # Fail fast: optional fallbacks only run while inside PLAN_BUDGET seconds.
 import time as _t;t0=_t.monotonic();over=lambda:_t.monotonic()-t0>PLAN_BUDGET
 cached=load_road(req,world,a,plan_once,ROOT) if world.startswith(('m60_','m61_')) and not req.get('liveTarget') else None
 if cached is not None:return cached
 if world.startswith(('m60_','m61_')):
  import planner_jobs as _pj0
  _pdl0=_pj0._deadline;_pj0._deadline=min(_pdl0,t0+PLAN_BUDGET) if _pdl0 is not None else t0+PLAN_BUDGET
  try:result=plan_once(req)
  except _pj0.DeadlineExceeded:result=dict(state='navmesh_disconnected',points=[],map=world,planBudgetExceeded=True)
  finally:_pj0._deadline=_pdl0
 else:result=plan_once(req)
 if result.get('state') in ('navmesh_disconnected','endpoint_off_navmesh') and not over():
  from collision_fallback import live as collision_fallback
  generated,proof=collision_fallback(req,ROOT)
  if generated is not None:
   generated['collisionRecovery']=proof
   return generated
  if proof.get('state') not in ('disabled','collision_scene_not_applicable'):
   result['collisionRecovery']=proof
 if result.get('state') in ('navmesh_disconnected','endpoint_off_navmesh') and not over():
  world_m,a_m=normalize(req['map'],req['start']);_,b_m=normalize(req['targetMap'],req['target'])
  rejoined=_try_midlink_rejoin(req,world_m,a_m,b_m,plan_once)
  if rejoined is not None:return rejoined
 # A lake/cliff road can leave the rectangle between player and destination.
 # Widen only the bounded static-map search, never fabricate a jump/drop edge.
 world,a=normalize(req['map'],req['start']);tw,b=normalize(req['targetMap'],req['target'])
 if world==tw and world.startswith(('m60_','m61_')) and req.get('bounds') is None and result.get('state')=='navmesh_disconnected':
  import planner_jobs as _pj
  for margin in (2,3):
   if over():result['planBudgetExceeded']=True;break
   _pdl=_pj._deadline;_pj._deadline=min(_pdl,t0+PLAN_BUDGET) if _pdl is not None else t0+PLAN_BUDGET
   try:
    result=plan_once(dict(req,regionalMargin=margin))
    result['regionalSearchMargin']=margin
   except _pj.DeadlineExceeded:
    result['planBudgetExceeded']=True;break
   finally:_pj._deadline=_pdl
   if result.get('state')!='navmesh_disconnected':break
 if world.startswith(('m60_','m61_')) and result.get('state')=='ready' and not req.get('liveTarget'):save_road(req,result,ROOT)
 # Partial line to the end of the verified network (16:08 coast camp): when the target is close, a real line beats a teleport hint.
 partial=None
 if result.get('state')=='navmesh_disconnected' and not over():
  global PARTIAL_ROUTES
  PARTIAL_ROUTES=True
  try:
   partial=plan_once(req)
  finally:PARTIAL_ROUTES=False
  if not(partial.get('state')=='ready' and partial.get('partialRoute')):partial=None
  # A partial line is diagnostic only. It must not bypass the grace advice
  # check and then be rejected later without any recovery explanation.
 if result.get('state') in ('navmesh_disconnected','endpoint_off_navmesh','different_coordinate_world') and not over():
  from grace_recovery import recover
  result=recover(req,result,normalize,plan_once,over)
 if partial is not None and result.get('state')=='navmesh_disconnected':
  partial['originalFailure']=result['state']
  for field in ('recovery','recoveryChecks','planBudgetExceeded','collisionRecovery'):
   if field in result:partial[field]=result[field]
  if result.get('recovery'):partial['operation']=result.get('operation')
  result=partial
 return result

def _handoff_grace(handoff,operation):
 hid=str(handoff.get('id',''))
 if hid.startswith('marker.'):return None
 flag=str(handoff.get('requiredOpenFlag') or '').strip()
 if not (flag.isdigit() and len(flag)==5 and flag.startswith('7')):return None
 m=re.search(r'「([^」]+)」赐福',operation or '')
 if not m:return None
 return dict(flag=flag,name=m.group(1).strip())

def _no_map_warp_active(req):
 flags=set(req.get('openEntranceFlags') or [])
 if not flags:return False
 f=ROOT.parent/'guides/torrent-unavailable-flags.json'
 return bool(f.exists() and set(_json_cached(f,'utf-8-sig').get('flags',[]))&flags)

def _grace_handoff_after_disconnect(req,result):
 # Claude 2026-10-21: a grace-warp handoff (travel-handoffs id 'grace.*', claude/tools/grace_handoff.py) is offered only when the local
 # walk from where the player stands is disconnected; a reachable walk is always preferred.
 if result.get('state') not in ('navmesh_disconnected','different_coordinate_world'):return None
 if _no_map_warp_active(req):return None
 f=ROOT.parent/'guides/travel-handoffs.json'
 if not f.exists():return None
 world,start=normalize(req['map'],req['start'])
 for h in json.loads(f.read_text(encoding='utf8'))['handoffs']:
  grace=str(h.get('id','')).startswith(('grace.','agy.handoff.','marker.'))
  if not (grace or h.get('afterDisconnectOnly')) or req.get('goalId') not in h.get('goalIds',[]):continue
  # Claude 2026-11-03 (Codex ACC-C30 20261102T212129Z): grace hand-overs keep their completion too, so a used grace is never offered again
  if h.get('id') in req.get('completedHandoffs',[]):continue
  if not grace:   # afterDisconnectOnly region handoffs keep their source region (Claude 2026-10-28)
   src=h.get('fromRegion')
   if src and (world!=src['map'] or any(start[i]<src['min'][i] or start[i]>src['max'][i] for i in range(3))):continue
  if h.get('requiredOpenFlag') and h['requiredOpenFlag'] not in req.get('openEntranceFlags',[]):continue
  if any(flag not in (req.get('openEntranceFlags') or ()) for flag in (h.get('requiredOpenFlags') or ())):continue
  # Claude 2026-11-01 (ticket 20261101-175659): never inside an arrival map (the dungeon itself), as in plan()'s hand-over loop
  arr_maps=h.get('arrivalMaps',[])
  if world in arr_maps or req.get('map') in arr_maps:continue
  if h.get('id')=='grace.goal.native.pickup.11057100.73450' and world=='m60_00_00_00' and 11750.0<=start[0]<=12350.0 and 920.0<=start[1]<=1080.0 and 12750.0<=start[2]<=13350.0:continue
  box=h['arrivalRegion']
  if in_box_frame(world,box['map']) and all(box['min'][i]<=start[i]<=box['max'][i] for i in range(3)):continue
  # R225 (Tickets 8bc30fe4 / 88f35673): Never trap a player already in the same overworld & same elevation tier (<=6m)
  # and strictly closer to the target than the handoff grace in a pointless warp-back loop (still allows cliff-tier handoffs).
  if grace and world in ('m60_00_00_00','m61_00_00_00') and req.get('targetMap') and isinstance(req.get('target'),(list,tuple)) and len(req['target'])==3 and in_box_frame(world,box['map']):
   tw_g,tgt_g=normalize(req['targetMap'],req['target'])
   if tw_g==world and abs(start[1]-tgt_g[1])<=6.0:
    box_mid=[(box['min'][i]+box['max'][i])*0.5 for i in range(3)]
    d_player=math.dist(start,tgt_g)
    d_grace=math.dist(box_mid,tgt_g)
    if d_grace>40.0 and d_player<d_grace*0.75:continue
  op=h['instruction']
  reply=dict(state='travel_handoff',points=[],operation=op,reason='grace_handoff_after_disconnect')
  hg=_handoff_grace(h,op)
  if hg:reply['handoffGrace']=hg
  return reply
 return None

def _torrent_state(req):
 # Claude 2026-10-31 (仪典镇封印监牢): Torrent cannot be summoned while a flag of data/guides/torrent-unavailable-flags.json is on (the HUD
 # sends it in openEntranceFlags through a link's watchFlags); Torrent links are then skipped exactly as for torrentUnavailable.
 if req.get('torrentUnavailable'):return
 f=ROOT.parent/'guides/torrent-unavailable-flags.json'
 if f.exists() and set(json.loads(f.read_text(encoding='utf-8-sig')).get('flags',[]))&set(req.get('openEntranceFlags') or []):req['torrentUnavailable']=True

def _ow_torrent_zone_forbidden(world,pt_guide):
 if world not in ('m60_00_00_00','m61_00_00_00'):return False
 try:
  import ernav_router as _er
  return bool(_er.is_ow_point_torrent_forbidden(pt_guide))
 except Exception:
  return False

def _unsafe_approach_advice(req):
 # Only the documented side of a hazardous approach is suppressed. After the
 # player reaches the safe level, normal planning starts from their real position.
 f=ROOT.parent/'guides/travel-handoffs.json'
 if not f.exists():return None
 for rule in _json_cached(f).get('unsafeApproaches',()):
  if req.get('goalId') not in rule['goalIds'] or req.get('targetKind') not in ('item','pickup_approach','treasure'):continue
  def inside(map_id,point,box):
   if not map_id or not isinstance(point,list) or len(point)!=3:return False
   frame,pos=normalize(map_id,point)
   return frame==box['map'] and all(lo<=v<=hi for lo,v,hi in zip(box['min'],pos,box['max']))
  if not inside(req.get('map'),req.get('start'),rule['fromRegion']):continue
  if not inside(req.get('targetMap'),req.get('target'),rule['targetRegion']):continue
  flag=rule['referenceGraceFlag'];name=rule['referenceGraceName']
  warp=flag in (req.get('openEntranceFlags') or ()) and not _no_map_warp_active(req)
  reply=dict(state='travel_handoff',points=[],map=rule['fromRegion']['map'],reason='unsafe_approach',operation=rule['availableInstruction'] if warp else rule['instruction'])
  if warp:reply['handoffGrace']=dict(flag=flag,name=name)
  return reply
 return None

def _arrival_interaction_stage(req):
 # Continue a completed geographic handoff with its local interaction while native arrival flags are still closed.
 if req.get('targetKind')!='travel' or not req.get('goalId'):return None
 handoff_file=ROOT.parent/'guides/travel-handoffs.json'
 if not handoff_file.is_file():return None
 flags=set(req.get('openEntranceFlags') or ())
 for h in _json_cached(handoff_file,'utf8').get('handoffs',()):
  stage=h.get('arrivalInteraction')
  if not stage or req['goalId'] not in h.get('goalIds',()):continue
  world,start=normalize(req['map'],req['start']);tw,_=normalize(req['targetMap'],req['target'])
  if world==tw or '!'+stage['arrivalFlag'] not in flags:continue
  english=str(req.get('lang') or '').lower().startswith('en')
  if stage['destinationGraceFlag'] in flags:
   if _no_map_warp_active(req):continue
   return {'state':'travel_handoff','points':[],'operation':stage['unlockedEn' if english else 'unlocked'],'handoffGrace':{'flag':stage['destinationGraceFlag'],'title':stage['destinationEn' if english else 'destination']}}
  if str(h.get('requiredOpenFlag')) not in flags or any('!'+str(f) not in flags for f in stage['requiredClosedFlags']):continue
  region=h['arrivalRegion']
  if not in_box_frame(world,region['map']) or not all(region['min'][i]<=start[i]<=region['max'][i] for i in range(3)):continue
  if str(stage.get('transitionFlag')) in flags:
   return {'state':'travel_handoff','points':[],'operation':stage['waitingEn' if english else 'waiting']}
  local=dict(req,targetMap=stage['map'],target=stage['position'],targetKind='interaction-grace',continuation=None,bounds=None)
  result=plan(local)
  if result.get('state')=='ready' and not result.get('operation'):
   result=dict(result,operation=stage['instructionEn' if english else 'instruction'])
  return result
 return None


def _lift_unlock_target_override(req):
 """Tickets 20261205-163917-1de47f22 & 20261205-165054-01c5a46d:
 For one-way bottom-unlocked lifts (platformBottomPosition in lift-links.json), inspect live dockState:
 - dockState == 'b' (platform docked at lower landing, safe): route directly onto the center pressure plate;
 - dockState != 'b' (platform at upper landing / open shaft / moving / unknown): route safely to the lower call lever.
 """
 gid=req.get('goalId')
 if not gid:return req,None,None
 ll_path=ROOT.parent/'guides/lift-links.json'
 if not ll_path.is_file():return req,None,None
 try:
  rows=json.loads(ll_path.read_text(encoding='utf-8-sig')).get('links') or []
 except Exception:
  return req,None,None
 match=next((r for r in rows if isinstance(r,dict) and r.get('unlockGoalId')==gid and r.get('platformBottomPosition')),None)
 if not match:return req,None,None
 live=next((l for l in (req.get('lifts') or ()) if isinstance(l,dict) and l.get('id')==match.get('id')),None)
 dock=(live.get('dockState') or live.get('state')) if live else None
 if dock=='b':
  plate=[float(v) for v in match['platformBottomPosition']]
  op='升降机已在下层：直接站上平台中央踩点即可启动并解锁（无需拉开关）。'
  return dict(req,target=plate),plate,op
 lever=[float(v) for v in match['toPosition']]
 op='升降机当前在上层（直接进入会踏空）：请先拉动入口旁的呼叫开关将平台降下，再站上踩点。'
 return dict(req,target=lever),None,op


_DAMAGE_WARNING_CUES=('掉血','掉一截血','掉少量血','掉三到五成血','掉约','摔落伤害','跌落伤害','长尾猫护符','补满血','保持血量','fall damage')
_DAMAGE_DEFAULT_INSTRUCTION='前方路段可能掉血，请保持满血并留意落脚。'
def _damage_link_instructions():
 reg=ROOT.parent/'guides/traversal-links.json'
 if not reg.exists():return {}
 data=_json_cached(reg,'utf8')
 out={}
 for l in data.get('links') or ():
  lid=str(l.get('id') or '').strip()
  if not lid:continue
  inst=str(l.get('instruction') or '').strip()
  if l.get('damageExpected') is True:
   out[lid]=inst or _DAMAGE_DEFAULT_INSTRUCTION
  elif inst and any(cue in inst for cue in _DAMAGE_WARNING_CUES):
   out[lid]=inst
 return out
def _damage_expected_operation(result):
 """QA P1-4 / R215: promote any damageExpected / fall-damage-warning traversal-link to top-level operation & action damageExpected flag."""
 if not isinstance(result,dict):return None
 actions=result.get('actions') or ()
 if not actions:return None
 dmg_map=None
 first_op=None
 for a in actions:
  if not isinstance(a,dict):continue
  inst=str(a.get('instruction') or '').strip()
  if a.get('damageExpected') is True or (inst and any(cue in inst for cue in _DAMAGE_WARNING_CUES)):
   a['damageExpected']=True
   if not first_op:first_op=inst or _DAMAGE_DEFAULT_INSTRUCTION
   continue
  if dmg_map is None:dmg_map=_damage_link_instructions()
  for cand in (str(a.get('id') or ''),str(a.get('source') or ''),str(a.get('id') or '').rsplit(':',1)[0]):
   if cand and cand in dmg_map:
    a['damageExpected']=True
    if not inst:a['instruction']=dmg_map[cand]
    if not first_op:first_op=dmg_map[cand]
    break
 return first_op
_ROLD_UPPER_HALL_GOALS=frozenset((
 'native.pickup.30207000','geo.m30_20_00_00:10099928:9000','native.pickup.30207900','native.pickup.30207010',
 'geo.m30_20_00_00:10099928:9001','native.pickup.30207020','mechanism.m30_20_00_00.boss-lever.30200540',
 'native.pickup.30207030','native.pickup.30207040','boss.30200810','native.pickup.30207910',
 'native.pickup.30207060','geo.m30_20_00_00:10099928:9002','native.pickup.30207050','native.grace.73020',
))
def _rold_upper_hall_to_secret_medallion(req):
 # R225 (Ticket ext-20261209-170956-9bc61ed3): Player already in Grand Lift of Rold upper hall (m60_49_53_00, Y~1568m)
 # heading to Hidden Path to the Haligtree (m30_20_00_00). Never prompt to warp to '洛德大升降机'; route straight onto the
 # upper circular platform center to ride down to the lower hall, then toggle action to '高举秘密符节'.
 if req.get('goalId') not in _ROLD_UPPER_HALL_GOALS:return None
 if not req.get('map') or not isinstance(req.get('start'),(list,tuple)) or len(req['start'])!=3:return None
 world,start=normalize(req['map'],req['start'])
 if world!='m60_00_00_00':return None
 if not (12500.0<=start[0]<=12560.0 and 1540.0<=start[1]<=1595.0 and 13490.0<=start[2]<=13580.0):return None
 plat_local=[-19.95,1568.72,-38.78]
 _,plat_w=normalize('m60_49_53_00',plat_local)
 op='你当前已在洛德大升降机上层（巨人山顶侧）：站上圆形升降台中央先降回底层，到底层后再在升降台中央切换动作选择「高举秘密符节」，即可进入通往圣树的密道。'
 if math.dist(start,plat_w)<=8.0:
  pts=[[float(v) for v in start],[float(v) for v in plat_w]]
 else:
  sub=dict(req,targetMap='m60_49_53_00',target=plat_local,goalId='__rold_upper_platform__',bounds=None,continuation=None)
  res_sub=_plan_with_corridor(sub)
  pts=res_sub.get('points') if isinstance(res_sub,dict) and res_sub.get('state')=='ready' and res_sub.get('points') else [[float(v) for v in start],[float(v) for v in plat_w]]
 return {
  'state':'ready',
  'map':'m60_00_00_00',
  'target':[float(v) for v in plat_w],
  'points':pts,
  'actions':[],
  'searchMs':0.5,
  'operation':op,
  'engine':'ernav_overworld_primary',
  'geometrySource':'composed',
 }
def plan(req):
 arrival=_arrival_interaction_stage(req)
 if arrival is not None:return arrival
 from nav_i18n import localize_reply
 rold_upper=_rold_upper_hall_to_secret_medallion(req)
 if rold_upper is not None:return localize_reply(rold_upper,lang=req.get('lang'))
 advice=_unsafe_approach_advice(req)
 if advice is not None:return localize_reply(advice,lang=req.get('lang'))
 req,_lift_plate_pt,_lift_op_hint=_lift_unlock_target_override(req)
 _torrent_state(req)
 import planner_jobs
 from grace_recovery import eligible,bounded_recover,explain_unverified
 outer=planner_jobs._deadline;can_recover=eligible(req)
 # Reserve recovery time INSIDE the worker's existing limit, not after it.
 if can_recover and outer is not None:
  now=time.monotonic();planner_jobs._deadline=outer-min(26,max(0,(outer-now)*.2))
 try:
  try:result=_plan_with_corridor(req)
  except planner_jobs.DeadlineExceeded:
   published=_grace_handoff_after_disconnect(req,{'state':'navmesh_disconnected'})
   if published:return localize_reply(dict(published,reason='grace_handoff_after_budget'),lang=req.get('lang'))
   if not can_recover:raise
   result=dict(state='planner_timeout',points=[],planBudgetExceeded=True)
 finally:planner_jobs._deadline=outer
 static=_grace_handoff_after_disconnect(req,dict(result,state='navmesh_disconnected') if result.get('state')=='planner_timeout' else result)
 if static:
  if result.get('ernav') and 'ernav' not in static:static['ernav']=result['ernav']
  return localize_reply(static,lang=req.get('lang'))
 if can_recover and result.get('state') in ('navmesh_disconnected','endpoint_off_navmesh','different_coordinate_world','planner_timeout') and not result.get('recovery'):
  from ernav_router import plan_ernav_primary, resolve_ernav_mode
  _er_mode=resolve_ernav_mode(req) if (ROOT.parent/'guides/ernav-regions.json').is_file() else 'off'
  if _er_mode=='primary':
   _leg_fn=lambda r:plan_ernav_primary(r,mode='primary') or {'state':'navmesh_disconnected','points':[]}
   result=bounded_recover(req,result,normalize,_leg_fn)
  else:
   result=bounded_recover(req,result,normalize,plan_once)
 if result.get('state')=='ready' and _lift_op_hint:
  pts_r=result.get('points')
  if _lift_plate_pt is not None and isinstance(pts_r,list) and pts_r:
   last_pt=pts_r[-1]
   if math.hypot(float(last_pt[0])-_lift_plate_pt[0],float(last_pt[2])-_lift_plate_pt[2])<=5.0 and abs(float(last_pt[1])-_lift_plate_pt[1])<=1.5:
    if math.hypot(float(last_pt[0])-_lift_plate_pt[0],float(last_pt[2])-_lift_plate_pt[2])>0.35:
     pts_r=list(pts_r)+[list(_lift_plate_pt)]
     result=dict(result,points=pts_r,target=list(_lift_plate_pt))
  result=dict(result,operation=_lift_op_hint)
 if result.get('state')=='ready':
  _dmg_op=_damage_expected_operation(result)
  if _dmg_op:
   result=dict(result,damageExpected=True)
   if not result.get('operation'):result['operation']=_dmg_op
 if result.get('state')=='ready' and result.get('geometrySource') in ('baked','supplemented'):
  # A staged or cross-world route may have inherited the tail's metadata.
  from ernav_router import _wire_points_hash
  if result.pop('geometryPointsSha256',None)!=_wire_points_hash(result.get('points') or []):
   result['geometrySource']='composed'
 return localize_reply(explain_unverified(req,result),lang=req.get('lang'))

def _plan_with_corridor(req):
 result=_plan_with_corridor_checked(req)
 from recorded_approaches import pending_pose
 pose_wait=pending_pose(ROOT,req,result)
 if pose_wait is not None:return pose_wait
 from collapse_support import blocked as unsupported_slab
 if unsupported_slab(ROOT,req,result):
  return dict(state='travel_handoff',points=[],map=result.get('map'),target=result.get('target'),reason='unsupported_collapse_floor',operation='上层地板已塌或状态未核实。下层钥匙门打开后可从另一侧绕行，勿横穿塌口。')
 return result

def _plan_with_corridor_checked(req):
 from ernav_router import plan_ernav_primary, plan_ernav_rescue, resolve_ernav_mode
 _dev_strict=__import__('os').environ.get('ERNAV_DEV_STRICT')=='1'
 ernav_mode=resolve_ernav_mode(req) if (ROOT.parent/'guides/ernav-regions.json').is_file() else 'off'
 if ernav_mode=='off':
  from carriage_patrols import plan_carriage_patrol
  car_hit=plan_carriage_patrol(req,_plan_with_corridor)
  if car_hit is not None:return car_hit
 ernav_miss=None
 if ernav_mode=='primary' and not _dev_strict and not req.get('_recordedJoin'):
  from recorded_approaches import route as recorded_route
  observed=recorded_route(req,ROOT,_plan_with_corridor)
  if observed is not None:return observed
 if ernav_mode=='primary':
  ernav_hit=plan_ernav_primary(req,mode='primary')
  if _dev_strict:
   if ernav_hit is not None:
    ernav_hit.pop('ernavAuthoritative',None)
    ernav_hit.pop('ernavHardBlock',None)
    return ernav_hit
   return dict(state='navmesh_disconnected',points=[],map=req.get('map',''))
  if ernav_hit is not None and (ernav_hit.get('state')=='ready' or ernav_hit.get('ernavHardBlock') or (ernav_hit.get('state')=='travel_handoff' and (ernav_hit.get('ernavAuthoritative') or req.get('map')!=req.get('targetMap')))):
   ernav_hit.pop('ernavAuthoritative',None)
   ernav_hit.pop('ernavHardBlock',None)
   return ernav_hit
  ernav_miss=ernav_hit
 if ernav_mode=='whitelist':
  ernav_hit=plan_ernav_primary(req,mode='whitelist')
  if ernav_hit is not None and (ernav_hit.get('state')=='ready' or ernav_hit.get('ernavAuthoritative')):
   ernav_hit.pop('ernavAuthoritative',None)
   return ernav_hit
 result=_plan(req)
 # NAV-CORRIDOR-1 (user 2026-10-20 18:09 "按理也能生成导航"): the step corridor only narrows the search. When the player is
 # outside it (failed jump, wrong turn) or the corridor holds no connection, plan again on the whole loaded map.
 if req.get('bounds') is not None and (result.get('state') in ('outside_selected_corridor','navmesh_disconnected') or result.get('partialRoute')):
  wide=_plan(dict(req,bounds=None))
  if wide.get('state')=='ready':wide['corridorWidened']=result.get('state');result=wide
 if result.get('state')=='ready':
  # Claude 2026-10-20 (user 11:49): mark actions whose source has no generic rule id; the arrow DLL draws them orange.
  from link_provenance import annotate as annotate_provenance
  annotate_provenance(result)
  points=result.get('points',[]);target=result.get('target')
  remaining=math.dist(points[-1],target) if points and target else float('inf')
  if result.get('partialRoute') or remaining>2:
   result=dict(state='navmesh_disconnected',points=[],map=result.get('map'),target=target,
               reason='incomplete_route_rejected',remainingMeters=result.get('remainingMeters',remaining),
               verifiedPrefixPoints=len(points),collisionRecovery=result.get('collisionRecovery'),recovery=result.get('recovery'),recoveryChecks=result.get('recoveryChecks',[]),planBudgetExceeded=result.get('planBudgetExceeded',False),operation=result.get('operation') if result.get('recovery') else '当前通路未连接到目标，导航暂停；不要从通路尽头直接下落。')
 if ernav_mode in ('fallback','whitelist','primary') and result.get('state') in ('navmesh_disconnected','endpoint_off_navmesh','cache_missing'):
  rescued=plan_ernav_rescue(req,mode=ernav_mode,rescued_from=result.get('state'))
  if rescued is not None and rescued.get('state')=='ready':
   return rescued
 if result.get('state')=='cache_missing' and ernav_miss is not None:
  ernav_miss.pop('ernavAuthoritative',None)
  ernav_miss.pop('ernavHardBlock',None)
  return ernav_miss
 if result.get('state')=='ready':
  if ernav_mode=='primary' and not _dev_strict:
   result['engine']='ernav_fallback'
   result['ernavRegion']=(ernav_miss or {}).get('ernavRegion') or ((ernav_miss or {}).get('ernav') or {}).get('region') or ''
   try:
    with open(ROOT.parents[2]/'work/ernav-live-fallbacks.jsonl','a',encoding='utf-8') as _lf:
     _lf.write(json.dumps({'at':time.time(),'goalId':req.get('goalId'),'map':req.get('map'),'start':req.get('start'),'targetMap':req.get('targetMap'),'target':req.get('target'),'ernavState':(ernav_miss or {}).get('state')},ensure_ascii=False)+'\n')
   except Exception:
    pass
  else:
   result.setdefault('engine','legacy')
 return result


def _check_startup_manifest(lab_root=None):
 """Verify loaded navigation scripts & core guide data match content-release.json (QA P0-1)."""
 import hashlib
 base=pathlib.Path(lab_root) if lab_root is not None else pathlib.Path(__file__).resolve().parents[1]
 cr_p=base/'data/guides/content-release.json'
 if not cr_p.is_file():
  return {'ok':True,'skipped':True,'reason':'no_content_release'}
 try:
  cr=json.loads(cr_p.read_bytes())
 except Exception as exc:
  return {'ok':False,'error':str(exc),'mismatches':['content-release.json']}
 files=cr.get('files') or {}
 watch=[k for k in files if k.startswith('navigation/') or k in (
  'data/guides/library.json','data/guides/visit-plans.json','data/guides/traversal-links.json',
  'data/guides/travel-handoffs.json','data/guides/cyclic-transports.json','data/guides/door-interaction-policy.json')]
 mismatches=[]
 for rel in watch:
  p=base/rel
  if not p.is_file():
   mismatches.append(rel+':missing')
   continue
  if hashlib.sha256(p.read_bytes()).hexdigest()!=files[rel]:
   mismatches.append(rel)
 return {'ok':not mismatches,'release':cr.get('name'),'checked':len(watch),'mismatches':mismatches}

_ACTIVE_MANIFEST_DRIFT=None

def _enforce_startup_manifest(lab_root=None,strict=None):
 global _ACTIVE_MANIFEST_DRIFT
 mchk=_check_startup_manifest(lab_root)
 if strict is None:
  strict=__import__('os').environ.get('ROUTE_SERVER_STRICT_MANIFEST','0')=='1'
 if mchk.get('skipped') or mchk.get('ok'):
  _ACTIVE_MANIFEST_DRIFT=None
  return mchk
 mm=list(mchk.get('mismatches') or [])
 notice=f"⚠️ 导航清单漂移：{len(mm)} 项文件与 {mchk.get('release') or 'content-release.json'} 不一致（{', '.join(mm[:3])}），请等待热更新完成或重启 HUD"
 _ACTIVE_MANIFEST_DRIFT={'ok':False,'release':mchk.get('release'),'checked':mchk.get('checked',0),'mismatches':mm,'notice':notice}
 if strict:
  print(f"[ROUTE_SERVER_MANIFEST] REFUSE_START release={mchk.get('release')} mismatches={len(mm)}: {mm[:8]}",file=sys.stderr,flush=True)
  raise SystemExit(2)
 return _ACTIVE_MANIFEST_DRIFT

_STARTED_AT_ISO=__import__('datetime').datetime.now(__import__('datetime').timezone(__import__('datetime').timedelta(hours=8))).isoformat(timespec='seconds')
_HEALTH_CACHE=None

def _sha256_file(path):
 import hashlib
 try:
  return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
 except OSError:
  return None

def health_info(lab_root=None,refresh=False):
 """Return runtime identity & manifest health proof (Opus P0-2 / P1-1)."""
 global _HEALTH_CACHE
 if _HEALTH_CACHE is not None and not refresh and lab_root is None:
  return dict(_HEALTH_CACHE,manifestDrift=_ACTIVE_MANIFEST_DRIFT)
 base=pathlib.Path(lab_root) if lab_root is not None else pathlib.Path(__file__).resolve().parents[1]
 cr_p=base/'data/guides/content-release.json'
 rel_name=None
 rel_sha=_sha256_file(cr_p)
 if cr_p.is_file():
  try:rel_name=json.loads(cr_p.read_bytes()).get('name')
  except Exception:rel_name=None
 mchk=_check_startup_manifest(base)
 info={
  'state':'ok',
  'health':True,
  'releaseName':rel_name,
  'releaseSha256':rel_sha,
  'routerSha256':_sha256_file(base/'navigation/ernav_router.py'),
  'stagesSha256':_sha256_file(base/'navigation/ernav_stages.py'),
  'routeServerSha256':_sha256_file(base/'navigation/route_server.py'),
  'startedAt':_STARTED_AT_ISO,
  'pid':__import__('os').getpid(),
  'manifestOk':bool(mchk.get('ok')),
  'manifestChecked':int(mchk.get('checked') or 0),
  'manifestMismatches':list(mchk.get('mismatches') or []),
  'manifestDrift':_ACTIVE_MANIFEST_DRIFT,
 }
 if lab_root is None:
  _HEALTH_CACHE=dict(info)
 return info

def _write_startup_health_log(info,lab_root=None):
 base=pathlib.Path(lab_root) if lab_root is not None else pathlib.Path(__file__).resolve().parents[1]
 log_dir=base/'logs'
 try:
  log_dir.mkdir(parents=True,exist_ok=True)
  tmp=log_dir/f"route-server-health.{info.get('pid',0)}.tmp"
  dst=log_dir/'route-server-health.json'
  tmp.write_text(json.dumps(info,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
  __import__('os').replace(tmp,dst)
 except Exception:
  pass

def _prewarm_offline_nav():
 import planner_jobs as _pj
 t0=time.monotonic()
 _pj.set_stage('prewarming')
 shards_ready=False
 try:
  from ernav_router import _load_overworld_static, resolve_ernav_mode
  _pj.checkpoint()
  mode=resolve_ernav_mode({}) if (ROOT.parent/'guides/ernav-regions.json').is_file() else 'off'
  if mode!='off':
   st=_load_overworld_static('m60')
   shards_ready=bool(st and st.get('shards') is not None)
   _pj.checkpoint()
   _load_overworld_static('m61')
  _pj.checkpoint()
  return {'state':'prewarmed','shardsReady':shards_ready,'elapsedSeconds':round(time.monotonic()-t0,3)}
 finally:
  _pj.set_stage('')

def _prewarm_classic_dungeon(world,open_flags=()):
 """Checkpoint-preemptible background warmup of Classic fallback dungeon graph into route_server.cache (zero route diff)."""
 if not world or world.startswith(('m60_','m61_')):return 'skipped_overworld'
 checkpoint()
 import slim_formats as _sf
 _res_nm=lambda name:_sf.resolve_navmesh_file(ROOT/name)
 if any(world in g for g in SHARED_FRAMES):files=[f for g in SHARED_FRAMES if world in g for m in g if (f:=_res_nm(m+'.json')) is not None]
 else:files=[f] if (f:=_res_nm(world+'.json')) is not None else []
 transforms={}
 files=_classic_apply_phase_and_reviewed(world,files,transforms,open_flags)
 if files is None or not files:return 'cache_missing'
 separation_file=ROOT/'surface-separations.json'
 encounter_file=ROOT.parent/'guides/encounter-spawns.json'
 key=_classic_graph_key(world,files,transforms)
 checkpoint()
 if key in cache:
  _classic_cache_touch(key)
  return 'already_cached'
 checkpoint()
 disk=graph_location(ROOT,key,transforms)
 candidate=load_graph(disk,Graph)
 checkpoint()
 disk_hit=candidate is not None
 if candidate is None:
  checkpoint()
  candidate=build_graph(Graph,files,transforms,normalize,closest_tri)
  checkpoint()
  candidate.connect_recorded(world)
  checkpoint()
  if encounter_file.exists():
   encounters=json.loads(encounter_file.read_text(encoding='utf8'))
   expected=json.loads((ROOT/'source-manifest.json').read_text(encoding='utf8'))['exeHash']
   if encounters.get('exeHash','').lower()!=expected.lower():raise ValueError('Static encounter build mismatch')
   actors=[a for a in encounters['actors'] if a['map']==world]
   candidate.exposure=static_exposure(candidate.centers,actors)
   checkpoint()
  if separation_file.exists():
   separations=json.loads(separation_file.read_text(encoding='utf8'))
   expected=json.loads((ROOT/'source-manifest.json').read_text(encoding='utf8'))['exeHash']
   if separations['exeHash'].lower()!=expected.lower():raise ValueError('Wall separation build mismatch')
   candidate.separate_surfaces([r for r in separations['rules'] if r['map']==world])
   checkpoint()
  try:save_graph(disk,candidate)
  except OSError:pass
  checkpoint()
 candidate.compiled_cache_hit=disk_hit
 checkpoint()
 if not _classic_cache_insert(key,candidate,is_prefetch=True,protect_key=_LAST_ACTIVE_CLASSIC_KEY):
  return 'skipped_protected'
 return 'loaded_disk' if disk_hit else 'built'

def _prefetch_offline_nav(req):
 import planner_jobs as _pj
 t0=time.monotonic()
 _pj.set_stage('prefetching')
 try:
  from ernav_router import prefetch_map
  maps=[]
  if isinstance(req.get('maps'),list):
   maps=[str(m).strip() for m in req['maps'] if str(m or '').strip()]
  elif req.get('map'):
   maps=[str(req['map']).strip()]
  cur_map=str(req.get('currentMap') or '').strip() or None
  warm_classic=bool(req.get('warmClassic'))
  open_flags=tuple(req.get('openEntranceFlags') or ())
  results=[]
  for mid in maps[:4]:
   _pj.checkpoint()
   r=prefetch_map(mid,current_map=cur_map)
   if warm_classic and mid and not mid.startswith(('m60_','m61_')):
    _pj.checkpoint()
    try:
     r=dict(r,classicStatus=_prewarm_classic_dungeon(mid,open_flags=open_flags))
    except MemoryError:
     raise
    except Exception as _ex:
     if _ex.__class__.__name__ in ('Superseded','DeadlineExceeded'):raise
     r=dict(r,classicStatus='error',classicError=f'{_ex.__class__.__name__}: {_ex}')
   results.append(r)
  return {
   'state':'prefetched',
   'maps':[r.get('map') for r in results],
   'results':results,
   'elapsedSeconds':round(time.monotonic()-t0,3),
   'workerRetained':True,
  }
 finally:
  _pj.set_stage('')

def _plan_with_manifest_guard(req):
 if isinstance(req,dict) and (req.get('op') in ('health','/health') or req.get('path')=='/health' or req.get('health') is True):
  return health_info()
 if isinstance(req,dict) and (req.get('op')=='prewarm' or req.get('prewarm') is True):
  return _prewarm_offline_nav()
 if isinstance(req,dict) and (req.get('op')=='prefetch' or req.get('prefetch') is True):
  return _prefetch_offline_nav(req)
 res=plan(req)
 if isinstance(res,dict):
  h=health_info()
  extra={'serverRuntime':{'releaseName':h.get('releaseName'),'releaseSha256':h.get('releaseSha256'),'routerSha256':h.get('routerSha256'),'startedAt':h.get('startedAt'),'pid':h.get('pid')}}
  if _ACTIVE_MANIFEST_DRIFT is not None:
   extra['manifestDrift']=_ACTIVE_MANIFEST_DRIFT
  res=dict(res,**extra)
 return res

if __name__=='__main__':
 _mchk=_enforce_startup_manifest()
 _hinfo=health_info(refresh=True)
 if '--health' in sys.argv[1:]:
  print(json.dumps(_hinfo,ensure_ascii=False,indent=2),flush=True)
  raise SystemExit(0)
 _write_startup_health_log(_hinfo)
 print(f"[ROUTE_SERVER_HEALTH] releaseName={_hinfo.get('releaseName')} releaseSha256={(_hinfo.get('releaseSha256') or '')[:16]} routerSha256={(_hinfo.get('routerSha256') or '')[:16]} startedAt={_hinfo.get('startedAt')} pid={_hinfo.get('pid')} manifestOk={_hinfo.get('manifestOk')}",file=sys.stderr,flush=True)
 if not _mchk.get('skipped'):
  if _mchk.get('ok'):
   print(f"[ROUTE_SERVER_MANIFEST] OK release={_mchk.get('release')} checked={_mchk.get('checked')}",file=sys.stderr,flush=True)
  else:
   print(f"[ROUTE_SERVER_MANIFEST] DRIFT_HUD_NOTICE release={_mchk.get('release')} mismatches={len(_mchk.get('mismatches') or [])}: {(_mchk.get('mismatches') or [])[:8]}",file=sys.stderr,flush=True)

 sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent))
 from cache_builder import CacheBuilder
 builder=CacheBuilder()
 if __import__('os').environ.get('AUTO_COLLISION_REFRESH','1')!='0':
  from automatic_collision_links import CollisionRefresh
  collision_refresher=CollisionRefresh(ROOT)
 from planner_jobs import serve
 serve(_plan_with_manifest_guard)
