"""Rejoin only the middle of a source-reviewed cyclic transport trace."""
import math
import numpy as np

def continuation(graph,start,target,req,transitions,doors,rides,world):
 if graph.nearest(start) is not None:return None
 candidates=[]
 for ride in rides:
  if ride['map']!=world or req.get('goalId') not in ride['goalIds'] or not ride.get('points'):continue
  points=ride['points']
  # Boarding and landing segments cannot bootstrap a player into midair.
  for i in range(1,len(points)-2):
   a=np.asarray(points[i]);b=np.asarray(points[i+1]);delta=b-a;length=float(delta@delta)
   if length<4:continue
   t=float((start-a)@delta)/length
   if not .01<t<.99:continue
   projected=a+delta*t;distance=float(np.linalg.norm(start-projected))
   if distance>2.75:continue
   tail=graph.route(np.asarray(points[-1]),target,[x for x in transitions if x.get('id')!=ride['id']],req.get('blocked',[]),req.get('blockedTransitions',[]),req.get('bounds'),req.get('policy'),doors)
   if tail['state']!='ready':continue
   trace=[start.tolist()]+points[i+1:]
   tail['points']=trace+tail['points'][1:]
   tail['actions']=[dict(id=ride['id']+':resume:'+str(k),kind='lift_b',**{'from':a,'to':b}) for k,(a,b) in enumerate(zip(trace,trace[1:])) if math.dist(a,b)>.01]+tail['actions']
   if len(tail['points'])>2048 or len(tail['actions'])>128:continue
   tail.update(cyclicContinuation=ride['id'],operation=ride['instruction'],platformPhaseVerified=False)
   candidates.append((distance,tail))
 return min(candidates,key=lambda x:x[0])[1] if candidates else None
