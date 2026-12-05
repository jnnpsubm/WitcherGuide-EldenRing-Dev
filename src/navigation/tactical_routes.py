"""Authored tactical approaches take priority over geometric shortest paths."""
import numpy as np

def in_box(p,box):return all(box['min'][i]<=p[i]<=box['max'][i] for i in range(3))

def tactical_rule_matches(rule,world,goal_id,start,target):
 if rule.get("map")!=world or goal_id not in rule.get("goalIds",()):return False
 if "activationBounds" in rule and not in_box(start,rule["activationBounds"]):return False
 return "targetBounds" not in rule or in_box(target,rule["targetBounds"])

def route_tactically(graph,start,target,req,transitions,doors,rules):
 rule=next((x for x in rules if tactical_rule_matches(x,req['map'],req.get('goalId'),start,target)),None)
 common=dict(transitions=transitions,blocked=req.get('blocked',[]),blocked_transitions=req.get('blockedTransitions',[]),policy=req.get('policy'),doors=doors)
 if rule is None:return graph.route(start,target,bounds=req.get('bounds'),**common)
 if in_box(start,rule['destinationRegion']):
  result=graph.route(start,target,bounds=rule['destinationBounds'],**common);result['tacticalApproach']=rule['id'];return result
 entry=np.asarray(rule['entry'],dtype=float)
 recovery=bool(rule.get('allowOffRouteRecovery') and rule.get('approachBounds') and not in_box(start,rule['approachBounds']))
 head=graph.route(start,entry,bounds=None if recovery else rule['approachBounds'],**common)
 if head['state']!='ready':return dict(state='tactical_approach_'+head['state'],points=[],tacticalApproach=rule['id'])
 tail=graph.route(entry,target,bounds=rule['destinationBounds'],**common)
 if tail['state']!='ready':return dict(state='tactical_descent_'+tail['state'],points=[],tacticalApproach=rule['id'])
 head['points']+=tail['points'][1:];head['actions']+=tail['actions'];head['expanded']+=tail.get('expanded',0)
 head['tacticalApproach']=rule['id'];head['mandatoryEntry']=rule['entry'];head['snapTarget']=tail.get('snapTarget')
 if recovery:head['tacticalRecovery']=True;head['operation']='已偏离避开巨弓的预定通路，先按箭头回到东侧接入点；留意沿途敌人。'
 if len(head['points'])>2048 or len(head['actions'])>128:return dict(state='route_too_long',points=[])
 return head
