using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Pipes;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace GuideTestHud;
sealed record WorldTargetSource(string stepId,string flag,string map,float[] position,string kind,string sourceId);
sealed record WorldTargetLibrary(int schemaVersion,string exeHash,List<WorldTargetSource> targets,List<string> unsupportedSteps);
sealed record WorldMarkerSettings(bool enabled=false,string mode="targets",ulong anchorRevision=1,uint? depthMode=null,uint rayFilter=94,float width=0.7f,float offset=0.035f,float yawOffset=0,float rayAbove=1.2f,float rayBelow=3.0f,float maxSurfaceDelta=1.3f,float probeBaseY=0,string[]? probeTargetStepIds=null,bool complexTerrainOnly=true,string[]? complexOutdoorMaps=null,float arrowScale=0.55f,string[]? routeMaps=null,int arrowCount=64,bool pathDots=false,bool localNavigation=true,bool nearbyItems=true,string routeStyle="cyan_arrows");
sealed record WorldTarget(string id,string map,float[] position,string kind,AccessPoint? continuation=null,AccessRegion? bounds=null,VisitNavigation? policy=null);


sealed record TraversalLadder(string id,string map,float[] from,float[] to,string disableTopFlag,string disableBottomFlag,string? requiredOpenFlag=null);
sealed record LadderLibrary(int schemaVersion,TraversalLadder[] links);
sealed record DungeonEntrance(string interiorMap,string map,float[] position,string evidence,float[]? interiorPosition=null,float? targetMinY=null,bool exitEnabled=true,bool entryEnabled=true,float[]? exteriorExitPosition=null,string[]? goalIds=null,AccessRegion[]? exitRegions=null,string[]? exitGoalIds=null,int? transformRow=null,bool sharedFrame=false);
sealed record TraversalLift(string id,string fromMap,string toMap,float[] fromPosition,float[] toPosition,string positionFlag,string busyFlag,string? unlockFlag=null,float[]? platformBottomPosition=null,string? unlockFromSide=null);
sealed record LiftLibrary(int schemaVersion,TraversalLift[] links);
sealed record WorldLift(string id,string map,float[] from,float[] to,string state,bool stateOnly=false,string? otherMap=null,string? dockState=null);

// The UI publishes bounded, immutable messages to a current-user-only local pipe.
// This class neither attaches to the game nor executes an engine function.
sealed class WorldMarkerBridge:IDisposable {
 public static volatile OfflineRoute? LastRoute;
 public static volatile IReadOnlyList<RouteSegment> LastRouteSegments = Array.Empty<RouteSegment>();
 readonly Dictionary<string,string> recoveryTitles;
 string[] suppressedDoorOperations=Array.Empty<string>();
 public void SetSuppressedDoorOperations(string[] ids){lock(gate)suppressedDoorOperations=ids;}
 readonly string[] passageFlags=LoadPassageFlags();
 readonly MovingPassageSource[] movingSources=MovingPassageState.Load();WorldMovingPassage[] selectedMoving=Array.Empty<WorldMovingPassage>();
 readonly LiveTrackedTargetTracker liveTargets=new(LiveTrackedTargetTracker.Load());string liveTrackingHint="";bool selectedLiveTarget=false;
 static string[] LoadPassageFlags(){
  var flags=new System.Collections.Generic.HashSet<string>{"370","34112410","34112420","34112430","34112465","39200520","39200521","39200800","1038509205"};
  foreach(var source in new[]{("traversal-links.json","links"),("ladder-links.json","links"),("waygate-routes.json","gates"),("indoor-transports.json","transports"),("phase-navmesh.json","variants"),("travel-handoffs.json","handoffs"),("boss-fog-gates.json","gates"),("traversal-landmarks.json","points"),("moving-passages.json","passages")}){
   using var d=JsonDocument.Parse(File.ReadAllText(Path.Combine(Hud.Root,"data/guides",source.Item1)));
   foreach(var l in d.RootElement.GetProperty(source.Item2).EnumerateArray()){
    if(l.TryGetProperty("requiredOpenFlag",out var f)&&f.ValueKind==JsonValueKind.String)flags.Add(f.GetString()!);
    foreach(var name in new[]{"watchFlags","requiredOpenFlags"})if(l.TryGetProperty(name,out var wf)&&wf.ValueKind==JsonValueKind.Array)foreach(var w in wf.EnumerateArray())if(w.ValueKind==JsonValueKind.String)flags.Add(w.GetString()!);
   }
  }
  return flags.ToArray();
 }
 readonly EntranceOperation[] entranceOperations=EntranceOperations.Load();string entranceHint="";string[] openEntranceFlags=Array.Empty<string>();
 readonly PickupApproach[] pickupApproaches=PickupApproaches.Load();
 readonly NpcSummonSign[] summonSigns=NpcSummonSigns.Load();
 readonly DoorSource[] doorSources=DoorTopology.Load();WorldDoor[] selectedDoors=Array.Empty<WorldDoor>();
 readonly Dictionary<string,string> encounterGuidance=EncounterGuidance.Load();string encounterHint="";
 readonly MechanismRevision mechanisms=new();
 readonly RouteCorridor[] corridors=LoadCorridors();
 readonly Dictionary<string,VisitNavigation> visitPolicies=LoadVisitPolicies();string visitNavigationWarning="";
 static Dictionary<string,VisitNavigation> LoadVisitPolicies(){using var d=JsonDocument.Parse(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/visit-plans.json")));return d.RootElement.GetProperty("policies").EnumerateArray().ToDictionary(p=>p.GetProperty("stepId").GetString()!,p=>new VisitNavigation(p.GetProperty("mode").GetString()!,p.GetProperty("allowedTransitions").Deserialize<string[]>()!,p.GetProperty("maxAutomaticDrop").GetSingle()));}
 sealed record RouteCorridor(string[] stepIds,AccessRegion bounds);
 static RouteCorridor[] LoadCorridors(){try{using var d=JsonDocument.Parse(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/visit-plans.json")));return d.RootElement.GetProperty("rules").Deserialize<RouteCorridor[]>()??Array.Empty<RouteCorridor>();}catch{return Array.Empty<RouteCorridor>();}}
 readonly GuideAccessStage[] accessStages=GuideAccessStages.Load();readonly NavigationCombatGate combatGate=new();bool combatHidden=false;bool remoteWorldHidden=false;bool gameMenuOpen;readonly OfflineNavigator offline;bool ownsOffline=true;readonly CancellationTokenSource stop=new();readonly Task runTask;readonly object gate=new();readonly string session=Guid.NewGuid().ToString("N");
 const string YonduUiVisibilityPath=@"D:\Work\WitcherGuide\games\elden-ring\ng-plus-collection\mod\runtime\ui-visibility.json";
 const long YonduStaleThresholdMs=5000;
 internal sealed class YonduCinematicWatcher(string path=YonduUiVisibilityPath,long staleMs=YonduStaleThresholdMs){
  DateTime lastWriteUtc=DateTime.MinValue;
  bool cachedActive;
  long cachedAtMs;
  bool hasCache;
  public bool IsActive(long? nowMsOverride=null){
   try{
    if(!File.Exists(path)){hasCache=false;cachedActive=false;cachedAtMs=0;lastWriteUtc=DateTime.MinValue;return false;}
    var mtime=File.GetLastWriteTimeUtc(path);
    if(!hasCache||mtime!=lastWriteUtc){
     lastWriteUtc=mtime;
     using var fs=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete);
     using var doc=JsonDocument.Parse(fs);
     var root=doc.RootElement;
     bool active=root.TryGetProperty("yonduCinematicActive",out var yEl)&&yEl.ValueKind==JsonValueKind.True;
     long atMs=root.TryGetProperty("atMs",out var tEl)&&tEl.ValueKind==JsonValueKind.Number&&tEl.TryGetInt64(out var v)?v:0;
     cachedActive=active;
     cachedAtMs=atMs;
     hasCache=true;
    }
    if(!cachedActive||cachedAtMs<=0)return false;
    var nowMs=nowMsOverride??DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
    return Math.Abs(nowMs-cachedAtMs)<=staleMs;
   }catch{
    hasCache=false;cachedActive=false;cachedAtMs=0;lastWriteUtc=DateTime.MinValue;
    return false;
   }
  }
 }
 readonly YonduCinematicWatcher yonduWatcher=new();
 public void SetRemoteWorld(bool inRemoteWorld){lock(gate)remoteWorldHidden=inRemoteWorld;}
 readonly WorldTargetLibrary? library;readonly Dictionary<string,WorldTargetSource[]> targetsByStepId=new(StringComparer.Ordinal);readonly WorldTargetSource[] graceTargetSources=Array.Empty<WorldTargetSource>();readonly Dictionary<string,RecoveryGrace[]> nearestGracesCache=new(StringComparer.Ordinal);readonly Dictionary<string,string[]> targetMapsByStep=new();readonly string settingsPath=Path.Combine(Hud.Root,"world-markers-settings.json");
 static readonly object remSuffixLock=new();static OfflineRoute? remCachedRoute;static double[]? remCachedSuffix;
 long lastVideoFlagsMs;string lastVideoFlagsKey="";
 long lastNearbyWriteMs;string lastNearbyWriteKey="";
 WorldTarget[] selected=Array.Empty<WorldTarget>();ChainLookaheadCandidate[] chainCandidates=Array.Empty<ChainLookaheadCandidate>();string[] upcomingPrefetchMaps=Array.Empty<string>();long updated;ulong sequence;volatile bool connected;bool disposed;
 int loadRunning,attemptedPid;WorldAnnotation[] selectedAnnotations=Array.Empty<WorldAnnotation>();long annotationsUpdated;
 string currentMap="";float[]? currentPosition;
 string missingWorldTargets="";
 bool routingToEntrance;string transitionKind="";
 readonly DungeonEntrance[] entrances=LoadEntrances();
 readonly TraversalLift[] liftSources=LoadLifts();WorldLift[] selectedLifts=Array.Empty<WorldLift>();
 static TraversalLift[] LoadLifts(){try{return JsonSerializer.Deserialize<LiftLibrary>(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/lift-links.json")))?.links??Array.Empty<TraversalLift>();}catch{return Array.Empty<TraversalLift>();}}
 static string LiftState(TraversalLift lift,JsonElement sample){if(lift.unlockFlag==null)return "unknown";if(lift.unlockFlag!="0"){if(!SampleFlags.TryGetFlagBool(sample,lift.unlockFlag,out var unlocked))return "unknown";if(!unlocked)return "locked";}if(!SampleFlags.TryGetFlagBool(sample,lift.positionFlag,out var dock)||!SampleFlags.TryGetFlagBool(sample,lift.busyFlag,out var busy))return "unknown";return busy?"moving":dock?"a":"b";}
 internal static WorldTarget[] ResolveLiftMechanismTarget(GuideStep? step,WorldTarget[] targets,TraversalLift[] lifts,JsonElement sample,out string liftHint){
  liftHint="";
  if(step==null||targets.Length!=1||step.plan?.mode!="flag_true"||string.IsNullOrWhiteSpace(step.plan.target))return targets;
  var lift=lifts.FirstOrDefault(l=>l.unlockFlag==step.plan.target&&l.platformBottomPosition is {Length:3});
  if(lift==null)return targets;
  var dock=LiftState(lift with{unlockFlag="0"},sample);
  if(dock=="b"){
   liftHint=UiI18n.T("升降机已在下层：直接站上平台中央踩点即可启动并解锁（无需拉开关）。","Lift is at the lower landing: step onto the center pressure plate to activate and unlock it.");
   return new[]{targets[0] with{position=lift.platformBottomPosition!}};
  }
  liftHint=UiI18n.T("升降机当前在上层（直接进入会踏空）：请先拉动入口旁的呼叫开关将平台降下，再站上踩点。","Lift is at the upper landing (open shaft): pull the call lever first, then step onto the platform.");
  return new[]{targets[0] with{position=lift.toPosition}};
 }
 static DungeonEntrance[] LoadEntrances(){try{return JsonSerializer.Deserialize<DungeonEntrance[]>(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/dungeon-entrances.json")))??Array.Empty<DungeonEntrance>();}catch{return Array.Empty<DungeonEntrance>();}}
 readonly TraversalSpring[] springSources=SpiritSprings.Load(Hud.Root);TraversalSpring[] selectedSprings=Array.Empty<TraversalSpring>();string[] unknownSpringFlags=Array.Empty<string>();
 readonly TraversalLadder[] ladderSources=LoadLadders();TraversalLadder[] selectedLadders=Array.Empty<TraversalLadder>();
 static TraversalLadder[] LoadLadders(){try{return JsonSerializer.Deserialize<LadderLibrary>(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/ladder-links.json")))?.links??Array.Empty<TraversalLadder>();}catch{return Array.Empty<TraversalLadder>();}}
 public RecoveryGrace? ActiveTravelGrace(GuideStep? step){
  if(step==null||!Settings.pathDots||offline.State!="travel_handoff")return null;
  var tg=offline.TravelGrace;
  if(tg==null||tg.Value.goalId!=step.id)return null;
  var exclude=step.plan?.mode=="flag_true"?step.plan.target:null;
  if(tg.Value.flag==exclude)return null;
  return new RecoveryGrace(tg.Value.flag,tg.Value.name,"",Array.Empty<float>());
 }
 public RecoveryGrace[] NearestGraces(GuideStep? step){
  WorldTarget? wt=null;
  if(step!=null&&targetsByStepId.TryGetValue(step.id,out var stepArr)&&stepArr.Length>0){
   var target=stepArr[0];
   wt=new WorldTarget(target.stepId,target.map,target.position,target.kind);
  }else{
   wt=selected.FirstOrDefault();
  }
  if(wt==null)return Array.Empty<RecoveryGrace>();
  var exclude=step?.plan?.mode=="flag_true"?step.plan.target:null;
  var cacheKey=$"{wt.id}|{wt.map}|{exclude??""}";
  lock(gate){if(nearestGracesCache.TryGetValue(cacheKey,out var cached))return cached;}
  bool SameWorld(string a,string b)=>a==b||(a.StartsWith("m60_")&&b.StartsWith("m60_"))||(a.StartsWith("m61_")&&b.StartsWith("m61_"));
  float[] WorldPos(string m,float[] p){if(!(m.StartsWith("m60_")||m.StartsWith("m61_")))return p;var o=WorldMapFrame.Origin(m);return new[]{p[0]+o[0],p[1],p[2]+o[2]};}
  var tp=WorldPos(wt.map,wt.position);
  double Score(string m,float[] p){var q=WorldPos(m,p);double dx=q[0]-tp[0],dy=q[1]-tp[1],dz=q[2]-tp[2];return Math.Sqrt(dx*dx+dy*dy+dz*dz)+4*Math.Abs(dy);}
  var handoffGraces=offline.VerifiedHandoffGraces(wt.id).Where(g=>g.flag!=exclude).Select(g=>new RecoveryGrace(g.flag,g.name,"",Array.Empty<float>()));
  var authored=graceTargetSources.Where(t=>t.flag!=exclude&&SameWorld(t.map,wt.map)).Select(t=>new RecoveryGrace(t.flag,recoveryTitles.GetValueOrDefault(t.stepId,t.stepId),t.map,t.position));
  var geo=nativeRecovery.Candidates(wt).Where(g=>g.flag!=exclude).Concat(authored).DistinctBy(g=>g.flag).OrderBy(g=>Score(g.map,g.position));
  var result=handoffGraces.Concat(geo).DistinctBy(g=>g.flag).Take(8).ToArray();
  lock(gate){if(nearestGracesCache.Count>512)nearestGracesCache.Clear();nearestGracesCache[cacheKey]=result;}
  return result;
 }
 public string[] TraversalWatchIds()=>Settings.pathDots?ladderSources.SelectMany(l=>new[]{l.disableTopFlag,l.disableBottomFlag,l.requiredOpenFlag??"0"}).Concat(liftSources.SelectMany(l=>new[]{l.positionFlag,l.busyFlag,l.unlockFlag??"0"})).Concat(doorSources.Select(d=>d.openFlag)).Concat(entranceOperations.Where(o=>o.openFlag!=null).Select(o=>o.openFlag!)).Concat(passageFlags).Concat(mechanisms.WatchIds(currentMap)).Concat(NpcSummonSigns.WatchIds(summonSigns)).Concat(nativeRecovery.Candidates(selected.FirstOrDefault()).Select(g=>g.flag)).Concat(NearestGraces(null).Select(g=>g.flag)).Where(id=>id!="0").Distinct().ToArray():NpcSummonSigns.WatchIds(summonSigns).Concat(NearestGraces(null).Select(g=>g.flag)).Where(id=>id!="0").Distinct().ToArray();
 static bool LadderEndEnabled(string id,JsonElement sample)=>id=="0"||sample.TryGetProperty("flags",out var flags)&&flags.TryGetProperty(id,out var state)&&state.ValueKind==JsonValueKind.False;

 internal const string ShuffleMode="shuffle_trails";
 static readonly string[] VisualStyles={
  "grace_wind","moonwing","emberbloom","erdtree_leaf","spirit_hoof","storm_hawk",
  "glint_spindle","spirit_jelly","magma_serpent","gleam_scarab","ghost_skiff","eclipse_halo",
  "cloud_ray","mirror_rift","astral_river"
 };
 internal static IEnumerable<string> ShuffleStyles=>VisualStyles.Prepend("starry_grace");
 static bool IsRouteVisualStyle(string? style)=>style!=null&&Array.IndexOf(VisualStyles,style)>=0;
 static bool IsKnownRouteStyle(string? style)=>style is "cyan_arrows" or "grace_guidance" or "grace_particles" or "starry_grace" or ShuffleMode || IsRouteVisualStyle(style);

 // Only the pipe writer owns this state. Keep the saved choice separate from
 // what is drawn, and never advance for a hidden, pending or stale route.
 sealed class TrailShuffle(Random random){
  readonly string[] bag=ShuffleStyles.ToArray();
  int remaining;
  string? lastGoal,current;
  public string Resolve(WorldMarkerSettings settings,bool visible,string? goal,string? plannedGoal,bool trial){
   if(settings.routeStyle!=ShuffleMode)return settings.routeStyle;
   if(!settings.pathDots||settings.mode!="targets"||!visible||string.IsNullOrEmpty(goal)||
      (!trial&&plannedGoal!=goal)||lastGoal==goal)return current??"starry_grace";
   if(remaining==0){
    random.Shuffle(bag);
    remaining=bag.Length;
    if(bag[^1]==current){
     var i=random.Next(bag.Length-1);
     (bag[i],bag[^1])=(bag[^1],bag[i]);
    }
   }
   lastGoal=goal;
   current=bag[--remaining];
   return current;
  }
 }
 readonly TrailShuffle trailShuffle=new(new Random());
 static string NormalizeRouteStyle(string? style)=>IsKnownRouteStyle(style)?style!:"cyan_arrows";
 static WorldMarkerSettings WithRouteDisplayMode(WorldMarkerSettings current,string mode)=>
  mode=="off" ? current with{pathDots=false} : current with{pathDots=true,routeStyle=NormalizeRouteStyle(mode)};
 // Older v45 renderers validate routeStyle before drawing. Keep a supported style on the wire.
 static (string routeStyle,string? routeVisualStyle) RouteStyleForWire(string? style)=>
  IsRouteVisualStyle(style) ? ("grace_guidance",style) : (NormalizeRouteStyle(style),null);
 public string RouteDisplayMode=>!Settings.pathDots?"off":NormalizeRouteStyle(Settings.routeStyle);
 public void SetRouteDisplayMode(string mode){
  Reload();
  Settings=WithRouteDisplayMode(Settings,mode);
  var temp=settingsPath+".tmp";File.WriteAllText(temp,JsonSerializer.Serialize(Settings,new JsonSerializerOptions{WriteIndented=true}));File.Move(temp,settingsPath,true);
  if(Settings.pathDots){attemptedPid=0;EnsureBackend();}
 }
 public void TogglePathDots(){SetRouteDisplayMode(Settings.pathDots?"off":NormalizeRouteStyle(Settings.routeStyle));}
 public bool Connected=>connected;
 public bool CurrentTerrainAllowed{get{lock(gate)return IsComplexTerrain(currentMap,Settings);}}
 static bool IsComplexTerrain(string map,WorldMarkerSettings settings){if(!settings.complexTerrainOnly)return true;if(map.Length!=12||map[0]!='m'||!int.TryParse(map.AsSpan(1,2),out var area))return false;return area>=10&&area<60||(settings.complexOutdoorMaps??Array.Empty<string>()).Contains(map);}
 public WorldMarkerSettings Settings {get;private set;}=new();
 public string LastError{get;private set;}="";
 DateTime routeHintRead;string routeHint="";
 readonly NativeRecoveryGraces nativeRecovery=new();
 int? navigationSlot;DateTime renderDiagnosticAt;string renderReason="waiting";long renderReasonSince=Environment.TickCount64;
 long? disconnectedSince;
 double ConnectionWaitSeconds {get{if(Connected){disconnectedSince=null;return 0;}disconnectedSince??=Environment.TickCount64;return (Environment.TickCount64-disconnectedSince.Value)/1000d;}}
 internal static string EngineBadge(OfflineRoute? route,bool? english=null){
  bool en=english??IsEnglishUi();
  var eng=route?.engine??"";
  var regName=en?UiI18n.RegionTitle(route?.ernavRegion):route?.ernavRegion;var reg=string.IsNullOrWhiteSpace(regName)?"":(en?" · ":"·")+regName;
  if(eng.StartsWith("ernav_",StringComparison.Ordinal)){
   if(eng=="ernav_recorded_approach"&&route?.geometrySource=="supplemented")return en?$"[ERNav + recorded path{reg}]":$"[ERNav+实走补线{reg}]";
   if(route!.geometrySource=="baked")return en?$"[ERNav Player mesh{reg}]":$"[纯ERNav{reg}]";
   if(route.geometrySource=="supplemented")return en?$"[ERNav + added links/surfaces{reg}]":$"[ERNav+补线/补面{reg}]";
   if(route.geometrySource=="composed")return en?$"[ERNav composite route{reg}]":$"[ERNav·分段组合{reg}]";
   if(!eng.Contains("fallback",StringComparison.Ordinal))return en?$"[ERNav source unspecified{reg}]":$"[ERNav·来源未细分{reg}]";
  }
  return en?"[Fallback]":"[平滑兜底]";
 }
 internal static bool IsEnglishUi(){
  if(!UiI18n.InSelfTest)return UiI18n.IsEnglish;
  var env=(Environment.GetEnvironmentVariable("WITCHERGUIDE_LANG")??"").Trim().ToLowerInvariant();
  if(env.StartsWith("en",StringComparison.Ordinal))return true;
  if(env.StartsWith("zh",StringComparison.Ordinal))return false;
  return !string.Equals(System.Globalization.CultureInfo.CurrentUICulture.TwoLetterISOLanguageName,"zh",StringComparison.OrdinalIgnoreCase);
 }
 internal static void LoadSavedUiLanguage(string? root=null){
  if(!UiI18n.InSelfTest){UiI18n.Initialize(root);return;}
  if(!string.IsNullOrWhiteSpace(Environment.GetEnvironmentVariable("WITCHERGUIDE_LANG")))return;
  try{
   var p=Path.Combine(root??Hud.Root,"ui-language.json");
   if(!File.Exists(p))return;
   using var d=JsonDocument.Parse(File.ReadAllText(p));
   var lang=d.RootElement.TryGetProperty("lang",out var el)?(el.GetString()??"").Trim().ToLowerInvariant():"";
   if(lang is "en" or "zh")Environment.SetEnvironmentVariable("WITCHERGUIDE_LANG",lang);
  }catch{}
 }
 internal static void SetEnglishUi(bool english,string? root=null){
  if(!UiI18n.InSelfTest){UiI18n.SetManualLanguage(english,root);return;}
  var lang=english?"en":"zh";
  Environment.SetEnvironmentVariable("WITCHERGUIDE_LANG",lang);
  try{
   var p=Path.Combine(root??Hud.Root,"ui-language.json");
   File.WriteAllText(p,JsonSerializer.Serialize(new{lang,updatedAt=DateTimeOffset.UtcNow}));
  }catch{}
 }
 static (string world,float[] pos)? ToWorldPoint(string map,float[]? pos){
  if(string.IsNullOrEmpty(map)||map.Length!=12||pos is not {Length:3}||pos.Any(v=>!float.IsFinite(v)))return null;
  if(map is "m60_00_00_00" or "m61_00_00_00")return (map,(float[])pos.Clone());
  if(map.StartsWith("m60_",StringComparison.Ordinal)||map.StartsWith("m61_",StringComparison.Ordinal)){
   try{var o=WorldMapFrame.Origin(map);return (map[..3]+"_00_00_00",new[]{pos[0]+o[0],pos[1],pos[2]+o[2]});}catch{return null;}
  }
  return (map,(float[])pos.Clone());
 }
 static double Dist3D(float[] a,float[] b){double dx=a[0]-b[0],dy=a[1]-b[1],dz=a[2]-b[2];return Math.Sqrt(dx*dx+dy*dy+dz*dz);}
 internal static double? ComputeRemainingMeters(string playerMap,float[]? playerPos,OfflineRoute? route,WorldTarget? fallbackTarget){
  var playerWorld=ToWorldPoint(playerMap,playerPos);
  if(route?.points is {Length:>0} pts){
   var n=pts.Length;
   double[]? suffix=null;
   lock(remSuffixLock){
    if(ReferenceEquals(remCachedRoute,route))suffix=remCachedSuffix;
   }
   if(suffix==null){
    for(int i=0;i<n;i++){var p=pts[i];if(p is not {Length:3}||!float.IsFinite(p[0])||!float.IsFinite(p[1])||!float.IsFinite(p[2]))return null;}
    suffix=new double[n];
    for(int i=n-2;i>=0;i--)suffix[i]=suffix[i+1]+Dist3D(pts[i],pts[i+1]);
    lock(remSuffixLock){remCachedRoute=route;remCachedSuffix=suffix;}
   }
   if(playerWorld is var (pw,pp)){
    if(pw!=route.map)return null;
    if(n==1)return Dist3D(pp,pts[0]);
    double px=pp[0],py=pp[1],pz=pp[2];
    double bestDistSq=double.PositiveInfinity,bestRem=suffix[0];
    for(int i=1;i<n;i++){
     var a=pts[i-1];var b=pts[i];
     double ax=a[0],ay=a[1],az=a[2],bx=b[0],by=b[1],bz=b[2];
     double vx=bx-ax,vy=by-ay,vz=bz-az,lenSq=vx*vx+vy*vy+vz*vz;
     double t=lenSq<1e-6?0:Math.Clamp(((px-ax)*vx+(py-ay)*vy+(pz-az)*vz)/lenSq,0.0,1.0);
     double qx=ax+vx*t,qy=ay+vy*t,qz=az+vz*t;
     double dx=px-qx,dy=py-qy,dz=pz-qz;
     double dSq=dx*dx+dy*dy+dz*dz;
     if(dSq<bestDistSq-1e-6){
      bestDistSq=dSq;
      double rdx=qx-bx,rdy=qy-by,rdz=qz-bz;
      bestRem=Math.Sqrt(dSq)+Math.Sqrt(rdx*rdx+rdy*rdy+rdz*rdz)+suffix[i];
     }
    }
    return bestRem;
   }
   return n>=2?suffix[0]:null;
  }
  if(fallbackTarget!=null&&playerWorld is var (fpw,fpp)&&ToWorldPoint(fallbackTarget.map,fallbackTarget.position) is var (tw,tp)&&fpw==tw)return Dist3D(fpp,tp);
  return null;
 }
 internal static string FormatRemainingDistanceSuffix(double? meters,bool? english=null){
  if(meters is not double m||!double.IsFinite(m)||m<0)return "";
  var num=m<10.0?m.ToString("0.0",System.Globalization.CultureInfo.InvariantCulture):Math.Round(m,MidpointRounding.AwayFromZero).ToString("0",System.Globalization.CultureInfo.InvariantCulture);
  return (english??IsEnglishUi())?$" · {num} m":$" · 距目的地 {num} 米";
 }
 internal static string FormatColdInitStatus(double elapsedSeconds,string stage,bool? english=null){
  bool en=english??IsEnglishUi();
  var s=Math.Max(0,elapsedSeconds);
  var tag=stage switch{
   "building_ow_shards"=>en?"building overworld index":"建立大世界索引",
   "loading_dungeon_cache"=>en?"building dungeon mesh":"构建地下城网格",
   "prewarming"=>en?"prewarming":"预热中",
   _=>"",
  };
  return en
   ?$"Initializing offline navigation map{(tag.Length>0?$" ({tag})":"")} (first launch may take 1–2 min; elapsed {s:0}s)..."
   :$"正在初始化离线导航地图{(tag.Length>0?$"（{tag}）":"")}，首次加载可能需要 1–2 分钟，完成后将自动显示导航线（已耗时 {s:0} 秒）…";
 }
 internal static string FormatTimeoutRetryStatus(int attempt,int maxAttempts,bool? english=null){
  bool en=english??IsEnglishUi();
  var a=Math.Clamp(attempt,1,Math.Max(1,maxAttempts));
  return en
   ?$"Loading large dungeon map, auto-retrying ({a}/{maxAttempts})..."
   :$"正在加载大型地牢地图，自动重试中（第 {a}/{maxAttempts} 次）…";
 }
 internal static string NormalizeTileMapId(string map,float[]? position=null){
  var m=(map??"").Trim();
  if(m.Length!=12||!(m.StartsWith("m60_",StringComparison.Ordinal)||m.StartsWith("m61_",StringComparison.Ordinal)))return m;
  if(position is {Length:3}&&position.All(float.IsFinite)){
   var origin=WorldMapFrame.Origin(m);
   int tx=(int)Math.Floor((position[0]+origin[0]+128.0)/256.0);
   int tz=(int)Math.Floor((position[2]+origin[2]+128.0)/256.0);
   if(tx>=0&&tx<100&&tz>=0&&tz<100)return $"{m[..3]}_{tx:D2}_{tz:D2}_00";
  }
  if(int.TryParse(m.AsSpan(4,2),out var rx)&&int.TryParse(m.AsSpan(7,2),out var rz)&&int.TryParse(m.AsSpan(10,2),out var rlv)){
   int lv=rlv>=16?(rlv&15):rlv;
   if(lv is 1 or 2){
    int scale=1<<lv;
    int tx=rx*scale+(scale/2);int tz=rz*scale+(scale/2);
    if(tx>=0&&tx<100&&tz>=0&&tz<100)return $"{m[..3]}_{tx:D2}_{tz:D2}_00";
   }
  }
  return m;
 }
 internal static string[] ExtractPrefetchMaps(string activeMap,IEnumerable<GuideStep> upcomingSteps,IReadOnlyDictionary<string,string[]> mapsByStep,int maxCount=3){
  if(string.IsNullOrEmpty(activeMap)||activeMap.Length!=12||mapsByStep.Count==0)return Array.Empty<string>();
  static bool TryTile(string m,out string world,out int tx,out int tz){
   world="";tx=0;tz=0;
   if(m.Length!=12||!(m.StartsWith("m60_",StringComparison.Ordinal)||m.StartsWith("m61_",StringComparison.Ordinal)))return false;
   world=m[..3];
   return int.TryParse(m.AsSpan(4,2),out tx)&&int.TryParse(m.AsSpan(7,2),out tz);
  }
  static bool SameSharedDungeonGroup(string a,string b)=>a==b
   ||(a is "m12_02_00_00" or "m12_07_00_00"&&b is "m12_02_00_00" or "m12_07_00_00")
   ||(a is "m10_00_00_00" or "m34_10_00_00"&&b is "m10_00_00_00" or "m34_10_00_00")
   ||(a is "m11_00_00_00" or "m11_05_00_00" or "m35_00_00_00" or "m34_14_00_00"&&b is "m11_00_00_00" or "m11_05_00_00" or "m35_00_00_00" or "m34_14_00_00")
   ||(a is "m21_00_00_00" or "m21_01_00_00" or "m21_02_00_00"&&b is "m21_00_00_00" or "m21_01_00_00" or "m21_02_00_00");
  var normActive=NormalizeTileMapId(activeMap);
  var activeIsOw=TryTile(normActive,out var activeWorld,out var ax,out var az);
  var seen=new HashSet<string>(StringComparer.Ordinal);
  var result=new List<string>();
  bool crossedOverworld=false;
  foreach(var step in upcomingSteps.Take(16)){
   if(step==null||!mapsByStep.TryGetValue(step.id,out var stepMaps))continue;
   foreach(var rawM in stepMaps){
    var m=NormalizeTileMapId(rawM);
    if(string.IsNullOrEmpty(m)||m.Length!=12||m==normActive||!seen.Add(m))continue;
    if(TryTile(m,out var mw,out var mx,out var mz)){
     if(!activeIsOw)crossedOverworld=true;
     // Skip nearby overworld tiles in the same world; prefetch dungeons, cross-world, or distant tiles (>=3 tiles away).
     if(activeIsOw&&mw==activeWorld&&Math.Abs(mx-ax)+Math.Abs(mz-az)<3)continue;
    }else if(!activeIsOw&&crossedOverworld&&!SameSharedDungeonGroup(normActive,m)){
     // Ticket #576: while inside a dungeon (e.g. m30_03 Road's End), do not leapfrog past intermediate
     // overworld steps to prewarm a distant mega-dungeon (e.g. m12_02+m12_07, ~10s/1GB) and stall route_server.
     continue;
    }
    result.Add(m);
    if(result.Count>=maxCount)return result.ToArray();
   }
  }
  return result.ToArray();
 }
 public bool ShowDisconnectedGrace=>Settings.pathDots&&Connected&&offline.WaitReason.Length==0&&renderReason!="drawing_ready"&&!offline.IsRetryingTimeout&&(offline.State is "navmesh_disconnected" or "endpoint_off_navmesh" or "different_coordinate_world" or "planner_timeout");
 public string? DamageExpectedWarning{get{bool isRemote;lock(gate){isRemote=remoteWorldHidden;}return OfflineNavigator.ShouldShowDamageExpected(Settings.pathDots,isRemote,videoRouteActive&&activeVideoRoute!=null,offline.State)?OfflineNavigator.DamageExpectedBannerText(offline.Current,IsEnglishUi()):null;}}
 public string? LegacyWatchpointWarning{get{string pMap;float[]? pPos;bool isRemote;lock(gate){pMap=currentMap;pPos=currentPosition;isRemote=remoteWorldHidden;}return isRemote?null:LegacyLinkWatchpoints.BannerText(pMap,pPos,offline.Current,IsEnglishUi());}}
 internal static string FormatVideoRouteReadyStatus(bool? english=null)=>(english??IsEnglishUi())?"Nav [Non-ERNav · Video]: Route ready (pending walk verification)":"导航 [非ERNav·视频线]：攻略线路已就绪，待实走验收";
 internal static GuideStep[] SliceUpcomingPrefetchSteps(IEnumerable<GuideStep> steps)=>steps.Take(16).ToArray();
 public string NavigationStatus {get{bool isRemote;lock(gate){isRemote=remoteWorldHidden;}if(isRemote)return UiI18n.T("导航：当前处于入侵/协助世界，已暂停指引（返回本世界后自动恢复）","Nav: Paused in invasion/summon world (auto-resumes on return)");if(videoRouteActive&&activeVideoRoute!=null&&Settings.pathDots&&Connected&&renderReason=="drawing_ready")return FormatVideoRouteReadyStatus();var connectionSeconds=ConnectionWaitSeconds;var curRoute=offline.Current;var badge=EngineBadge(curRoute);string pMap;float[]? pPos;WorldTarget? fbTarget;lock(gate){pMap=currentMap;pPos=currentPosition;fbTarget=selected.FirstOrDefault();}var distSuffix=FormatRemainingDistanceSuffix(ComputeRemainingMeters(pMap,pPos,curRoute,fbTarget));return !Settings.pathDots?UiI18n.T("导航：已关闭","Nav: Off"):offline.State=="initializing"?FormatColdInitStatus(offline.InitializingSeconds,offline.PlanningStage):!Connected?UiI18n.T($"导航：等待绘制组件连接 · {connectionSeconds:0} 秒",$"Nav: Connecting DX12 overlay · {connectionSeconds:0}s"):renderReason=="game_not_foreground"?UiI18n.T($"导航：游戏在后台 · {(Environment.TickCount64-renderReasonSince)/1000d:0} 秒",$"Nav: Game in background · {(Environment.TickCount64-renderReasonSince)/1000d:0}s"):offline.WaitReason.Length>0?UiI18n.T($"导航：{offline.WaitReason} · {offline.WaitSeconds:0} 秒",$"Nav: {UiI18n.TranslateRouteHint(offline.WaitReason)} · {offline.WaitSeconds:0}s"):offline.IsRetryingTimeout?FormatTimeoutRetryStatus(offline.TimeoutRetryAttempt,OfflineNavigator.MaxTimeoutRetries):offline.IsColdInitializing?FormatColdInitStatus(offline.InitializingSeconds,offline.PlanningStage):offline.State=="planning"?UiI18n.T($"导航：正在计算 · {offline.PlanningSeconds:0} 秒"+(curRoute!=null?$" · 保留有效路线 {badge}":""),$"Nav: Planning · {offline.PlanningSeconds:0}s"+(curRoute!=null?$" · Holding {badge}":"")):offline.State=="travel_handoff"?UiI18n.T("导航：需先完成接驳 · ","Nav: Travel handoff · ")+(UiI18n.TranslateTravelHint(offline.TravelHint,offline.TravelGrace?.flag,offline.TravelGrace?.name)??""):offline.State=="ready"?(transitionKind=="upper_wall_approach"?UiI18n.T($"导航 {badge}：仅入口段已生成，尚未到物品{distSuffix}",$"Nav {badge}: Entrance approach only{distSuffix}"):UiI18n.T($"导航 {badge}：路线已生成{distSuffix}",$"Nav {badge}: Route ready{distSuffix}")):offline.State=="no_active_target"?UiI18n.T($"导航：当前没有待前往目标 · {offline.StateSeconds:0} 秒",$"Nav: No active target · {offline.StateSeconds:0}s"):offline.State=="not_requested"?UiI18n.T($"导航：等待当前位置／目标 · {offline.StateSeconds:0} 秒",$"Nav: Waiting for position/target · {offline.StateSeconds:0}s"):offline.State=="python_missing"&&!string.IsNullOrWhiteSpace(offline.RuntimeWarning)?UiI18n.T("导航：","Nav: ")+offline.RuntimeWarning:UiI18n.T("导航：","Nav: ")+RouteHint;}}
 public string RouteHint => UiI18n.TranslateRouteHint(RouteHintZh);
 string RouteHintZh{get{
  if(offline.ManifestDriftWarning is {Length:>0} driftWarn)return driftWarn;
  if(Settings.pathDots&&videoRouteActive&&activeVideoRoute!=null)return activeVideoRoute.operation??"按连续橙线前进；本段待实走验收。";
  if(Settings.pathDots&&offline.State=="travel_handoff")return UiI18n.TranslateTravelHint(offline.TravelHint,offline.TravelGrace?.flag,offline.TravelGrace?.name)??UiI18n.T("按本步骤提示前往中转赐福，抵达后继续导航。","Fast travel to the recommended Site of Grace, then follow ground guidance.");
  if(Settings.pathDots&&offline.IsRetryingTimeout)return FormatTimeoutRetryStatus(offline.TimeoutRetryAttempt,OfflineNavigator.MaxTimeoutRetries);
  if(Settings.pathDots&&(offline.State=="initializing"||offline.IsColdInitializing))return FormatColdInitStatus(offline.InitializingSeconds,offline.PlanningStage);
  if(Settings.pathDots&&offline.State=="planning"&&offline.Current==null)return UiI18n.T($"正在计算路线（已耗时 {offline.PlanningSeconds:0} 秒）；目标保持不变。",$"Calculating route ({offline.PlanningSeconds:0}s elapsed); target unchanged.");
  if((Settings.pathDots||Settings.enabled)&&liveTrackingHint.StartsWith("实时检测：",StringComparison.Ordinal)){var lth=UiI18n.TranslateRouteHint(liveTrackingHint);return Settings.pathDots&&offline.Current?.operation is {Length:>0} op?lth+" "+(UiI18n.TranslateOperationHint(op)??op):lth;}
  if(Settings.pathDots&&offline.Current?.operation is string operation)return UiI18n.TranslateOperationHint(operation)??operation;
  if(Settings.pathDots&&liveTrackingHint.Length>0)return liveTrackingHint;
  if(entranceHint.Length>0)return entranceHint;
  if(GuideAccessStages.ApproachHint(transitionKind) is string approachHint)return approachHint;
  if(Settings.pathDots&&offline.ActionHint is string actionHint)return actionHint;
  if(transitionKind=="pickup_terminal")return "已到视频确认的末段所在高度；沿可见石沿或落脚面完成拾取，不返回已走过的入口。此末段缺少精确导航网格，暂不绘制猜测路线。";
  if(!Settings.enabled&&!Settings.pathDots&&!Settings.nearbyItems)return "";if(visitNavigationWarning.Length>0)return visitNavigationWarning;if(Settings.pathDots&&missingWorldTargets.Length>0)return "三维目标点尚待核对："+missingWorldTargets+"。请按地点说明前往，不以附近锚点冒充拾取位置。";if((DateTime.UtcNow-routeHintRead).TotalMilliseconds<500)return routeHint;routeHintRead=DateTime.UtcNow;routeHint="";
  if(Settings.pathDots&&(transitionKind is "pickup_approach" or "mechanism_approach")){lock(gate){var approach=pickupApproaches.FirstOrDefault(a=>selected.Length>0&&a.stepId==selected[0].id);if(approach!=null)return routeHint=approach.instruction;}}
  if(Settings.pathDots&&offline.State.StartsWith("tactical_"))return routeHint="绕后通路暂未连通；保留高处平台入口，不改走正门弩炮火线。";
  if(Settings.pathDots&&offline.State=="python_missing"&&!string.IsNullOrWhiteSpace(offline.RuntimeWarning))return routeHint=offline.RuntimeWarning;
  if(Settings.pathDots&&offline.State=="planner_error")return routeHint="本地寻路失败，已记录诊断；重复失败会暂停重试，移动位置或目标变化后重新计算。";
  if(Settings.pathDots&&offline.State=="planner_timeout")return routeHint="本次寻路达到时间上限，已保留缓存与诊断并停止重复计算；换目标或移动到另一处后重新接入。";
  if(Settings.pathDots&&offline.State=="endpoint_off_navmesh")return routeHint="当前位置或目标不在已提取的可行走网格上；通路数据待补齐，不将位置吸附到另一楼层。";
  if(Settings.pathDots&&transitionKind=="walk_return"&&offline.State=="navmesh_disconnected")return routeHint="徒步回返通路尚未连通，保留回返目标；不要求传送或休息，不绘制跨墙捷径。";
  if(Settings.pathDots&&Settings.localNavigation&&offline.State=="navmesh_disconnected")return routeHint="本地通路缺少已定义的连接，当前路线暂停。跳跃、下跳等必须登记起点、落点和方向；不会按距离猜测穿墙路线。";
  try{using var doc=JsonDocument.Parse(File.ReadAllText(Path.GetFullPath(Path.Combine(Hud.Root,"../elden-ground-guide/bin-v45/native-status.json"))));var s=doc.RootElement;
   if(DateTimeOffset.UtcNow.ToUnixTimeMilliseconds()-s.GetProperty("atMs").GetInt64()>2500||s.GetProperty("map").GetString()!=currentMap)return "";
   var state=s.GetProperty("routeState").GetString();if(Settings.pathDots&&state=="no_pending_local_target")return routeHint="当前目标的跨区通路尚未登记；升降机、传送或入口连接需核对，暂不显示路线。";if(Settings.pathDots&&s.TryGetProperty("actionHint",out var action)&&!string.IsNullOrWhiteSpace(action.GetString()))return routeHint=action.GetString()!.StartsWith("灵魂气流")?"气流候选路线：骑马跳跃并朝落点调整，先观察落脚平台；此类跳跃尚未逐点实测。":action.GetString()!;
   routeHint=transitionKind=="visit_entry"?"沿已确认通路徒步回到本次访问入口；抵达附近后接续收集，无需休息或传送。":state=="following_local_route"?(encounterHint.Length>0?encounterHint:"按攻略入口和较少暴露的本地通路前进；敌人可能巡逻或重生，不能把箭头当作安全保证。"):state=="following_local_transport"?"沿当前换层通路继续；电梯段乘坐平台，梯子段爬梯。":state=="local_route_pending"?"本地路线尚未连通，保留目标等待补齐，不切换到另一套实时寻路。":state=="repairing_blocked_route"?"正在修复前方通路，保留已确认的前段；暂不切换方向。":transitionKind=="side_stair_approach"?"先回断崖赐福一侧，再沿楼梯与木台上行；不从低处直连上层物品。":transitionKind=="upper_wall_approach"?"先到侧道遗迹石旁的上层残墙入口；后段攀爬仍待实测。不要下到鹰所在低地。":state=="trial_route"?(videoRouteActive?"按攻略路线沿连续橙线前进；本段待实走验收，动作请结合当前攻略提示。":"橙色为待实测候选。上行标记只表示断墙两端，中间落脚点需确认；不是一次高跳。"):state is "holding_jump_route" or "settling_after_jump"?"跳跃中保留原路线，落稳后继续导航。":state=="checking_landing_exit"?"正在核对下落后的通路，确认前不显示跨越悬空段的箭头。":transitionKind=="wooden_descent"?"先从台阶外侧下到木制平台，再沿下层木道前往火油脂；不要沿上层绕行。":state=="paused_for_combat"?"战斗中隐藏导航，脱战后自动恢复。":transitionKind=="access_entrance"&&state=="pickup_within_reach"?"已到特殊通路入口：按当前步骤使用传送门、触碰角骸或骑马借气流登高；抵达对应区域后自动指引物品。":transitionKind.StartsWith("lift_call_")&&state=="pickup_within_reach"?"电梯接驳：在机关旁呼叫电梯，平台到站停稳后乘坐；跨区后自动继续导航。":routingToEntrance&&state=="pickup_within_reach"?"已到出入口衔接点：完成进出门操作后，箭头将接续当前目标。":state=="pickup_within_reach"?"已到目标附近：按当前步骤拾取、交谈或激活赐福。":state=="following_checked_prefix"?"小箭头仅为已核对的通路前段，尚未确认通到目标，继续搜索中。":state=="offline_path_obstructed"?"前方局部通路受阻，已保留完整路线并重算；请留意门、机关和临时障碍。":state=="following_offline_navmesh"?"沿箭头前往目标：本地地图网格规划，近处地形实时校验。":state=="following_collision_checked_path"?"沿连续箭头前往当前第一个目标。":state is "searching_support_and_corridors" or "rejoining_checked_route" or "checking_spring_landings" or "path_invalidated_by_live_collision"?"正在根据已加载地形规划完整通路；连通目标后显示箭头，前方变化会自动重算。":Settings.pathDots&&state=="no_verified_walking_path"?"尚未找到可核对的通路；不要按目标方向直接跳崖。":"";
  }catch{}return routeHint;
 }}
 public WorldMarkerBridge():this(null,0,null){}
 internal WorldMarkerBridge(OfflineNavigator? reuseOffline,int initialAttemptedPid=0,GuideLibrary? preloadedGuide=null){
  recoveryTitles=(preloadedGuide??FixedGuide.Load()).modules.SelectMany(m=>m.steps).GroupBy(s=>s.id).ToDictionary(g=>g.Key,g=>g.First().title);
  attemptedPid=initialAttemptedPid;
  offline=reuseOffline??new OfflineNavigator();
  try{library=JsonSerializer.Deserialize<WorldTargetLibrary>(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/world-marker-targets.json")));if(library?.schemaVersion!=1)throw new Exception("世界点格式不匹配");foreach(var g in library.targets.GroupBy(t=>t.stepId)){var arr=g.ToArray();targetsByStepId[g.Key]=arr;targetMapsByStep[g.Key]=arr.Select(x=>NormalizeTileMapId(x.map,x.position)).Where(m=>!string.IsNullOrEmpty(m)&&m.Length==12).Distinct(StringComparer.Ordinal).ToArray();}graceTargetSources=library.targets.Where(t=>t.kind=="grace").GroupBy(t=>t.flag).Select(g=>g.First()).ToArray();}catch(Exception e){LastError=e.Message;}
  Reload();runTask=Task.Run(Run);EnsureBackend();if(!UiI18n.InSelfTest&&Settings.pathDots)offline.Prewarm();
 }
 internal int AttemptedPid=>attemptedPid;
 internal async Task StopAsync(){stop.Cancel();try{await runTask.WaitAsync(TimeSpan.FromSeconds(2));}catch{}}
 public void SetTargets(IEnumerable<GuideStep> steps,JsonElement sample,VisitAnchor? returnAnchor=null){
  {
   var fbMap=sample.TryGetProperty("map",out var fbm)&&fbm.ValueKind==JsonValueKind.String?fbm.GetString()??"":"";
   float[]? fbPos=sample.TryGetProperty("position",out var fbp)&&fbp.ValueKind==JsonValueKind.Object?new[]{fbp.GetProperty("x").GetSingle(),fbp.GetProperty("y").GetSingle(),fbp.GetProperty("z").GetSingle()}:null;
   int? fbHp=sample.TryGetProperty("hp",out var fbh)&&fbh.ValueKind==JsonValueKind.Number&&fbh.TryGetInt32(out var fbv)?fbv:null;
   offline.SetSampleFallback(fbMap,fbPos,fbHp);
  }

  lock(gate){combatHidden=combatGate.Hidden(sample,Environment.TickCount64);remoteWorldHidden=FixedGuide.IsRemoteWorld(sample);var suppressed=MenuVisibility.HudSuppressed(sample);if(sample.TryGetProperty("ui",out var ui)&&ui.TryGetProperty("known",out var known)&&known.ValueKind==JsonValueKind.True)gameMenuOpen=ui.GetProperty("menuOpen").GetBoolean()||suppressed;else if(suppressed)gameMenuOpen=true;}
  visitNavigationWarning="";var upcomingSteps=SliceUpcomingPrefetchSteps(steps);var stepList=upcomingSteps.Take(1).ToArray();missingWorldTargets=string.Join("、",stepList.Where(s=>library?.unsupportedSteps.Contains(s.id)==true).Select(s=>s.title));steps=stepList;encounterHint=stepList.Length>0?encounterGuidance.GetValueOrDefault(stepList[0].id,""):"";
  if(sample.TryGetProperty("saveSlot",out var slot)&&slot.TryGetInt32(out var slotId))navigationSlot=slotId;
  var ladderMap=sample.GetProperty("map").GetString()??"";
  var hasSamplePosition=sample.TryGetProperty("position",out var lp);
  var ladderPosition=hasSamplePosition?new[]{lp.GetProperty("x").GetSingle(),lp.GetProperty("y").GetSingle(),lp.GetProperty("z").GetSingle()}:new float[3];
  lock(gate)selectedLadders=OrderLadders(ladderSources.Where(l=>LadderEndEnabled(l.disableTopFlag,sample)&&LadderEndEnabled(l.disableBottomFlag,sample)&&(l.requiredOpenFlag==null||Done(sample,l.requiredOpenFlag))),ladderMap,ladderPosition);
  lock(gate){selectedSprings=SpiritSprings.Select(springSources,sample);unknownSpringFlags=springSources.Where(r=>SpiritSprings.State(r,sample)=="unknown").Select(r=>r.requiredOpenFlag!).ToArray();}
  var targetList=new List<WorldTarget>(4);
  var seenSrc=new HashSet<string>(StringComparer.Ordinal);
  foreach(var st in stepList){
   if(!targetsByStepId.TryGetValue(st.id,out var entries))continue;
   var cnt=entries.Length;
   foreach(var p in entries){
    if(!TargetPending(st.plan,p.flag,cnt,sample))continue;
    if(!seenSrc.Add(p.stepId+":"+p.sourceId))continue;
    targetList.Add(new WorldTarget(p.stepId,p.map,p.position,p.kind));
    if(targetList.Count>=24)break;
   }
  }
  var targets=targetList.ToArray();
  if(targets.Length==1&&RyaManorApproach.Resolve(targets[0].id,sample) is {} rya){targets[0]=RyaManorApproach.Approach(targets[0],rya);encounterHint="可选：与此处菈雅交谈并接受接引；进入大厅后点亮赐福。";}
  if(stepList.Length==1&&RoderikaRoundtableApproach.Resolve(stepList[0].id,sample) is {} rod){targets=new[]{RoderikaRoundtableApproach.Target(rod)};encounterHint=rod.Instruction;}
  if(stepList.Length==1&&JarburgDiallosApproach.Resolve(stepList[0].id,sample) is {} jarburg){targets=new[]{JarburgDiallosApproach.Target(jarburg)};encounterHint=jarburg.Instruction;}
  if(stepList.Length==1&&FiaThroneReloadApproach.Resolve(stepList[0].id,sample) is {} fiaReload){targets=new[]{FiaThroneReloadApproach.Target(fiaReload)};encounterHint=fiaReload.Instruction;}
  if(stepList.Length==1&&NpcGraceReloadApproach.Resolve(stepList[0].id,sample) is {} npcReload){targets=new[]{NpcGraceReloadApproach.Target(npcReload)};encounterHint=npcReload.Instruction;}
  if(stepList.Length==1&&GreatJarTrialApproach.Resolve(stepList[0].id,sample) is {} jar){targets=new[]{GreatJarTrialApproach.Target(jar)};encounterHint=jar.Instruction;}
  if(stepList.Length==1){targets=ResolveLiftMechanismTarget(stepList[0],targets,liftSources,sample,out var liftMechHint);if(liftMechHint.Length>0)encounterHint=liftMechHint;}
  if(returnAnchor!=null){targets=new[]{ReturnTarget(returnAnchor)};lock(gate){liveTrackingHint="";selectedLiveTarget=false;}}
  else{targets=PickupApproaches.Resolve(targets,pickupApproaches,sample);targets=liveTargets.Resolve(targets,sample,out var trackedHint,out var trackedLive);lock(gate){liveTrackingHint=trackedHint;selectedLiveTarget=trackedLive;}}
  var activeMap=sample.TryGetProperty("map",out var map)?map.GetString()??"":"";
  // A route may enter another streamed map before the player does. Send every
  // authored gate; the planner filters by coordinate world, not the current tile.
  lock(gate){selectedDoors=doorSources.Select(d=>DoorTopology.Resolve(d,sample)).ToArray();selectedMoving=MovingPassageState.Select(movingSources,sample);}
  lock(gate)selectedLifts=liftSources.Select(l=>{var state=LiftState(l,sample);return new WorldLift(l.id,l.fromMap,l.fromPosition,l.toPosition,state,l.fromMap!=l.toMap||state=="locked",l.fromMap!=l.toMap?l.toMap:null,LiftState(l with{unlockFlag="0"},sample));}).ToArray();
  if(targets.Length>0&&!LinkedLiftRoutes.Supports(targets[0],activeMap)&&targets[0].map!=activeMap&&!PreferLayerEntrance(targets[0],activeMap,entrances)){
   bool Compatible(string a,string b)=>a==b||(a.StartsWith("m60_")&&b.StartsWith("m60_"))||(a.StartsWith("m61_")&&b.StartsWith("m61_"));
   // Claude 2026-11-01 (ticket 20261101-094940): every m60 tile is "compatible", so from Leyndell a Liurnia goal took the Forbidden Lands
   // lift 11001610 (its far end 3.2 km from the goal); the request became that lift call, the planner found no route and no grace hint was
   // shown. In the open world the lift's far end must be within 1 km of the goal, otherwise the planner's grace hand-over is the way.
   var goal=targets[0];
   bool Near(string m,float[] p){if(!(m.StartsWith("m60_")||m.StartsWith("m61_"))||!goal.map.StartsWith(m[..4]))return true;var a=WorldMapFrame.Origin(m);var b=WorldMapFrame.Origin(goal.map);double dx=p[0]+a[0]-goal.position[0]-b[0],dz=p[2]+a[2]-goal.position[2]-b[2];return dx*dx+dz*dz<=1000.0*1000.0;}
   var transfer=liftSources.Where(l=>LiftState(l,sample) is "a" or "b" or "moving").Where(l=>!activeMap.StartsWith("m60_")||!sample.TryGetProperty("position",out var pp)||Math.Abs(pp.GetProperty("y").GetSingle()-(Compatible(activeMap,l.fromMap)?l.fromPosition:l.toPosition)[1])<=50).FirstOrDefault(l=>l.fromMap!=l.toMap&&((Compatible(activeMap,l.fromMap)&&Compatible(targets[0].map,l.toMap)&&Near(l.toMap,l.toPosition))||(Compatible(activeMap,l.toMap)&&Compatible(targets[0].map,l.fromMap)&&Near(l.fromMap,l.fromPosition))));
   if(transfer!=null){bool from=Compatible(activeMap,transfer.fromMap);targets=new[]{new WorldTarget(targets[0].id,from?transfer.fromMap:transfer.toMap,from?transfer.fromPosition:transfer.toPosition,"lift_call_"+LiftState(transfer,sample))};}
  }
  targets=EntranceOperations.Resolve(targets,sample,entranceOperations,out entranceHint);
  lock(gate)openEntranceFlags=entranceOperations.Where(o=>o.openFlag!=null).Select(o=>o.openFlag!).Concat(passageFlags).Concat(liftSources.Where(l=>!string.IsNullOrWhiteSpace(l.unlockFlag)&&l.unlockFlag!="0").Select(l=>l.unlockFlag!)).Select(f=>Done(sample,f)?f:sample.TryGetProperty("flags",out var sf)&&sf.TryGetProperty(f,out var sv)&&sv.ValueKind==JsonValueKind.False?"!"+f:null).Where(f=>f!=null).Select(f=>f!).Distinct().ToArray();
  routingToEntrance=false;if(targets.Length==0||!LinkedLiftRoutes.Supports(targets[0],activeMap))targets=ResolveEntrance(targets,activeMap,entrances,out routingToEntrance,ladderPosition);if(sample.TryGetProperty("position",out var location))targets=GuideAccessStages.Resolve(targets,activeMap,new[]{location.GetProperty("x").GetSingle(),location.GetProperty("y").GetSingle(),location.GetProperty("z").GetSingle()},accessStages);targets=targets.Select(t=>t with{bounds=t.kind=="visit_entry"?null:t.kind=="side_stair_approach"?corridors.FirstOrDefault(r=>r.stepIds.Contains("native.grace.71004")&&r.bounds.map==t.map)?.bounds:corridors.FirstOrDefault(r=>r.stepIds.Contains(t.id)&&r.bounds.map==t.map)?.bounds}).ToArray();targets=targets.Select(t=>t with{policy=visitPolicies.GetValueOrDefault(t.id)}).ToArray();if(targets.FirstOrDefault()?.policy?.mode=="instructions_only"){visitNavigationWarning="本段访问路线待核对：保留收集目标与入口说明，暂不绘制猜测通路。";targets=Array.Empty<WorldTarget>();}transitionKind=targets.FirstOrDefault()?.kind??"";
  var authoredRecovery=graceTargetSources.Where(t=>DoneFast(sample,t.flag)).Select(t=>new RecoveryGrace(t.flag,recoveryTitles.GetValueOrDefault(t.stepId,t.stepId),t.map,t.position));
  offline.SetRecoveryGraces(nativeRecovery.Candidates(targets.FirstOrDefault()).Where(g=>DoneFast(sample,g.flag)).Concat(authoredRecovery).DistinctBy(g=>g.flag).ToArray());
  var vfNow=Environment.TickCount64;
  var vfKey=(targets.FirstOrDefault()?.id??"")+"|"+activeMap;
  Dictionary<string,bool?>? videoFlags=null;
  if(vfKey!=lastVideoFlagsKey||vfNow-lastVideoFlagsMs>=500){
   lastVideoFlagsKey=vfKey;lastVideoFlagsMs=vfNow;
   videoFlags=SampleFlags.CurrentFlags is {} cachedFlags?new Dictionary<string,bool?>(cachedFlags,StringComparer.Ordinal):sample.TryGetProperty("flags",out var vf)&&vf.ValueKind==JsonValueKind.Object?vf.EnumerateObject().ToDictionary(x=>x.Name,x=>x.Value.ValueKind==JsonValueKind.True?(bool?)true:x.Value.ValueKind==JsonValueKind.False?(bool?)false:null):new Dictionary<string,bool?>();
  }
  var prefetchCandidates=ExtractPrefetchMaps(activeMap,upcomingSteps,targetMapsByStep);
  var maxSegs=RouteChainBuilder.MaxSegmentsFor(RouteChainBuilder.OrderDebugMode);
  var lookaheadList=new List<ChainLookaheadCandidate>(maxSegs);
  if(targets.Length>0){
   lookaheadList.Add(new ChainLookaheadCandidate(targets[0],stepList.Length>0?stepList[0].title:""));
   foreach(var up in upcomingSteps.Skip(1)){
    if(lookaheadList.Count>=maxSegs)break;
    if(up.instructionOnly||!targetsByStepId.TryGetValue(up.id,out var uEntries)||uEntries.Length==0)continue;
    var uPick=uEntries.FirstOrDefault(p=>TargetPending(up.plan,p.flag,uEntries.Length,sample))??uEntries[0];
    lookaheadList.Add(new ChainLookaheadCandidate(new WorldTarget(uPick.stepId,uPick.map,uPick.position,uPick.kind,policy:visitPolicies.GetValueOrDefault(uPick.stepId)),up.title));
   }
  }
  lock(gate){if(videoFlags!=null)videoRouteFlags=videoFlags;mechanisms.Update(activeMap,sample,selectedLifts,selectedLadders);selected=targets;chainCandidates=lookaheadList.ToArray();upcomingPrefetchMaps=prefetchCandidates;currentMap=activeMap;currentPosition=hasSamplePosition?(float[])ladderPosition.Clone():null;updated=Stopwatch.GetTimestamp();}
 }
 internal static bool PreferLayerEntrance(WorldTarget target,string map,DungeonEntrance[] entries)=>entries.Any(e=>e.entryEnabled&&e.interiorMap==target.map&&e.targetMinY is float min&&target.position[1]>=min&&map.StartsWith(e.map[..4],StringComparison.Ordinal));
 internal static WorldTarget[] ResolveEntrance(WorldTarget[] targets,string map,DungeonEntrance[] entrances,out bool entrance,float[]? position=null){
  entrance=false;if(targets.Length==0)return targets;
  bool Inside(DungeonEntrance e)=>position is {Length:3}&&e.exitRegions?.Any(b=>b.map==map&&position.Zip(b.min,(x,n)=>x>=n).All(x=>x)&&position.Zip(b.max,(x,n)=>x<=n).All(x=>x))==true;
  var special=entrances.FirstOrDefault(e=>e.entryEnabled&&e.interiorMap==targets[0].map&&e.goalIds?.Contains(targets[0].id)==true);
  // The same streamed map can contain disconnected entrances (tutorial floor
  // versus the beach-only talisman ledge). Leaving via a real exit is required.
  if(targets[0].map==map&&(special==null||special.exitRegions==null||Inside(special)))return targets;
  var exit=entrances.Where(e=>e.exitEnabled&&e.interiorMap==map&&e.interiorPosition?.Length==3&&(e.exitRegions==null||Inside(e))&&(e.exitGoalIds==null||e.exitGoalIds.Contains(targets[0].id))).OrderByDescending(e=>e.exitRegions!=null).ThenByDescending(e=>e.exitGoalIds!=null).FirstOrDefault();
  if(exit!=null){entrance=true;return new[]{new WorldTarget(targets[0].id,exit.exteriorExitPosition is {Length:3}?exit.map:map,exit.exteriorExitPosition is {Length:3}?exit.exteriorExitPosition:exit.interiorPosition!,"exit")};}
  var entry=entrances.Where(e=>e.entryEnabled&&e.interiorMap==targets[0].map&&(e.goalIds==null||e.goalIds.Contains(targets[0].id))&&(e.targetMinY==null||targets[0].position[1]>=e.targetMinY)&&map.StartsWith(e.map[..4],StringComparison.Ordinal)).OrderByDescending(e=>e.goalIds!=null).FirstOrDefault();
  if(entry==null)return targets;
  // The planner joins both walking legs for a native map conversion. Keep the real goal
  // when there is one applicable mouth or an explicit goal-bound entrance.
  if(position is {Length:3} && entry.interiorPosition is {Length:3} && (entry.transformRow.HasValue || entry.sharedFrame) && entry.targetMinY==null){
   bool uniqueMouth=entry.goalIds?.Contains(targets[0].id)==true || entrances.Count(e=>e.entryEnabled && e.interiorMap==entry.interiorMap && map.StartsWith(e.map[..4],StringComparison.Ordinal))==1;
   if(uniqueMouth)return targets;
  }
  entrance=true;return new[]{new WorldTarget(targets[0].id,entry.map,entry.position,"entrance")};
 }
 static bool Done(JsonElement sample,string id)=>sample.TryGetProperty(id.StartsWith("geo|")?"geometry":"flags",out var f)&&f.TryGetProperty(id.StartsWith("geo|")?id[4..]:id,out var v)&&v.ValueKind==JsonValueKind.True;
 static bool DoneFast(JsonElement sample,string id)=>SampleFlags.GetFlagOrGeometry(sample,id)==true;
 internal static bool TargetPending(GoalPlan? plan,string flag,int count,JsonElement sample)=>plan?.mode is "region_arrival" or ShopStock.Mode or BellBearingsHeld.Mode?!Acceptance.Matches(plan!,sample):count==1&&plan?.mode is "all_flags_true" or "any_flags_true"?!Acceptance.Matches(plan,sample):plan?.mode=="flag_false"?Done(sample,flag):!Done(sample,flag);
 public static WorldTarget ReturnTarget(VisitAnchor anchor)=>new("visit.return:"+anchor.id,anchor.map,anchor.position,"walk_return");
 public void SetReturnTarget(VisitAnchor anchor,JsonElement sample){
  // Refresh gates without filtering an already-collected waypoint out.
  SetTargets(Array.Empty<GuideStep>(),sample,anchor);
 }
 public void SetAnnotations(NearbyResult nearby,JsonElement sample){
  lock(gate){selectedAnnotations=nearby.annotations;annotationsUpdated=Stopwatch.GetTimestamp();currentMap=sample.GetProperty("map").GetString()??"";combatHidden=combatGate.Hidden(sample,Environment.TickCount64);gameMenuOpen=!sample.TryGetProperty("ui",out var ui)||!ui.TryGetProperty("known",out var known)||known.ValueKind!=JsonValueKind.True||ui.GetProperty("menuOpen").GetBoolean()||MenuVisibility.HudSuppressed(sample);}
  var nbNow=Environment.TickCount64;
  var nbKey=$"{currentMap}|{nearby.candidates}|{nearby.groundState}|{nearby.annotations.Length}|{nearby.watchIds.Length}";
  if(nbKey!=lastNearbyWriteKey||nbNow-lastNearbyWriteMs>=500){
   lastNearbyWriteKey=nbKey;lastNearbyWriteMs=nbNow;
   var payload=JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,map=currentMap,nearby.candidates,nearby.groundState,nearby.annotations,nearby.watchIds});
   HudUiPerf.WriteTextAtomicAsync(Path.Combine(Hud.Root,"nearby-collectibles-status.json"),payload);
  }
 }
 bool externalHidden;
 public void SetExternalHidden(bool hidden){lock(gate)externalHidden=hidden;}
 public void ClearTargets(){visitNavigationWarning="";missingWorldTargets="";lock(gate){selected=Array.Empty<WorldTarget>();updated=0;}}
 public void ToggleNearby(){Reload();Settings=Settings with{nearbyItems=!Settings.nearbyItems};var temp=settingsPath+".tmp";File.WriteAllText(temp,JsonSerializer.Serialize(Settings,new JsonSerializerOptions{WriteIndented=true}));File.Move(temp,settingsPath,true);if(Settings.nearbyItems){attemptedPid=0;EnsureBackend();}}
 public void Toggle(){Reload();Settings=Settings with{enabled=!Settings.enabled};var temp=settingsPath+".tmp";File.WriteAllText(temp,JsonSerializer.Serialize(Settings,new JsonSerializerOptions{WriteIndented=true}));File.Move(temp,settingsPath,true);if(Settings.enabled){attemptedPid=0;EnsureBackend();}}
 public void EnsureBackend(){
  if(disposed||connected||(!Settings.enabled&&!Settings.pathDots&&!Settings.nearbyItems)||Interlocked.CompareExchange(ref loadRunning,1,0)!=0)return;
  _=Task.Run(async()=>{try{
   using var game=KnownBuilds.FirstLiveGame();if(game==null||game.Id==attemptedPid)return;attemptedPid=game.Id;
   var loader=Path.GetFullPath(Path.Combine(Hud.Root,"../elden-ground-guide/loader-bin/GroundMarkerLoader.exe"));if(!File.Exists(loader)){LastError="地面标记组件尚未安装";return;}
   using var process=new Process{StartInfo=new ProcessStartInfo(loader){UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true}};
   if(!process.Start()){LastError="地面标记组件未能启动";return;}
   var stdout=process.StandardOutput.ReadToEndAsync();var stderr=process.StandardError.ReadToEndAsync();await process.WaitForExitAsync(stop.Token);
   var output=await stdout;var error=await stderr;if(process.ExitCode!=0)LastError=string.IsNullOrWhiteSpace(error)?output:error;
  }catch(OperationCanceledException){}catch(Exception e){LastError=e.Message;}finally{Interlocked.Exchange(ref loadRunning,0);}});
 }
 void Reload(){try{if(File.Exists(settingsPath))Settings=JsonSerializer.Deserialize<WorldMarkerSettings>(File.ReadAllText(settingsPath))??new();if(string.IsNullOrEmpty(Settings.routeStyle))Settings=Settings with{routeStyle="cyan_arrows"};if(!Valid(Settings))Settings=new();}catch{Settings=new();}}
 static bool Valid(WorldMarkerSettings s)=>s.mode is "off" or "targets" or "probe_line" or "probe_ground" or "probe_targets"&&IsKnownRouteStyle(s.routeStyle)&&s.depthMode is null or <=3&&float.IsFinite(s.width)&&s.width>=0.15f&&s.width<=1.5f&&float.IsFinite(s.offset)&&s.offset>=0.005f&&s.offset<=0.15f&&float.IsFinite(s.yawOffset)&&Math.Abs(s.yawOffset)<=7&&float.IsFinite(s.rayAbove)&&s.rayAbove>=0.1f&&s.rayAbove<=3&&float.IsFinite(s.rayBelow)&&s.rayBelow>=0.2f&&s.rayBelow<=8&&float.IsFinite(s.maxSurfaceDelta)&&s.maxSurfaceDelta>=0.1f&&s.maxSurfaceDelta<=6&&float.IsFinite(s.probeBaseY)&&Math.Abs(s.probeBaseY)<=3&&(s.probeTargetStepIds?.Length??0)<=3&&float.IsFinite(s.arrowScale)&&s.arrowScale>=0.3f&&s.arrowScale<=0.8f&&(s.routeMaps?.Length??0)<=8&&s.arrowCount>=1&&s.arrowCount<=1024;
 OfflineRoute? activeVideoRoute;bool videoRouteActive;Dictionary<string,bool?> videoRouteFlags=new();
 internal static bool HasRouteForDisplay(OfflineRoute? planned,OfflineRoute? video)=>planned!=null||video!=null;
 JsonElement? TrialRoute(WorldTarget[] targets){
  activeVideoRoute=null;videoRouteActive=false;
  try{IReadOnlyDictionary<string,bool?> flags;int? slot;lock(gate){flags=videoRouteFlags;slot=navigationSlot;}activeVideoRoute=VideoRouteCatalog.Resolve(Hud.Root,targets,flags,slot);if(activeVideoRoute!=null){videoRouteActive=true;return JsonSerializer.SerializeToElement(activeVideoRoute);}}catch(Exception e){LastError="视频线路未加载："+e.Message;}
  try{using var doc=JsonDocument.Parse(File.ReadAllText(Path.Combine(Hud.Root,"trial-navigation.json")));var v=doc.RootElement;if(targets.Length==0||!v.GetProperty("enabled").GetBoolean()||v.GetProperty("goalId").GetString()!=targets[0].id||v.GetProperty("map").GetString()!=targets[0].map||v.GetProperty("expiresAt").GetDateTimeOffset()<=DateTimeOffset.UtcNow)return null;return v.Clone();}catch{return null;}
 }
 async Task Run(){
  while(!stop.IsCancellationRequested){
   try{
    using var pipe=new NamedPipeServerStream("EldenGuideWorldMarkers-v45",PipeDirection.Out,1,PipeTransmissionMode.Byte,PipeOptions.Asynchronous|PipeOptions.CurrentUserOnly);
    await pipe.WaitForConnectionAsync(stop.Token);connected=true;
    while(pipe.IsConnected&&!stop.IsCancellationRequested){
     Reload();TraversalSpring[] springs;string[] springUnknownFlags;WorldAnnotation[] annotations;bool annotationsFresh;WorldTarget[] targets;ChainLookaheadCandidate[] lookahead;string[] prefetchMaps;TraversalLadder[] ladders;WorldLift[] lifts;WorldDoor[] doors;WorldMovingPassage[] movingPassages;string[] entranceFlags,skippedDoorOperations;string renderMap;bool fresh,hideForCombat,hideForMenu,hideForRemote,liveTarget;long topologyRevision;lock(gate){springs=selectedSprings;springUnknownFlags=unknownSpringFlags;renderMap=currentMap;annotationsFresh=annotationsUpdated!=0&&Stopwatch.GetElapsedTime(annotationsUpdated)<TimeSpan.FromSeconds(1.5);annotations=annotationsFresh?selectedAnnotations:Array.Empty<WorldAnnotation>();topologyRevision=mechanisms.Revision;hideForCombat=combatHidden;hideForRemote=remoteWorldHidden;hideForMenu=gameMenuOpen||externalHidden;targets=selected;lookahead=chainCandidates;prefetchMaps=upcomingPrefetchMaps;ladders=selectedLadders;lifts=selectedLifts;doors=selectedDoors;movingPassages=selectedMoving;entranceFlags=openEntranceFlags;skippedDoorOperations=suppressedDoorOperations;liveTarget=selectedLiveTarget;fresh=updated!=0&&Stopwatch.GetElapsedTime(updated)<TimeSpan.FromSeconds(3);}
     var s=Settings;var game=KnownBuilds.FirstLiveGame();var gameId=game?.Id;var foreground=game!=null&&game.MainWindowHandle!=IntPtr.Zero&&GetForegroundWindow()==game.MainWindowHandle;var minimized=game!=null&&RenderGate.Minimized(game.MainWindowHandle);game?.Dispose();
     if(s.mode=="probe_targets")targets=library?.targets.Where(t=>(s.probeTargetStepIds??Array.Empty<string>()).Contains(t.stepId)).Take(3).Select(t=>new WorldTarget(t.stepId,t.map,t.position,"diagnostic")).ToArray()??Array.Empty<WorldTarget>();
     if(!fresh||hideForRemote)targets=Array.Empty<WorldTarget>();
     var trialRoute=TrialRoute(targets);offline.SetPrimaryTitle(lookahead.Length>0?lookahead[0].title:"");offline.Update(s.pathDots&&!hideForRemote&&trialRoute==null?targets:Array.Empty<WorldTarget>(),lifts,topologyRevision,s.localNavigation,ladders,doors,entranceFlags,skippedDoorOperations,gameId+":"+navigationSlot+":"+MechanismRevision.TopologyScope(renderMap),movingPassages,liveTarget);if(s.pathDots&&!hideForRemote&&trialRoute==null&&fresh){offline.ScheduleLookahead(lookahead,lifts,ladders,doors,entranceFlags,skippedDoorOperations,movingPassages);offline.SchedulePrefetch(renderMap,prefetchMaps,entranceFlags);}var offlineRoute=hideForRemote?null:offline.Current;var chainedExtras=hideForRemote?Array.Empty<RouteSegment>():offline.ExtraSegments;LastRoute=hideForRemote?null:(activeVideoRoute??offlineRoute);LastRouteSegments=hideForRemote?Array.Empty<RouteSegment>():(activeVideoRoute!=null?new[]{RouteChainBuilder.FromRoute(activeVideoRoute,lookahead.Length>0?lookahead[0].title:"",0)}:offline.ChainedSegments);
     targets=WorldMapFrame.AlignWithRoute(renderMap,targets,activeVideoRoute??offlineRoute);


     if(!s.nearbyItems||hideForRemote)annotations=Array.Empty<WorldAnnotation>();
     var summonIndicators=(!hideForRemote&&(s.pathDots||s.enabled||s.nearbyItems))?NpcSummonSigns.Indicators(targets,summonSigns,videoRouteFlags):Array.Empty<WorldAnnotation>();
     var approachIndicators=(!hideForRemote&&s.pathDots)?PickupApproaches.Indicators(targets,pickupApproaches):Array.Empty<WorldAnnotation>();
     if(summonIndicators.Length>0||approachIndicators.Length>0)annotations=summonIndicators.Concat(approachIndicators).Concat(annotations).Take(NearbyCollectibles.Limit).ToArray();
     var (enabled,reason)=RenderGate.Decide(s.enabled||s.pathDots||s.nearbyItems,hideForMenu,fresh,annotationsFresh,minimized,hideForCombat,s.pathDots||CurrentTerrainAllowed||annotations.Length>0,targets.Length,HasRouteForDisplay(offlineRoute,activeVideoRoute),hideForRemote);
     if(reason!=renderReason||(DateTime.UtcNow-renderDiagnosticAt).TotalSeconds>=1){
      if(renderReason!=reason)renderReasonSince=Environment.TickCount64;renderReason=reason;renderDiagnosticAt=DateTime.UtcNow;
      var diagnostic=JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,goal=targets.FirstOrDefault()?.id,map=renderMap,reason,enabled,gameForeground=foreground,gameMinimized=minimized,topologyRevision,planner=offline.State,planningSeconds=offline.PlanningSeconds,waitingReason=offline.WaitReason,waitingSeconds=offline.WaitSeconds,stateSeconds=offline.StateSeconds,points=(activeVideoRoute??offlineRoute)?.points.Length??0,chainSegments=chainedExtras.Length+1,chainPts=LastRouteSegments.Sum(x=>x.points?.Length??0),chainDebug=offline.ChainDebug,routeGoal=(activeVideoRoute??offlineRoute)?.goalId,springCatalogCount=springSources.Length,springSelectedCount=springs.Length,springUnknownFlags,movingPassages});
      try{File.WriteAllText(Path.Combine(Hud.Root,"navigation-render-status.json"),diagnostic);if(reason=="drawing_ready")File.WriteAllText(Path.Combine(Hud.Root,"last-active-navigation-render.json"),diagnostic);}catch(IOException){}
     }
     var hideForYondu=yonduWatcher.IsActive();
     var wireEnabled=enabled&&!hideForYondu;
     var wirePathDots=s.pathDots&&!hideForYondu;
     var wireOfflineBase=hideForYondu?null:offlineRoute;
     var wireOfflineRoute=hideForYondu?null:FilterWireOfflineRoute(wireOfflineBase);
     var wireTrialRoute=hideForYondu?(JsonElement?)null:trialRoute;
     var displayStyle=trailShuffle.Resolve(s,wireEnabled&&!hideForCombat,targets.FirstOrDefault()?.id,offlineRoute?.goalId,trialRoute.HasValue);
     var (routeStyle,routeVisualStyle)=RouteStyleForWire(displayStyle);
     var data=JsonSerializer.SerializeToUtf8Bytes(new{schema=45,waterSurfaceCues=true,combatHidden=hideForCombat,offlineRoute=wireOfflineRoute,trialRoute=wireTrialRoute,session=session+":"+topologyRevision,sequence=++sequence,enabled=wireEnabled,localNavigation=s.localNavigation,mode=s.mode,s.anchorRevision,s.depthMode,s.rayFilter,s.width,s.offset,s.yawOffset,s.rayAbove,s.rayBelow,s.maxSurfaceDelta,s.probeBaseY,s.arrowScale,s.arrowCount,pathDots=wirePathDots,routeStyle,routeVisualStyle,springs,ladders=ladders.Take(64).ToArray(),lifts=lifts.Where(l=>!l.stateOnly).OrderBy(l=>l.map==renderMap?0:1).Take(64).ToArray(),routeMaps=s.routeMaps??Array.Empty<string>(),targets,annotations});
     if(data.Length>262144)throw new Exception("世界标记消息过长");
     await pipe.WriteAsync(BitConverter.GetBytes(data.Length),stop.Token);await pipe.WriteAsync(data,stop.Token);await pipe.FlushAsync(stop.Token);LastError="";
     await Task.Delay(250,stop.Token);
    }
   }catch(OperationCanceledException){break;}catch(Exception e){LastError=e.Message;}finally{connected=false;}
   try{await Task.Delay(500,stop.Token);}catch(OperationCanceledException){break;}
  }
 }
 // Match elden-ground-guide Control::valid() whitelist (src/lib.rs:82); strip non-ground wire actions (e.g. waygate) so the DLL never disconnects.
 static readonly HashSet<string> WireSupportedActionKinds=new(StringComparer.Ordinal){"drop","drop_move","jump","step_jump","mount_jump","walk_gap","entrance","lift_a","lift_b","ladder","spring"};
 internal static OfflineRoute? FilterWireOfflineRoute(OfflineRoute? route){
  if(route==null||route.actions.Length==0)return route;
  var kept=route.actions.Where(a=>a!=null&&a.kind!=null&&WireSupportedActionKinds.Contains(a.kind)).ToArray();
  return kept.Length==route.actions.Length?route:route with{actions=kept};
 }
 public void NotifyPlayerDeath()=>offline.NotifyDeath();
 public IReadOnlyDictionary<string,WorldTargetSource[]> TargetsByStepId=>targetsByStepId;
 public Task<OfflineRoute?> PlanPlaybackLegAsync(PlaybackStep from,PlaybackStep to,CancellationToken ct=default,int timeoutSeconds=30){
  WorldLift[] lifts;TraversalLadder[] ladders;WorldDoor[] doors;string[] flags;string[] supp;WorldMovingPassage[] mov;
  lock(gate){lifts=selectedLifts;ladders=selectedLadders;doors=selectedDoors;flags=openEntranceFlags;supp=suppressedDoorOperations;mov=selectedMoving;}
  return offline.PlanPlaybackLegAsync(
   new WorldTarget(from.id,from.map,from.position,from.kind,policy:visitPolicies.GetValueOrDefault(from.id)),
   new WorldTarget(to.id,to.map,to.position,to.kind,policy:visitPolicies.GetValueOrDefault(to.id)),
   lifts,ladders,doors,flags,supp,mov,ct,timeoutSeconds);
 }
 internal OfflineNavigator DetachNavigator(){ownsOffline=false;return offline;}
 public void Dispose(){if(disposed)return;disposed=true;ClearTargets();stop.Cancel();try{runTask.Wait(1000);}catch{}if(ownsOffline)offline.Dispose();}
 internal static TraversalLadder[] OrderLadders(IEnumerable<TraversalLadder> values,string map,float[] position){
  bool World(string m)=>m.StartsWith("m60_")||m.StartsWith("m61_");
  bool Same(string a,string b)=>a==b||World(a)&&World(b)&&a[..3]==b[..3]||(a is "m12_02_00_00" or "m12_07_00_00")&&(b is "m12_02_00_00" or "m12_07_00_00");
  float[] Point(string m,float[] p){if(!World(m))return p;var origin=WorldMapFrame.Origin(m);return new[]{p[0]+origin[0],p[1],p[2]+origin[2]};}
  var here=Point(map,position);
  double Distance(TraversalLadder l){if(!Same(map,l.map))return double.MaxValue;double D(float[] p)=>p.Zip(here,(a,b)=>(double)(a-b)*(a-b)).Sum();return Math.Min(D(Point(l.map,l.from)),D(Point(l.map,l.to)));}
  // Planner receives every enabled ladder. Only V44's render payload is capped,
  // with local interaction points first; distant maps must not consume its slots.
  return values.OrderBy(Distance).ToArray();
 }
 static void CompoundTargetTests(){
  var p=new GoalPlan("交谈并领取奖励","all_flags_true","1,2","fixture","");
  var partial=JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{{"1",true},{"2",false}}});
  var full=JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{{"1",true},{"2",true}}});
  if(!TargetPending(p,"1",1,partial)||TargetPending(p,"1",1,full)||TargetPending(p,"1",2,partial))throw new Exception("Partial NPC/reward condition removed its single navigation target or resurrected a collected multi-point marker");
 }
 static void ContinuousEntranceTests(){
  var exterior="m60_42_35_00";var interior="m18_00_00_00";var pos=new[]{1f,2f,3f};
  var target=new[]{new WorldTarget("ledge",interior,new[]{4f,5f,6f},"item")};
  var generic=new DungeonEntrance(interior,exterior,pos,"fixture",pos,transformRow:140);
  var special=generic with{goalIds=new[]{"ledge"}};
  if(ResolveEntrance(target,exterior,new[]{generic,special},out var via,pos)[0]!=target[0]||via)throw new Exception("Native goal-specific entrance lost its far-side target");
  if(ResolveEntrance(target,exterior,new[]{generic},out via,pos)[0]!=target[0]||via)throw new Exception("Single native dungeon mouth lost its far-side target");
  foreach(var entry in new[]{generic with{interiorPosition=null},generic with{transformRow=null},generic with{targetMinY=0}}){
   if(ResolveEntrance(target,exterior,new[]{entry},out via,pos)[0].kind!="entrance"||!via)throw new Exception("Unverified or layered mouth skipped its staged approach");
  }
  if(ResolveEntrance(target,exterior,new[]{generic,generic with{position=new[]{2f,3f,4f}}},out via,pos)[0].kind!="entrance"||!via)throw new Exception("Ambiguous generic entrances skipped mouth selection");
  // R227 Ticket ext-20261210-114041-92ed4c67: shared-frame dungeon-to-dungeon goal-bound entrance (Ashen Capital manhole m11_05 -> m35_00) keeps far-side target so ERNav emits the first drop into the well.
  var wellTarget=new[]{new WorldTarget("native.pickup.35007030","m35_00_00_00",new[]{-155.68f,-84.424f,-202.077f},"item")};
  var wellEntry=new DungeonEntrance("m35_00_00_00","m11_05_00_00",new[]{-157.85f,-45.49f,-201.18f},"fixture",new[]{-155.68f,-72.34f,-203.28f},exitEnabled:false,entryEnabled:true,goalIds:new[]{"native.pickup.35007030"},sharedFrame:true);
  if(ResolveEntrance(wellTarget,"m11_05_00_00",new[]{wellEntry},out via,new[]{-159.59f,-45.36f,-202.11f})[0]!=wellTarget[0]||via)throw new Exception("Shared-frame manhole entrance truncated well drop at rim");
 }
 static void SeparateEntranceTests(){
  ContinuousEntranceTests();
  var main=new DungeonEntrance("m18_00_00_00","m60_42_36_00",new[]{-3f,94f,-87f},"fixture",new[]{-150f,78f,15f},exteriorExitPosition:new[]{-6f,94f,-81f});
  var beach=new DungeonEntrance("m18_00_00_00","m60_42_35_00",new[]{131f,16f,130f},"fixture",new[]{-16f,0f,-24f},exteriorExitPosition:new[]{132f,16f,129f},goalIds:new[]{"talisman"},exitRegions:new[]{new AccessRegion("m18_00_00_00",new[]{-32f,10.5f,10f},new[]{-28f,16f,26f})});
  var targets=new[]{new WorldTarget("talisman","m18_00_00_00",new[]{-29.7f,12.5f,20f},"item")};var entrances=new[]{main,beach};
  if(ResolveEntrance(targets,"m60_43_35_00",entrances,out _)[0].map!=beach.map)throw new Exception("Beach talisman used main tutorial entrance");
  if(ResolveEntrance(targets,"m18_00_00_00",entrances,out _,new[]{-57f,6f,21f})[0].kind!="exit")throw new Exception("Wrong cavern tried to cross the ledge wall");
  if(ResolveEntrance(targets,"m18_00_00_00",entrances,out _,new[]{-29.7f,12.5f,20f})[0].kind!="item")throw new Exception("Correct beach ledge was routed back outside");
  var next=new[]{new WorldTarget("next","m60_42_35_00",new float[3],"item")};if(ResolveEntrance(next,"m18_00_00_00",entrances,out _,new[]{-29.7f,12.5f,20f})[0].map!=beach.map)throw new Exception("Beach ledge exit used unreachable main lift");
  var island=main with{interiorMap="m31_15_00_00",map="m60_41_35_00",entryEnabled=false,exteriorExitPosition=new[]{14f,2f,40f},exitGoalIds=new[]{"island-grace"}};
  var front=main with{interiorMap=island.interiorMap};
  var islandTarget=new[]{new WorldTarget("island-grace",island.map,new[]{20f,26f,104f},"grace")};
  if(ResolveEntrance(islandTarget,island.interiorMap,new[]{front,island},out _)[0].map!=island.map)throw new Exception("Island destination routed back to the mainland cave entrance");
  if(ResolveEntrance(new[]{islandTarget[0] with{id="mainland-goal"}},island.interiorMap,new[]{front,island},out _)[0].map!=front.map)throw new Exception("Destination-specific cave exit leaked to another goal");
 }
 static void RouteVisualStyleTests(){
  var original=new WorldMarkerSettings(arrowCount:256,nearbyItems:false,localNavigation:false);
  foreach(var id in VisualStyles){
   var chosen=WithRouteDisplayMode(original,id);
   var saved=JsonSerializer.Deserialize<WorldMarkerSettings>(JsonSerializer.Serialize(chosen));
   if(!Valid(chosen)||saved!=chosen||chosen!=(original with{pathDots=true,routeStyle=id}))throw new Exception("Trail settings changed or failed to round-trip for "+id);
   var hidden=WithRouteDisplayMode(chosen,"off");
   if(hidden.pathDots||hidden.routeStyle!=id||WithRouteDisplayMode(hidden,hidden.routeStyle)!=chosen)throw new Exception("Trail toggle lost "+id);
   var (routeStyle,routeVisualStyle)=RouteStyleForWire(chosen.routeStyle);
   var wire=JsonSerializer.SerializeToElement(new{routeStyle,routeVisualStyle});
   if(wire.GetProperty("routeStyle").GetString()!="grace_guidance"||wire.GetProperty("routeVisualStyle").GetString()!=id)throw new Exception("Trail compatibility mapping failed for "+id);
  }
  foreach(var id in new[]{"cyan_arrows","grace_guidance","grace_particles","starry_grace"}){
   var wire=RouteStyleForWire(id);
   if(wire.routeStyle!=id||wire.routeVisualStyle!=null)throw new Exception("Legacy trail changed for "+id);
  }
  var shuffled=WithRouteDisplayMode(original,ShuffleMode);
  if(!Valid(shuffled)||JsonSerializer.Deserialize<WorldMarkerSettings>(JsonSerializer.Serialize(shuffled))!=shuffled)
   throw new Exception("Shuffle setting did not persist");
  var off=WithRouteDisplayMode(shuffled,"off");
  if(off.pathDots||WithRouteDisplayMode(off,off.routeStyle)!=shuffled)throw new Exception("Lost shuffle while hidden");
  var deck=new TrailShuffle(new Random(947));
  var allowed=new[]{
   "starry_grace","grace_wind","moonwing","emberbloom","erdtree_leaf","spirit_hoof","storm_hawk",
   "glint_spindle","spirit_jelly","magma_serpent","gleam_scarab","ghost_skiff","eclipse_halo",
  "cloud_ray","mirror_rift","astral_river"
  };
  if(allowed.Length!=16||allowed.Distinct().Count()!=16||!allowed.SequenceEqual(ShuffleStyles))throw new Exception("Unexpected shuffle pool");
  if(deck.Resolve(shuffled,false,"hidden","hidden",false)!="starry_grace"||
     deck.Resolve(shuffled,true,"waiting",null,false)!="starry_grace")
   throw new Exception("Shuffle advanced before the first visible route");
  string? previous=null;
  for(int round=0;round<64;round++){
   var seen=new HashSet<string>();
   for(int i=0;i<allowed.Length;i++){
    var goal="goal"+i;
    var id=deck.Resolve(shuffled,true,goal,i%2==0?goal:null,i%2!=0);
    if(!seen.Add(id)||previous==id||!allowed.Contains(id))throw new Exception("Invalid shuffled trail "+id);
    var wire=RouteStyleForWire(id);
    if((wire.routeVisualStyle??wire.routeStyle)!=id)throw new Exception("Shuffle wire changed "+id);
    if(deck.Resolve(shuffled,false,"hidden","hidden",false)!=id||deck.Resolve(off,true,"off","off",false)!=id||
       deck.Resolve(shuffled,true,null,null,false)!=id||deck.Resolve(shuffled,true,"next",goal,false)!=id||
       deck.Resolve(shuffled,true,goal,null,false)!=id||deck.Resolve(shuffled,true,goal,null,true)!=id||
       deck.Resolve(shuffled,true,goal,goal,false)!=id)throw new Exception("Shuffle advanced during a replan or visibility change");
    var manual=i==0?"cyan_arrows":allowed[i];
    if(deck.Resolve(WithRouteDisplayMode(original,manual),true,"manual","manual",false)!=manual||
       deck.Resolve(shuffled,true,goal,goal,false)!=id)throw new Exception("Manual choice or saved draw lost");
    previous=id;
   }
  }
 }
 public static void Tests(){RouteVisualStyleTests();MovingPassageState.Tests();LiveTrackedTargetTracker.Tests();SeparateEntranceTests();CompoundTargetTests();var many=Enumerable.Range(0,80).Select(i=>new TraversalLadder("remote"+i,"m10_00_00_00",new float[3],new[]{0f,6f,0f},"0","0")).Append(new TraversalLadder("local","m60_42_54_00",new float[3],new[]{0f,6f,0f},"0","0"));var ordered=OrderLadders(many,"m60_42_54_00",new float[3]);if(ordered.Length!=81||ordered[0].id!="local")throw new Exception("Planner ladder list truncated or local render ladder omitted");WorldMapFrame.Tests();var layerEntries=new[]{new DungeonEntrance("m12_07_00_00","m60_45_36_00",new float[]{-41,-64,79},"test",new float[]{599,-494,975},-700,false)};var upper=new WorldTarget("nokron","m12_07_00_00",new float[]{621,-516,1026},"item");var lower=upper with{position=new float[]{800,-922,1143}};if(!PreferLayerEntrance(upper,"m60_34_49_00",layerEntries)||PreferLayerEntrance(lower,"m60_34_49_00",layerEntries))throw new Exception("Layered entrance chose well for Nokron or crater for Siofra");if(ResolveEntrance(new[]{upper},"m60_34_49_00",layerEntries,out _)[0].map!="m60_45_36_00")throw new Exception("Nokron crater entrance missing");PickupApproaches.Tests();DoorTopology.Tests();EntranceOperations.Tests();NavigationCombatGate.Tests();GuideAccessStages.Tests();var lift=new TraversalLift("test","m32_00_00_00","m32_00_00_00",new float[]{0,0,0},new float[]{0,30,0},"1","2","0");if(LiftState(lift,JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{{"1",true},{"2",false}}}))!="a"||LiftState(lift,JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{{"1",false},{"2",true}}}))!="moving"||LiftState(lift,JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>()}))!="unknown")throw new Exception("Elevator state unknown/moving/docked gates failed");var gatedLift=lift with{unlockFlag="3"};
 if(LiftState(gatedLift,JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{{"1",true},{"2",false},{"3",false}}}))!="locked"||LiftState(gatedLift,JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{{"1",true},{"2",false}}}))!="unknown"||LiftState(gatedLift,JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{{"1",true},{"2",false},{"3",true}}}))!="a"||LiftState(lift with{unlockFlag=null},JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{{"1",true},{"2",false}}}))!="unknown")throw new Exception("Locked/unverified elevator treated as usable");
 if(LoadLifts().Any(l=>l.unlockFlag==null))throw new Exception("Elevator unlock metadata incomplete");
 // Tickets 20261205-163917-1de47f22 & 20261205-165054-01c5a46d: live lift-unlock plate vs call lever routing
 var cliffLift=new TraversalLift("lift:10001520","m10_00_00_00","m10_00_00_00",new[]{-264.98f,98.45f,90.60f},new[]{-273.39f,-16.99f,86.17f},"10000520","10000522","10000524",new[]{-268.462f,-16.990f,85.659f},"b");
 var cliffStep=new GuideStep("stormveil.shortcut.cliff-lift","从崖底解锁返回城墙塔的升降机",new GoalPlan("","flag_true","10000524","",""),"ready",true,true,true,Array.Empty<string>(),Array.Empty<string>());
 var cliffTgt=new[]{new WorldTarget("stormveil.shortcut.cliff-lift","m10_00_00_00",cliffLift.toPosition,"mechanism")};
 var atBottomSample=JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{{"10000520",false},{"10000522",false},{"10000524",false}}});
 var rBottom=ResolveLiftMechanismTarget(cliffStep,cliffTgt,new[]{cliffLift},atBottomSample,out var hBottom);
 if(Math.Abs(rBottom[0].position[0]-(-268.462f))>0.01f||!hBottom.Contains("踩点"))throw new Exception("Lift docked at bottom must target pressure plate, got "+rBottom[0].position[0]);
 var atTopSample=JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{{"10000520",true},{"10000522",false},{"10000524",false}}});
 var rTop=ResolveLiftMechanismTarget(cliffStep,cliffTgt,new[]{cliffLift},atTopSample,out var hTop);
 if(Math.Abs(rTop[0].position[0]-(-273.39f))>0.01f||!hTop.Contains("踏空"))throw new Exception("Lift docked at top (empty shaft) must target call lever, got "+rTop[0].position[0]);
 var unkLiftSample=JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{}});
 var rUnk=ResolveLiftMechanismTarget(cliffStep,cliffTgt,new[]{cliffLift},unkLiftSample,out _);
 if(Math.Abs(rUnk[0].position[0]-(-273.39f))>0.01f)throw new Exception("Unknown lift state must fail-safe to call lever");
 var testTargets=new[]{new WorldTarget("first","m32_00_00_00",new float[]{1,2,3},"item")};var entry=LoadEntrances();var outside=ResolveEntrance(testTargets,"m60_42_32_00",entry,out var via);if(!via||outside.Length!=1||outside[0].id!="first"||outside[0].map!="m60_43_33_00")throw new Exception("Exterior approach missing");var tomb=ResolveEntrance(new[]{new WorldTarget("tomb.grace","m30_00_00_00",new float[]{0,0,0},"grace")},"m60_43_34_00",entry,out via);if(!via||tomb[0].position[1]<66||tomb[0].id!="tomb.grace")throw new Exception("Tombsward entrance height lost");var exitTest=ResolveEntrance(new[]{new WorldTarget("next","m60_42_32_00",new float[]{1,2,3},"item")},"m31_02_00_00",entry,out via);if(!via||exitTest[0].kind!="exit"||exitTest[0].map!="m31_02_00_00")throw new Exception("Cave exit route missing");var caveTest=ResolveEntrance(new[]{new WorldTarget("tombc.grace","m31_02_00_00",new float[]{0,0,0},"grace")},"m60_43_34_00",entry,out via);if(!via||caveTest[0].position[1]<0)throw new Exception("Tombsward cave outdoor connection missing");var inside=ResolveEntrance(testTargets,"m32_00_00_00",entry,out via);if(via||inside[0].map!="m32_00_00_00")throw new Exception("Interior target not restored");ResolveEntrance(testTargets,"m61_42_32_00",entry,out via);if(via)throw new Exception("Entrance crossed worlds");if(!Valid(new WorldMarkerSettings(true))||!Valid(new WorldMarkerSettings(true,routeStyle:"grace_guidance"))||!Valid(new WorldMarkerSettings(true,routeStyle:"grace_particles"))||!Valid(new WorldMarkerSettings(true,routeStyle:"starry_grace"))||NormalizeRouteStyle("starry_grace")!="starry_grace"||NormalizeRouteStyle("grace_particles")!="grace_particles"||NormalizeRouteStyle("grace_guidance")!="grace_guidance"||NormalizeRouteStyle("bad")!="cyan_arrows"||Valid(new WorldMarkerSettings(routeStyle:"unknown_style"))||Valid(new WorldMarkerSettings(width:float.NaN))||Valid(new WorldMarkerSettings(depthMode:99))||Valid(new WorldMarkerSettings(mode:"execute")))throw new Exception("世界标记设置边界失效");var legacyDecoded=JsonSerializer.Deserialize<WorldMarkerSettings>("{\"enabled\":true,\"pathDots\":true}");if(legacyDecoded?.routeStyle!="cyan_arrows")throw new Exception("旧版配置缺少 routeStyle 时未默认回退到青色箭头");var settings=new WorldMarkerSettings(true);if(!IsComplexTerrain("m31_15_00_00",settings)||!IsComplexTerrain("m10_00_00_00",settings)||!IsComplexTerrain("m21_00_00_00",settings))throw new Exception("复杂地下城未启用");if(IsComplexTerrain("m60_41_35_00",settings)||IsComplexTerrain("m61_42_35_00",settings)||IsComplexTerrain("",settings))throw new Exception("普通野外误启用");if(!IsComplexTerrain("m61_42_35_00",settings with{complexOutdoorMaps=new[]{"m61_42_35_00"}}))throw new Exception("已核定DLC复杂地区未启用");var gateSample=JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{{"1",true},{"2",false}}});if(!LadderEndEnabled("2",gateSample)||LadderEndEnabled("1",gateSample)||LadderEndEnabled("3",gateSample))throw new Exception("Ladder unknown/disabled state was treated as available");  var distRoute=new OfflineRoute("g","m13_00_00_00",new[]{100f,0f,50f},new[]{new[]{0f,0f,0f},new[]{100f,0f,0f},new[]{100f,0f,50f}},1,1,Array.Empty<OfflineAction>(),"","ernav_primary"!=null?null:null,"ernav_primary","法姆·亚兹拉");
  var remStart=ComputeRemainingMeters("m13_00_00_00",new[]{8f,0f,0f},distRoute,null);
  if(remStart is not double rs0||Math.Abs(rs0-142.0)>0.05||FormatRemainingDistanceSuffix(remStart,false)!=" · 距目的地 142 米"||FormatRemainingDistanceSuffix(remStart,true)!=" · 142 m")throw new Exception("Remaining route distance >=10m formatting mismatch: "+remStart);
  var remNear=ComputeRemainingMeters("m13_00_00_00",new[]{100f,0f,45.5f},distRoute,null);
  if(remNear is not double rn0||Math.Abs(rn0-4.5)>0.05||FormatRemainingDistanceSuffix(remNear,false)!=" · 距目的地 4.5 米"||FormatRemainingDistanceSuffix(remNear,true)!=" · 4.5 m")throw new Exception("Remaining route distance <10m formatting mismatch: "+remNear);
  var remFallback=ComputeRemainingMeters("m13_00_00_00",new[]{0f,0f,0f},null,new WorldTarget("g","m13_00_00_00",new[]{3f,4f,0f},"item"));
  if(remFallback is not double rf0||Math.Abs(rf0-5.0)>0.05||ComputeRemainingMeters("m11_00_00_00",new[]{0f,0f,0f},distRoute,null)!=null)throw new Exception("Remaining distance fallback or cross-map guard failed");
  var prevLang=Environment.GetEnvironmentVariable("WITCHERGUIDE_LANG");
  var coldZh=FormatColdInitStatus(12.4,"building_ow_shards",false);
  var coldEn=FormatColdInitStatus(12.4,"loading_dungeon_cache",true);
  if(!coldZh.Contains("正在初始化离线导航地图")||!coldZh.Contains("12 秒")||!coldZh.Contains("建立大世界索引"))throw new Exception("ZH cold init status mismatch: "+coldZh);
  if(!coldEn.Contains("Initializing offline navigation map")||!coldEn.Contains("elapsed 12s")||!coldEn.Contains("building dungeon mesh"))throw new Exception("EN cold init status mismatch: "+coldEn);
  // R212 (Tickets 04eafb55 & 9b0c4e0c): timeout retry status text + upcoming cross-map prefetch extraction
  var retryZh=FormatTimeoutRetryStatus(2,3,false);var retryEn=FormatTimeoutRetryStatus(2,3,true);
  if(!retryZh.Contains("自动重试中")||!retryZh.Contains("2/3"))throw new Exception("ZH timeout retry status mismatch: "+retryZh);
  if(!retryEn.Contains("auto-retrying")||!retryEn.Contains("2/3"))throw new Exception("EN timeout retry status mismatch: "+retryEn);
  // 2026-12-22: FilterWireOfflineRoute strips unsupported wire action kinds (e.g. waygate) while keeping in-memory actions intact.
  var rawWaygateRoute=new OfflineRoute("wg","m60_39_51_00",new[]{1f,2f,3f},new[]{new[]{0f,0f,0f},new[]{1f,2f,3f}},1,1,new[]{new OfflineAction(new[]{0f,0f,0f},new[]{1f,2f,3f},"spring"),new OfflineAction(new[]{0f,0f,0f},new[]{1f,2f,3f},"waygate")});
  var wireWg=FilterWireOfflineRoute(rawWaygateRoute)!;
  if(wireWg.actions.Length!=1||wireWg.actions[0].kind!="spring"||rawWaygateRoute.actions.Length!=2)throw new Exception("Wire action filter failed to strip waygate or mutated source route");
  var pfSteps=new[]{
   new GuideStep("near.ow","nearby",null,"ready",true,true,true,Array.Empty<string>(),Array.Empty<string>()),
   new GuideStep("source.w18-78.1","Four Belfries Siofra",null,"ready",true,true,true,Array.Empty<string>(),Array.Empty<string>()),
   new GuideStep("liurnia.academy","Academy",null,"ready",true,true,true,Array.Empty<string>(),Array.Empty<string>()),
   new GuideStep("far.ow","Caelid",null,"ready",true,true,true,Array.Empty<string>(),Array.Empty<string>()),
  };
  var pfMapIndex=new Dictionary<string,string[]>{
   {"near.ow",new[]{"m60_34_46_00"}},
   {"source.w18-78.1",new[]{"m12_02_00_00"}},
   {"liurnia.academy",new[]{"m14_00_00_00"}},
   {"far.ow",new[]{"m60_49_38_00"}},
  };
  var pfExtracted=ExtractPrefetchMaps("m60_33_46_00",pfSteps,pfMapIndex);
  if(pfExtracted.Length!=3||pfExtracted[0]!="m12_02_00_00"||pfExtracted[1]!="m14_00_00_00"||pfExtracted[2]!="m60_49_38_00")throw new Exception("Upcoming cross-map prefetch extraction mismatch: "+string.Join(",",pfExtracted));
  // R212r2: L2 overworld grace maps (e.g., m60_08_12_02 = t34_49) must normalize to L0 before distance check (never falsely treated as 60+ tiles away)
  if(NormalizeTileMapId("m60_08_12_02",new[]{180.06f,272.87f,-196.56f})!="m60_34_49_00")throw new Exception("L2 overworld position normalization mismatch");
  var l2Steps=new[]{
   new GuideStep("near.l2","Road to Manor Grace",null,"ready",true,true,true,Array.Empty<string>(),Array.Empty<string>()),
   new GuideStep("far.l2","Caelid L2 Grace",null,"ready",true,true,true,Array.Empty<string>(),Array.Empty<string>()),
  };
  var l2MapIndex=new Dictionary<string,string[]>{
   {"near.l2",new[]{"m60_08_12_02"}},
   {"far.l2",new[]{"m60_12_09_02"}},
  };
  var l2Extracted=ExtractPrefetchMaps("m60_34_48_00",l2Steps,l2MapIndex);
  if(l2Extracted.Length!=1||l2Extracted[0]!="m60_50_38_00")throw new Exception("L2 overworld prefetch normalization/skip failed: "+string.Join(",",l2Extracted));
  // Codex P1-06 & P2-02: step #8 lookahead must not be truncated at 5, and video-route ready status must be localized in EN with zero CJK
  var eightSteps=Enumerable.Range(1,8).Select(i=>new GuideStep($"s{i}",$"Step {i}",null,"ready",true,true,true,Array.Empty<string>(),Array.Empty<string>())).ToArray();
  var eightMapIndex=new Dictionary<string,string[]>{{"s1",new[]{"m60_33_46_00"}},{"s2",new[]{"m60_33_46_00"}},{"s3",new[]{"m60_33_46_00"}},{"s4",new[]{"m60_33_46_00"}},{"s5",new[]{"m60_33_46_00"}},{"s6",new[]{"m60_33_46_00"}},{"s7",new[]{"m60_33_46_00"}},{"s8",new[]{"m14_00_00_00"}}};
  var slicedEight=SliceUpcomingPrefetchSteps(eightSteps);
  if(slicedEight.Length!=8)throw new Exception("SliceUpcomingPrefetchSteps truncated 8-step lookahead to "+slicedEight.Length);
  var pfEight=ExtractPrefetchMaps("m60_33_46_00",slicedEight,eightMapIndex);
  if(pfEight.Length!=1||pfEight[0]!="m14_00_00_00")throw new Exception("Step #8 unique dungeon prefetch candidate missed: "+string.Join(",",pfEight));
  // v0.2.31 (Ticket #515): 16-step lookahead catches upcoming dungeon maps even earlier (e.g. during boss approach / fight)
  var sixteenSteps=Enumerable.Range(1,16).Select(i=>new GuideStep($"s{i}",$"Step {i}",null,"ready",true,true,true,Array.Empty<string>(),Array.Empty<string>())).ToArray();
  var sixteenMapIndex=Enumerable.Range(1,15).ToDictionary(i=>$"s{i}",_=>new[]{"m60_33_46_00"});
  sixteenMapIndex["s16"]=new[]{"m10_00_00_00"};
  var slicedSixteen=SliceUpcomingPrefetchSteps(sixteenSteps);
  if(slicedSixteen.Length!=16)throw new Exception("v0.2.31 #515 SliceUpcomingPrefetchSteps truncated 16-step lookahead to "+slicedSixteen.Length);
  var pfSixteen=ExtractPrefetchMaps("m60_33_46_00",slicedSixteen,sixteenMapIndex);
  if(pfSixteen.Length!=1||pfSixteen[0]!="m10_00_00_00")throw new Exception("v0.2.31 #515 Step #16 dungeon prefetch candidate missed: "+string.Join(",",pfSixteen));
  // Ticket #576: inside a dungeon (m30_03), do not leapfrog past intermediate overworld steps (m60_33_47) into a distant mega-dungeon (m12_02)
  var catacombMapIndex=new Dictionary<string,string[]>{{"s1",new[]{"m30_03_00_00"}},{"s2",new[]{"m30_03_00_00"}},{"s3",new[]{"m60_33_47_00"}},{"s4",new[]{"m60_33_47_00"}},{"s5",new[]{"m12_02_00_00"}}};
  var pfCatacomb=ExtractPrefetchMaps("m30_03_00_00",sixteenSteps.Take(5),catacombMapIndex);
  if(pfCatacomb.Length!=1||pfCatacomb[0]!="m60_33_47_00")throw new Exception("Ticket #576 dungeon must not leapfrog overworld into distant dungeon: "+string.Join(",",pfCatacomb));
  var directDungeonIndex=new Dictionary<string,string[]>{{"s1",new[]{"m12_02_00_00"}},{"s2",new[]{"m12_03_00_00"}}};
  var pfDirect=ExtractPrefetchMaps("m12_02_00_00",sixteenSteps.Take(2),directDungeonIndex);
  if(pfDirect.Length!=1||pfDirect[0]!="m12_03_00_00")throw new Exception("Direct dungeon-to-dungeon prefetch without overworld must remain enabled: "+string.Join(",",pfDirect));
  var vidEn=FormatVideoRouteReadyStatus(true);var vidZh=FormatVideoRouteReadyStatus(false);
  if(vidEn.Any(c=>c>=0x4E00&&c<=0x9FFF)||!vidEn.Contains("Route ready")||!vidZh.Contains("视频线"))throw new Exception("Video route ready status i18n mismatch: "+vidEn+" / "+vidZh);
  var tmpLangDir=Path.Combine(Path.GetTempPath(),"wg-lang-test-"+Guid.NewGuid().ToString("N"));
  Directory.CreateDirectory(tmpLangDir);
  try{
   SetEnglishUi(true,tmpLangDir);if(!IsEnglishUi())throw new Exception("SetEnglishUi(true) did not activate EN");
   Environment.SetEnvironmentVariable("WITCHERGUIDE_LANG",null);LoadSavedUiLanguage(tmpLangDir);if(!IsEnglishUi())throw new Exception("LoadSavedUiLanguage did not reload EN");
   SetEnglishUi(false,tmpLangDir);if(IsEnglishUi())throw new Exception("SetEnglishUi(false) did not activate ZH");
  }finally{Environment.SetEnvironmentVariable("WITCHERGUIDE_LANG",prevLang);try{Directory.Delete(tmpLangDir,true);}catch{}}
  var tmpYonduDir=Path.Combine(Path.GetTempPath(),"wg-yondu-test-"+Guid.NewGuid().ToString("N"));
  Directory.CreateDirectory(tmpYonduDir);
  var tmpYonduFile=Path.Combine(tmpYonduDir,"ui-visibility.json");
  try{
   var w=new YonduCinematicWatcher(tmpYonduFile,5000);
   if(w.IsActive(100000))throw new Exception("Missing ui-visibility.json must default to false");
   File.WriteAllText(tmpYonduFile,"{\"yonduCinematicActive\":true,\"atMs\":100000}");
   if(!w.IsActive(102000))throw new Exception("Fresh yonduCinematicActive=true must return true");
   if(w.IsActive(105001))throw new Exception("Stale (>5000ms) yonduCinematicActive=true must default to false");
   File.WriteAllText(tmpYonduFile,"{\"yonduCinematicActive\":false,\"atMs\":103000}");
   File.SetLastWriteTimeUtc(tmpYonduFile,DateTime.UtcNow.AddSeconds(2));
   if(w.IsActive(103500))throw new Exception("yonduCinematicActive=false must immediately restore visibility");
   File.WriteAllText(tmpYonduFile,"{\"atMs\":104000}");
   File.SetLastWriteTimeUtc(tmpYonduFile,DateTime.UtcNow.AddSeconds(4));
   if(w.IsActive(104100))throw new Exception("Missing yonduCinematicActive field must default to false");
   File.WriteAllText(tmpYonduFile,"{bad json");
   File.SetLastWriteTimeUtc(tmpYonduFile,DateTime.UtcNow.AddSeconds(6));
   if(w.IsActive(104100))throw new Exception("Corrupt ui-visibility.json must default to false");
  }finally{try{Directory.Delete(tmpYonduDir,true);}catch{}}
  File.WriteAllText(Path.Combine(Hud.Root,"world-marker-bridge-tests.json"),"{\"passed\":15,\"failed\":0}");}
 [DllImport("user32.dll")]static extern IntPtr GetForegroundWindow();
}




