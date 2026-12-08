using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
namespace GuideTestHud;
sealed record NearestGraceChoice(string flag,string name,bool? state,string? skippedInactiveName);
static class NearestGraceAdvice {
 static readonly Dictionary<string,(string flag,string name)> AshenGraceMap=new(StringComparer.Ordinal){
  ["71100"]=("71120","艾尔登宝座（灰烬王城）"),
  ["71101"]=("71121","黄金树大教堂（灰烬王城）"),
  ["71102"]=("71122","王城东边城墙（灰烬王城）"),
  ["71103"]=("71123","灰烬王城罗德尔"),
  ["71107"]=("71124","女王闺阁（灰烬王城）"),
  ["71109"]=("71125","神授桥（灰烬王城）")
 };
 // A later-profile grace cannot become the default. It can be nearer for one
 // observed character only after its own activation and all measured route gates.
 static IEnumerable<JsonElement> ActivatedMeasurements(JsonElement? backfill){
  if(backfill is not JsonElement b||b.ValueKind!=JsonValueKind.Object||!b.TryGetProperty("nearestGrace",out var g)||g.ValueKind!=JsonValueKind.Object||
     !g.TryGetProperty("activatedAlternatives",out var alts)||alts.ValueKind!=JsonValueKind.Array)yield break;
  foreach(var r in alts.EnumerateArray()){
   if(r.ValueKind==JsonValueKind.Object&&r.TryGetProperty("flag",out var f)&&f.ValueKind==JsonValueKind.String&&f.GetString() is {Length:>0}&&
      r.TryGetProperty("name",out var n)&&n.ValueKind==JsonValueKind.String&&n.GetString() is {Length:>0}&&
      r.TryGetProperty("routeMeters",out var m)&&m.ValueKind==JsonValueKind.Number&&m.TryGetDouble(out var meters)&&double.IsFinite(meters)&&meters>=0&&
      r.TryGetProperty("status",out var st)&&st.ValueKind==JsonValueKind.String&&st.GetString()=="verified"&&
      r.TryGetProperty("method",out var method)&&method.ValueKind==JsonValueKind.String&&method.GetString()=="verified_complete_route"&&
      r.TryGetProperty("requiredOpenFlags",out var fs)&&fs.ValueKind==JsonValueKind.Array&&
      fs.EnumerateArray().All(x=>x.ValueKind==JsonValueKind.String&&!string.IsNullOrWhiteSpace(x.GetString())))yield return r;
  }
 }
 internal static string[] Flags(GuideStep step){
  if(step.backfill is JsonElement b&&b.ValueKind==JsonValueKind.Object&&b.TryGetProperty("nearestGrace",out var g)&&g.ValueKind==JsonValueKind.Object&&g.TryGetProperty("status",out var status)&&status.GetString()=="verified"&&g.TryGetProperty("method",out var method)&&method.GetString()=="verified_complete_route"&&g.TryGetProperty("flag",out var flag)&&flag.ValueKind==JsonValueKind.String&&flag.GetString() is {Length:>0} id){
   var watch=new List<string>{id};
   if(AshenGraceMap.TryGetValue(id,out var ashen))watch.AddRange(new[]{"300",ashen.flag});
   foreach(var r in ActivatedMeasurements(b)){
    watch.Add(r.GetProperty("flag").GetString()!);
    watch.AddRange(r.GetProperty("requiredOpenFlags").EnumerateArray().Select(x=>x.GetString()!));
   }
   return watch.Distinct().ToArray();
  }
  return Array.Empty<string>();
 }
 internal static bool? FlagState(JsonElement sample,string flag){
  if(string.IsNullOrWhiteSpace(flag)||sample.ValueKind!=JsonValueKind.Object||!sample.TryGetProperty("flags",out var fs)||!fs.TryGetProperty(flag,out var v))return null;
  return v.ValueKind==JsonValueKind.True?true:v.ValueKind==JsonValueKind.False?false:null;
 }
 internal static NearestGraceChoice? Pick(GuideStep? step,JsonElement sample,IReadOnlyList<RecoveryGrace>? candidates=null,RecoveryGrace? activeTravelGrace=null){
  if(step==null||step.instructionOnly)return null;
  var exclude=step.plan?.mode=="flag_true"?step.plan.target:null;
  var nav=(step.navigation??Array.Empty<GuideNavigationGrace>()).Where(n=>!string.IsNullOrWhiteSpace(n.flag)&&!string.IsNullOrWhiteSpace(n.title)).Select(n=>(n.flag,n.title));
  var extra=(candidates??Array.Empty<RecoveryGrace>()).Where(c=>!string.IsNullOrWhiteSpace(c.flag)&&!string.IsNullOrWhiteSpace(c.title)).Select(c=>(c.flag,c.title));
  (string flag,string name)? travel=activeTravelGrace!=null&&!string.IsNullOrWhiteSpace(activeTravelGrace.flag)&&!string.IsNullOrWhiteSpace(activeTravelGrace.title)?(activeTravelGrace.flag,activeTravelGrace.title):null;
  return PickFromCandidates(step.backfill,nav.Concat(extra),sample,exclude,travel,RyaManorApproach.NearestGrace(step.id,sample));
 }
 internal static NearestGraceChoice? PickFromCandidates(JsonElement? backfill,IEnumerable<(string flag,string name)> candidates,JsonElement sample,string? excludeFlag,(string flag,string name)? activeTravelGrace=null,(string flag,string name)? priorityGrace=null){
  var ashenActive=FlagState(sample,"300")==true;
  var list=new List<(string flag,string name)>();
  var seen=new HashSet<string>(StringComparer.Ordinal);
  var alternativeRows=ActivatedMeasurements(backfill).OrderBy(r=>r.GetProperty("routeMeters").GetDouble()).ToArray();
  bool MayUse(string flag){
   var matching=alternativeRows.Where(r=>r.GetProperty("flag").GetString()==flag);
   return matching.All(r=>FlagState(sample,flag)==true&&r.GetProperty("requiredOpenFlags").EnumerateArray().All(x=>FlagState(sample,x.GetString()!)==true));
  }

  void Add(string flag,string name){
   if(string.IsNullOrWhiteSpace(flag)||string.IsNullOrWhiteSpace(name))return;
   if(ashenActive&&AshenGraceMap.TryGetValue(flag,out var mapped)){flag=mapped.flag;name=mapped.name;}
   if(flag==excludeFlag||!MayUse(flag)||!seen.Add(flag))return;
   list.Add((flag,name));
  }
  if(priorityGrace is {flag:var pf,name:var pn})Add(pf,pn);
  if(backfill is JsonElement b&&b.ValueKind==JsonValueKind.Object&&b.TryGetProperty("nearestGrace",out var g)&&g.ValueKind==JsonValueKind.Object){
   string Str(string name)=>g.TryGetProperty(name,out var v)&&v.ValueKind==JsonValueKind.String?v.GetString()??"":"";
   if(Str("status")=="verified"&&Str("method")=="verified_complete_route"){
    if(g.TryGetProperty("routeMeters",out var distance)&&distance.ValueKind==JsonValueKind.Number&&distance.TryGetDouble(out var primaryMeters)){
     foreach(var r in alternativeRows){
      if(r.GetProperty("routeMeters").GetDouble()>=primaryMeters)break;
      Add(r.GetProperty("flag").GetString()!,r.GetProperty("name").GetString()!);
     }
    }
    Add(Str("flag"),Str("name"));
   }
  }
  foreach(var c in candidates)Add(c.flag,c.name);
  // Ticket 20261123-195025-0e392863: when OfflineNavigator is actively recommending a verified travel_handoff grace,
  // align HUD nearest-grace advice and Map Overlay to that exact grace so HUD and map never disagree.
  if(activeTravelGrace is {flag:var tf,name:var tn}&&tf!=excludeFlag&&MayUse(tf)&&FlagState(sample,tf)==true){
   string? skipped=list.Count>0&&list[0].flag!=tf&&FlagState(sample,list[0].flag)==false?list[0].name:null;
   return new(tf,tn,true,skipped);
  }
  if(list.Count==0)return null;
  var first=list[0];
  var firstState=FlagState(sample,first.flag);
  if(firstState==true)return new(first.flag,first.name,true,null);
  for(var i=1;i<list.Count;i++){
   if(FlagState(sample,list[i].flag)==true)return new(list[i].flag,list[i].name,true,firstState==false?first.name:null);
  }
  return new(first.flag,first.name,firstState,null);
 }
 internal static string Text(GuideStep? step,JsonElement sample,IReadOnlyList<RecoveryGrace>? candidates=null,RecoveryGrace? activeTravelGrace=null){
  if(step==null||step.instructionOnly)return "";
  return FormatChoice(Pick(step,sample,candidates,activeTravelGrace));
 }
 internal static string Format(JsonElement? backfill,JsonElement sample)=>FormatWithCandidates(backfill,Array.Empty<(string flag,string name)>(),sample,null);
 internal static string FormatWithCandidates(JsonElement? backfill,IEnumerable<(string flag,string name)> candidates,JsonElement sample,string? excludeFlag)=>FormatChoice(PickFromCandidates(backfill,candidates,sample,excludeFlag));
 static string FormatChoice(NearestGraceChoice? choice){
  if(choice==null)return UiI18n.T("最近可达赐福：待核实","Nearest Grace: Pending");
  var gName=UiI18n.GraceName(choice.flag,choice.name);
  if(choice.state==true)return choice.skippedInactiveName!=null?UiI18n.T("最近已激活赐福："+choice.name+"（最近「"+choice.skippedInactiveName+"」未激活，已切换）",$"Nearest Lit Grace: {gName} (nearest unlit skipped)"):UiI18n.T("最近已激活赐福："+choice.name+"（已激活）",$"Nearest Lit Grace: {gName} (Lit)");
  return choice.state==false?UiI18n.T("最近可达赐福："+choice.name+"（尚未激活，附近暂无已激活赐福）",$"Nearest Grace: {gName} (Unlit)"):UiI18n.T("最近可达赐福："+choice.name+"（激活状态未知，仅供参考）",$"Nearest Grace: {gName} (State unknown)");
 }
 internal static void Tests(){
  using var b=JsonDocument.Parse("{\"nearestGrace\":{\"status\":\"verified\",\"method\":\"verified_complete_route\",\"flag\":\"76119\",\"name\":\"水唤村外\"}}");
  using var yes=JsonDocument.Parse("{\"flags\":{\"76119\":true}}");using var no=JsonDocument.Parse("{\"flags\":{\"76119\":false}}");
  if(!Format(b.RootElement,yes.RootElement).Contains("已激活")||!Format(b.RootElement,no.RootElement).Contains("尚未激活")||!Format(b.RootElement,default).Contains("状态未知"))throw new Exception("Nearest grace advice confused known and unknown activation");
  using var legacy=JsonDocument.Parse("{\"nearestGrace\":{\"status\":\"verified\",\"flag\":\"76501\",\"name\":\"萨米尔废墟\"}}");
  if(Format(legacy.RootElement,yes.RootElement).Contains("萨米尔")||!Format(null,default).Contains("待核实"))throw new Exception("Unverified legacy grace became an instruction");
  using var fallbackSample=JsonDocument.Parse("{\"flags\":{\"76900\":false,\"76901\":false,\"76902\":true}}");
  var switched=FormatWithCandidates(null,new[]{("76900","大道旁的十字记号"),("76901","城门前方"),("76902","墓地平原")},fallbackSample.RootElement,null);
  if(!switched.Contains("墓地平原")||!switched.Contains("未激活，已切换"))throw new Exception("Inactive nearest grace did not switch to next activated grace: "+switched);
  var skippedSelf=FormatWithCandidates(null,new[]{("76900","大道旁的十字记号"),("76902","墓地平原")},fallbackSample.RootElement,"76900");
  if(!skippedSelf.Contains("墓地平原")||skippedSelf.Contains("大道旁的十字记号"))throw new Exception("Grace goal suggested itself instead of nearest other grace: "+skippedSelf);
  // Ticket 20261123-195025-0e392863: active travel_handoff grace overrides Euclidean cliff fallback (76245 壶村 -> 76222 门前镇大桥)
  using var liurniaSample=JsonDocument.Parse("{\"flags\":{\"76214\":false,\"76245\":true,\"76222\":true}}");
  var handoffAligned=PickFromCandidates(null,new[]{("76214","学院门前镇"),("76245","壶村"),("76222","门前镇大桥")},liurniaSample.RootElement,"76223",("76222","门前镇大桥"));
  if(handoffAligned==null||handoffAligned.flag!="76222"||handoffAligned.name!="门前镇大桥"||handoffAligned.skippedInactiveName!="学院门前镇")throw new Exception("Active travel handoff grace did not override Euclidean cliff fallback");
  // Round 174: post-Ashen (flag 300 == true) maps disappeared 7110x Leyndell graces to surviving 7112x graces
  using var preAshenB=JsonDocument.Parse("{\"nearestGrace\":{\"status\":\"verified\",\"method\":\"verified_complete_route\",\"flag\":\"71109\",\"name\":\"神授桥\"}}");
  using var preAshenS=JsonDocument.Parse("{\"flags\":{\"300\":false,\"71109\":true,\"71125\":false}}");
  using var postAshenS=JsonDocument.Parse("{\"flags\":{\"300\":true,\"71109\":false,\"71125\":true}}");
  var prePick=PickFromCandidates(preAshenB.RootElement,Array.Empty<(string,string)>(),preAshenS.RootElement,null);
  var postPick=PickFromCandidates(preAshenB.RootElement,Array.Empty<(string,string)>(),postAshenS.RootElement,null);
  if(prePick?.flag!="71109"||postPick?.flag!="71125"||postPick.state!=true)throw new Exception("Post-Ashen 71109 -> 71125 dynamic grace mapping failed");
 }
}
