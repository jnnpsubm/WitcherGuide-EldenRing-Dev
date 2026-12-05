using System.Text.Json;
namespace EldenSaveHotkeys;
sealed record AutoActor(string identity,int npc,int hp,int maxHp);
// enemies==null: the actor list could not be validated this sample (unknown, not "nobody").
// flags: boss defeat flags read this sample; a null value is unknown. actorError: why enemies is null.
sealed record AutoSample(int pid,int slot,uint map,int hp,Dictionary<uint,long> items,List<AutoActor>? enemies,string? actorVector=null,Dictionary<uint,bool?>? flags=null,string? actorError=null);
sealed record AutoReason(string kind,string identity,long quantity,string? name=null,int? npc=null);
sealed class AutoEvents {
 AutoSample? previous;DateTimeOffset previousAt,lastEvent,firstEvent,lastSaved;readonly List<AutoReason> pending=new();
 // Claude 2026-10-28: actor continuity is kept per identity (ChrIns address + FieldInsHandle) with the time it was last
 // seen alive, so one unreadable or unknown sample between "alive" and "dead" no longer loses the kill. A death counts
 // only if the same identity (same NPC param and max HP) was seen alive at most ActorGap earlier.
 readonly Dictionary<string,(int npc,int maxHp,DateTimeOffset at)> alive=new();
 readonly Dictionary<uint,bool> flagState=new();
 public static readonly TimeSpan ActorGap=TimeSpan.FromSeconds(3),ItemGap=TimeSpan.FromSeconds(2);
 public Func<uint,string?>? FlagName;
 public void Reset(){previous=null;pending.Clear();alive.Clear();flagState.Clear();}
 public int Pending=>pending.Count;
 void Track(AutoSample s,DateTimeOffset at,List<AutoReason>? found){
  if(s.enemies!=null){
   foreach(var a in s.enemies){
    if(a.hp>0){alive[a.identity]=(a.npc,a.maxHp,at);continue;}
    if(alive.Remove(a.identity,out var b)&&found!=null&&b.npc==a.npc&&b.maxHp==a.maxHp&&at-b.at<=ActorGap)found.Add(new("enemy_death",a.identity,1,npc:a.npc));
   }
   foreach(var stale in alive.Where(p=>at-p.Value.at>ActorGap).Select(p=>p.Key).ToList())alive.Remove(stale);
  }
  if(s.flags!=null)foreach(var (id,value) in s.flags){
   if(value is not bool now)continue;   // unknown never moves the baseline
   if(found!=null&&now&&flagState.TryGetValue(id,out var was)&&!was)found.Add(new("boss_flag",id.ToString(),1,FlagName?.Invoke(id)));
   flagState[id]=now;
  }
 }
 public void Observe(AutoSample sample,DateTimeOffset at){
  if(sample.hp<=0){Reset();return;}
  if(previous==null||previous.pid!=sample.pid||previous.slot!=sample.slot){Reset();previous=sample;previousAt=at;Track(sample,at,null);return;}
  var found=new List<AutoReason>();
  if(at-previousAt<=ItemGap)foreach(var p in sample.items){var gain=p.Value-previous.items.GetValueOrDefault(p.Key);if(gain>0)found.Add(new("item_gain",p.Key.ToString(),gain));}
  // The handle includes the actor's block identity. A player crossing a tile
  // does not invalidate a continuously observed enemy on the previous tile.
  Track(sample,at,found);
  if(found.Count>0){if(pending.Count==0)firstEvent=at;lastEvent=at;pending.AddRange(found);}
  previous=sample;previousAt=at;
 }
 public AutoReason[] Due(DateTimeOffset now)=>pending.Count>0&&now-lastSaved>=TimeSpan.FromSeconds(10)&&(now-lastEvent>=TimeSpan.FromSeconds(3)||now-firstEvent>=TimeSpan.FromSeconds(15))?pending.ToArray():Array.Empty<AutoReason>();
 public void Saved(DateTimeOffset at){pending.Clear();lastSaved=at;}
 public static int Tests(){
  int passed=0;void Check(bool ok,string what){if(!ok)throw new Exception(what);passed++;}
  var t=DateTimeOffset.UtcNow;AutoSample S(int hp=10,long item=1,int enemyHp=10,int slot=0,uint map=1)=>new(1,slot,map,hp,new(){{123,item}},new(){new("enemy",10,enemyHp,10)});
  // --- unchanged behaviour (2026-10-11 cases). From the map-transition case on, each case uses a fresh instance:
  // a shared one keeps lastSaved from the "saved" case, which made Due() empty for 10 s and two old checks vacuous. ---
  var e=new AutoEvents();e.Observe(S(),t);Check(e.Due(t.AddSeconds(4)).Length==0,"Initial inventory triggered autosave");
  e.Observe(S(item:2,enemyHp:0),t.AddSeconds(1));Check(e.Due(t.AddSeconds(2)).Length==0&&e.Due(t.AddSeconds(4)).Length==2,"Event coalescing failed");
  e.Saved(t.AddSeconds(4));e.Observe(S(item:2,enemyHp:0),t.AddSeconds(2));Check(e.Due(t.AddSeconds(20)).Length==0,"Dead corpse saved twice");
  e.Observe(S(item:99,slot:1),t.AddSeconds(3));Check(e.Due(t.AddSeconds(20)).Length==0,"Role load triggered autosave");
  e.Observe(S(item:100,slot:1),t.AddSeconds(4));e.Observe(S(hp:0,item:100,slot:1),t.AddSeconds(5));Check(e.Due(t.AddSeconds(20)).Length==0,"Post-death autosave retained");
  e=new AutoEvents();e.Observe(S(),t);e.Observe(S(enemyHp:0,map:2) with{enemies=new(){new("different-map-actor",10,0,10)}},t.AddSeconds(1));Check(e.Due(t.AddSeconds(5)).Length==0,"Map transition inferred enemy death");
  e=new AutoEvents();e.Observe(S(),t);e.Observe(S(enemyHp:0,map:2),t.AddSeconds(1));Check(e.Due(t.AddSeconds(15)).Length==1,"Streaming boundary lost continuous actor death");
  e=new AutoEvents();e.Observe(S(),t);e.Observe(S(item:0),t.AddSeconds(1));Check(e.Due(t.AddSeconds(5)).Length==0,"Consumption triggered autosave");
  // --- 2026-10-28 kill-detection cases ---
  // An unknown actor sample (list not validated) between alive and dead keeps the kill.
  e=new AutoEvents();e.Observe(S(),t);e.Observe(S() with{enemies=null},t.AddSeconds(0.5));e.Observe(S(enemyHp:0),t.AddSeconds(1));
  var due=e.Due(t.AddSeconds(5));Check(due.Length==1&&due[0].kind=="enemy_death"&&due[0].npc==10,"Unknown sample lost the kill");
  // An unknown actor sample must never create a death by itself.
  e=new AutoEvents();e.Observe(S(),t);e.Observe(S() with{enemies=null},t.AddSeconds(0.5));Check(e.Due(t.AddSeconds(5)).Length==0,"Unknown sample inferred a death");
  // Alive seen too long ago (gap > ActorGap): no inference.
  e=new AutoEvents();e.Observe(S(),t);e.Observe(S() with{enemies=null},t.AddSeconds(2));e.Observe(S(enemyHp:0),t.AddSeconds(3.5));Check(e.Due(t.AddSeconds(9)).Length==0,"Stale alive record produced a kill");
  // Same identity, different NPC param or max HP (slot reused) is not a kill.
  e=new AutoEvents();e.Observe(S(),t);e.Observe(S() with{enemies=new(){new("enemy",11,0,10)}},t.AddSeconds(0.5));e.Observe(S() with{enemies=new(){new("enemy",10,0,99)}},t.AddSeconds(1));Check(e.Due(t.AddSeconds(5)).Length==0,"Reused identity counted as kill");
  // An actor that leaves the list and comes back dead after the gap is not counted.
  e=new AutoEvents();e.Observe(S(),t);e.Observe(S() with{enemies=new()},t.AddSeconds(0.5));e.Observe(S() with{enemies=new()},t.AddSeconds(4));e.Observe(S(enemyHp:0),t.AddSeconds(4.5));Check(e.Due(t.AddSeconds(9)).Length==0,"Out-of-list actor revived as kill");
  // Respawn then a second kill counts again (rest at grace, same character instance).
  e=new AutoEvents();e.Observe(S(),t);e.Observe(S(enemyHp:0),t.AddSeconds(0.5));e.Observe(S(enemyHp:10),t.AddSeconds(1));e.Observe(S(enemyHp:0),t.AddSeconds(1.5));Check(e.Due(t.AddSeconds(6)).Count(r=>r.kind=="enemy_death")==2,"Second kill after respawn lost");
  // Pending events survive an unknown sample and are saved once.
  e=new AutoEvents();e.Observe(S(),t);e.Observe(S(item:2),t.AddSeconds(0.5));e.Observe(S(item:2) with{enemies=null},t.AddSeconds(1));Check(e.Due(t.AddSeconds(5)).Length==1,"Pending item lost on unknown actor sample");
  // Boss flags: false->true is an event, unknown never moves the baseline, true at start is not an event.
  e=new AutoEvents{FlagName=id=>id==12090800?"祖灵之王":null};
  AutoSample F(params (uint id,bool? v)[] fl)=>S() with{flags=fl.ToDictionary(x=>x.id,x=>x.v)};
  e.Observe(F((12090800,false),(31030800,true)),t);e.Observe(F((12090800,null),(31030800,true)),t.AddSeconds(0.5));e.Observe(F((12090800,true),(31030800,true)),t.AddSeconds(1));
  due=e.Due(t.AddSeconds(5));Check(due.Length==1&&due[0].kind=="boss_flag"&&due[0].identity=="12090800"&&due[0].name=="祖灵之王","Boss flag transition missed");
  e=new AutoEvents{FlagName=id=>id==12090800?"祖灵之王":null};e.Observe(F((12090800,null)),t);e.Observe(F((12090800,true)),t.AddSeconds(0.5));Check(e.Due(t.AddSeconds(5)).Length==0,"Unknown-to-true flag counted");
  e=new AutoEvents();e.Observe(F((12090800,false)),t);e.Observe(F((12090800,true)),t.AddSeconds(0.5));e.Observe(S(slot:1) with{flags=new(){{12090800,false}}},t.AddSeconds(1));e.Observe(S(slot:1) with{flags=new(){{12090800,true}}},t.AddSeconds(1.5));
  Check(e.Due(t.AddSeconds(6)).Count(r=>r.kind=="boss_flag")==1,"Flag baseline crossed a character switch");
  // Both a boss flag and the boss HP reaching 0 in one fight coalesce into one save.
  e=new AutoEvents();e.Observe(F((12090800,false)),t);e.Observe(S(enemyHp:0) with{flags=new(){{12090800,true}}},t.AddSeconds(1));due=e.Due(t.AddSeconds(5));
  Check(due.Length==2&&due.Any(r=>r.kind=="enemy_death")&&due.Any(r=>r.kind=="boss_flag"),"Boss kill sources not coalesced");
  return passed;
 }
}
sealed class AutoMonitor:IDisposable {
 Game? game;public readonly AutoEvents Events=new();public AutoSample? Current{get;private set;}
 // Claude 2026-10-28: a transient read error no longer throws away the game handle, the pending events and the
 // actor baseline (it used to, every few seconds on 2.7.2.0). Only "not a stable character" (title/loading/switch),
 // a process exit or a run of MaxFailures consecutive errors resets everything, as before.
 public const int MaxFailures=20,FlagEvery=4;int failures,samples;DateTime eacChecked;
 readonly Lazy<KillFlags.Catalog?> flags=new(()=>KillFlags.Catalog.Load(Path.Combine(Program.Root,"data","kill-flags.json")));
 public KillFlags.Catalog? Flags=>flags.Value;
 public bool Attached=>game!=null;
 public AutoMonitor(){Events.FlagName=id=>Flags?.Names.GetValueOrDefault(id);}
 public AutoSample Read(){
  if(game==null||game.Process.HasExited){game?.Dispose();game=null;Events.Reset();game=new Game();failures=0;eacChecked=DateTime.UtcNow;}
  // The constructor refuses EAC/online; keep re-checking EAC while a long-lived handle is reused.
  if(DateTime.UtcNow-eacChecked>TimeSpan.FromSeconds(60)){eacChecked=DateTime.UtcNow;try{Game.RejectEac();}catch{Dispose();throw;}}
  try{
   // Boss flags are read on every FlagEvery-th sample only (~2 s); between reads they are unknown and keep their baseline.
   var sample=game.Activity(++samples%FlagEvery==0?Flags:null);Current=sample;failures=0;return sample;
  }
  catch(NotStableException){Events.Reset();Current=null;failures=0;throw;}
  catch{if(++failures>=MaxFailures||game.Process.HasExited)Dispose();throw;}
 }
 public void Reset(){Events.Reset();Current=null;}
 public void Dispose(){game?.Dispose();game=null;failures=0;Reset();}
}
