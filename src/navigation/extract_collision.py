"""Serial, local-only collision import. Missing archives are explicit evidence.

Run using map-data-venv Python; output belongs to the rebuildable cache, not
the guide library. Every decoder result is checked before it can be consumed.
"""
import hashlib, json, os, pathlib, re, subprocess, sys, time

PROJECT = pathlib.Path(__file__).resolve().parents[3]
STORE = PROJECT / 'work/navigation-collision-cache'
IMPORTER_SHA256=hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest()
sys.path.insert(0, str(PROJECT/'work/elden-map-data-reference/tools'))
from erlib import dcx, oodle
from erlib.dvdbnd import DvdBnd

def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding='utf8')
    tmp.replace(path)

_hash_cache={}
def sha(path):
    s=path.stat();key=(str(path),s.st_mtime_ns,s.st_size)
    if key not in _hash_cache:
        with path.open('rb') as f:_hash_cache[key]=hashlib.file_digest(f,'sha256').hexdigest()
    return _hash_cache[key]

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

def run(args):
    p = subprocess.run(list(map(str,args)), cwd=pathlib.Path(args[0]).parent, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, timeout=180,
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if p.returncode: raise RuntimeError((p.stdout+p.stderr)[-1500:])
    return p.stdout+p.stderr

class Extractor:
    def __init__(self):
        game = pathlib.Path(os.environ.get('ELDEN_GUIDE_GAME_DIR',
            r'C:\Program Files (x86)\Steam\steamapps\common\ELDEN RING\Game'))
        self.build = sha(game/'eldenring.exe')
        manifest = json.loads((PROJECT/'outputs/elden-guide-lab/data/navmesh/source-manifest.json').read_text())
        from known_builds import same_data_build
        if not same_data_build(self.build, manifest['exeHash']): raise ValueError('Installed game differs from navmesh build')
        self.build = manifest['exeHash'].lower()  # equivalent data build: keep existing extraction records valid
        self.dvd = DvdBnd(str(game), cache_dir=str(PROJECT/'work/elden-map-data-reference/cache'), verbose=False)
        self.oodle = oodle.make_helper(str(game))
        self.decoder = PROJECT/'work/hkx-tris/bin-oct19/hkx-tris.exe'
        # The .NET apphost exe does not change with code; bind the managed
        # assembly too so a decoder upgrade invalidates negative results.
        assembly=self.decoder.with_suffix('.dll')
        self.decoder_sha=hashlib.sha256((sha(self.decoder)+(sha(assembly) if assembly.exists() else '')).encode()).hexdigest()
        self.assets = {}
        self.parts_tool = PROJECT/'work/traversal-inspect/bin/foggate/traversal-inspect.exe'

    def asset(self, model):
        if model in self.assets:return self.assets[model]
        folder = STORE/'models'/model
        record = folder/'record.json'
        if record.exists():
            old = json.loads(record.read_text())
            # A negative (incomplete) decode is only reusable from the same decoder;
            # a newer decoder may support the shape now (e.g. convex polytopes).
            compatible=old.get('state')=='absent' or (old.get('state')=='ready' and (folder/'_log.txt').exists() and complete_log((folder/'_log.txt').read_text())) or (old.get('boundsVersion')==1 and old.get('decoderSha256')==self.decoder_sha)
            if compatible and old.get('build') == self.build and all((PROJECT/p).exists() and sha(PROJECT/p)==h for p,h in old.get('files',{}).items()):
                self.assets[model]=old;return old
        folder.mkdir(parents=True, exist_ok=True)
        item = dict(model=model, build=self.build, state='absent', files={}, decoderSha256=self.decoder_sha)
        for suffix in ('_h','_l'):
            source = f'/asset/aeg/{model[:6].lower()}/{model.lower()}{suffix}.geomhkxbnd.dcx'
            if not self.dvd.has(source): continue
            raw = dcx.decompress(self.dvd.read(source), oodle=self.oodle)
            bundle = folder/'input.bnd'; bundle.write_bytes(raw)
            write(folder/'jobs.json', [[model,str(bundle)]])
            run([self.decoder,'--asset-batch',folder/'jobs.json',folder])
            log = (folder/'_log.txt').read_text()
            (folder/'decode.log').write_text(log,encoding='utf8')
            f = folder/(model+'.f32')
            complete = f.exists() and f.stat().st_size%36==0 and complete_log(log)
            bounds=folder/(model+'.bounds.json');box=json.loads(bounds.read_text()) if bounds.exists() else {'known':False}
            item.update(state='ready' if complete else 'decode_incomplete',source=source,
                archiveSha256=hashlib.sha256(raw).hexdigest(),bounds=box,boundsVersion=1,
                files={p.relative_to(PROJECT).as_posix():sha(p) for p in (f,bounds,folder/'_log.txt') if p.exists()})
            bundle.unlink(); break
        write(record,item); self.assets[model]=item;return item

    def extract(self, mid):
        if not re.fullmatch(r'm\d{2}_\d{2}_\d{2}_\d{2}',mid): raise ValueError(mid)
        folder = STORE/mid; record=folder/'record.json'
        if record.exists():
            old=json.loads(record.read_text())
            if (folder/'parts.json').exists():
                for model in sorted({p['ModelName'] for p in json.loads((folder/'parts.json').read_text()) if p['kind']=='Asset'}):self.asset(model)
            unchanged=old.get('build')==self.build and all((PROJECT/p).exists() and sha(PROJECT/p)==h for p,h in old.get('files',{}).items())
            # A known incomplete decode is a durable negative result. Rewriting
            # it on every neighbouring tile request invalidates their proofs
            # indefinitely despite identical bytes. Version the negative cache.
            versioned=old.get('importerSha256')==IMPORTER_SHA256 and old.get('decoderSha256')==self.decoder_sha
            if unchanged and old.get('state')=='incomplete' and 'importerSha256'not in old:
                old.update(importerSha256=IMPORTER_SHA256,decoderSha256=self.decoder_sha);write(record,old);return old
            if unchanged and versioned and (old.get('state')in ('ready','absent','incomplete')or old.get('state')=='error'and time.time()<old.get('retryAt',0)):return old
        source=f'/map/mapstudio/{mid}.msb.dcx'
        item=dict(map=mid,build=self.build,state='absent',source=source,files={},importerSha256=IMPORTER_SHA256,decoderSha256=self.decoder_sha)
        if not self.dvd.has(source): write(record,item); return item
        folder.mkdir(parents=True,exist_ok=True)
        raw=dcx.decompress(self.dvd.read(source),oodle=self.oodle)
        msb=folder/(mid+'.msb'); msb.write_bytes(raw)
        run([self.parts_tool,'--parts-file',msb,folder/'parts.json'])
        run([self.parts_tool,'--collision-filters',msb,folder/'collision-filters.json'])
        parts=json.loads((folder/'parts.json').read_text()); meshes=[]; errors=[];unresolved=[]
        hd=folder/'hkx';hd.mkdir(exist_ok=True);base=f'/map/{mid[:3]}/{mid}/h{mid[1:]}'
        collision_parts=[p for p in parts if p['kind']=='Collision']
        if collision_parts:
            if not self.dvd.has(base+'.hkxbhd') or not self.dvd.has(base+'.hkxbdt'):
                errors.append('map_collision_archive_missing')
            else:
                for ext in ('.hkxbhd','.hkxbdt'): (hd/('input'+ext)).write_bytes(self.dvd.read(base+ext))
                run([self.decoder,hd/'input.hkxbhd',hd/'input.hkxbdt',hd]);log=(hd/'_log.txt').read_text();(hd/'decode.log').write_text(log,encoding='utf8')
                if not complete_log(log): errors.append('map_decode_incomplete')
                for ext in ('.hkxbhd','.hkxbdt'): (hd/('input'+ext)).unlink()
                for p in collision_parts:
                    f=hd/f"h{mid[1:]}_{p['ModelName'][1:]}.f32"
                    if not f.exists() or f.stat().st_size%36: errors.append('missing_map_shape:'+p['ModelName'])
                    else: meshes.append(dict(part=p,path=f.relative_to(PROJECT).as_posix()))
        models={}
        for p in parts:
            if p['kind']!='Asset': continue
            m=p['ModelName']
            if m not in models: models[m]=self.asset(m)
            model=models[m]
            if model['state']=='ready':
                meshes.append(dict(part=p,path=next(k for k in model['files'] if k.endswith('.f32'))))
            elif model['state']!='absent':
                if model.get('bounds',{}).get('known'):unresolved.append(dict(part=p,bounds=model['bounds']))
                else:errors.append('asset_decode_incomplete:'+m)
        files=[msb,folder/'parts.json',folder/'collision-filters.json']+[PROJECT/m['path'] for m in meshes]
        # Bind negative asset lookups too, so later model import invalidates the map.
        files += [STORE/'models'/m/'record.json' for m in models]
        files += [PROJECT/f for model in models.values() for f in model.get('files',{})]
        if (hd/'_log.txt').exists():files.append(hd/'_log.txt')
        item.update(state='ready' if not errors else 'incomplete',errors=sorted(set(errors)),meshes=meshes,unresolved=unresolved,
                    files={f.relative_to(PROJECT).as_posix():sha(f) for f in files})
        write(record,item); return item

if __name__=='__main__':
    maps=json.loads(pathlib.Path(sys.argv[1]).read_text()) if len(sys.argv)==2 and sys.argv[1].endswith('.json') else sys.argv[1:]
    extractor=Extractor()
    for mid in maps:
        try:
            item=extractor.extract(mid)
            print(json.dumps(dict(map=mid,state=item['state'],errors=item.get('errors',[]))),flush=True)
        except Exception as ex:
            print(json.dumps(dict(map=mid,state='error',error=str(ex))),flush=True)
            write(STORE/mid/'record.json',dict(map=mid,build=extractor.build,state='error',error=str(ex),files={},importerSha256=IMPORTER_SHA256,decoderSha256=extractor.decoder_sha,retryAt=time.time()+300))
