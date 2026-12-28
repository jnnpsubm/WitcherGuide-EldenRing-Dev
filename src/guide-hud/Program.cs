using System;
using System.Diagnostics;
using System.IO;
using System.IO.Pipes;
using System.Linq;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Threading;
using Forms=System.Windows.Forms;

namespace GuideTestHud;
static class Program {
 static void CaptureTrajectory(string[] args){
  var a=Array.IndexOf(args,"--trajectory-capture");var root=Path.GetFullPath(args[a+1]);
  using var d=JsonDocument.Parse(File.ReadAllText(args[a+2]));
  using var recorder=new TrajectoryRecorder(root,d.RootElement);
  System.Threading.Thread.Sleep(Math.Clamp(int.Parse(args[a+3]),1,120)*1000);recorder.Dispose();TrajectoryRecorder.DrainAll(1500);
 }

 [STAThread]static void Main(string[] args){
  var issueFixtureAt=Array.IndexOf(args,"--test-issue-protocol");if(issueFixtureAt>=0){IssueBridgeTests.ProtocolFixture(args[issueFixtureAt+1],args[issueFixtureAt+2]);return;}
  if(args.Contains("--test-issue-bridge")){IssueBridgeTests.Run();return;}
  if(args.Contains("--test-trajectory-faults")){TrajectoryTests.Faults();return;}
  if(args.Contains("--test-trajectory")){TrajectoryTests.Run();return;}
  if(args.Contains("--trajectory-capture")){CaptureTrajectory(args);return;}
  var waitingPrev=false;var previousAt=Array.IndexOf(args,"--wait-for-hud");if(previousAt>=0&&previousAt+1<args.Length&&int.TryParse(args[previousAt+1],out var previousPid)){waitingPrev=true;try{using var previous=Process.GetProcessById(previousPid);if(!previous.WaitForExit(15000)){try{File.AppendAllText(Path.Combine(Hud.Root,"hud-trial.jsonl"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,kind="wait_for_hud_timeout",value=new{previousPid}})+Environment.NewLine);}catch{}}}catch(ArgumentException){}}
  var wireAt=Array.IndexOf(args,"--validate-navigation-response");if(wireAt>=0){OfflineNavigator.ValidateResponses(args[wireAt+1]);return;}
  if(args.Contains("--test-atomic-prerequisites")){AtomicPrerequisiteTests.Run();return;}
  if(args.Contains("--audit-streaming")){GuideStreamingAudit.Run();return;}
  if(args.Contains("--test-access-stages")){GuideAccessStages.Tests();return;}
  if(args.Contains("--test-door-dispatch")){DoorGoalDispatch.Tests();return;}
  if(args.Contains("--test-feedback")){FeedbackStore.Tests();return;}
  if(args.Contains("--feedback-preview")){FeedbackWindow.RenderPreview();return;}
  if(args.Contains("--validate-library")){Directory.CreateDirectory("work");try{var rootAt=Array.IndexOf(args,"--data-root");var root=rootAt>=0?Path.GetFullPath(args[rootAt+1]):Path.Combine(Environment.CurrentDirectory,"outputs/elden-guide-lab");var library=JsonSerializer.Deserialize<GuideLibrary>(File.ReadAllText(Path.Combine(root,"data/guides/library.json")))!;FixedGuide.Validate(library);DetectorIntegrity.Validate(library,root);VisitPlans.Load(library,root).Validate(library);File.WriteAllText("work/detector-watch-windows.json",JsonSerializer.Serialize(DetectorIntegrity.AuditWatchWindows(library,root)));var catalog=File.ReadAllText(Path.Combine(root,"data/detection-catalog.json"));foreach(var s in library.modules.SelectMany(m=>m.steps).Where(s=>s.status=="ready"))Acceptance.Parse(JsonSerializer.Serialize(s.plan),catalog,root);File.WriteAllText("work/regional-library-validation.json",JsonSerializer.Serialize(new{passed=true,ready=library.modules.Sum(m=>m.steps.Count(s=>s.status=="ready"))}));}catch(Exception ex){Directory.CreateDirectory("work");File.WriteAllText("work/regional-library-validation.json",JsonSerializer.Serialize(new{passed=false,error=ex.Message}));Environment.ExitCode=1;}return;}
  if(args.Contains("--map-view-probe")){try{using var reader=new MapViewMemory();File.WriteAllText(Path.Combine(Environment.CurrentDirectory,"work/map-view-probe.json"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,view=reader.ReadView()}));}catch(Exception ex){File.WriteAllText(Path.Combine(Environment.CurrentDirectory,"work/map-view-probe.json"),JsonSerializer.Serialize(new{error=ex.Message}));}return;}
  if(args.Contains("--test-goods-held")){GoodsHeld.Tests();return;}
if(args.Contains("--verify-i18n")){var rootAt=Array.IndexOf(args,"--data-root");var dataRoot=rootAt>=0?Path.GetFullPath(args[rootAt+1]):Hud.Root;Environment.ExitCode=UiI18n.VerifyI18n(dataRoot);return;}
  if(args.Contains("--self-test")){UiI18n.InSelfTest=true;PythonRuntimeLocator.Tests();NgpRandomizerBridge.Tests();PortableHudPosition.Tests();Hud.StepSaveNotifier.Tests();HudUiPerf.Tests();UiI18n.Tests();GoodsHeld.Tests();NpcSummonSigns.Tests();GuideChoiceTests.Tests();LiveTrackedTargetTracker.Tests();AtomicPrerequisiteTests.Run();RenderGate.Tests();AcademyGateApproach.Tests();TrajectoryTests.Run();GodrickStory.Tests();RoderikaRoundtableApproach.Tests();JarburgDiallosApproach.Tests();GreatJarTrialApproach.Tests();Hud.BossDetailsTests();RouteStability.Tests();MenuVisibility.Tests();OfflineNavigator.Tests();ArrivalRegions.Tests();NearbyCollectibles.Tests();Route.Tests();ChatGoal.Tests();Acceptance.Tests();Learning.Tests();TodoList.Tests();DetectorResearch.Tests();GoalBuffer.Tests();AreaChecklist.Tests();DialogueGroups.Tests();PlanQuality.Tests();ModelJson.Tests();FixedGuide.Tests();GuideMapOverlay.Tests();MapRouteOverlayTests.Tests();RoutePlaybackTests.Tests();ReferenceLibrary.Tests();WorldMarkerBridge.Tests();Hud.ContentReloadTests();Hud.ReleaseVersionBadgeTests();Hud.HeaderLayoutTests();PreparationAdvisor.Tests();FeedbackWindow.EnglishUiTests();StoryIndexBrowser.Tests();DetectorIntegrity.Tests();HoverProbeTests.Tests();return;}
  if(args.Contains("--research-current")){var current=new ChatGoal();current.Refresh();if(!current.HasGoal)throw new Exception("No current goal");var context=DetectorResearch.Prepare(current.Text);File.WriteAllText(Path.Combine(Hud.Root,"current-detector-research.json"),context);return;}
  try{File.AppendAllText(Path.Combine(Hud.Root,"hud-trial.jsonl"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,kind="hud_process_started",value=new{pid=Environment.ProcessId,args}})+Environment.NewLine);}catch{} // Claude 2026-10-21: trace silent start failures
  using var mutex=new System.Threading.Mutex(true,"Local\\EldenGuideTestHud",out var first);if(!first&&waitingPrev){for(var w=0;w<25&&!first;w++){System.Threading.Thread.Sleep(200);try{first=mutex.WaitOne(0,false);}catch(System.Threading.AbandonedMutexException){first=true;}}}
  if(!first){try{File.AppendAllText(Path.Combine(Hud.Root,"hud-trial.jsonl"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,kind="hud_second_instance_refused",value=new{pid=Environment.ProcessId}})+Environment.NewLine);}catch{}}if(!first){System.Windows.MessageBox.Show(UiI18n.T("已有一个指引 HUD 在运行（同一时间只允许一个，避免重复读取游戏和重复加载组件）。\n请先关闭正在运行的 HUD，再打开这一份。","Another GuideTestHud instance is already running.\nPlease close it before opening a new one."),"GuideTestHud",System.Windows.MessageBoxButton.OK,System.Windows.MessageBoxImage.Information);return;}
  RenderOptions.ProcessRenderMode=string.Equals(Environment.GetEnvironmentVariable("WITCHERGUIDE_HUD_SOFTWARE_RENDER"),"1",StringComparison.Ordinal)?RenderMode.SoftwareOnly:RenderMode.Default;Forms.WindowsFormsSynchronizationContext.AutoInstall=false;
  // Claude 2026-10-21 20:00: a start-up exception (e.g. rejected content) used to end the process silently.
  var app=new System.Windows.Application();
  app.DispatcherUnhandledException+=(_,e)=>{try{File.AppendAllText(Path.Combine(Hud.Root,"hud-trial.jsonl"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,kind="hud_unhandled_exception",value=new{type=e.Exception.GetType().Name,message=e.Exception.Message,stack=e.Exception.StackTrace?[..Math.Min(e.Exception.StackTrace.Length,2000)]}})+Environment.NewLine);}catch{}};
  Hud hud;
  try{hud=new Hud(args.Contains("--idle"));}
  catch(Exception ex){try{File.AppendAllText(Path.Combine(Hud.Root,"hud-trial.jsonl"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,kind="hud_start_failed",value=new{type=ex.GetType().Name,message=ex.Message,stack=ex.StackTrace?[..Math.Min(ex.StackTrace.Length,2000)]}})+Environment.NewLine);}catch{}
   System.Windows.MessageBox.Show(UiI18n.T("向导启动失败：","Guide failed to start: ")+ex.Message+UiI18n.T("\n\n详情已写入 hud-trial.jsonl（hud_start_failed）。","\n\nDetails written to hud-trial.jsonl (hud_start_failed)."),"GuideTestHud",System.Windows.MessageBoxButton.OK,System.Windows.MessageBoxImage.Error);return;}
  app.Run(hud);TrajectoryRecorder.DrainAll(1000);
 }
}
sealed class Route {
 public int Index{get;private set;}
 public static readonly string[] Steps={"进入死亡降临地下墓地。","确认地下墓地赐福已激活。","探索地下墓地，准备好后挑战黑刀刺客。","核对黑刀刺客的染红凶刀奖励。","接下来检查剩余拾取点。当前没有完整拾取清单，不能确认区域清空；若通过手动补推到此处，还需核对头目与奖励。","这段测试路线已结束。后续区域的自动路线尚未配置；本区域不标为全收集。"};
 public string Text=>Steps[Index];
 public void ManualNext(){Index=Math.Min(Index+1,Steps.Length-1);}
 public void Back(){Index=Math.Max(0,Index-1);}
 public int Detect(bool inArea,bool? grace,bool? boss,bool? reward){
  var previous=Index;if(!inArea)return 0;
  // Apply only the condition associated with the currently displayed step.
  // A delayed completion for an already manually skipped step cannot skip another.
  while(Index<4){var satisfied=Index switch{0=>true,1=>grace==true,2=>boss==true,3=>reward==true,_=>false};if(!satisfied)break;Index++;}
  return Index-previous;
 }
 public static void Tests(){
  var r=new Route();if(r.Detect(true,true,true,true)!=4||r.Index!=4)throw new Exception("Initial alignment");
  if(r.Detect(true,true,true,true)!=0)throw new Exception("Duplicate detection");
  var q=new Route();q.Detect(true,true,false,false);if(q.Index!=2)throw new Exception("Boss step");q.ManualNext();q.Detect(true,true,true,false);if(q.Index!=3)throw new Exception("Late detection double advanced");q.Detect(true,true,true,true);if(q.Index!=4)throw new Exception("Reward advance");
  var u=new Route();u.Detect(true,null,null,null);if(u.Index!=1)throw new Exception("Unknown flag");
  var outside=new Route();outside.Detect(false,true,true,true);if(outside.Index!=0)throw new Exception("Wrong map");
  for(var i=0;i<20;i++)r.ManualNext();if(r.Index!=5)throw new Exception("Bounds");
  File.WriteAllText(Path.Combine(Hud.Root,"hud-tests.json"),JsonSerializer.Serialize(new {passed=6,failed=0}));
 }
}
sealed partial class Hud:Window {
 // Claude 2026-10-21 (user 13:34): the recorder stores the memory-read mount state per sample (snapshot motion.mounted / standingOnSolidGround), so traces say directly whether a jump was on Torrent.
 static bool? TrajectoryMotion(System.Text.Json.JsonElement v,string key)=>v.TryGetProperty("motion",out var m)&&m.ValueKind==System.Text.Json.JsonValueKind.Object&&m.TryGetProperty(key,out var x)&&(x.ValueKind==System.Text.Json.JsonValueKind.True||x.ValueKind==System.Text.Json.JsonValueKind.False)?x.GetBoolean():null;
 public static string Root=>Path.GetFullPath(Path.Combine(AppContext.BaseDirectory,".."));
 sealed record RouteModeOption(string mode,string title);
 static readonly RouteModeOption[] routeModeOptionsZh=new[]{
  new RouteModeOption("off","关闭"),
  new RouteModeOption("cyan_arrows","青色箭头"),
  new RouteModeOption("grace_guidance","赐福模式"),
  new RouteModeOption("grace_particles","赐福（全粒子）"),
  new RouteModeOption("starry_grace","星辰导虫（实验）"),
  new RouteModeOption("grace_wind","赐福微风"),
  new RouteModeOption("moonwing","月光蝶径"),
  new RouteModeOption("emberbloom","绯花余烬"),
  new RouteModeOption("erdtree_leaf","黄金树飞叶"),
  new RouteModeOption("spirit_hoof","祖灵蹄迹"),
  new RouteModeOption("storm_hawk","风暴鹰引路"),
  new RouteModeOption("glint_spindle","辉石星梭"),
  new RouteModeOption("spirit_jelly","灵水母引潮"),
  new RouteModeOption("magma_serpent","熔岩游蛇"),
  new RouteModeOption("gleam_scarab","逐光粪金龟"),
  new RouteModeOption("ghost_skiff","幽火灵舟"),
  new RouteModeOption("eclipse_halo","日蚀残环"),
  new RouteModeOption("cloud_ray","空灵 · 云鳐"),
  new RouteModeOption("mirror_rift","虚幻 · 镜隙"),
  new RouteModeOption("astral_river","星空 · 天河"),
  new RouteModeOption(WorldMarkerBridge.ShuffleMode,"随机 · 每个目标"),
 };
 static readonly RouteModeOption[] routeModeOptionsEn=new[]{
  new RouteModeOption("off","Off"),
  new RouteModeOption("cyan_arrows","Cyan Arrows"),
  new RouteModeOption("grace_guidance","Grace Guidance"),
  new RouteModeOption("grace_particles","Grace (Particles)"),
  new RouteModeOption("starry_grace","Starry Grace (Exp)"),
  new RouteModeOption("grace_wind","Winds of Grace"),
  new RouteModeOption("moonwing","Moonwing"),
  new RouteModeOption("emberbloom","Emberbloom"),
  new RouteModeOption("erdtree_leaf","Erdtree Leaves"),
  new RouteModeOption("spirit_hoof","Ancestral Tracks"),
  new RouteModeOption("storm_hawk","Stormhawk"),
  new RouteModeOption("glint_spindle","Glintstone Spindle"),
  new RouteModeOption("spirit_jelly","Spirit Jellyfish"),
  new RouteModeOption("magma_serpent","Magma Serpent"),
  new RouteModeOption("gleam_scarab","Gleam Scarab"),
  new RouteModeOption("ghost_skiff","Ghostflame Skiff"),
  new RouteModeOption("eclipse_halo","Eclipse Halo"),
  new RouteModeOption("cloud_ray","Cloudray"),
  new RouteModeOption("mirror_rift","Mirror Rift"),
  new RouteModeOption("astral_river","Star River"),
  new RouteModeOption(WorldMarkerBridge.ShuffleMode,"Shuffle per Goal"),
 };
 static RouteModeOption[] CurrentRouteModeOptions=>WorldMarkerBridge.IsEnglishUi()?routeModeOptionsEn:routeModeOptionsZh;
 readonly ComboBox routeModePicker=new(){ItemsSource=routeModeOptionsZh,DisplayMemberPath="title",Height=25,MinWidth=154,MaxDropDownHeight=560,VerticalAlignment=VerticalAlignment.Center};
 readonly Button closeButton=new(){Content="✕",Padding=new Thickness(7,2,7,2),FontSize=12,ToolTip="关闭"};
 readonly Button langToggle=new(){Content="EN",Padding=new Thickness(6,2,6,2),FontSize=11.5,Margin=new Thickness(0,0,5,0)};
 readonly Button budgetButton=new(){Content="装备预算",Margin=new Thickness(0,3,0,2)};
 readonly TextBlock headTitle=new(){Text="赐福引路",Foreground=new SolidColorBrush(Color.FromRgb(234,209,154)),FontWeight=FontWeights.Bold,FontSize=15.5,VerticalAlignment=VerticalAlignment.Center,TextTrimming=TextTrimming.CharacterEllipsis};
 readonly TextBlock versionBadgeText=new(){Text="R191",Foreground=new SolidColorBrush(Color.FromRgb(232,208,155)),FontSize=10.5,FontWeight=FontWeights.SemiBold,TextTrimming=TextTrimming.CharacterEllipsis};
 readonly Border versionBadge=new(){Background=new SolidColorBrush(Color.FromArgb(85,84,65,30)),BorderBrush=new SolidColorBrush(Color.FromArgb(145,208,176,112)),BorderThickness=new Thickness(1),CornerRadius=new CornerRadius(4),Padding=new Thickness(5,1,5,1),Margin=new Thickness(6,0,4,0),VerticalAlignment=VerticalAlignment.Center,HorizontalAlignment=HorizontalAlignment.Left};
 readonly Expander settingsExpander=new(){Header="更多设置与工具",IsExpanded=false,Foreground=new SolidColorBrush(Color.FromRgb(186,198,210)),FontSize=12,Margin=new Thickness(0,6,0,2)};
 readonly Button feedbackButton=new(){Content="问题／建议",Padding=new Thickness(9,3,9,3),FontSize=12,Background=new SolidColorBrush(Color.FromArgb(92,76,58,28)),BorderBrush=new SolidColorBrush(Color.FromArgb(150,214,182,118)),HorizontalAlignment=HorizontalAlignment.Right};
 readonly TextBlock routeModeLabel=new(){Text="指引：",Foreground=new SolidColorBrush(Color.FromRgb(176,190,204)),FontSize=11.5,VerticalAlignment=VerticalAlignment.Center};
 readonly Button goalDetailsButton=new(){Content="详情",HorizontalAlignment=HorizontalAlignment.Right,Padding=new Thickness(6,1,6,1),FontSize=11,Opacity=0.82,Margin=new Thickness(0,3,0,0)};
 readonly Button backButton=new(){Content="本段概览",Padding=new Thickness(10,5,10,5),FontSize=12,Margin=new Thickness(0,0,8,0)};
 readonly Button registryButton=new(){Content="区域清单",Padding=new Thickness(10,5,10,5),FontSize=12,Margin=new Thickness(0,0,8,0)};
 readonly Button screenToggleButton=new(){Content="切到副屏",Padding=new Thickness(10,5,10,5),FontSize=12};
 readonly Button secondaryAnchorQuickButton=new(){Content="右上",Padding=new Thickness(8,5,8,5),FontSize=12,Margin=new Thickness(6,0,0,0),Visibility=Visibility.Collapsed};
 readonly Button secondaryAnchorSettingButton=new(){Content="副屏吸附：右上",Padding=new Thickness(8,3,8,3),FontSize=11.5,Margin=new Thickness(0,0,6,4)};
 readonly Button hudHotkeyButton=new(){Content="HUD热键：Y",Padding=new Thickness(8,3,8,3),FontSize=11.5,Margin=new Thickness(0,0,6,4)};
 readonly Button trailHotkeyButton=new(){Content="导航线热键：U",Padding=new Thickness(8,3,8,3),FontSize=11.5,Margin=new Thickness(0,0,6,4)};
 bool userHiddenByHotkey;
 string? hotkeyCaptureTarget;
 long hotkeyCaptureDeadlineMs;
 readonly HashSet<int> hotkeyCapturePrevDown=new();
 bool hudKeyWasDown,trailKeyWasDown;
 bool updatingRouteMode;
 const string TestedHash="1A3547101327F65D0C76DA2F9190AC0AA66871EA42BAE2AECC61E11A8B597891";
 readonly TextBlock state=new(),stats=new(),hint=new(),note=new();readonly TextBlock navigationStatus=new(){FontSize=11.5,Foreground=new SolidColorBrush(Color.FromRgb(138,205,244)),TextWrapping=TextWrapping.Wrap,MaxHeight=68,TextTrimming=TextTrimming.CharacterEllipsis,Margin=new Thickness(0,3,0,4)};readonly TextBlock damageExpectedText=new(){FontSize=11.5,FontWeight=FontWeights.SemiBold,Foreground=new SolidColorBrush(Color.FromRgb(255,214,138)),TextWrapping=TextWrapping.Wrap};readonly Border damageExpectedBanner=new(){Background=new SolidColorBrush(Color.FromArgb(170,92,42,12)),BorderBrush=new SolidColorBrush(Color.FromArgb(200,245,158,11)),BorderThickness=new Thickness(1),CornerRadius=new CornerRadius(5),Padding=new Thickness(8,4,8,4),Margin=new Thickness(0,0,0,5),Visibility=Visibility.Collapsed};readonly TextBlock watchpointText=new(){FontSize=11.0,FontWeight=FontWeights.SemiBold,Foreground=new SolidColorBrush(Color.FromRgb(253,230,138)),TextWrapping=TextWrapping.Wrap};readonly Border watchpointBanner=new(){Background=new SolidColorBrush(Color.FromArgb(150,74,52,16)),BorderBrush=new SolidColorBrush(Color.FromArgb(190,234,179,8)),BorderThickness=new Thickness(1),CornerRadius=new CornerRadius(5),Padding=new Thickness(8,4,8,4),Margin=new Thickness(0,0,0,5),Visibility=Visibility.Collapsed};readonly Button next=new(),restart=new();readonly Route route=new();readonly ChatGoal chatGoal=new();readonly Backend backend=new();readonly Acceptance acceptance=new();readonly Learning learning=new();bool requestingNext;string latestStats="",attemptedContract="",requestLabel="",learningStartedFor="";JsonElement latestSample;
 internal static (string badge,string tooltip) LoadReleaseVersionBadge(string root){
  try{
   static string ReadJsonProp(JsonElement el,string k)=>el.TryGetProperty(k,out var v)&&v.ValueKind==JsonValueKind.String?(v.GetString()??"").Trim():"";
   // GraceTrail 2.0+: read root gracetrail-version.json first so HUD badge matches release package version
   var gtVerPath=Path.Combine(root,"..","gracetrail-version.json");
   if(File.Exists(gtVerPath)){
    try{
     using var gd=JsonDocument.Parse(File.ReadAllText(gtVerPath));
     var gv=ReadJsonProp(gd.RootElement,"version");
     if(!string.IsNullOrWhiteSpace(gv)){
      var gvDisp=gv.StartsWith("v",StringComparison.OrdinalIgnoreCase)?gv:"v"+gv;
      var contentName="";
      var cp=Path.Combine(root,"data/guides/content-release.json");
      if(File.Exists(cp)){
       try{using var cd=JsonDocument.Parse(File.ReadAllText(cp));contentName=ReadJsonProp(cd.RootElement,"name");}catch{}
      }
      var gTip=string.IsNullOrWhiteSpace(contentName)?$"GraceTrail {gvDisp}":$"GraceTrail {gvDisp}\nContent: {contentName}";
      return (gvDisp,gTip);
     }
    }catch{}
   }
   string name="",pub="",relVer="";
   var p=Path.Combine(root,"data/guides/content-release.json");
   if(File.Exists(p)){
    using var d=JsonDocument.Parse(File.ReadAllText(p));
    name=ReadJsonProp(d.RootElement,"name");
    pub=ReadJsonProp(d.RootElement,"publishedAt");
    if(string.IsNullOrWhiteSpace(pub))pub=ReadJsonProp(d.RootElement,"at");
    relVer=ReadJsonProp(d.RootElement,"releaseVersion");
    if(string.IsNullOrWhiteSpace(relVer))relVer=ReadJsonProp(d.RootElement,"version");
   }
   if(string.IsNullOrWhiteSpace(relVer)){
    var mp=Path.Combine(root,"..","release-meta.json");
    if(File.Exists(mp)){
     try{
      using var md=JsonDocument.Parse(File.ReadAllText(mp));
      relVer=ReadJsonProp(md.RootElement,"version");
      if(string.IsNullOrWhiteSpace(relVer))relVer=ReadJsonProp(md.RootElement,"releaseVersion");
     }catch{}
    }
   }
   var m=System.Text.RegularExpressions.Regex.Match(name,@"round(\d+(?:r\d+)?)",System.Text.RegularExpressions.RegexOptions.IgnoreCase);
   var roundBadge=m.Success?"R"+m.Groups[1].Value:"";
   string buildTag="";
   try{
    var tagPath=Path.Combine(root,"hud-bin","hud-build-tag.txt");
    if(File.Exists(tagPath))buildTag=(File.ReadAllText(tagPath)??"").Trim();
   }catch{}
   if(!string.IsNullOrWhiteSpace(buildTag)){
    var baseVer=!string.IsNullOrWhiteSpace(relVer)?relVer:(!string.IsNullOrWhiteSpace(roundBadge)?roundBadge:"v1.0");
    var header=!string.IsNullOrWhiteSpace(relVer)&&!string.IsNullOrWhiteSpace(roundBadge)?$"{relVer} ({roundBadge} · {buildTag})":$"{baseVer} ({buildTag})";
    var tip=string.IsNullOrWhiteSpace(name)?header:(string.IsNullOrWhiteSpace(pub)?$"{header}\n{name}":$"{header}\n{name}\n{pub}");
    return ($"{baseVer} · {buildTag}",tip);
   }
   if(!string.IsNullOrWhiteSpace(relVer)&&!string.IsNullOrWhiteSpace(roundBadge)){
    var header=$"{relVer} ({roundBadge})";
    var tip=string.IsNullOrWhiteSpace(name)?header:(string.IsNullOrWhiteSpace(pub)?$"{header}\n{name}":$"{header}\n{name}\n{pub}");
    return ($"{relVer} · {roundBadge}",tip);
   }
   if(!string.IsNullOrWhiteSpace(relVer)){
    var tip=string.IsNullOrWhiteSpace(name)?relVer:(string.IsNullOrWhiteSpace(pub)?$"{relVer}\n{name}":$"{relVer}\n{name}\n{pub}");
    return (relVer,tip);
   }
   if(!string.IsNullOrWhiteSpace(roundBadge)){
    var tip=string.IsNullOrWhiteSpace(pub)?name:$"{name}\n{pub}";
    return (roundBadge,tip);
   }
   if(!string.IsNullOrWhiteSpace(name)){
    var shortBadge=name.Length>12?name[..12]:name;
    var tip=string.IsNullOrWhiteSpace(pub)?name:$"{name}\n{pub}";
    return (shortBadge,tip);
   }
  }catch{}
  return ("v2.0.0-alpha","GraceTrail Elden Ring");
 }
 public static void ReleaseVersionBadgeTests(){
  var tmp=Path.Combine(Path.GetTempPath(),"wg-verbadge-"+Guid.NewGuid().ToString("N"));
  try{
   // 1) Portable root: ../release-meta.json has version + content-release.json has round216
   var p1=Path.Combine(tmp,"case1");var app1=Path.Combine(p1,"app");Directory.CreateDirectory(Path.Combine(app1,"data/guides"));
   File.WriteAllText(Path.Combine(p1,"release-meta.json"),"{\"version\":\"v0.2.7-alpha\"}");
   File.WriteAllText(Path.Combine(app1,"data/guides/content-release.json"),"{\"name\":\"agy-round216-dev-portable-abc\",\"at\":\"2026-12-07T02:00:00Z\"}");
   var (b1,t1)=LoadReleaseVersionBadge(app1);
   if(b1!="v0.2.7-alpha · R216"||!t1.StartsWith("v0.2.7-alpha (R216)\n"))throw new Exception($"ReleaseVersionBadge case1 failed: badge='{b1}' tip='{t1}'");
   // 2) content-release.json directly carries releaseVersion + round216r2
   var app2=Path.Combine(tmp,"case2","app");Directory.CreateDirectory(Path.Combine(app2,"data/guides"));
   File.WriteAllText(Path.Combine(app2,"data/guides/content-release.json"),"{\"name\":\"agy-round216r2-dev\",\"releaseVersion\":\"v0.2.7-alpha\",\"publishedAt\":\"2026-12-07T02:00:00Z\"}");
   var (b2,t2)=LoadReleaseVersionBadge(app2);
   if(b2!="v0.2.7-alpha · R216r2"||!t2.Contains("v0.2.7-alpha (R216r2)"))throw new Exception($"ReleaseVersionBadge case2 failed: badge='{b2}' tip='{t2}'");
   // 3) Pure dev workspace fallback (no releaseVersion, no ../release-meta.json)
   var app3=Path.Combine(tmp,"case3","app");Directory.CreateDirectory(Path.Combine(app3,"data/guides"));
   File.WriteAllText(Path.Combine(app3,"data/guides/content-release.json"),"{\"name\":\"agy-round217-dev-test\",\"at\":\"2026-12-07T05:00:00Z\"}");
   var (b3,_)=LoadReleaseVersionBadge(app3);
   if(b3!="R217")throw new Exception($"ReleaseVersionBadge case3 failed: badge='{b3}'");
   // 4) Optional hud-bin/hud-build-tag.txt hotfix marker (e.g. "perf")
   Directory.CreateDirectory(Path.Combine(app1,"hud-bin"));
   File.WriteAllText(Path.Combine(app1,"hud-bin","hud-build-tag.txt"),"perf\n");
   var (b4,t4)=LoadReleaseVersionBadge(app1);
   if(b4!="v0.2.7-alpha · perf"||!t4.Contains("R216 · perf"))throw new Exception($"ReleaseVersionBadge case4 failed: badge='{b4}' tip='{t4}'");
   // 5) GraceTrail 2.0+ gracetrail-version.json overrides legacy release-meta.json / content-release.json
   File.WriteAllText(Path.Combine(p1,"gracetrail-version.json"),"{\"product\":\"GraceTrail\",\"version\":\"2.0.0-alpha\",\"dataSchemaVersion\":1,\"minDataSchemaVersion\":1}");
   var (b5,t5)=LoadReleaseVersionBadge(app1);
   if(b5!="v2.0.0-alpha"||!t5.StartsWith("GraceTrail v2.0.0-alpha"))throw new Exception($"ReleaseVersionBadge case5 failed: badge='{b5}' tip='{t5}'");
  }finally{try{Directory.Delete(tmp,true);}catch{}}
 }
 internal static (StackPanel headerBlock,DockPanel head,Border headSep,Grid titleRow) BuildHeaderBlock(TextBlock title,Border badge,Button lang,Button world,Button close){
  var head=new DockPanel{Margin=new Thickness(0,0,0,6)};
  DockPanel.SetDock(close,Dock.Right);head.Children.Add(close);
  DockPanel.SetDock(world,Dock.Right);head.Children.Add(world);
  DockPanel.SetDock(lang,Dock.Right);head.Children.Add(lang);
  var titleRow=new Grid{VerticalAlignment=VerticalAlignment.Center};
  titleRow.ColumnDefinitions.Add(new ColumnDefinition{Width=GridLength.Auto});
  titleRow.ColumnDefinitions.Add(new ColumnDefinition{Width=new GridLength(1,GridUnitType.Star)});
  Grid.SetColumn(title,0);titleRow.Children.Add(title);
  Grid.SetColumn(badge,1);titleRow.Children.Add(badge);
  head.Children.Add(titleRow);
  var headSep=new Border{Height=1,Background=new SolidColorBrush(Color.FromArgb(65,200,168,108)),Margin=new Thickness(0,0,0,6)};
  var headerBlock=new StackPanel();
  headerBlock.Children.Add(head);
  headerBlock.Children.Add(headSep);
  return (headerBlock,head,headSep,titleRow);
 }
 internal static void ApplyHeaderMetrics(bool en,TextBlock title,TextBlock badgeText,Border badge,Button lang,Button world,Button close){
  title.FontSize=en?13.5:15.5;
  badgeText.FontSize=en?9.5:10.5;
  badgeText.TextTrimming=TextTrimming.CharacterEllipsis;
  badge.Padding=en?new Thickness(4,1,4,1):new Thickness(5,1,5,1);
  badge.Margin=en?new Thickness(5,0,4,0):new Thickness(6,0,4,0);
  lang.Padding=en?new Thickness(5,2,5,2):new Thickness(6,2,6,2);
  lang.FontSize=en?11.0:11.5;
  lang.Margin=en?new Thickness(0,0,4,0):new Thickness(0,0,5,0);
  world.Padding=en?new Thickness(5,2,5,2):new Thickness(7,2,7,2);
  world.FontSize=en?11.0:11.5;
  world.Margin=en?new Thickness(0,0,4,0):new Thickness(0,0,5,0);
  close.Padding=en?new Thickness(6,2,6,2):new Thickness(7,2,7,2);
  close.FontSize=en?11.5:12.0;
 }
 public static void HeaderLayoutTests(){
  var ids=routeModeOptionsZh.Select(o=>o.mode).ToArray();
  var expectedModes=new[]{"off","cyan_arrows","grace_guidance","grace_particles"}
   .Concat(WorldMarkerBridge.ShuffleStyles).Append(WorldMarkerBridge.ShuffleMode);
  if(!ids.SequenceEqual(routeModeOptionsEn.Select(o=>o.mode))||ids.Distinct().Count()!=ids.Length||
     !ids.SequenceEqual(expectedModes)||routeModeOptionsZh.Concat(routeModeOptionsEn).Any(o=>string.IsNullOrWhiteSpace(o.title)))
   throw new Exception("Trail options and shuffle range must match in both languages");
  // R217 HUD polish verification: header docked outside ScrollViewer (Dock.Top) and EN-Auto fits comfortably inside 378px
  var title=new TextBlock{Text="WitcherGuide",FontWeight=FontWeights.Bold,VerticalAlignment=VerticalAlignment.Center,TextTrimming=TextTrimming.CharacterEllipsis};
  var badgeText=new TextBlock{Text="v0.2.7-alpha · R217",FontWeight=FontWeights.SemiBold,TextTrimming=TextTrimming.CharacterEllipsis};
  var badge=new Border{BorderThickness=new Thickness(1),CornerRadius=new CornerRadius(4),VerticalAlignment=VerticalAlignment.Center,HorizontalAlignment=HorizontalAlignment.Left,Child=badgeText};
  var lang=new Button{Content="中文"};
  var world=new Button{Content="Ground: Auto"};
  var close=new Button{Content="✕"};
  ApplyHeaderMetrics(true,title,badgeText,badge,lang,world,close);
  var frame=new DockPanel();
  var (headerBlock,head,headSep,titleRow)=BuildHeaderBlock(title,badge,lang,world,close);
  DockPanel.SetDock(headerBlock,Dock.Top);frame.Children.Add(headerBlock);
  var buttons=new WrapPanel();DockPanel.SetDock(buttons,Dock.Bottom);frame.Children.Add(buttons);
  var scroller=new ScrollViewer{Content=new StackPanel(),VerticalScrollBarVisibility=ScrollBarVisibility.Auto};
  frame.Children.Add(scroller);
  if(DockPanel.GetDock(headerBlock)!=Dock.Top)throw new Exception("Header block must be Dock.Top on frame");
  if(!ReferenceEquals(VisualTreeHelper.GetParent(headerBlock),frame))throw new Exception("Header block parent must be frame (outside ScrollViewer)");
  if(ReferenceEquals(VisualTreeHelper.GetParent(head),scroller.Content))throw new Exception("Header must NOT live inside ScrollViewer");
  if(!headerBlock.Children.Contains(headSep))throw new Exception("Gold separator must move with header outside ScrollViewer");
  if(badgeText.TextTrimming!=TextTrimming.CharacterEllipsis)throw new Exception("versionBadgeText must use CharacterEllipsis");
  // Measure unconstrained natural width of head and verify it fits inside 378px (and even 361px if scrollbar ever constrained it)
  head.Measure(new Size(double.PositiveInfinity,40));
  var naturalW=head.DesiredSize.Width;
  if(naturalW>378.0)throw new Exception($"EN-Auto header natural width {naturalW:F1}px exceeds 378px inner width");
  head.Measure(new Size(378.0,40));
  head.Arrange(new Rect(0,0,378.0,40));
  var rightW=lang.DesiredSize.Width+world.DesiredSize.Width+close.DesiredSize.Width;
  var leftNaturalW=title.DesiredSize.Width+badge.DesiredSize.Width;
  if(rightW+leftNaturalW>378.0)throw new Exception($"EN-Auto header sum {rightW+leftNaturalW:F1}px exceeds 378px (left={leftNaturalW:F1}, right={rightW:F1})");
  if(titleRow.ActualWidth<=0||badge.ActualWidth<=0)throw new Exception("Header titleRow/badge collapsed after Arrange");
 }
 TrajectoryRecorder? trajectory;
 const string TelemetryPipeName="EldenGuideTelemetry-v1";
 CancellationTokenSource? telemetryCts;bool running,validated,closing,aligned,paused;DateTime lastSample=DateTime.MinValue,lastUnavailable=DateTime.MinValue;bool lastUnavailableHudHidden;int samples,changes;string map="";bool? oldGrace,oldBoss,oldReward;
 static void WriteHudVisibility(bool hidden,string reason){try{var path=Path.Combine(Root,"hud-visibility.json");var tmp=path+".tmp";File.WriteAllText(tmp,JsonSerializer.Serialize(new{hiddenForMenuOrCutscene=hidden,reason,hudPid=Environment.ProcessId,at=DateTimeOffset.UtcNow}));File.Move(tmp,path,true);}catch{}}
 GuideMapOverlay? guideMap;
 MinimapRouteOverlay? minimapRoute;
 MapRouteConfig mapRouteConfig=MapRouteConfig.Load(Root);
 static readonly RouteModeOption[] mapRouteOptionsZh=new[]{
  new RouteModeOption("A","方案A：极简发光+顺路绿点"),
  new RouteModeOption("B","方案B：收集雷达+高度差值"),
  new RouteModeOption("C","方案C：战术分段+动作标记"),
  new RouteModeOption("D","方案D：纯净路线（零文字）"),
  new RouteModeOption("off","关闭地图画线"),
 };
 static readonly RouteModeOption[] mapRouteOptionsEn=new[]{
  new RouteModeOption("A","Preset A: Crisp + En-Route"),
  new RouteModeOption("B","Preset B: Loot Radar + ΔY"),
  new RouteModeOption("C","Preset C: Tactical Actions"),
  new RouteModeOption("D","Preset D: Clean Line Only"),
  new RouteModeOption("off","Map Line: Off"),
 };
 readonly TextBlock mapRouteLabel=new(){Text="地图线：",Foreground=new SolidColorBrush(Color.FromRgb(176,190,204)),FontSize=11.5,VerticalAlignment=VerticalAlignment.Center};
 readonly ComboBox mapRoutePicker=new(){ItemsSource=mapRouteOptionsZh,DisplayMemberPath="title",Height=24,MinWidth=166,FontSize=11,Margin=new Thickness(2,0,0,0),ToolTip="同步在大地图与 JourneyHUD 小地图上绘制实时路线与顺路物品提示（免重启热切，配置见 map-route-overlay.json）。"};
 readonly TextBlock minimapStatusText=new(){Text="仅大地图",FontSize=10.5,Foreground=new SolidColorBrush(Color.FromRgb(145,165,185)),VerticalAlignment=VerticalAlignment.Center,Margin=new Thickness(6,0,0,0)};
 readonly CheckBox orderDebugToggle=new(){Content="顺序调试(10段)",FontSize=11,Foreground=new SolidColorBrush(Color.FromRgb(226,201,138)),VerticalAlignment=VerticalAlignment.Center,Margin=new Thickness(0,0,0,4),ToolTip="物品顺序调试模式：大地图与小地图最多显示 10 段预看路线；切出游戏窗口时大地图路线仍保持可见（地面 3D 线仍保持单段）。配置保存在 map-route-overlay.json。"};
 bool updatingMapRoute;
 void RefreshMapRouteUi(){
  bool en=UiI18n.IsEnglish;
  var opts=en?mapRouteOptionsEn:mapRouteOptionsZh;
  updatingMapRoute=true;
  mapRouteLabel.Text=en?"Map Line: ":"地图线：";
  mapRoutePicker.ItemsSource=opts;
  mapRoutePicker.SelectedItem=opts.FirstOrDefault(o=>o.mode==mapRouteConfig.preset)??opts[0];
  orderDebugToggle.Content=en?"Order Debug (10 segs, bg visible)":"顺序调试(10段·切出可见)";
  orderDebugToggle.IsChecked=mapRouteConfig.orderDebugMode;
  HudUiPerf.SetVisibility(orderDebugToggle,(DebugToolsSettings.Load(Root).playbackTools||mapRouteConfig.orderDebugMode)?Visibility.Visible:Visibility.Collapsed);
  updatingMapRoute=false;
  var jh=minimapRoute?.CurrentJourneySettings;
  if(jh?.installed==true){
   HudUiPerf.SetText(minimapStatusText,en?"Mini ✓":"小地图✓");
   minimapStatusText.Foreground=new SolidColorBrush(Color.FromRgb(92,235,148));
   minimapStatusText.ToolTip=en?$"JourneyHUD detected ({jh.shape}, R={jh.range}m). Live synced with JourneyHUD.toml.":$"已检测到 JourneyHUD 小地图插件（{jh.shape}，量程 {jh.range}m），自动读取 JourneyHUD.toml 同步。";
  }else{
   HudUiPerf.SetText(minimapStatusText,en?"Map only":"仅大地图");
   minimapStatusText.Foreground=new SolidColorBrush(Color.FromRgb(145,165,185));
   minimapStatusText.ToolTip=en?"JourneyHUD.dll not loaded in eldenring.exe; minimap line skipped automatically (World Map line still active).":"未检测到 JourneyHUD.dll，自动跳过小地图绘制（大地图画线仍正常生效）。";
  }
 }
 WorldMarkerBridge? worldMarkers;readonly Button worldToggle=new(){Padding=new Thickness(7,2,7,2),FontSize=11.5,Margin=new Thickness(0,0,5,0)};
 FeedbackWindow? feedbackWindow;
 readonly TodoList todos=new(Path.Combine(Root,"todo-progress.json"));readonly StackPanel completedRows=new();readonly CheckBox currentCheck=new();int todoVersion=-1;
 readonly HashSet<string> consumedConditions=new();
 bool resumeCompletedOnStartup;
 string preparationProblem="";
 string pendingInstruction="";
 int preparationRetries;DateTime retryAfter=DateTime.MaxValue;
 DateTime reconnectAfter=DateTime.MinValue;
 long lastStatsRefreshTick;
 void RefreshStatsText(JsonElement value,bool force=false){
  if(value.ValueKind!=JsonValueKind.Object)return;
  var now=Environment.TickCount64;
  if(!force&&(!settingsExpander.IsExpanded||now-lastStatsRefreshTick<400))return;
  lastStatsRefreshTick=now;
  var hp=value.GetProperty("hp").GetInt32();var max=value.GetProperty("maxHp").GetInt32();
  var ptLabel=value.TryGetProperty("playthrough",out var ptEl)&&ptEl.ValueKind==JsonValueKind.Number&&ptEl.TryGetInt32(out var ptv)&&ptv>=1?UiI18n.T($"第 {ptv} 周目　",ptv==1?"NG  ":$"NG+{ptv-1}  "):"";
  HudUiPerf.SetText(stats,UiI18n.T($"{ptLabel}生命 {hp} / {max}　等级 {value.GetProperty("level").GetInt32()}　自动监测中",$"{ptLabel}HP {hp}/{max}  Lv {value.GetProperty("level").GetInt32()}  Live"));
 }
 public Hud(bool idle=false){
  UiI18n.Initialize(Root);
  paused=idle;
  WatchContentRelease();
  resumeCompletedOnStartup=acceptance.Fired;
  Title="赐福引路 · 固定流程";Width=404;SizeToContent=SizeToContent.Height;MinHeight=180;MaxHeight=560;WindowStyle=WindowStyle.None;ResizeMode=ResizeMode.NoResize;Topmost=true;ShowActivated=false;ShowInTaskbar=true;
  AllowsTransparency=true;
  Background=Brushes.Transparent;Foreground=new SolidColorBrush(Color.FromRgb(240,244,248));FontFamily=UiI18n.Font;FontSize=13.5;
  ApplyTransparentButtons();
  var shell=new Border{Background=new SolidColorBrush(Color.FromArgb(164,16,21,28)),BorderBrush=new SolidColorBrush(Color.FromArgb(128,200,168,108)),BorderThickness=new Thickness(1),CornerRadius=new CornerRadius(10),Padding=new Thickness(12,10,12,10)};
  var frame=new DockPanel();shell.Child=frame;Content=shell;
  closeButton.Click+=(_,_)=>Close();
  worldToggle.Content="地面：关";worldToggle.Click+=(_,_)=>{worldMarkers?.Toggle();UpdateWorldToggle();};
  langToggle.Click+=(_,_)=>{UiI18n.SetManualLanguage(!UiI18n.IsEnglish,Root);ApplyUiLanguage();};
  versionBadge.Child=versionBadgeText;
  ApplyReleaseVersionBadge(versionBadgeText,versionBadge,Root);
  var (headerBlock,_,_,_)=BuildHeaderBlock(headTitle,versionBadge,langToggle,worldToggle,closeButton);
  DockPanel.SetDock(headerBlock,Dock.Top);frame.Children.Add(headerBlock);
  var buttons=new WrapPanel{Margin=new Thickness(0,8,0,0)};DockPanel.SetDock(buttons,Dock.Bottom);frame.Children.Add(buttons);
  var grid=new StackPanel();frame.Children.Add(new ScrollViewer{Content=grid,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,HorizontalScrollBarVisibility=ScrollBarVisibility.Disabled});
  AddCalibrationTop(grid);
  state.Text="准备读取…";state.FontSize=11.5;state.Margin=new Thickness(0,0,0,5);state.Foreground=new SolidColorBrush(Color.FromRgb(166,198,224));grid.Children.Add(state);
  routeModePicker.SelectionChanged+=(_,_)=>{if(updatingRouteMode||routeModePicker.SelectedItem is not RouteModeOption opt)return;worldMarkers?.SetRouteDisplayMode(opt.mode);UpdateWorldToggle();};
  var navigationButtons=new DockPanel{Margin=new Thickness(0,0,0,4)};feedbackButton.Click+=async(_,_)=>{
   if(feedbackWindow!=null){feedbackWindow.Activate();return;}
   feedbackButton.IsEnabled=false;
   try{feedbackWindow=new FeedbackWindow(this,()=>latestSample.ValueKind==JsonValueKind.Undefined?default:latestSample.Clone(),()=>fixedGuide.Library.modules.SelectMany(m=>m.steps).FirstOrDefault(s=>s.id==fixedActive)?.title??fixedGuide.Module.title,issueBridge:issueBridge);feedbackWindow.Closed+=(_,_)=>feedbackWindow=null;await feedbackWindow.WaitForCapture();if(!closing)feedbackWindow?.Show();}finally{feedbackButton.IsEnabled=true;}
  };DockPanel.SetDock(feedbackButton,Dock.Right);navigationButtons.Children.Add(feedbackButton);
  var routeModeBox=new StackPanel{Orientation=Orientation.Horizontal,VerticalAlignment=VerticalAlignment.Center};routeModeBox.Children.Add(routeModeLabel);routeModeBox.Children.Add(routeModePicker);navigationButtons.Children.Add(routeModeBox);grid.Children.Add(navigationButtons);
  mapRoutePicker.SelectionChanged+=(_,_)=>{if(updatingMapRoute||mapRoutePicker.SelectedItem is not RouteModeOption opt)return;mapRouteConfig=mapRouteConfig with{preset=MapRouteConfig.NormalizePreset(opt.mode)};minimapRoute?.SetConfig(mapRouteConfig,persist:true);lastMapRouteEvalMs=0;RefreshMapRouteUi();};
  orderDebugToggle.Checked+=(_,_)=>{if(updatingMapRoute)return;mapRouteConfig=mapRouteConfig with{orderDebugMode=true};RouteChainBuilder.OrderDebugMode=true;minimapRoute?.SetConfig(mapRouteConfig,persist:true);lastMapRouteEvalMs=0;RefreshMapRouteUi();};
  orderDebugToggle.Unchecked+=(_,_)=>{if(updatingMapRoute)return;mapRouteConfig=mapRouteConfig with{orderDebugMode=false};RouteChainBuilder.OrderDebugMode=false;minimapRoute?.SetConfig(mapRouteConfig,persist:true);lastMapRouteEvalMs=0;RefreshMapRouteUi();};
  var mapRouteRow=new StackPanel{Orientation=Orientation.Horizontal,VerticalAlignment=VerticalAlignment.Center,Margin=new Thickness(0,0,0,2)};mapRouteRow.Children.Add(mapRouteLabel);mapRouteRow.Children.Add(mapRoutePicker);mapRouteRow.Children.Add(minimapStatusText);grid.Children.Add(mapRouteRow);
  AddNgpRandomizerUi(grid);
  AddIssueBridgeUi(grid);
  grid.Children.Add(navigationStatus);
  damageExpectedBanner.Child=damageExpectedText;
  grid.Children.Add(damageExpectedBanner);
  watchpointBanner.Child=watchpointText;
  grid.Children.Add(watchpointBanner);
  var hoverRow=new DockPanel{LastChildFill=true};DockPanel.SetDock(hoverUndoButton,Dock.Right);hoverUndoButton.Click+=(_,_)=>UndoSessionReorder();hoverRow.Children.Add(hoverUndoButton);hoverRow.Children.Add(hoverProbeText);hoverProbeBanner.Child=hoverRow;
  grid.Children.Add(hoverProbeBanner);
  var goalCard=new Border{Background=new SolidColorBrush(Color.FromArgb(42,28,39,51)),BorderBrush=new SolidColorBrush(Color.FromArgb(88,200,168,108)),BorderThickness=new Thickness(1),CornerRadius=new CornerRadius(7),Padding=new Thickness(9,7,9,7),Margin=new Thickness(0,2,0,6)};
  var list=new StackPanel();list.Children.Add(completedRows);list.Children.Add(choiceRows);
  hint.Text="等待有效状态快照。";hint.TextWrapping=TextWrapping.Wrap;hint.LineHeight=22;hint.MaxWidth=320;hint.MaxHeight=92;hint.TextTrimming=TextTrimming.CharacterEllipsis;
  currentCheck.Content=null;currentCheck.Foreground=Brushes.White;currentCheck.IsHitTestVisible=false;currentCheck.Focusable=false;currentCheck.VerticalAlignment=VerticalAlignment.Top;currentCheck.Margin=new Thickness(0,5,4,0);currentCheck.Click+=(_,_)=>SkipDisplayedGoal();var currentRow=new DockPanel{LastChildFill=true,Margin=new Thickness(0,2,0,0)};DockPanel.SetDock(currentCheck,Dock.Left);currentRow.Children.Add(currentCheck);currentRow.Children.Add(hint);list.Children.Add(currentRow);
  graceReference.Foreground=new SolidColorBrush(Color.FromRgb(226,201,138));graceReference.FontSize=11.5;
  list.Children.Add(summonBanner);
  list.Children.Add(graceReference);
  bossDetailsButton.Click+=(_,_)=>{if(bossDetailsButton.Tag is string id)OpenBossDetails(id);};list.Children.Add(bossDetailsButton);list.Children.Add(bossOverviewRows);
  goalDetailsButton.Click+=(_,_)=>{var step=fixedGuide.Library.modules.SelectMany(m=>m.steps).FirstOrDefault(s=>s.id==fixedActive);if(step!=null)MessageBox.Show(this,UiI18n.StepFullInstruction(step),UiI18n.StepTitle(step));};list.Children.Add(goalDetailsButton);
  goalCard.Child=list;grid.Children.Add(goalCard);
  grid.Children.Add(upcomingRows);
  // Fold infrequently used diagnostics, legends, and maintenance buttons into Settings & Tools (Ticket web-20261203-132248-4646f078)
  var settingsPanel=new StackPanel{Margin=new Thickness(0,6,0,2)};
  stats.Text="不会暂停游戏或抢占键盘焦点";stats.FontSize=11.5;stats.Foreground=new SolidColorBrush(Color.FromRgb(176,192,208));stats.Margin=new Thickness(0,0,0,4);settingsPanel.Children.Add(stats);
  AddPreparationUi(settingsPanel);
  var quickTools=new WrapPanel{Margin=new Thickness(0,2,0,4)};
  AddTrajectoryControls(quickTools);
  next.Content="重新核对";next.Padding=new Thickness(8,3,8,3);next.FontSize=11.5;next.Margin=new Thickness(0,0,6,4);next.IsEnabled=false;next.Click+=async(_,_)=>await RequestNext();quickTools.Children.Add(next);
  restart.Content="开始读取";restart.Padding=new Thickness(8,3,8,3);restart.FontSize=11.5;restart.Margin=new Thickness(0,0,6,4);restart.Click+=async(_,_)=>{if(running){paused=true;restart.IsEnabled=false;try{telemetryCts?.Cancel();}catch{}return;}await StartProbe();};quickTools.Children.Add(restart);
  quickTools.Children.Add(secondaryAnchorSettingButton);
  hudHotkeyButton.Click+=(_,_)=>{BeginHotkeyCapture("hud");};
  trailHotkeyButton.Click+=(_,_)=>{BeginHotkeyCapture("trail");};
  quickTools.Children.Add(hudHotkeyButton);
  quickTools.Children.Add(trailHotkeyButton);
  settingsPanel.Children.Add(quickTools);
  budgetButton.Click+=(_,_)=>OpenPreparation();settingsPanel.Children.Add(budgetButton);
  AddGuidePickers(settingsPanel);
  settingsPanel.Children.Add(nearbyLegend);
  settingsPanel.Children.Add(bufferInfo);
  note.Text="正常自动推进，漏检时才手动补推。";note.TextWrapping=TextWrapping.Wrap;note.FontSize=11;note.Foreground=new SolidColorBrush(Color.FromRgb(165,178,192));note.Margin=new Thickness(0,4,0,2);AddPlaybackUi(settingsPanel);settingsPanel.Children.Add(orderDebugToggle);settingsPanel.Children.Add(note);
  settingsExpander.Content=settingsPanel;settingsExpander.Expanded+=(_,_)=>{if(latestSample.ValueKind==JsonValueKind.Object){RefreshStatsText(latestSample,force:true);lastPreparationRender=default;UpdatePreparation(latestSample);}};grid.Children.Add(settingsExpander);
  if(chatGoal.HasGoal)todos.SetCurrent(chatGoal.Text);RenderTodos();
  backButton.Click+=(_,_)=>{if(FixedMode){showFixedOverview=!showFixedOverview;fixedUiKey="";return;}if(chatGoal.HasGoal){chatGoal.Back();hint.Text=chatGoal.Hint;}else{route.Back();hint.Text=route.Text;}};buttons.Children.Add(backButton);
  registryButton.Click+=(_,_)=>{try{new RegionalOverview(fixedGuide,id=>{fixedGuide.SelectModule(id);fixedActive="";fixedUiKey="";fixedWatch="";RefreshGuidePickers();}).Show();}catch(Exception ex){note.Text="区域清单暂时无法读取："+ex.Message;}};buttons.Children.Add(registryButton);
  string lastHudPositionSig="";
  void UpdateScreenToggleButton(){
   var en=UiI18n.IsEnglish;
   var pref=PortableHudPosition.LoadPreference(Root);
   var onSec=pref.mode=="secondary"&&PortableHudPosition.IsDockedOnSecondary;
   var corner=PortableHudPosition.AnchorLabel(pref.secondaryAnchor,en);
   HudUiPerf.SetContent(screenToggleButton,onSec?(en?"Game Screen":"回主屏"):(en?"2nd Screen":"切到副屏"));
   HudUiPerf.SetToolTip(screenToggleButton,onSec
    ?(en?$"Currently snapped to {corner} of secondary monitor. Click to move back to game screen (or next monitor).":$"当前已磁吸在副屏{corner}角（不遮挡主屏游戏画面）。点击切回主游戏屏（多副屏时依次轮换）。")
    :(en?$"Snap HUD magnetically to the {corner} corner of your secondary monitor (avoids overlaying 4K HDR game window).":$"一键将 HUD 磁吸到副屏{corner}角（彻底避开主屏游戏画面与 DWM 透明叠层）。"));
   HudUiPerf.SetContent(secondaryAnchorQuickButton,corner);
   HudUiPerf.SetToolTip(secondaryAnchorQuickButton,en?"Click to cycle secondary monitor snap corner (Top-Right / Top-Left / Bottom-Right / Bottom-Left).":"点击切换副屏磁吸角落（右上 / 左上 / 右下 / 左下）。");
   var wantVis=onSec?Visibility.Visible:Visibility.Collapsed;
   if(secondaryAnchorQuickButton.Visibility!=wantVis)secondaryAnchorQuickButton.Visibility=wantVis;
   HudUiPerf.SetContent(secondaryAnchorSettingButton,en?$"2nd Snap: {corner}":$"副屏吸附：{corner}");
   HudUiPerf.SetToolTip(secondaryAnchorSettingButton,en?"Choose which corner the HUD snaps to on a secondary monitor (Top-Right / Top-Left / Bottom-Right / Bottom-Left).":"设置 HUD 在副屏上的磁吸位置（右上 / 左上 / 右下 / 左下），切换后立即生效并记忆。");
  }
  void ClampPositionToGameScreen(){PortableHudPosition.ClampWindow(this,ref lastHudPositionSig,Root);UpdateScreenToggleButton();}
  void CycleSecondaryAnchor(){
   PortableHudPosition.CycleSecondaryAnchor(this,Root,ref lastHudPositionSig);
   UpdateScreenToggleButton();
  }
  screenToggleButton.Click+=(_,_)=>{
   var switched=PortableHudPosition.CycleDisplayMonitor(this,Root,ref lastHudPositionSig);
   UpdateScreenToggleButton();
   if(!switched)HudUiPerf.SetText(note,UiI18n.T("当前仅检测到 1 块显示器，无法切换到副屏。","Only 1 monitor detected; secondary monitor unavailable."));
  };
  secondaryAnchorQuickButton.Click+=(_,_)=>CycleSecondaryAnchor();
  secondaryAnchorSettingButton.Click+=(_,_)=>CycleSecondaryAnchor();
  buttons.Children.Add(screenToggleButton);
  buttons.Children.Add(secondaryAnchorQuickButton);
  ApplyUiLanguage();
  EventHandler onDisplayChanged=(_,_)=>{try{Dispatcher.BeginInvoke(()=>ClampPositionToGameScreen());}catch{}};
  Microsoft.Win32.SystemEvents.DisplaySettingsChanged+=onDisplayChanged;
  SourceInitialized+=(_,_)=>{
   var hwnd=new WindowInteropHelper(this).Handle;SetWindowLongPtr(hwnd,-20,(IntPtr)(GetWindowLongPtr(hwnd,-20).ToInt64()|0x08000000));
   HwndSource.FromHwnd(hwnd).AddHook((IntPtr h,int m,IntPtr w,IntPtr l,ref bool handled)=>{if(m==0x21){handled=true;return (IntPtr)3;}return IntPtr.Zero;});
   ClampPositionToGameScreen();
  };
  SizeChanged+=(_,_)=>ClampPositionToGameScreen();
  DpiChanged+=(_,_)=>ClampPositionToGameScreen();
  bool overlaysInitialized=false;Loaded+=async(_,_)=>{ClampPositionToGameScreen();if(overlaysInitialized)return;overlaysInitialized=true;try{guideMap=new GuideMapOverlay();}catch(Exception ex){Log("map_overlay_unavailable",new{error=ex.Message});}try{minimapRoute=new MinimapRouteOverlay(()=>guideMap?.IsMapOpen==true);minimapRoute.SetConfig(mapRouteConfig,persist:false);}catch(Exception ex){Log("minimap_overlay_unavailable",new{error=ex.Message});}try{worldMarkers=new WorldMarkerBridge();UpdateWorldToggle();if(worldMarkers!=null){navigationStatus.Text=worldMarkers.NavigationStatus;navigationStatus.ToolTip=worldMarkers.RouteHint;}UpdateDamageExpectedBanner();}catch(Exception ex){Log("world_markers_unavailable",new{error=ex.Message});}if(!idle)await StartProbe();else{state.Text=UiI18n.T("读取已暂停","Paused");hint.Text=UiI18n.T("点击“开始读取”继续自动推进。","Click Start to resume.");}};
  var timer=new DispatcherTimer{Interval=TimeSpan.FromSeconds(1)};timer.Tick+=(_,_)=>{
   ClampPositionToGameScreen();
   if(running&&lastSample!=DateTime.MinValue&&(DateTime.UtcNow-lastSample).TotalSeconds>3){aligned=false;HudUiPerf.SetText(state,UiI18n.T("状态过期，暂不推进","Stale snapshot · Paused"));HudUiPerf.SetEnabled(next,false);HudUiPerf.SetText(hint,UiI18n.T("等待下一次可信快照。","Waiting for fresh snapshot."));UpdatePreparation(default);}
   if(!running&&!paused&&!closing&&DateTime.UtcNow>=reconnectAfter){var lg=KnownBuilds.LiveGames();var one=lg.Length==1;foreach(var g in lg)g.Dispose();if(one){reconnectAfter=DateTime.UtcNow.AddSeconds(5);_=StartProbe();}}
   RenderBufferStatus();
   UpdateWorldToggle();
   RefreshMapRouteUi();
   RefreshNgpRandomizerUi();
   if(worldMarkers!=null&&(!worldMarkers.ShowDisconnectedGrace||!running||lastSample==DateTime.MinValue||(DateTime.UtcNow-lastSample).TotalSeconds>2)){var tn=worldMarkers.NavigationStatus;if(HudUiPerf.ShouldCommitThrottledNavStatus(tn,navigationStatus.Text,Environment.TickCount64,ref lastNavStatusCommitMs,500))HudUiPerf.SetText(navigationStatus,tn);HudUiPerf.SetToolTip(navigationStatus,worldMarkers.RouteHint);}
   UpdateDamageExpectedBanner();
   worldMarkers?.EnsureBackend();
  };timer.Start();
  var menuVisibility=new MenuVisibility();bool autoHidden=false;WriteHudVisibility(false,"startup");
  var visibilityTimer=new DispatcherTimer{Interval=TimeSpan.FromMilliseconds(200)};
  visibilityTimer.Tick+=(_,_)=>{if(closing)return;
   var fresh=lastSample!=DateTime.MinValue&&(DateTime.UtcNow-lastSample).TotalSeconds<3;
   var unavailableRecent=running&&lastUnavailable!=DateTime.MinValue&&(DateTime.UtcNow-lastUnavailable).TotalSeconds<3;
   var hideForCutscene=unavailableRecent&&(lastSample!=DateTime.MinValue||lastUnavailableHudHidden);
   var hidden=menuVisibility.Update(latestSample,Environment.TickCount64,fresh,hideForCutscene);
   worldMarkers?.SetExternalHidden(hidden);
   minimapRoute?.SetExternalHidden(hidden);
   var hideHudWindow=userHiddenByHotkey||(hidden&&!PortableHudPosition.IsDockedOnSecondary);
   if(hideHudWindow)SetBossMenuHidden(true);
   if(hideHudWindow&&!autoHidden){autoHidden=true;Hide();WriteHudVisibility(true,userHiddenByHotkey?"user_hotkey":"menu_or_cutscene");Log("guide_hidden_for_menu",new{at=DateTimeOffset.UtcNow,cutsceneUnavailable=hideForCutscene,userHotkey=userHiddenByHotkey});}else if(!hideHudWindow&&autoHidden){autoHidden=false;Show();WriteHudVisibility(false,"visible");Log("guide_restored_after_menu",new{at=DateTimeOffset.UtcNow});}
   if(!hideHudWindow)SetBossMenuHidden(false);
  };visibilityTimer.Start();
  var selfPid=Environment.ProcessId;
  bool playbackKeyWasDown=false;
  bool hoverProbeKeyWasDown=false;
  bool hoverAcceptKeyWasDown=false;
  var hotkeyTimer=new DispatcherTimer{Interval=TimeSpan.FromMilliseconds(80)};
  hotkeyTimer.Tick+=(_,_)=>{
   if(closing)return;
   var hk=HudHotkeys.Load(Root);
   if(hotkeyCaptureTarget!=null){
    if(Environment.TickCount64>hotkeyCaptureDeadlineMs){hotkeyCaptureTarget=null;UpdateHotkeyButtons();return;}
    var captured=HudHotkeys.PollCaptureKey(hotkeyCapturePrevDown);
    if(captured!=null){
     var nextKey=captured=="ESCAPE"?HudHotkeys.DisabledKey:captured=="BACK"?(hotkeyCaptureTarget=="hud"?HudHotkeys.DefaultToggleHudKey:HudHotkeys.DefaultToggleTrailKey):captured;
     var updated=hotkeyCaptureTarget=="hud"?hk with{toggleHudKey=nextKey}:hk with{toggleTrailKey=nextKey};
     HudHotkeys.Save(Root,updated);
     hotkeyCaptureTarget=null;
     hudKeyWasDown=true;trailKeyWasDown=true;
     UpdateHotkeyButtons();
    }
    return;
   }
   bool allow=feedbackWindow==null&&!HudHotkeys.AnyModifierHeld()&&HudHotkeys.IsEligibleForegroundWindow(selfPid);
   if(HudHotkeys.TryGetVirtualKey(hk.toggleHudKey,out var hudVk)){
    bool down=(GetAsyncKeyState(hudVk)&0x8000)!=0;
    if(HudHotkeys.EvaluateEdge(down,ref hudKeyWasDown,allow)){
     userHiddenByHotkey=!userHiddenByHotkey;
     if(userHiddenByHotkey){if(!autoHidden){autoHidden=true;Hide();SetBossMenuHidden(true);WriteHudVisibility(true,"user_hotkey");}}
     else if(autoHidden&&!menuVisibility.Update(latestSample,Environment.TickCount64,lastSample!=DateTime.MinValue&&(DateTime.UtcNow-lastSample).TotalSeconds<3,false)){SetBossMenuHidden(false);autoHidden=false;this.Show();WriteHudVisibility(false,"user_hotkey");}
     Log("hotkey_toggle_hud",new{at=DateTimeOffset.UtcNow,hidden=userHiddenByHotkey,key=hk.toggleHudKey});
    }
   }else hudKeyWasDown=false;
   if(HudHotkeys.TryGetVirtualKey(hk.toggleTrailKey,out var trailVk)){
    bool down=(GetAsyncKeyState(trailVk)&0x8000)!=0;
    if(HudHotkeys.EvaluateEdge(down,ref trailKeyWasDown,allow)){
     worldMarkers?.TogglePathDots();
     UpdateWorldToggle();
   RefreshMapRouteUi();
   RefreshNgpRandomizerUi();
     Log("hotkey_toggle_trail",new{at=DateTimeOffset.UtcNow,pathDots=worldMarkers?.Settings.pathDots,key=hk.toggleTrailKey});
    }
   }else trailKeyWasDown=false;
   // Ctrl+X: advance route playback & simulated HUD step (ONLY when Elden Ring or HUD is foreground, never steals Cut in other apps).
   bool ctrlDown=(GetAsyncKeyState(0x11)&0x8000)!=0;
   bool altDown=(GetAsyncKeyState(0x12)&0x8000)!=0;
   bool winDown=((GetAsyncKeyState(0x5B)|GetAsyncKeyState(0x5C))&0x8000)!=0;
   bool xDown=(GetAsyncKeyState(0x58)&0x8000)!=0;
   bool allowCtrlX=feedbackWindow==null&&ctrlDown&&!altDown&&!winDown&&HudHotkeys.IsEligibleForegroundWindow(selfPid);
   var dbgTools=DebugToolsSettings.Load(Root);
   if(dbgTools.playbackTools&&HudHotkeys.EvaluateEdge(xDown&&ctrlDown,ref playbackKeyWasDown,allowCtrlX)){
    StartOrAdvancePlayback();
    Log("hotkey_playback_next",new{at=DateTimeOffset.UtcNow,active=routePlayback.Active,index=routePlayback.Index,simNg=routePlayback.SimulateNg});
   }
   bool jDown=(GetAsyncKeyState(0x4A)&0x8000)!=0;
   if(dbgTools.hoverReorderTools&&HudHotkeys.EvaluateEdge(jDown&&ctrlDown,ref hoverProbeKeyWasDown,allowCtrlX)){
    HandleHoverProbeHotkey();
   }
   bool kDown=(GetAsyncKeyState(0x4B)&0x8000)!=0;
   if(dbgTools.hoverReorderTools&&HudHotkeys.EvaluateEdge(kDown&&ctrlDown,ref hoverAcceptKeyWasDown,allowCtrlX)){
    HandleHoverAcceptHotkey();
   }
  };hotkeyTimer.Start();
  Closed+=(_,_)=>{closing=true;RouteChainBuilder.HoverPreviewActive=false;try{hoverProbeCts?.Cancel();}catch{}MapForGoblinsBridge.WritePlaybackHideList(Root,false,Array.Empty<PlaybackStep>());Microsoft.Win32.SystemEvents.DisplaySettingsChanged-=onDisplayChanged;WriteHudVisibility(false,"closed");trajectory?.Dispose();trajectory=null;timer.Stop();visibilityTimer.Stop();hotkeyTimer.Stop();minimapRoute?.Close();guideMap?.Close();worldMarkers?.Dispose();bossWindow?.Close();preparationWindow?.Close();try{telemetryCts?.Cancel();}catch{}telemetryCts?.Dispose();telemetryCts=null;backend.Dispose();bufferBackend.Dispose();};
 }
 void ApplyUiLanguage(){
  bool en=UiI18n.IsEnglish;
  FontFamily=UiI18n.Font;
  Title=en?"GraceTrail · Fixed Route":"赐福引路 · 固定流程";
  headTitle.Text=en?"GraceTrail":"赐福引路";
  ApplyHeaderMetrics(en,headTitle,versionBadgeText,versionBadge,langToggle,worldToggle,closeButton);
  closeButton.Content="✕";
  closeButton.ToolTip=en?"Close HUD":"关闭向导";
  langToggle.Content=en?"中文":"EN";
  langToggle.ToolTip=en?"Switch HUD language to Chinese (中文)":"切换界面语言为英文 (English)";
  budgetButton.Content=en?"Equipment Budget":"装备预算";
  settingsExpander.Header=en?"Settings & Tools":"更多设置与工具";
  feedbackButton.Content=en?"Feedback":"问题／建议";
  routeModeLabel.Text=en?"Path: ":"指引：";
  goalDetailsButton.Content=en?"Details":"详情";
  backButton.Content=en?"Overview":"本段概览";
  next.Content=en?"Recheck":"重新核对";
  registryButton.Content=en?"Regions":"区域清单";
  var dispPref=PortableHudPosition.LoadPreference(Root);
  var onSecLang=dispPref.mode=="secondary"&&PortableHudPosition.IsDockedOnSecondary;
  var cornerLang=PortableHudPosition.AnchorLabel(dispPref.secondaryAnchor,en);
  screenToggleButton.Content=onSecLang?(en?"Game Screen":"回主屏"):(en?"2nd Screen":"切到副屏");
  screenToggleButton.ToolTip=onSecLang
   ?(en?$"Currently snapped to {cornerLang} of secondary monitor. Click to move back to game screen (or next monitor).":$"当前已磁吸在副屏{cornerLang}角（不遮挡主屏游戏画面）。点击切回主游戏屏（多副屏时依次轮换）。")
   :(en?$"Snap HUD magnetically to the {cornerLang} corner of your secondary monitor (avoids overlaying 4K HDR game window).":$"一键将 HUD 磁吸到副屏{cornerLang}角（彻底避开主屏游戏画面与 DWM 透明叠层）。");
  secondaryAnchorQuickButton.Content=cornerLang;
  secondaryAnchorQuickButton.ToolTip=en?"Click to cycle secondary monitor snap corner (Top-Right / Top-Left / Bottom-Right / Bottom-Left).":"点击切换副屏磁吸角落（右上 / 左上 / 右下 / 左下）。";
  secondaryAnchorSettingButton.Content=en?$"2nd Snap: {cornerLang}":$"副屏吸附：{cornerLang}";
  secondaryAnchorSettingButton.ToolTip=en?"Choose which corner the HUD snaps to on a secondary monitor (Top-Right / Top-Left / Bottom-Right / Bottom-Left).":"设置 HUD 在副屏上的磁吸位置（右上 / 左上 / 右下 / 左下），切换后立即生效并记忆。";
  UpdateHotkeyButtons();
  restart.Content=running?(en?"Pause":"暂停读取"):(en?"Start":"开始读取");
  if(trajectoryButton!=null){trajectoryButton.Content=TrajectoryModeLabel(TrajectorySettings.Load(Root).EffectiveMode);trajectoryButton.ToolTip=TrajectoryModeTooltip();}
  if(archivesButton!=null)archivesButton.Content=UiI18n.T("自动存档：选择与恢复…","Auto-Saves: Browse & Restore...");
  if(resetSlotButton!=null){resetSlotButton.Content=UiI18n.T("重置本槽向导（重新核对进度）","Reset Slot Progress");resetSlotButton.ToolTip=UiI18n.T("清除当前槽位的向导缓存并保留备份，随后按游戏中的真实完成记录重新接续。不会重置游戏进度，也不会影响其他角色槽位。","Clears guide cache for this save slot (backing it up) and re-syncs from live game flags.");}
  nearbyToggle.Content=worldMarkers?.Settings.nearbyItems==true?UiI18n.T("附近物品标记：开","Nearby Items: On"):UiI18n.T("附近物品标记：关","Nearby Items: Off");
  manualSkipHistory.Content=UiI18n.T($"手动跳过记录（{fixedGuide.ManualSkipped.Length}）",$"Skipped Steps ({fixedGuide.ManualSkipped.Length})");
  choiceHistory.Content=UiI18n.T("剧情／结局分支选择","Story / Ending Branches");
  collectionFilterButton.Content=UiI18n.T("收集范围筛选…","Collection Filter...");
  if(safetyButton!=null)safetyButton.Content=UiI18n.T("机关／不可逆检查","Safety & Progression Check");
  bossDetailsButton.Content=UiI18n.T("查看详细","Boss Details");
  if(!running){state.Text=UiI18n.T("准备读取…","Ready…");stats.Text=UiI18n.T("不会暂停游戏或抢占键盘焦点","Read-only · Never steals focus");hint.Text=UiI18n.T("等待有效状态快照。","Waiting for game snapshot…");note.Text=UiI18n.T("正常自动推进，漏检时才手动补推。","Auto-advances on completion.");}
  RefreshGuidePickers();
  var opts=CurrentRouteModeOptions;
  updatingRouteMode=true;
  routeModePicker.ItemsSource=opts;
  updatingRouteMode=false;
  UpdateWorldToggle();
  RefreshMapRouteUi();
  RefreshNgpRandomizerUi();
  RefreshPlaybackUi();
  if(worldMarkers!=null)navigationStatus.Text=worldMarkers.NavigationStatus;
  UpdateDamageExpectedBanner();
  fixedUiKey="";
 }
 void BeginHotkeyCapture(string target){
  hotkeyCaptureTarget=target;
  hotkeyCaptureDeadlineMs=Environment.TickCount64+6000;
  hotkeyCapturePrevDown.Clear();
  UpdateHotkeyButtons();
 }
 void UpdateHotkeyButtons(){
  bool en=UiI18n.IsEnglish;
  var hk=HudHotkeys.Load(Root);
  var hudDisp=hotkeyCaptureTarget=="hud"?(en?"Press key…":"按键中…"):HudHotkeys.DisplayKey(hk.toggleHudKey,en);
  var trailDisp=hotkeyCaptureTarget=="trail"?(en?"Press key…":"按键中…"):HudHotkeys.DisplayKey(hk.toggleTrailKey,en);
  HudUiPerf.SetContent(hudHotkeyButton,en?$"HUD Key: {hudDisp}":$"HUD热键：{hudDisp}");
  HudUiPerf.SetToolTip(hudHotkeyButton,en?"Global hotkey to toggle HUD visibility (default Y). Click then press A–Z / 0–9 / F1–F12 to rebind, Esc to disable, Backspace to reset.":"切换 HUD 显示/隐藏的热键（默认 Y）。点击后按任意键（A–Z / 0–9 / F1–F12）修改，按 Esc 禁用，按 Backspace 恢复默认。");
  HudUiPerf.SetContent(trailHotkeyButton,en?$"Trail Key: {trailDisp}":$"导航线热键：{trailDisp}");
  HudUiPerf.SetToolTip(trailHotkeyButton,en?"Global hotkey to toggle 3D ground navigation trail (default U). Click then press A–Z / 0–9 / F1–F12 to rebind, Esc to disable, Backspace to reset.":"切换 3D 地面导航线显示/隐藏的热键（默认 U）。点击后按任意键（A–Z / 0–9 / F1–F12）修改，按 Esc 禁用，按 Backspace 恢复默认。");
 }
 [DllImport("user32.dll")] static extern short GetAsyncKeyState(int vKey);
 void UpdateDamageExpectedBanner(){
  var warn=worldMarkers?.DamageExpectedWarning;
  if(!string.IsNullOrWhiteSpace(warn)){HudUiPerf.SetText(damageExpectedText,warn);HudUiPerf.SetVisibility(damageExpectedBanner,Visibility.Visible);}
  else{HudUiPerf.SetText(damageExpectedText,"");HudUiPerf.SetVisibility(damageExpectedBanner,Visibility.Collapsed);}
  var wp=worldMarkers?.LegacyWatchpointWarning;
  if(!string.IsNullOrWhiteSpace(wp)){HudUiPerf.SetText(watchpointText,wp);HudUiPerf.SetVisibility(watchpointBanner,Visibility.Visible);}
  else{HudUiPerf.SetText(watchpointText,"");HudUiPerf.SetVisibility(watchpointBanner,Visibility.Collapsed);}
 }
 void UpdateWorldToggle(){bool en=WorldMarkerBridge.IsEnglishUi();var opts=CurrentRouteModeOptions;var mode=worldMarkers?.RouteDisplayMode??"off";var targetOpt=opts.FirstOrDefault(o=>o.mode==mode)??opts[0];if(!ReferenceEquals(routeModePicker.SelectedItem,targetOpt)){updatingRouteMode=true;routeModePicker.SelectedItem=targetOpt;updatingRouteMode=false;}HudUiPerf.SetToolTip(routeModePicker,en
  ?"Changing the trail keeps your route intact.\nFollow the cloudray, the leading mirror shard or the shooting star.\n\nShuffle per Goal cycles through 16 styles in random order,\nfrom Starry Grace to Star River. Each new goal gets a different style.\nReplanning or briefly hiding the trail keeps the current style."
  :"切换指引样式不会改变路线。\n跟随云鳐、镜片尖端或流星飞行的方向前进。\n\n随机 · 每个目标包含星辰导虫至星空 · 天河共 16 款。\n每换一个目标就换一款，每轮各出现一次。\n同一目标重新算路或暂时隐藏指引时，样式保持不变。");HudUiPerf.SetContent(worldToggle,en?(worldMarkers?.Settings.enabled!=true?"Ground: Off":!worldMarkers.Connected?"Ground: Wait":worldMarkers.CurrentTerrainAllowed?"Ground: On":"Ground: Auto"):(worldMarkers?.Settings.enabled!=true?"地面：关":!worldMarkers.Connected?"地面：未连接":worldMarkers.CurrentTerrainAllowed?"地面：开":"地面：自动"));HudUiPerf.SetToolTip(worldToggle,(worldMarkers?.Connected==true?(en?"3D ground guidance for dungeons, caves, and marked complex DLC areas.":"地面指引优先用于地下城、洞窟和已标注的DLC复杂地形，普通野外自动停画。当前提供近处目标落点；沿路方向箭头还需逐段核对通路。"):(en?"Click to connect 3D ground marker overlay to the offline game.":"点击开启后会连接当前离线游戏的地面标记组件。"))+(string.IsNullOrWhiteSpace(worldMarkers?.LastError)?"":"\n"+worldMarkers.LastError));}
 async Task RequestNext(bool automatic=false,bool recovery=false){
  if(FixedMode){fixedGuide.Reset();fixedUiKey="";return;}
  if(requestingNext||closing)return;
  EnsureBuffer();
  if(TryAdvanceBuffered(automatic,recovery))return;
  if(fillingBuffer){
   var previous=chatGoal.Text;requestingNext=true;requestLabel="已完成，正在等待第一条预备指引…";todos.Complete(previous,automatic,automatic&&acceptance.CompletionBasis=="already_satisfied");RenderTodos();
   try{while(fillingBuffer&&goalBuffer.Count==0&&!closing&&chatGoal.Text==previous)await Task.Delay(100);}finally{requestingNext=false;}
   if(closing||chatGoal.Text!=previous)return;
   if(TryAdvanceBuffered(automatic,recovery))return;
  }
  await BuildPlan(false,automatic,recovery);
 }
 async Task PrepareAcceptance(){attemptedContract=chatGoal.Text;await BuildPlan(true,false);}
 async Task BuildPlan(bool attach,bool automatic,bool recovery=false){
  if(FixedMode)return;
  if(requestingNext||closing)return;
  preparationProblem="";
  chatGoal.Refresh();var previous=chatGoal.HasGoal?chatGoal.Text:route.Text;
  var previousRaw=chatGoal.Text;requestingNext=true;next.IsEnabled=false;requestLabel=attach?"正在为当前目标建立验收条件…":automatic?"已打勾，正在生成下一项…":"已手动确认，正在生成下一项…";hint.Text=previous;state.Text=requestLabel;note.Text="不写入游戏进度；每条指引单独验收。";
  if(!attach)todos.Complete(previous,automatic,automatic&&acceptance.CompletionBasis=="already_satisfied");else todos.SetCurrent(previous);RenderTodos();
  try{
   Log(attach?"acceptance_requested":automatic?"auto_next_requested":"manual_next_requested",new {previous,map});
   if(!attach&&!recovery){var learned=await learning.Complete(previousRaw,automatic?(acceptance.CompletionBasis=="already_satisfied"?"state_already_satisfied":"detector_completion"):"user_manual_confirmation");Log("learning_completed",new{goal=previousRaw,result=learned});}
   var confirmationsPath=Path.Combine(Root,"user-confirmed-progress.json");var confirmations=File.Exists(confirmationsPath)?File.ReadAllText(confirmationsPath):"没有额外用户确认。";
   var catalog=DetectorResearch.Prepare(previous,map);
   var action=attach?"为当前指引建立验收条件，不改变任务含义；当前任务尚未声明完成。":automatic?"当前目标的验收条件已持续满足，请根据它提供下一步。仅条件本身被验证，不代表其他复合动作完成。":"用户手动报告当前目标完成，请提供下一步，不把用户报告说成内存验证。";
   var prompt=action+"\n当前指引："+previous+"\n上一验收契约："+JsonSerializer.Serialize(acceptance.Plan)+"\n用户明确确认："+confirmations+"\n内存快照："+(latestSample.ValueKind==JsonValueKind.Undefined?latestStats:latestSample.GetRawText())+"\n允许的检测目录及源码证据："+catalog+"\n输出JSON，instruction只含一个小目标，120字以内。mode只能flag_true/all_flags_true/map_arrival/manual。组合条件最多4个目录ID，用英文逗号分隔；manual用空串。先研究researchEvidence的原文再生成实验检测。evidence用中文说明面板等待的证据，limitation写出语义不确定性。不能因未经实测就一律manual：有明确源码含义可以先实验；没有充分源码依据仍manual。禁止编造事件ID。到达地图区块不能证明交谈/交付/拾取/击败/激活完成；拥有动作不等于使用动作。优先选择尚未完成的目标；若规划期间玩家已提前完成，允许根据当前状态补判。未知背包数量不要假设。";
   prompt+="\n最近完成的待办及证据来源："+JsonSerializer.Serialize(todos.Items.Where(t=>t.Done).TakeLast(12))+"\n不要把已经完成的同一任务换个说法重复下发。尤其用户已确认对话重复时，不得再次要求继续对话来确认重复。区分初次交谈与后续交差，继续推进不同目标。";
   prompt+="\n本次运行已经验收的条件（不要再次下发相同条件）："+JsonSerializer.Serialize(consumedConditions)+"\n玩家可能连续完成多个动作；新目标会先检查当前状态，已满足会标为提前完成，不要求再次触发。";
   var pendingPath=Path.Combine(Root,"pending-plan.json");
   prompt+="\n"+DialogueGroups.Context;
   prompt+="\n"+PlanQuality.Policy;
   prompt+="\n离开区域前的固定拾取清单（优先完成，不得按价值省略）："+AreaChecklist.Context(map,latestSample);
   string? savedReply=null;
   if(!attach&&File.Exists(pendingPath)){try{using var saved=JsonDocument.Parse(File.ReadAllText(pendingPath));if(saved.RootElement.GetProperty("previous").GetString()==previousRaw)savedReply=saved.RootElement.GetProperty("plan").GetRawText();}catch{}}
   if(savedReply!=null){try{var savedPlan=ModelJson.Object(savedReply,"instruction").Deserialize<GoalPlan>();if(savedPlan==null||string.IsNullOrWhiteSpace(savedPlan.instruction)||string.IsNullOrWhiteSpace(savedPlan.evidence))throw new Exception("空指引");}catch{File.Move(pendingPath,pendingPath+".invalid-"+DateTime.UtcNow.Ticks);savedReply=null;Log("invalid_pending_plan_discarded",new{previous});}}
   var reply=savedReply??await backend.AskAsync(prompt,Acceptance.Schema);
   var provisional=ModelJson.Object(reply,"instruction").Deserialize<GoalPlan>()??throw new Exception("目标格式错误");
   if(string.IsNullOrWhiteSpace(provisional.instruction)||string.IsNullOrWhiteSpace(provisional.evidence))throw new Exception("未生成可下发目标："+(provisional.evidence.Length>180?provisional.evidence[..180]:provisional.evidence));
   pendingInstruction=provisional.instruction;
   if(!attach)File.WriteAllText(pendingPath,JsonSerializer.Serialize(new{previous=previousRaw,plan=provisional}));
   var researchQuery=provisional.instruction;
   {
    var querySchema=new{type="object",additionalProperties=false,required=new[]{"query"},properties=new{query=new{type="string"}}};
    var queryReply=await backend.AskAsync("仅为本地检测资料检索翻译任务中的目标物品、头目、NPC和地点：返回准确英文名称，多个用分号连接。不返回事件ID，不推断完成状态。不确定则query为空。任务："+provisional.instruction,querySchema);
    researchQuery+=" "+ModelJson.Object(queryReply,"query").GetProperty("query").GetString();
   }
   catalog=DetectorResearch.Prepare(researchQuery,map);
   if(provisional.mode=="manual"){
    reply=await backend.AskAsync("请对下面已拟定的任务做检测研究，不改变instruction。根据随附的公开源码索引，为它优先生成实验性flag_true/all_flags_true条件，有充分映射才选，不得用无关标记凑数。确实无依据才保留manual。跳下、初次交谈、相识、交谈重复和获得物品分别判断。all_flags_true的target是最多4个ID用英文逗号分隔，flag_true只能1个。evidence写清楚来源含义，limitation标注待实测。\n拟定目标："+JsonSerializer.Serialize(provisional)+"\n源码索引（参考数据）："+catalog,Acceptance.Schema);
   }
   var plan=Acceptance.Parse(reply,catalog);
   if(!attach)AreaChecklist.CheckExit(plan,map,latestSample,Array.Empty<string>());
   await DetectorResearch.Preflight(plan);
   if(plan.instruction!=provisional.instruction)throw new Exception("检测研究改变了任务内容，已拒绝覆盖");
   if(!attach&&plan.mode!="manual"&&consumedConditions.Contains(Acceptance.Key(plan)))throw new Exception("模型重复下发本次已验收条件，已停止循环推进；请重试下一步。");
   if(!attach&&plan.mode!="manual"&&Acceptance.Matches(plan,latestSample))Log("goal_already_satisfied_at_issue",new {plan});
   if(chatGoal.Text!=previousRaw){Log("manual_next_superseded",new {reply});note.Text="聊天目标已更新，保留较新的目标。";return;}
   DetectorResearch.Watch(plan.mode==ShopStock.Mode?ShopStock.Flags(plan.target):plan.mode is "flag_true" or "all_flags_true"?plan.target.Split(','):Array.Empty<string>());
   preparationRetries=0;retryAfter=DateTime.MaxValue;if(!attach&&File.Exists(pendingPath))File.Delete(pendingPath);
   chatGoal.SetLocal(plan.instruction);acceptance.Install(plan,latestSample);attemptedContract=plan.instruction;hint.Text=plan.instruction;note.Text=acceptance.Label;todos.SetCurrent(plan.instruction,attach);RenderTodos();Log(attach?"acceptance_attached":"goal_generated",new {previous,plan,source=attach?"contract_only":automatic?"detected_completion":"user_confirmation"});learningStartedFor=plan.instruction;await learning.Begin(plan.instruction);
  }catch(Exception ex){preparationRetries++;retryAfter=DateTime.UtcNow.AddSeconds(10*preparationRetries);preparationProblem="下一项检测准备未完成："+ex.Message+(preparationRetries<3?" 将自动重试。":" 自动重试仍失败，保留已完成记录。");hint.Text=previous;note.Text=preparationProblem;Log("plan_preparation_failed",new{previous,error=ex.Message,attempt=preparationRetries});}
  finally{requestingNext=false;next.IsEnabled=running&&lastSample!=DateTime.MinValue&&(DateTime.UtcNow-lastSample).TotalSeconds<3;}
 }
 async Task StartProbe(){
  if(running||closing)return;running=true;paused=false;validated=false;aligned=false;samples=0;changes=0;lastSample=DateTime.MinValue;HudUiPerf.SetEnabled(restart,true);HudUiPerf.SetContent(restart,UiI18n.T("暂停读取","Pause"));HudUiPerf.SetEnabled(next,false);HudUiPerf.SetText(state,UiI18n.T("只读连接中…","Connecting…"));
  resumeCompletedOnStartup=acceptance.Fired;preparationRetries=0;retryAfter=DateTime.MinValue;
  try{
   if(Process.GetProcesses().Any(p=>p.ProcessName.StartsWith("EasyAntiCheat",StringComparison.OrdinalIgnoreCase)))throw new Exception("EAC 已启动，停止只读连接");
   telemetryCts?.Dispose();
   telemetryCts=new CancellationTokenSource();
   var ct=telemetryCts.Token;
   using var pipe=new NamedPipeClientStream(".",TelemetryPipeName,PipeDirection.In,PipeOptions.Asynchronous);
   try{
    await pipe.ConnectAsync(3000,ct);
   }catch(Exception ex) when (ex is TimeoutException or IOException){
    if(!closing&&!paused)HudUiPerf.SetText(state,UiI18n.T("等待游戏内只读遥测就绪…","Waiting for in-game telemetry…"));
    return;
   }
   using var pipeReader=new StreamReader(pipe,Encoding.UTF8,false,65536,leaveOpen:true);
   using var coalescer=new HudUiPerf.ProbeSampleCoalescer();
   using var drainSignal=new SemaphoreSlim(0);
   var readerDone=false;
   Exception? readerError=null;
   var readerTask=Task.Run(async()=>{
    string prevMap="";bool prevDead=false;
    try{
     while(!closing&&!ct.IsCancellationRequested){
      var line=await pipeReader.ReadLineAsync(ct);
      if(line==null)break;
      if(line.Length==0)continue;
      var parsed=JsonDocument.Parse(line);
      var root=parsed.RootElement;
      var msgType=root.TryGetProperty("type",out var tp)?tp.GetString():null;
      bool urgent=msgType!="sample";
      if(!urgent){
       var curMap=root.TryGetProperty("map",out var mp)?(mp.GetString()??""):"";
       var curDead=root.TryGetProperty("hp",out var hpEl)&&hpEl.ValueKind==JsonValueKind.Number&&hpEl.TryGetInt32(out var hpVal)&&hpVal<=0;
       if(curMap!=prevMap||curDead!=prevDead)urgent=true;
       prevMap=curMap;prevDead=curDead;
      }
      coalescer.Enqueue(parsed,urgent);
      if(drainSignal.CurrentCount==0)drainSignal.Release();
     }
    }catch(OperationCanceledException){}
    catch(IOException){}
    catch(Exception ex){if(!ct.IsCancellationRequested)readerError=ex;}
    finally{Volatile.Write(ref readerDone,true);try{drainSignal.Release();}catch{}}
   },ct);
   long lastSteadySampleTickMs=0;
   while(!closing&&!ct.IsCancellationRequested){
    using var doc=coalescer.TryDequeue(out var wasUrgent);
    if(doc==null){
     if(Volatile.Read(ref readerDone))break;
     try{await drainSignal.WaitAsync(ct);}catch(OperationCanceledException){break;}
     continue;
    }
    var value=doc.RootElement;var type=value.GetProperty("type").GetString();
    if(type=="attachment"){natural.Reset();naturalGamePid=value.GetProperty("processId").GetInt32();if(UiI18n.SyncWithRunningGame(Root))Dispatcher.Invoke(ApplyUiLanguage);Log("reader_attachment",new{gameProcessId=value.GetProperty("processId").GetInt32(),flagCapacity=value.TryGetProperty("flagCapacity",out var capacity)?capacity.GetInt32():(int?)null,access=value.GetProperty("access").GetString(),positionSource=value.TryGetProperty("positionSource",out var readerPositionSource)?readerPositionSource.GetString():"unknown_legacy"});validated=KnownBuilds.Has(value.GetProperty("exeHash").GetString());if(!validated)throw new Exception("游戏构建未验证，停止测试");if(!value.TryGetProperty("flagCapacity",out var readerCapacity)||!readerCapacity.TryGetInt32(out var supportedFlags)||supportedFlags<DetectionLimits.MaxBatch)throw new Exception("检测器容量与向导不匹配，请同步更新只读检测器；停止自动推进");var newSession=value.GetProperty("processId").ToString()+":"+value.GetProperty("processStart").ToString();if(bufferSession!=newSession){fixedGuide.ResetDetectedSession();TrajectoryBuffer.Reset();}bufferSession=newSession;trajectory?.Dispose();trajectory=new TrajectoryRecorder(Root,value);continue;}
    if(type!="sample"||!validated){if(type=="unavailable"){lastUnavailable=DateTime.UtcNow;lastUnavailableHudHidden=MenuVisibility.HudSuppressed(value);}natural.Reset();acceptance.BreakContinuity();aligned=false;HudUiPerf.SetEnabled(next,false);HudUiPerf.SetText(state,UiI18n.T("暂时无法读取，等待加载完成","Waiting for game load…"));continue;}
    if(value.GetProperty("map").GetString()?.StartsWith("m255_")==true){lastUnavailable=DateTime.UtcNow;lastUnavailableHudHidden=MenuVisibility.HudSuppressed(value);acceptance.BreakContinuity();continue;}
    var at=value.GetProperty("at").GetDateTimeOffset();if((DateTimeOffset.UtcNow-at).TotalSeconds>3){continue;}lastSample=DateTime.UtcNow;lastUnavailable=DateTime.MinValue;lastUnavailableHudHidden=false;samples++;
    map=value.GetProperty("map").GetString()??"未知";
    if(FixedMode){
     if(!aligned)aligned=true;
     RefreshStatsText(value);
     latestSample=value.Clone();
     if(HudUiPerf.ShouldRunSteadySampleTick(wasUrgent,Environment.TickCount64,ref lastSteadySampleTickMs,200)){
      TickFixedGuide(value);
     }
     bool? needsVerify=string.IsNullOrEmpty(fixedActive)?false:(fixedGuide.LastDispatchedStep is {id:var sid}&&sid==fixedActive&&(!fixedGuide.LastDispatchedStep.locationVerified||fixedGuide.LastDispatchedStep.status!="ready")?true:(bool?)null);
     trajectory?.Publish(value,fixedActive,needsVerify);
     continue;
    }
    var hp=value.GetProperty("hp").GetInt32();var max=value.GetProperty("maxHp").GetInt32();var flags=value.GetProperty("flags");
    bool? Flag(string id)=>flags.TryGetProperty(id,out var flag)&&flag.ValueKind is JsonValueKind.True or JsonValueKind.False?flag.GetBoolean():null;
    var grace=Flag("73011");var boss=Flag("30110800");var reward=Flag("520030");
    if(!FixedMode&&aligned&&((oldGrace==true&&grace==false)||(oldBoss==true&&boss==false)||(oldReward==true&&reward==false)))throw new Exception("进度回退或角色变化，停止自动推进");
    var inside=map=="m30_11_00_00";var advanced=route.Detect(inside,grace,boss,reward);
    if(!aligned){Log("initial_alignment",route.Index);aligned=true;}else if(advanced>0){changes++;Log("auto_advance",route.Index);}
    oldGrace=grace;oldBoss=boss;oldReward=reward;
    HudUiPerf.SetText(state,inside?"实时连接 · 死亡降临地下墓地":"实时连接 · 当前区域无测试路线");
    RefreshStatsText(value,force:true);
    latestStats=$"地图 {map}，血量 {hp}/{max}，等级 {value.GetProperty("level").GetInt32()}，采样时间 {at:O}。没有背包与NPC交付检测。";
    latestSample=value.Clone();
    trajectory?.Publish(value,null,false);
    if(!requestingNext&&acceptance.Fired&&preparationProblem.Length>0&&preparationRetries<3&&DateTime.UtcNow>=retryAfter){retryAfter=DateTime.MaxValue;_=RequestNext(true,true);}
    hint.Text=inside?route.Text:$"当前地图：{map}\n此区域尚未配置已验证的路线，不会套用地下墓地指引。";
    next.IsEnabled=inside&&hp>0;note.Text=route.Index>=4?"只核对了头目与护符，不代表区域全收集。":"检测到已验证条件后自动进入下一步。";
    chatGoal.Refresh();
    if(chatGoal.HasGoal){state.Text="实时向导 · "+(acceptance.Plan?.instruction==chatGoal.Text&&acceptance.Plan.mode!="manual"?"自动验收":"手动兜底 / 条件准备中");hint.Text=chatGoal.Text;next.IsEnabled=hp>0;
     if(acceptance.Plan?.instruction==chatGoal.Text){
      if(acceptance.Plan.mode=="manual"&&!requestingNext&&attemptedContract!=chatGoal.Text){_=PrepareAcceptance();}
      note.Text=acceptance.Label;
      if(acceptance.Plan.mode=="manual"&&learning.Status.Length>0)note.Text+="\n学习："+learning.Status;
      if(!requestingNext&&!acceptance.Fired&&learningStartedFor!=chatGoal.Text){learningStartedFor=chatGoal.Text;_=learning.Begin(chatGoal.Text);}
      if(!requestingNext&&acceptance.Observe(value,DateTimeOffset.UtcNow)){
       acceptance.Consume();consumedConditions.Add(Acceptance.Key(acceptance.Plan));Log("acceptance_met",new {plan=acceptance.Plan,at,map,basis=acceptance.CompletionBasis});_=RequestNext(true);
      }else if(!requestingNext&&resumeCompletedOnStartup&&acceptance.Fired&&hp>0){
       resumeCompletedOnStartup=false;consumedConditions.Add(Acceptance.Key(acceptance.Plan));Log("completed_goal_resumed",new{plan=acceptance.Plan});_=RequestNext(true,true);
      }
     }
     else if(!requestingNext&&attemptedContract!=chatGoal.Text){_=PrepareAcceptance();}
    }
    if(chatGoal.HasGoal)todos.SetCurrent(chatGoal.Text);RenderTodos();
    if(requestingNext){state.Text=requestLabel;hint.Text=todos.Current?.Text??chatGoal.Text;note.Text="收到下一项目标和验收条件后自动显示。";next.IsEnabled=false;}
    else if(preparationProblem.Length>0){state.Text="上一项已完成 · 下一项未下发";hint.Text="待下发（检测准备中）：\n"+pendingInstruction;currentCheck.IsChecked=false;note.Text=preparationProblem;}
    if(!requestingNext&&chatGoal.HasGoal){
     var feedbackFile=Path.Combine(Root,"pending-user-completion.json");
     if(File.Exists(feedbackFile)){
      try{using var feedback=JsonDocument.Parse(File.ReadAllText(feedbackFile));var f=feedback.RootElement;
       if(f.GetProperty("expectedInstruction").GetString()==chatGoal.Text){
        var acknowledged=Path.Combine(Root,"user-completion-acknowledged.json");File.Move(feedbackFile,acknowledged,true);
        Log("user_completion_received",new{instruction=chatGoal.Text,source="explicit_user_message",statement=f.GetProperty("statement").GetString()});_=RequestNext(false);
       }
     }catch(IOException){}catch(JsonException){}
     }
    }
    EnsureBuffer();
    RenderBufferStatus();
   }
   await readerTask;
   if(readerError!=null&&!closing&&!paused)throw readerError;
   if(!closing)HudUiPerf.SetText(state,paused?UiI18n.T("读取已暂停","Paused"):UiI18n.T("读取已结束 · 游戏可能已退出","Stopped · Game exited"));
  }catch(Exception ex){if(!closing){HudUiPerf.SetText(state,UiI18n.T("读取停止","Stopped"));HudUiPerf.SetText(hint,ex.Message);if(ex.Message.Contains("未验证")||ex.Message.Contains("角色变化")||ex.Message.Contains("EAC"))paused=true;Log("probe_failed",new{error=ex.Message,paused});}}
  finally{trajectory?.Dispose();trajectory=null;running=false;lastUnavailable=DateTime.MinValue;lastUnavailableHudHidden=false;reconnectAfter=DateTime.UtcNow.AddSeconds(5);HudUiPerf.SetEnabled(next,false);HudUiPerf.SetEnabled(restart,true);HudUiPerf.SetContent(restart,UiI18n.T("继续读取","Resume"));HudUiPerf.SetText(stats,stats.Text.Replace("自动监测中","最后读数，已停止更新").Replace("  Live","  Idle"));try{telemetryCts?.Cancel();}catch{}Log("trial_finished",new {samples,changes});}
 }
 void RenderTodos(){
  if(todoVersion==todos.Version)return;todoVersion=todos.Version;completedRows.Children.Clear();
  foreach(var item in todos.Items.Where(x=>x.Done&&x.Id!=todos.Current?.Id).TakeLast(3)){
   var text=new TextBlock{Text=(item.CompletionSource=="user_confirmed_unverified"?"[用户确认 · 检测未经验证] ":item.CompletionSource=="detected_preexisting"?"[提前完成] ":"")+item.Text,TextWrapping=TextWrapping.Wrap,MaxWidth=385,Foreground=Brushes.LightGray,TextDecorations=TextDecorations.Strikethrough,FontSize=12};
   var row=new CheckBox{Content=text,IsChecked=true,IsHitTestVisible=false,Focusable=false,Opacity=0.7,Margin=new Thickness(0,0,0,10),ToolTip=item.CompletionSource=="detected"?"自动检测完成":item.CompletionSource=="detected_preexisting"?"当前条件已满足：提前完成":"手动确认完成"};completedRows.Children.Add(row);
  }
  currentCheck.IsChecked=todos.Current?.Done==true;
  currentCheck.ToolTip=todos.Current?.Done==true?(todos.Current.CompletionSource=="detected"?"自动检测完成":todos.Current.CompletionSource=="detected_preexisting"?"提前完成":todos.Current.CompletionSource=="user_confirmed_unverified"?"用户确认完成；检测未经验证":"手动确认完成"):"进行中";
 }
 static void Log(string kind,object value){try{File.AppendAllText(Path.Combine(Root,"hud-trial.jsonl"),JsonSerializer.Serialize(new {at=DateTimeOffset.UtcNow,kind,value})+Environment.NewLine);}catch{}}
 [DllImport("user32.dll",EntryPoint="GetWindowLongPtrW")]static extern IntPtr GetWindowLongPtr(IntPtr h,int index);
 [DllImport("user32.dll",EntryPoint="SetWindowLongPtrW")]static extern IntPtr SetWindowLongPtr(IntPtr h,int index,IntPtr value);
}






