using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Text.Json;
namespace GuideTestHud;
static class DetectorIntegrity {
 public static void Validate(GuideLibrary library,string root){
  DoorInteractionContracts.Validate(root);
  var disabledPath=Path.Combine(root,"data/guides/disabled-map-operations.json");
  if(File.Exists(disabledPath))using(var disabled=JsonDocument.Parse(File.ReadAllText(disabledPath))){
   var entities=disabled.RootElement.GetProperty("records").EnumerateArray().Select(r=>r.GetProperty("entity").GetUInt32()).ToHashSet();
   foreach(var step in library.modules.SelectMany(m=>m.steps).Where(s=>s.status=="ready"&&s.actorEntity!=null))if(entities.Contains((uint)step.actorEntity!.Value))throw new Exception("目标指向原生事件永久禁用的机关："+step.id);
  }
  var missablePath=Path.Combine(root,"data/guides/missable-collections.json");
  if(File.Exists(missablePath))using(var missable=JsonDocument.Parse(File.ReadAllText(missablePath))){
   foreach(var trigger in missable.RootElement.GetProperty("triggers").EnumerateArray()){
    var flagsBefore=trigger.GetProperty("beforeGoalFlags").EnumerateArray().Select(x=>x.GetString()).ToHashSet();var affected=trigger.GetProperty("affectedSteps").EnumerateArray().Select(x=>x.GetString()!).ToArray();
    if(affected.Any(id=>!library.modules.SelectMany(m=>m.steps).Any(s=>s.id==id&&s.status=="ready")))throw new Exception("不可逆节点引用了未发布收集目标");
    foreach(var step in library.modules.SelectMany(m=>m.steps).Where(s=>s.status=="ready"&&s.plan?.mode=="flag_true"&&flagsBefore.Contains(s.plan.target)))
     if(step.irreversibleCheckpoint==null||affected.Any(id=>!step.irreversibleCheckpoint.affectedSteps.Contains(id)))throw new Exception("王城灰化前遗漏已确认的收集检查："+step.id);
   }
  }
  using(var doors=JsonDocument.Parse(File.ReadAllText(Path.Combine(root,"data/guides/door-links.json"))))
  using(var operations=JsonDocument.Parse(File.ReadAllText(Path.Combine(root,"data/guides/door-operations.json"))))
  using(var world=JsonDocument.Parse(File.ReadAllText(Path.Combine(root,"data/guides/world-marker-targets.json"))))
  using(var approaches=JsonDocument.Parse(File.ReadAllText(Path.Combine(root,"data/guides/pickup-approaches.json")))){
   PickupApproaches.Validate(world.RootElement.GetProperty("targets").EnumerateArray().Select(t=>new WorldTarget(t.GetProperty("stepId").GetString()!,t.GetProperty("map").GetString()!,t.GetProperty("position").EnumerateArray().Select(v=>v.GetSingle()).ToArray(),t.GetProperty("kind").GetString()!)).ToArray(),JsonSerializer.Deserialize<PickupApproachLibrary>(approaches.RootElement.GetRawText())!.records);
   var ops=operations.RootElement.GetProperty("operations").EnumerateArray().ToDictionary(o=>o.GetProperty("doorId").GetString()!);
   foreach(var door in doors.RootElement.GetProperty("links").EnumerateArray()){
    if(door.TryGetProperty("bossStepId",out var bossId)){
     var boss=library.modules.SelectMany(m=>m.steps).SingleOrDefault(s=>s.id==bossId.GetString());
     if(boss?.status!="ready"||boss.plan?.mode!="flag_true"||boss.plan.target!=door.GetProperty("openFlag").GetString()||!world.RootElement.GetProperty("targets").EnumerateArray().Any(t=>t.GetProperty("stepId").GetString()==boss.id&&t.GetProperty("kind").GetString()=="boss"&&t.GetProperty("map").GetString()==door.GetProperty("map").GetString()))throw new Exception("头目屏障缺少对应的真实击杀目标");
     continue;
    }
    if(door.TryGetProperty("staticBarrier",out var fixedPanel)&&fixedPanel.ValueKind==JsonValueKind.True)continue;
    var id=door.GetProperty("id").GetString()!;if(!ops.TryGetValue(id,out var op))throw new Exception("可操作门缺少开门／机关目标："+id);
    var step=library.modules.SelectMany(m=>m.steps).SingleOrDefault(s=>s.id==op.GetProperty("stepId").GetString());
    if(step?.status!="ready"||step.plan?.mode!="flag_true"||step.plan.target!=door.GetProperty("openFlag").GetString())throw new Exception("开门目标与开门旗标不匹配："+id);
    var native=world.RootElement.GetProperty("targets").EnumerateArray().Where(t=>t.GetProperty("stepId").GetString()==step.id&&t.GetProperty("map").GetString()==op.GetProperty("map").GetString()).ToArray();
    bool Same(JsonElement a,JsonElement b)=>a.EnumerateArray().Select(x=>x.GetDouble()).SequenceEqual(b.EnumerateArray().Select(x=>x.GetDouble()));
    var point=op.GetProperty("position");
    if(!native.Any(t=>Same(t.GetProperty("position"),point))&&!approaches.RootElement.GetProperty("records").EnumerateArray().Any(a=>a.GetProperty("stepId").GetString()==step.id&&a.GetProperty("map").GetString()==op.GetProperty("map").GetString()&&a.TryGetProperty("evidence",out var ev)&&!string.IsNullOrWhiteSpace(ev.GetString())&&Same(a.GetProperty("position"),point)&&native.Any(t=>Same(a.GetProperty("pickupPosition"),t.GetProperty("position")))))throw new Exception("开门交互点未同步导航："+id);
   }
  }
  using var c=JsonDocument.Parse(File.ReadAllText(Path.Combine(root,"data/detection-catalog.json")));
  using var n=JsonDocument.Parse(File.ReadAllText(Path.Combine(root,"data/guides/geometry-nodes.json")));
  ArrivalRegions.Validate(library,root,c.RootElement);
  ShopStock.Validate(library,root,c.RootElement);
  GoodsHeld.Validate(library);
  BellBearingsHeld.Validate(library);
  SpiritSprings.Validate(root,c.RootElement);
  MovingPassageState.Validate(library,root);
  LiveTrackedTargetTracker.Validate(library,root);
  var flags=c.RootElement.GetProperty("flags").EnumerateArray().Select(x=>x.GetProperty("id").GetString()!).ToHashSet();
  using(var atlas=JsonDocument.Parse(File.ReadAllText(Path.Combine(root,"data/guides/regional-atlas.json")))){
   var excluded=atlas.RootElement.GetProperty("excludedDummyTreasureFlags").EnumerateArray().Select(x=>x.GetString()!).ToHashSet();
   foreach(var s in library.modules.SelectMany(m=>m.steps).Where(s=>s.status=="ready"))if(FixedGuide.Flags(s.plan).Any(excluded.Contains))throw new Exception("目标引用了占位或被后续绑定覆盖的物品："+s.id);
  }
  var statePath=Path.Combine(root,"data/guides/state-navigation.json");
  if(File.Exists(statePath))using(var state=JsonDocument.Parse(File.ReadAllText(statePath))){foreach(var r in state.RootElement.GetProperty("rules").EnumerateArray()){
   var id=r.GetProperty("operationStepId").GetString();var operation=library.modules.SelectMany(m=>m.steps).Single(s=>s.id==id);
   if(operation.plan?.mode!=(r.GetProperty("value").GetBoolean()?"flag_true":"flag_false")||operation.plan.target!=r.GetProperty("flag").GetString())throw new Exception("可逆机关目标与状态条件不一致："+id);
   foreach(var goal in r.GetProperty("goalIds").EnumerateArray())if(!library.modules.SelectMany(m=>m.steps).Any(s=>s.id==goal.GetString()&&s.status=="ready"))throw new Exception("机关规则引用未发布目标");
  }}
  var geo=c.RootElement.GetProperty("geometry").EnumerateArray().ToDictionary(x=>x.GetProperty("id").GetString()!);
  var nodes=n.RootElement.EnumerateArray().ToDictionary(x=>x.GetProperty("id").GetString()!);
  foreach(var s in library.modules.SelectMany(m=>m.steps).Where(s=>s.plan!=null)){
   foreach(var id in FixedGuide.Flags(s.plan).Concat(FixedGuide.GuardFlags(s)).Concat((s.navigation??Array.Empty<GuideNavigationGrace>()).Select(x=>x.flag)).Concat(NearestGraceAdvice.Flags(s))){
    if(!id.StartsWith("geo|")){if(!flags.Contains(id))throw new Exception("检测引用未登记："+s.id+" / "+id);continue;}
    var key=id[4..];if(!geo.TryGetValue(key,out var g)||!nodes.TryGetValue(key,out var node))throw new Exception("实时采集表缺失："+s.id+" / "+key);
    if(g.GetProperty("map").GetString()!=node.GetProperty("map").GetString()||g.GetProperty("instance").GetInt32()!=node.GetProperty("instance").GetInt32()||g.GetProperty("model").GetString()+"_"+g.GetProperty("instance").GetInt32().ToString("D4")!=node.GetProperty("part").GetString())throw new Exception("实时采集身份不匹配："+key);
   }
  }
  ValidateSameModuleFlagOrderDeadlocks(library);
 }
 public static void Tests(){
  GuideStep MakeStep(string id,string mode,string target)=>new(id,id,new GoalPlan(instruction:"",mode:mode,target:target,evidence:"",limitation:""),"ready",true,true,true,Array.Empty<string>(),Array.Empty<string>());
  var bad=new GuideLibrary(1,"g",new(),new(){new GuideModule("m","m",Array.Empty<string>(),true,"",new(){MakeStep("s1","flag_true","1034509417"),MakeStep("s2","any_flags_true","1034509306,1034509417,1034509416")})});
  var threw=false;try{ValidateSameModuleFlagOrderDeadlocks(bad);}catch(Exception ex){threw=ex.Message.Contains("前置死锁");}
  if(!threw)throw new Exception("DetectorIntegrity failed to reject earlier sole aggregate flag deadlock");
  var ok=new GuideLibrary(1,"g",new(),new(){new GuideModule("m","m",Array.Empty<string>(),true,"",new(){MakeStep("s1","any_flags_true","1034509205,1034509415,1034509417,1034509416"),MakeStep("s2","any_flags_true","1034509306,1034509417,1034509416"),MakeStep("s3","flag_true","1034509416")})});
  ValidateSameModuleFlagOrderDeadlocks(ok);
 }
 internal static void ValidateSameModuleFlagOrderDeadlocks(GuideLibrary library){
  foreach(var m in library.modules){
   var readySteps=m.steps.Where(s=>s.status=="ready"&&s.plan!=null).ToArray();
   for(var i=0;i<readySteps.Length;i++){
    var earlier=readySteps[i];
    if(earlier.plan!.mode!="flag_true"||string.IsNullOrWhiteSpace(earlier.plan.target))continue;
    var soleFlag=earlier.plan.target.Trim();
    for(var j=i+1;j<readySteps.Length;j++){
     var later=readySteps[j];
     if(later.plan!.mode!="any_flags_true"||string.IsNullOrWhiteSpace(later.plan.target))continue;
     var laterFlags=later.plan.target.Split(',',StringSplitOptions.RemoveEmptyEntries|StringSplitOptions.TrimEntries);
     if(laterFlags.Length>1&&laterFlags.Contains(soleFlag,StringComparer.Ordinal))
      throw new Exception($"模块内步骤检测旗标存在前置死锁（前步独占聚合旗标被后步共享）：{m.id} / {earlier.id} ({soleFlag}) -> {later.id}");
    }
   }
  }
 }
 public static object AuditWatchWindows(GuideLibrary library,string root){
  var baseIds=JsonSerializer.Deserialize<string[]>(File.ReadAllText(Path.Combine(root,"data/base-live-flag-ids.json")))!;
  // Include every navigation mechanism as a conservative upper bound.
  var extra=new HashSet<string>(baseIds);
  foreach(var name in new[]{"ladder-links.json","lift-links.json","door-links.json","entrance-operations.json","traversal-links.json","waygate-routes.json","indoor-transports.json","phase-navmesh.json","catacomb-levers.json","travel-handoffs.json","traversal-landmarks.json","moving-passages.json"}){
   var path=Path.Combine(root,"data/guides",name);if(!File.Exists(path))continue;
   using var d=JsonDocument.Parse(File.ReadAllText(path));Walk(d.RootElement);
  }
  void Walk(JsonElement e){
   if(e.ValueKind==JsonValueKind.Array){foreach(var x in e.EnumerateArray())Walk(x);}
   else if(e.ValueKind==JsonValueKind.Object)foreach(var p in e.EnumerateObject()){
    if(p.Name.EndsWith("Flag")||p.Name=="flag"){
     if(p.Value.ValueKind==JsonValueKind.String&&uint.TryParse(p.Value.GetString(),out var f)&&f>0)extra.Add(f.ToString());
    }else if(p.Name.EndsWith("Flags")&&p.Value.ValueKind==JsonValueKind.Array){
     foreach(var x in p.Value.EnumerateArray())if(x.ValueKind==JsonValueKind.String&&uint.TryParse(x.GetString(),out var f)&&f>0)extra.Add(f.ToString());
    }else Walk(p.Value);
   }
  }
  var results=new List<object>();int maximum=0;string[] maximumIds=Array.Empty<string>();
  foreach(var profile in library.guides){var f=new FixedGuide(library,visitPlans:VisitPlans.Load(library,root));f.Select(profile.id);foreach(var moduleId in profile.modules){f.SelectModule(moduleId);var ids=f.WatchIds().ToHashSet();foreach(var s in f.Module.steps.Where(s=>s.status=="ready"))foreach(var id in FixedGuide.Flags(s.plan))if(!ids.Contains(id))throw new Exception("当前章节未监听目标："+s.id+" / "+id);ids.UnionWith(extra);var boundedCount=NearbyCollectibles.WatchLimit+ids.Count+(File.Exists(Path.Combine(root,"data/guides/native-recovery-graces.json"))?NativeRecoveryGraces.Limit:0);if(boundedCount>maximum){maximum=boundedCount;maximumIds=ids.OrderBy(x=>x).ToArray();}if(boundedCount>DetectionLimits.MaxBatch)throw new Exception("章节检测窗口超限："+moduleId+" / "+boundedCount);results.Add(new{profile=profile.id,moduleId,count=boundedCount});}}
  return new{passed=true,maximum,limit=DetectionLimits.MaxBatch,maximumIds,windows=results};
 }
}

