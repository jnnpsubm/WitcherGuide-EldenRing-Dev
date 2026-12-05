"""Door category and native opening-side contracts, shared by all door goals.

Legacy exceptions pin exact existing definitions; they do not certify them.
Changing a legacy point/pose or adding a door requires an explicit binding.
"""
import json,math,hashlib
from pathlib import Path

LEGACY_POLICY_SHA256='7ab6e78ab2c1efdce50f1a3302bbfeab3cc7b812354443798f5a0dd5a78c9b91'

CATEGORIES={'one_way','two_way','key_locked','remote_mechanism','state_switch','seal','boss_fog','permanent_barrier'}
NON_INTERACTIVE={'seal','boss_fog','permanent_barrier'}

def _vec(v):return isinstance(v,list) and len(v)==3 and all(isinstance(x,(int,float)) and math.isfinite(x) for x in v)
def _same(a,b):return _vec(a) and _vec(b) and math.dist(a,b)<.02
def _angle(a,b):return all(isinstance(v,(int,float)) and math.isfinite(v) for v in (a,b)) and abs((a-b+180)%360-180)<.01
def _local(p,c,r):
    x,y,z=[p[i]-c[i] for i in range(3)];rx,ry,rz=map(math.radians,r)
    x,z=math.cos(ry)*x-math.sin(ry)*z,math.sin(ry)*x+math.cos(ry)*z
    x,y=math.cos(rz)*x+math.sin(rz)*y,-math.sin(rz)*x+math.cos(rz)*y
    y,z=math.cos(rx)*y+math.sin(rx)*z,-math.sin(rx)*y+math.cos(rx)*z
    return [x,y,z]
def inside_region(point,region):
    if not all(_vec(region.get(k)) for k in ('position','rotation','size')) or any(x<=0 for x in region['size']):return False
    x,y,z=_local(point,region['position'],region['rotation']);w,h,d=region['size']
    return abs(x)<=w/2+.02 and -.02<=y<=h+.02 and abs(z)<=d/2+.02
def binding_error(door,binding):
    category=door.get('category')
    if category not in CATEGORIES or not binding or binding.get('category')!=category:return 'door_category_unbound'
    if door.get('nativeBindingId')!=binding.get('id') or door.get('map')!=binding.get('map'):return 'door_identity_mismatch'
    if not binding.get('source') or len(binding['source'].get('sha256',''))!=64 or not _vec(binding.get('assetPosition')) or not _vec(binding.get('assetRotation')):return 'door_native_pose_missing'
    if binding['source'].get('completionFlag')!=door.get('openFlag'):return 'door_native_flag_mismatch'
    if not _same(door.get('position'),binding['assetPosition']):return 'door_native_position_mismatch'
    rotation=door.get('rotation');offset=binding.get('colliderYawOffset',0)
    if offset not in (0,90) or not _vec(rotation) or not _angle(door.get('yaw',math.inf),binding['assetRotation'][1]+offset) or any(not _angle(rotation[i],binding['assetRotation'][i]+(offset if i==1 else 0)) for i in range(3)):return 'door_native_rotation_mismatch'
    if category=='permanent_barrier' and not door.get('staticBarrier'):return 'permanent_barrier_not_static'
    return None
def operation_error(door,op,binding):
    error=binding_error(door,binding)
    if error:return error
    category=binding['category'];contract=op.get('interaction') or {}
    if category in NON_INTERACTIVE:return 'door_not_directly_openable'
    if contract.get('category')!=category or contract.get('bindingId')!=binding['id'] or op.get('doorId')!=door['id'] or op.get('map')!=binding['map']:return 'door_operation_category_mismatch'
    if op.get('openFlag')!=door.get('openFlag'):return 'door_completion_flag_mismatch'
    if not _same(op.get('position'),binding.get('openingPoint')):return 'door_approved_point_mismatch'
    if category=='one_way':
        side=binding.get('openingSide')
        if side not in (-1,1) or not binding.get('sideEvidence'):return 'door_opening_side_missing'
        if _local(op['position'],binding['assetPosition'],binding['assetRotation'])[2]*side<=.1:return 'door_wrong_opening_side'
        if binding.get('openingRegion') and not inside_region(op['position'],binding['openingRegion']):return 'door_outside_native_open_region'
    if category=='key_locked' and (not binding.get('requiredGoods') or op.get('requiredGoods')!=binding['requiredGoods']):return 'door_key_requirement_missing'
    if category in ('remote_mechanism','state_switch') and (not binding.get('controllerEntity') or binding['controllerEntity']==binding['source'].get('entity')):return 'door_controller_binding_missing'
    return None
def validate_catalog(doors,operations,bindings,policy):
    by_gate={d['id']:d for d in doors};by_binding={b['id']:b for b in bindings};legacy_gate={d['id']:d for d in policy.get('legacyDoors',[])};legacy={r['operation']['doorId']:r for r in policy.get('legacy',[])};errors={}
    for gate in doors:
        if gate==legacy_gate.get(gate['id']):continue
        error=binding_error(gate,by_binding.get(gate.get('nativeBindingId')))
        if error:errors[gate['id']]=error
    for op in operations:
        key=op['doorId'];gate=by_gate.get(key);old=legacy.get(key)
        if old and op==old['operation'] and gate==old.get('door'):continue
        error='door_operation_unbound' if gate is None else operation_error(gate,op,by_binding.get((op.get('interaction') or {}).get('bindingId')))
        if error:errors[key]=error
    return errors
_cache={}
def catalog_errors(guides):
    guides=Path(guides);names=['door-links.json','door-operations.json','door-native-bindings.json','door-interaction-policy.json'];paths=[guides/n for n in names]
    try:key=tuple((str(p),p.stat().st_mtime_ns,p.stat().st_size) for p in paths)
    except OSError:return {'*':'door_contract_catalog_missing'}
    if key not in _cache:
        if hashlib.sha256(paths[-1].read_bytes()).hexdigest()!=LEGACY_POLICY_SHA256:return {'*':'legacy_contract_policy_changed'}
        d=[json.loads(p.read_text('utf-8-sig')) for p in paths]
        if d[2].get('schemaVersion')!=1 or d[3].get('schemaVersion')!=1:return {'*':'door_contract_schema_invalid'}
        _cache.clear();_cache[key]=validate_catalog(d[0]['links'],d[1]['operations'],d[2]['bindings'],d[3])
    return _cache[key]
def runtime_error(guides,operation):
    errors=catalog_errors(guides);return errors.get('*') or errors.get(operation.get('doorId'))
