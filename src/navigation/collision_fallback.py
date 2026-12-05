"""Source-bound generated scene fallback. Disabled unless explicitly registered."""
import hashlib
import json
import os
import copy
import pathlib
import struct
import subprocess
import sys
import tempfile
import time
import numpy as np
from collision_graph import CollisionGraph
import collision_revalidation as cr

PROJECT=pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0,str(PROJECT/'tools/recast-navmesh-baker'))
from artifact_cache import Cache,current,snapshot,canonical,digest,_atomic
from request_contract import prepare,response
from validated_route import plan
from native_gap_candidates import connect as connect_native_gap

RUNTIME_FILES=[pathlib.Path(__file__),pathlib.Path(__file__).with_name('collision_graph.py'),
               pathlib.Path(__file__).with_name('route_server.py'),pathlib.Path(__file__).with_name('collision_support.py')]
RUNTIME_FILES += [PROJECT/'tools/recast-navmesh-baker'/name for name in
                 ('support_field.py','validated_route.py','boundary_candidates.py','step_candidates.py','request_contract.py','artifact_cache.py','scene_geometry.py','native_gap_candidates.py')]
RUNTIME_FILES.append(pathlib.Path(cr.__file__).resolve())
RUNTIME_FILES.append(PROJECT/'work/renderer-cue-reference.py')
RUNTIME_FILES.append(PROJECT/'outputs/elden-guide-lab/data/guides/navigation-movement-profile.json')
RUNTIME_FILES += [pathlib.Path(__file__).with_name(n) for n in ('door_operations.py','native_topology.py')]
_movement_profiles=[json.loads((PROJECT/'outputs/elden-guide-lab/data/guides/navigation-movement-profile.json').read_text())]
while _movement_profiles:
    _profile=_movement_profiles.pop()
    _evidence=(PROJECT/_profile['nearLevelMovingJump']['source']).resolve();_evidence.relative_to(PROJECT)
    RUNTIME_FILES.append(_evidence)
    _movement_profiles.extend(_profile.get('priorSupportedProfiles',[]))
_IMPORTED_CODE={p.relative_to(PROJECT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in RUNTIME_FILES}
# ISS-NAV-1019: the baked scene artifact (collision triangles + recast mesh)
# depends only on geometry inputs and the code that builds geometry.  Planner /
# renderer code is still pinned for the running process, but must not be part
# of the scene cache key, otherwise every unrelated code edit forces a runtime
# rebake on the HUD request path.
BAKE_FILES=[PROJECT/'tools/recast-navmesh-baker'/n for n in ('scene_geometry.py','artifact_cache.py')]
BAKE_FILES += [pathlib.Path(cr.__file__).resolve(),PROJECT/'work/audit-oct14-foggate-link-collision-hkx.py']
_BAKE_CODE={p.relative_to(PROJECT).as_posix():_IMPORTED_CODE.get(p.relative_to(PROJECT).as_posix()) or hashlib.sha256(p.read_bytes()).hexdigest() for p in BAKE_FILES}
_RUNTIME_ONLY=set(_IMPORTED_CODE)-set(_BAKE_CODE)


def bake_key_sources(sources):
    """Scene cache sources: geometry inputs plus bake code only."""
    out={k:v for k,v in sources.items() if k not in _RUNTIME_ONLY}
    out.update(_BAKE_CODE);return out


def normalize_code_sha():
    import inspect,route_server
    return hashlib.sha256(inspect.getsource(route_server.normalize).encode()).hexdigest()


class Scenes:
    def __init__(self, project=PROJECT):
        self.project=pathlib.Path(project).resolve();self.loaded={};self.recipes={};self.failures={}

    def path(self, relative):
        path=(self.project/relative).resolve();path.relative_to(self.project);return path

    def regenerate(self, scene, recipe, cache, deadline):
        from scene_geometry import build
        import route_server
        spec=scene['geometrySpec']
        if not current(self.project,dict(sources=spec['protectedSources'])):raise ValueError('Scene role or profile evidence changed')
        raw,paths,proof=build(self.project,recipe['settings'],spec['assetBodies'],spec['exeHash'],route_server.normalize,deadline)
        settings=dict(recipe['settings'],geometryInputSha256=proof['inputSha256'])
        baker=self.path(spec['baker']);paths += BAKE_FILES+[baker,self.project/'outputs/elden-guide-lab/data/navmesh/source-manifest.json',self.project/'outputs/elden-guide-lab/data/navmesh/surface-separations.json']
        paths += [self.path(p) for p in spec['protectedSources']]
        updated=snapshot(self.project,settings,paths);updated['bakeCode']=dict(normalize=normalize_code_sha())
        if any(updated['sources'].get(path)!=sha for path,sha in _BAKE_CODE.items()):raise ValueError('Runtime code changed during source regeneration')
        cache.folder.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='source-build-',dir=cache.folder) as temporary:
            folder=pathlib.Path(temporary).resolve();folder.relative_to(cache.folder)
            source=folder/'collision.rcb';output=folder/'mesh.json';source.write_bytes(raw)
            remaining=deadline-time.monotonic()
            if remaining<=0:raise TimeoutError('collision_candidate_deadline')
            process=subprocess.run([str(baker),str(source),str(output)],capture_output=True,timeout=min(30,remaining),
                                   env=dict(os.environ,RECAST_EXTRA_CLEARANCE_CELLS=str(settings['profile'].get('clearanceCells',0))),
                                   creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            if process.returncode:raise ValueError('Source scene build failed')
            mesh=json.loads(output.read_bytes())
            if not mesh.get('polygons') or not mesh.get('supportField'):raise ValueError('Source scene build empty')
            mesh.update(map=settings['map'],evidence=dict(scope='collision_verified_walkable_floor',profile=settings['profile'],fieldVerified=False))
            if time.monotonic()>=deadline:raise TimeoutError('collision_candidate_deadline')
            cache.store(updated,dict(mesh=json.dumps(mesh,separators=(',',':')).encode(),collision=raw))
        return updated

    def rebuild(self, scene, recipe, cache, deadline):
        spec=scene.get('rebuild')
        if not spec:return False
        if not current(self.project,recipe):return False
        collision=self.path(spec['collisionInput']);baker=self.path(spec['baker'])
        for path in (collision,baker):
            relative=path.relative_to(self.project).as_posix()
            if relative not in recipe['sources'] or recipe['sources'][relative] is None:return False
        remaining=deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('collision_candidate_deadline')
        cache.folder.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='building-',dir=cache.folder) as temporary:
            output=pathlib.Path(temporary)/'mesh.json'
            process=subprocess.run([str(baker),str(collision),str(output)],capture_output=True,
                                   env=dict(os.environ,RECAST_EXTRA_CLEARANCE_CELLS=str(recipe['settings']['profile'].get('clearanceCells',0))),
                                   timeout=min(30,remaining),creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            if process.returncode:raise ValueError('collision_scene_build_failed: '+process.stderr.decode(errors='replace')[:200])
            mesh=json.loads(output.read_bytes());settings=recipe['settings']
            if not mesh.get('polygons') or not mesh.get('supportField'):raise ValueError('collision_scene_build_empty')
            mesh.update(map=settings['map'],evidence=dict(scope='collision_verified_walkable_floor',
                        profile=settings['profile'],fieldVerified=False,source='registered_collision_input'))
            if time.monotonic()>=deadline:raise TimeoutError('collision_candidate_deadline')
            cache.store(recipe,dict(mesh=json.dumps(mesh,separators=(',',':')).encode(),collision=collision.read_bytes()))
        return True

    def scene_recipe(self, scene):
        """(scene_key, cache, receipt, recipe) keyed on geometry inputs only."""
        scene_key=digest(canonical(scene))
        cache=Cache(self.path(scene['cache']),self.project)
        receipt=cache.folder/'receipts'/(scene_key+'.json')
        if scene_key not in self.recipes and receipt.exists():
            try:
                saved=json.loads(receipt.read_bytes())
                settings=copy.deepcopy(saved['settings']);settings.pop('geometryInputSha256',None)
                original=copy.deepcopy(scene['recipe']['settings']);original.pop('geometryInputSha256',None)
                clearance=settings['profile'].pop('clearanceCells',0);original['profile'].pop('clearanceCells',None)
                if settings==original and clearance in (0,1):self.recipes[scene_key]=saved
            except (OSError,ValueError,KeyError,TypeError):pass
        recipe=copy.deepcopy(self.recipes.get(scene_key,scene['recipe']))
        recipe['sources']=bake_key_sources(recipe['sources'])
        if scene.get('geometrySpec'):recipe['bakeCode']=dict(normalize=normalize_code_sha())
        return scene_key,cache,receipt,recipe

    def attempt(self, request, actor, registry, project_doors, deadline):
        if not registry.get('enabled'):return None,dict(state='disabled')
        for scene in registry.get('scenes',[]):
            if scene.get('state')!='validated':continue
            scene_key,cache,receipt,recipe=self.scene_recipe(scene);settings=recipe['settings']
            prepared,error=prepare(request,actor,settings['map'],settings['bounds'],project_doors)
            if error:continue
            if not current(self.project,dict(sources=_IMPORTED_CODE)):
                return None,dict(state='collision_runtime_code_mismatch')
            # Scene cache is keyed on geometry inputs + bake code (scene_recipe);
            # planner-only code edits keep hitting the pre-baked artifact.
            if time.monotonic()>=deadline:return None,dict(state='collision_candidate_deadline')
            payload,status=cache.load(recipe)
            rebuilt=False
            if status!='hit' and scene.get('geometrySpec'):
                source_paths=set(recipe['sources'])|set(scene['geometrySpec']['protectedSources'])
                for binding in scene['geometrySpec']['assetBodies']:
                    source_paths.add(binding['originalGeometry']);source_paths.update(b['path'] for b in binding['bodies'])
                stamps={p:cr.stamp(self.path(p)) for p in source_paths}
                failure_key=digest(canonical([scene_key,stamps]))
                if failure_key in self.failures:return None,dict(state='collision_source_rebuild_held',reason=self.failures[failure_key])
                try:recipe=self.regenerate(scene,recipe,cache,deadline)
                except (TimeoutError,subprocess.TimeoutExpired):
                    return None,dict(state='collision_scene_baking',hint='run navigation/prebake_scenes.py at publish')
                except ValueError as error:
                    if len(self.failures)>=64:self.failures.clear()
                    self.failures[failure_key]=str(error);return None,dict(state='collision_source_rebuild_held',reason=str(error))
                self.recipes[scene_key]=recipe;_atomic(receipt,canonical(recipe))
                payload,status=cache.load(recipe);rebuilt=True
            elif status in ('miss','artifact_changed','invalid_index'):
                rebuilt=self.rebuild(scene,recipe,cache,deadline)
                if rebuilt:payload,status=cache.load(recipe)
            if status!='hit':return None,dict(state='collision_scene_'+status)
            separations=self.project/'outputs/elden-guide-lab/data/navmesh/surface-separations.json'
            separation_bytes=separations.read_bytes()
            identity=hashlib.sha256(payload['mesh']+payload['collision']+separation_bytes).hexdigest()
            if identity not in self.loaded:
                # Read the verified immutable blob directly; no shared mutable
                # temporary filename and no native compiled-graph cache changes.
                mesh_sha=hashlib.sha256(payload['mesh']).hexdigest()
                mesh_path=cache.folder/'blobs'/(mesh_sha+'.bin')
                graph=CollisionGraph(mesh_path)
                rules=[]
                inside=lambda p:all(settings['bounds']['min'][i]<=p[i]<=settings['bounds']['max'][i] for i in range(3))
                for rule in json.loads(separation_bytes).get('rules',[]):
                    if rule['map']!=settings['map']:continue
                    if inside(rule['a']) or inside(rule['b']):
                        if not (inside(rule['a']) and inside(rule['b'])):return None,dict(state='collision_separation_scope_incomplete')
                        rules.append(rule)
                graph.separate_surfaces(rules)
                raw=payload['collision']
                if raw[:4]!=b'RCB1' or len(raw)<56:return None,dict(state='collision_scene_invalid_geometry')
                count=struct.unpack_from('<I',raw,4)[0]
                if count<=0 or len(raw)!=56+count*36:return None,dict(state='collision_scene_invalid_geometry')
                vertices=np.frombuffer(raw,dtype='<f4',offset=56).reshape(count,3,3).astype(float)
                if not np.isfinite(vertices).all():return None,dict(state='collision_scene_invalid_geometry')
                if len(self.loaded)>=2:self.loaded.clear()
                self.loaded[identity]=(graph,vertices)
            graph,vertices=self.loaded[identity]
            audit=cr.load_module('runtime_generated_audit',self.project/'work/audit-oct14-foggate-link-collision-hkx.py')
            profile=settings['profile'];envelope=settings['stepEnvelope']
            result,proof=plan(graph,prepared,vertices,audit,cr.floor_probes,cr.stable,deadline=deadline,
                              radius=profile['radius'],horizontal_step=envelope['horizontal'],vertical_step=envelope['vertical'])
            if result['state']=='collision_body_blocked' and scene.get('geometrySpec') and profile.get('clearanceCells',0)==0:
                refined=copy.deepcopy(recipe);refined['settings']['profile']['clearanceCells']=1
                refined=self.regenerate(scene,refined,cache,deadline)
                self.recipes[scene_key]=refined;_atomic(receipt,canonical(refined))
                result,refined_proof=self.attempt(request,actor,registry,project_doors,deadline)
                refined_proof['clearanceRefinement']=dict(extraCells=1,bodyRadiusUnchanged=profile['radius'])
                return result,refined_proof
            if not current(self.project,recipe):return None,dict(state='collision_scene_source_changed')
            if time.monotonic()>=deadline:return None,dict(state='collision_candidate_deadline')
            if result['state']!='ready':return None,dict(proof,state=result['state'])
            result=response(request,result)
            result['generatedCollisionScene']=scene['id']
            return result,dict(proof,state='ready',cacheState=status,rebuilt=rebuilt)
        return None,dict(state='collision_scene_not_applicable')


def fresh_actor(actor, now_ms):
    timestamp=actor.get('atMs')
    return (isinstance(timestamp,(int,float)) and -1000<=now_ms-timestamp<=2500
            and actor.get('mounted') is False
            and actor.get('state') not in ('menu_or_loading','combat_hidden'))


def read_actor():
    return json.loads((PROJECT/'outputs/elden-ground-guide/bin-v45/native-status.json').read_text(encoding='utf8'))


def installed_build():
    folder=pathlib.Path(os.environ.get('ELDEN_GUIDE_GAME_DIR',r'C:\Program Files (x86)\Steam\steamapps\common\ELDEN RING\Game'))
    with (folder/'eldenring.exe').open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


_SCENES=Scenes()


def live(request, root, *, registry=None, actor_reader=read_actor, build_reader=installed_build):
    """One-shot reads of existing status files; no memory capture or polling."""
    try:
        if registry is None:
            path=pathlib.Path(root)/'generated-collision-scenes.json'
            if not path.exists():return None,dict(state='disabled')
            registry=json.loads(path.read_text(encoding='utf8'))
        if not registry.get('enabled'):return None,dict(state='disabled')
        actor=actor_reader()
        if not fresh_actor(actor,time.time()*1000):return None,dict(state='collision_actor_unavailable')
        if actor.get('map')!=request.get('map'):return None,dict(state='collision_actor_changed')
        if not current(PROJECT,dict(sources=_IMPORTED_CODE)):return None,dict(state='collision_runtime_code_mismatch')
        from known_builds import same_data_build
        if not same_data_build(build_reader(),registry.get('exeHash','')):return None,dict(state='collision_build_mismatch')
        import route_server,planner_jobs
        deadline=min(time.monotonic()+20,planner_jobs._deadline or float('inf'))
        result,proof=_SCENES.attempt(request,actor,registry,route_server.project_doors,deadline)
        if result is None and proof.get('state')=='collision_scene_not_applicable' and registry.get('nativeGapRecovery',{}).get('enabled'):
            published=registry['nativeGapRecovery']
            profile_path='outputs/elden-guide-lab/data/guides/navigation-movement-profile.json'
            if published.get('movementProfile')!=profile_path or published.get('profileSha256')!=_IMPORTED_CODE.get(profile_path):
                return None,dict(state='movement_profile_not_published')
            gap_proof={}
            def recover(graph,prepared,transitions):
                links,details=connect_native_gap(graph,prepared,PROJECT,route_server.normalize,registry['exeHash'],deadline,transitions=transitions)
                gap_proof.update(details)
                return links
            recovered=route_server.plan_once(request,native_gap_recovery=recover)
            proof=dict(state='native_gap_unavailable',nativeGap=gap_proof)
            if any(cr.stamp(PROJECT/p)!=stamp for p,stamp in gap_proof.get('dependencies',{}).items()):
                return None,dict(state='native_gap_source_changed')
            if recovered.get('state')=='ready' and gap_proof.get('state')=='ready' and not recovered.get('partialRoute'):
                points=recovered.get('points',[])
                staged=bool(recovered.get('gateOperation',{}).get('ownerGoal')==request.get('goalId') and recovered.get('finalTarget')==request['target'])
                if points and (np.linalg.norm(np.asarray(points[-1])-np.asarray(request['target']))<=2 or staged):
                    result=response(request,recovered)
                    if staged:result['target']=recovered['target']
                    if not result.get('operation') and gap_proof['link'].get('instruction'):result['operation']=gap_proof['link']['instruction']
                    result['generatedNativeGap']=gap_proof['link']['id']
                    result['generatedNativeGaps']=[link['id'] for link in gap_proof.get('links',[gap_proof['link']])]
                    proof['state']='ready'
        if result is None:return None,proof
        after=actor_reader()
        if not fresh_actor(after,time.time()*1000) or after.get('map')!=actor.get('map'):
            return None,dict(state='collision_actor_changed')
        if not current(PROJECT,dict(sources=_IMPORTED_CODE)):return None,dict(state='collision_runtime_code_mismatch')
        return result,proof
    except (TimeoutError,subprocess.TimeoutExpired):
        return None,dict(state='collision_candidate_deadline')
    except (OSError,ValueError,KeyError,TypeError,IndexError) as error:
        return None,dict(state='collision_fallback_unavailable',error=str(error)[:300])
