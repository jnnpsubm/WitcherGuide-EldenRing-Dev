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

 static readonly Dictionary<string,string> NpcNamesEn=new(StringComparer.Ordinal){
  ["D 的孪生弟弟"]="D's Twin Brother",
  ["“叛律者”贝纳尔（下层门）"]="Recusant Bernahl (Lower Gate)",
  ["“叛律者”贝纳尔（中层门）"]="Recusant Bernahl (Mid Gate)",
  ["“红狮子”弗蕾亚"]="Redmane Freyja",
  ["“落叶”丹恩"]="Dryleaf Dane",
  ["“龙战士”埃贡"]="Igon",
  ["休里耶"]="Thiollier",
  ["城主艾德格"]="Castellan Edgar",
  ["夏玻利利"]="Shabriri",
  ["大角忒拉格斯"]="Great Horned Tragoth",
  ["战士壶亚历山大（北门）"]="Iron Fist Alexander (North Gate)",
  ["战士壶亚历山大（南门）"]="Iron Fist Alexander (South Gate)",
  ["战士涅斐丽·露"]="Nepheli Loux, Warrior",
  ["梅琳娜"]="Melina",
  ["波莉安娜"]="Polyanna",
  ["流氓"]="Blackguard",
  ["涅斐丽·露"]="Nepheli Loux",
  ["狩猎死诞者 D"]="D, Hunter of the Dead",
  ["米莉森"]="Millicent",
  ["老兵安帕赫"]="Pureblood Knight Ansbach",
  ["角人"]="Hornsent",
  ["金针骑士蕾妲"]="Needle Knight Leda",
  ["食粪者"]="Dung Eater",
  ["魔法师瑟濂"]="Sorceress Sellen",
  ["魔法师罗杰尔"]="Sorcerer Rogier",
 };

 static readonly Dictionary<string,string> NotesEn=new(StringComparer.Ordinal){
  ["上山坡道岩石旁金符"]="Gold sign by rocks on the uphill path",
  ["升降机前广场金符"]="Gold sign in plaza before the lift",
  ["召唤之池树根拱门旁金符"]="Gold sign by root arch near Summoning Pool",
  ["山坡石阶中段金符·不在神皮身边"]="Mid-hill stone steps (not next to Godskin)",
  ["幽影城正门雾门前金符"]="Gold sign outside Shadow Keep Main Gate fog",
  ["恩希斯赏月地雾门前金符"]="Gold sign outside Ensis Moongazing Grounds fog",
  ["楼梯中层雾门口金符"]="Gold sign at mid-stair fog gate",
  ["石棺大洞深处战前金符（推进支线后可见）"]="Gold sign deep in Stone Coffin Fissure (after quest)",
  ["神之门雾门前金符"]="Gold sign outside Gate of Divinity fog",
  ["穿过北侧铁链雾门后内侧金符"]="Gold sign inside north chain fog gate",
  ["穿过南侧铁链雾门后内侧金符"]="Gold sign inside south chain fog gate",
  ["红花平原入口左侧地面金符（拿过埃贡的勾指后可见）"]="Gold sign left of arena entrance (after Igon's Furled Finger)",
  ["舞台前方赐福旁雾门前金符"]="Gold sign by grace outside stage fog gate",
  ["花蕾教堂雾门旁金符"]="Gold sign beside Church of the Bud fog gate",
  ["隐藏雾门前金符"]="Gold sign outside hidden fog gate",
  ["雾门前平台金符（放他出牢后可见）"]="Gold sign on landing before fog (after freeing him)",
  ["雾门前走廊金符"]="Gold sign in corridor before fog gate",
  ["雾门前金符"]="Gold sign outside fog gate",
  ["雾门前金符（支线推进后可见）"]="Gold sign outside fog gate (after quest)",
  ["雾门右侧下坡处金符"]="Gold sign downslope right of fog gate",
  ["雾门右侧台阶金符"]="Gold sign on steps right of fog gate",
  ["雾门右侧金符"]="Gold sign right of fog gate",
  ["雾门右侧金符（完成风暴王支线后可见）"]="Gold sign right of fog gate (after Stormhawk quest)",
  ["雾门左侧金符（受癫火后可见）"]="Gold sign left of fog gate (after Frenzied Flame)",
  ["雾门旁金符"]="Gold sign beside fog gate",
  ["雾门阶梯下金符（交出铠甲后可见）"]="Gold sign below fog stairs (after giving armor)",
  ["龙教堂耳堂下层雾门口金符"]="Gold sign at lower Dragon Temple Transept fog",
 };

 static string LocNpc(string npc)=>UiI18n.IsEnglish&&NpcNamesEn.TryGetValue(npc,out var en)?en:npc;
 static string LocNote(string note)=>UiI18n.IsEnglish&&NotesEn.TryGetValue(note,out var en)?en:note;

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
   UiI18n.T($"★ 可召唤协战：{s.npc}（{s.note}）",$"★ Summon: {LocNpc(s.npc)} ({LocNote(s.note)})"),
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
   var npcName=LocNpc(s.npc);
   if(FlagFromSample(sample,s.summonedFlag)==true){
    if(!summoned.Contains(npcName))summoned.Add(npcName);
   }else{
    var d=DistanceMeters(s,sample);
    var distTag=d is float meters&&meters<600f?UiI18n.T($" · 距金符 {meters:0}m",$" · {meters:0}m away"):"";
    pending.Add(UiI18n.T($"{npcName}（{s.note}{distTag}）",$"{npcName} ({LocNote(s.note)}{distTag})"));
   }
  }
  if(pending.Count==0&&summoned.Count>0)
   return (UiI18n.T("✓ 已召唤协战NPC："+string.Join("、",summoned),"✓ Summoned NPC: "+string.Join(", ",summoned)),true);
  var prefix=UiI18n.T(
   "★ 战前可召唤NPC："+string.Join("；",pending)+" —— 金符处已标变色赐福光效 · 地图已标金星",
   "★ Summonable NPC: "+string.Join("; ",pending)+" — marked in 3D & gold star on map");
  if(summoned.Count>0)prefix+=UiI18n.T("（已召唤："+string.Join("、",summoned)+"）"," (Summoned: "+string.Join(", ",summoned)+")");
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
  // Ticket ext-20261213-214859-18229926: d-brother-gargoyles requires EMEVD 90005780 flag 12029019
  var dBro=new NpcSummonSign("d-brother-gargoyles",new[]{"nokron.next.12020800"},"D 的孪生弟弟","雾门阶梯下金符（交出铠甲后可见）","m12_02_00_00",new[]{1314.536f,-618.724f,1870.739f},5156.242,6324.349,1,"12029019","12020800","12022160");
  var gargTarget=new WorldTarget("nokron.next.12020800","m12_02_00_00",new[]{1314.536f,-618.724f,1870.739f},"boss");
  if(Indicators(new[]{gargTarget},new[]{dBro},new Dictionary<string,bool?>{{"12029019",false},{"12020800",false},{"12022160",false}}).Length!=0)
   throw new Exception("D's twin brother summon sign rendered while 12029019 is false");
  if(Indicators(new[]{gargTarget},new[]{dBro},new Dictionary<string,bool?>{{"12029019",true},{"12020800",false},{"12022160",false}}).Length!=PillarCount)
   throw new Exception("D's twin brother summon sign missing when 12029019 is true");
 }
}
