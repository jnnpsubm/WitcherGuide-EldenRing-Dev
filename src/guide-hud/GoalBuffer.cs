using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace GuideTestHud;
sealed record ReadyGoal(GoalPlan plan,DateTimeOffset preflightAt);
sealed record BufferState(string context,string anchor,List<ReadyGoal> items);

// Entries are a contiguous, ordered continuation of Anchor. Planning is conditional;
// only the active acceptance engine can mark a goal complete.
sealed class GoalBuffer {
 public const int Capacity=5;
 readonly string? file;string context="";
 public string Anchor{get;private set;}="";
 public List<ReadyGoal> Items{get;private set;}=new();
 public int Epoch{get;private set;}
 public int Count=>Items.Count;
 public string Tail=>Items.LastOrDefault()?.plan.instruction??Anchor;
 public GoalBuffer(string? file=null){this.file=file;if(file!=null)try{var s=JsonSerializer.Deserialize<BufferState>(File.ReadAllText(file));if(s!=null&&s.items.Count<=Capacity&&s.items.All(x=>x.plan.mode!="manual")){context=s.context;Anchor=s.anchor;Items=s.items;}}catch{}}
 public bool Align(string key,string active){if(key==context&&active==Anchor)return false;context=key;Anchor=active;Items.Clear();Epoch++;Save();return true;}
 public bool Add(int epoch,string predecessor,GoalPlan plan,DateTimeOffset checkedAt){
  if(epoch!=Epoch||predecessor!=Tail||Count>=Capacity)return false;
  if(plan.mode=="manual"||plan.instruction==Anchor||Items.Any(x=>x.plan.instruction==plan.instruction||Acceptance.Key(x.plan)==Acceptance.Key(plan)))throw new Exception("缓存拒绝手动或重复步骤");
  Items.Add(new(plan,checkedAt));Save();return true;
 }
 public ReadyGoal? Take(string active){if(active!=Anchor||Count==0)return null;var next=Items[0];Items.RemoveAt(0);Anchor=next.plan.instruction;Save();return next;}
 public void Clear(){Items.Clear();Epoch++;Save();}
 void Save(){if(file==null)return;var temp=file+".tmp";File.WriteAllText(temp,JsonSerializer.Serialize(new BufferState(context,Anchor,Items),new JsonSerializerOptions{WriteIndented=true}));File.Move(temp,file,true);}
 public static void Tests(){
  GoalPlan P(string name,string id)=>new(name,"flag_true",id,"来源","");
  var q=new GoalBuffer();q.Align("session1","A");var epoch=q.Epoch;
  if(!q.Add(epoch,"A",P("B","1"),DateTimeOffset.UtcNow)||!q.Add(epoch,"B",P("C","2"),DateTimeOffset.UtcNow))throw new Exception("Chain append failed");
  if(q.Take("wrong")!=null||q.Take("A")?.plan.instruction!="B")throw new Exception("Out-of-order consumption");
  if(!q.Add(epoch,"C",P("D","3"),DateTimeOffset.UtcNow))throw new Exception("Refill invalidated by normal advance");
  q.Align("session2","B");if(q.Count!=0||q.Add(epoch,"B",P("stale","4"),DateTimeOffset.UtcNow))throw new Exception("Stale generation accepted");
  var refused=false;try{q.Add(q.Epoch,"B",P("X","4") with{mode="manual"},DateTimeOffset.UtcNow);}catch{refused=true;}if(!refused)throw new Exception("Unprepared goal queued");
  for(var i=0;i<5;i++)if(!q.Add(q.Epoch,q.Tail,P("N"+i,(10+i).ToString()),DateTimeOffset.UtcNow))throw new Exception("Five slots unavailable");
  if(q.Add(q.Epoch,q.Tail,P("overflow","50"),DateTimeOffset.UtcNow))throw new Exception("Capacity exceeded");
  q.Align("session2","different route");if(q.Count!=0)throw new Exception("Route invalidation failed");
  q.Add(q.Epoch,q.Tail,P("narrowed milestone","70"),DateTimeOffset.UtcNow);
  if(q.Add(q.Epoch,"old compound goal",P("invalid old suffix","71"),DateTimeOffset.UtcNow))throw new Exception("Stale suffix after narrowing accepted");
  File.WriteAllText(Path.Combine(Hud.Root,"goal-buffer-tests.json"),"{\"passed\":7,\"failed\":0}");
 }
}
