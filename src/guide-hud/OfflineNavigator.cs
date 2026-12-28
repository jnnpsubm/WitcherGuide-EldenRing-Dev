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
sealed record OfflineAction(float[] from,float[] to,string kind,string? interaction=null,string? instruction=null,bool nonRule=false,bool damageExpected=false); // nonRule: Claude 2026-10-20, source has no generic rule id -> orange arrows
sealed record RecoveryGrace(string flag,string title,string map,float[] position);
sealed record OfflineRoute(string goalId,string map,float[] target,float[][] points,long revision,double searchMs,OfflineAction[] actions,string? operation=null,float[]? stageArrival=null,string? engine=null,string? ernavRegion=null,string? geometrySource=null,bool damageExpected=false){
 public bool HasDamageExpected=>damageExpected||(actions!=null&&actions.Any(a=>a.damageExpected));
}
// A persistent local worker owns the static graph. No graph search runs on the
// UI thread or the game's physics thread; only complete replies are published.
sealed class OfflineNavigator:IDisposable {
 readonly System.Collections.Generic.Dictionary<string,OfflineAction> rejectedActions=new();readonly System.Collections.Generic.Dictionary<string,float[]> rejectedGround=new();float[]? groundRejectionOrigin;readonly RouteStability stability=new();readonly object gate=new();Process? process;OfflineRoute? route;RouteSegment[] extraSegments=Array.Empty<RouteSegment>();string primaryTitle="",lastChainDoneKey="",chainDebug="init",key="",lastMap="";long chainSeq;float[]? lastStart;DateTime requested,initStarted;int busy,prewarmStarted;bool disposed;bool refreshPending;bool hasCompletedRoute;bool sawDeath;string planningStage="";long revision;
 string? runtimeWarning;
 public string? RuntimeWarning{get{lock(gate)return runtimeWarning;}}
 string fallbackSampleMap="";float[]? fallbackSamplePos;int? fallbackSampleHp;
 public void SetSampleFallback(string? sampleMap,float[]? samplePos,int? sampleHp){
  if(sampleMap is {Length:12}&&samplePos is {Length:3}&&samplePos.All(float.IsFinite)){
   lock(gate){fallbackSampleMap=sampleMap;fallbackSamplePos=(float[])samplePos.Clone();fallbackSampleHp=sampleHp;}
  }
 }
 // Resolves the planner start pose even when native-status.json is disabled/menu_or_loading/empty/stale
 // (e.g. player opened the World Map or alt-tabbed out of the game). Never returns a fake pose on death/combat.
 internal static (bool ok,string map,float[]? start,int? hp,string? waitReason) ResolveStartFromNativeOrFallback(
  bool hasNative,string nativeMap,long nativeAgeMs,float[]? nativeStart,int? nativeHp,string? nativeState,
  string fbMap,float[]? fbStart,int? fbHp,string lastObsMap,float[]? lastObsStart){
  if(hasNative&&nativeMap.Length==12&&nativeAgeMs<=2500&&nativeStart is {Length:3}&&nativeStart.All(float.IsFinite)){
   if(nativeHp is <=0)return (false,"",null,nativeHp,"death");
   if(nativeState=="combat_hidden")return (false,"",null,nativeHp,"combat");
   if(nativeState is not ("disabled" or "menu_or_loading"))return (true,nativeMap,nativeStart,nativeHp,null);
  }
  // Native status is unavailable / disabled (alt-tab or map open) / menu_or_loading -> fall back to live MemoryProbe sample.
  if(fbMap.Length==12&&fbStart is {Length:3}&&fbStart.All(float.IsFinite)){
   if(fbHp is <=0)return (false,"",null,fbHp,"death");
   return (true,fbMap,(float[])fbStart.Clone(),fbHp,null);
  }
  if(lastObsMap.Length==12&&lastObsStart is {Length:3}&&lastObsStart.All(float.IsFinite)){
   return (true,lastObsMap,(float[])lastObsStart.Clone(),null,null);
  }
  return (false,"",null,null,"no_pose");
 }
 public async Task<OfflineRoute?> PlanPlaybackLegAsync(
  WorldTarget from,WorldTarget to,
  WorldLift[] lifts,TraversalLadder[]? ladders,WorldDoor[]? doors,
  string[]? openEntranceFlags,string[]? suppressedDoorOperations,WorldMovingPassage[]? movingPassages,
  CancellationToken ct=default,int timeoutSeconds=30){
  if(disposed||UiI18n.InSelfTest)return null;
  var (fromWorld,fromPos)=WorldPosition(from.map,from.position);
  var (toWorld,_)=WorldPosition(to.map,to.position);
  if(!SameCoordinateFrame(fromWorld,toWorld))return null;
  if(Interlocked.CompareExchange(ref busy,1,0)!=0){
   // Wait briefly for any in-flight chain/prefetch (or main request when probing with >=60s budget) to yield.
   bool activeIsPreemptible;lock(gate)activeIsPreemptible=timeoutSeconds>=60?(activeRequest.Length>0&&activeRequest!="__prewarm__"):(activeRequest.StartsWith("__prefetch__:",StringComparison.Ordinal)||activeRequest.StartsWith("__chain__:",StringComparison.Ordinal));
   if(activeIsPreemptible)CancelSuperseded();
   for(int w=0;w<25&&!ct.IsCancellationRequested;w++){
    await Task.Delay(80,ct);
    if(Interlocked.CompareExchange(ref busy,1,0)==0)goto acquired;
   }
   return null;
  }
 acquired:
  var legId=$"__chain__:pb:{Interlocked.Increment(ref chainSeq)}";
  RecoveryGrace[] recSnap;lock(gate)recSnap=recoveryGraces;
  try{
   Process worker;
   lock(gate){
    if(disposed)return null;
    worker=EnsureWorkerProcess();
    activeRequest=legId;lastCancelledRequest="";
   }
   var reqJson=JsonSerializer.Serialize(new{
    progress=false,liveTarget=false,completedHandoffs=Array.Empty<string>(),
    movingPassages=movingPassages??Array.Empty<WorldMovingPassage>(),recoveryGraces=recSnap,
    suppressedDoorOperations=suppressedDoorOperations??Array.Empty<string>(),openEntranceFlags=openEntranceFlags??Array.Empty<string>(),
    id=legId,goalId=to.id,targetKind=to.kind,
    map=fromWorld,start=fromPos,targetMap=to.map,target=to.position,
    continuation=to.continuation,bounds=to.bounds,policy=to.policy,
    transitions=Array.Empty<object>(),blockedTransitions=Array.Empty<OfflineAction>(),
    lifts=lifts,doors=doors??Array.Empty<WorldDoor>(),ladders=ladders??Array.Empty<TraversalLadder>(),localNavigation=false,
    loadedMaps=Array.Empty<string>(),blocked=Array.Empty<float[]>()
   });
   await SendWorker(worker,reqJson);
   var timer=Stopwatch.StartNew();
   string? reply=null;
   while(!ct.IsCancellationRequested){
    var rem=TimeSpan.FromSeconds(Math.Clamp(timeoutSeconds,5,120))-timer.Elapsed;
    if(rem<=TimeSpan.Zero)return null;
    var line=await worker.StandardOutput.ReadLineAsync().WaitAsync(rem,ct);
    if(line==null)return null;
    using var frame=JsonDocument.Parse(line);
    var fId=frame.RootElement.TryGetProperty("id",out var idEl)&&idEl.ValueKind==JsonValueKind.String?idEl.GetString():null;
    var fSt=frame.RootElement.TryGetProperty("state",out var stEl)&&stEl.ValueKind==JsonValueKind.String?stEl.GetString()??"":"";
    if(ShouldDrainStaleFrame(fId,legId,fSt))continue;
    if(fSt=="planning")continue;
    if(fId!=legId)return null;
    reply=line;break;
   }
   if(reply==null)return null;
   using var doc=JsonDocument.Parse(reply);
   var r=doc.RootElement;
   var st=r.TryGetProperty("state",out var rs)&&rs.ValueKind==JsonValueKind.String?rs.GetString()??"":"";
   if(st!="ready")return null;
   return ParseReady(r,to.id,Interlocked.Increment(ref revision));
  }catch{
   return null;
  }finally{
   lock(gate){if(activeRequest==legId){activeRequest="";lastCancelledRequest="";}}
   Interlocked.Exchange(ref busy,0);
  }
 }
 public void NotifyDeath(){lock(gate)sawDeath=true;}
 internal static bool ObserveDeathRespawn(ref bool sawDeathFlag,int? hp){
  if(hp is not int v)return false;
  if(v<=0){sawDeathFlag=true;return false;}
  if(sawDeathFlag){sawDeathFlag=false;return true;}
  return false;
 }
 internal const int MaxTimeoutRetries=3;
 internal const long PrefetchCooldownMs=120_000;
 internal const long PrefetchFailureBackoffMs=15_000;
 internal const long PrefetchPreemptBackoffMs=20_000;
 internal const long PrefetchRateLimitMs=3_000;
 int timeoutRetries;long timeoutRetryAfterMs;
 readonly System.Collections.Generic.Dictionary<string,long> prefetchedAtMs=new();readonly System.Collections.Generic.Dictionary<string,long> prefetchFailUntilMs=new();long lastPrefetchSentMs,workerGeneration;
 internal static long TimeoutBackoffMs(int attempt)=>attempt<=1?2000L:(2000L<<Math.Min(attempt-1,3));
 public bool IsRetryingTimeout{get{lock(gate)return (state=="planner_timeout"&&timeoutRetries>0&&timeoutRetries<=MaxTimeoutRetries&&timeoutRetryAfterMs>0)||(state=="planning"&&timeoutRetries>0&&route==null);}}
 public int TimeoutRetryAttempt{get{lock(gate)return timeoutRetries;}}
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
 internal static bool ShouldShowDamageExpected(bool pathDots,bool remoteWorld,bool videoRoute,string? offlineState)=>pathDots&&!remoteWorld&&!videoRoute&&(offlineState is "ready" or "planning");
 internal static string? DamageExpectedBannerText(OfflineRoute? route,bool english){
  if(route==null||!route.HasDamageExpected)return null;
  var baseText=english?"⚠ Fall damage expected ahead — heal before dropping":"⚠ 前方路段可能掉血（请满血/备血瓶）";
  var detail=route.actions.FirstOrDefault(a=>a.damageExpected&&!string.IsNullOrWhiteSpace(a.instruction))?.instruction;
  if(string.IsNullOrWhiteSpace(detail)&&!string.IsNullOrWhiteSpace(route.operation))detail=route.operation;
  if(!string.IsNullOrWhiteSpace(detail)){
   var tr=english?(UiI18n.TranslateOperationHint(detail)??null):detail.Trim();
   if(!string.IsNullOrWhiteSpace(tr))return baseText+" · "+tr;
  }
  return baseText;
 }
 internal static bool SameCoordinateFrame(string a,string b)=>a==b||(a is "m12_02_00_00" or "m12_07_00_00"&&b is "m12_02_00_00" or "m12_07_00_00");
 internal static string? NearbyActionHint(OfflineRoute route,string map,float[] position){
  var (world,p)=WorldPosition(map,position);if(!SameCoordinateFrame(world,route.map))return null;
  var action=route.actions.Where(a=>!string.IsNullOrWhiteSpace(a.instruction)||a.kind=="mount_jump").OrderBy(a=>Math.Min(Distance(a.from,p),Distance(a.to,p))).FirstOrDefault();
  if(action==null||Math.Min(Distance(action.from,p),Distance(action.to,p))>8)return null;
  return UiI18n.TranslateOperationHint(action.instruction)??UiI18n.T("骑上托雷特，在标记处起跳并使用二段跳，沿连续箭头落到登记的平台。","Mount Torrent and double-jump at the marker onto the indicated ledge.");
 }
 public double PlanningSeconds=>State=="planning"?Math.Max(0,(DateTime.UtcNow-requested).TotalSeconds):0;
 public double InitializingSeconds=>State=="initializing"?Math.Max(0,(DateTime.UtcNow-initStarted).TotalSeconds):PlanningSeconds;
 public string PlanningStage{get{lock(gate)return planningStage;}}
 public bool IsColdInitializing{get{lock(gate){return state=="initializing"||(state=="planning"&&route==null&&(!hasCompletedRoute||planningStage is "building_ow_shards" or "loading_dungeon_cache" or "prewarming"));}}}
 string lastStatusWriteKey="";long lastPlanningStatusWriteMs;
 internal static bool ShouldWriteStatusPayload(ref string lastKey,string nextKey){
  if(string.Equals(lastKey,nextKey,StringComparison.Ordinal))return false;
  lastKey=nextKey;
  return true;
 }
 void WriteNavStatusDedup(string dedupKey,string json,bool force=false){
  if(!force&&!ShouldWriteStatusPayload(ref lastStatusWriteKey,dedupKey))return;
  if(force)lastStatusWriteKey=dedupKey;
  HudUiPerf.WriteTextAtomic(Path.Combine(Hud.Root,"offline-navigation-status.json"),json);
 }
 Process EnsureWorkerProcess(){
  if(process==null||process.HasExited){
   var pyCheck=PythonRuntimeLocator.Check(Hud.Root);
   if(!pyCheck.ok){
    var msg=PythonRuntimeLocator.FormatMessage(pyCheck,UiI18n.IsEnglish);
    lock(gate){runtimeWarning=msg;State="python_missing";}
    throw new InvalidOperationException(msg);
   }
   lock(gate){runtimeWarning=null;}
   var psi=new ProcessStartInfo(pyCheck.exePath!){UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true,WorkingDirectory=Hud.Root};
   foreach(var a in pyCheck.extraArgs)psi.ArgumentList.Add(a);
   process=new Process{StartInfo=psi};
   process.StartInfo.ArgumentList.Add(Path.Combine(Hud.Root,"navigation/route_server.py"));process.Start();HudUiPerf.ApplyBelowNormalPriority(process);workerStderr=process.StandardError.ReadToEndAsync();
   OnWorkerRestarted();
  }
  return process;
 }
 internal void OnWorkerRestarted(){
  lock(gate){workerGeneration++;prefetchedAtMs.Clear();prefetchFailUntilMs.Clear();}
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
 readonly SemaphoreSlim workerInput=new(1,1);string activeRequest="",lastCancelledRequest="",configurationKey="";long requestEpoch,prefetchSeq;string observedMap="";float[]? observedStart;
 async Task SendWorker(Process worker,string message){await workerInput.WaitAsync();try{if(!worker.HasExited){await worker.StandardInput.WriteLineAsync(message);await worker.StandardInput.FlushAsync();}}finally{workerInput.Release();}}
 void CancelSuperseded(){
  Process? worker;string request;
  lock(gate){
   worker=process;request=activeRequest;
   if(worker==null||request.Length==0||request=="__prewarm__"||lastCancelledRequest==request)return;
   lastCancelledRequest=request;
  }
  _=Task.Run(async()=>{try{await SendWorker(worker,JsonSerializer.Serialize(new{cancel=request}));}catch{/* A worker that already exited needs no cancellation. */}});
 }
 internal static bool CanSchedulePrefetchInState(string curState,string curWaitReason,bool retryingTimeout,bool inCombatPause=false)=>!retryingTimeout&&((curWaitReason.Length==0&&(curState is "ready" or "travel_handoff"))||(inCombatPause&&(curState is "ready" or "travel_handoff" or "not_requested")));
 static System.Collections.Generic.Dictionary<string,System.Collections.Generic.HashSet<string>>? phaseFlagsByMap;
 static System.Collections.Generic.IReadOnlySet<string>? PhaseFlagsForMap(string map){
  if(phaseFlagsByMap==null){
   var dict=new System.Collections.Generic.Dictionary<string,System.Collections.Generic.HashSet<string>>(StringComparer.Ordinal);
   try{
    var p=Path.Combine(Hud.Root,"data/guides/phase-navmesh.json");
    if(File.Exists(p)){
     using var doc=JsonDocument.Parse(File.ReadAllText(p));
     if(doc.RootElement.TryGetProperty("variants",out var vs)&&vs.ValueKind==JsonValueKind.Array){
      foreach(var v in vs.EnumerateArray()){
       var m=v.TryGetProperty("map",out var me)?me.GetString():null;
       var fl=v.TryGetProperty("requiredOpenFlag",out var fe)?fe.GetString():null;
       if(!string.IsNullOrWhiteSpace(m)&&!string.IsNullOrWhiteSpace(fl)){
        if(!dict.TryGetValue(m,out var set))dict[m]=set=new System.Collections.Generic.HashSet<string>(StringComparer.Ordinal);
        set.Add(fl);
       }
      }
     }
    }
   }catch{}
   if(!dict.ContainsKey("m42_03_00_00"))dict["m42_03_00_00"]=new System.Collections.Generic.HashSet<string>(StringComparer.Ordinal){"42030632"};
   phaseFlagsByMap=dict;
  }
  return phaseFlagsByMap.TryGetValue(map,out var res)?res:null;
 }
 internal static string PhaseVariantSignature(string map,string[]? openEntranceFlags){
  if(openEntranceFlags==null||openEntranceFlags.Length==0)return "";
  var relevantSet=PhaseFlagsForMap(map);
  if(relevantSet==null||relevantSet.Count==0)return "";
  var positive=openEntranceFlags.Where(f=>!string.IsNullOrWhiteSpace(f)&&!f.StartsWith("!",StringComparison.Ordinal)&&relevantSet.Contains(f)).Distinct(StringComparer.Ordinal).OrderBy(f=>f,StringComparer.Ordinal).ToArray();
  return positive.Length==0?"":string.Join(",",positive);
 }
 internal string PrefetchCooldownKey(string map,bool warmClassic,string[]? openEntranceFlags=null)=>
  $"{workerGeneration}|{map}|{(warmClassic?"classic":"ernav")}|{(warmClassic?PhaseVariantSignature(map,openEntranceFlags):"")}";
 internal bool IsPrefetchOnCooldown(string pfKey,long nowMs){
  if(prefetchedAtMs.TryGetValue(pfKey,out var prev)&&nowMs-prev<PrefetchCooldownMs)return true;
  if(prefetchFailUntilMs.TryGetValue(pfKey,out var failUntil)&&nowMs<failUntil)return true;
  return false;
 }
 internal void RecordPrefetchOutcome(string pfKey,long nowMs,bool preempted,bool failed){
  if(preempted){prefetchedAtMs.Remove(pfKey);prefetchFailUntilMs[pfKey]=nowMs+PrefetchPreemptBackoffMs;}
  else if(failed){prefetchedAtMs.Remove(pfKey);prefetchFailUntilMs[pfKey]=nowMs+PrefetchFailureBackoffMs;}
  else{prefetchedAtMs[pfKey]=nowMs;prefetchFailUntilMs.Remove(pfKey);}
  if(prefetchedAtMs.Count>32){
   foreach(var k in prefetchedAtMs.Where(kv=>nowMs-kv.Value>=PrefetchCooldownMs).Select(kv=>kv.Key).ToArray())prefetchedAtMs.Remove(k);
  }
  if(prefetchFailUntilMs.Count>32){
   foreach(var k in prefetchFailUntilMs.Where(kv=>nowMs>=kv.Value).Select(kv=>kv.Key).ToArray())prefetchFailUntilMs.Remove(k);
  }
 }
 internal static (bool preempted,bool failed) ClassifyPrefetchReply(string st,JsonElement root){
  if(st is "prefetch_preempted" or "prefetch_timeout")return (true,false);
  if(st!="prefetched")return (false,true);
  if(root.TryGetProperty("results",out var resEl)&&resEl.ValueKind==JsonValueKind.Array){
   foreach(var item in resEl.EnumerateArray()){
    if(item.ValueKind!=JsonValueKind.Object)continue;
    if(item.TryGetProperty("classicStatus",out var cs)&&cs.ValueKind==JsonValueKind.String&&cs.GetString() is "error" or "skipped_protected" or "cache_missing")return (false,true);
    if(item.TryGetProperty("warmStatus",out var ws)&&ws.ValueKind==JsonValueKind.String&&ws.GetString()=="error")return (false,true);
    if(item.TryGetProperty("status",out var ist)&&ist.ValueKind==JsonValueKind.String&&ist.GetString() is "error" or "skipped_over_budget" or "evicted_over_budget")return (false,true);
   }
  }
  return (false,false);
 }
 internal string? SelectNextPrefetchMap(string currentMap,string[]? upcomingMaps,long nowMs){
  if(string.IsNullOrEmpty(currentMap)||currentMap.Length!=12||upcomingMaps==null||upcomingMaps.Length==0)return null;
  if(lastPrefetchSentMs>0&&nowMs-lastPrefetchSentMs<PrefetchRateLimitMs)return null;
  foreach(var raw in upcomingMaps){
   var m=(raw??"").Trim();
   if(m.Length!=12||m==currentMap)continue;
   if(IsPrefetchOnCooldown(PrefetchCooldownKey(m,false),nowMs))continue;
   return m;
  }
  return null;
 }
 internal string? SelectNextPrefetchMapOrLocalOverworld(string currentMap,string[]? upcomingMaps,long nowMs){
  var cross=SelectNextPrefetchMap(currentMap,upcomingMaps,nowMs);
  if(cross!=null)return cross;
  if(string.IsNullOrEmpty(currentMap)||currentMap.Length!=12)return null;
  if(!currentMap.StartsWith("m60_",StringComparison.Ordinal)&&!currentMap.StartsWith("m61_",StringComparison.Ordinal))return null;
  if(lastPrefetchSentMs>0&&nowMs-lastPrefetchSentMs<PrefetchRateLimitMs)return null;
  if(IsPrefetchOnCooldown(PrefetchCooldownKey(currentMap,false),nowMs))return null;
  return currentMap;
 }
 internal static bool SkipHeavyClassicPrewarm(string map)=>map is "m20_00_00_00" or "m20_01_00_00" or "m21_00_00_00" or "m21_01_00_00" or "m21_02_00_00" or "m22_00_00_00";
 internal (string map,bool warmClassic)? SelectNextPrefetchTarget(string currentMap,string[]? upcomingMaps,long nowMs,string[]? openEntranceFlags=null){
  var owOrCross=SelectNextPrefetchMapOrLocalOverworld(currentMap,upcomingMaps,nowMs);
  if(owOrCross!=null)return (owOrCross,false);
  if(string.IsNullOrEmpty(currentMap)||currentMap.Length!=12||currentMap[0]!='m')return null;
  if(lastPrefetchSentMs>0&&nowMs-lastPrefetchSentMs<PrefetchRateLimitMs)return null;
  if(currentMap.StartsWith("m60_",StringComparison.Ordinal)||currentMap.StartsWith("m61_",StringComparison.Ordinal)){
   // Ticket 20261215-222623-9e756480: after upcoming dungeon ERNav is warmed while approaching from overworld,
   // also prewarm its Classic fallback graph before entry so first fallback route avoids cold 10-16s build.
   // Ticket #482 (20261218-101529-c967ec18): skip uninterruptible Classic cold-build prewarm for giant ERNav-primary DLC legacy dungeons (m20/m21/m22) so serial route_server never stalls 50s and gets killed.
   if(upcomingMaps!=null){
    foreach(var raw in upcomingMaps){
     var m=(raw??"").Trim();
     if(m.Length!=12||m[0]!='m'||m==currentMap||m.StartsWith("m60_",StringComparison.Ordinal)||m.StartsWith("m61_",StringComparison.Ordinal)||SkipHeavyClassicPrewarm(m))continue;
     if(!IsPrefetchOnCooldown(PrefetchCooldownKey(m,true,openEntranceFlags),nowMs))return (m,true);
    }
   }
   return null;
  }
  if(SkipHeavyClassicPrewarm(currentMap))return null;
  if(IsPrefetchOnCooldown(PrefetchCooldownKey(currentMap,true,openEntranceFlags),nowMs))return null;
  return (currentMap,true);
 }
 public void SchedulePrefetch(string currentMap,string[]? upcomingMaps,string[]? openEntranceFlags=null){
  if(disposed||UiI18n.InSelfTest||RouteChainBuilder.PlaybackActive||string.IsNullOrEmpty(currentMap)||currentMap.Length!=12)return;
  if(Volatile.Read(ref busy)!=0)return;
  var flagsSnapshot=(openEntranceFlags??Array.Empty<string>()).ToArray();
  (string map,bool warmClassic)? selectedPf;long now=Environment.TickCount64;
  lock(gate){
   if(disposed||process==null||process.HasExited||!CanSchedulePrefetchInState(state,waitReason,IsRetryingTimeout,combatPaused))return;
   selectedPf=SelectNextPrefetchTarget(currentMap,upcomingMaps,now,flagsSnapshot);
   if(selectedPf==null)return;
  }
  var targetMap=selectedPf.Value.map;var warmClassic=selectedPf.Value.warmClassic;
  if(Interlocked.CompareExchange(ref busy,1,0)!=0)return;
  Process? worker;string pfId;string pfKey;long dispatchGen;
  lock(gate){
   if(disposed||process==null||process.HasExited||!CanSchedulePrefetchInState(state,waitReason,IsRetryingTimeout,combatPaused)){Interlocked.Exchange(ref busy,0);return;}
   worker=process;
   dispatchGen=workerGeneration;
   pfKey=PrefetchCooldownKey(targetMap,warmClassic,flagsSnapshot);
   pfId=$"__prefetch__:{Interlocked.Increment(ref prefetchSeq)}:{targetMap}";
   activeRequest=pfId;lastCancelledRequest="";
   prefetchedAtMs[pfKey]=now;lastPrefetchSentMs=now;
  }
  var reqJson=JsonSerializer.Serialize(new{id=pfId,op="prefetch",map=targetMap,currentMap,warmClassic,openEntranceFlags=flagsSnapshot,budgetSeconds=35});
  _=Task.Run(async()=>{
   bool preempted=false;bool failed=false;bool pipeBroken=false;
   try{
    if(disposed||worker==null||worker.HasExited){preempted=true;return;}
    await SendWorker(worker,reqJson);
    var timer=Stopwatch.StartNew();
    while(true){
     var remaining=TimeSpan.FromSeconds(50)-timer.Elapsed;if(remaining<=TimeSpan.Zero){pipeBroken=true;preempted=true;break;}
     var reply=await worker.StandardOutput.ReadLineAsync().WaitAsync(remaining);if(reply==null){pipeBroken=true;preempted=true;break;}
     using var frame=JsonDocument.Parse(reply);
     var st=frame.RootElement.TryGetProperty("state",out var stEl)?stEl.GetString()??"":"";
     if(st=="planning")continue;
     var pfRespId=frame.RootElement.TryGetProperty("id",out var idEl)&&idEl.ValueKind==JsonValueKind.String?idEl.GetString():null;
     if(ShouldDrainStaleFrame(pfRespId,pfId,st))continue;
     if(pfRespId!=pfId){pipeBroken=true;preempted=true;break;}
     (preempted,failed)=ClassifyPrefetchReply(st,frame.RootElement);
     break;
    }
   }catch{
    pipeBroken=true;preempted=true;
   }finally{
    if(pipeBroken&&worker!=null){
     lock(gate){
      if(ReferenceEquals(process,worker)){
       try{worker.Kill(entireProcessTree:true);}catch{}
       worker.Dispose();process=null;workerStderr=null;
      }
     }
    }
    lock(gate){
     if(workerGeneration==dispatchGen)RecordPrefetchOutcome(pfKey,Environment.TickCount64,preempted,failed);
     if(activeRequest==pfId){activeRequest="";lastCancelledRequest="";}
    }
    Interlocked.Exchange(ref busy,0);
   }
  });
 }
 int failures;float[]? failedStart;string failedMap="";bool combatPaused;
 readonly NavigationHandoffs handoffs=new();
 RecoveryGrace[] recoveryGraces=Array.Empty<RecoveryGrace>();
 public void SetRecoveryGraces(RecoveryGrace[] value){lock(gate)recoveryGraces=value;}
 public OfflineRoute? Current{get{lock(gate)return route;}}
 public RouteSegment[] ExtraSegments{get{lock(gate)return extraSegments;}}
 public System.Collections.Generic.IReadOnlyList<RouteSegment> ChainedSegments{
  get{
   lock(gate){
    if(route==null)return Array.Empty<RouteSegment>();
    var seg0=RouteChainBuilder.FromRoute(route,primaryTitle,0);
    if(extraSegments.Length==0)return new[]{seg0};
    var list=new RouteSegment[1+extraSegments.Length];
    list[0]=seg0;
    Array.Copy(extraSegments,0,list,1,extraSegments.Length);
    return list;
   }
  }
 }
 public void SetPrimaryTitle(string title){lock(gate)primaryTitle=title??"";}
 public string ChainDebug{get{lock(gate)return chainDebug;}}
 void ResetChainLocked(){extraSegments=Array.Empty<RouteSegment>();lastChainDoneKey="";chainDebug="reset";}
 public void ScheduleLookahead(ChainLookaheadCandidate[]? candidates,WorldLift[] lifts,TraversalLadder[]? ladders,WorldDoor[]? doors,string[]? openEntranceFlags,string[]? suppressedDoorOperations,WorldMovingPassage[]? movingPassages){
  if(disposed||UiI18n.InSelfTest||RouteChainBuilder.PlaybackActive)return;
  if(candidates==null||candidates.Length<2){lock(gate)chainDebug=$"few_cands:{candidates?.Length??0}";return;}
  bool debugOrder=RouteChainBuilder.OrderDebugMode;
  OfflineRoute? primary;string curKey,curState,curWait;bool paused;long gen;string doneKey;
  lock(gate){
   primary=route;curKey=key;curState=state;curWait=waitReason;paused=combatPaused;gen=workerGeneration;doneKey=lastChainDoneKey;
   if(primary==null||primary.points is not {Length:>=2}){chainDebug="no_primary";return;}
   if(primary.goalId!=candidates[0].target.id){chainDebug=$"goal_mismatch:{primary.goalId}!={candidates[0].target.id}";return;}
   if(curState!="ready"||(curWait.Length>0&&!debugOrder)||paused||process==null||process.HasExited){chainDebug=$"skip:{curState}|w={curWait.Length}|p={paused}|proc={process!=null&&!process.HasExited}";return;}
  }
  int maxSegs=RouteChainBuilder.MaxSegmentsFor(debugOrder);
  int maxPts=RouteChainBuilder.MaxTotalPointsFor(debugOrder);
  int maxActs=RouteChainBuilder.MaxTotalActionsFor(debugOrder);
  double maxDist=RouteChainBuilder.MaxTotalDistanceMFor(debugOrder);
  var cKey=curKey+$"|rev:{primary.revision}|dbg:{(debugOrder?1:0)}|"+string.Join(",",candidates.Take(maxSegs).Select(c=>c.target.id));
  if(cKey==doneKey)return;
  double baseDist=RouteChainBuilder.PolylineLengthM(primary.points);
  int basePts=primary.points.Length;
  int baseActs=primary.actions?.Length??0;
  if(basePts>=maxPts||baseDist>=maxDist||baseActs>=maxActs){
   lock(gate){if(key==curKey){lastChainDoneKey=cKey;chainDebug=$"primary_cap:pts={basePts},d={baseDist:F0},a={baseActs}";}}
   return;
  }
  if(Interlocked.CompareExchange(ref busy,1,0)!=0){lock(gate)chainDebug=$"busy:{activeRequest}";return;}
  var reqTargets=candidates.Take(maxSegs).ToArray();
  var liftsSnap=lifts.ToArray();
  var laddersSnap=(ladders??Array.Empty<TraversalLadder>()).ToArray();
  var doorsSnap=(doors??Array.Empty<WorldDoor>()).ToArray();
  var flagsSnap=(openEntranceFlags??Array.Empty<string>()).ToArray();
  var suppSnap=(suppressedDoorOperations??Array.Empty<string>()).ToArray();
  var movSnap=(movingPassages??Array.Empty<WorldMovingPassage>()).ToArray();
  RecoveryGrace[] recSnap;lock(gate)recSnap=recoveryGraces;
  var seqId=Interlocked.Increment(ref chainSeq);
  lock(gate)chainDebug=$"running:{seqId}:n={reqTargets.Length}";
  _=Task.Run(async()=>{
   var built=new System.Collections.Generic.List<RouteSegment>(maxSegs-1);
   var totalPts=basePts;var totalActs=baseActs;var totalDist=baseDist;
   var prevMap=primary.map;var prevPos=primary.points[^1];
   bool aborted=false;string reason="ok";
   try{
    for(int i=1;i<reqTargets.Length;i++){
     lock(gate){
      if(disposed||key!=curKey||workerGeneration!=gen||route?.revision!=primary.revision||combatPaused){aborted=true;reason=$"abort_pre_{i}";break;}
     }
     var cand=reqTargets[i];
     if(cand.target.position is not {Length:3}){reason=$"nopos_{i}:{cand.target.id}";break;}
     var (candWorld,_)=WorldPosition(cand.target.map,cand.target.position);
     if(!SameCoordinateFrame(prevMap,candWorld)){reason=$"frame_{i}:{prevMap}->{cand.target.map}({candWorld})";break;}
     if(cand.target.policy is {mode:"instructions_only"}){reason=$"instr_only_{i}";break;}
     var legId=$"__chain__:{seqId}:{i}";
     Process? worker;
     lock(gate){
      worker=process;
      if(worker==null||worker.HasExited||disposed||key!=curKey){aborted=true;reason=$"no_worker_{i}";break;}
      activeRequest=legId;lastCancelledRequest="";
     }
     var reqJson=JsonSerializer.Serialize(new{
      progress=false,liveTarget=false,completedHandoffs=Array.Empty<string>(),
      movingPassages=movSnap,recoveryGraces=recSnap,suppressedDoorOperations=suppSnap,openEntranceFlags=flagsSnap,
      id=legId,goalId=cand.target.id,targetKind=cand.target.kind,
      map=prevMap,start=prevPos,targetMap=cand.target.map,target=cand.target.position,
      continuation=cand.target.continuation,bounds=cand.target.bounds,policy=cand.target.policy,
      transitions=Array.Empty<object>(),blockedTransitions=Array.Empty<OfflineAction>(),
      lifts=liftsSnap,doors=doorsSnap,ladders=laddersSnap,localNavigation=false,
      loadedMaps=Array.Empty<string>(),blocked=Array.Empty<float[]>()
     });
     await SendWorker(worker,reqJson);
     var timer=Stopwatch.StartNew();
     string? reply=null;
     while(true){
      var rem=TimeSpan.FromSeconds(25)-timer.Elapsed;
      if(rem<=TimeSpan.Zero){aborted=true;reason=$"timeout_{i}";break;}
      var line=await worker.StandardOutput.ReadLineAsync().WaitAsync(rem);
      if(line==null){aborted=true;reason=$"eof_{i}";break;}
      using var frame=JsonDocument.Parse(line);
      var fId=frame.RootElement.TryGetProperty("id",out var idEl)&&idEl.ValueKind==JsonValueKind.String?idEl.GetString():null;
      var fSt=frame.RootElement.TryGetProperty("state",out var stEl)&&stEl.ValueKind==JsonValueKind.String?stEl.GetString()??"":"";
      if(ShouldDrainStaleFrame(fId,legId,fSt))continue;
      if(fSt=="planning")continue;
      if(fId!=legId){aborted=true;reason=$"id_mismatch_{i}:{fId}";break;}
      reply=line;break;
     }
     if(aborted||reply==null)break;
     using var doc=JsonDocument.Parse(reply);
     var r=doc.RootElement;
     var st=r.TryGetProperty("state",out var rs)&&rs.ValueKind==JsonValueKind.String?rs.GetString()??"":"";
     if(st!="ready"){if(debugOrder){reason=$"skip_{i}:{st}";continue;}reason=$"leg_{i}_state:{st}";break;}
     var parsed=ParseReady(r,cand.target.id,primary.revision);
     if(parsed.points is not {Length:>=2}||!string.Equals(parsed.map,primary.map,StringComparison.Ordinal)){if(debugOrder){reason=$"skip_{i}_map:{parsed.map}";continue;}reason=$"leg_{i}_map:{parsed.map}!={primary.map}";break;}
     var addLen=RouteChainBuilder.PolylineLengthM(parsed.points);
     var skipFirst=RouteChainBuilder.PointsClose(prevPos,parsed.points[0]);
     var addPts=parsed.points.Length-(skipFirst?1:0);
     var addActs=parsed.actions?.Length??0;
     if(totalPts+addPts>maxPts||totalActs+addActs>maxActs||totalDist+addLen>maxDist){reason=$"cap_{i}:pts={totalPts+addPts},d={totalDist+addLen:F0},a={totalActs+addActs}";break;}
     built.Add(new RouteSegment(i,cand.target.id,cand.title,parsed.map,parsed.target,parsed.points,parsed.actions??Array.Empty<OfflineAction>(),addLen));
     totalPts+=addPts;totalActs+=addActs;totalDist+=addLen;
     prevMap=parsed.map;prevPos=parsed.points[^1];
    }
   }catch(Exception ex){
    aborted=true;reason=$"ex:{ex.GetType().Name}:{ex.Message}";
   }finally{
    lock(gate){
     if(activeRequest.StartsWith($"__chain__:{seqId}:",StringComparison.Ordinal)){activeRequest="";lastCancelledRequest="";}
     if(!disposed&&key==curKey&&workerGeneration==gen&&route?.revision==primary.revision){
      extraSegments=built.ToArray();
      chainDebug=$"done:extras={built.Count}|pts={totalPts}|d={totalDist:F0}m|{reason}";
      if(!aborted)lastChainDoneKey=cKey;
     }else{
      chainDebug=$"discarded:extras={built.Count}|{reason}";
     }
    }
    Interlocked.Exchange(ref busy,0);
   }
  });
 }
 public void Update(WorldTarget[] targets,WorldLift[] lifts,long topologyRevision=0,bool localNavigation=false,TraversalLadder[]? ladders=null,WorldDoor[]? doors=null,string[]? openEntranceFlags=null,string[]? suppressedDoorOperations=null,string context="",WorldMovingPassage[]? movingPassages=null,bool liveTarget=false){
  if(RouteChainBuilder.PlaybackActive)return;
  if(disposed||targets.Length==0){Waiting("");CancelSuperseded();lock(gate){combatPaused=false;route=null;ResetChainLocked();refreshPending=false;key="";if(state!="initializing")State="no_active_target";TravelHint=null;TravelGrace=null;timeoutRetries=0;timeoutRetryAfterMs=0;stability.Reset();}return;}
  var target=targets[0];OfflineRoute? curForKey;lock(gate)curForKey=route;
  var nextKey=context+"|"+JsonSerializer.Serialize(movingPassages??Array.Empty<WorldMovingPassage>())+"|"+handoffs.Revision+"|"+JsonSerializer.Serialize(suppressedDoorOperations??Array.Empty<string>())+"|"+JsonSerializer.Serialize(openEntranceFlags??Array.Empty<string>())+"|defined-links-v1|"+LocalTopologyRevision()+"|"+JsonSerializer.Serialize(doors??Array.Empty<WorldDoor>())+"|"+localNavigation+"|"+topologyRevision+"|"+target.id+"|"+target.kind+"|"+TargetMapKey(target,liveTarget)+"|"+TargetPositionKey(target,curForKey,liveTarget)+"|"+JsonSerializer.Serialize(target.continuation)+"|"+JsonSerializer.Serialize(target.bounds)+"|"+JsonSerializer.Serialize(target.policy);
  lock(gate){if(configurationKey!=nextKey){configurationKey=nextKey;requestEpoch++;}nextKey+="|epoch:"+requestEpoch;if(key!=nextKey){CancelSuperseded();key=nextKey;var keepRoute=CanRetainRouteOnKeyChange(route,target);if(!keepRoute)route=null;ResetChainLocked();refreshPending=keepRoute;if(state!="initializing")State="not_requested";TravelHint=null;TravelGrace=null;lastStart=null;failures=0;failedStart=null;timeoutRetries=0;timeoutRetryAfterMs=0;rejectedActions.Clear();rejectedGround.Clear();groundRejectionOrigin=null;stability.Reset();}if(state=="initializing"){Waiting("");return;}}
  try{
   bool hasNative=false;string nativeMap="";long nativeAgeMs=long.MaxValue;float[]? nativeStart=null;int? nativeHp=null;string? nativeState=null;
   string routeState="";JsonElement status=default;bool hasStatus=false;
   try{
    using var native=JsonDocument.Parse(File.ReadAllText(Path.GetFullPath(Path.Combine(Hud.Root,"../elden-ground-guide/bin-v45/native-status.json"))));
    status=native.RootElement.Clone();hasStatus=true;hasNative=true;
    nativeMap=status.TryGetProperty("map",out var mpEl)&&mpEl.ValueKind==JsonValueKind.String?mpEl.GetString()??"":"";
    if(status.TryGetProperty("atMs",out var amEl)&&amEl.ValueKind==JsonValueKind.Number)nativeAgeMs=DateTimeOffset.UtcNow.ToUnixTimeMilliseconds()-amEl.GetInt64();
    if(status.TryGetProperty("block",out var bkEl)&&bkEl.ValueKind==JsonValueKind.Array)nativeStart=bkEl.EnumerateArray().Select(v=>v.GetSingle()).ToArray();
    if(status.TryGetProperty("hp",out var hpEl0)&&hpEl0.ValueKind==JsonValueKind.Number&&hpEl0.TryGetInt32(out var hpV0))nativeHp=hpV0;
    nativeState=status.TryGetProperty("state",out var stEl0)&&stEl0.ValueKind==JsonValueKind.String?stEl0.GetString():null;
    routeState=status.TryGetProperty("routeState",out var rsEl0)&&rsEl0.ValueKind==JsonValueKind.String?rsEl0.GetString()??"":"";
   }catch{}
   string fbMap;float[]? fbStart;int? fbHp;lock(gate){fbMap=fallbackSampleMap;fbStart=fallbackSamplePos;fbHp=fallbackSampleHp;}
   var resolved=ResolveStartFromNativeOrFallback(hasNative,nativeMap,nativeAgeMs,nativeStart,nativeHp,nativeState,fbMap,fbStart,fbHp,observedMap,observedStart);
   if(!resolved.ok){
    if(resolved.waitReason=="death"){lock(gate){combatPaused=false;sawDeath=true;}Waiting(UiI18n.T("角色死亡或复活加载中，等待重生后重新导航","Waiting for player respawn before replanning"));return;}
    if(resolved.waitReason=="combat"){lock(gate)combatPaused=true;Waiting(UiI18n.T("等待菜单、加载或战斗结束","Paused during menu, loading, or combat"));return;}
    Waiting(UiI18n.T("等待有效地图与位置","Waiting for valid map & position"));return;
   }
   bool usingFallback=!hasNative||nativeMap.Length!=12||nativeAgeMs>2500||nativeState is "disabled" or "menu_or_loading";
   var map=resolved.map;var start=resolved.start!;int? liveHp=resolved.hp;
   if(usingFallback)routeState="";
   lock(gate)combatPaused=false;
   var prevWaitLabel=UiI18n.T("等待上一项寻路请求退出","Waiting for previous route request");
   var pfWaitLabel=UiI18n.T("等待后台预热让出寻路进程","Waiting for background prewarm to yield");
   if((waitReason!=prevWaitLabel&&waitReason!=pfWaitLabel)||Volatile.Read(ref busy)==0)Waiting("");
   bool respawned;lock(gate)respawned=ObserveDeathRespawn(ref sawDeath,liveHp);
   var teleported=observedStart!=null&&Relocated(observedMap,observedStart,map,start);observedMap=map;observedStart=(float[])start.Clone();
   if(teleported||respawned){handoffs.OnTeleport();lock(gate){CancelSuperseded();requestEpoch++;key="";route=null;ResetChainLocked();refreshPending=false;State="not_requested";TravelHint=null;TravelGrace=null;lastStart=null;failures=0;failedStart=null;timeoutRetries=0;timeoutRetryAfterMs=0;rejectedActions.Clear();rejectedGround.Clear();groundRejectionOrigin=null;stability.Reset();}return;}
   if(Current is OfflineRoute staged&&StageArrived(staged,map,start)){lock(gate){CancelSuperseded();requestEpoch++;key="";route=null;ResetChainLocked();refreshPending=false;State="not_requested";TravelHint=null;TravelGrace=null;lastStart=null;timeoutRetries=0;timeoutRetryAfterMs=0;stability.Reset();}return;}
   var beforeHandoff=handoffs.Revision;handoffs.Observe(target.id,context,map,start,suppressRevisionBump:Current!=null);if(beforeHandoff!=handoffs.Revision){lock(gate)key="";return;}
   if(failedMap!=map||failedStart!=null&&Distance(start,failedStart)>8){failures=0;failedStart=null;lock(gate){timeoutRetries=0;timeoutRetryAfterMs=0;}}
   if(failures>=3)return;
   lock(gate){if(groundRejectionOrigin!=null&&Distance(start,groundRejectionOrigin)>15){rejectedGround.Clear();groundRejectionOrigin=null;}}
   var blocked=!usingFallback&&routeState=="offline_path_obstructed";
   if(blocked&&Current is OfflineRoute manualRoute&&status.TryGetProperty("blockedAction",out var manualBlock)&&manualBlock.ValueKind==JsonValueKind.Object&&ManualObstacle(manualRoute.actions,manualBlock.Deserialize<OfflineAction>()!)){State="waiting_for_manual_obstacle";return;}
   if(State=="waiting_for_manual_obstacle"&&!blocked)State="ready";
   if((routeState is "holding_jump_route" or "settling_after_jump" or "repairing_blocked_route" or "following_local_transport")&&Current!=null)return;
   var needsJoin=routeState=="rejoining_checked_route";
   bool forceRefresh;lock(gate)forceRefresh=refreshPending;
   var held=Current;var now=Environment.TickCount64;
   bool retryTimeoutDue=false;
   lock(gate){if(state=="planner_timeout"&&timeoutRetryAfterMs>0){if(now<timeoutRetryAfterMs)return;retryTimeoutDue=true;}}
   if(!forceRefresh&&!retryTimeoutDue&&routeState=="following_collision_checked_path"&&lastStart!=null&&SameCoordinateFrame(lastMap,map)&&Distance(start,lastStart)<100)return;
   if(!forceRefresh&&!retryTimeoutDue&&!stability.ShouldRequest(now,held!=null,lastMap!=""&&MechanismRevision.TopologyScope(lastMap)!=MechanismRevision.TopologyScope(map),blocked,needsJoin,held==null?0:Deviation(start,map,held)))return;
   bool activeIsBg;lock(gate)activeIsBg=activeRequest.StartsWith("__prefetch__:",StringComparison.Ordinal)||activeRequest.StartsWith("__chain__:",StringComparison.Ordinal);
   if(activeIsBg){CancelSuperseded();}
   if(Interlocked.CompareExchange(ref busy,1,0)!=0){if(State is not ("planning" or "initializing"))Waiting(activeIsBg?pfWaitLabel:prevWaitLabel);return;}
   lock(gate){refreshPending=false;if(retryTimeoutDue)timeoutRetryAfterMs=0;}Waiting("");
   stability.Requested(now);requested=DateTime.UtcNow;lastStart=start;lastMap=map;var transitions=!localNavigation&&!usingFallback&&hasStatus&&status.TryGetProperty("traversalLinks",out var t)?t.Clone():JsonSerializer.SerializeToElement(Array.Empty<object>());
   // Player routes can now contain jumps and elevators. Do not flatten them
   // into the legacy walk-only trace cache; existing vetted traces remain usable.
   if(blocked&&hasStatus&&status.TryGetProperty("blockedAction",out var ba)&&ba.ValueKind==JsonValueKind.Object){var rejected=ba.Deserialize<OfflineAction>();if(rejected!=null){lock(gate){if(rejectedActions.Count<128)rejectedActions[ba.GetRawText()]=rejected;}}}
   OfflineAction[] blockedTransitions;lock(gate)blockedTransitions=rejectedActions.Values.ToArray();
   if(blocked&&hasStatus&&(!status.TryGetProperty("blockedAction",out var activeBadAction)||activeBadAction.ValueKind!=JsonValueKind.Object)&&status.TryGetProperty("blockedPoint",out var bp)&&bp.ValueKind==JsonValueKind.Array){var p=bp.Deserialize<float[]>()!;lock(gate){groundRejectionOrigin??=(float[])start.Clone();if(rejectedGround.Count<128)rejectedGround[string.Join(",",p.Select(v=>MathF.Round(v,2)))]=p;}}
   float[][] obstacles;lock(gate)obstacles=rejectedGround.Values.ToArray();
   RecoveryGrace[] recovery;lock(gate)recovery=recoveryGraces;
   var reqWasBlocked=blocked;var reqMap=map;var reqStart=(float[])start.Clone();
   var request=JsonSerializer.Serialize(new{progress=true,liveTarget,completedHandoffs=handoffs.Completed,movingPassages=movingPassages??Array.Empty<WorldMovingPassage>(),recoveryGraces=recovery,suppressedDoorOperations=suppressedDoorOperations??Array.Empty<string>(),openEntranceFlags=openEntranceFlags??Array.Empty<string>(),id=nextKey,goalId=target.id,targetKind=target.kind,map,start,targetMap=target.map,target=target.position,continuation=target.continuation,bounds=target.bounds,policy=target.policy,transitions,blockedTransitions,lifts,doors=doors??Array.Empty<WorldDoor>(),ladders=ladders??Array.Empty<TraversalLadder>(),localNavigation,loadedMaps=!usingFallback&&hasStatus&&status.TryGetProperty("loadedMaps",out var lm)?lm.Clone():JsonSerializer.SerializeToElement(Array.Empty<string>()),blocked=obstacles});
   _=Task.Run(async()=>{
    try{
     lock(gate){if(disposed||key!=nextKey)return;State="planning";planningStage="";activeRequest=nextKey;lastCancelledRequest="";}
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
      var frameId=frame.RootElement.TryGetProperty("id",out var fidEl)&&fidEl.ValueKind==JsonValueKind.String?fidEl.GetString():null;
      var frameState=frame.RootElement.TryGetProperty("state",out var fstEl)&&fstEl.ValueKind==JsonValueKind.String?fstEl.GetString()??"":"";
      // R223 (Ticket 53682998): Drain stale frames from a previously superseded/cancelled request (e.g. same-dungeon teleport chest)
      // instead of throwing InvalidDataException and killing the Python worker + its warm in-memory navmesh cache.
      if(ShouldDrainStaleFrame(frameId,nextKey,frameState))continue;
      if(frame.RootElement.TryGetProperty("stage",out var sgEl)&&sgEl.ValueKind==JsonValueKind.String){lock(gate)planningStage=sgEl.GetString()??"";}
      if(frameState!="planning")break;
      lock(gate){
       var nowPlanMs=Environment.TickCount64;
       if(!disposed&&key==nextKey&&(nowPlanMs-lastPlanningStatusWriteMs>=1000||!lastStatusWriteKey.StartsWith("plan:"+target.id+":"+planningStage,StringComparison.Ordinal))){
        lastPlanningStatusWriteMs=nowPlanMs;
        WriteNavStatusDedup("plan:"+target.id+":"+planningStage+":"+(int)timer.Elapsed.TotalSeconds,JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,goal=target.id,state="planning",stage=planningStage,elapsedSeconds=timer.Elapsed.TotalSeconds}));
       }
      }
     }
     using var doc=JsonDocument.Parse(reply);var r=doc.RootElement;
     if(!r.TryGetProperty("id",out var responseId)||responseId.GetString()!=nextKey)throw new InvalidDataException("Planner response did not match the current request");
     lock(gate){if(disposed||key!=nextKey)return;State=r.GetProperty("state").GetString()??"unknown";planningStage="";if(State=="ready")hasCompletedRoute=true;}
     ManifestDriftWarning=r.TryGetProperty("manifestDrift",out var mdEl)&&mdEl.ValueKind==JsonValueKind.Object&&mdEl.TryGetProperty("notice",out var mnEl)?mnEl.GetString():null;
     if(State=="ready"){failures=0;failedStart=null;lock(gate){timeoutRetries=0;timeoutRetryAfterMs=0;}}
     else if(State=="planner_timeout"){
      failedStart=start;failedMap=map;
      lock(gate){
       if(timeoutRetries<MaxTimeoutRetries){timeoutRetries++;timeoutRetryAfterMs=Environment.TickCount64+TimeoutBackoffMs(timeoutRetries);}
       else{timeoutRetryAfterMs=0;failures=3;}
      }
     }else{
      lock(gate){timeoutRetries=0;timeoutRetryAfterMs=0;}
      failures=State is "navmesh_disconnected" or "endpoint_off_navmesh" or "travel_handoff"?3:failures+1;failedStart=start;failedMap=map;
     }
     if(State=="travel_handoff"){lock(gate){if(!disposed&&key==nextKey){route=null;ResetChainLocked();TravelHint=r.GetProperty("operation").GetString();TravelGrace=r.TryGetProperty("handoffGrace",out var hg)&&hg.ValueKind==JsonValueKind.Object&&hg.TryGetProperty("flag",out var hf)&&hg.TryGetProperty("name",out var hn)&&hf.GetString() is {Length:>0} hflag&&hn.GetString() is {Length:>0} hname?(target.id,hflag,hname):null;}}}
     else if(ShouldClearRouteOnDisconnected(State,reqWasBlocked)){lock(gate){if(!disposed&&key==nextKey){route=null;ResetChainLocked();TravelHint=null;TravelGrace=null;}}}
     if(State=="ready"){TravelHint=null;TravelGrace=null;
      var next=ParseReady(r,target.id,Interlocked.Increment(ref revision));
      lock(gate){if(!disposed&&key==nextKey&&!RouteStability.ShouldKeepCommittedRoute(route,next,observedMap.Length==12?observedMap:reqMap,observedStart??reqStart,reqWasBlocked))route=next;}
     }
     // A failed alternative must not withdraw the current, locally clipped route.
     lock(gate){
      if(!disposed&&key==nextKey){
       var resultRaw=r.GetRawText();
       var dedupKey=$"done:{target.id}:{State}:{blockedTransitions.Length}:{obstacles.Length}:{resultRaw}";
       WriteNavStatusDedup(dedupKey,JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,goal=target.id,state=State,rejectedActions=blockedTransitions.Length,rejectedGround=obstacles.Length,result=r.Clone()}));
      }
     }
     try{File.Delete(Path.Combine(Hud.Root,"offline-navigation-error.txt"));}catch{}
    }catch(Exception ex){lock(gate){if(key==nextKey){State="planner_error";failures++;failedStart=start;failedMap=map;}}try{process?.Kill(entireProcessTree:true);}catch{}
     var detail=ex.Message;try{if(workerStderr!=null){var stderr=await workerStderr.WaitAsync(TimeSpan.FromSeconds(2));if(!string.IsNullOrWhiteSpace(stderr))detail+="\n"+stderr;}}catch{}
     try{lock(gate){if(key==nextKey){File.WriteAllText(Path.Combine(Hud.Root,"offline-navigation-error.txt"),detail);File.WriteAllText(Path.Combine(Hud.Root,"offline-navigation-status.json"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,goal=target.id,state=State,error=detail}));}}}catch{}process?.Dispose();process=null;workerStderr=null;
    }
    finally{lock(gate){activeRequest="";lastCancelledRequest="";}Interlocked.Exchange(ref busy,0);}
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
  var dmgExpected=(r.TryGetProperty("damageExpected",out var dmgEl)&&dmgEl.ValueKind==JsonValueKind.True)||actions.Any(a=>a.damageExpected);
  return new(goal,map,target!,points,revision,searchMs,actions,r.TryGetProperty("operation",out var op)?op.GetString():null,arrival,eng,reg,geometry,dmgExpected);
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
  if(!SameCoordinateFrame(world,route.map))return float.PositiveInfinity;var best=float.PositiveInfinity;
  for(int i=1;i<route.points.Length;i++){var a=route.points[i-1];var b=route.points[i];
   if(Math.Abs(b[1]-a[1])>.7f||route.actions.Any(x=>Distance(x.from,a)<.1f&&Distance(x.to,b)<.1f)){best=Math.Min(best,Math.Min(Distance(p,a),Distance(p,b)));continue;}
   float len=0,dot=0;for(int j=0;j<3;j++){len+=(b[j]-a[j])*(b[j]-a[j]);dot+=(p[j]-a[j])*(b[j]-a[j]);}var t=len<.001f?0:Math.Clamp(dot/len,0,1);var q=Enumerable.Range(0,3).Select(j=>a[j]+(b[j]-a[j])*t).ToArray();best=Math.Min(best,Distance(p,q));
  }return best;
 }
 static float Distance(float[] a,float[] b)=>MathF.Sqrt(a.Zip(b,(x,y)=>(x-y)*(x-y)).Sum());
 internal static bool CanRetainRouteOnKeyChange(OfflineRoute? current,WorldTarget nextTarget)=>current!=null&&current.goalId==nextTarget.id&&SameCoordinateFrame(current.map,WorldPosition(nextTarget.map,nextTarget.position).Item1);
 internal static string TargetMapKey(WorldTarget target,bool liveTarget)=>liveTarget?WorldPosition(target.map,target.position).Item1:target.map;
 internal static string TargetPositionKey(WorldTarget target,OfflineRoute? current,bool liveTarget){
  if(liveTarget){
   var (tw,tp)=WorldPosition(target.map,target.position);
   if(current!=null&&current.goalId==target.id&&SameCoordinateFrame(tw,current.map)&&Distance(tp,current.target)<5.0f)return string.Join(",",current.target);
   return string.Join(",",tp);
  }
  return string.Join(",",target.position);
 }
 internal static (string,float[]) WorldPosition(string map,float[] p){var q=(float[])p.Clone();if(map.StartsWith("m60_")||map.StartsWith("m61_")){var v=map[1..].Split('_').Select(int.Parse).ToArray();var scale=1<<(v[3]>=16?v[3]&15:v[3]);q[0]+=(v[1]+.5f)*scale*256-128;q[2]+=(v[2]+.5f)*scale*256-128;return(map[..3]+"_00_00_00",q);}return(map,q);}
 internal static bool StageArrived(OfflineRoute route,string map,float[] point){var p=WorldPosition(map,point);return route.stageArrival is {Length:3}&&SameCoordinateFrame(p.Item1,route.map)&&Distance(p.Item2,route.stageArrival)<2.5f;}
 internal static bool Relocated(string fromMap,float[] from,string toMap,float[] to){
  var a=WorldPosition(fromMap,from);var b=WorldPosition(toMap,to);return !SameCoordinateFrame(a.Item1,b.Item1)||Distance(a.Item2,b.Item2)>80;
 }
 internal static bool ManualObstacle(OfflineAction[] actions,OfflineAction blocked)=>actions.Any(a=>a.interaction=="break_prop"&&!string.IsNullOrWhiteSpace(a.instruction)&&a.kind==blocked.kind&&Distance(a.from,blocked.from)<.05f&&Distance(a.to,blocked.to)<.05f);
 internal static bool ShouldClearRouteOnDisconnected(string state,bool reqWasBlocked)=>state=="navmesh_disconnected"&&!reqWasBlocked;
 public static void Tests(){
  using(var timer=new OfflineNavigator()){timer.Waiting("等待位置");timer.waitSince=Environment.TickCount64-8000;timer.Waiting("等待位置");if(timer.WaitSeconds<7.9)throw new Exception("Repeated waiting frames reset elapsed time");timer.Waiting("等待加载");if(timer.WaitSeconds>1)throw new Exception("New waiting phase kept old elapsed time");timer.stateSince=Environment.TickCount64-9000;timer.State="not_requested";if(timer.StateSeconds<8.9)throw new Exception("Repeated state reset elapsed time");timer.State="planning";if(timer.StateSeconds>1)throw new Exception("New state kept old elapsed time");}
  if(Relocated("m60_42_38_00",new[]{127f,0f,0f},"m60_43_38_00",new[]{-127f,0f,0f})||!Relocated("m60_42_38_00",new[]{0f,0f,0f},"m60_43_38_00",new[]{0f,0f,0f})||!Relocated("m14_00_00_00",new[]{0f,0f,0f},"m60_42_38_00",new[]{0f,0f,0f}))throw new Exception("Request relocation confused a streamed tile boundary with teleportation");
  // Ticket 05dbc7a2: walking across Siofra/Nokron shared coordinate frame (m12_07_00_00 <-> m12_02_00_00) must NOT reset active route
  if(Relocated("m12_07_00_00",new[]{943.8f,-843.0f,1341.8f},"m12_02_00_00",new[]{945.2f,-844.0f,1330.0f})||!Relocated("m12_07_00_00",new[]{943.8f,-843.0f,1341.8f},"m12_02_00_00",new[]{1368.0f,-775.0f,1261.0f})||!Relocated("m12_07_00_00",new[]{0f,0f,0f},"m14_00_00_00",new[]{0f,0f,0f}))throw new Exception("Shared Siofra/Nokron frame boundary falsely triggered teleportation reset");
  var siofraRoute=new OfflineRoute("river.beast-liver","m12_07_00_00",new[]{945f,-843.2f,1330f},new[]{new[]{943f,-843f,1341f},new[]{945f,-843.2f,1330f}},1,0,Array.Empty<OfflineAction>());
  if(Deviation(new[]{944f,-843.1f,1335.5f},"m12_02_00_00",siofraRoute)>0.5f||!CanRetainRouteOnKeyChange(siofraRoute,new WorldTarget("river.beast-liver","m12_02_00_00",new[]{945f,-843.2f,1330f},"item")))throw new Exception("Shared Siofra/Nokron frame route deviation or retention failed");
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
  // Ticket 20261223-174345-d08631d2: clear stale route on genuine navmesh_disconnected so ShowDisconnectedGrace prompts warp back to nearest grace
  if(!ShouldClearRouteOnDisconnected("navmesh_disconnected",false)||ShouldClearRouteOnDisconnected("navmesh_disconnected",true)||ShouldClearRouteOnDisconnected("planner_timeout",false))throw new Exception("Disconnected stale route clearing predicate mismatch");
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
   // Layer 3 (tickets 5293646a & b28ba177): a warm replan >3s without a real cold-init stage must NOT falsely claim first-time map init
   initCheck.requested=DateTime.UtcNow.AddSeconds(-8);initCheck.planningStage="";
   if(initCheck.IsColdInitializing)throw new Exception("Long warm replan without cold stage must not falsely report cold initializing");
   initCheck.planningStage="loading_dungeon_cache";
   if(!initCheck.IsColdInitializing)throw new Exception("Cold dungeon cache build must report cold initializing");
   initCheck.planningStage="";
   if(initCheck.IsColdInitializing)throw new Exception("Stage transition back to empty must return to warm planning");
  }
  // R212 (Ticket 04eafb55): planner_timeout bounded exponential backoff retry (2s -> 4s -> 8s, max 3)
  if(TimeoutBackoffMs(1)!=2000||TimeoutBackoffMs(2)!=4000||TimeoutBackoffMs(3)!=8000)throw new Exception("Timeout backoff schedule mismatch");
  using(var retryCheck=new OfflineNavigator()){
   retryCheck.State="planner_timeout";retryCheck.timeoutRetries=1;retryCheck.timeoutRetryAfterMs=Environment.TickCount64+2000;
   if(!retryCheck.IsRetryingTimeout||retryCheck.TimeoutRetryAttempt!=1)throw new Exception("Timeout retry state not reported");
   retryCheck.State="planning";retryCheck.timeoutRetryAfterMs=0;
   if(!retryCheck.IsRetryingTimeout)throw new Exception("In-flight timeout retry must stay in retrying state");
   retryCheck.State="ready";retryCheck.timeoutRetries=0;
   if(retryCheck.IsRetryingTimeout)throw new Exception("Ready state must clear timeout retry state");
  }
  // R212 (Ticket 9b0c4e0c): prefetch map selection dedup, same-map skip, cooldown, rate-limit
  using(var pfCheck=new OfflineNavigator()){
   long t0=100_000;
   if(pfCheck.SelectNextPrefetchMap("m60_33_46_00",new[]{"m60_33_46_00","m12_02_00_00","m14_00_00_00"},t0)!="m12_02_00_00")throw new Exception("Prefetch failed to pick first cross-map candidate");
   pfCheck.RecordPrefetchOutcome(pfCheck.PrefetchCooldownKey("m12_02_00_00",false),t0,false,false);pfCheck.lastPrefetchSentMs=t0;
   if(pfCheck.SelectNextPrefetchMap("m60_33_46_00",new[]{"m12_02_00_00","m14_00_00_00"},t0+1000)!=null)throw new Exception("Prefetch rate-limit failed");
   if(pfCheck.SelectNextPrefetchMap("m60_33_46_00",new[]{"m12_02_00_00","m14_00_00_00"},t0+PrefetchRateLimitMs+100)!="m14_00_00_00")throw new Exception("Prefetch cooldown dedup failed");
   if(pfCheck.SelectNextPrefetchMap("m60_33_46_00",new[]{"m12_02_00_00"},t0+PrefetchCooldownMs+100)!="m12_02_00_00")throw new Exception("Prefetch cooldown expiry failed");
   // R212r2: prefetch must never steal the worker during planner_timeout backoff, post-teleport not_requested, or waiting states
   if(!CanSchedulePrefetchInState("ready","",false)||!CanSchedulePrefetchInState("travel_handoff","",false))throw new Exception("Prefetch must be allowed in ready/travel_handoff");
   if(CanSchedulePrefetchInState("planner_timeout","",true)||CanSchedulePrefetchInState("planner_timeout","",false)||CanSchedulePrefetchInState("not_requested","",false)||CanSchedulePrefetchInState("planning","",false)||CanSchedulePrefetchInState("initializing","",false)||CanSchedulePrefetchInState("ready","等待菜单",false))throw new Exception("Prefetch must be blocked outside ready/travel_handoff or while retrying/waiting");
   // v0.2.31 (Ticket #515): allow background prefetch during boss/combat pause (route_server idle), still blocked on planning/timeout/initializing
   if(!CanSchedulePrefetchInState("ready","等待菜单、加载或战斗结束",false,true)||!CanSchedulePrefetchInState("not_requested","等待菜单、加载或战斗结束",false,true)||CanSchedulePrefetchInState("planning","等待菜单、加载或战斗结束",false,true)||CanSchedulePrefetchInState("planner_timeout","等待菜单、加载或战斗结束",true,true))throw new Exception("v0.2.31 #515 combat-pause prefetch gate mismatch");
   // R213 (Ticket 6ff27eb5): overworld current-tile 3x3 neighborhood warmup when no cross-map prefetch is pending, subject to cooldown
   if(pfCheck.SelectNextPrefetchMapOrLocalOverworld("m60_35_50_00",Array.Empty<string>(),t0+PrefetchCooldownMs+200)!="m60_35_50_00")throw new Exception("Local overworld 3x3 prefetch fallback failed");
   pfCheck.RecordPrefetchOutcome(pfCheck.PrefetchCooldownKey("m60_35_50_00",false),t0+PrefetchCooldownMs+200,false,false);pfCheck.lastPrefetchSentMs=t0+PrefetchCooldownMs+200;
   if(pfCheck.SelectNextPrefetchMapOrLocalOverworld("m60_35_50_00",Array.Empty<string>(),t0+PrefetchCooldownMs+PrefetchRateLimitMs+500)!=null)throw new Exception("Local overworld 3x3 prefetch cooldown failed");
   if(pfCheck.SelectNextPrefetchMapOrLocalOverworld("m14_00_00_00",Array.Empty<string>(),t0+PrefetchCooldownMs*3)!=null)throw new Exception("Dungeon map should not trigger local overworld 3x3 prefetch");
   // Codex P1-06: cross-map m14 (warmClassic=false) at t=t1 MUST NOT suppress local dungeon m14 (warmClassic=true) 4s later!
   long t1=t0+PrefetchCooldownMs*3;
   var crossM14=pfCheck.SelectNextPrefetchTarget("m60_33_46_00",new[]{"m14_00_00_00"},t1);
   if(crossM14==null||crossM14.Value.map!="m14_00_00_00"||crossM14.Value.warmClassic)throw new Exception("Cross-map m14 prefetch must select warmClassic=false");
   pfCheck.RecordPrefetchOutcome(pfCheck.PrefetchCooldownKey("m14_00_00_00",false),t1,false,false);pfCheck.lastPrefetchSentMs=t1;
   // Ticket 9e756480: after local OW + upcoming dungeon ERNav are warm, prewarm upcoming dungeon Classic while still in OW
   pfCheck.RecordPrefetchOutcome(pfCheck.PrefetchCooldownKey("m60_33_46_00",false),t1,false,false);
   var crossM14Classic=pfCheck.SelectNextPrefetchTarget("m60_33_46_00",new[]{"m14_00_00_00"},t1+4000);
   if(crossM14Classic==null||crossM14Classic.Value.map!="m14_00_00_00"||!crossM14Classic.Value.warmClassic)throw new Exception("Upcoming dungeon classic prewarm from overworld did not fire");
   var localM14=pfCheck.SelectNextPrefetchTarget("m14_00_00_00",Array.Empty<string>(),t1+4000);
   if(localM14==null||localM14.Value.map!="m14_00_00_00"||!localM14.Value.warmClassic)throw new Exception("Local dungeon m14 warmup with warmClassic=true suppressed by prior cross-map ERNav prefetch");
   pfCheck.RecordPrefetchOutcome(pfCheck.PrefetchCooldownKey("m14_00_00_00",true),t1+4000,false,false);pfCheck.lastPrefetchSentMs=t1+4000;
   if(pfCheck.SelectNextPrefetchTarget("m14_00_00_00",Array.Empty<string>(),t1+4000+PrefetchRateLimitMs+500)!=null)throw new Exception("Local dungeon warmup cooldown dedup failed");
   // Codex P1-03 & P1-06 & P2-R4: relevant phase flag change (m42_03 42030632) triggers fresh warmup while unrelated flag (370) stays on cooldown
   long t2=t1+PrefetchCooldownMs*2;
   pfCheck.RecordPrefetchOutcome(pfCheck.PrefetchCooldownKey("m42_03_00_00",true,Array.Empty<string>()),t2,false,false);pfCheck.lastPrefetchSentMs=t2;
   if(pfCheck.SelectNextPrefetchTarget("m42_03_00_00",Array.Empty<string>(),t2+4000,Array.Empty<string>())!=null)throw new Exception("Unchanged phase variant should stay on cooldown");
   if(pfCheck.SelectNextPrefetchTarget("m42_03_00_00",Array.Empty<string>(),t2+4000,new[]{"370"})!=null)throw new Exception("Unrelated flag must not trigger m42_03 re-warm");
   var phaseM42=pfCheck.SelectNextPrefetchTarget("m42_03_00_00",Array.Empty<string>(),t2+4000,new[]{"42030632"});
   if(phaseM42==null||phaseM42.Value.map!="m42_03_00_00"||!phaseM42.Value.warmClassic)throw new Exception("Phase variant change (42030632) failed to schedule fresh classic warmup");
   // Codex P1-06 & P2-R4: classic failure/cache_missing applies short 15s backoff, and worker restart clears unexpired 4s success + failure records
   var failKey=pfCheck.PrefetchCooldownKey("m42_03_00_00",true,new[]{"42030632"});
   foreach(var badSt in new[]{"error","cache_missing","skipped_protected"}){
    using var errDoc=JsonDocument.Parse($"{{\"state\":\"prefetched\",\"results\":[{{\"map\":\"m42_03_00_00\",\"status\":\"already_cached\",\"classicStatus\":\"{badSt}\"}}]}}");
    var (pr,fl)=ClassifyPrefetchReply("prefetched",errDoc.RootElement);
    if(pr||!fl)throw new Exception("ClassifyPrefetchReply missed classicStatus="+badSt);
   }
   pfCheck.RecordPrefetchOutcome(failKey,t2+4000,false,true);pfCheck.lastPrefetchSentMs=t2+4000;
   if(pfCheck.SelectNextPrefetchTarget("m42_03_00_00",Array.Empty<string>(),t2+4000+PrefetchFailureBackoffMs-1,new[]{"42030632"})!=null)throw new Exception("Prefetch failure short backoff not enforced at 14999ms");
   if(pfCheck.SelectNextPrefetchTarget("m42_03_00_00",Array.Empty<string>(),t2+4000+PrefetchFailureBackoffMs,new[]{"42030632"})==null)throw new Exception("Prefetch failure short backoff did not expire at 15000ms");
   long t3=t2+40_000;
   pfCheck.RecordPrefetchOutcome(pfCheck.PrefetchCooldownKey("m14_00_00_00",true,Array.Empty<string>()),t3,false,false);
   pfCheck.RecordPrefetchOutcome(pfCheck.PrefetchCooldownKey("m42_03_00_00",true,new[]{"42030632"}),t3,false,true);
   pfCheck.lastPrefetchSentMs=t3;
   if(pfCheck.SelectNextPrefetchTarget("m14_00_00_00",Array.Empty<string>(),t3+4000)!=null||pfCheck.SelectNextPrefetchTarget("m42_03_00_00",Array.Empty<string>(),t3+4000,new[]{"42030632"})!=null)throw new Exception("Unexpired 4s cooldown/backoff should block before worker restart");
   pfCheck.OnWorkerRestarted();
   if(pfCheck.SelectNextPrefetchTarget("m14_00_00_00",Array.Empty<string>(),t3+4000)==null||pfCheck.SelectNextPrefetchTarget("m42_03_00_00",Array.Empty<string>(),t3+4000,new[]{"42030632"})==null)throw new Exception("Worker restart did not clear unexpired 4s cooldown/backoff");
   // Ticket #482 (20261218-101529-c967ec18): giant ERNav-primary DLC legacy dungeons (m20/m21/m22) must never schedule Classic warmClassic=true prewarm, while still allowing fast ERNav cross-map prefetch (warmClassic=false).
   var crossM21=pfCheck.SelectNextPrefetchTarget("m61_48_46_00",new[]{"m21_00_00_00"},t3+8000);
   if(crossM21==null||crossM21.Value.map!="m21_00_00_00"||crossM21.Value.warmClassic)throw new Exception("Cross-map m21 ERNav prefetch (warmClassic=false) must still fire");
   pfCheck.RecordPrefetchOutcome(pfCheck.PrefetchCooldownKey("m21_00_00_00",false),t3+8000,false,false);
   pfCheck.RecordPrefetchOutcome(pfCheck.PrefetchCooldownKey("m61_48_46_00",false),t3+8000,false,false);
   pfCheck.lastPrefetchSentMs=t3+8000;
   if(pfCheck.SelectNextPrefetchTarget("m61_48_46_00",new[]{"m21_00_00_00"},t3+12000)!=null)throw new Exception("m21 must not schedule Classic prewarm from overworld");
   if(pfCheck.SelectNextPrefetchTarget("m21_00_00_00",Array.Empty<string>(),t3+12000)!=null||pfCheck.SelectNextPrefetchTarget("m21_01_00_00",Array.Empty<string>(),t3+12000)!=null)throw new Exception("m21 local dungeon must not schedule Classic prewarm");
   // Ticket #576: preempted prefetch applies short backoff (20s) to avoid thrashing on rapid consecutive pickups
   long t4=t3+50_000;
   var preemptKey=pfCheck.PrefetchCooldownKey("m12_02_00_00",false);
   pfCheck.RecordPrefetchOutcome(preemptKey,t4,true,false);pfCheck.lastPrefetchSentMs=t4;
   if(pfCheck.SelectNextPrefetchMap("m60_33_47_00",new[]{"m12_02_00_00"},t4+PrefetchPreemptBackoffMs-1)!=null)throw new Exception("Ticket #576 preempted prefetch backoff not enforced before 20s");
   if(pfCheck.SelectNextPrefetchMap("m60_33_47_00",new[]{"m12_02_00_00"},t4+PrefetchPreemptBackoffMs)!="m12_02_00_00")throw new Exception("Ticket #576 preempted prefetch backoff did not expire at 20s");
  }
  // R213 (Ticket 3ce07b27): explicit death -> respawn transition resets navigation state even for same-map short-distance deaths
  bool deathLatch=false;
  if(ObserveDeathRespawn(ref deathLatch,2100)||deathLatch)throw new Exception("Alive frame falsely triggered respawn");
  if(ObserveDeathRespawn(ref deathLatch,0)||!deathLatch)throw new Exception("Zero HP did not latch sawDeath");
  if(ObserveDeathRespawn(ref deathLatch,null)||!deathLatch)throw new Exception("Missing HP cleared sawDeath latch");
  if(!ObserveDeathRespawn(ref deathLatch,2100)||deathLatch)throw new Exception("First alive frame after death did not fire respawn reset");
  if(ObserveDeathRespawn(ref deathLatch,2100)||deathLatch)throw new Exception("Second alive frame re-fired respawn reset");
  // R215 (QA-0222 P0-3): damageExpected consumption (top-level & per-action) and bilingual HUD warning banner
  using var safeDoc=JsonDocument.Parse("{\"state\":\"ready\",\"map\":\"m60_00_00_00\",\"target\":[1,0,0],\"points\":[[0,0,0],[1,0,0]],\"searchMs\":1.0,\"actions\":[]}");
  var safeParsed=ParseReady(safeDoc.RootElement,"safe",10);
  if(safeParsed.HasDamageExpected||DamageExpectedBannerText(safeParsed,false)!=null||DamageExpectedBannerText(safeParsed,true)!=null)throw new Exception("Safe route must not trigger damageExpected warning");
  using var topDmgDoc=JsonDocument.Parse("{\"state\":\"ready\",\"map\":\"m60_00_00_00\",\"target\":[1,0,0],\"points\":[[0,0,0],[1,0,0]],\"searchMs\":1.0,\"actions\":[],\"damageExpected\":true,\"operation\":\"沿悬崖逐级跳落，注意血量\"}");
  var topDmgParsed=ParseReady(topDmgDoc.RootElement,"dmg_top",11);
  if(!topDmgParsed.HasDamageExpected||!(DamageExpectedBannerText(topDmgParsed,false)?.Contains("掉血")??false)||!(DamageExpectedBannerText(topDmgParsed,false)?.Contains("沿悬崖逐级跳落")??false)||!(DamageExpectedBannerText(topDmgParsed,true)?.Contains("Fall damage")??false))throw new Exception("Top-level damageExpected warning failed");
  using var actDmgDoc=JsonDocument.Parse("{\"state\":\"ready\",\"map\":\"m60_00_00_00\",\"target\":[1,0,0],\"points\":[[0,0,0],[1,0,0]],\"searchMs\":1.0,\"actions\":[{\"from\":[0,15,0],\"to\":[1,2,0],\"kind\":\"drop_move\",\"damageExpected\":true,\"instruction\":\"首部落差约13.6米\"}]}");
  var actDmgParsed=ParseReady(actDmgDoc.RootElement,"dmg_act",12);
  if(!actDmgParsed.HasDamageExpected||!actDmgParsed.actions[0].damageExpected||!(DamageExpectedBannerText(actDmgParsed,false)?.Contains("首部落差约13.6米")??false)||!(DamageExpectedBannerText(actDmgParsed,true)?.Contains("Fall damage")??false))throw new Exception("Action-level damageExpected warning failed");
  if(!ShouldShowDamageExpected(true,false,false,"ready")||!ShouldShowDamageExpected(true,false,false,"planning")||ShouldShowDamageExpected(false,false,false,"ready")||ShouldShowDamageExpected(true,true,false,"ready")||ShouldShowDamageExpected(true,false,true,"ready")||ShouldShowDamageExpected(true,false,false,"travel_handoff")||ShouldShowDamageExpected(true,false,false,"no_active_target"))throw new Exception("ShouldShowDamageExpected gate logic failed");
  // R223 (Ticket 53682998): Drain stale frames from previously superseded/cancelled requests without killing the warm worker
  if(!ShouldDrainStaleFrame("req-old","req-new","superseded")||!ShouldDrainStaleFrame("req-old","req-new","ready")||!ShouldDrainStaleFrame("req-old","req-new","planning")||!ShouldDrainStaleFrame(null,"req-new","superseded")||ShouldDrainStaleFrame("req-new","req-new","ready")||ShouldDrainStaleFrame("req-new","req-new","planning")||ShouldDrainStaleFrame(null,"req-new","ready"))throw new Exception("ShouldDrainStaleFrame contract failed");
  // R225r3 (Ticket 01268c71): Moving liveTarget hysteresis uses world-space coordinates consistently across null/non-null routes and tile seams
  var liveInit=new WorldTarget("goal","m60_42_38_00",new[]{10f,0f,0f},"enemy");  // world 10762 == r.target (0m)
  var liveSmall=new WorldTarget("goal","m60_42_38_00",new[]{12f,0f,0f},"enemy"); // world 10764 vs current 10762 (2m)
  var liveBig=new WorldTarget("goal","m60_42_38_00",new[]{20f,0f,0f},"enemy");   // world 10772 vs current 10762 (10m)
  var seamA=new WorldTarget("goal","m60_42_38_00",new[]{127.9f,0f,0f},"enemy");  // world [10879.9, 0, 9728]
  var seamB=new WorldTarget("goal","m60_43_38_00",new[]{-127.9f,0f,0f},"enemy"); // world [10880.1, 0, 9728] (0.2m across tile boundary)
  var seamRoute=r with{target=WorldPosition(seamA.map,seamA.position).Item2};
  if(TargetPositionKey(liveInit,null,true)!=TargetPositionKey(liveInit,r,true))throw new Exception("LiveTarget key changed frame on route arrival");
  if(TargetPositionKey(liveSmall,r,true)!=string.Join(",",r.target)||TargetPositionKey(liveBig,r,true)!=string.Join(",",WorldPosition(liveBig.map,liveBig.position).Item2)||TargetPositionKey(liveSmall,r,false)!=string.Join(",",liveSmall.position))throw new Exception("LiveTarget key hysteresis failed");
  if(TargetMapKey(seamA,true)!=TargetMapKey(seamB,true)||TargetPositionKey(seamA,seamRoute,true)!=TargetPositionKey(seamB,seamRoute,true))throw new Exception("LiveTarget key broke across overworld tile seam");
  // R226 Perf: status-write deduplication + BelowNormal worker priority helper
  var dedupState="";
  if(!ShouldWriteStatusPayload(ref dedupState,"k1")||dedupState!="k1"||ShouldWriteStatusPayload(ref dedupState,"k1")||!ShouldWriteStatusPayload(ref dedupState,"k2")||dedupState!="k2")throw new Exception("ShouldWriteStatusPayload dedup contract failed");
  if(HudUiPerf.ApplyBelowNormalPriority(null))throw new Exception("ApplyBelowNormalPriority(null) should return false");
  // Background / World-Map fallback pose resolution (fixes alt-tab inability to generate routes)
  var fbOk=ResolveStartFromNativeOrFallback(true,"",50,new[]{0f,0f,0f},0,"disabled","m60_49_54_00",new[]{-98f,1321f,-4f},1500,"",null);
  if(!fbOk.ok||fbOk.map!="m60_49_54_00"||fbOk.hp!=1500)throw new Exception("Disabled native-status must fall back to MemoryProbe pose");
  var fbMenu=ResolveStartFromNativeOrFallback(true,"m60_49_54_00",50,new[]{1f,2f,3f},1500,"menu_or_loading","m60_49_54_00",new[]{-98f,1321f,-4f},1500,"",null);
  if(!fbMenu.ok||fbMenu.start![0]!=-98f)throw new Exception("menu_or_loading must fall back to MemoryProbe pose");
  var fbDead=ResolveStartFromNativeOrFallback(true,"m60_49_54_00",50,new[]{1f,2f,3f},0,"ready","m60_49_54_00",new[]{-98f,1321f,-4f},1500,"",null);
  if(fbDead.ok||fbDead.waitReason!="death")throw new Exception("Zero HP must still pause as death");
  var fbCombat=ResolveStartFromNativeOrFallback(true,"m60_49_54_00",50,new[]{1f,2f,3f},1500,"combat_hidden","m60_49_54_00",new[]{-98f,1321f,-4f},1500,"",null);
  if(fbCombat.ok||fbCombat.waitReason!="combat")throw new Exception("combat_hidden must still pause");
  var fbLive=ResolveStartFromNativeOrFallback(true,"m60_49_54_00",50,new[]{5f,6f,7f},1500,"ready","m60_49_54_00",new[]{-98f,1321f,-4f},1500,"",null);
  if(!fbLive.ok||fbLive.start![0]!=5f)throw new Exception("Fresh active native-status must remain primary");
 }
 internal static bool ShouldDrainStaleFrame(string? frameId,string expectedId,string frameState)=>(!string.IsNullOrEmpty(frameId)&&frameId!=expectedId)||(string.IsNullOrEmpty(frameId)&&frameState=="superseded");
 public void Dispose(){disposed=true;try{process?.Kill(entireProcessTree:true);}catch{}process?.Dispose();}
}



