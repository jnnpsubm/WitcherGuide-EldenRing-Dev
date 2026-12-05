using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
namespace GuideTestHud;

static class AtomicPrerequisiteTests {
 public static void Run(){
  var checks=new List<string>();var serial=0;var stamp=DateTimeOffset.UtcNow;
  void Check(bool ok,string name){if(!ok)throw new Exception("Atomic prerequisite: "+name);checks.Add(name);}
  GuideStep Step(string id,string flag,string[]? requires=null)=>new(id,id,new("完成明确目标："+id,"flag_true",flag,"fixture",""),"ready",true,true,true,new[]{"fixture"},requires??Array.Empty<string>());
  var parent=Step("collect","1");var independent=Step("independent","2");var grace=Step("activate","3");var door=Step("open","4");
  (GuideLibrary,VisitPlans) Definition(bool nested=false,bool cycle=false,bool missing=false,bool draft=false,bool phase=false){
   var current=new GuideModule("visit","visit",new[]{"map"},true,"",new(){parent,independent});
   var external=new GuideModule("registry","registry",new[]{"map"},true,"",new(){grace with{requires=nested?new[]{"open"}:Array.Empty<string>(),status=draft?"draft":"ready",phaseFlags=phase?new[]{"5"}:null},door with{requires=cycle?new[]{"collect"}:Array.Empty<string>()}});
   var library=new GuideLibrary(1,"test",new(){new("test","test","","","",new[]{"visit"})},new(){current,external});
   var plan=new VisitPlan("visit","visit",new[]{"collect","independent"},true,true,"","entry","approach",new("walk",null,"exit"),"recovery",null,new[]{"fixture"},new("source_reviewed","native","fixture"),new("local",new[]{"walk_gap"},4),current.steps.Select(s=>new VisitObservation(s.id,s.plan!.mode,s.plan.target,s.requires,Array.Empty<string>())).ToArray(),new[]{new VisitPrerequisite("collect",new[]{missing?"missing":"activate"},"可复用目标作为本次访问前置",new[]{"fixture"})});
   return (library,new(new[]{plan}));
  }
  FixedGuide Engine(bool nested=false,bool phase=false){var (l,v)=Definition(nested,phase:phase);var e=new FixedGuide(l,visitPlans:v);e.Initialize(3,"map",null);return e;}
  FixedDecision Feed(FixedGuide e,bool? activation,bool opened=false,bool collected=false,bool independentDone=true,bool? phase=null){
   FixedDecision result=null!;
   for(var i=0;i<3;i++){var at=stamp.AddMilliseconds(serial++*200);var flags=new Dictionary<string,bool>{{"1",collected},{"2",independentDone},{"4",opened}};if(activation is bool b)flags["3"]=b;if(phase is bool active)flags["5"]=active;result=e.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,maxHp=100,saveSlot=3,map="map",position=new{x=0,y=0,z=0},flags}),at);}
   return result;
  }
  var engine=Engine();Check(engine.WatchIds().Contains("3"),"cross-module atomic source added to live watch");
  var result=Feed(engine,false);Check(result.step?.id=="activate"&&result.next.FirstOrDefault()?.id=="collect","missing prerequisite inserted before interrupted goal");
  Check(engine.Module.id=="visit","insertion does not move the chapter");Check(engine.Completed.Any(s=>s.id=="independent")&&!engine.Completed.Any(s=>s.id=="activate"),"independent real completion retained without fake prerequisite completion");
  result=Feed(engine,true);Check(result.step?.id=="collect"&&engine.Module.id=="visit","real activation restores original goal");
  Check(engine.Completed.Any(s=>s.id=="activate"),"external registry goal completion remains visible by stable ID");
  var already=Engine();Check(Feed(already,true).step?.id=="collect","already completed prerequisite is reused");
  var unknown=Engine();result=Feed(unknown,null);Check(result.kind=="waiting"&&result.step==null&&!unknown.Completed.Any(s=>s.id=="activate"),"unknown prerequisite is not dispatched or fabricated complete");
  var inactive=Engine(phase:true);Check(Feed(inactive,false,phase:false).kind=="prerequisites_pending","known inactive prerequisite phase is explicitly blocked");
  var unknownPhase=Engine(phase:true);Check(Feed(unknownPhase,false).kind=="waiting","unknown prerequisite phase stays unknown");
  var nested=Engine(true);Check(nested.WatchIds().Contains("4"),"nested native prerequisite is watched");
  result=Feed(nested,false,false);Check(result.step?.id=="open"&&result.next.Select(s=>s.id).SequenceEqual(new[]{"activate","collect"}),"nested door-like action resolves before activation");
  result=Feed(nested,false,true);Check(result.step?.id=="activate","nested completion returns to next prerequisite");
  result=Feed(nested,true,true);Check(result.step?.id=="collect"&&nested.Completed.Any(s=>s.id=="independent"),"nested chain restores parent and preserves parallel completion");
  var skipped=Engine();Feed(skipped,false);Check(skipped.SkipManually("activate",3),"fixture manual skip accepted");
  result=Feed(skipped,false);Check(result.step?.id=="activate"&&!skipped.PrerequisitesMet(parent),"manual skip does not satisfy execution prerequisite");
  var done=Engine();result=Feed(done,false,collected:true);Check(result.step?.id!="activate"&&done.Completed.Any(s=>s.id=="collect"),"already collected parent does not invent or require earlier completion");
  foreach(var mode in new[]{"cycle","missing","draft"}){var rejected=false;try{var (l,v)=Definition(nested:mode=="cycle",cycle:mode=="cycle",missing:mode=="missing",draft:mode=="draft");_ = new FixedGuide(l,visitPlans:v);}catch{rejected=true;}Check(rejected,mode+" dependency rejected before dispatch");}
  File.WriteAllText(Path.Combine(Hud.Root,"atomic-prerequisite-tests.json"),JsonSerializer.Serialize(new{passed=true,count=checks.Count,checks}));
 }
}
