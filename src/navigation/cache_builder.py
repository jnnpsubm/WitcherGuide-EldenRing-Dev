"""Bounded single-worker automatic navmesh import. Never blocks path requests."""
import json,pathlib,threading,queue,subprocess,time,re,os,hashlib
HERE=pathlib.Path(__file__).resolve().parent
PROJECT=HERE.parents[2]
ROOT=HERE.parent/'data/navmesh'

def metadata_upgrade_compatible(old,new):
 # Enrich a legacy export, never silently replace its established ground.
 return new.get('nativeTopologySchema')==1 and all(old.get(k)==new.get(k) for k in
     ('map','sources','vertices','polygons','adjacency','portals','boundaries','faceData'))

class CacheBuilder:
 def __init__(self,root=ROOT,runner=None):
  self.root=root;self.runner=runner or self.build;self.lock=threading.Lock();self.jobs=queue.Queue(96);self.pending=set();self.records={};self.closed=False
  self.version=None;self.version_error=None;self.schema_cache={}
  try:self.records=json.loads((root/'auto-import-status.json').read_text(encoding='utf8')).get('maps',{})
  except (OSError,ValueError):pass
  self.thread=threading.Thread(target=self.work,daemon=True);self.thread.start()
 def save(self):
  data=dict(schema=1,at=time.time(),maps=self.records,pending=sorted(self.pending),error=self.version_error)
  tmp=self.root/'auto-import-status.tmp';tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8');tmp.replace(self.root/'auto-import-status.json')
 def request(self,maps):
  with self.lock:
   for mid in dict.fromkeys(maps):
    if not re.fullmatch(r'm\d{2}_\d{2}_\d{2}_\d{2}',mid) or mid in self.pending:continue
    path=self.root/(mid+'.json')
    if path.exists():
     stat=path.stat();token=(stat.st_mtime_ns,stat.st_size)
     cached=self.schema_cache.get(mid)
     if cached is None or cached[0]!=token:
      # Current exports put the schema before the large geometry arrays.
      # A legacy/malformed header is inspected by the background worker.
      with path.open('rb')as f:current=bool(re.search(rb'"nativeTopologySchema"\s*:\s*1(?:\D|$)',f.read(512)))
      cached=(token,current);self.schema_cache[mid]=cached
     if cached[1]:continue
    record=self.records.get(mid,{})
    if time.time()<record.get('retryAt',0):continue
    if self.jobs.full():break
    self.pending.add(mid);self.jobs.put_nowait(mid)
 def work(self):
  while not self.closed:
   try:mid=self.jobs.get(timeout=.5)
   except queue.Empty:continue
   try:
    with self.lock:self.records[mid]=dict(state='extracting',at=time.time());self.save()
    result=self.runner(mid)
   except Exception as ex:result=dict(state='failed',error=str(ex)[-2000:])
   result['at']=time.time()
   # Negative lookup/failed job persists across restarts; bounded retry, no hot loop.
   if result['state'] not in ('ready','empty'):result['retryAt']=time.time()+(86400 if result['state']=='missing' else 300)
   with self.lock:
    self.records[mid]=result;self.pending.discard(mid)
    try:self.save()
    except OSError:pass
   self.jobs.task_done()
 def run(self,python,script,mid):
  env=dict(os.environ,OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1')
  # Never inherit the router's live stdin pipe: the Windows venv launcher can
  # otherwise keep the archive subprocess waiting until the protocol closes.
  proc=subprocess.run([str(python),str(HERE/script),mid],cwd=PROJECT,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=180,env=env,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)|getattr(subprocess,'BELOW_NORMAL_PRIORITY_CLASS',0))
  if proc.returncode:raise RuntimeError(proc.stderr[-1800:] or proc.stdout[-1800:])
  return proc.stdout
 def build(self,mid):
  manifest_path=self.root/'source-manifest.json'
  manifest=json.loads(manifest_path.read_text(encoding='utf8'))
  if self.version is None:
   game=pathlib.Path(os.environ.get('ELDEN_GUIDE_GAME_DIR',r'C:\Program Files (x86)\Steam\steamapps\common\ELDEN RING\Game'))
   with (game/'eldenring.exe').open('rb') as f:self.version=hashlib.file_digest(f,'sha256').hexdigest()
  from known_builds import same_data_build
  if not same_data_build(self.version,manifest['exeHash']):raise RuntimeError('Game build differs from the navigation database; refusing mixed-build import')
  existing=self.root/(mid+'.json')
  old=json.loads(existing.read_text(encoding='utf8')) if existing.exists() else None
  if old is not None and old.get('nativeTopologySchema') not in (None,0,1):
   return dict(state='upgrade_requires_review',error='Unknown native topology schema; original cache preserved')
  raw=self.run(PROJECT/'work/map-data-venv/Scripts/python.exe','extract_map.py',mid)
  item=json.loads(raw.strip().splitlines()[-1])
  if item['state']=='missing':return item
  self.run(PROJECT/'work/offline-nav-tools/python313/python.exe','bake_map.py',mid)
  staged=self.root/'.incoming'/(mid+'.json')
  mesh=json.loads(staged.read_text(encoding='utf8'))
  if mesh.get('map')!=mid or len(mesh['polygons'])!=len(mesh['adjacency']):raise ValueError('Invalid baked mesh')
  if old is not None:
   if not metadata_upgrade_compatible(old,mesh):
    return dict(state='upgrade_requires_review',error='Legacy geometry/source differs; original cache preserved')
   # Same source and identical ground: adding native-edge metadata must not
   # rewrite the global manifest and clear unrelated active routes.
   staged.replace(existing)
   return dict(state='ready',upgraded=True,polygons=len(mesh['polygons']),nativeEdges=len(mesh.get('nativeUserEdges',[])),exeHash=self.version,source=item['source'])
  manifest['found']=[v for v in manifest['found'] if v['map']!=mid]+[{k:v for k,v in item.items() if k!='state'}]
  manifest['missing']=[v for v in manifest.get('missing',[]) if v!=mid]
  temp=manifest_path.with_suffix('.tmp');temp.write_text(json.dumps(manifest,indent=2),encoding='utf8');temp.replace(manifest_path)
  staged.replace(self.root/(mid+'.json'))
  return dict(state='ready' if mesh['polygons'] else 'empty',polygons=len(mesh['polygons']),exeHash=self.version,source=item['source'])
