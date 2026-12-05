"""Small source-bound floor patches; never infer a new movement connection."""
import json,hashlib
import slim_formats as _sf
_checked={}
def files(root,maps,native_maps=None):
 p=root.parent/'guides/source-reviewed-surfaces.json'
 if not p.exists():return []
 data=json.loads(p.read_text(encoding='utf8'));expected=json.loads((root/'source-manifest.json').read_text(encoding='utf8'))['exeHash']
 if data.get('schemaVersion')!=1 or data.get('exeHash','').lower()!=expected.lower():raise ValueError('Reviewed surface build mismatch')
 out=[];base=p.parent.resolve()
 for row in data['surfaces']:
  mid=row['map'];world=mid[:3]+'_00_00_00' if mid.startswith(('m60_','m61_')) else mid
  if mid not in maps and not (world in maps and native_maps is not None and mid in native_maps):continue
  cand=(base/row['file']).resolve()
  f=_sf.resolve_navmesh_file(cand)
  if f is None or not f.is_relative_to(base) or row.get('status')!='source_reviewed' or not row.get('source') or not row.get('modelPart'):raise ValueError('Unreviewed supplemental surface')
  key=(str(f),f.stat().st_mtime_ns,row['sha256'])
  if key not in _checked:
   raw=_sf.read_json_bytes_any(f)
   if hashlib.sha256(raw).hexdigest()!=row['sha256']:raise ValueError('Reviewed surface hash mismatch')
   mesh=json.loads(raw.decode('utf8'))
   if mesh['map']!=row['map'] or mesh.get('nativeUserEdges') or not mesh.get('sources'):raise ValueError('Surface identity mismatch')
   _checked[key]=True
  # Validate the physical destination above, but retain the data-root-relative
  # name used in route provenance. A staged guides directory may be a junction;
  # returning its resolved path would put graphSources outside the data root.
  out.append(p.parent/f.relative_to(base))
 return out
