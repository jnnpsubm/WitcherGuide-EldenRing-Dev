using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Text.Json;
using System.Security.Cryptography;
namespace GuideTestHud;
sealed record VisitAnchor(string id,string title,string map,float[] position);
sealed record VisitExit(string mode,string? anchorStepId,string description,VisitAnchor? anchor=null,AccessRegion[]? confinedRegions=null);
sealed record VisitEvidence(string order,string coordinates,string traversal);
sealed record VisitNavigation(string mode,string[] allowedTransitions,float maxAutomaticDrop);
sealed record VisitPrerequisite(string beforeStepId,string[] goalIds,string reason,string[] sources);
sealed record VisitObservation(string id,string? mode,string? target,string[] requires,string[] storyRequires,string[]? unavailableUnless=null);
sealed record VisitPlan(string id,string moduleId,string[] stepIds,bool ordered,bool dispatchReady,string reviewReason,string entry,string approach,VisitExit exit,string recovery,string? nextModule,string[] sources,VisitEvidence evidence,VisitNavigation navigation,VisitObservation[] observations,VisitPrerequisite[]? prerequisites=null);
sealed record VisitLibrary(int schemaVersion,VisitPlan[] plans);
sealed class VisitPlans {
 readonly Dictionary<string,VisitPlan> plans;
 readonly Dictionary<string,string[]> prerequisitesByStepId=new(StringComparer.Ordinal);
 readonly Dictionary<string,string> prerequisiteReasonByStepId=new(StringComparer.Ordinal);
 readonly string[] declaredPrerequisiteGoals;
 public VisitPlans(VisitPlan[] data){
  plans=data.ToDictionary(p=>p.moduleId);
  var byStep=new Dictionary<string,List<string>>(StringComparer.Ordinal);
  var reasonsByStep=new Dictionary<string,List<string>>(StringComparer.Ordinal);
  var allGoals=new HashSet<string>(StringComparer.Ordinal);
  var allGoalsList=new List<string>();
  foreach(var p in plans.Values){
   if(p.prerequisites is not {Length:>0})continue;
   foreach(var pr in p.prerequisites){
    if(!byStep.TryGetValue(pr.beforeStepId,out var ids)){ids=new List<string>();byStep[pr.beforeStepId]=ids;}
    foreach(var g in pr.goalIds){
     if(!ids.Contains(g))ids.Add(g);
     if(allGoals.Add(g))allGoalsList.Add(g);
    }
    if(!reasonsByStep.TryGetValue(pr.beforeStepId,out var rs)){rs=new List<string>();reasonsByStep[pr.beforeStepId]=rs;}
    if(!rs.Contains(pr.reason))rs.Add(pr.reason);
   }
  }
  foreach(var kv in byStep)prerequisitesByStepId[kv.Key]=kv.Value.ToArray();
  foreach(var kv in reasonsByStep)prerequisiteReasonByStepId[kv.Key]=string.Join("；",kv.Value);
  declaredPrerequisiteGoals=allGoalsList.ToArray();
 }
 public VisitPlan? For(string module)=>plans.GetValueOrDefault(module);
 public string[] PrerequisiteIds(string step)=>prerequisitesByStepId.TryGetValue(step,out var ids)?ids:Array.Empty<string>();
 public string PrerequisiteReason(string step)=>prerequisiteReasonByStepId.TryGetValue(step,out var r)?r:"";
 public string[] DeclaredPrerequisiteGoals=>declaredPrerequisiteGoals;
 public static VisitPlans Load(GuideLibrary library,string? root=null){
  if(!library.modules.Any(m=>m.id.StartsWith("stormveil.")))return new(Array.Empty<VisitPlan>());
  var data=JsonSerializer.Deserialize<VisitLibrary>(File.ReadAllText(Path.Combine(root??Hud.Root,"data/guides/visit-plans.json")))??throw new Exception("访问计划为空");
  using var bundle=JsonDocument.Parse(File.ReadAllText(Path.Combine(root??Hud.Root,"data/guides/visit-plans.json")));
  var expected=bundle.RootElement.GetProperty("worldTargetsSha256").GetString();var actual=Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(Path.Combine(root??Hud.Root,"data/guides/world-marker-targets.json"))));
  if(!string.Equals(expected,actual,StringComparison.OrdinalIgnoreCase))throw new Exception("访问计划与地图坐标版本不一致，请重新编译。");
  if(data.schemaVersion!=1)throw new Exception("访问计划版本不匹配");return new(data.plans.Where(p=>library.modules.Any(m=>m.id==p.moduleId)).ToArray());
 }
 public void Validate(GuideLibrary library){
  var all=library.modules.SelectMany(m=>m.steps).ToDictionary(s=>s.id);
  foreach(var p in plans.Values)foreach(var rule in p.prerequisites??Array.Empty<VisitPrerequisite>()){
   if(!p.stepIds.Contains(rule.beforeStepId)||rule.goalIds.Length==0||rule.goalIds.Distinct().Count()!=rule.goalIds.Length||string.IsNullOrWhiteSpace(rule.reason)||rule.sources.Length==0)throw new Exception("执行前置定义不完整："+rule.beforeStepId);
   foreach(var id in rule.goalIds)if(!all.TryGetValue(id,out var goal)||goal.status!="ready"||!goal.detectorReady||!goal.locationVerified||goal.plan==null||goal.instructionOnly)throw new Exception("执行前置目标未独立验收："+id);
   var active=new HashSet<string>();var done=new HashSet<string>();
   void Visit(string id){if(active.Contains(id))throw new Exception("执行前置循环："+id);if(!done.Add(id))return;if(!all.ContainsKey(id))throw new Exception("执行前置引用不存在："+id);active.Add(id);foreach(var child in all[id].requires.Concat(PrerequisiteIds(id)))Visit(child);active.Remove(id);}
   Visit(rule.beforeStepId);
  }
  foreach(var m in library.modules){var p=For(m.id);if(p==null){if(m.id.StartsWith("stormveil."))throw new Exception("缺少访问计划："+m.id);continue;}
   if(!p.stepIds.SequenceEqual(m.steps.Select(s=>s.id))||p.observations.Length!=m.steps.Count)throw new Exception("攻略步骤与访问计划不一致，请重新编译："+m.id);
   if(p.sources.Length==0||string.IsNullOrWhiteSpace(p.entry)||string.IsNullOrWhiteSpace(p.recovery)||p.dispatchReady&&p.evidence.order!="source_reviewed")throw new Exception("访问计划证据不完整："+m.id);
   foreach(var o in p.observations){var s=m.steps.Single(x=>x.id==o.id);if(o.mode!=s.plan?.mode||o.target!=s.plan?.target||!o.requires.SequenceEqual(s.requires)||!o.storyRequires.SequenceEqual(s.storyRequires??Array.Empty<string>())||!(o.unavailableUnless??Array.Empty<string>()).SequenceEqual(s.unavailableUnless??Array.Empty<string>()))throw new Exception("访问计划检测条件已变化："+s.id);}
   if(p.nextModule!=null&&library.modules.All(x=>x.id!=p.nextModule))throw new Exception("访问计划出口无效："+m.id);
   if((p.exit.mode is "return_anchor" or "walk_return" or "portal_return")&&(p.exit.anchor==null||p.exit.anchor.position.Length!=3||p.exit.anchor.position.Any(v=>!float.IsFinite(v))||library.modules.SelectMany(x=>x.steps).All(s=>s.id!=p.exit.anchor.id)))throw new Exception("回返锚点无效："+m.id);
   if(p.exit.confinedRegions is {} regions&&(regions.Length is <1 or >8||regions.Any(b=>b.map.Length!=12||b.min.Length!=3||b.max.Length!=3||b.min.Concat(b.max).Any(x=>!float.IsFinite(x))||b.min.Zip(b.max,(a,c)=>a>c).Any(x=>x))))throw new Exception("回返区域边界无效："+m.id);
  }
 }
 public static bool AtExit(VisitPlan p,JsonElement sample,DungeonEntrance[]? entrances=null){
  if(p.exit.mode is not ("return_anchor" or "walk_return" or "portal_return"))return true;var a=p.exit.anchor!;
  if(!sample.TryGetProperty("map",out var map)||!sample.TryGetProperty("position",out var pos))return false;
  var current=map.GetString()??"";var here=new[]{pos.GetProperty("x").GetSingle(),pos.GetProperty("y").GetSingle(),pos.GetProperty("z").GetSingle()};var there=a.position;
    if(p.exit.confinedRegions is {Length:>0} confined){
     if(current.Length!=12||current=="m00_00_00_00"||here.Any(x=>!float.IsFinite(x)))return false;
     var scope=current;var point=here;
     if(current.StartsWith("m60_")||current.StartsWith("m61_")){scope=current[..3]+"_00_00_00";point=here.Zip(WorldMapFrame.Origin(current),(x,y)=>x+y).ToArray();}
     if(!confined.Any(b=>b.map==scope&&Enumerable.Range(0,3).All(i=>point[i]>=b.min[i]&&point[i]<=b.max[i])))return true;
    }
  if(current!=a.map){
   bool World(string map,float[] point,out string world,out float[] position){
    world="";position=point;
    if(map.StartsWith("m60_")||map.StartsWith("m61_")){world=map[..3];position=point.Zip(WorldMapFrame.Origin(map),(x,y)=>x+y).ToArray();return true;}
    try{entrances??=JsonSerializer.Deserialize<DungeonEntrance[]>(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/dungeon-entrances.json")));}catch{return false;}
    var entry=entrances?.FirstOrDefault(e=>e.interiorMap==map&&e.exitEnabled&&e.interiorPosition is {Length:3});
    if(entry==null||!(entry.map.StartsWith("m60_")||entry.map.StartsWith("m61_")))return false;
    var origin=WorldMapFrame.Origin(entry.map);world=entry.map[..3];position=Enumerable.Range(0,3).Select(i=>point[i]+origin[i]+entry.position[i]-entry.interiorPosition![i]).ToArray();return true;
   }
   if(!World(current,here,out var hw,out var hp)||!World(a.map,there,out var aw,out var ap)||hw!=aw)return false;here=hp;there=ap;
  }
  var dx=here[0]-there[0];var dy=here[1]-there[1];var dz=here[2]-there[2];
  return dx*dx+dz*dz<=100&&Math.Abs(dy)<=2;
 }
 public string Summary(string module){var p=For(module);return p==null?"旧版流程：访问边界尚未复核":p.dispatchReady?"按本次访问顺序执行 · 资料核对，非全程实测":"访问流程待复核 · 不自动下发";}
 public string Description(string module){var p=For(module);return p==null?"尚未迁移到访问计划。":"入口："+p.entry+"\n流程："+p.approach+"\n离开："+p.exit.description+"\n回返："+p.recovery+"\n验证："+(p.evidence.order=="source_reviewed"?"攻略顺序已核对":"攻略顺序待复核")+"；地图点位已绑定；尚未全程实测"+"\n"+p.reviewReason+"\n来源：\n"+string.Join("\n",p.sources);}
 public static void Tests(){
  var exitPlan=new VisitPlan("faroth","faroth",Array.Empty<string>(),true,true,"","","",new("walk_return","grace","entrance",new("grace","grace","m60_12_09_02",new[]{304.627f,257.024f,507.388f})),"",null,Array.Empty<string>(),new("source_reviewed","native","fixture"),new("local",Array.Empty<string>(),4),Array.Empty<VisitObservation>());
  JsonElement ExitShot(float y,string map="m60_51_39_00")=>JsonSerializer.SerializeToElement(new{map,position=new{x=-75.47444f,y,z=124.66524f}});
  if(!AtExit(exitPlan,ExitShot(257.35147f))||!AtExit(exitPlan,ExitShot(257.35147f,"m60_51_39_16"))||AtExit(exitPlan,ExitShot(267.35147f))||AtExit(exitPlan,ExitShot(257.35147f,"m61_51_39_00")))throw new Exception("Overworld return-anchor frame/height regression");
  GuideStep Step(string id,string flag)=>new(id,id,new(id,"flag_true",flag,"fixture",""),"ready",true,true,true,new[]{"fixture"},Array.Empty<string>());
  var a=new GuideModule("v1","first",new[]{"map"},true,"",new(){Step("a","1"),Step("b","2")});var b=new GuideModule("v2","second",new[]{"map"},true,"",new(){Step("c","3")});
  var library=new GuideLibrary(1,"p",new(){new("p","p","","","",new[]{"v1","v2"})},new(){a,b});
  VisitPlan Plan(GuideModule m,string? next,VisitExit exit,bool ready=true)=>new(m.id,m.id,m.steps.Select(s=>s.id).ToArray(),true,ready,"review needed","entry","sweep",exit,"return",next,new[]{"fixture"},new(ready?"source_reviewed":"review_required","native","not_fully_field_verified"),new("local",new[]{"walk_gap"},4),m.steps.Select(s=>new VisitObservation(s.id,s.plan?.mode,s.plan?.target,s.requires,s.storyRequires??Array.Empty<string>())).ToArray());
  var first=Plan(a,"v2",new("walk_return","a","return",new("a","anchor","map",new float[]{0,0,0})));var second=Plan(b,null,new("walk",null,"exit"));
  var portal=first with{exit=first.exit with{mode="portal_return"}};
  var confined=first with{exit=new("walk_return","a","exit",new("a","outside","m60_35_45_00",new float[]{110,271,-40}),new[]{new AccessRegion("m14_00_00_00",new float[]{-1000,-1200,-1000},new float[]{1000,500,1000}),new AccessRegion("m60_00_00_00",new float[]{8800,260,11483},new float[]{9140,335,11950})})};
  JsonElement Place(string map,float x,float y,float z)=>JsonSerializer.SerializeToElement(new{map,position=new{x,y,z}});
  if(AtExit(confined,Place("m14_00_00_00",125,90,-174))||AtExit(confined,Place("m60_35_46_00",-93,321,-33))||AtExit(confined,Place("m00_00_00_00",0,0,0))||!AtExit(confined,Place("m60_39_39_00",-34,320,96)))throw new Exception("Academy exit failed to distinguish inside, bridge, unknown map and actual outdoor return");
  JsonElement PortalShot(float x)=>JsonSerializer.SerializeToElement(new{map="map",position=new{x,y=0,z=0}});
  if(AtExit(portal,PortalShot(60))||!AtExit(portal,PortalShot(0)))throw new Exception("Post-boss portal return completed before actual arrival");
  var cavePosition=new[]{103.042f,654.752f,-55.198f};
  var caveExit=first with{exit=new("walk_return","a","cave exit",new("a","cave exit","m31_19_00_00",cavePosition))};
  var caveTransform=new[]{new DungeonEntrance("m31_19_00_00","m60_37_52_00",cavePosition,"native spawn fixture",cavePosition)};
  JsonElement Outside(float y)=>JsonSerializer.SerializeToElement(new{map="m60_37_52_00",position=new{x=cavePosition[0],y,z=cavePosition[2]}});
  if(!AtExit(caveExit,Outside(cavePosition[1]),caveTransform)||AtExit(caveExit,Outside(cavePosition[1]+15),caveTransform)||AtExit(caveExit,Outside(cavePosition[1]),Array.Empty<DungeonEntrance>()))throw new Exception("Dungeon exit crossing lost its verified frame or height restriction");
  var returnTarget=WorldMarkerBridge.ReturnTarget(first.exit.anchor!);
  if(returnTarget.id!="visit.return:a"||returnTarget.kind!="walk_return"||returnTarget.continuation!=null)throw new Exception("Walking return became a collectible or access-stage task");
  var engine=new FixedGuide(library,visitPlans:new(new[]{first,second}));engine.Initialize(0,"map",null);var start=DateTimeOffset.UtcNow;FixedDecision decision=null!;
  JsonElement Sample(int i,bool one,bool two,float x=20)=>JsonSerializer.SerializeToElement(new{at=start.AddMilliseconds(i*200),hp=100,map="map",position=new{x,y=0,z=0},flags=new Dictionary<string,bool>{{"1",one},{"2",two},{"3",false}}});
  for(int i=0;i<3;i++)decision=engine.Evaluate(Sample(i,false,false),start.AddMilliseconds(i*200));
  if(decision.step?.id!="a"||decision.next.Any(s=>s.id=="c"))throw new Exception("Visit leaked a later-room goal");
  for(int i=3;i<6;i++)decision=engine.Evaluate(Sample(i,false,true),start.AddMilliseconds(i*200));
  if(decision.step?.id!="a"||!engine.Completed.Any(s=>s.id=="b"))throw new Exception("Observed out-of-order pickup lost");
  for(int i=6;i<9;i++)decision=engine.Evaluate(Sample(i,true,true),start.AddMilliseconds(i*200));
  if(decision.kind!="visit_return"||engine.Module.id!="v1")throw new Exception("Visit exited without return anchor");
  for(int i=9;i<12;i++)decision=engine.Evaluate(Sample(i,true,true,0),start.AddMilliseconds(i*200));
  if(decision.step?.id!="c"||engine.Module.id!="v2")throw new Exception("Return anchor did not release next visit");
  var blocked=new FixedGuide(library,visitPlans:new(new[]{first with{exit=new("walk",null,"exit")},second with{dispatchReady=false}}));blocked.Initialize(0,"map",null);
  for(int i=0;i<3;i++)decision=blocked.Evaluate(Sample(i,true,true),start.AddMilliseconds(i*200));
  if(decision.kind!="visit_review_required"||decision.step!=null)throw new Exception("Unreviewed visit dispatched");
  var c=new GuideModule("v3","third",new[]{"map"},false,"",new(){Step("d","4")});
  var chainLibrary=library with{guides=new(){new("p","p","","","",new[]{"v1","v2","v3"})},modules=new(){a,b,c}};
  var chain=new FixedGuide(chainLibrary,visitPlans:new(new[]{first with{exit=new("walk",null,"exit")},second with{nextModule="v3"},Plan(c,null,new("walk",null,"exit"))}));chain.Initialize(0,"map",null);
  for(int i=0;i<12;i++){var at=start.AddMilliseconds(i*200);decision=chain.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="map",position=new{x=0,y=0,z=0},flags=new Dictionary<string,bool>{{"1",true},{"2",true},{"3",true},{"4",false}}}),at);}
  if(decision.step?.id!="d"||chain.Module.id!="v3")throw new Exception("Pre-collected next visit trapped the guide at content_pending");
  // Claude 2026-10-26: a complete visit whose exit is a completed loose module must reach the next loose module that still has a goal.
  var empty=new GuideModule("vempty","empty visit",new[]{"map"},false,"",new());
  var looseDone=new GuideModule("ldone","done sweep",new[]{"map"},false,"",new(){Step("e","5")});
  var looseNext=new GuideModule("lnext","next sweep",new[]{"map"},false,"",new(){Step("f","6")});
  var looseLibrary=library with{guides=new(){new("p","p","","","",new[]{"vempty","ldone","lnext"})},modules=new(){empty,looseDone,looseNext}};
  var loose=new FixedGuide(looseLibrary,visitPlans:new(new[]{Plan(empty,"ldone",new("walk",null,"exit"))}));loose.Initialize(0,"map",null);
  for(int i=0;i<16;i++){var at=start.AddMilliseconds((40+i)*200);decision=loose.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="map",position=new{x=0,y=0,z=0},flags=new Dictionary<string,bool>{{"5",true},{"6",false}}}),at);}
  if(decision.step?.id!="f"||loose.Module.id!="lnext")throw new Exception("Complete visit with a loose exit module trapped the guide at "+decision.kind+" in "+loose.Module.id);
  // Claude 2026-10-26 (user: north pastures after the Sealed Tunnel): a loose module may host a catch-up visit; its goals must be read
  // (Relevant) so the outstanding catch-up is dispatched, and the guide returns to the loose module afterwards.
  var catchVisit=new GuideModule("vcatch","catch-up visit",new[]{"map"},false,"",new(){Step("h","7")});
  var host=new GuideModule("lhost","loose host",new[]{"map"},false,"",new(){Step("g","8")},catchUpBefore:new[]{"vcatch"});
  var hostLibrary=library with{guides=new(){new("p","p","","","",new[]{"vcatch","lhost"})},modules=new(){catchVisit,host}};
  var hosted=new FixedGuide(hostLibrary,visitPlans:new(new[]{Plan(catchVisit,null,new("walk",null,"exit"))}));hosted.Initialize(0,"map",null);hosted.SelectModule("lhost");
  var hostTick=0;
  void FeedHost(bool caught){for(int i=0;i<10;i++){var at=start.AddMilliseconds((80+hostTick++)*200);decision=hosted.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="map",position=new{x=0,y=0,z=0},flags=new Dictionary<string,bool>{{"7",caught},{"8",false}}}),at);}}
  FeedHost(false);if(decision.step?.id!="h"||hosted.Module.id!="vcatch")throw new Exception("Loose module did not dispatch its outstanding catch-up visit: "+decision.kind+" "+hosted.Module.id);
  FeedHost(true);if(decision.step?.id!="g"||hosted.Module.id!="lhost")throw new Exception("Finished catch-up did not return to the loose host: "+decision.kind+" "+hosted.Module.id);
 }
}
