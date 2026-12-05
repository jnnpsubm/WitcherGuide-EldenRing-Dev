using System;
using System.IO;
using System.Linq;
using System.Text.Json;
namespace GuideTestHud;
sealed record AccessPoint(string map,float[] position);
sealed record AccessRegion(string map,float[] min,float[] max);
sealed record GuideAccessStage(string[] stepIds,AccessPoint entry,string[] allowedMaps,AccessRegion completeRegion,AccessPoint? completeTarget=null,string entryKind="access_entrance",string[]? allowedMapPrefixes=null);
sealed record GuideAccessLibrary(int schemaVersion,GuideAccessStage[] stages);
static class GuideAccessStages {
 public static GuideAccessStage[] Load(){
  GuideAccessStage[] Read(string name){try{return JsonSerializer.Deserialize<GuideAccessLibrary>(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/"+name)))?.stages.Where(Valid).ToArray()??Array.Empty<GuideAccessStage>();}catch{return Array.Empty<GuideAccessStage>();}}
  return Read("visit-plans.json");
 }
 static bool Vec(float[] p)=>p.Length==3&&p.All(float.IsFinite);
 static bool Valid(GuideAccessStage s)=>s.stepIds.Length>0&&Vec(s.entry.position)&&Vec(s.completeRegion.min)&&Vec(s.completeRegion.max)&&s.completeRegion.min.Zip(s.completeRegion.max,(a,b)=>a<=b).All(x=>x)&&(s.completeTarget==null||Vec(s.completeTarget.position));
 public static WorldTarget[] Resolve(WorldTarget[] targets,string map,float[] position,GuideAccessStage[] stages){
  if(targets.Length==0||!Vec(position))return targets;
  var stage=stages.FirstOrDefault(s=>s.stepIds.Contains(targets[0].id)&&(s.allowedMaps.Contains(map)||(s.allowedMapPrefixes??Array.Empty<string>()).Any(p=>(p is "m60_" or "m61_")&&map.StartsWith(p,StringComparison.Ordinal))));if(stage==null)return targets;
  var region=stage.completeRegion;bool inside=region.map==map&&Enumerable.Range(0,3).All(i=>position[i]>=region.min[i]&&position[i]<=region.max[i]);
  var point=inside?stage.completeTarget:stage.entry;if(point==null)return targets;
  return new[]{targets[0] with{map=point.map,position=point.position,kind=inside?"access_destination":stage.entryKind,continuation=!inside&&stage.entryKind=="wooden_descent"?new AccessPoint(targets[0].map,targets[0].position):null}};
 }
 public static string? ApproachHint(string kind)=>kind=="upper_wall_approach"?"当前箭头终点是上层残墙入口检查点，不是锻造石拾取点。后续上墙路线尚在核对；抵达这里不会完成物品目标。":null;
 public static void Tests(){
  if(ApproachHint("upper_wall_approach")==null||ApproachHint("item")!=null||ApproachHint("wooden_descent")!=null)throw new Exception("Approach-only marker lost its distinct instruction");
  var stages=Load();
  var stone=new[]{new WorldTarget("native.pickup.10007150","m10_00_00_00",new float[]{-176.714f,41.144f,-13.641f},"item")};
  var entry=Resolve(stone,"m10_00_00_00",new float[]{-130.82944f,22.431011f,.09057649f},stages);
  if(entry!=stone||entry[0].kind!="item"||!entry[0].position.SequenceEqual(stone[0].position))throw new Exception("Next pickup redirected to completed fragment position");
  if(Resolve(stone,"m10_00_00_00",stone[0].position,stages)!=stone)throw new Exception("Upper pickup kept checkpoint after reaching its floor");if(stages.Length<3)throw new Exception("Siofra access stages missing");
  var roof=new[]{new WorldTarget("native.pickup.10007260","m10_00_00_00",new float[]{-262,106.7f,94},"item")};
  if(Resolve(roof,"m10_00_00_00",new float[]{-240,67,170},stages)[0].kind!="visit_entry")throw new Exception("Roof visit entered from lower courtyard");
  if(Resolve(roof,"m10_00_00_00",new float[]{-262,106,94},stages)!=roof)throw new Exception("Roof entry did not release upper-floor route");
  var grease=new[]{new WorldTarget("native.pickup.10007040","m10_00_00_00",new float[]{-91.922f,11.824f,-2.485f},"item")};
  if(Resolve(grease,"m10_00_00_00",new float[]{-89.975f,19.362f,29.044f},stages)[0].kind!="wooden_descent")throw new Exception("Fire grease skipped wooden approach");
  if(Resolve(grease,"m10_00_00_00",new float[]{-90.16f,21,24.9f},stages)[0].kind!="wooden_descent")throw new Exception("Upper floor incorrectly completed wooden access");
  if(Resolve(grease,"m10_00_00_00",new float[]{-90.16f,15.66f,24.9f},stages)!=grease)throw new Exception("Wooden approach did not release real pickup");
  var goal=new[]{new WorldTarget("source.w18-43.1","m12_02_00_00",new float[]{1273,-747,1513},"item")};
  var ground=Resolve(goal,"m12_02_00_00",new float[]{1273,-820,1513},stages);if(ground[0].kind!="access_entrance")throw new Exception("Highland goal sent through cliff");
  if(Resolve(goal,"m12_02_00_00",new float[]{1273,-747,1513},stages)[0].kind!="item")throw new Exception("Highland entry did not release goal");
  var boss=new[]{new WorldTarget("source.w18-76.1","m12_02_00_00",new float[]{1265,-809,1143},"boss")};
  if(Resolve(boss,"m12_08_00_00",new float[]{1546,-1736,1053},stages)[0].map!="m12_08_00_00")throw new Exception("Ancestor arena destination missing");
  if(Resolve(goal,"m12_07_00_00",new float[]{1273,-820,1513},stages)!=goal)throw new Exception("Access stage crossed coordinate worlds");
 }
}
