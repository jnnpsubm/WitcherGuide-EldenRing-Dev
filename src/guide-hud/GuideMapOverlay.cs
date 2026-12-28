using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Windows;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Threading;
using System.Globalization;

namespace GuideTestHud;
sealed record GuideMapPoint(string stepId,string flag,string title,double u,double v,int page,double height,string map,string kind,string sourceId,string accuracy,string? whenFlag=null,string? unlessFlag=null);
sealed record GuideMapTargets(int schemaVersion,string exeHash,List<GuideMapPoint> points,List<string> missing);

// The projection is a C# port of MapForGoblins goblin_projection.hpp::project_screen.
// It draws OUR marks over the real map; it never reads or mutates user marker slots.
sealed class GuideMapOverlay:Window {
 readonly MapCanvas canvas=new();readonly DispatcherTimer timer;
 readonly GuideMapTargets targets;readonly Dictionary<string,List<GuideMapPoint>> pointsByStepId=new(StringComparer.Ordinal);readonly Dictionary<string,GuideMapPoint> graceFallbackByFlag=new(StringComparer.Ordinal);
 readonly WorldToMapProjector projector;
 MapViewMemory? reader;DateTime retry=DateTime.MinValue,lastTargets=DateTime.MinValue,lastDiagnostic=DateTime.MinValue;
 List<GuideMapPoint> selected=new();int missing;bool stopping;public string LastError{get;private set;}="";
 bool traversalEnabled;readonly List<GuideMapPoint> traversalPoints=new();
 readonly List<GuideMapPoint> ngExtraPoints=new();
 readonly List<GuideMapPoint> playbackPoints=new();
 OfflineRoute? activeRoute;IReadOnlyList<RouteSegment> activeSegments=Array.Empty<RouteSegment>();string livePlayerMap="";float[]? livePlayerPos;IReadOnlyList<EnRouteItem> enRouteItems=Array.Empty<EnRouteItem>();MapRouteConfig routeConfig=new();string lastRouteSig="";
 string lastOverlayExtraSig="";
 public GuideMapTargets TargetsData=>targets;
 public bool TryProjectWorld(string map,double x,double z,out double u,out double v,out int page)=>projector.TryProject(map,x,z,out u,out v,out page);
 public void SetNgExtraPoints(IReadOnlyList<GuideMapPoint>? pts){
  var list=pts??Array.Empty<GuideMapPoint>();
  var sig=$"ng:{list.Count}";
  if(sig==lastOverlayExtraSig&&ngExtraPoints.Count==list.Count)return;
  lastOverlayExtraSig=sig;ngExtraPoints.Clear();ngExtraPoints.AddRange(list);renderVersion++;
 }
 public void SetPlaybackPoints(GuideMapPoint? from,GuideMapPoint? to){
  int prev=playbackPoints.Count;
  var prevSig=string.Join("|",playbackPoints.Select(p=>$"{p.stepId}:{p.title}:{p.u:F1},{p.v:F1}"));
  var nextList=new List<GuideMapPoint>(2);
  if(from!=null)nextList.Add(from);
  if(to!=null)nextList.Add(to);
  var nextSig=string.Join("|",nextList.Select(p=>$"{p.stepId}:{p.title}:{p.u:F1},{p.v:F1}"));
  if(prev==nextList.Count&&prevSig==nextSig)return;
  playbackPoints.Clear();playbackPoints.AddRange(nextList);renderVersion++;
 }
 public bool IsMapOpen=>lastDrawnView!=null&&IsVisible;
 readonly NpcSummonSign[] summonSigns=NpcSummonSigns.Load();
 internal const int ClosedPollMs=200;
 internal const int OpenPollMs=33;
 internal static int AdaptivePollIntervalMs(bool hasView)=>hasView?OpenPollMs:ClosedPollMs;
 internal static bool ShouldRedraw(MapView? prevView,MapView nextView,double prevL,double prevT,double prevW,double prevH,double l,double t,double w,double h,long prevVer,long nextVer,bool wasVisible){
  if(!wasVisible||prevView==null||!prevView.Equals(nextView)||prevVer!=nextVer)return true;
  return Math.Abs(prevL-l)>0.5||Math.Abs(prevT-t)>0.5||Math.Abs(prevW-w)>0.5||Math.Abs(prevH-h)>0.5;
 }
 string lastTargetsFingerprint="";
 long renderVersion;
 MapView? lastDrawnView;double lastDrawnL,lastDrawnT,lastDrawnW,lastDrawnH;long lastDrawnVersion=-1;
 public void SetTraversalEnabled(bool enabled){if(traversalEnabled!=enabled){traversalEnabled=enabled;renderVersion++;}}
 public void SetRouteOverlay(OfflineRoute? route,string playerMap,float[]? playerPos,IReadOnlyList<EnRouteItem> items,MapRouteConfig cfg,IReadOnlyList<RouteSegment>? segments=null){
  var segs=segments??Array.Empty<RouteSegment>();
  int segPts=0;for(int i=0;i<segs.Count;i++)segPts+=segs[i].points?.Length??0;
  int pQuantX=playerPos is {Length:3}?(int)MathF.Round(playerPos[0]/2f):0;
  int pQuantZ=playerPos is {Length:3}?(int)MathF.Round(playerPos[2]/2f):0;
  var sig=$"{route?.goalId}|{route?.map}|{route?.points?.Length ?? 0}|{route?.actions?.Length ?? 0}|{segs.Count}:{segPts}|{playerMap}|{pQuantX},{pQuantZ}|{items.Count}|{cfg.preset}|{cfg.worldMapLine}|{cfg.enRouteItems}|{cfg.lineWidthMul:F2}|{cfg.opacity:F2}|{cfg.orderDebugMode}";
  activeRoute=route;activeSegments=segs;livePlayerMap=playerMap;livePlayerPos=playerPos;enRouteItems=items;routeConfig=cfg;
  if(sig!=lastRouteSig){lastRouteSig=sig;renderVersion++;}
 }
 public GuideMapOverlay(){
  targets=JsonSerializer.Deserialize<GuideMapTargets>(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/map-targets.json")))??throw new Exception("Missing map targets");
  if(targets.schemaVersion!=1||targets.points.Any(p=>!double.IsFinite(p.u)||!double.IsFinite(p.v)||p.page is not (0 or 1 or 10)))throw new Exception("Invalid map coordinate data");
  projector=new WorldToMapProjector(targets,Hud.Root);
  foreach(var pt in targets.points){
   if(!pointsByStepId.TryGetValue(pt.stepId,out var bucket)){bucket=new List<GuideMapPoint>();pointsByStepId[pt.stepId]=bucket;}
   bucket.Add(pt);
   if(pt.kind is "navigation" or "grace"&&!string.IsNullOrEmpty(pt.flag)&&!graceFallbackByFlag.ContainsKey(pt.flag))graceFallbackByFlag[pt.flag]=pt;
  }
  try{using var doc=JsonDocument.Parse(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/traversal-landmarks.json")));foreach(var p in doc.RootElement.GetProperty("points").EnumerateArray())traversalPoints.Add(new(p.GetProperty("id").GetString()!,"",UiI18n.T("灵魂气流","Spiritspring"),p.GetProperty("u").GetDouble(),p.GetProperty("v").GetDouble(),p.GetProperty("page").GetInt32(),p.GetProperty("height").GetDouble(),p.GetProperty("map").GetString()!,"traversal",p.GetProperty("id").GetString()!,"game-region-launch"));}catch{}
  Title=UiI18n.T("赐福引路 · 地图标注","GraceTrail · Map Overlay");WindowStyle=WindowStyle.None;ResizeMode=ResizeMode.NoResize;AllowsTransparency=true;Background=Brushes.Transparent;Topmost=true;ShowInTaskbar=false;ShowActivated=false;Focusable=false;IsHitTestVisible=false;Content=canvas;
  SourceInitialized+=(_,_)=>{var h=new WindowInteropHelper(this).Handle;SetWindowLongPtr(h,-20,(IntPtr)(GetWindowLongPtr(h,-20).ToInt64()|0x08000000|0x20|0x80));};
  timer=new DispatcherTimer(DispatcherPriority.Background){Interval=TimeSpan.FromMilliseconds(ClosedPollMs)};timer.Tick+=(_,_)=>Tick();timer.Start();
  Closed+=(_,_)=>{stopping=true;timer.Stop();reader?.Dispose();reader=null;};
 }
 public void SetTargets(IEnumerable<GuideStep> steps,JsonElement sample,IReadOnlyList<RecoveryGrace>? recoveryGraces=null,RecoveryGrace? activeTravelGrace=null){
  var stepList=steps.ToArray();var primary=stepList.FirstOrDefault();
  var ids=TargetIds(stepList);
  var pickedGrace=NearestGraceAdvice.Pick(primary,sample,recoveryGraces,activeTravelGrace);
  var candidatePoints=new List<GuideMapPoint>();
  var fpFlags=new System.Text.StringBuilder(128);
  fpFlags.Append(UiI18n.Language).Append('|').Append(primary?.id??"").Append('|').Append(pickedGrace?.flag??"").Append('|').Append(pickedGrace?.name??"").Append('|');
  foreach(var sid in ids){
   fpFlags.Append(sid).Append(',');
   if(pointsByStepId.TryGetValue(sid,out var bucket))candidatePoints.AddRange(bucket);
  }
  if(!string.IsNullOrWhiteSpace(pickedGrace?.flag)&&graceFallbackByFlag.TryGetValue(pickedGrace.flag,out var fbPt)&&!candidatePoints.Contains(fbPt))candidatePoints.Add(fbPt);
  fpFlags.Append('|');
  var seenFlags=new HashSet<string>(StringComparer.Ordinal);
  void AppendFlag(string? fl){if(string.IsNullOrEmpty(fl)||!seenFlags.Add(fl))return;var st=FlagState(sample,fl);fpFlags.Append(fl).Append('=').Append(st==true?'1':st==false?'0':'?').Append(';');}
  foreach(var pt in candidatePoints){AppendFlag(pt.flag);AppendFlag(pt.whenFlag);AppendFlag(pt.unlessFlag);}
  AppendFlag(pickedGrace?.flag);
  foreach(var st in stepList)if(st.plan?.target is {Length:>0} stTarget&&(ReferenceEquals(st,primary)||st.plan.mode is "all_flags_true" or "any_flags_true"))foreach(var tf in stTarget.Split(','))AppendFlag(tf.Trim());
  if(primary!=null)foreach(var ss in summonSigns)if(ss.stepIds!=null&&Array.IndexOf(ss.stepIds,primary.id)>=0){AppendFlag(ss.whenFlag);AppendFlag(ss.unlessFlag);AppendFlag(ss.summonedFlag);}
  var rya=RyaManorApproach.Resolve(primary?.id,sample);
  var rod=RoderikaRoundtableApproach.Resolve(primary?.id,sample);
  var jarburg=JarburgDiallosApproach.Resolve(primary?.id,sample);
  var fiaReload=FiaThroneReloadApproach.Resolve(primary?.id,sample);
  var npcReload=NpcGraceReloadApproach.Resolve(primary?.id,sample);
  var jar=GreatJarTrialApproach.Resolve(primary?.id,sample);
  var agOut=AcademyGateApproach.ResolveOutside(primary?.id,sample);
  AppendFlag(rod?.GraceFlag);AppendFlag(jarburg?.GraceFlag);AppendFlag(fiaReload?.GraceFlag);AppendFlag(npcReload?.GraceFlag);AppendFlag(agOut?.GraceFlag);
  fpFlags.Append('|').Append(rya?.ToString()??"").Append('|').Append(rod?.Id??"").Append('|').Append(jarburg?.Id??"").Append('|').Append(fiaReload?.Id??"").Append('|').Append(npcReload?.Id??"").Append('|').Append(jar?.Id??"").Append('|').Append(agOut?.StepId??"");
  var fingerprint=fpFlags.ToString();
  lastTargets=DateTime.UtcNow;
  if(fingerprint==lastTargetsFingerprint)return;
  lastTargetsFingerprint=fingerprint;
  missing=ids.Count(id=>!pointsByStepId.ContainsKey(id));
  var compound=stepList.Where(s=>s.plan?.mode is "all_flags_true" or "any_flags_true"&&pointsByStepId.TryGetValue(s.id,out var b)&&b.Count(p=>p.kind is not ("navigation" or "traversal"))==1&&!Acceptance.Matches(s.plan!,sample)).Select(s=>s.id).ToHashSet();
  selected=SelectPoints(candidatePoints,ids,sample,compound,primary?.id,pickedGrace?.flag,pickedGrace?.name);selected.AddRange(NpcSummonSigns.MapPoints(primary?.id,summonSigns,sample));if(UiI18n.IsEnglish)selected=selected.Select(p=>p.kind=="navigation"?p:p with{title=UiI18n.MapPointTitle(p)}).ToList();if(rya!=null){if(primary?.id==RyaManorApproach.TeleportGoal){selected.RemoveAll(p=>p.stepId==RyaManorApproach.TeleportGoal&&p.kind!="navigation");selected.Insert(0,RyaManorApproach.MapPoint(rya,RyaManorApproach.TeleportGoal));}else{selected.RemoveAll(p=>p.stepId==RyaManorApproach.Goal&&p.kind=="grace");selected.Insert(0,RyaManorApproach.MapPoint(rya));}}if(jar!=null){selected.RemoveAll(p=>p.stepId==GreatJarTrialApproach.Goal&&p.kind!="navigation");selected.Insert(0,GreatJarTrialApproach.MapPoint(jar));}if(jarburg!=null){selected.RemoveAll(p=>p.stepId==jarburg.StepId);selected.Insert(0,JarburgDiallosApproach.MapPoint(jarburg));}if(fiaReload!=null){selected.RemoveAll(p=>p.stepId==fiaReload.StepId);selected.Insert(0,FiaThroneReloadApproach.MapPoint(fiaReload));}if(npcReload!=null){selected.RemoveAll(p=>p.stepId==npcReload.StepId);selected.Insert(0,NpcGraceReloadApproach.MapPoint(npcReload));}if(rod!=null){selected.RemoveAll(p=>p.stepId==rod.StepId);selected.Insert(0,RoderikaRoundtableApproach.MapPoint(rod));var rodPool=pointsByStepId.TryGetValue(rod.StepId,out var rb)?rb:(IEnumerable<GuideMapPoint>)candidatePoints;if(!string.IsNullOrWhiteSpace(rod.GraceFlag)&&graceFallbackByFlag.TryGetValue(rod.GraceFlag,out var rfb))rodPool=rodPool.Append(rfb);var rodNav=SelectPoints(rodPool,new HashSet<string>{rod.StepId},sample,null,rod.StepId,rod.GraceFlag,rod.GraceName).FirstOrDefault(p=>p.kind=="navigation");if(rodNav!=null)selected.Add(rodNav);}if(agOut!=null){selected.RemoveAll(p=>p.stepId==agOut.StepId);selected.Insert(0,AcademyGateApproach.MapPoint(agOut));var agPool=pointsByStepId.TryGetValue(agOut.StepId,out var ab)?ab:(IEnumerable<GuideMapPoint>)candidatePoints;if(!string.IsNullOrWhiteSpace(agOut.GraceFlag)&&graceFallbackByFlag.TryGetValue(agOut.GraceFlag,out var afb))agPool=agPool.Append(afb);var agNav=SelectPoints(agPool,new HashSet<string>{agOut.StepId},sample,null,agOut.StepId,agOut.GraceFlag,agOut.GraceName).FirstOrDefault(p=>p.kind=="navigation");if(agNav!=null)selected.Add(agNav);}
  renderVersion++;
 }
 internal static HashSet<string> TargetIds(IEnumerable<GuideStep> steps)=>steps.Take(24).Select(s=>s.id).ToHashSet();
 // Ticket 20261122-145516-f8577250: show at most ONE orange navigation grace on the map for the active primary goal
 // (nearest activated grace; falls back to the 2nd activated grace when the 1st is unlit, or the 1st nearest when none is lit),
 // never listing multiple graces across queued steps or multiple candidates for one step.
 internal static List<GuideMapPoint> SelectPoints(IEnumerable<GuideMapPoint> points,ISet<string> ids,JsonElement sample,ISet<string>? compoundPending=null,string? primaryStepId=null,string? preferredGraceFlag=null,string? preferredGraceTitle=null){
  var all=points as IList<GuideMapPoint> ?? points.ToList();
  var eligible=all.Where(p=>(p.whenFlag==null||FlagTrue(sample,p.whenFlag))&&(p.unlessFlag==null||!FlagTrue(sample,p.unlessFlag))).ToList();
  var nonNav=eligible.Where(p=>p.kind!="navigation"&&ids.Contains(p.stepId)&&(p.kind=="traversal"||compoundPending?.Contains(p.stepId)==true||!FlagTrue(sample,p.flag))).DistinctBy(p=>$"goal:{p.stepId}:{p.sourceId}:{p.page}:{p.u}:{p.v}").ToList();
  var navPool=eligible.Where(p=>p.kind=="navigation"&&(primaryStepId!=null?p.stepId==primaryStepId:ids.Contains(p.stepId))).DistinctBy(p=>p.flag).ToList();
  GuideMapPoint? chosenNav=null;
  if(!string.IsNullOrWhiteSpace(preferredGraceFlag)){
   chosenNav=navPool.FirstOrDefault(p=>p.flag==preferredGraceFlag);
   if(chosenNav==null&&eligible.FirstOrDefault(p=>p.flag==preferredGraceFlag&&p.kind is "navigation" or "grace") is {} fallbackPoint){
    var label=!string.IsNullOrWhiteSpace(preferredGraceTitle)?(preferredGraceTitle.Contains("赐福")?preferredGraceTitle:"最近赐福："+preferredGraceTitle):fallbackPoint.title;
    chosenNav=fallbackPoint with{stepId=primaryStepId??fallbackPoint.stepId,kind="navigation",title=label};
   }
  }
  chosenNav??=navPool.FirstOrDefault(p=>FlagState(sample,p.flag)==true)??navPool.FirstOrDefault();
  if(chosenNav!=null){
   var suffix=FlagState(sample,chosenNav.flag) switch{true=>UiI18n.T("（已激活）"," (Lit)"),false=>UiI18n.T("（未激活）"," (Unlit)"),_=>UiI18n.T("（未确认激活）"," (Unknown)")};
   var navTitle=UiI18n.IsEnglish?UiI18n.MapPointTitle(chosenNav):chosenNav.title;
   nonNav.Add(chosenNav with{title=navTitle+suffix});
  }
  return nonNav;
 }
 internal static bool CanDraw(MapView? view,TimeSpan age,bool foreground,bool minimized,bool allowBackground=false)=>view!=null&&age<=TimeSpan.FromSeconds(3)&&(foreground||allowBackground)&&!minimized;
 static bool FlagTrue(JsonElement sample,string flag)=>FlagState(sample,flag)==true;
 static bool? FlagState(JsonElement sample,string flag)=>SampleFlags.GetFlagOrGeometry(sample,flag);
 public void ClearTargets(){if(selected.Count==0&&lastTargets==DateTime.MinValue&&lastTargetsFingerprint=="")return;selected.Clear();lastTargets=DateTime.MinValue;lastTargetsFingerprint="";renderVersion++;lastDrawnView=null;canvas.Clear();}
 void SetAdaptivePoll(bool hasView){
  var desired=TimeSpan.FromMilliseconds(AdaptivePollIntervalMs(hasView));
  if(timer.Interval!=desired)timer.Interval=desired;
 }
 void Tick(){
  if(stopping)return;
  try{
   if(reader==null){SetAdaptivePoll(false);if(DateTime.UtcNow<retry)return;retry=DateTime.UtcNow.AddSeconds(5);reader=new MapViewMemory();}
   var game=reader.GameWindow;
   var view=reader.ReadView();
   SetAdaptivePoll(view!=null);
   if(!CanDraw(view,DateTime.UtcNow-lastTargets,GetForegroundWindow()==game,IsIconic(game),allowBackground:routeConfig.orderDebugMode||RouteChainBuilder.PlaybackActive||RouteChainBuilder.HoverPreviewActive||ngExtraPoints.Count>0)){lastDrawnView=null;canvas.Clear();if(IsVisible)Hide();return;}
   if(view==null)return;
   if(!GetClientRect(game,out var rect)||rect.right<100||rect.bottom<100)return;
   var origin=new NativePoint();if(!ClientToScreen(game,ref origin))return;
   var dpi=VisualTreeHelper.GetDpi(this);
   var nl=origin.x/dpi.DpiScaleX;var nt=origin.y/dpi.DpiScaleY;var nw=rect.right/dpi.DpiScaleX;var nh=rect.bottom/dpi.DpiScaleY;
   if(ShouldRedraw(lastDrawnView,view,lastDrawnL,lastDrawnT,lastDrawnW,lastDrawnH,nl,nt,nw,nh,lastDrawnVersion,renderVersion,IsVisible)){
    if(Math.Abs(Left-nl)>0.5)Left=nl;
    if(Math.Abs(Top-nt)>0.5)Top=nt;
    if(Math.Abs(Width-nw)>0.5)Width=nw;
    if(Math.Abs(Height-nh)>0.5)Height=nh;
    var composed=traversalEnabled?selected.Concat(traversalPoints):selected;
    if(ngExtraPoints.Count>0)composed=composed.Concat(ngExtraPoints);
    if(playbackPoints.Count>0)composed=composed.Concat(playbackPoints);
    canvas.Set(view,composed.ToList(),missing,nw,nh,projector,activeRoute,livePlayerMap,livePlayerPos,enRouteItems,routeConfig,activeSegments);
    lastDrawnView=view;lastDrawnL=nl;lastDrawnT=nt;lastDrawnW=nw;lastDrawnH=nh;lastDrawnVersion=renderVersion;
    if(!IsVisible)Show();
   }
   LastError="";
   if(DateTime.UtcNow-lastDiagnostic>TimeSpan.FromSeconds(2)){lastDiagnostic=DateTime.UtcNow;HudUiPerf.WriteTextAtomicAsync(Path.Combine(Hud.Root,"map-overlay-status.json"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,mode="map_overlay_read_only",view,selected=selected.Select(p=>new{p.stepId,p.flag,p.page,p.u,p.v}),missing,nativeMarkerWrites=false}));}
  }catch(Exception e){LastError=e.Message;SetAdaptivePoll(false);lastDrawnView=null;canvas.Clear();if(IsVisible)Hide();reader?.Dispose();reader=null;retry=DateTime.UtcNow.AddSeconds(5);if(DateTime.UtcNow-lastDiagnostic>TimeSpan.FromSeconds(3)){lastDiagnostic=DateTime.UtcNow;HudUiPerf.WriteTextAtomicAsync(Path.Combine(Hud.Root,"map-overlay-status.json"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,error=e.Message,nativeMarkerWrites=false}));}}
 }
 internal static Point Project(GuideMapPoint p,MapView v,double width,double height)=>new((p.u-(v.panX+v.midX)/v.zoom)*v.zoom*width/1920+width/2,(p.v-(v.panZ+v.midZ)/v.zoom)*v.zoom*height/1080+height/2);
 sealed class MapCanvas:FrameworkElement {
  MapView? view;List<GuideMapPoint> points=new();int missing;double w,h;
  WorldToMapProjector? projector;OfflineRoute? route;IReadOnlyList<RouteSegment> segments=Array.Empty<RouteSegment>();string playerMap="";float[]? playerPos;IReadOnlyList<EnRouteItem> enRoute=Array.Empty<EnRouteItem>();MapRouteConfig cfg=new();
  public void Set(MapView v,List<GuideMapPoint> p,int m,double width,double height,WorldToMapProjector? proj=null,OfflineRoute? r=null,string pMap="",float[]? pPos=null,IReadOnlyList<EnRouteItem>? er=null,MapRouteConfig? c=null,IReadOnlyList<RouteSegment>? segs=null){view=v;points=p;missing=m;w=width;h=height;projector=proj;route=r;segments=segs??Array.Empty<RouteSegment>();playerMap=pMap;playerPos=pPos;enRoute=er??Array.Empty<EnRouteItem>();cfg=c??new MapRouteConfig();InvalidateVisual();}
  public void Clear(){if(view==null)return;view=null;InvalidateVisual();}
  FormattedText Text(string s,double size,Brush color)=>new(s,CultureInfo.GetCultureInfo(UiI18n.IsEnglish?"en-US":"zh-CN"),FlowDirection.LeftToRight,new Typeface(UiI18n.FontName),size,color,VisualTreeHelper.GetDpi(this).PixelsPerDip);
  protected override void OnRender(DrawingContext dc){
   base.OnRender(dc);if(view==null)return;
   var shown=points.Where(p=>p.page==view.page).ToArray();
   var clusters=new List<(Point pos,List<GuideMapPoint> items)>();
   var margin=w*0.035;var bottom=h*0.88;
   dc.PushClip(new RectangleGeometry(new Rect(margin,h*0.065,w-margin*2,bottom-h*0.065)));
   if(projector!=null&&cfg.preset!="off"&&cfg.worldMapLine){
    MapRoutePainter.DrawWorldMapOverlay(dc,view,w,h,margin,h*0.065,bottom,projector,route,playerMap,playerPos,enRoute,cfg,Text,segments);
   }
   var projected=new List<(Point pos,GuideMapPoint pt)>();
   foreach(var p in shown){
    if(p.u<view.minU||p.u>view.maxU||p.v<view.minV||p.v>view.maxV)continue;
    var pos=Project(p,view,w,h);if(pos.X<margin||pos.X>w-margin||pos.Y<h*.065||pos.Y>bottom)continue;
    if(p.kind=="traversal"){var brush=new SolidColorBrush(Color.FromArgb(135,150,185,188));dc.DrawEllipse(brush,null,pos,2.5,2.5);if(view.zoom>1.5)dc.DrawText(Text(p.title,10,brush),new Point(pos.X+5,pos.Y-5));continue;}
    projected.Add((pos,p));
   }
   clusters.AddRange(ClusterPoints(projected));
   var labelRects=new List<Rect>();
   foreach(var cluster in clusters){
    var pos=cluster.pos;var isSummon=cluster.items.All(p=>p.kind=="npc_summon");var isNgExtra=cluster.items.All(p=>p.kind=="ng_extra");var isPbStart=cluster.items.All(p=>p.kind=="pb_start");var isPbEnd=cluster.items.All(p=>p.kind=="pb_end");var isGraceCluster=cluster.items.Any(p=>p.kind is "navigation" or "grace");var isRoundtableCluster=cluster.items.Any(IsRoundtableHoldPoint);var names=cluster.items.Select(p=>p.title).Distinct().ToArray();var text=Text(string.Join("\n",names),13,isSummon?Brushes.Gold:isNgExtra?Brushes.Violet:isPbStart?Brushes.Lime:isPbEnd?Brushes.DeepSkyBlue:Brushes.White);text.MaxTextWidth=280;
    var label=PlaceLabelBox(pos,text.Width+16,text.Height+12,margin,w,h*0.065,bottom,isGraceCluster&&!isRoundtableCluster,labelRects);
    labelRects.Add(label);
    var ink=isSummon?Brushes.Gold:isNgExtra?new SolidColorBrush(Color.FromRgb(255,77,230)):isPbStart?Brushes.LimeGreen:isPbEnd?new SolidColorBrush(Color.FromRgb(64,232,255)):cluster.items.All(p=>p.kind is "navigation" or "traversal")?Brushes.Orange:Brushes.Cyan;
    var ringR=(isSummon||isNgExtra||isPbStart||isPbEnd)?10.0:8.0;
    dc.DrawLine(new Pen(ink,(isSummon||isNgExtra)?2.0:1.5),pos,LeaderAnchor(pos,label));
    dc.DrawEllipse(new SolidColorBrush(isSummon?Color.FromArgb(235,48,34,6):isNgExtra?Color.FromArgb(235,58,12,52):isPbStart?Color.FromArgb(235,10,48,22):Color.FromArgb(230,12,40,49)),new Pen(ink,(isSummon||isNgExtra||isPbStart||isPbEnd)?3.0:2.5),pos,ringR,ringR);
    dc.DrawEllipse(ink,null,pos,(isSummon||isNgExtra)?3.5:2.5,(isSummon||isNgExtra)?3.5:2.5);
    dc.DrawRoundedRectangle(new SolidColorBrush(isSummon?Color.FromArgb(230,42,30,6):isNgExtra?Color.FromArgb(230,46,10,42):Color.FromArgb(220,15,29,36)),new Pen(new SolidColorBrush(isSummon?Color.FromArgb(230,255,213,79):isNgExtra?Color.FromArgb(230,255,105,235):isPbStart?Color.FromArgb(230,72,240,128):Color.FromArgb(180,64,223,231)),(isSummon||isNgExtra)?1.5:1),label,5,5);
    dc.DrawText(text,new Point(label.X+8,label.Y+6));
   }
   dc.Pop();
   var interior=shown.Any(p=>p.kind=="item"&&(p.map.StartsWith("m30")||p.map.StartsWith("m31")||p.map.StartsWith("m32")));
   var hasRouteLine=cfg.preset!="off"&&cfg.worldMapLine&&route?.points is {Length:>=2};
   var info=UiI18n.T("向导目标 · 青色标注","Guide Targets · Cyan")+(hasRouteLine?UiI18n.T($" · 方案{cfg.preset}路线（绿=同层顺路/黄=略偏/灰=不同层）",$" · Preset {cfg.preset} Route (Green=En-Route/Yellow=Detour/Gray=Other Layer)"):"")+(points.Any(p=>p.kind=="ng_extra")?UiI18n.T(" · 紫红★一周目独有"," · Magenta★NG Only"):"")+(RouteChainBuilder.PlaybackActive?UiI18n.T(" · 单段播放验收（切出可见）"," · Playback (bg visible)"):"")+(RouteChainBuilder.HoverPreviewActive?UiI18n.T(" · 悬停连通预览（Ctrl+K插队）"," · Hover Probe (Ctrl+K prepend)"):"")+(cfg.orderDebugMode?UiI18n.T(" · 调试10段（切出可见）"," · Debug 10 segs (bg visible)"):"")+(points.Any(p=>p.kind=="npc_summon")?UiI18n.T(" · 金色为战前可召唤NPC"," · Gold: Summons"):"")+(points.Any(p=>p.kind is "navigation" or "traversal")?UiI18n.T(" · 橙色为中转赐福与通路"," · Orange: Graces/Paths"):"")+(interior?UiI18n.T(" · 洞内物品需进入对应洞窟"," · Interior items inside dungeon"):"")+(points.Any(p=>p.page!=view.page)?UiI18n.T(" · 另有目标在其他地图层"," · Other layer targets"):"")+(missing>0?UiI18n.T($" · {missing} 项暂缺坐标",$" · {missing} unmapped"):"");
   var legend=Text(info,13,Brushes.Cyan);var box=new Rect(w*.38,h*.05,legend.Width+20,legend.Height+12);dc.DrawRoundedRectangle(new SolidColorBrush(Color.FromArgb(220,15,29,36)),null,box,5,5);dc.DrawText(legend,new Point(box.X+10,box.Y+6));
  }
 }
 internal static List<(Point pos,List<GuideMapPoint> items)> ClusterPoints(IEnumerable<(Point pos,GuideMapPoint pt)> projected){
  // Ticket #474 (20261217-223248-679426f0): keep nearest-grace navigation pins unmerged from nearby item/enemy clusters so the grace always renders its own pin and label.
  var clusters=new List<(Point pos,List<GuideMapPoint> items)>();
  foreach(var (pos,p) in projected){
   if(p.kind is "navigation" or "ng_extra" or "pb_start" or "pb_end"){clusters.Add((pos,new(){p}));continue;}
   var group=clusters.FindIndex(c=>c.items.All(x=>x.kind!="navigation")&&(c.pos-pos).Length<40);
   if(group>=0)clusters[group].items.Add(p);else clusters.Add((pos,new(){p}));
  }
  return clusters;
 }
 internal static bool IsRoundtableHoldPoint(GuideMapPoint p)=>p.map=="m11_10_00_00"||p.flag=="71190";
 internal static Rect PlaceLabelBox(Point pos,double boxW,double boxH,double margin,double w,double topBound,double bottomBound,bool avoidRightGraceTooltip,IReadOnlyList<Rect> existing){
  Rect label;
  if(avoidRightGraceTooltip){
   // Elden Ring's native red grace name tooltip extends to the right (+X) of the grace icon.
   // Place nearest-grace / grace badges to the LEFT of the icon (or ABOVE when near the left margin)
   // so the native grace title is never obscured.
   var leftX=pos.X-boxW-19;
   if(leftX>=margin){
    var y=Math.Clamp(pos.Y-boxH/2,topBound+4,Math.Max(topBound+4,bottomBound-boxH-4));
    label=new Rect(leftX,y,boxW,boxH);
    for(var i=0;i<8&&existing.Any(r=>r.IntersectsWith(label));i++)label.Offset(0,-(label.Height+5));
    if(label.Top<topBound+4){
     label=new Rect(leftX,y,boxW,boxH);
     for(var i=0;i<8&&existing.Any(r=>r.IntersectsWith(label));i++)label.Offset(0,label.Height+5);
    }
   }else{
    var aboveX=Math.Clamp(pos.X-boxW/2,margin,Math.Max(margin,w-margin-boxW-4));
    var aboveY=Math.Max(topBound+4,pos.Y-boxH-22);
    label=new Rect(aboveX,aboveY,boxW,boxH);
    for(var i=0;i<8&&existing.Any(r=>r.IntersectsWith(label));i++)label.Offset(0,-(label.Height+5));
   }
   return label;
  }
  var x=Math.Min(w-margin-boxW-4,pos.X+19);
  var ny=pos.Y-boxH/2;
  label=new Rect(x,ny,boxW,boxH);
  for(var i=0;i<8&&existing.Any(r=>r.IntersectsWith(label));i++)label.Offset(0,label.Height+5);
  return label;
 }
 internal static Point LeaderAnchor(Point pos,Rect label){
  if(label.Right<=pos.X)return new Point(label.Right,label.Y+label.Height/2);
  if(label.Left>=pos.X)return new Point(label.Left,label.Y+label.Height/2);
  if(label.Bottom<=pos.Y)return new Point(label.X+label.Width/2,label.Bottom);
  return new Point(label.X+label.Width/2,label.Top);
 }
 public static void Tests(){
  var p=new GuideMapPoint("a","1","x",100,200,0,0,"m60","item","fixture","fixture");var v=new MapView(100,200,2,100,200,0,0,0,10496,10496);
  var a=Project(p,v,1920,1080);if(Math.Abs(a.X-960)>0.001||Math.Abs(a.Y-540)>0.001)throw new Exception("Map projection center");
  var b=Project(p,v with{panX=200},1920,1080);if(Math.Abs(b.X-860)>0.001)throw new Exception("Map pan wrongly scaled");
  var c=Project(p,v,2560,1440);if(Math.Abs(c.X-1280)>0.001||Math.Abs(c.Y-720)>0.001)throw new Exception("Map DPI projection");
  var d=Project(p with{u=120},v,1920,1080);if(Math.Abs(d.X-a.X-40)>0.001)throw new Exception("Map zoom projection");
  var sample=JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{{"1",true},{"2",false}}});if(!FlagTrue(sample,"1")||FlagTrue(sample,"2")||FlagTrue(sample,"3"))throw new Exception("Map completion filter");
  var list=new[]{p,p with{stepId="b",flag="2"},p with{stepId="c",flag="3"},p with{stepId="d",flag="4"}};
  if(!SelectPoints(list,new HashSet<string>{"a","b","c"},sample).Select(x=>x.stepId).SequenceEqual(new[]{"b","c"}))throw new Exception("Completed marker retained");
  if(!SelectPoints(list,new HashSet<string>{"b","c","d"},sample).Select(x=>x.stepId).SequenceEqual(new[]{"b","c","d"}))throw new Exception("Refill markers not synchronized");
  if(CanDraw(null,TimeSpan.Zero,true,false)||CanDraw(v,TimeSpan.FromSeconds(4),true,false)||CanDraw(v,TimeSpan.Zero,false,false)||CanDraw(v,TimeSpan.Zero,true,true)||!CanDraw(v,TimeSpan.Zero,true,false))throw new Exception("Map visibility lifecycle failed");
  if(list.Append(p with{page=1}).Count(x=>x.page==0)!=4)throw new Exception("Wrong map page");
  var nav=p with{kind="navigation"};var matched=SelectPoints(new[]{nav},new HashSet<string>{"a"},sample);if(matched.Count!=1||!matched[0].title.Contains("已激活"))throw new Exception("Activated transit grace hidden");
  var inactive=SelectPoints(new[]{nav with{flag="2"}},new HashSet<string>{"a"},sample);if(!inactive[0].title.Contains("（未激活）"))throw new Exception("Inactive transit grace did not report 未激活");
  var unknown=SelectPoints(new[]{nav with{flag="3"}},new HashSet<string>{"a"},sample);if(!unknown[0].title.Contains("未确认激活"))throw new Exception("Unknown transit grace assumed unlocked");
  var group=Enumerable.Range(1,8).Select(i=>new GuideStep("g"+i,"",null,"ready",true,true,true,Array.Empty<string>(),Array.Empty<string>())).ToArray();var groupIds=TargetIds(group);if(groupIds.Count!=8||SelectPoints(Enumerable.Range(1,8).Select(i=>p with{stepId="g"+i,flag=i.ToString()}),groupIds,sample).Count!=7)throw new Exception("Same-site markers truncated to three");
  if(SelectPoints(new[]{nav,nav with{stepId="b"}},new HashSet<string>{"a","b"},sample).Count!=1)throw new Exception("Shared transit grace duplicated for a collection group");
  // Ticket 20261122-145516-f8577250: single active navigation grace per primary goal
  var multiStepNavs=new[]{p with{stepId="b",flag="2"},p with{stepId="c",flag="3"},nav with{stepId="b",flag="1",title="最近赐福：一号"},nav with{stepId="c",flag="2",title="最近赐福：二号"}};
  var primaryOnly=SelectPoints(multiStepNavs,new HashSet<string>{"b","c"},sample,primaryStepId:"b").Where(x=>x.kind=="navigation").ToArray();
  if(primaryOnly.Length!=1||primaryOnly[0].flag!="1")throw new Exception("Queued step navigation grace leaked onto map: "+primaryOnly.Length);
  var multiCand=new[]{nav with{stepId="b",flag="2",title="最近赐福：近但未点亮"},nav with{stepId="b",flag="1",title="最近赐福：次近已点亮"}};
  var fallbackSecond=SelectPoints(multiCand,new HashSet<string>{"b"},sample,primaryStepId:"b").Where(x=>x.kind=="navigation").ToArray();
  if(fallbackSecond.Length!=1||fallbackSecond[0].flag!="1"||!fallbackSecond[0].title.Contains("已激活"))throw new Exception("Unlit nearest grace did not fall back to second activated grace");
  var allUnlit=new[]{nav with{stepId="b",flag="2",title="最近赐福：第一未点亮"},nav with{stepId="b",flag="4",title="最近赐福：第二未知"}};
  var singleUnlit=SelectPoints(allUnlit,new HashSet<string>{"b"},sample,primaryStepId:"b").Where(x=>x.kind=="navigation").ToArray();
  if(singleUnlit.Length!=1||singleUnlit[0].flag!="2")throw new Exception("Multiple unlit graces listed instead of single nearest grace");
  var crossGracePool=new[]{nav with{stepId="b",flag="2",title="最近赐福：未点亮"},p with{stepId="other-grace",flag="1",kind="grace",title="次近赐福"}};
  var preferredCross=SelectPoints(crossGracePool,new HashSet<string>{"b"},sample,primaryStepId:"b",preferredGraceFlag:"1",preferredGraceTitle:"次近赐福").Where(x=>x.kind=="navigation").ToArray();
  if(preferredCross.Length!=1||preferredCross[0].flag!="1"||!preferredCross[0].title.Contains("次近赐福")||!preferredCross[0].title.Contains("已激活"))throw new Exception("Preferred activated fallback grace was not projected onto map");
  // R226 Perf: adaptive polling interval (200ms map closed / 33ms map open) + no-op redraw suppression
  if(AdaptivePollIntervalMs(false)!=ClosedPollMs||AdaptivePollIntervalMs(true)!=OpenPollMs||ClosedPollMs<150||OpenPollMs>50)throw new Exception("Adaptive map polling interval contract failed");
  if(!ShouldRedraw(null,v,0,0,1920,1080,0,0,1920,1080,0,1,false))throw new Exception("First open frame must redraw");
  if(ShouldRedraw(v,v,0,0,1920,1080,0,0,1920,1080,1,1,true))throw new Exception("Identical open map frame falsely triggered redraw");
  if(!ShouldRedraw(v,v with{panX=101},0,0,1920,1080,0,0,1920,1080,1,1,true))throw new Exception("Pan change failed to trigger redraw");
  if(!ShouldRedraw(v,v,0,0,1920,1080,10,0,1920,1080,1,1,true))throw new Exception("Window bounds change failed to trigger redraw");
  if(!ShouldRedraw(v,v,0,0,1920,1080,0,0,1920,1080,1,2,true))throw new Exception("Target version change failed to trigger redraw");
  if(!ShouldRedraw(v,v,0,0,1920,1080,0,0,1920,1080,1,1,false))throw new Exception("Re-opening hidden map overlay must redraw");
  // R235: Grace/nearest-grace map badges stay left (or above near left margin) to avoid covering Elden Ring's right-side native red grace tooltip
  var normalRect=PlaceLabelBox(new Point(700,500),180,30,67,1920,70,950,false,Array.Empty<Rect>());
  if(normalRect.Left<=700)throw new Exception("Normal item map label must remain on right side");
  var graceLeftRect=PlaceLabelBox(new Point(700,500),220,30,67,1920,70,950,true,Array.Empty<Rect>());
  if(graceLeftRect.Right>=700||Math.Abs(LeaderAnchor(new Point(700,500),graceLeftRect).X-graceLeftRect.Right)>0.01)throw new Exception("Grace map label must sit to the left of grace pin to avoid native right-side tooltip");
  var graceEdgeRect=PlaceLabelBox(new Point(110,500),220,30,67,1920,70,950,true,Array.Empty<Rect>());
  if(graceEdgeRect.Bottom>=500)throw new Exception("Grace map label near left margin must fall back above grace pin");
  // Roundtable Hold inset sits at bottom-left of the world map; place its badge to the right (open ocean) without affecting other graces
  var rtGrace=nav with{map="m11_10_00_00",flag="71190",title="大赐福（已激活）"};
  if(!IsRoundtableHoldPoint(rtGrace)||IsRoundtableHoldPoint(nav))throw new Exception("Roundtable Hold special-case predicate mismatch");
  var rtRect=PlaceLabelBox(new Point(290,820),220,36,67,1920,70,950,avoidRightGraceTooltip:false,Array.Empty<Rect>());
  if(rtRect.Left<=290)throw new Exception("Roundtable Hold label must sit to the right of the bottom-left inset");
  // Ticket #474 (20261217-223248-679426f0): nearest-grace navigation pin within 40px of item pins must stay in its own cluster
  var clustered=ClusterPoints(new[]{(new Point(500,500),p with{stepId="item1",kind="enemy-guaranteed"}),(new Point(512,534),nav with{stepId="item1",flag="76910",title="最近赐福：惩罚要塞（后方）（已激活）"})});
  if(clustered.Count!=2||clustered[1].items.Count!=1||clustered[1].items[0].kind!="navigation")throw new Exception("Nearest-grace navigation pin was swallowed into nearby item cluster");
  File.WriteAllText(Path.Combine(Hud.Root,"map-overlay-tests.json"),"{\"passed\":28,\"failed\":0}");
 }
 [StructLayout(LayoutKind.Sequential)]struct NativeRect{public int left,top,right,bottom;}
 [StructLayout(LayoutKind.Sequential)]struct NativePoint{public int x,y;}
 [DllImport("user32.dll")]static extern bool GetClientRect(IntPtr h,out NativeRect r);
 [DllImport("user32.dll")]static extern bool ClientToScreen(IntPtr h,ref NativePoint p);
 [DllImport("user32.dll")]static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")]static extern bool IsIconic(IntPtr h);
 [DllImport("user32.dll",EntryPoint="GetWindowLongPtrW")]static extern IntPtr GetWindowLongPtr(IntPtr h,int i);
 [DllImport("user32.dll",EntryPoint="SetWindowLongPtrW")]static extern IntPtr SetWindowLongPtr(IntPtr h,int i,IntPtr v);
}
