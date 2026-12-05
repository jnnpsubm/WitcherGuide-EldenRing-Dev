using System;
using System.IO;
using System.Linq;
using System.Text.Json;
namespace GuideTestHud;
sealed record PickupApproach(string stepId,string map,float[] position,float[] pickupPosition,string instruction,string targetKind="item",float terminalRadius=0,string? whenFlag=null,string? targetMap=null,float[][]? terminalPath=null,float[]? indicatorPosition=null);
sealed record PickupApproachLibrary(int schemaVersion,PickupApproach[] records);
static class PickupApproaches {
 static bool OnTerminalPath(float x,float y,float z,float[][] path){
  for(int index=1;index<path.Length;index++){
   var first=path[index-1];var next=path[index];float dx=next[0]-first[0],dz=next[2]-first[2],length=dx*dx+dz*dz;
   var t=length<1e-6f?0:Math.Clamp(((x-first[0])*dx+(z-first[2])*dz)/length,0,1);
   float ex=x-first[0]-t*dx,ez=z-first[2]-t*dz;
   if(ex*ex+ez*ez<=.36f&&Math.Abs(y-first[1]-t*(next[1]-first[1]))<=.35f)return true;
  }
  return false;
 }
 static bool SameWorld(string a,string b){
  static string World(string m)=>m.StartsWith("m60_",StringComparison.Ordinal)?"m60":m.StartsWith("m61_",StringComparison.Ordinal)?"m61":m;
  return string.Equals(World(a),World(b),StringComparison.Ordinal);
 }
 public static PickupApproach[] Load()=>JsonSerializer.Deserialize<PickupApproachLibrary>(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/pickup-approaches.json")))?.records??Array.Empty<PickupApproach>();
 public static WorldTarget[] Resolve(WorldTarget[] targets,PickupApproach[] approaches,JsonElement? sample=null)=>targets.Select(t=>{
  var a=approaches.FirstOrDefault(a=>a.stepId==t.id&&a.map==t.map&&t.kind==a.targetKind&&(a.whenFlag==null||sample is JsonElement shot&&shot.TryGetProperty("flags",out var flags)&&flags.TryGetProperty(a.whenFlag,out var bit)&&bit.ValueKind==JsonValueKind.True));
  if(a!=null&&a.targetMap!=null&&!SameWorld(a.map,a.targetMap)&&sample is JsonElement worldState&&worldState.TryGetProperty("map",out var curMap)&&string.Equals(curMap.GetString(),a.map,StringComparison.Ordinal))return t;
  if(a!=null&&(a.terminalRadius>0||a.terminalPath!=null)&&sample is JsonElement state&&state.TryGetProperty("map",out var map)&&map.GetString()==a.map&&state.TryGetProperty("position",out var p)){
   var dx=p.GetProperty("x").GetSingle()-a.pickupPosition[0];var dy=p.GetProperty("y").GetSingle()-a.pickupPosition[1];var dz=p.GetProperty("z").GetSingle()-a.pickupPosition[2];
   if(a.terminalPath!=null?OnTerminalPath(p.GetProperty("x").GetSingle(),p.GetProperty("y").GetSingle(),p.GetProperty("z").GetSingle(),a.terminalPath):dx*dx+dz*dz<=a.terminalRadius*a.terminalRadius&&Math.Abs(dy)<1.8f)return t with{kind="pickup_terminal"};
  }
  return a==null?t:t with{map=a.targetMap??t.map,position=a.position,kind=a.targetKind is "mechanism" or "door_operation"?"mechanism_approach":"pickup_approach"};
 }).ToArray();
 // Claude 2026-10-27 (user 18:52 '能否在导航线上增加指示线，不用于行走，只用于指示目标在哪里'): when the current goal is an approach whose real
 // item sits well above the approach point (scarab under an arch, item on a high ledge), mark it with a vertical column of the goal's own
 // annotations under the item (the renderer draws them red as the active goal, 0.85 m above each point). Not a route segment or action:
 // the route still ends at the approach point. Horizontal-only offsets get no marker (a straight pointer could cross walls).
 public static WorldAnnotation[] Indicators(WorldTarget[] selected,PickupApproach[] approaches){
  if(selected.Length==0||selected[0].kind is not ("pickup_approach" or "mechanism_approach"))return Array.Empty<WorldAnnotation>();
  var a=approaches.FirstOrDefault(x=>x.stepId==selected[0].id);if(a==null||a.position.Length!=3||a.pickupPosition.Length!=3)return Array.Empty<WorldAnnotation>();
  var marker=a.indicatorPosition??a.pickupPosition;
  var rise=marker[1]-a.position[1];if(rise<3)return Array.Empty<WorldAnnotation>();
  var count=Math.Min(8,(int)Math.Floor((rise-1)/2)+1);var step=(rise-1.5f)/Math.Max(1,count-1);
  return Enumerable.Range(0,count).Select(i=>new WorldAnnotation("approach-target:"+a.stepId+":"+i,a.map,new[]{marker[0],a.position[1]+i*step,marker[2]},"fixed","current",true,"目标在上方",a.stepId)).ToArray();
 }
 public static void Validate(WorldTarget[] targets,PickupApproach[] approaches){
  foreach(var a in approaches){
   if(a.indicatorPosition!=null&&(a.indicatorPosition.Length!=3||a.indicatorPosition.Any(n=>!float.IsFinite(n))||a.targetMap!=null&&a.targetMap!=a.map))throw new Exception("指示物坐标或地图无效："+a.stepId);
   if(a.terminalPath!=null&&(a.terminalPath.Length is <2 or >128||a.terminalPath.Any(v=>v==null||v.Length!=3||v.Any(n=>!float.IsFinite(n)))))throw new Exception("实走末段坐标无效："+a.stepId);
   if(a.position.Length!=3||a.pickupPosition.Length!=3||a.position.Concat(a.pickupPosition).Any(x=>!float.IsFinite(x)))throw new Exception("交互落脚点坐标无效："+a.stepId);
   if(!targets.Any(t=>t.id==a.stepId&&t.map==a.map&&t.kind==a.targetKind))throw new Exception("交互落脚点与运行时目标类型／地图不匹配："+a.stepId+" / "+a.targetKind);
  }
 }
 public static void Tests(){
  {var high=new PickupApproach("scarab","m60_36_44_00",new float[]{-84.2f,237.55f,7.52f},new float[]{-86f,249.3f,6.5f},"shoot");var flat=new PickupApproach("npc","map",new float[]{1,2,3},new float[]{40,2.5f,3},"talk");
   var hi=Indicators(new[]{new WorldTarget("scarab","m60_36_44_00",high.position,"pickup_approach")},new[]{high,flat});var lo=Indicators(new[]{new WorldTarget("npc","map",flat.position,"pickup_approach")},new[]{high,flat});var plain=Indicators(new[]{new WorldTarget("scarab","m60_36_44_00",high.pickupPosition,"item")},new[]{high});
   if(hi.Length<2||hi.Length>8||hi.Any(x=>x.goalId!="scarab"||x.source!="fixed"||x.position[0]!=high.pickupPosition[0]||x.position[2]!=high.pickupPosition[2]||x.position[1]<high.position[1]-0.01f||x.position[1]>high.pickupPosition[1]-1.4f)||lo.Length!=0||plain.Length!=0)throw new Exception("Approach indicator must be a vertical column under an elevated real item of the current approach goal only");}
  var jar=new PickupApproach("jar","m61_47_41_00",new[]{115.054f,23.583f,-32.672f},new[]{115.054f,23.583f,-32.672f},"shoot",indicatorPosition:new[]{114.154f,48.569f,-32.676f});
  var resolved=Resolve(new[]{new WorldTarget("jar",jar.map,jar.pickupPosition,"item")},new[]{jar});
  var column=Indicators(resolved,new[]{jar});
  if(!resolved[0].position.SequenceEqual(jar.pickupPosition)||column.Length!=8||column.Any(p=>p.position[0]!=jar.indicatorPosition![0])||column[^1].position[1]<=45f)throw new Exception("Hanging jar marker moved the pickup or lost the overhead target");
  var a=new PickupApproach("item","map",new float[]{1,2,3},new float[]{4,2,3},"approach");
  var original=new WorldTarget("item","map",a.pickupPosition,"item");var target=Resolve(new[]{original},new[]{a})[0];
  if(target.id!=original.id||target.kind!="pickup_approach"||!original.position.SequenceEqual(a.pickupPosition)||!target.position.SequenceEqual(a.position))throw new Exception("Pickup approach changed completion identity or exact item binding");
  if(Resolve(new[]{original with{kind="visit_entry"}},new[]{a})[0].kind!="visit_entry")throw new Exception("Pickup approach overrode mandatory visit access");
  var treasure=original with{kind="treasure"};bool rejected=false;
  try{Validate(new[]{treasure},new[]{a});}catch(Exception){rejected=true;}
  if(!rejected)throw new Exception("Treasure/item approach mismatch passed publication validation");
  var exact=a with{targetKind="treasure"};Validate(new[]{treasure},new[]{exact});
  if(!Resolve(new[]{treasure},new[]{exact})[0].position.SequenceEqual(a.position))throw new Exception("Treasure approach did not reach its reviewed standing point");
  var door=original with{kind="door_operation"};var doorApproach=a with{targetKind="door_operation"};
  if(Resolve(new[]{door},new[]{doorApproach})[0].kind!="mechanism_approach")throw new Exception("Door approach lost operation semantics");
  var crossApproach=new PickupApproach("native.pickup.10017010","m10_01_00_00",new float[]{-120.056f,358.905f,-87.782f},new float[]{-40.808f,43.53f,-159.328f},"waygate","item",150f,null,"m60_34_47_00");
  var crossTarget=new WorldTarget("native.pickup.10017010","m10_01_00_00",crossApproach.pickupPosition,"item");
  using var outsideDoc=JsonDocument.Parse("{\"map\":\"m60_08_11_02\",\"position\":{\"x\":-64.6,\"y\":378.4,\"z\":282.0}}");
  var outside=Resolve(new[]{crossTarget},new[]{crossApproach},outsideDoc.RootElement)[0];
  if(outside.map!="m60_34_47_00"||outside.kind!="pickup_approach"||!outside.position.SequenceEqual(crossApproach.position))throw new Exception("Cross-world approach did not route to waygate while player is outside target world");
  using var insideDoc=JsonDocument.Parse("{\"map\":\"m10_01_00_00\",\"position\":{\"x\":-31.846,\"y\":22.486,\"z\":-97.97}}");
  var inside=Resolve(new[]{crossTarget},new[]{crossApproach},insideDoc.RootElement)[0];
  if(inside.map!="m10_01_00_00"||inside.kind!="item"||!inside.position.SequenceEqual(crossTarget.position))throw new Exception("Cross-world approach redirected player back to waygate after arriving in target map");
 }
}
