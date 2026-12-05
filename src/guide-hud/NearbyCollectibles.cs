using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace GuideTestHud;
sealed record WorldAnnotation(string id,string map,float[] position,string source,string schedule,bool stateKnown,string title,string? goalId=null);
sealed record NearbyResult(WorldAnnotation[] annotations,string[] watchIds,int candidates,string groundState);

// Nearby annotations never enter the navigator's target queue. A source binding
// is required: inventory ownership and a similarly named item are insufficient.
sealed class NearbyCollectibles {
 internal const int Limit=64,WatchLimit=128;
 sealed record Candidate(string id,string stepId,string moduleId,string title,string flag,string map,float[] position,string source);
 readonly Candidate[] catalog;
 NearbyCollectibles(Candidate[] candidates){catalog=candidates;}
 internal static string ClassifySource(string? kind,string? model)=>
  kind is "treasure" or "gathering"||(kind=="scripted-reward"&&string.Equals(model,"c4191",StringComparison.OrdinalIgnoreCase))?"fixed":"enemy_drop";
 public NearbyCollectibles(GuideLibrary library,string root){
  var steps=library.modules.SelectMany(m=>m.steps.Select(s=>(module:m,step:s))).ToDictionary(x=>x.step.id);
  using var atlas=JsonDocument.Parse(File.ReadAllText(Path.Combine(root,"data/guides/regional-atlas.json")));
  var records=atlas.RootElement.GetProperty("records").EnumerateArray().GroupBy(r=>r.GetProperty("id").GetString()!).ToDictionary(g=>g.Key,g=>g.First());
  var world=JsonSerializer.Deserialize<WorldTargetLibrary>(File.ReadAllText(Path.Combine(root,"data/guides/world-marker-targets.json")))!;
  catalog=world.targets.Where(t=>steps.ContainsKey(t.stepId)&&steps[t.stepId].step.status=="ready"&&records.ContainsKey(t.sourceId)).Select(t=>{
   var native=records[t.sourceId];var kind=native.GetProperty("kind").GetString();var row=steps[t.stepId];
   var model=native.TryGetProperty("model",out var mEl)&&mEl.ValueKind==JsonValueKind.String?mEl.GetString():null;
   // Enemy spawn points are potential rewards. Only a live resolved drop can
   // annotate those as an item on the ground.
   // Teardrop Scarabs (kind=="scripted-reward", model=="c4191") award permanent one-time
   // rewards directly into inventory on defeat without spawning a groundLoot item, so they
   // are classified as fixed nearby collectibles while their reward flag remains false.
   if(native.GetProperty("map").GetString()!=t.map)return null;
   var position=native.GetProperty("localPosition").EnumerateArray().Select(x=>x.GetSingle()).ToArray();
   if(!position.SequenceEqual(t.position))return null;
   var flag=kind=="gathering"?"geo|"+native.GetProperty("geometryKey").GetString():native.GetProperty("flag").GetUInt32().ToString();
   if(flag=="0"||flag!=t.flag)return null;
   return new Candidate(t.sourceId,t.stepId,row.module.id,row.step.title,flag,t.map,position,ClassifySource(kind,model));
  }).Where(c=>c!=null).Select(c=>c!).DistinctBy(c=>c.id+":"+c.flag+":"+c.stepId).ToArray();
 }
 internal static bool? Flag(JsonElement sample,string id){
  var geometry=id.StartsWith("geo|",StringComparison.Ordinal);return sample.TryGetProperty(geometry?"geometry":"flags",out var flags)&&flags.TryGetProperty(geometry?id[4..]:id,out var value)&&value.ValueKind is JsonValueKind.True or JsonValueKind.False?value.GetBoolean():null;
 }
 internal static float[]? Local(string source,float[] p,string map){
  if(p.Length!=3||p.Any(x=>!float.IsFinite(x))||source.Length!=12||map.Length!=12)return null;
  if(source==map)return p;
  if(source[..3]!=map[..3]||source[..3] is not ("m60" or "m61"))return null;
  try{var a=WorldMapFrame.Origin(source);var b=WorldMapFrame.Origin(map);return new[]{p[0]+a[0]-b[0],p[1],p[2]+a[2]-b[2]};}catch{return null;}
 }
 public NearbyResult Observe(FixedGuide guide,JsonElement sample,string? activeGoalId=null){
  if(!sample.TryGetProperty("map",out var m)||!sample.TryGetProperty("position",out var pos))return new(Array.Empty<WorldAnnotation>(),Array.Empty<string>(),0,"position_unavailable");
  var map=m.GetString()??"";var player=new[]{pos.GetProperty("x").GetSingle(),pos.GetProperty("y").GetSingle(),pos.GetProperty("z").GetSingle()};
  double Distance(string source,float[] p){var local=Local(source,p,map);return local==null?double.MaxValue:local.Zip(player,(a,b)=>(double)(a-b)*(a-b)).Sum();}
  var modules=guide.Profile.modules.ToHashSet();var steps=guide.Library.modules.SelectMany(x=>x.steps).ToDictionary(s=>s.id);
  var near=catalog.Where(c=>c.source=="fixed"&&modules.Contains(c.moduleId)&&Distance(c.map,c.position)<=80*80).OrderBy(c=>Distance(c.map,c.position)).ToArray();
  var watch=new List<string>();var annotations=new List<WorldAnnotation>();
  foreach(var c in near){
   if(Flag(sample,c.flag)==true)continue;
   if(!watch.Contains(c.flag)&&watch.Count<WatchLimit)watch.Add(c.flag);var step=steps[c.stepId];
   var now=c.moduleId==guide.Module.id&&guide.PrerequisitesMet(step)&&!guide.IsUnavailable(step)&&!guide.ManualSkipped.Any(s=>s.id==step.id)&&(step.phaseFlags??Array.Empty<string>()).All(f=>Flag(sample,f)==true)&&(step.phaseAnyFlags is not {Length:>0}||step.phaseAnyFlags.Any(f=>Flag(sample,f)==true));
   annotations.Add(new(c.id,c.map,c.position,c.source,now?"current":"later",Flag(sample,c.flag)!=null,c.title,c.stepId));
  }
  var groundState="reader_unavailable";
  if(sample.TryGetProperty("groundLoot",out var ground)&&ground.TryGetProperty("known",out var known)&&known.ValueKind==JsonValueKind.True){
   groundState=ground.GetProperty("state").GetString()??"unknown";
   foreach(var item in ground.GetProperty("entries").EnumerateArray()){
    var source=item.GetProperty("source").GetString()??"unknown_drop";var nativeMap=item.GetProperty("map").GetString()??"";var p=item.GetProperty("position").EnumerateArray().Select(x=>x.GetSingle()).ToArray();if(Distance(nativeMap,p)>80*80)continue;
    var flag=item.GetProperty("flag").GetString()??"0";var readable=uint.TryParse(flag,out var f)&&f is >0 and <uint.MaxValue;
    if(readable&&Flag(sample,flag)==true)continue;
    if(readable&&!watch.Contains(flag)&&watch.Count<WatchLimit)watch.Add(flag);
    var match=annotations.FindIndex(a=>near.Any(c=>c.id==a.id&&c.flag==flag)&&Distance(a.map,a.position)<double.MaxValue&&Local(a.map,a.position,nativeMap) is { } q&&q.Zip(p,(u,v)=>(u-v)*(u-v)).Sum()<9);
    if(match>=0){var old=annotations[match];annotations[match]=old with{position=p,map=nativeMap,source=source};continue;}
    var bound=catalog.FirstOrDefault(c=>modules.Contains(c.moduleId)&&c.flag==flag&&Local(c.map,c.position,nativeMap) is { } q&&q.Zip(p,(u,v)=>(u-v)*(u-v)).Sum()<(source=="enemy_drop"?10000:9));
    var schedule=bound==null?"unlisted":bound.moduleId==guide.Module.id?"current":"later";
    annotations.Add(new(item.GetProperty("id").GetString()!,nativeMap,p,source,schedule,!readable||Flag(sample,flag)!=null,bound?.title??(source=="enemy_drop"?"怪物实际掉落":source=="fixed"?"固定物品·未收录":"掉落物·来源待确认"),bound?.stepId));
   }
  }else if(sample.TryGetProperty("groundLoot",out ground)&&ground.TryGetProperty("state",out var state))groundState=state.GetString()??groundState;
  // Multiple rewards on one corpse need one visible symbol, with any pending
  // source keeping it present. Prefer the current visit when sources overlap.
  var grouped=annotations.GroupBy(a=>a.map+":"+string.Join(',',a.position.Select(v=>MathF.Round(v*5))))
   .Select(g=>g.OrderBy(a=>activeGoalId!=null&&a.goalId==activeGoalId?-1:a.schedule=="current"?0:a.schedule=="later"?1:2).First()).OrderBy(a=>Distance(a.map,a.position)).ToArray();
  return new(grouped.Take(Limit).ToArray(),watch.Distinct().Take(WatchLimit).ToArray(),grouped.Length,groundState);
 }
 public static void Tests(){
  var sample=JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{{"1",true},{"2",false}},geometry=new Dictionary<string,bool>{{"map:part",false}}});
  if(Flag(sample,"1")!=true||Flag(sample,"2")!=false||Flag(sample,"3")!=null||Flag(sample,"geo|map:part")!=false)throw new Exception("Nearby item unknown-state handling failed");
  var p=Local("m60_45_36_00",new[]{1f,2f,3f},"m60_45_36_16");if(p==null||!p.SequenceEqual(new[]{1f,2f,3f})||Local("m14_00_00_00",new float[3],"m60_45_36_00")!=null)throw new Exception("Nearby item map frame isolation failed");
  GuideStep Step(string id,string flag)=>new(id,id,new("拾取物品","flag_true",flag,"source",""),"ready",true,true,true,new[]{"fixture"},Array.Empty<string>());
  var one=Step("one","1");var two=Step("two","2");var enemy=Step("enemy","4");
  var library=new GuideLibrary(1,"test",new(){new("test","test","","","",new[]{"first","later"})},new(){new("first","first",new[]{"m14_00_00_00"},true,"",new(){one}),new("later","later",new[]{"m14_00_00_00"},true,"",new(){two,enemy})});
  var guide=new FixedGuide(library,visitPlans:new(Array.Empty<VisitPlan>()));guide.Initialize(0,"m14_00_00_00",null);guide.SelectModule("first");
  var annotations=new NearbyCollectibles(new[]{new Candidate("one","one","first","one","1","m14_00_00_00",new[]{1f,0f,0f},"fixed"),new Candidate("two","two","later","two","2","m14_00_00_00",new[]{2f,0f,0f},"fixed"),new Candidate("enemy","enemy","later","enemy","4","m14_00_00_00",new[]{3f,0f,0f},"enemy_drop")});
  JsonElement Shot(bool collected,bool drop)=>JsonSerializer.SerializeToElement(new{map="m14_00_00_00",position=new{x=0f,y=0f,z=0f},flags=new Dictionary<string,bool>{{"1",collected},{"2",false},{"4",false}},groundLoot=new{known=true,state="ready",entries=drop?new[]{new{id="actual-drop",source="enemy_drop",map="m14_00_00_00",position=new[]{3f,0f,0f},flag="4"}}:Array.Empty<object>()}});
  var before=annotations.Observe(guide,Shot(false,false));if(before.annotations.Length!=2||before.annotations.Single(a=>a.id=="one").schedule!="current"||before.annotations.Single(a=>a.id=="two").schedule!="later")throw new Exception("Nearby visit scheduling or potential-enemy-loot filter failed");
  if(before.annotations.Single(a=>a.id=="one").goalId!="one"||before.annotations.Single(a=>a.id=="two").goalId!="two")throw new Exception("Annotation lost exact goal/source binding");
  var after=annotations.Observe(guide,Shot(true,true));if(after.annotations.Length!=2||after.annotations.Any(a=>a.id=="one")||after.annotations.Single(a=>a.source=="enemy_drop").schedule!="later")throw new Exception("Collected annotation retained or resolved guaranteed drop lost guide binding");
  var shared=new NearbyCollectibles(new[]{new Candidate("source-one","one","first","one","1","m14_00_00_00",new[]{1f,0f,0f},"fixed"),new Candidate("source-two","two","later","two","2","m14_00_00_00",new[]{1f,0f,0f},"fixed")});
  if(shared.Observe(guide,Shot(false,false),"two").annotations.Single().goalId!="two")throw new Exception("Grouped corpse hid the active source");
  if(shared.Observe(guide,Shot(false,false),"one").annotations.Single().goalId!="one")throw new Exception("Target switch kept old grouped source");
  if(shared.Observe(guide,Shot(true,false),"one").annotations.Any(a=>a.goalId=="one"))throw new Exception("Collected active source remained highlighted");
  if(after.annotations.Single(a=>a.source=="enemy_drop").goalId!="enemy")throw new Exception("Actual enemy drop lost atomic goal binding");
  // QA P0-3 / Ticket 20261205-141303-3bcef3b7: live Teardrop Scarabs (scripted-reward c4191) must surface as fixed nearby collectibles while uncollected and clear once defeated, while normal enemies stay enemy_drop.
  if(ClassifySource("treasure",null)!="fixed"||ClassifySource("gathering",null)!="fixed")throw new Exception("Treasure/gathering classification regressed");
  if(ClassifySource("scripted-reward","c4191")!="fixed")throw new Exception("Teardrop Scarab (scripted-reward c4191) must classify as fixed nearby collectible");
  if(ClassifySource("enemy-guaranteed","c4240")!="enemy_drop"||ClassifySource("scripted-reward","c4810")!="enemy_drop")throw new Exception("Non-scarab enemy spawn must remain enemy_drop");
  var libPath=Path.Combine(Hud.Root,"data/guides/library.json");
  var atlasPath=Path.Combine(Hud.Root,"data/guides/regional-atlas.json");
  var wmtPath=Path.Combine(Hud.Root,"data/guides/world-marker-targets.json");
  if(File.Exists(libPath)&&File.Exists(atlasPath)&&File.Exists(wmtPath)){
   var shippedLib=JsonSerializer.Deserialize<GuideLibrary>(File.ReadAllText(libPath))!;
   var shippedNearby=new NearbyCollectibles(shippedLib,Hud.Root);
   var scarabFixed=shippedNearby.catalog.Where(c=>c.id.Contains(":actor:c4191_",StringComparison.OrdinalIgnoreCase)&&c.source=="fixed").ToArray();
   if(scarabFixed.Length<80)throw new Exception($"Expected >=80 c4191 Teardrop Scarabs indexed as fixed, got {scarabFixed.Length}");
   if(!scarabFixed.Any(c=>c.stepId=="native.pickup.540136"&&c.flag=="540136"))throw new Exception("Ticket 3bcef3b7 scarab native.pickup.540136 missing from fixed nearby catalog");
   var shippedGuide=new FixedGuide(shippedLib,visitPlans:VisitPlans.Load(shippedLib,Hud.Root));
   shippedGuide.Initialize(0,"m60_43_33_00",null);
   shippedGuide.SelectModule("limgrave.weeping-valley");
   var shotUncollected=JsonSerializer.SerializeToElement(new{map="m60_43_33_00",position=new{x=54.0f,y=46.0f,z=-75.0f},flags=new Dictionary<string,bool>{{"540136",false}}});
   var resUncollected=shippedNearby.Observe(shippedGuide,shotUncollected);
   if(!resUncollected.annotations.Any(a=>a.goalId=="native.pickup.540136"&&a.source=="fixed"))throw new Exception("3bcef3b7 live scarab 540136 not surfaced within 80m before defeat");
   var shotCollected=JsonSerializer.SerializeToElement(new{map="m60_43_33_00",position=new{x=54.0f,y=46.0f,z=-75.0f},flags=new Dictionary<string,bool>{{"540136",true}}});
   var resCollected=shippedNearby.Observe(shippedGuide,shotCollected);
   if(resCollected.annotations.Any(a=>a.goalId=="native.pickup.540136"))throw new Exception("3bcef3b7 scarab 540136 remained after flag=true");
   Console.WriteLine($"PASS NearbyCollectibles c4191 Teardrop Scarab checks ({scarabFixed.Length} fixed scarabs indexed; 540136 surfaced & cleared)");
  }
 }
}
