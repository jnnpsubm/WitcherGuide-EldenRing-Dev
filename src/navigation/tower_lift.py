"""One source-reviewed lift; no inferred vertical links or actor movement."""
import math
import numpy as np
MAP='m34_10_00_00'
LIFT='lift:34101510'
LOW=[898.65061,49.4027,588.29686]
HIGH=[915.52954,338.30002,596.3476]
BOTTOM=[908.76013,49.4027,593.1187]
TOP=[908.76013,338.30002,593.1187]
def route_tower_lift(graph,start,target,req,transitions,doors):
 if req.get('map')!=MAP or req.get('goalId') not in ('stormveil.divine.tower','stormveil.divine.restore') or target[1]<330:
  return None
 # Only tower footprint. The bridge waygate stage is handled before this.
 if not (650<start[0]<945 and 440<start[2]<625):return None
 aboard=math.hypot(start[0]-BOTTOM[0],start[2]-BOTTOM[2])<6 and start[1]>=49.0
 if start[1]>=337 and not aboard:return None
 state=next((l['state'] for l in req.get('lifts',[]) if l['id']==LIFT),'unknown')
 def ground(a,b):return graph.route(np.asarray(a),np.asarray(b),transitions,req.get('blocked',[]),req.get('blockedTransitions',[]),req.get('bounds'),req.get('policy'),doors)
 if not aboard:
  head=ground(start,LOW)
  if head['state']!='ready':return head
  if state!='b':
   head['operation']='电梯未在下层停稳：沿箭头到踩踏开关呼叫，等平台到站；不要走入空井。' if state in ('a','moving') else '电梯状态暂未确认：箭头停在下层踩踏开关，等状态恢复后再乘坐。'
   head['stageTarget']=LOW;head['waitingForLift']=LIFT
   return head
 else:head=dict(state='ready',points=[start.tolist()],actions=[],expanded=0)
 tail=ground(HIGH,target)
 if tail['state']!='ready':return tail
 path=([start.tolist(),TOP,HIGH] if aboard else [head['points'][-1],BOTTOM,TOP,HIGH])
 head['points']+=path[1:]+tail['points'][1:]
 head['actions'] += [dict(kind='lift_b',**{'from':a,'to':b}) for a,b in zip(path,path[1:])]+tail['actions']
 head['operation']='乘坐神授塔升降平台上行，悬空箭头表示电梯行程；停稳后沿出口箭头前往赐福，再沿楼梯到塔顶双指。不要跳井。'
 return head
