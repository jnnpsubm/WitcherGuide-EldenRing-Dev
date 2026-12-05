"""ISS-NAV-1019: pre-bake generated collision scenes at publish time.

Usage: python prebake_scenes.py [--check]
--check only reports cache state (exit 1 if any validated scene would need a
runtime bake).  Without it, missing scenes are baked with a long deadline so
the HUD request path only ever reads a cache hit."""
import json,pathlib,sys,time
HERE=pathlib.Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import route_server  # noqa: F401  (normalize used by scene geometry)
from collision_fallback import Scenes,PROJECT

def main(argv):
    check='--check' in argv
    registry=json.loads((route_server.ROOT/'generated-collision-scenes.json').read_text(encoding='utf8'))
    scenes=Scenes();report=[];bad=0
    for scene in registry.get('scenes',[]):
        if scene.get('state')!='validated':continue
        key,cache,receipt,recipe=scenes.scene_recipe(scene)
        payload,status=cache.load(recipe);action='checked' if check else 'hit'
        if status!='hit' and not check:
            deadline=time.monotonic()+900
            if scene.get('geometrySpec'):
                recipe=scenes.regenerate(scene,recipe,cache,deadline);scenes.recipes[key]=recipe
                from artifact_cache import _atomic,canonical;_atomic(receipt,canonical(recipe))
            else:scenes.rebuild(scene,recipe,cache,deadline)
            payload,status=cache.load(recipe);action='baked'
        if status!='hit':bad+=1
        report.append(dict(id=scene.get('id'),status=status,action=action))
    print(json.dumps(dict(scenes=report,needRuntimeBake=bad),indent=1))
    return 1 if bad else 0

if __name__=='__main__':sys.exit(main(sys.argv[1:]))

