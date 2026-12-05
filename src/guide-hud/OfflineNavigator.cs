using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Security.Cryptography;
using System.Text;
namespace GuideTestHud;
sealed record OfflineAction(float[] from,float[] to,string kind,string? interaction=null,string? instruction=null,bool nonRule=false); // nonRule: Claude 2026-10-20, source has no generic rule id -> orange arrows
sealed record RecoveryGrace(string flag,string title,string map,float[] position);
sealed record OfflineRoute(string goalId,string map,float[] target,float[][] points,long revision,double searchMs,OfflineAction[] actions,string? operation=null,float[]? stageArrival=null,string? engine=null,string? ernavRegion=null,string? geometrySource=null);
// A persistent local worker owns the static graph. No graph search runs on the
// UI thread or the game's physics thread; only complete replies are published.
sealed class OfflineNavigator:IDisposable {
 readonly System.Collections.Generic.Dictionary<string,OfflineAction> rejectedActions=new();readonly System.Collections.Generic.Dictionary<string,float[]> rejectedGround=new();float[]? groundRejectionOrigin;readonly RouteStability stability=new();readonly object gate=new();Process? process;OfflineRoute? route;string key="",lastMap="";float[]? lastStart;DateTime requested,initStarted;int busy,prewarmStarted;bool disposed;bool refreshPending;bool hasCompletedRoute;string planningStage="";long revision;
 string state="not_requested";long stateSince=Environment.TickCount64,waitSince=Environment.TickCount64;string waitReason="";
 public string State{get=>state;private set{if(state!=value){state=value;stateSince=Environment.TickCount64;}}}
 public double StateSeconds=>Math.Max(0,(Environment.TickCount64-stateSince)/1000d);
 public string WaitReason=>waitReason;
 public double WaitSeconds=>Math.Max(0,(Environment.TickCount64-waitSince)/1000d);
 void Waiting(string reason){if(waitReason!=reason){waitReason=reason;waitSince=Environment.TickCount64;}}
 public string? TravelHint{get;private set;}
 public string? ManifestDriftWarning{get;private set;}
 public (string goalId,string flag,string name)? TravelGrace{get;private set;}
 public System.Collections.Generic.IEnumerable<(string flag,string name)> VerifiedHandoffGraces(string goalId)=>handoffs.GraceHintsForGoal(goalId);
 public string? ActionHint{get{lock(gate)return route==null||observedStart==null?null:NearbyActionHint(route,observedMap,observedStart);}}
 internal static string? NearbyActionHint(OfflineRoute route,string map,float[] position){
  var (world,p)=WorldPosition(map,position);if(world!=route.map)return null;
  var action=route.actions.Where(a=>!string.IsNullOrWhiteSpace(a.instruction)||a.kind=="mount_jump").OrderBy(a=>Math.Min(Distance(a.from,p),Distance(a.to,p))).FirstOrDefault();
  if(action==null||Math.Min(Distance(action.from,p),Distance(action.to,p))>8)return null;
  return UiI18n.TranslateOperationHint(action.instruction)??UiI18n.T("骑上托雷特，在标记处起跳并使用二段跳，沿连续箭头落到登记的平台。","Mount Torrent and double-jump at the marker onto the indicated ledge.");
 }
 public double PlanningSeconds=>State=="planning"?Math.Max(0,(DateTime.UtcNow-requested).TotalSeconds):0;
 public double InitializingSeconds=>State=="initializing"?Math.Max(0,(DateTime.UtcNow-initStarted).TotalSeconds):PlanningSeconds;
 public string PlanningStage{get{lock(gate)return planningStage;}}
 public bool IsColdInitializing{get{lock(gate){return state=="initializing"||(state=="planning"&&route==null&&(!hasCompletedRoute||planningStage is "building_ow_shards" or "loading_dungeon_cache" or "prewarming"||Math.Max(0,(DateTime.UtcNow-requested).TotalSeconds)>=3.0));}}}
 Process EnsureWorkerProcess(){
  if(process==null||process.HasExited){
   var python=Path.GetFullPath(Path.Combine(Hud.Root,"../../work/offline-nav-tools/python313/python.exe"));
   process=new Process{StartInfo=new ProcessStartInfo(python){UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true,WorkingDirectory=Hud.Root}};
   process.StartInfo.ArgumentList.Add(Path.Combine(Hud.Root,"navigation/route_server.py"));process.Start();workerStderr=process.StandardError.ReadToEndAsync();
  }
  return process;
 }
 public void Prewarm(){
  if(disposed||UiI18n.InSelfTest||Interlocked.CompareExchange(ref prewarmStarted,1,0)!=0)return;
  if(Interlocked.CompareExchange(ref busy,1,0)!=0)return;
  initStarted=DateTime.UtcNow;
  _=Task.Run(async()=>{
   try{
    lock(gate){if(disposed)return;State="initializing";planningStage="prewarming";activeRequest="__prewarm__";}
    var worker=EnsureWorkerProcess();
    await SendWorker(worker,JsonSerializer.Serialize(new{id="__prewarm__",op="prewarm",progress=true}));
    var timer=Stopwatch.StartNew();
    while(true){
     var remaining=TimeSpan.FromSeconds(180)-timer.Elapsed;if(remaining<=TimeSpan.Zero)throw new TimeoutException("Prewarm exceeded 180 seconds");
     var reply=await worker.StandardOutput.ReadLineAsync().WaitAsync(remaining);if(reply==null)throw new IOException("Planner exited during prewarm");
     using var frame=JsonDocument.Parse(reply);
     var st=frame.RootElement.TryGetProperty("state",out var stEl)?stEl.GetString()??"":"";
     if(frame.RootElement.TryGetProperty("stage",out var sgEl)&&sgEl.ValueKind==JsonValueKind.String){lock(gate)planningStage=sgEl.GetString()??"";}
     if(st!="planning")break;
    }
    lock(gate){if(!disposed&&State=="initializing"){State="not_requested";planningStage="";}}
   }catch{
    try{process?.Kill(entireProcessTree:true);}catch{}
    process?.Dispose();process=null;workerStderr=null;
    lock(gate){if(!disposed&&State=="initializing"){State="not_requested";planningStage="";}}
   }finally{lock(gate){if(activeRequest=="__prewarm__")activeRequest="";}Interlocked.Exchange(ref busy,0);}
  });
 }
 Task<string>? workerStderr;
 readonly SemaphoreSlim workerInput=new(1,1);string activeRequest="",configurationKey="";long requestEpoch;string observedMap="";float[]? observedStart;
 async Task SendWorker(Process worker,string message){await workerInput.WaitAsync();try{if(!worker.HasExited){await worker.StandardInput.WriteLineAsync(message);await worker.StandardInput.FlushAsync();}}finally{workerInput.Release();}}
 void CancelSuperseded(){var worker=process;var request=activeRequest;if(worker==null||request.Length==0||request=="__prewarm__")return;_=Task.Run(async()=>{try{await SendWorker(worker,JsonSerializer.Serialize(new{cancel=request}));}catch{/* A worker that already exited needs no cancellation. */}});}
 int failures;float[]? failedStart;string failedMap="";
 readonly NavigationHandoffs handoffs=new();
 RecoveryGrace[] recoveryGraces=Array.Empty<RecoveryGrace>();
 public void SetRecoveryGraces(RecoveryGrace[] value){lock(gate)recoveryGraces=value;}
 public OfflineRoute? Current{get{lock(gate)return route;}}
 public void Update(WorldTarget[] targets,WorldLift[] lifts,long topologyRevision=0,bool localNavigation=false,TraversalLadder[]? ladders=null,WorldDoor[]? doors=null,string[]? openEntranceFlags=null,string[]? suppressedDoorOperations=null,string context="",WorldMovingPassage[]? movingPassages=null,bool liveTarget=false){
  if(disposed||targets.Length==0){Waiting("");CancelSuperseded();lock(gate){route=null;refreshPending=false;key="";if(state!="initializing")State="no_active_target";TravelHint=null;TravelGrace=null;stability.Reset();}return;}
  var target=targets[0];var nextKey=context+"|"+JsonSerializer.Serialize(movingPassages??Array.Empty<WorldMovingPassage>())+"|"+handoffs.Revision+"|"+JsonSerializer.Serialize(suppressedDoorOperations??Array.Empty<string>())+"|"+JsonSerializer.Serialize(openEntranceFlags??Array.Empty<string>())+"|defined-links-v1|"+LocalTopologyRevision()+"|"+JsonSerializer.Serialize(doors??Array.Empty<WorldDoor>())+"|"+localNavigation+"|"+topologyRevision+"|"+target.id+"|"+target.kind+"|"+target.map+"|"+string.Join(",",target.position)+"|"+JsonSerializer.Serialize(target.continuation)+"|"+JsonSerializer.Serialize(target.bounds)+"|"+JsonSerializer.Serialize(target.policy);
  lock(gate){if(configurationKey!=nextKey){configurationKey=nextKey;requestEpoch++;}nextKey+="|epoch:"+requestEpoch;if(key!=nextKey){CancelSuperseded();key=nextKey;var keepRoute=CanRetainRouteOnKeyChange(route,target);if(!keepRoute)route=null;refreshPending=keepRoute;if(state!="initializing")State="not_requested";TravelHint=null;TravelGrace=null;lastStart=null;failures=0;failedStart=null;rejectedActions.Clear();rejectedGround.Clear();groundRejectionOrigin=null;stability.Reset();}if(state=="initializing"){Waiting("");return;}}
  try{
   using var native=JsonDocument.Parse(File.ReadAllText(Path.GetFullPath(Path.Combine(Hud.Root,"../elden-ground-guide/bin-v45/native-status.json"))));var status=native.RootElement;
   var map=status.GetProperty("map").GetString()??"";if(map.Length!=12){Waiting(UiI18n.T("等待有效地图与位置","Waiting for valid map & position"));return;}if(DateTimeOffset.UtcNow.ToUnixTimeMilliseconds()-status.GetProperty("atMs").GetInt64()>2500){Waiting(UiI18n.T("等待位置数据恢复更新","Waiting for position updates"));return;}
   var start=status.GetProperty("block").EnumerateArray().Select(v=>v.GetSingle()).ToArray();
   if(start.Length!=3||start.Any(v=>!float.IsFinite(v))){Waiting(UiI18n.T("当前位置数据无效","Invalid player position"));return;}
   if(status.GetProperty("state").GetString() is "menu_or_loading" or "combat_hidden"){Waiting(UiI18n.T("等待菜单、加载或战斗结束","Paused during menu, loading, or combat"));return;}
   var prevWaitLabel=UiI18n.T("等待上一项寻路请求退出","Waiting for previous route request");
   if(waitReason!=prevWaitLabel||Volatile.Read(ref busy)==0)Waiting("");
   var teleported=observedStart!=null&&Relocated(observedMap,observedStart,map,start);observedMap=map;observedStart=(float[])start.Clone();
   if(teleported){handoffs.OnTeleport();lock(gate){CancelSuperseded();requestEpoch++;key="";route=null;refreshPending=false;State="not_requested";TravelHint=null;TravelGrace=null;lastStart=null;failures=0;failedStart=null;stability.Reset();}return;}
   if(Current is OfflineRoute staged&&StageArrived(staged,map,start)){lock(gate){CancelSuperseded();requestEpoch++;key="";route=null;refreshPending=false;State="not_requested";TravelHint=null;TravelGrace=null;lastStart=null;stability.Reset();}return;}
   var beforeHandoff=handoffs.Revision;handoffs.Observe(target.id,context,map,start,suppressRevisionBump:Current!=null);if(beforeHandoff!=handoffs.Revision){lock(gate)key="";return;}
   if(failedMap!=map||failedStart!=null&&Distance(start,failedStart)>8){failures=0;failedStart=null;}
   if(failures>=3)return;
   lock(gate){if(groundRejectionOrigin!=null&&Distance(start,groundRejectionOrigin)>15){rejectedGround.Clear();groundRejectionOrigin=null;}}
   var routeState=status.GetProperty("routeState").GetString();var blocked=routeState=="offline_path_obstructed";
   if(blocked&&Current is OfflineRoute manualRoute&&status.TryGetProperty("blockedAction",out var manualBlock)&&manualBlock.ValueKind==JsonValueKind.Object&&ManualObstacle(manualRoute.actions,manualBlock.Deserialize<OfflineAction>()!)){State="waiting_for_manual_obstacle";return;}
   if(State=="waiting_for_manual_obstacle"&&!blocked)State="ready";
   if((routeState is "holding_jump_route" or "settling_after_jump" or "repairing_blocked_route" or "following_local_transport")&&Current!=null)return;
   var needsJoin=routeState=="rejoining_checked_route";
   bool forceRefresh;lock(gate)forceRefresh=refreshPending;
   if(!forceRefresh&&routeState=="following_collision_checked_path"&&lastStart!=null&&lastMap==map&&Distance(start,lastStart)<100)return;
   var held=Current;var now=Environment.TickCount64;
   if(!forceRefresh&&!stability.ShouldRequest(now,held!=null,lastMap!=""&&MechanismRevision.TopologyScope(lastMap)!=MechanismRevision.TopologyScope(map),blocked,needsJoin,held==null?0:Deviation(start,map,held)))return;
   if(Interlocked.CompareExchange(ref busy,1,0)!=0){if(State is not ("planning" or "initializing"))Waiting(UiI18n.T("等待上一项寻路请求退出","Waiting for previous route request"));return;}
   lock(gate)refreshPending=false;Waiting("");
   stability.Requested(now);requested=DateTime.UtcNow;lastStart=start;lastMap=map;var transitions=!localNavigation&&status.TryGetProperty("traversalLinks",out var t)?t.Clone():JsonSerializer.SerializeToElement(Array.Empty<object>());
   // Player routes can now contain jumps and elevators. Do not flatten them
   // into the legacy walk-only trace cache; existing vetted traces remain usable.
   if(blocked&&status.TryGetProperty("blockedAction",out var ba)&&ba.ValueKind==JsonValueKind.Object){var rejected=ba.Deserialize<OfflineAction>();if(rejected!=null){lock(gate){if(rejectedActions.Count<128)rejectedActions[ba.GetRawText()]=rejected;}}}
   OfflineAction[] blockedTransitions;lock(gate)blockedTransitions=rejectedActions.Values.ToArray();
   if(blocked&&(!status.TryGetProperty("blockedAction",out var activeBadAction)||activeBadAction.ValueKind!=JsonValueKind.Object)&&status.TryGetProperty("blockedPoint",out var bp)&&bp.ValueKind==JsonValueKind.Array){var p=bp.Deserialize<float[]>()!;lock(gate){groundRejectionOrigin??=(float[])start.Clone();if(rejectedGround.Count<128)rejectedGround[string.Join(",",p.Select(v=>MathF.Round(v,2)))]=p;}}
   float[][] obstacles;lock(gate)obstacles=rejectedGround.Values.ToArray();
   RecoveryGrace[] recovery;lock(gate)recovery=recoveryGraces;
   var request=JsonSerializer.Serialize(new{progress=true,liveTarget,completedHandoffs=handoffs.Completed,movingPassages=movingPassages??Array.Empty<WorldMovingPassage>(),recoveryGraces=recovery,suppressedDoorOperations=suppressedDoorOperations??Array.Empty<string>(),openEntranceFlags=openEntranceFlags??Array.Empty<string>(),id=nextKey,goalId=target.id,targetKind=target.kind,map,start,targetMap=target.map,target=target.position,continuation=target.continuation,bounds=target.bounds,policy=target.policy,transitions,blockedTransitions,lifts,doors=doors??Array.Empty<WorldDoor>(),ladders=ladders??Array.Empty<TraversalLadder>(),localNavigation,loadedMaps=status.TryGetProperty("loadedMaps",out var lm)?lm.Clone():JsonSerializer.SerializeToElement(Array.Empty<string>()),blocked=obstacles});
   _=Task.Run(async()=>{
    try{
     lock(gate){if(disposed||key!=nextKey)return;State="planning";planningStage="";activeRequest=nextKey;}
     File.WriteAllText(Path.Combine(Hud.Root,"offline-navigation-request.json"),request);
     EnsureWorkerProcess();
     lock(gate){if(disposed||key!=nextKey)return;}
     await SendWorker(process!,request);
     // A cold regional expansion can outlive the former 45 s total deadline.
     // Progress frames keep one worker and its graphs alive; a hard total cap
     // still bounds a stuck search. Never accept a previous goal's late reply.
     var timer=Stopwatch.StartNew();string? reply;
     while(true){
      var remaining=TimeSpan.FromSeconds(180)-timer.Elapsed;if(remaining<=TimeSpan.Zero)throw new TimeoutException("Regional planner exceeded 180 seconds");
      reply=await process!.StandardOutput.ReadLineAsync().WaitAsync(remaining);if(reply==null)throw new IOException("Planner exited");
      using var frame=JsonDocument.Parse(reply);
      if(frame.RootElement.TryGetProperty("stage",out var sgEl)&&sgEl.ValueKind==JsonValueKind.String){lock(gate)planningStage=sgEl.GetString()??"";}
      if(frame.RootElement.GetProperty("state").GetString()!="planning")break;
      lock(gate){if(!disposed&&key==nextKey)File.WriteAllText(Path.Combine(Hud.Root,"offline-navigation-status.json"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,goal=target.id,state="planning",stage=planningStage,elapsedSeconds=timer.Elapsed.TotalSeconds}));}
     }
     using var doc=JsonDocument.Parse(reply);var r=doc.RootElement;
     if(!r.TryGetProperty("id",out var responseId)||responseId.GetString()!=nextKey)throw new InvalidDataException("Planner response did not match the current request");
     lock(gate){if(disposed||key!=nextKey)return;State=r.GetProperty("state").GetString()??"unknown";planningStage="";if(State=="ready")hasCompletedRoute=true;}
     ManifestDriftWarning=r.TryGetProperty("manifestDrift",out var mdEl)&&mdEl.ValueKind==JsonValueKind.Object&&mdEl.TryGetProperty("notice",out var mnEl)?mnEl.GetString():null;
     if(State=="ready"){failures=0;failedStart=null;}else{failures=State is "navmesh_disconnected" or "endpoint_off_navmesh" or "travel_handoff" or "planner_timeout"?3:failures+1;failedStart=start;failedMap=map;}
     if(State=="travel_handoff"){lock(gate){if(!disposed&&key==nextKey){route=null;TravelHint=r.GetProperty("operation").GetString();TravelGrace=r.TryGetProperty("handoffGrace",out var hg)&&hg.ValueKind==JsonValueKind.Object&&hg.TryGetProperty("flag",out var hf)&&hg.TryGetProperty("name",out var hn)&&hf.GetString() is {Length:>0} hflag&&hn.GetString() is {Length:>0} hname?(target.id,hflag,hname):null;}}}
     if(State=="ready"){TravelHint=null;TravelGrace=null;
      var next=ParseReady(r,target.id,Interlocked.Increment(ref revision));
      lock(gate){if(!disposed&&key==nextKey)route=next;}
     }
     // A failed alternative must not withdraw the current, locally clipped route.
     lock(gate){if(!disposed&&key==nextKey)File.WriteAllText(Path.Combine(Hud.Root,"offline-navigation-status.json"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,goal=target.id,state=State,rejectedActions=blockedTransitions.Length,rejectedGround=obstacles.Length,result=r.Clone()}));}
     try{File.Delete(Path.Combine(Hud.Root,"offline-navigation-error.txt"));}catch{}
    }catch(Exception ex){lock(gate){if(key==nextKey){State="planner_error";failures++;failedStart=start;failedMap=map;}}try{process?.Kill(entireProcessTree:true);}catch{}
     var detail=ex.Message;try{if(workerStderr!=null){var stderr=await workerStderr.WaitAsync(TimeSpan.FromSeconds(2));if(!string.IsNullOrWhiteSpace(stderr))detail+="\n"+stderr;}}catch{}
     try{lock(gate){if(key==nextKey){File.WriteAllText(Path.Combine(Hud.Root,"offline-navigation-error.txt"),detail);File.WriteAllText(Path.Combine(Hud.Root,"offline-navigation-status.json"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,goal=target.id,state=State,error=detail}));}}}catch{}process?.Dispose();process=null;workerStderr=null;
    }
    finally{lock(gate)activeRequest="";Interlocked.Exchange(ref busy,0);}
   });
  }catch(Exception ex){Waiting(UiI18n.T("等待位置读取恢复（","Waiting for position read (")+ex.GetType().Name+UiI18n.T("）",")"));}
 }
 internal static OfflineRoute ParseReady(JsonElement r,string goal,long revision){
  if(r.TryGetProperty("partialRoute",out var partial)&&partial.ValueKind==JsonValueKind.True)throw new InvalidDataException("Incomplete route cannot be published as ready");
  bool Vec(float[]? p)=>p is {Length:3}&&p.All(float.IsFinite);
  var map=r.TryGetProperty("map",out var mapEl)&&mapEl.ValueKind==JsonValueKind.String?mapEl.GetString():null;
  var points=r.TryGetProperty("points",out var ptsEl)?ptsEl.Deserialize<float[][]>():null;
  var target=r.TryGetProperty("target",out var tgtEl)?tgtEl.Deserialize<float[]>():null;
  var searchMs=r.TryGetProperty("searchMs",out var smEl)&&smEl.ValueKind==JsonValueKind.Number&&smEl.TryGetDouble(out var smVal)?smVal:0d;
  var actions=r.TryGetProperty("actions",out var actionData)?actionData.Deserialize<OfflineAction[]>()??Array.Empty<OfflineAction>():Array.Empty<OfflineAction>();
  var arrival=r.TryGetProperty("transportDestination",out var transportArrival)?transportArrival.Deserialize<float[]>():null;if(arrival!=null&&!Vec(arrival))throw new InvalidDataException("Invalid transport arrival");
  if(map is not {Length:12}||!Vec(target)||points is not {Length:>0}||points.Length>2048||points.Any(p=>!Vec(p))||!double.IsFinite(searchMs)||searchMs<0||actions.Any(a=>!Vec(a.from)||!Vec(a.to)||string.IsNullOrEmpty(a.kind)))throw new InvalidDataException("Invalid ready route wire contract");
  if(Distance(points![^1],target!)>2)throw new InvalidDataException("Ready route stops before its destination");
  var eng=r.TryGetProperty("engine",out var engProp)&&engProp.ValueKind==JsonValueKind.String?engProp.GetString():null;
  var reg=r.TryGetProperty("ernavRegion",out var regProp)&&regProp.ValueKind==JsonValueKind.String?regProp.GetString():null;
  var geometry=r.TryGetProperty("geometrySource",out var source)&&source.ValueKind==JsonValueKind.String?source.GetString():null;
  return new(goal,map,target!,points,revision,searchMs,actions,r.TryGetProperty("operation",out var op)?op.GetString():null,arrival,eng,reg,geometry);
 }
 internal static void ValidateResponses(string file){
  using var data=JsonDocument.Parse(File.ReadAllText(file));int count=0;
  foreach(var row in data.RootElement.EnumerateArray()){
   var r=row.GetProperty("result");if(r.GetProperty("state").GetString()!="ready")continue;
   var route=ParseReady(r,"wire-fixture",++count);
   if(row.TryGetProperty("request",out var request)){
    var original=new[]{new WorldTarget("wire-fixture",request.GetProperty("targetMap").GetString()!,request.GetProperty("target").Deserialize<float[]>()!,"item")};
    var map=request.GetProperty("map").GetString()!;var aligned=WorldMapFrame.AlignWithRoute(map,original,route);var (targets,rendered)=WorldMapFrame.ForV44(map,aligned,route);
    if(rendered==null||targets[0].map!=rendered.map||Distance(targets[0].position,rendered.target)>.05f)throw new InvalidDataException("Ready route cannot pass the native render target contract");
    if(original[0].map!=request.GetProperty("targetMap").GetString())throw new InvalidDataException("Render alignment mutated the logical target");
   }
  }
  File.WriteAllText("work/navigation-wire-validation.json",JsonSerializer.Serialize(new{passed=true,responses=count,source=file}));
 }
 static string LocalTopologyRevision()=>string.Join(":",new[]{"navigation/ernav_router.py","data/guides/ernav-regions.json","navigation/carriage_patrols.py","data/guides/carriage-patrol-routes.json","navigation/authored_passages.py","navigation/moving_passages.py","data/guides/moving-passages.json","data/guides/live-tracked-targets.json","navigation/indoor_transports.py","data/guides/indoor-transports.json","navigation/tower_lift.py","navigation/linked_lifts.py","navigation/legacy_exits.py","navigation/platform_approaches.py","data/guides/platform-approaches.json","data/guides/dungeon-entrances.json","navigation/lift_traces.py","navigation/reviewed_surfaces.py","data/guides/linked-lift-routes.json","data/guides/lift-traces.json","data/guides/source-reviewed-surfaces.json","data/guides/lift-links.json","data/guides/waygate-routes.json","data/guides/cyclic-transports.json","data/guides/corner-clearance-zones.json","data/guides/travel-handoffs.json","data/guides/phase-navmesh.json","data/guides/authored-terminal-routes.json","data/guides/traversal-links.json","data/guides/capability-links.json","data/guides/auto-bridges.json","data/navmesh/collision-revalidation/revision.json","data/guides/tactical-routes.json","data/guides/encounter-spawns.json","data/navmesh/surface-separations.json","data/navmesh/source-manifest.json"}.Select(p=>File.GetLastWriteTimeUtc(Path.Combine(Hud.Root,p)).Ticks));
 static float Deviation(float[] start,string map,OfflineRoute route){
  var p=(float[])start.Clone();var world=map;
  if(map.StartsWith("m60_")||map.StartsWith("m61_")){var parts=map[1..].Split('_').Select(int.Parse).ToArray();var scale=1<<(parts[3]>=16?parts[3]&15:parts[3]);p[0]+=(parts[1]+.5f)*scale*256-128;p[2]+=(parts[2]+.5f)*scale*256-128;world=map[..3]+"_00_00_00";}
  if(world!=route.map)return float.PositiveInfinity;var best=float.PositiveInfinity;
  for(int i=1;i<route.points.Length;i++){var a=route.points[i-1];var b=route.points[i];
   if(Math.Abs(b[1]-a[1])>.7f||route.actions.Any(x=>Distance(x.from,a)<.1f&&Distance(x.to,b)<.1f)){best=Math.Min(best,Math.Min(Distance(p,a),Distance(p,b)));continue;}
   float len=0,dot=0;for(int j=0;j<3;j++){len+=(b[j]-a[j])*(b[j]-a[j]);dot+=(p[j]-a[j])*(b[j]-a[j]);}var t=len<.001f?0:Math.Clamp(dot/len,0,1);var q=Enumerable.Range(0,3).Select(j=>a[j]+(b[j]-a[j])*t).ToArray();best=Math.Min(best,Distance(p,q));
  }return best;
 }
 static float Distance(float[] a,float[] b)=>MathF.Sqrt(a.Zip(b,(x,y)=>(x-y)*(x-y)).Sum());
 internal static bool CanRetainRouteOnKeyChange(OfflineRoute? current,WorldTarget nextTarget)=>current!=null&&current.goalId==nextTarget.id&&current.map==WorldPosition(nextTarget.map,nextTarget.position).Item1;
 static (string,float[]) WorldPosition(string map,float[] p){var q=(float[])p.Clone();if(map.StartsWith("m60_")||map.StartsWith("m61_")){var v=map[1..].Split('_').Select(int.Parse).ToArray();var scale=1<<(v[3]>=16?v[3]&15:v[3]);q[0]+=(v[1]+.5f)*scale*256-128;q[2]+=(v[2]+.5f)*scale*256-128;return(map[..3]+"_00_00_00",q);}return(map,q);}
 internal static bool StageArrived(OfflineRoute route,string map,float[] point){var p=WorldPosition(map,point);return route.stageArrival is {Length:3}&&p.Item1==route.map&&Distance(p.Item2,route.stageArrival)<2.5f;}
 internal static bool Relocated(string fromMap,float[] from,string toMap,float[] to){
  var a=WorldPosition(fromMap,from);var b=WorldPosition(toMap,to);return a.Item1!=b.Item1||Distance(a.Item2,b.Item2)>80;
 }
 internal static bool ManualObstacle(OfflineAction[] actions,OfflineAction blocked)=>actions.Any(a=>a.interaction=="break_prop"&&!string.IsNullOrWhiteSpace(a.instruction)&&a.kind==blocked.kind&&Distance(a.from,blocked.from)<.05f&&Distance(a.to,blocked.to)<.05f);
 public static void Tests(){
  using(var timer=new OfflineNavigator()){timer.Waiting("等待位置");timer.waitSince=Environment.TickCount64-8000;timer.Waiting("等待位置");if(timer.WaitSeconds<7.9)throw new Exception("Repeated waiting frames reset elapsed time");timer.Waiting("等待加载");if(timer.WaitSeconds>1)throw new Exception("New waiting phase kept old elapsed time");timer.stateSince=Environment.TickCount64-9000;timer.State="not_requested";if(timer.StateSeconds<8.9)throw new Exception("Repeated state reset elapsed time");timer.State="planning";if(timer.StateSeconds>1)throw new Exception("New state kept old elapsed time");}
  if(Relocated("m60_42_38_00",new[]{127f,0f,0f},"m60_43_38_00",new[]{-127f,0f,0f})||!Relocated("m60_42_38_00",new[]{0f,0f,0f},"m60_43_38_00",new[]{0f,0f,0f})||!Relocated("m14_00_00_00",new[]{0f,0f,0f},"m60_42_38_00",new[]{0f,0f,0f}))throw new Exception("Request relocation confused a streamed tile boundary with teleportation");
  var fence=new OfflineAction(new[]{1f,2f,3f},new[]{3f,1f,4f},"drop_move","break_prop","Break the source-verified railing first");if(!ManualObstacle(new[]{fence},fence with{interaction=null})||ManualObstacle(new[]{fence},fence with{from=new[]{10f,20f,30f}})||ManualObstacle(new[]{fence with{interaction=null}},fence))throw new Exception("Manual prop handling hid an unrelated blocked route");
  var r=new OfflineRoute("goal","m60_00_00_00",new float[]{10762,0,9728},new[]{new float[]{10752,0,9728},new float[]{10762,0,9728}},1,0,Array.Empty<OfflineAction>());
  var mounted=r with{actions=new[]{new OfflineAction(new[]{10752f,0,9728f},new[]{10754f,2,9728f},"mount_jump")}};
  if(NearbyActionHint(mounted,"m60_42_38_00",new[]{1f,0,0})==null||NearbyActionHint(mounted,"m60_42_38_00",new[]{20f,0,0})!=null||NearbyActionHint(mounted,"m14_00_00_00",new[]{10752f,0,9728f})!=null)throw new Exception("Mounted action hint missing or leaked to a distant stage");
  var portal=r with{map="m30_13_00_00",stageArrival=new[]{98.492f,949.516f,64.386f}};if(!StageArrived(portal,"m30_13_00_00",new[]{98.492f,949.516f,64.386f})||StageArrived(portal,"m30_13_00_00",new[]{98.492f,934.516f,64.386f})||StageArrived(portal,"m30_10_00_00",new[]{98.492f,949.516f,64.386f}))throw new Exception("Transport arrival failed to replan or confused duplicate rooms/floors");
  if(Deviation(new float[]{5,0,0},"m60_42_38_00",r)>.01||Deviation(new float[]{5,10,0},"m60_42_38_00",r)<9)throw new Exception("Route deviation lost tile origin or height");
  using var erDoc=JsonDocument.Parse("{\"state\":\"ready\",\"map\":\"m11_10_00_00\",\"target\":[1,0,0],\"points\":[[0,0,0],[1,0,0]],\"searchMs\":2.5,\"actions\":[],\"engine\":\"ernav_primary\",\"ernavRegion\":\"圆桌厅堂（大赐福）\"}");
  var erParsed=ParseReady(erDoc.RootElement,"g",1);
  var baked=erParsed with{geometrySource="baked"};
  var bakedDrop=baked with{actions=new[]{new OfflineAction(new[]{0f,1f,0f},new[]{1f,0f,0f},"drop")}};
  if(erParsed.engine!="ernav_primary"||erParsed.ernavRegion!="圆桌厅堂（大赐福）"||
     WorldMarkerBridge.EngineBadge(bakedDrop,false)!="[纯ERNav·圆桌厅堂（大赐福）]"||
     WorldMarkerBridge.EngineBadge(baked with{geometrySource="supplemented"},false)!="[ERNav+补线/补面·圆桌厅堂（大赐福）]"||
     WorldMarkerBridge.EngineBadge(erParsed with{engine="ernav_fallback"},false)!="[平滑兜底]"||
     WorldMarkerBridge.EngineBadge(erParsed,false)!="[ERNav·来源未细分·圆桌厅堂（大赐福）]"||
     !WorldMarkerBridge.EngineBadge(bakedDrop,true).Contains("Player mesh"))throw new Exception("Route geometry provenance badge mismatch");
  using var noSearchMsDoc=JsonDocument.Parse("{\"state\":\"ready\",\"map\":\"m21_01_00_00\",\"target\":[1,0,0],\"points\":[[0,0,0],[1,0,0]],\"actions\":[],\"engine\":\"ernav_primary\"}");
  var noSmParsed=ParseReady(noSearchMsDoc.RootElement,"d6266f53",2);
  if(noSmParsed.searchMs!=0d||noSmParsed.map!="m21_01_00_00")throw new Exception("ParseReady missing searchMs regression failed");
  if(!CanRetainRouteOnKeyChange(r,new WorldTarget("goal","m60_42_38_00",new[]{5f,0f,0f},"item"))||CanRetainRouteOnKeyChange(r,new WorldTarget("other","m60_42_38_00",new[]{5f,0f,0f},"item"))||CanRetainRouteOnKeyChange(r,new WorldTarget("goal","m14_00_00_00",new[]{5f,0f,0f},"item"))||CanRetainRouteOnKeyChange(null,new WorldTarget("goal","m60_42_38_00",new[]{5f,0f,0f},"item")))throw new Exception("Same-goal route retention guard broken");
  using(var initCheck=new OfflineNavigator()){
   if(initCheck.IsColdInitializing)throw new Exception("Idle navigator should not report cold initializing");
   initCheck.State="initializing";initCheck.initStarted=DateTime.UtcNow.AddSeconds(-7);initCheck.planningStage="building_ow_shards";initCheck.activeRequest="__prewarm__";
   if(!initCheck.IsColdInitializing||initCheck.InitializingSeconds<6.5||initCheck.PlanningStage!="building_ow_shards")throw new Exception("Prewarm initializing state broken");
   initCheck.Update(Array.Empty<WorldTarget>(),Array.Empty<WorldLift>());
   if(initCheck.State!="initializing"||!initCheck.IsColdInitializing||initCheck.WaitReason.Length!=0||initCheck.activeRequest!="__prewarm__")throw new Exception("Update(empty) must not clobber or cancel active prewarm");
   initCheck.Update(new[]{new WorldTarget("goal","m60_42_38_00",new[]{5f,0f,0f},"item")},Array.Empty<WorldLift>());
   if(initCheck.State!="initializing"||!initCheck.IsColdInitializing||initCheck.WaitReason.Length!=0||initCheck.activeRequest!="__prewarm__")throw new Exception("Update(target) must not clobber or cancel active prewarm");
   initCheck.State="planning";initCheck.requested=DateTime.UtcNow;initCheck.planningStage="";
   if(!initCheck.IsColdInitializing)throw new Exception("First route before any completion must report cold initializing");
   initCheck.hasCompletedRoute=true;
   if(initCheck.IsColdInitializing)throw new Exception("Short warm replan after completion should not report cold initializing");
   initCheck.planningStage="loading_dungeon_cache";
   if(!initCheck.IsColdInitializing)throw new Exception("Cold dungeon cache build must report cold initializing");
  }
 }
 public void Dispose(){disposed=true;try{process?.Kill(entireProcessTree:true);}catch{}process?.Dispose();}
}



