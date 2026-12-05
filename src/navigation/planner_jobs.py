"""Cooperative request cancellation keeps the serial worker's valid graphs alive."""
import json,queue,sys,threading,time

class Superseded(Exception):pass
class DeadlineExceeded(Exception):pass
_cancel=None
_deadline=None
_stage=''

def set_stage(stage:str):
 global _stage
 _stage=str(stage or '')

def get_stage()->str:
 return _stage

def checkpoint():
 if _cancel is not None and _cancel.is_set():raise Superseded('A newer target or teleport superseded this request')
 if _deadline is not None and time.monotonic()>=_deadline:raise DeadlineExceeded('Planning budget exceeded; cached graphs retained')

def serve(plan,input_stream=None,output_stream=None,budget=150,heartbeat_seconds=1.5):
 global _cancel,_deadline,_stage
 incoming=queue.Queue();guard=threading.Lock();writing=threading.Lock();active=[None,None];cancelled=set()
 src=input_stream or sys.stdin;dst=output_stream or sys.stdout
 def emit(row):
  with writing:dst.write(json.dumps(row,separators=(',',':'))+'\n');dst.flush()
 def read():
  try:
   for line in src:
    try:item=json.loads(line)
    except Exception as ex:incoming.put(dict(_inputError=str(ex)));continue
    if 'cancel' in item:
     with guard:
      ident=item['cancel']
      if active[0]==ident and active[1] is not None:active[1].set()
      else:
       if len(cancelled)>=64:cancelled.clear()
       cancelled.add(ident)
    else:incoming.put(item)
  finally:incoming.put(None)
 threading.Thread(target=read,daemon=True).start()
 while (req:=incoming.get()) is not None:
  ident=req.get('id');stop=threading.Event();event=threading.Event()
  with guard:
   active[:]=[ident,event]
   if ident in cancelled:event.set();cancelled.remove(ident)
  _cancel=event;_deadline=time.monotonic()+budget;began=time.monotonic();_stage=''
  def pulse():
   while not stop.wait(heartbeat_seconds):
    if req.get('progress'):emit(dict(state='planning',id=ident,elapsedSeconds=time.monotonic()-began,stage=get_stage()))
  heartbeat=threading.Thread(target=pulse,daemon=True);heartbeat.start()
  try:
   checkpoint()
   if '_inputError' in req:raise ValueError(req['_inputError'])
   result=plan(req);checkpoint()
  except Superseded as ex:result=dict(state='superseded',points=[],error=str(ex),workerRetained=True)
  except DeadlineExceeded as ex:result=dict(state='planner_timeout',points=[],error=str(ex),workerRetained=True)
  except Exception as ex:result=dict(state='error',points=[],error=str(ex))
  finally:
   stop.set();heartbeat.join();_cancel=None;_deadline=None;_stage=''
   with guard:active[:]=[None,None]
  result['id']=ident;emit(result)
