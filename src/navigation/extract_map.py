"""Single-map archive reader; invoked by the background cache queue (Python 3.12)."""
import sys, pathlib, re, json, hashlib, os
PROJECT=pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0,str(PROJECT/'work/elden-map-data-reference/tools'))
from erlib import dcx,oodle
from erlib.dvdbnd import DvdBnd

def extract(mid):
 if not re.fullmatch(r'm\d{2}_\d{2}_\d{2}_\d{2}',mid):raise ValueError('Invalid map ID')
 game=pathlib.Path(os.environ.get('ELDEN_GUIDE_GAME_DIR',r'C:\Program Files (x86)\Steam\steamapps\common\ELDEN RING\Game'))
 dvd=DvdBnd(str(game),cache_dir=str(PROJECT/'work/elden-map-data-reference/cache'),verbose=False)
 source=f'/map/{mid[:3]}/{mid}/{mid}.nvmhktbnd.dcx'
 if not dvd.has(source):return dict(state='missing',map=mid,source=source)
 data=dcx.decompress(dvd.read(source),oodle=oodle.make_helper(str(game)))
 out=PROJECT/'work/offline-nav-tools'/(mid+'.nvmhktbnd');tmp=out.with_suffix('.extracting');tmp.write_bytes(data);tmp.replace(out)
 return dict(state='extracted',map=mid,source=source,sha256=hashlib.sha256(data).hexdigest())
if __name__=='__main__':print(json.dumps(extract(sys.argv[1])))
