using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace GuideTestHud;
sealed record WorldMovingPassage(string id,string map,string state);
sealed record MovingPassageSource(string id,string map,float minimumClearRise,float maximumRise,float restTolerance,string[] goalIds,string[] linkIds,string status,string? activationFlag=null,bool barrierPose=false,string[]? watchFlags=null);
static class MovingPassageState {
 // Ticket 20261203-135056-6f784e1a:
 // Stormveil main gate portcullis (AEG219_050_0500, EMEVD 10002500/10002501) animates FLVER bone 1 in skeletal pose,
 // so CSFD4LocationMtx43ArrayEntity node 1 stays at rise=0 even after the portcullis is permanently raised.
 // Once a permanent one-way barrierPose watchFlag (10000500 or 10000501) is true, wait 14s on a live false->true
 // transition (worst-case 6s EMEVD delay + 7.5s a000_000001.hkx raise animation) before reporting "clear"; if the
 // flag was already true on first observation (map reload runs EndOfAnimation immediately), report "clear" right away.
 const double BarrierAnimationClearSeconds=14.0;
 static readonly object barrierGate=new();
 static readonly HashSet<string> barrierSeenClosed=new();
 static readonly Dictionary<string,DateTimeOffset> barrierOpenedAt=new();
 internal static void ResetBarrierTrackers(){lock(barrierGate){barrierSeenClosed.Clear();barrierOpenedAt.Clear();}}

 static DateTimeOffset SampleTime(JsonElement sample)=>sample.TryGetProperty("at",out var atEl)&&atEl.ValueKind==JsonValueKind.String&&DateTimeOffset.TryParse(atEl.GetString(),out var parsed)?parsed:DateTimeOffset.UtcNow;
 static int SampleSlot(JsonElement sample)=>sample.TryGetProperty("saveSlot",out var slotEl)&&slotEl.ValueKind==JsonValueKind.Number&&slotEl.TryGetInt32(out var slot)?slot:-1;

 public static MovingPassageSource[] Load(){
  var path=Path.Combine(Hud.Root,"data/guides/moving-passages.json");if(!File.Exists(path))return Array.Empty<MovingPassageSource>();
  using var d=JsonDocument.Parse(File.ReadAllText(path));return d.RootElement.GetProperty("passages").Deserialize<MovingPassageSource[]>()??Array.Empty<MovingPassageSource>();
 }
 public static WorldMovingPassage[] Select(MovingPassageSource[] rows,JsonElement sample){
  var now=SampleTime(sample);var slot=SampleSlot(sample);
  return rows.Where(r=>r.status=="released").Select(row=>{
   var state="unknown";
   var onMap=sample.TryGetProperty("map",out var map)&&map.GetString()==row.map;
   if(onMap&&sample.TryGetProperty("movingPassages",out var poses)&&poses.ValueKind==JsonValueKind.Array){
    var matches=poses.EnumerateArray().Where(p=>p.TryGetProperty("id",out var id)&&id.GetString()==row.id).ToArray();
    if(matches.Length==1){var pose=matches[0];if(pose.TryGetProperty("map",out var pm)&&pm.GetString()==row.map&&pose.TryGetProperty("state",out var ps)&&pose.TryGetProperty("rise",out var pr)&&pr.ValueKind==JsonValueKind.Number&&pr.TryGetSingle(out var rise)&&float.IsFinite(rise)&&rise>=-.2f&&rise<=row.maximumRise){
     bool activated=row.barrierPose||row.activationFlag!=null&&sample.TryGetProperty("flags",out var flags)&&flags.TryGetProperty(row.activationFlag,out var flag)&&flag.ValueKind==JsonValueKind.True;
     if(ps.GetString()=="clear"&&rise>=row.minimumClearRise&&activated)state="clear";
     else if(ps.GetString()=="blocked"&&Math.Abs(rise)<=row.restTolerance)state="blocked";
     else if(ps.GetString()=="moving"&&Math.Abs(rise)>row.restTolerance&&rise<row.minimumClearRise&&activated)state="moving";
    }}
   }
   if(row.barrierPose&&onMap&&state!="clear"&&row.watchFlags is {Length:>0}&&sample.TryGetProperty("flags",out var bFlags)&&bFlags.ValueKind==JsonValueKind.Object){
    bool anyTrue=false,allKnownFalse=true;
    foreach(var wf in row.watchFlags){
     if(bFlags.TryGetProperty(wf,out var fv)&&fv.ValueKind is JsonValueKind.True or JsonValueKind.False){
      if(fv.GetBoolean()){anyTrue=true;allKnownFalse=false;}
     }else{allKnownFalse=false;}
    }
    var key=slot+":"+row.id;
    lock(barrierGate){
     if(allKnownFalse){
      barrierSeenClosed.Add(key);
      barrierOpenedAt.Remove(key);
     }else if(anyTrue){
      if(barrierSeenClosed.Contains(key)){
       if(!barrierOpenedAt.TryGetValue(key,out var openedAt)){openedAt=now;barrierOpenedAt[key]=openedAt;}
       state=(now-openedAt).TotalSeconds>=BarrierAnimationClearSeconds?"clear":"moving";
      }else{
       // Already open before first observation (e.g. map reload runs EndOfAnimation immediately).
       state="clear";
      }
     }
    }
   }
   return new WorldMovingPassage(row.id,row.map,state);
  }).ToArray();
 }
 public static void Validate(GuideLibrary library,string root){
  var path=Path.Combine(root,"data/guides/moving-passages.json");if(!File.Exists(path))return;
  using var d=JsonDocument.Parse(File.ReadAllText(path));var rows=d.RootElement.GetProperty("passages").EnumerateArray().ToArray();
  if(d.RootElement.GetProperty("schemaVersion").GetInt32()!=1||rows.Length>64)throw new Exception("活动机关目录版本或容量无效");
  using var manifest=JsonDocument.Parse(File.ReadAllText(Path.Combine(root,"data/navmesh/source-manifest.json")));if(!string.Equals(d.RootElement.GetProperty("exeHash").GetString(),manifest.RootElement.GetProperty("exeHash").GetString(),StringComparison.OrdinalIgnoreCase))throw new Exception("活动机关构建身份不匹配");
  using var traversal=JsonDocument.Parse(File.ReadAllText(Path.Combine(root,"data/guides/traversal-links.json")));var links=traversal.RootElement.GetProperty("links").EnumerateArray().ToDictionary(l=>l.GetProperty("id").GetString()!);
  var ids=rows.Select(r=>r.GetProperty("id").GetString()!).ToArray();if(ids.Distinct().Count()!=ids.Length)throw new Exception("活动机关身份重复");
  foreach(var row in rows){
   var id=row.GetProperty("id").GetString()!;var map=row.GetProperty("map").GetString()!;var source=row.Deserialize<MovingPassageSource>()!;
   if(source.barrierPose){
    if(source.status!="released"||!float.IsFinite(source.minimumClearRise)||source.minimumClearRise<=0||!float.IsFinite(source.maximumRise)||source.maximumRise<source.minimumClearRise||!float.IsFinite(source.restTolerance)||source.restTolerance<=0||source.restTolerance>=source.minimumClearRise||source.goalIds.Length!=0||source.linkIds.Length!=0||!row.TryGetProperty("source",out _))throw new Exception("无效的闸门姿态记录："+id);
    using var gates=JsonDocument.Parse(File.ReadAllText(Path.Combine(root,"data/guides/native-event-barriers.json")));
    var matches=gates.RootElement.GetProperty("barriers").EnumerateArray().Where(b=>b.TryGetProperty("poseId",out var p)&&p.GetString()==id).ToArray();
    if(matches.Length!=1||matches[0].GetProperty("kind").GetString()!="event_raised_portcullis"||matches[0].GetProperty("map").GetString()!=map||matches[0].GetProperty("assetEntity").GetInt32()!=row.GetProperty("assetEntity").GetInt32()||matches[0].GetProperty("assetPart").GetString()!=row.GetProperty("assetPart").GetString())throw new Exception("闸门姿态未绑定到原生实体："+id);
    continue;
   }
   if(source.status!="released"||!float.IsFinite(source.minimumClearRise)||source.minimumClearRise<=0||!float.IsFinite(source.maximumRise)||source.maximumRise<source.minimumClearRise||!float.IsFinite(source.restTolerance)||source.restTolerance<=0||source.restTolerance>=source.minimumClearRise||source.activationFlag==null||source.goalIds.Length==0||source.linkIds.Length==0||!row.TryGetProperty("source",out _))throw new Exception("活动机关缺少已验收通路或来源："+id);
   foreach(var goal in source.goalIds)if(!library.modules.SelectMany(m=>m.steps).Any(s=>s.id==goal&&s.status=="ready"))throw new Exception("活动机关引用未知目标："+goal);
   foreach(var linkId in source.linkIds){if(!links.TryGetValue(linkId,out var link)||link.GetProperty("status").GetString()!="released"||link.GetProperty("map").GetString()!=map||!link.TryGetProperty("requiredMovingPassage",out var req)||req.GetString()!=id)throw new Exception("活动机关与标准通路未同步："+id);}
  }
  foreach(var link in links.Values.Where(l=>l.GetProperty("status").GetString()=="released"&&l.TryGetProperty("requiredMovingPassage",out _)))if(!ids.Contains(link.GetProperty("requiredMovingPassage").GetString()))throw new Exception("标准通路缺少活动机关目录");
 }
 public static void Tests(){
  var row=new MovingPassageSource("floor","m30_01_00_00",3,12,.15f,new[]{"loot"},new[]{"drop"},"released","11");
  foreach(var c in new[]{("clear",(float?)4,"clear"),("blocked",(float?)0,"blocked"),("clear",(float?)1,"unknown"),("unknown",(float?)8,"unknown"),("clear",(float?)13,"unknown"),("clear",(float?)null,"unknown")}){
   var sample=JsonSerializer.SerializeToElement(new{map=row.map,flags=new System.Collections.Generic.Dictionary<string,bool>{{"11",true}},movingPassages=new[]{new{id=row.id,map=row.map,state=c.Item1,rise=c.Item2}}});
   if(Select(new[]{row},sample).Single().state!=c.Item3)throw new Exception("Moving passage pose-to-state validation failed");
  }
  var wrong=JsonSerializer.SerializeToElement(new{map="m30_02_00_00",movingPassages=new[]{new{id=row.id,map=row.map,state="clear",rise=4}}});if(Select(new[]{row},wrong).Single().state!="unknown")throw new Exception("Moving passage crossed map identity");
  var duplicate=JsonSerializer.SerializeToElement(new{map=row.map,movingPassages=new[]{new{id=row.id,map=row.map,state="clear",rise=4},new{id=row.id,map=row.map,state="clear",rise=4}}});if(Select(new[]{row},duplicate).Single().state!="unknown")throw new Exception("Duplicated moving asset identity accepted");
  var inactive=JsonSerializer.SerializeToElement(new{map=row.map,flags=new System.Collections.Generic.Dictionary<string,bool>{{"11",false}},movingPassages=new[]{new{id=row.id,map=row.map,state="clear",rise=5}}});if(Select(new[]{row},inactive).Single().state!="unknown")throw new Exception("Inactive native event accepted as raised-floor clearance");
  // Ticket 20261203-135056-6f784e1a: permanent barrierPose portcullis open-flag fallback tests
  ResetBarrierTrackers();
  var gate=new MovingPassageSource("stormveil.main-gate.portcullis","m10_00_00_00",5.95f,6.05f,.025f,Array.Empty<string>(),Array.Empty<string>(),"released",null,true,new[]{"10000500","10000501"});
  var t0=DateTimeOffset.Parse("2026-12-03T05:49:00Z");
  JsonElement GateSample(int slot,DateTimeOffset at,bool f0,bool f1,string pState="blocked",float rise=0)=>JsonSerializer.SerializeToElement(new{saveSlot=slot,at=at.ToString("O"),map=gate.map,flags=new Dictionary<string,bool>{{"10000500",f0},{"10000501",f1}},movingPassages=new[]{new{id=gate.id,map=gate.map,state=pState,rise}}});
  if(Select(new[]{gate},GateSample(1,t0,false,false)).Single().state!="blocked")throw new Exception("Closed portcullis must stay blocked");
  if(Select(new[]{gate},GateSample(1,t0.AddSeconds(2),false,true)).Single().state!="moving")throw new Exception("Just-opened portcullis must report moving while animation plays");
  if(Select(new[]{gate},GateSample(1,t0.AddSeconds(12),false,true)).Single().state!="moving")throw new Exception("Portcullis <14s after flag must still wait");
  if(Select(new[]{gate},GateSample(1,t0.AddSeconds(17),false,true)).Single().state!="clear")throw new Exception("Portcullis >=14s after open flag must clear even when matrix node stays rise=0");
  // Already open on first observation (e.g. map reload after EndOfAnimation) clears immediately for another slot
  if(Select(new[]{gate},GateSample(2,t0,false,true)).Single().state!="clear")throw new Exception("Already-open portcullis on first observation must clear immediately");
  ResetBarrierTrackers();
  Console.WriteLine("14 moving passage state checks passed");
 }
}
