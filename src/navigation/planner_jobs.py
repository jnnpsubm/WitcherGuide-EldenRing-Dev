"""Cooperative request cancellation keeps the serial worker's valid graphs alive."""
import collections,json,sys,threading,time

class Superseded(Exception):pass
class DeadlineExceeded(Exception):pass
_cancel=None
_deadline=None
_stage=''
_is_prefetch=False

def set_stage(stage:str):
 global _stage
 _stage=str(stage or '')

def get_stage()->str:
 return _stage

def is_prefetch()->bool:
 return _is_prefetch

def checkpoint():
 if _cancel is not None and _cancel.is_set():raise Superseded('A newer target or teleport superseded this request')
 if _deadline is not None and time.monotonic()>=_deadline:raise DeadlineExceeded('Planning budget exceeded; cached graphs retained')

def _prefetch_dedup_key(item):
 if not isinstance(item,dict):return None
 if isinstance(item.get('maps'),list) and item['maps']:
  return tuple(str(m) for m in item['maps'] if m)
 m=item.get('map')
 return (str(m),) if m else None

def serve(plan,input_stream=None,output_stream=None,budget=150,heartbeat_seconds=1.5):
 global _cancel,_deadline,_stage,_is_prefetch
 guard=threading.Lock();cond=threading.Condition(guard);writing=threading.Lock()
 live_q=collections.deque();prefetch_q=collections.deque();eof=[False]
 # active: [ident, cancel_event, is_prefetch_job]
 active=[None,None,False];cancelled=set()
 src=input_stream or sys.stdin;dst=output_stream or sys.stdout
 def emit(row):
  with writing:dst.write(json.dumps(row,separators=(',',':'))+'\n');dst.flush()
 def enqueue_prefetch(item):
  dk=_prefetch_dedup_key(item)
  if dk is not None:
   for i in range(len(prefetch_q)-1,-1,-1):
    if _prefetch_dedup_key(prefetch_q[i])==dk:
     del prefetch_q[i]
  while len(prefetch_q)>=8:
   prefetch_q.popleft()
  prefetch_q.append(item)
 def read():
  try:
   for line in src:
    try:item=json.loads(line)
    except Exception as ex:
     with cond:
      live_q.append(dict(_inputError=str(ex)))
      if active[2] and active[1] is not None:active[1].set()
      cond.notify()
     continue
    if 'cancel' in item:
     with cond:
      ident=item['cancel']
      if active[0]==ident and active[1] is not None:active[1].set()
      else:
       if len(cancelled)>=64:cancelled.clear()
       cancelled.add(ident)
    elif isinstance(item,dict) and item.get('op')=='prefetch':
     with cond:
      enqueue_prefetch(item)
      cond.notify()
    else:
     with cond:
      live_q.append(item)
      # Any real live request immediately preempts an in-flight background prefetch.
      if active[2] and active[1] is not None:active[1].set()
      cond.notify()
  finally:
   with cond:
    eof[0]=True
    cond.notify()
 threading.Thread(target=read,daemon=True).start()
 while True:
  with cond:
   while not live_q and not prefetch_q and not eof[0]:
    cond.wait()
   if live_q:
    req=live_q.popleft();job_is_prefetch=False
   elif prefetch_q:
    req=prefetch_q.popleft();job_is_prefetch=True
   else:
    break
   ident=req.get('id');event=threading.Event()
   active[:]=[ident,event,job_is_prefetch]
   if ident in cancelled:event.set();cancelled.remove(ident)
   if job_is_prefetch and live_q:event.set()
  stop=threading.Event()
  _cancel=event;_is_prefetch=job_is_prefetch
  req_budget=float(req.get('budgetSeconds') or (min(budget,60) if job_is_prefetch else budget))
  _deadline=time.monotonic()+req_budget;began=time.monotonic();_stage=''
  def pulse():
   while not stop.wait(heartbeat_seconds):
    if req.get('progress'):emit(dict(state='planning',id=ident,elapsedSeconds=time.monotonic()-began,stage=get_stage()))
  heartbeat=threading.Thread(target=pulse,daemon=True);heartbeat.start()
  try:
   checkpoint()
   if '_inputError' in req:raise ValueError(req['_inputError'])
   result=plan(req);checkpoint()
  except Superseded as ex:
   if job_is_prefetch:
    result=dict(state='prefetch_preempted',preempted=True,points=[],error=str(ex),workerRetained=True)
   else:
    result=dict(state='superseded',points=[],error=str(ex),workerRetained=True)
  except DeadlineExceeded as ex:
   if job_is_prefetch:
    result=dict(state='prefetch_timeout',points=[],error=str(ex),workerRetained=True)
   else:
    result=dict(state='planner_timeout',points=[],error=str(ex),workerRetained=True)
  except Exception as ex:result=dict(state='error',points=[],error=str(ex))
  finally:
   stop.set();heartbeat.join();_cancel=None;_deadline=None;_stage='';_is_prefetch=False
   with cond:active[:]=[None,None,False]
  prefetch_hint=result.pop('_prefetchHint',None) if isinstance(result,dict) else None
  internal_only=bool(req.get('_internalPrefetch'))
  if not internal_only:
   result['id']=ident;emit(result)
  if prefetch_hint:
   pf_map=prefetch_hint if isinstance(prefetch_hint,str) else (prefetch_hint.get('map') if isinstance(prefetch_hint,dict) else None)
   pf_cur=prefetch_hint.get('currentMap') if isinstance(prefetch_hint,dict) else None
   if pf_map and isinstance(pf_map,str):
    with cond:
     if not live_q:
      pf_item={'id':f'__auto_prefetch__:{pf_map}','op':'prefetch','map':pf_map,'_internalPrefetch':True}
      if pf_cur:pf_item['currentMap']=pf_cur
      enqueue_prefetch(pf_item)
      cond.notify()
