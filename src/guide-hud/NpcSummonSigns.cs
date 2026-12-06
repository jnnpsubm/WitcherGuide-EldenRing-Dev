using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace GuideTestHud;

sealed record NpcSummonSign(
 string id,
 string[] stepIds,
 string npc,
 string note,
 string map,
 float[] position,
 double u,
 double v,
 int page,
 string? whenFlag=null,
 string? unlessFlag=null,
 string? summonedFlag=null
);
sealed record NpcSummonLibrary(int schemaVersion,NpcSummonSign[] signs);

static class NpcSummonSigns {
 internal const int PillarCount=1;
 internal const float PillarStepMeters=0.55f;

 public static NpcSummonSign[] Load(){
  try{
   var path=Path.Combine(Hud.Root,"data/guides/npc-summon-signs.json");
   if(!File.Exists(path))return Array.Empty<NpcSummonSign>();
   var doc=JsonSerializer.Deserialize<NpcSummonLibrary>(File.ReadAllText(path));
   return doc?.schemaVersion==1&&doc.signs!=null?doc.signs:Array.Empty<NpcSummonSign>();
  }catch{return Array.Empty<NpcSummonSign>();}
 }

 public static string[] WatchIds(NpcSummonSign[] signs)=>
  signs.SelectMany(s=>new[]{s.whenFlag,s.unlessFlag,s.summonedFlag})
   .Where(f=>!string.IsNullOrWhiteSpace(f)&&f!="0")
   .Select(f=>f!)
   .Distinct()
   .ToArray();

 static bool? FlagFromSample(JsonElement sample,string? flag){
  if(string.IsNullOrWhiteSpace(flag))return null;
  if(sample.ValueKind!=JsonValueKind.Object||!sample.TryGetProperty("flags",out var flags)||flags.ValueKind!=JsonValueKind.Object)return null;
  if(!flags.TryGetProperty(flag,out var v))return null;
  return v.ValueKind==JsonValueKind.True?true:v.ValueKind==JsonValueKind.False?false:null;
 }

 static bool? FlagFromDict(IReadOnlyDictionary<string,bool?>? flags,string? flag){
  if(string.IsNullOrWhiteSpace(flag)||flags==null)return null;
  return flags.TryGetValue(flag,out var v)?v:null;
 }

 internal static bool Eligible(NpcSummonSign s,Func<string?,bool?> flagState){
  if(!string.IsNullOrWhiteSpace(s.whenFlag)&&flagState(s.whenFlag)!=true)return false;
  if(!string.IsNullOrWhiteSpace(s.unlessFlag)&&flagState(s.unlessFlag)==true)return false;
  return true;
 }

 public static NpcSummonSign[] ActiveForStep(string? stepId,NpcSummonSign[] signs,JsonElement sample){
  if(string.IsNullOrWhiteSpace(stepId)||signs.Length==0)return Array.Empty<NpcSummonSign>();
  return signs.Where(s=>s.stepIds.Contains(stepId)&&Eligible(s,f=>FlagFromSample(sample,f))).ToArray();
 }

 // 3D high-visibility vertical beacon column (7 stacked DepthFunc=ALWAYS crimson-framed diamonds spanning ~4.8m above the sign)
 public static WorldAnnotation[] Indicators(WorldTarget[] selected,NpcSummonSign[] signs,IReadOnlyDictionary<string,bool?>? flags){
  if(selected.Length==0||signs.Length==0)return Array.Empty<WorldAnnotation>();
  var goalId=selected[0].id;
  var matched=signs.Where(s=>s.stepIds.Contains(goalId)&&s.position.Length==3&&Eligible(s,f=>FlagFromDict(flags,f))&&FlagFromDict(flags,s.summonedFlag)!=true).ToArray();
  if(matched.Length==0)return Array.Empty<WorldAnnotation>();
  var list=new List<WorldAnnotation>(matched.Length*PillarCount);
  foreach(var s in matched){
   for(int i=0;i<PillarCount;i++){
    list.Add(new WorldAnnotation(
     "approach-target:summon:"+s.id+":"+i,
     s.map,
     new[]{s.position[0],s.position[1]+i*PillarStepMeters,s.position[2]},
     "fixed",
     "current",
     true,
     "★可召唤NPC："+s.npc,
     goalId
    ));
   }
  }
  return list.ToArray();
 }

 // Gold map overlay markers for active boss step
 public static GuideMapPoint[] MapPoints(string? primaryStepId,NpcSummonSign[] signs,JsonElement sample){
  var active=ActiveForStep(primaryStepId,signs,sample);
  if(active.Length==0)return Array.Empty<GuideMapPoint>();
  return active.Where(s=>FlagFromSample(sample,s.summonedFlag)!=true).Select(s=>new GuideMapPoint(
   primaryStepId!,
   s.summonedFlag??"0",
   $"★ 可召唤协战：{s.npc}（{s.note}）",
   s.u,
   s.v,
   s.page,
   s.position[1],
   s.map,
   "npc_summon",
   "summon:"+s.id,
   "msb-summon-region"
  )).ToArray();
 }

 static float? DistanceMeters(NpcSummonSign s,JsonElement sample){
  if(sample.ValueKind!=JsonValueKind.Object||!sample.TryGetProperty("map",out var mpEl)||!sample.TryGetProperty("position",out var posEl))return null;
  var curMap=mpEl.GetString()??"";
  var local=NearbyCollectibles.Local(s.map,s.position,curMap);
  if(local==null)return null;
  var dx=local[0]-posEl.GetProperty("x").GetSingle();
  var dy=local[1]-posEl.GetProperty("y").GetSingle();
  var dz=local[2]-posEl.GetProperty("z").GetSingle();
  return MathF.Sqrt(dx*dx+dy*dy+dz*dz);
 }

 public static (string text,bool allSummoned) Banner(string? stepId,NpcSummonSign[] signs,JsonElement sample){
  var active=ActiveForStep(stepId,signs,sample);
  if(active.Length==0)return ("",false);
  var pending=new List<string>();
  var summoned=new List<string>();
  foreach(var s in active){
   if(FlagFromSample(sample,s.summonedFlag)==true){
    if(!summoned.Contains(s.npc))summoned.Add(s.npc);
   }else{
    var d=DistanceMeters(s,sample);
    var distTag=d is float meters&&meters<600f?$" · 距金符 {meters:0}m":"";
    pending.Add($"{s.npc}（{s.note}{distTag}）");
   }
  }
  if(pending.Count==0&&summoned.Count>0)
   return ("✓ 已召唤协战NPC："+string.Join("、",summoned),true);
  var prefix="★ 战前可召唤NPC："+string.Join("；",pending)+" —— 金符处已标变色赐福光效 · 地图已标金星";
  if(summoned.Count>0)prefix+="（已召唤："+string.Join("、",summoned)+"）";
  return (prefix,false);
 }

 public static void Tests(){
  var sign=new NpcSummonSign("millicent-windmill",new[]{"altus.windmill.530325","boss.1042550800"},"米莉森","山坡石阶中段金符","m60_42_55_00",new[]{-55.932f,954.206f,-86.964f},3656.068,2518.964,0,"1038519257","4181","1042552160");
  var target=new WorldTarget("altus.windmill.530325","m60_42_55_00",new[]{-35.54f,968.16f,-38.94f},"boss");
  var readyFlags=new Dictionary<string,bool?>{{"1038519257",true},{"4181",false},{"1042552160",false}};
  var cols=Indicators(new[]{target},new[]{sign},readyFlags);
  if(cols.Length!=PillarCount||cols.Any(c=>!c.id.StartsWith("approach-target:summon:",StringComparison.Ordinal)||c.goalId!=target.id||!c.stateKnown||c.source!="fixed"||c.schedule!="current"))
   throw new Exception("Summon sign 3D vertical beacon contract mismatch");
  if(Indicators(new[]{target},new[]{sign},new Dictionary<string,bool?>{{"1038519257",false}}).Length!=0)
   throw new Exception("Locked summon sign rendered before prerequisite flag");
  if(Indicators(new[]{target},new[]{sign},new Dictionary<string,bool?>{{"1038519257",true},{"1042552160",true}}).Length!=0)
   throw new Exception("Already-summoned NPC kept ground beacon active");
  using var shot=JsonDocument.Parse("{\"map\":\"m60_41_54_00\",\"position\":{\"x\":80.39,\"y\":887.92,\"z\":72.65},\"flags\":{\"1038519257\":true,\"4181\":false,\"1042552160\":false}}");
  var mp=MapPoints("altus.windmill.530325",new[]{sign},shot.RootElement);
  if(mp.Length!=1||mp[0].kind!="npc_summon"||!mp[0].title.Contains("米莉森"))
   throw new Exception("Summon sign map marker projection failed");
  var (banner,allDone)=Banner("altus.windmill.530325",new[]{sign},shot.RootElement);
  if(allDone||!banner.Contains("米莉森")||!banner.Contains("距金符"))
   throw new Exception("Summon sign HUD banner missing distance or NPC name: "+banner);
  using var doneShot=JsonDocument.Parse("{\"map\":\"m60_42_55_00\",\"position\":{\"x\":-55.0,\"y\":954.2,\"z\":-86.0},\"flags\":{\"1038519257\":true,\"1042552160\":true}}");
  var (doneBanner,isDone)=Banner("altus.windmill.530325",new[]{sign},doneShot.RootElement);
  if(!isDone||!doneBanner.StartsWith("✓ 已召唤协战NPC",StringComparison.Ordinal))
   throw new Exception("Summoned state banner mismatch: "+doneBanner);
  // R213 Ticket 20261206-145609-076e436d: sellen-redwolf requires flag 1034509259 (EMEVD 90005780) and must never appear when unset/false
  var sellen=new NpcSummonSign("sellen-redwolf",new[]{"liurnia.academy.14000850"},"魔法老师瑟濂","雾门外","m14_00_00_00",new[]{-104.5f,-62.7f,-97.2f},0,0,0,"1034509259","14000850","14002160");
  var rwTarget=new WorldTarget("liurnia.academy.14000850","m14_00_00_00",new[]{-104.5f,-62.7f,-97.2f},"boss");
  if(Indicators(new[]{rwTarget},new[]{sellen},new Dictionary<string,bool?>{{"1034509259",false},{"14000850",false},{"14002160",false}}).Length!=0)
   throw new Exception("Sellen Red Wolf summon sign rendered while 1034509259 is false");
  if(Indicators(new[]{rwTarget},new[]{sellen},new Dictionary<string,bool?>{{"14000850",false}}).Length!=0)
   throw new Exception("Sellen Red Wolf summon sign rendered while 1034509259 is unknown");
  if(Indicators(new[]{rwTarget},new[]{sellen},new Dictionary<string,bool?>{{"1034509259",true},{"14000850",false},{"14002160",false}}).Length!=PillarCount)
   throw new Exception("Sellen Red Wolf summon sign missing when 1034509259 is true");
 }
}
