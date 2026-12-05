"""Bake one extracted binder using the existing pinned Havok converter (3.13)."""
import sys,pathlib,re,os
PROJECT=pathlib.Path(__file__).resolve().parents[3]
os.chdir(PROJECT)
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0,str(PROJECT/'work/offline-nav-tools'))
from soulstruct.containers import Binder
import native_mesh_export as bake_navmesh
mid=sys.argv[1]
if not re.fullmatch(r'm\d{2}_\d{2}_\d{2}_\d{2}',mid):raise ValueError('Invalid map ID')
raw=PROJECT/'work/offline-nav-tools/raw'/mid;raw.mkdir(parents=True,exist_ok=True)
# Each invocation uses precisely the current binder contents, never stale HKX files.
for old in raw.glob('*.hkx'):old.unlink()
for entry in Binder.from_path(PROJECT/'work/offline-nav-tools'/(mid+'.nvmhktbnd')).entries:
 name=pathlib.PureWindowsPath(entry.name).name
 if name.endswith('.hkx') and name[0] in 'nq':(raw/name).write_bytes(entry.get_uncompressed_data())
bake_navmesh.ROOT=PROJECT/'outputs/elden-guide-lab/data/navmesh/.incoming'
bake_navmesh.ROOT.mkdir(parents=True,exist_ok=True)
bake_navmesh.bake(mid)
