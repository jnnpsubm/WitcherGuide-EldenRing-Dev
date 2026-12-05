"""Incremental, fail-closed validation of existing collision-missing candidates.

Produces disposable, source-bound overlays. The authoritative candidate IDs,
movement envelopes, doors, player flags and authored separations stay intact.
"""
import argparse, collections, copy, hashlib, importlib.util, json, math, pathlib, re, sys, time, subprocess, os
import numpy as np

HERE=pathlib.Path(__file__).resolve().parent
IMPLEMENTATION_SHA256=hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest()
PROJECT=HERE.parents[2]
STORE=PROJECT/'work/navigation-collision-cache'
OUT=HERE.parent/'data/navmesh/collision-revalidation'
sys.path.insert(0,str(HERE))
from collision_support import stable, floor_probes
import kill_zone_gate  # NAV-KILL-1: generic kill-zone gate (copied from work/nav-kill-1/kill_zone_gate.py on publish)
SUPPORT_SHA256=hashlib.sha256((HERE/'collision_support.py').read_bytes()).hexdigest()

def read(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def atomic(p,d):
    p.parent.mkdir(parents=True,exist_ok=True);t=p.with_suffix('.tmp')
    t.write_text(json.dumps(d,ensure_ascii=False,indent=1),encoding='utf8');t.replace(p)
def digest(d): return hashlib.sha256(json.dumps(d,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def route_signature(report):
    """Only accepted traversal changes require interrupting a live route.

    Audit time, negative reasons and import bookkeeping are not topology.
    Revoking a formerly accepted link still changes this signature.
    """
    links=sorted([r['link'] for r in report.get('links',[])
                  if r.get('state')=='ready' and isinstance(r.get('link'),dict)],
                 key=lambda row:row['id'])
    # A renewed authorization after source/validator changes must wake a
    # previously failed request as well as revoke a previously accepted one.
    return digest(dict(links=links,proof={k:report.get(k)for k in
        ('implementationSha256','inputs','dependencies')} if links else None))
def stamp(p):
    try:
        s=p.stat();return [s.st_mtime_ns,s.st_size]
    except FileNotFoundError:return None
_hashes={}
def file_hash(p):
    key=(str(p),tuple(stamp(p) or []))
    if key not in _hashes:
        with p.open('rb') as f:_hashes[key]=hashlib.file_digest(f,'sha256').hexdigest()
    return _hashes[key]
def tile(world,p):return f'{world[:3]}_{math.floor((p[0]+128)/256):02d}_{math.floor((p[2]+128)/256):02d}_00'
def relevant_maps(link):
    out=set()
    for p in (link['from'],link['to']):
        for dx,dz in ((-2,-2),(-2,2),(2,-2),(2,2)):
            x,z=math.floor((p[0]+128+dx)/256),math.floor((p[2]+128+dz)/256)
            for level in range(3):out.add(f"{link['map'][:3]}_{x//2**level:02d}_{z//2**level:02d}_{level:02d}")
    return out
def candidates(rows):
    return [l for l in rows if l.get('autoCapability') and l.get('status')=='quarantined' and
            'collision_missing' in l.get('quarantineReason','') and l.get('map','').startswith(('m60_','m61_'))]
def fits(kind,h,dy):
    return {'step_jump':h<=1.25 and -1<=dy<=1,'jump':h<=2 and -1<=dy<=.5,
            'drop':h<=2.5 and -4<=dy<-1,'mount_jump':h<=3 and -4<=dy<=1.8}.get(kind,False)
CONVEX_SHAPES=('hknpConvexPolytopeShape','hknpBoxShape','hknpCylinderShape','hknpCapsuleShape')
MESH_SHAPES=('hknpCompressedMeshShape','fsnpCustomParamCompressedMeshShape')
def complete_log(log):
    """Every decoder line must be complete. Convex polytope bodies count only
    when the decoder reports them as triangulated (convex=N, added 2026-10-19);
    older logs without that field keep their previous fail-closed meaning."""
    lines=[l for l in log.splitlines() if l.strip()]
    if not lines or any(l.startswith('fail ') for l in lines):return False
    for line in lines:
        if re.search(r'(?:badPrims|externShapes)=[1-9]',line):return False
        meshes=re.search(r'meshes=(\d+)',line);convex=re.search(r'convex=(\d+)',line)
        if (int(meshes.group(1)) if meshes else 0)+(int(convex.group(1)) if convex else 0)==0:return False
        allowed=MESH_SHAPES+(CONVEX_SHAPES if convex else ())
        for types in re.findall(r'shapes=([^ ]+)',line):
            if any(t not in allowed for t in types.split('|')):return False
    return True
def load_module(name,path):
    s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m

class Geometry:
    def __init__(self,build):self.build=build;self.maps={};self.dependencies={};self.model_cache={};self.raw_cache={};self.unresolved={};self.filters={}
    def dependency(self,p):self.dependencies[p.relative_to(PROJECT).as_posix()]=stamp(p)
    def load(self,mid):
        if mid in self.maps:return self.maps[mid]
        p=STORE/mid/'record.json';self.dependency(p)
        if not p.exists():result=('collision_missing',[])
        else:
            d=read(p);state=d.get('state');error=None
            self.unresolved[mid]=d.get('unresolved',[])
            fp=STORE/mid/'collision-filters.json'
            self.filters[mid]={r['Name']:r['hitFilter']for r in read(fp)} if fp.exists()else {}
            if d.get('build')!=self.build:error='build_mismatch'
            elif state not in ('ready','absent'):error='collision_'+str(state)
            for name,sha in d.get('files',{}).items():
                f=PROJECT/name;self.dependency(f)
                if not f.exists() or file_hash(f)!=sha:error='source_changed'
            # Decode logs cover EVERY shape, not the decoder's truncated console output.
            for f in [STORE/mid/'hkx/_log.txt']+[STORE/'models'/m['part']['ModelName']/'_log.txt' for m in d.get('meshes',[]) if m['part']['kind']=='Asset']:
                self.dependency(f)
                if f.exists():
                    log=f.read_text()
                    if not complete_log(log):
                        error='decode_incomplete' if ('fail ' in log or re.search(r'(?:badPrims|externShapes)=[1-9]',log)) else 'unsupported_collision_shape'
            result=(error or state,d.get('meshes',[]))
        self.maps[mid]=result;return result

    def triangles(self,maps,lo,hi,au,normalize):
        vertices=[];names=[];reasons=[]
        for mid in sorted(maps):
            state,meshes=self.load(mid)
            if state not in ('ready','absent'):reasons.append(mid+':'+state);continue
            _,off=normalize(mid,[0,0,0])
            for unresolved in self.unresolved.get(mid,[]):
                p=unresolved['part'];box=unresolved['bounds'];a,b=np.array(box['min']),np.array(box['max'])
                corners=np.array([[a[0]if i&1==0 else b[0],a[1]if i&2==0 else b[1],a[2]if i&4==0 else b[2]]for i in range(8)])
                corners=(corners*np.array(au.vec(p['Scale'])))@au.rot(au.vec(p['Rotation']))+np.array(au.vec(p['Position']))+off
                if np.all(corners.max(0)>=lo)and np.all(corners.min(0)<=hi):reasons.append(mid+':unresolved_shape_near_route:'+p['Name'])
            for row in meshes:
                p=row['part'];path=PROJECT/row['path'];key=(row['path'],mid,p['Name'])
                if key not in self.model_cache:
                    if row['path']not in self.raw_cache:
                        raw=np.fromfile(path,dtype=np.float32).reshape(-1,3,3).astype(float)
                        self.raw_cache[row['path']]=(raw,raw.reshape(-1,3).min(0)if len(raw)else None,raw.reshape(-1,3).max(0)if len(raw)else None)
                    raw,mn,mx=self.raw_cache[row['path']]
                    if mn is None:continue
                    corners=np.array([[mn[0]if i&1==0 else mx[0],mn[1]if i&2==0 else mx[1],mn[2]if i&4==0 else mx[2]]for i in range(8)])
                    matrix=np.diag(au.vec(p['Scale']))@au.rot(au.vec(p['Rotation']));offset=np.array(au.vec(p['Position']))+off
                    corners=corners@matrix+offset
                    self.model_cache[key]=dict(raw=raw,matrix=matrix,offset=offset,low=corners.min(0),high=corners.max(0))
                cached=self.model_cache[key]
                if np.any(cached['low']>hi)or np.any(cached['high']<lo):continue
                if 'v'not in cached:
                    cached['v']=cached['raw']@cached['matrix']+cached['offset'];cached['triLow']=cached['v'].min(1);cached['triHigh']=cached['v'].max(1)
                v=cached['v'];mask=np.all(cached['triHigh']>=lo,axis=1)&np.all(cached['triLow']<=hi,axis=1)
                label=('Special' if p['kind']=='Collision'and self.filters.get(mid,{}).get(p['Name'])!=8 else p['kind'])+':'+p['Name']
                if mask.any():vertices.append(v[mask]);names.extend([label]*int(mask.sum()))
        return (np.concatenate(vertices),np.array(names),reasons) if vertices else (np.empty((0,3,3)),np.array([]),reasons)

def audit_group(mid,rows,root,out=OUT,force=False):
    if file_hash(pathlib.Path(__file__))!=IMPLEMENTATION_SHA256 or file_hash(HERE/'collision_support.py')!=SUPPORT_SHA256:raise RuntimeError('Validator changed while running; restart before publishing evidence')
    import route_server as rs
    import planner_jobs
    planner_jobs._deadline=None
    au=load_module('auto_collision_geometry',PROJECT/'work/audit-oct14-foggate-link-collision-hkx.py')
    cue=load_module('auto_collision_cue',PROJECT/'work/renderer-cue-reference.py')
    source=read(root/'source-manifest.json');geo=Geometry(source['exeHash'].lower())
    dependency_files=[HERE/'kill_zone_gate.py',root/'source-manifest.json',root/'surface-separations.json',root.parent/'guides/torrent-zones.json',
        pathlib.Path(__file__),HERE/'extract_collision.py',PROJECT/'work/hkx-tris/bin-oct19/hkx-tris.exe',PROJECT/'work/hkx-tris/bin-oct19/hkx-tris.dll',HERE/'route_server.py',HERE/'mesh_seams.py',HERE/'entrance_overlaps.py',
        PROJECT/'work/audit-oct14-foggate-link-collision-hkx.py',PROJECT/'work/renderer-cue-reference.py',HERE/'collision_support.py']
    files=[]
    for name in sorted(set(tile(l['map'],p) for l in rows for p in (l['from'],l['to']))):
        f=root/(name+'.json');dependency_files.append(f)
        if f.exists():files.append(f)
    for p in dependency_files:geo.dependency(p)
    maps=set().union(*(relevant_maps(l) for l in rows))
    for m in maps:geo.load(m)
    inputs={r['id']:digest(r) for r in rows}
    target=out/(mid+'.json')
    if not force and target.exists():
        previous=read(target)
        if previous.get('inputs')==inputs and previous.get('dependencies')==geo.dependencies:return previous
    result=dict(schema=1,map=mid,implementationSha256=IMPLEMENTATION_SHA256,inputs=inputs,dependencies=geo.dependencies,links=[],at=time.time())
    available=[l for l in rows if all(geo.load(m)[0] in ('ready','absent') for m in relevant_maps(l))]
    graph=rs.Graph(files) if available and files else None
    if graph is not None and (root/'surface-separations.json').exists():
        graph.separate_surfaces([r for r in read(root/'surface-separations.json')['rules'] if r['map']==rows[0]['map']])
    zones=read(root.parent/'guides/torrent-zones.json')
    for l in rows:
        row=dict(id=l['id'],state='unverified',kind=l['kind']);result['links'].append(row)
        lm=relevant_maps(l);bad=[m+':'+geo.load(m)[0]for m in sorted(lm)if geo.load(m)[0]not in ('ready','absent')]
        if bad:row.update(state='collision_unavailable',reasons=bad);continue
        if graph is None:row['state']='navmesh_missing';continue
        snaps=[graph.near35(l[k])for k in ('from','to')]
        if not all(snaps):row['state']='endpoint_off_navmesh';continue
        ca,cb=[int(graph.component_labels[s[1]])for s in snaps]
        if ca==cb:row['state']='already_connected';continue
        if (ca,cb)in graph.separated_components:row['state']='authored_separation';continue
        d=(np.array(l['to'])-l['from'])[[0,2]]
        row['edgeFacingWarning']=bool(np.linalg.norm(d)>.05 and (graph.outward_cos(l['from'],ca,d)<-.25 or graph.outward_cos(l['to'],cb,-d)<-.25))
        # Facing is a cheap legacy proxy, not a physical barrier. At concave
        # native corners its mean normal can point away from a real short seam.
        # Only the complete body/support/display proof below can supersede it.
        if l['kind']=='mount_jump' and any(zones.get(tile(l['map'],l[k]),{}).get('mode')!='all_rideable'for k in ('from','to')):row['state']='torrent_permission_unknown';continue
        row['attempts']=[]
        for inset in (0,.2,.4,.6):
            points=[]
            for snap in snaps:
                delta=graph.centers[snap[1]]-snap[2];p=snap[2]+delta/max(np.linalg.norm(delta),1e-9)*inset
                hit=graph.nearest(p,horizontal=.1,vertical=.15)
                if not hit or graph.component_labels[hit[1]]!=graph.component_labels[snap[1]]:break
                points.append(hit[2])
            if len(points)!=2:continue
            a,b=points;h=float(np.linalg.norm((b-a)[[0,2]]));dy=float(b[1]-a[1])
            if not fits(l['kind'],h,dy):continue
            candidate=copy.deepcopy(l);candidate.update(**{'from':a.tolist(),'to':b.tolist()})
            trace,model=au.physical(candidate)
            if trace is None:continue
            v,n,missing=geo.triangles(lm,np.minimum(a,b)-[2,1,2],np.maximum(a,b)+[2,5,2],au,rs.normalize)
            if missing or not len(v):row.update(state='collision_incomplete_near_route' if missing else 'collision_empty',reasons=missing);continue
            radius=.6 if l['kind']=='mount_jump'else .4;au.RADIUS=radius
            floor=v[np.array([not str(name).startswith('Special:')for name in n])]
            footprints=[floor_probes(floor,p,radius,au.ray_hits)for p in points]
            hits=au.sweep(trace,v,n);shown=np.array(cue.cue(l['kind'],a,b))+[0,.7,0]
            draw=any(au.ray_hits(x,y-x,v).any()for x,y in zip(shown,shown[1:]))
            body=au.classify(hits);ok=all(stable(s)for s in footprints)and body=='clear'and not draw
            row['attempts'].append(dict(inset=inset,support=footprints,body=body,displayBlocked=bool(draw)))
            if not ok:continue
            candidate.update(status='released',collisionCheck='clear',gap=dict(h=h,rise=dy));candidate.pop('quarantineReason',None)
            candidate['collisionAudit']=dict(state='clear',source='hkx',trace=trace,traceModel=model,radius=radius,
                heights=list(au.HEIGHTS),hits=[],support=footprints,displayBlocked=False,fieldVerified=False,
                tool='navigation/collision_revalidation.py',inset=inset,originalEndpoints=[l['from'],l['to']],edgeFacingWarning=row['edgeFacingWarning'])
            routed=graph.route(a,b,[candidate])
            if routed.get('state')!='ready':row['state']='route_rejected';continue
            kz=kill_zone_gate.reject_reason(candidate)
            if kz:row.update(state='kill_zone_rejected',reasons=[kz]);break
            row.update(state='ready',link=candidate);break
        if row['state']=='unverified':row['state']='geometry_rejected'
    # Never publish evidence obtained while source files were being rewritten.
    changed=[p for p,s in geo.dependencies.items()if stamp(PROJECT/p)!=s]
    if file_hash(pathlib.Path(__file__))!=IMPLEMENTATION_SHA256 or changed:raise RuntimeError('Sources changed during collision audit: '+str(changed[:8]))
    result['counts']=dict(collections.Counter(r['state']for r in result['links']));atomic(target,result);return result

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--tiles',nargs='*');parser.add_argument('--all',action='store_true');parser.add_argument('--force',action='store_true');parser.add_argument('--output',type=pathlib.Path,default=OUT);parser.add_argument('--import-missing',action='store_true');args=parser.parse_args()
    root=HERE.parent/'data/navmesh';rows=candidates(read(root.parent/'guides/capability-links.json')['links']);groups=collections.defaultdict(list)
    for l in rows:groups[tile(l['map'],l['from'])].append(l)
    selected={m:ls for m,ls in groups.items()if args.all or m in (args.tiles or [])}
    # One writer across GUI worker restarts and explicit batch runs. OS lock is
    # automatically released on process exit; no stale PID/lock-file takeover.
    STORE.mkdir(parents=True,exist_ok=True)
    lock=(STORE/'refresh.lock').open('a+b');lock.seek(0);lock.write(b'0');lock.flush();lock.seek(0)
    if os.name=='nt':
        import msvcrt
        try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:print('Another local collision refresh owns the writer lock');raise SystemExit(75)
    else:
        import fcntl
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:raise SystemExit(75)
    if args.import_missing and selected:
        maps=sorted(set().union(*(relevant_maps(l)for ls in selected.values()for l in ls)))
        subprocess.run([str(PROJECT/'work/map-data-venv/Scripts/python.exe'),str(HERE/'extract_collision.py'),*maps],
            cwd=PROJECT,stdin=subprocess.DEVNULL,check=True,timeout=540,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    summary={}
    changed=False
    for mid,ls in sorted(selected.items()):
        try:before=route_signature(read(args.output/(mid+'.json')))
        except (OSError,ValueError):before=route_signature({})
        try:
            result=audit_group(mid,ls,root,args.output,args.force)
            if args.import_missing and not result.get('importAttempted'):
                result['importAttempted']=True;atomic(args.output/(mid+'.json'),result)
            summary[mid]=result['counts'];print(mid,result['counts'],flush=True)
        except Exception as ex:
            atomic(args.output/(mid+'.json'),dict(map=mid,state='error',error=str(ex),links=[],dependencies={},inputs={l['id']:digest(l)for l in ls}));summary[mid]={'error':len(ls)};print(mid,str(ex),flush=True)
        atomic(args.output/'summary.json',dict(at=time.time(),maps=summary))
        changed=changed or before!=route_signature(read(args.output/(mid+'.json')))
    if changed:atomic(args.output/'revision.json',dict(at=time.time(),maps=list(selected)))

if __name__=='__main__':main()
