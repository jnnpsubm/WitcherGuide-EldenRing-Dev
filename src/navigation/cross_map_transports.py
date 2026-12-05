"""Native cross-map lift stages in explicit coordinate frames, with live gates."""
import math,numpy as np
def route(rows,graph,world,start,target,req,transitions,doors):
 flags=set(req.get('openEntranceFlags',[]))
 def ground(a,b):return graph.route(np.asarray(a),np.asarray(b),transitions,req.get('blocked',[]),req.get('blockedTransitions',[]),req.get('bounds'),req.get('policy'),doors)
 for row in rows:
  if req.get('goalId') not in row['goalIds']:continue
  if world not in [row['sourceMap'],row['destinationMap']]:continue
  offset=np.asarray(row['offset']);bottom=np.asarray(row['bottom']);top=np.asarray(row['top']);entry=np.asarray(row['entry']);exit=np.asarray(row['exit'])
  source=world==row['sourceMap'];b,t,e,x=(bottom,top,entry,exit) if source else (bottom+offset,top+offset,entry+offset,exit+offset)
  near=math.hypot(start[0]-b[0],start[2]-b[2])<=row['shaftRadius'] and b[1]-.5<=start[1]<=t[1]+.5
  if not source and not near:continue
  if row['requiredOpenFlag'] not in flags:return dict(state='travel_handoff',points=[],operation='先完成当前通路的头目目标，再从房间后方乘升降机。')
  position=row['positionFlag'];busy=row['busyFlag']
  known=(position in flags or '!'+position in flags) and (busy in flags or '!'+busy in flags)
  state='unknown' if not known else 'moving' if busy in flags else 'a' if position in flags else 'b'
  aboard=near and (state=='moving' or start[1]>b[1]+1)
  if source and not aboard:
   head=ground(start,e)
   if head['state']!='ready':return head
   if state!='b':head['operation']='沿箭头到下层开关，召回升降平台并等它停稳；不要进入空井。';return head
  else:head=dict(state='ready',points=[start.tolist()],actions=[],expanded=0)
  trace=[head['points'][-1],b.tolist(),t.tolist(),x.tolist()] if not aboard else [start.tolist(),t.tolist(),x.tolist()]
  head['points']+=trace[1:];head['actions'] += [dict(id=row['id'],kind='lift_b',**{'from':a,'to':b}) for a,b in zip(trace,trace[1:])]
  if not source:
   tail=ground(x,target)
   if tail['state']!='ready':return tail
   head['points']+=tail['points'][1:];head['actions']+=tail['actions']
  head['target']=x.tolist() if source else target.tolist();head['operation']=row['instruction'];head['transportStage']='source' if source else 'destination';return head
 return None
