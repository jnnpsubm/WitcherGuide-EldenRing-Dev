"""Source-reviewed, direction-specific exclusions for unsafe action connectors.

These are model/version-bound action traces, never goal or character exceptions.
They use the existing blockedTransitions gate; no game state is changed.
"""
import json,math,re

def apply(root,request,world):
 path=root.parent/'guides/reviewed-action-blocks.json'
 if not path.exists():return request
 data=json.loads(path.read_text(encoding='utf-8'))
 expected=json.loads((root/'source-manifest.json').read_text(encoding='utf-8'))['exeHash']
 if data.get('schemaVersion')!=1 or data.get('exeHash','').lower()!=expected.lower():raise ValueError('Reviewed action block build mismatch')
 result=list(request.get('blockedTransitions',[]))
 signatures={(x.get('kind'),tuple(x.get('from',[])),tuple(x.get('to',[]))) for x in result}
 for row in data.get('records',[]):
  if row.get('status')=='disabled':continue
  if row.get('status')!='source_reviewed' or not row.get('id') or not row.get('reason') or not row.get('sources'):raise ValueError('Unreviewed action exclusion')
  if not re.fullmatch(r'm\d{2}_\d{2}_\d{2}_\d{2}',row.get('map','')):raise ValueError('Action exclusion map invalid')
  if row.get('kind') not in ('ladder','walk_gap','step_jump','jump','mount_jump','drop','drop_move','spring','lift_a','lift_b'):raise ValueError('Action exclusion kind invalid')
  for k in ('from','to'):
   v=row.get(k)
   if not isinstance(v,list) or len(v)!=3 or any(type(x) not in (int,float) or not math.isfinite(x) for x in v):raise ValueError('Action exclusion endpoint invalid')
  if row['map']!=world:continue
  key=(row['kind'],tuple(row['from']),tuple(row['to']))
  if key not in signatures:
   result.append({k:row[k] for k in ('kind','from','to')});signatures.add(key)
 if result==request.get('blockedTransitions',[]):return request
 return dict(request,blockedTransitions=result)
