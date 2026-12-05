"""Offer a verified last leg from an observed unlocked grace. Never teleport."""
import math
import time

_EVERGAOL_NO_WARP_FLAGS={'1048572309'}

def _in_evergaol_no_warp(req):
 return bool(_EVERGAOL_NO_WARP_FLAGS&set(req.get('openEntranceFlags') or ()))

def recover(req,failure,normalize,plan_once,over=lambda:False):
 # Preserve the user's walking-only preference inside legacy dungeons and
 # explicit tactical corridors. Unknown/unobserved graces never enter this list.
 if _in_evergaol_no_warp(req):return failure
 if req.get('bounds') or not req['map'].startswith(('m60_','m61_')) and failure.get('state')!='different_coordinate_world':return failure
 world,target=normalize(req['targetMap'],req['target'])
 if not world.startswith(('m60_','m61_')):return failure
 source_world,start=normalize(req['map'],req['start'])
 candidates=[];seen=set()
 for grace in req.get('recoveryGraces',[]):
  if not grace.get('flag') or not grace.get('title'):continue
  if grace['flag'] in seen:continue
  seen.add(grace['flag'])
  gw,p=normalize(grace['map'],grace['position'])
  if gw!=world or source_world==world and math.dist(start,p)<25:continue
  distance=math.dist(target,p)
  # A slightly farther shore grace is preferable to three nearby graces on
  # another plateau. It still must pass the complete last-leg path check.
  if distance<1000:candidates.append((distance+4*abs(target[1]-p[1]),grace))
 checks=[]
 for _,grace in sorted(candidates,key=lambda x:x[0])[:3]:
  for margin in (1,2):
   if over():return dict(failure,recoveryChecks=checks,planBudgetExceeded=True)
   _leg_t0=time.monotonic()
   leg=plan_once(dict(req,map=grace['map'],start=grace['position'],regionalMargin=margin,blocked=[],blockedTransitions=[],recoveryGraces=[]))
   checks.append(dict(flag=grace['flag'],state=leg.get('state'),margin=margin))
   if leg.get('state')!='navmesh_disconnected':break
   if leg.get('ernav') and (time.monotonic()-_leg_t0)>2.0:break
  # Another gate/teleport handoff is not a complete last leg.
  if leg.get('state')!='ready' or leg.get('partialRoute') or leg.get('gateOperation') or not leg.get('points') or not all(math.isfinite(v) for v in leg['points'][-1]) or math.dist(leg['points'][-1],target)>2:continue
  distant=source_world!=world or math.dist(start,target)>1000
  reason='跨区域回访可参考下列赐福。' if source_world!=world else '当前长距离徒步导航尚未连通。' if distant else '当前局部通路尚未连通；赐福仅作附加建议。'
  advice=reason+f"已验证从「{grace['title']}」到本目标的通路；可在脱战且地图允许传送时选择返回该赐福。"
  recovery=dict(grace=grace,reason=failure['state'],lastLegVerified=True,fieldVerified=False,suggestionOnly=not distant,points=len(leg['points']),checks=checks)
  return dict(failure,state='travel_handoff',points=[],operation=advice,recovery=recovery,originalFailure=failure['state'])
 return dict(failure,recoveryChecks=checks)

def eligible(req):
 if _in_evergaol_no_warp(req):return False
 return not req.get('bounds') and req.get('targetMap','').startswith(('m60_','m61_')) and bool(req.get('recoveryGraces'))

def explain_unverified(req,result):
 if result.get('state') not in ('navmesh_disconnected','endpoint_off_navmesh','different_coordinate_world','planner_timeout') or result.get('recovery'):return result
 if _in_evergaol_no_warp(req):
  msg='当前处于仪典镇封印监牢（平行世界），无法召唤灵马且无法打开地图传送赐福；请先点亮四座雕像解开封印（或离开封印监牢回到普通世界）后再骑灵马前往该目标。'
  return dict(result,operation=msg,graceAdvice=dict(status='evergaol_locked',message=msg,checkedGraces=0))
 if req.get('bounds') or not req.get('map','').startswith(('m60_','m61_')) or not req.get('targetMap','').startswith(('m60_','m61_')):return result
 checks=result.get('recoveryChecks') or []
 count=len({c.get('flag') for c in checks if c.get('flag')})
 reason='没有可核验的已激活赐福记录' if not req.get('recoveryGraces') else '赐福通路核验达到时间上限' if any(c.get('state')=='planner_timeout' for c in checks) or result.get('recoveryBudgetExceeded') else '尚未确认候选赐福到目标的完整通路'
 message='当前导航未连通。最近可达赐福：尚未核实；'+reason+('（已检查'+str(count)+'处）' if count else '')+'。保留当前目标，暂不推荐传送。'
 return dict(result,graceAdvice=dict(status='unverified',message=message,checkedGraces=count))

def bounded_recover(req,failure,normalize,plan_once,seconds=25):
 """Use the remaining worker budget; never extend its deadline or suppress cancellation."""
 import time,planner_jobs
 outer=planner_jobs._deadline
 end=min(outer-.1,time.monotonic()+seconds) if outer is not None else time.monotonic()+seconds
 if time.monotonic()>=end:return dict(failure,recoveryBudgetExceeded=True)
 def leg(request):
  prior=planner_jobs._deadline
  planner_jobs._deadline=min(end,time.monotonic()+8)
  try:return plan_once(request)
  except planner_jobs.DeadlineExceeded:return dict(state='planner_timeout',points=[])
  finally:planner_jobs._deadline=prior
 try:
  planner_jobs._deadline=end
  return recover(req,failure,normalize,leg,lambda:time.monotonic()>=end)
 finally:planner_jobs._deadline=outer
