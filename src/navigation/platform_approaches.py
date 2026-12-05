"""Reaching an unlock trigger can require a platform even before its upper call is enabled."""
import json,math
def route(req,root,plan):
 if req.get('_platformApproachLeg'):return None
 path=root.parent/'guides/platform-approaches.json'
 if not path.exists():return None
 for row in json.loads(path.read_text(encoding='utf8'))['approaches']:
  if req.get('goalId')!=row['goalId'] or req['map']!=row['map']:continue
  if not row.get('source') or not row.get('regionEntity'):raise ValueError('Platform trigger lacks event/region source')
  lift=next((l for l in req.get('lifts',[]) if l['id']==row['liftId']),{});state=lift.get('dockState') or ('unknown' if lift.get('state')=='locked' else lift.get('state','unknown'))
  head=plan(dict(req,_platformApproachLeg=True,targetMap=row['map'],target=row['entry']))
  if head.get('state')!='ready':return head
  if any(head.get(k) for k in ('waygate','indoorTransport','gateOperation','waitingForLift')) or not head.get('points') or math.dist(head['points'][-1],row['entry'])>2:return head
  if state!=row['boardingState']:
   head.update(waitingForLift=row['liftId'],operation='先在下层机关呼叫升降机；平台未停靠或状态未知时，不要踏进空井。');return head
  head['points']+=row['points'][1:];head['actions']+= [dict(kind='walk_gap',**{'from':a,'to':b}) for a,b in zip(row['points'],row['points'][1:])];head['target']=row['points'][-1];head['operation']=row['instruction'];head['platformTrigger']=row['regionEntity'];return head
 return None
