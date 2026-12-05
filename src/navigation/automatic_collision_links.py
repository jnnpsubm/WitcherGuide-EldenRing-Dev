"""Read source-bound overlays and queue bounded local refreshes off the planner.

No timer/automation, network, player input, flags, or synchronous extraction.
"""
import hashlib, json, os, pathlib, queue, subprocess, threading, time, math
from collision_revalidation import PROJECT, HERE, OUT, STORE, candidates, tile, relevant_maps, digest, stamp, read, atomic, fits, stable, file_hash

_reports={}
def transient(data):
    return data.get('state')=='error' or any(':error' in reason for row in data.get('links',[])for reason in row.get('reasons',[]))
def report(path):
    key=(str(path),tuple(stamp(path)or []))
    if key not in _reports:
        if len(_reports)>160:_reports.clear()
        try:_reports[key]=read(path)
        except (OSError,ValueError):_reports[key]={}
    return _reports[key]

def fresh(data):
    if data.get('implementationSha256')!=file_hash(HERE/'collision_revalidation.py'):return False
    deps=data.get('dependencies')
    if not isinstance(deps,dict)or not deps:return False
    for name,expected in deps.items():
        path=pathlib.PurePosixPath(name)
        if path.is_absolute()or '..'in path.parts or '\\'in name:return False
        if stamp(PROJECT/name)!=expected:return False
    return True

def effective(rows,maps):
    """Stale/partial results cannot authorize even a previously clear link."""
    replacements={};by_id={l['id']:l for l in rows}
    for mid in sorted(set(maps)):
        if not mid.startswith(('m60_','m61_')):continue
        data=report(OUT/(mid+'.json'))
        if not fresh(data):continue
        for item in data.get('links',[]):
            base=by_id.get(item['id'])
            if item.get('state')!='ready' or not base or data.get('inputs',{}).get(item['id'])!=digest(base):continue
            # An explicit new quarantine reason or manual withdrawal wins.
            if base.get('status')!='quarantined'or 'collision_missing'not in base.get('quarantineReason',''):continue
            link=item.get('link',{});audit=link.get('collisionAudit',{})
            try:
                a,b=link['from'],link['to'];h=math.hypot(b[0]-a[0],b[2]-a[2]);dy=b[1]-a[1]
                valid=all(link.get(k)==base.get(k)for k in ('id','map','kind','requiresTorrent')) and len(a)==len(b)==3 and all(math.isfinite(v)for v in a+b)
                valid=valid and fits(link['kind'],h,dy) and link.get('status')=='released' and audit.get('state')=='clear' and audit.get('source')=='hkx' and audit.get('displayBlocked') is False and len(audit.get('support',[]))==2 and all(stable(s)for s in audit['support'])
            except (KeyError,TypeError,IndexError,ValueError):valid=False
            if valid:replacements[item['id']]=dict(link,_collisionRevalidated=True)
    # A stored input field cannot impersonate an in-process verification.
    if not replacements and not any('_collisionRevalidated' in l for l in rows):
        return rows
    return [replacements[l['id']] if l['id']in replacements else {k:v for k,v in l.items()if k!='_collisionRevalidated'} for l in rows]

class CollisionRefresh:
    def __init__(self,root):
        self.root=root;self.jobs=queue.Queue(16);self.pending=set();self.completed={};self.lock=threading.Lock();self.closed=False
        self.last_check=0;self.groups={};self.input_stamp=None
        self.thread=threading.Thread(target=self.work,daemon=True);self.thread.start()
    def request(self,maps):
        # Called only by normal navigation requests, never an independent timer.
        if time.monotonic()-self.last_check<2:return
        self.last_check=time.monotonic();path=self.root.parent/'guides/capability-links.json';current=stamp(path)
        if current!=self.input_stamp:
            groups={}
            for l in candidates(read(path)['links']):groups.setdefault(tile(l['map'],l['from']),[]).append(l)
            self.groups=groups;self.input_stamp=current
        with self.lock:
            for mid in sorted(set(maps)):
                rows=self.groups.get(mid)
                if not rows or mid in self.pending:continue
                existing=report(OUT/(mid+'.json'))
                if existing.get('importAttempted')and existing.get('inputs')=={r['id']:digest(r)for r in rows}and fresh(existing) and (not transient(existing)or time.time()<existing.get('at',0)+300):continue
                deps=existing.get('dependencies',{})
                token=digest([current,[(n,stamp(PROJECT/n))for n in deps],
                    [(m,stamp(STORE/m/'record.json'))for m in sorted(set().union(*(relevant_maps(l)for l in rows)))]])
                previous=self.completed.get(mid)
                if previous and previous[0]==token and time.monotonic()<previous[1]:continue
                if self.jobs.full():break
                self.pending.add(mid);self.jobs.put_nowait((mid,token))
    def work(self):
        while not self.closed:
            try:mid,token=self.jobs.get(timeout=.5)
            except queue.Empty:continue
            try:
                env=dict(os.environ,OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',AUTO_COLLISION_REFRESH='0')
                command=[str(PROJECT/'work/offline-nav-tools/python313/python.exe'),str(HERE/'collision_revalidation.py'),'--tiles',mid,'--import-missing']
                proc=subprocess.run(command,cwd=PROJECT,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=600,env=env,
                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)|getattr(subprocess,'BELOW_NORMAL_PRIORITY_CLASS',0))
                if proc.returncode:raise RuntimeError((proc.stderr or proc.stdout)[-2000:])
                self.completed[mid]=(token,time.monotonic()+(300 if transient(report(OUT/(mid+'.json')))else 86400))
            except Exception as ex:
                atomic(OUT/(mid+'.error.json'),dict(state='refresh_failed',error=str(ex),at=time.time()))
                self.completed[mid]=(token,time.monotonic()+300)
            finally:
                with self.lock:self.pending.discard(mid)
                self.jobs.task_done()
