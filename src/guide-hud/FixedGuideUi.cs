using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Media;
using System.Windows.Markup;
using System.Windows.Input;
using System.Collections.Generic;
namespace GuideTestHud;
sealed partial class Hud {
 static bool FixedMode=>true;
 FixedGuide fixedGuide=new(FixedGuide.Load(),Path.Combine(Root,"fixed-guide-progress.json"));
 readonly DoorGoalDispatch doorDispatch=new();
 NearbyCollectibles? nearbyCollectibles;
 readonly Button nearbyToggle=new(){Content=UiI18n.T("附近物品标记：开","Nearby Items: On"),Margin=new Thickness(0,2,0,0),FontSize=11};
 Button? archivesButton,resetSlotButton;
 sealed record PickerItem(string id,string title);
 readonly TextBlock nearbyLegend=new(){FontSize=11,Foreground=Brushes.LightSteelBlue,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,2,0,4)};
 readonly ComboBox guidePicker=new(){Height=28,DisplayMemberPath="title",Margin=new Thickness(0,7,0,4)};
 readonly ComboBox chapterPicker=new(){Height=26,DisplayMemberPath="title",Margin=new Thickness(0,0,0,3)};
 readonly StackPanel upcomingRows=new();
 readonly TextBlock graceReference=new(){FontSize=12,Foreground=Brushes.LightSteelBlue,TextWrapping=TextWrapping.Wrap,MaxHeight=42,Margin=new Thickness(0,4,0,4)};
 readonly NpcSummonSign[] hudSummonSigns=NpcSummonSigns.Load();
 readonly TextBlock summonBannerText=new(){FontSize=12.5,FontWeight=FontWeights.SemiBold,Foreground=new SolidColorBrush(Color.FromRgb(255,224,102)),TextWrapping=TextWrapping.Wrap};
 readonly Border summonBanner=new(){Background=new SolidColorBrush(Color.FromArgb(215,52,38,8)),BorderBrush=new SolidColorBrush(Color.FromArgb(235,255,213,79)),BorderThickness=new Thickness(1.5),CornerRadius=new CornerRadius(4),Padding=new Thickness(8,5,8,5),Margin=new Thickness(0,6,0,4),Visibility=Visibility.Collapsed};
 void UpdateSummonBanner(GuideStep? step,JsonElement sample){
  // Ticket 20261130-154432-b92ea6b4: hide the HUD NPC summon text banner while preserving 3D summon beacons & map gold stars.
  HudUiPerf.SetVisibility(summonBanner,Visibility.Collapsed);
 }
 readonly TextBlock visitSummary=new(){Foreground=Brushes.LightSteelBlue,FontSize=12,TextWrapping=TextWrapping.Wrap,MaxHeight=42,Margin=new Thickness(0,3,0,3)};
 bool updatingPickers,showFixedOverview;string fixedWatch="",fixedUiKey="",fixedActive="",fixedWatchKey="",fixedSuppressedDoorsKey="",lastProgressSummarySig="";long lastWatchRebuildMs,lastNavStatusCommitMs,lastMapRouteEvalMs,lastTodoPruneMs,lastProgressSummaryMs=-2000;int lastTodoPruneVersion=-1;string lastTodoPruneContext="",lastTodoPruneStepId="";
 internal static string ResolveProgressSummaryPath(string root){
  var envCfg=Environment.GetEnvironmentVariable("WITCHERGUIDE_CONFIG");
  if(!string.IsNullOrWhiteSpace(envCfg)){
   try{
    var dir=Path.GetDirectoryName(Path.GetFullPath(envCfg));
    if(!string.IsNullOrEmpty(dir))return Path.Combine(dir,"guide-progress-summary.json");
   }catch{}
  }
  return Path.GetFullPath(Path.Combine(root,"..","guide-progress-summary.json"));
 }
 void ExportProgressSummaryIfDue(bool forceCheck){
  var nowMs=Environment.TickCount64;
  if(!forceCheck&&nowMs-lastProgressSummaryMs<1000)return;
  var (done,tot)=fixedGuide.OverallCycleProgress();
  int ngCycle=fixedGuide.ClearCount??0;
  var sig=$"{fixedGuide.Profile.id}|{ngCycle}|{done}|{tot}";
  if(sig==lastProgressSummarySig&&nowMs-lastProgressSummaryMs<1000)return;
  lastProgressSummarySig=sig;
  lastProgressSummaryMs=nowMs;
  double pct=tot>0?Math.Round(Math.Clamp((double)done/tot,0.0,1.0),4):0.0;
  var payload=JsonSerializer.Serialize(new{
   schema="witcher-guide-progress/v1",
   guideId=fixedGuide.Profile.id,
   ngCycle,
   completed=done,
   total=tot,
   cyclePct=pct,
   updatedAt=DateTimeOffset.Now.ToString("yyyy-MM-ddTHH:mm:sszzz")
  },new JsonSerializerOptions{WriteIndented=true});
  HudUiPerf.WriteTextAtomicAsync(ResolveProgressSummaryPath(Root),payload);
 }
 IReadOnlyList<EnRouteItem> cachedEnRouteItems=Array.Empty<EnRouteItem>();string[] cachedMapRouteWatchIds=Array.Empty<string>();string lastMapRouteEvalKey="";
 readonly RoutePlaybackController routePlayback=new();
 HashSet<string> ngExtraStepIds=new(StringComparer.Ordinal);
 List<GuideMapPoint> ngExtraMapPoints=new();
 readonly Button playPrevButton=new(){Content="◀",Padding=new Thickness(6,2,6,2),FontSize=11,Margin=new Thickness(0,0,3,3),VerticalAlignment=VerticalAlignment.Center,ToolTip="播放上一段（前一个目标 → 当前目标）"};
 readonly Button playNextButton=new(){Content="▶ 播放",Padding=new Thickness(8,2,8,2),FontSize=11,Margin=new Thickness(0,0,3,3),VerticalAlignment=VerticalAlignment.Center,ToolTip="点击或按 Ctrl+X：画出当前目标到下一目标的一条路线，HUD 模拟推进到下一目标（不改真实进度），同时写 wg-playback-hide.json 通知 MapForGoblins 临时隐藏已播目标。"};
 readonly Button playStopButton=new(){Content="■",Padding=new Thickness(6,2,6,2),FontSize=11,Margin=new Thickness(0,0,6,3),VerticalAlignment=VerticalAlignment.Center,Visibility=Visibility.Collapsed,ToolTip="退出单段播放，恢复实时导航"};
 readonly CheckBox simNgToggle=new(){Content="模拟一周目",FontSize=11,Foreground=new SolidColorBrush(Color.FromRgb(255,148,238)),VerticalAlignment=VerticalAlignment.Center,VerticalContentAlignment=VerticalAlignment.Center,Margin=new Thickness(0,0,6,3),ToolTip="只读模拟一周目（不改存档/进度）：在地图上用紫红色★标出所有一周目独有物品（含提灯与 28 件商人限量装备/大蛇狩猎矛），并让“▶ 播放”按一周目路线逐段验收。"};
 readonly Button nextNgExtraButton=new(){Content="下一独有",Padding=new Thickness(6,2,6,2),FontSize=10.5,Margin=new Thickness(0,0,3,3),VerticalAlignment=VerticalAlignment.Center,Visibility=Visibility.Collapsed,ToolTip="跳到下一个一周目独有目标并画出它到下一目标（或前一目标到它）的路线"};
 readonly TextBlock playbackStatus=new(){FontSize=10.5,Foreground=new SolidColorBrush(Color.FromRgb(176,228,255)),TextWrapping=TextWrapping.NoWrap,TextTrimming=TextTrimming.CharacterEllipsis,Margin=new Thickness(0,0,0,3),Visibility=Visibility.Collapsed};
 readonly WrapPanel playbackBar=new(){Margin=new Thickness(0,0,0,2),VerticalAlignment=VerticalAlignment.Center};
 readonly Button ngpRandomizerToggleButton=new(){Content="随机化本周目物品",Padding=new Thickness(8,2,8,2),FontSize=11,Margin=new Thickness(0,0,0,3),HorizontalAlignment=HorizontalAlignment.Left,VerticalAlignment=VerticalAlignment.Center};
 string ngpRandomizerLastErr="";
 void AddNgpRandomizerUi(StackPanel grid){
  ngpRandomizerToggleButton.Click+=(_,_)=>{
   if(!NgpRandomizerBridge.ToggleRandomizerEnabled(Root,out var newState,out var err)){
    ngpRandomizerLastErr=err;
    Log("ngp_randomizer_toggle_failed",new{at=DateTimeOffset.UtcNow,error=err});
   }else{
    ngpRandomizerLastErr="";
    Log("ngp_randomizer_toggled",new{at=DateTimeOffset.UtcNow,randomizerEnabled=newState});
   }
   RefreshNgpRandomizerUi();
  };
  grid.Children.Add(ngpRandomizerToggleButton);
  RefreshNgpRandomizerUi();
 }
 void RefreshNgpRandomizerUi(){
  bool en=UiI18n.IsEnglish;
  var snap=NgpRandomizerBridge.ReadStatus(Root);
  if(!snap.rulesFound){
   HudUiPerf.SetContent(ngpRandomizerToggleButton,en?"Randomize Loot: Unavailable":"随机化本周目物品：暂不可用");
   HudUiPerf.SetEnabled(ngpRandomizerToggleButton,false);
   ngpRandomizerToggleButton.BorderBrush=new SolidColorBrush(Color.FromArgb(115,170,178,188));
   ngpRandomizerToggleButton.Background=new SolidColorBrush(Color.FromArgb(88,26,35,46));
   HudUiPerf.SetToolTip(ngpRandomizerToggleButton,en
    ?"Loot randomization is temporarily unavailable. Please restart the guide or check installation files."
    :"物品随机功能暂不可用，请重启向导或检查安装文件是否完整。");
   return;
  }
  bool on=snap.masterEnabled&&snap.randomizerEnabled;
  bool hasErr=!string.IsNullOrWhiteSpace(ngpRandomizerLastErr)||!string.IsNullOrWhiteSpace(snap.error)||!string.IsNullOrWhiteSpace(snap.nativeError);
  HudUiPerf.SetEnabled(ngpRandomizerToggleButton,true);
  HudUiPerf.SetContent(ngpRandomizerToggleButton,hasErr
   ?(en?"Randomize Loot: Unavailable":"随机化本周目物品：暂不可用")
   :(en?(on?"Randomize Loot: On":"Randomize Loot: Off"):(on?"随机化本周目物品：开":"随机化本周目物品：关")));
  ngpRandomizerToggleButton.BorderBrush=new SolidColorBrush(hasErr?Color.FromArgb(215,235,105,95):on?Color.FromArgb(200,98,218,150):Color.FromArgb(115,200,168,108));
  ngpRandomizerToggleButton.Background=new SolidColorBrush(hasErr?Color.FromArgb(115,64,24,24):on?Color.FromArgb(115,24,62,44):Color.FromArgb(88,26,35,46));

  var tip=hasErr
   ?(en?"Loot randomization encountered an issue. Try toggling again or restarting the game."
       :"物品随机功能暂时异常，请重试开关或重启游戏。")
   :(en?"Dynamically randomizes world pickups and upgrades smithing stones, gloveworts, runes, and enemy drops across playthroughs.\nKey items, quest progression, and guide tracking are never affected. Toggle anytime on any playthrough."
       :"开启后，地图拾取奖励会动态随机替换，并在多周目中自动升级锻造石、铃兰、卢恩及怪物掉落。\n不影响任务钥匙、剧情推进和向导完成判定，任何周目都可随时开关。");
  HudUiPerf.SetToolTip(ngpRandomizerToggleButton,tip);
 }
 System.Threading.CancellationTokenSource? playbackCts;
 bool updatingSimNg;
 readonly HoverProbeController hoverProbe=new();
 readonly Border hoverProbeBanner=new(){Background=new SolidColorBrush(Color.FromArgb(205,18,32,46)),BorderBrush=new SolidColorBrush(Color.FromArgb(200,96,196,245)),BorderThickness=new Thickness(1),CornerRadius=new CornerRadius(5),Padding=new Thickness(7,4,7,4),Margin=new Thickness(0,2,0,3),Visibility=Visibility.Collapsed};
 readonly TextBlock hoverProbeText=new(){FontSize=11,Foreground=new SolidColorBrush(Color.FromRgb(210,235,255)),TextWrapping=TextWrapping.Wrap,VerticalAlignment=VerticalAlignment.Center};
 readonly Button hoverUndoButton=new(){Content="撤销插队",Padding=new Thickness(6,1,6,1),FontSize=10.5,Margin=new Thickness(6,0,0,0),VerticalAlignment=VerticalAlignment.Center,Visibility=Visibility.Collapsed};
 System.Threading.CancellationTokenSource? hoverProbeCts;
 bool hoverProbeUserCancelled;
 [System.Runtime.InteropServices.DllImport("user32.dll")] static extern bool MessageBeep(uint uType);
 static void PlayHoverCue(bool ok){try{System.Threading.Tasks.Task.Run(()=>{try{MessageBeep(ok?0x40u:0x10u);}catch{}});}catch{}}
 void RefreshHoverProbeUi(string? transientMessage=null,bool transientError=false){
  if(!DebugToolsSettings.Load(Root).hoverReorderTools&&hoverProbe.ActiveOverrideStepId==null){
   HudUiPerf.SetVisibility(hoverProbeBanner,Visibility.Collapsed);
   HudUiPerf.SetVisibility(hoverUndoButton,Visibility.Collapsed);
   return;
  }
  var msg=transientMessage??hoverProbe.StatusText;
  var hasMsg=!string.IsNullOrWhiteSpace(msg);
  HudUiPerf.SetText(hoverProbeText,msg);
  HudUiPerf.SetVisibility(hoverProbeBanner,hasMsg||hoverProbe.ActiveOverrideStepId!=null?Visibility.Visible:Visibility.Collapsed);
  HudUiPerf.SetVisibility(hoverUndoButton,hoverProbe.ActiveOverrideStepId!=null?Visibility.Visible:Visibility.Collapsed);
  HudUiPerf.SetContent(hoverUndoButton,UiI18n.T("撤销插队","Undo"));
  bool isErr=transientMessage!=null?transientError:hoverProbe.IsErrorTone;
  bool isOk=!isErr&&transientMessage==null&&hoverProbe.IsSuccessTone;
  hoverProbeBanner.BorderBrush=new SolidColorBrush(isErr?Color.FromArgb(220,235,105,95):isOk?Color.FromArgb(220,88,224,148):Color.FromArgb(200,96,196,245));
  hoverProbeBanner.Background=new SolidColorBrush(isErr?Color.FromArgb(210,56,22,22):isOk?Color.FromArgb(205,16,44,30):Color.FromArgb(205,18,32,46));
  hoverProbeText.Foreground=new SolidColorBrush(isErr?Color.FromRgb(255,208,204):isOk?Color.FromRgb(198,255,220):Color.FromRgb(210,235,255));
 }
 void SyncHoverPreviewPins(){
  if(guideMap==null||routePlayback.Active)return;
  var last=hoverProbe.LastResult;
  if(!hoverProbe.HasPreview||last==null||!last.ok||last.matched==null){guideMap.SetPlaybackPoints(null,null);return;}
  GuideMapPoint? MakePin(string id,string mapId,float[] pos,string kind,string title){
   if(pos is not {Length:3}||!guideMap.TryProjectWorld(mapId,pos[0],pos[2],out var u,out var v,out var pg))return null;
   return new GuideMapPoint(id,"",title,u,v,pg,pos[1],mapId,kind,id,"hover_probe");
  }
  var fromPin=MakePin("hover_start",last.playerMap,last.playerPos,"pb_start",UiI18n.T("当前位置","Here"));
  var crossTag=last.matched.isCrossModule?UiI18n.T("[跨模块] ","[Cross] "):"";
  var toPin=MakePin(last.matched.stepId,last.matched.map,last.matched.position,"pb_end",UiI18n.T($"测试目标｜{crossTag}{last.matched.stepTitle}",$"Probe | {crossTag}{last.matched.stepTitle}"));
  guideMap.SetPlaybackPoints(fromPin,toPin);
 }
 void CancelHoverProbe(string reason){
  if(!hoverProbe.Probing&&!hoverProbe.HasPreview)return;
  hoverProbeUserCancelled=true;
  try{hoverProbeCts?.Cancel();}catch{}
  hoverProbe.SetCancelled(reason);
  if(!routePlayback.Active)guideMap?.SetPlaybackPoints(null,null);
  lastMapRouteEvalMs=0;
  RefreshHoverProbeUi();
 }
 void ClearHoverPreviewOnly(){
  hoverProbe.ClearPreview();
  if(!routePlayback.Active)guideMap?.SetPlaybackPoints(null,null);
  lastMapRouteEvalMs=0;
 }
 async void HandleHoverProbeHotkey(){
  if(!DebugToolsSettings.Load(Root).hoverReorderTools)return;
  if(hoverProbe.Probing){
   CancelHoverProbe(UiI18n.T("已取消连通测试（Ctrl+J）","Hover probe cancelled (Ctrl+J)"));
   Log("hover_probe_cancelled",new{at=DateTimeOffset.UtcNow,reason="user_toggle"});
   return;
  }
  if(routePlayback.Active){
   RefreshHoverProbeUi(UiI18n.T("单段播放验收中，请先停止播放再测悬停连通","Stop playback before hover probing"),transientError:true);
   PlayHoverCue(false);return;
  }
  if(worldMarkers==null){
   RefreshHoverProbeUi(UiI18n.T("导航组件尚未就绪","Navigation bridge not ready"),transientError:true);
   PlayHoverCue(false);return;
  }
  if(!MfgHoverReader.TryRead(Root,out var hover,out var readErr)||hover==null){
   hoverProbe.SetFailed(readErr);
   PlayHoverCue(false);
   RefreshHoverProbeUi();
   Log("hover_probe_rejected",new{at=DateTimeOffset.UtcNow,stage="read_hover",reason=readErr});
   return;
  }
  var sample=latestSample;
  if(sample.ValueKind!=JsonValueKind.Object||!sample.TryGetProperty("position",out var posEl)||!sample.TryGetProperty("map",out var mapEl)||mapEl.ValueKind!=JsonValueKind.String){
   hoverProbe.SetFailed(UiI18n.T("未读取到角色当前位置快照","No live player position snapshot"));
   PlayHoverCue(false);RefreshHoverProbeUi();return;
  }
  var pMap=mapEl.GetString()??"";
  var pPos=new[]{posEl.GetProperty("x").GetSingle(),posEl.GetProperty("y").GetSingle(),posEl.GetProperty("z").GetSingle()};
  var matched=HoverTargetMatcher.Match(
   hover,fixedGuide.Library,fixedGuide.Profile,fixedGuide.Module.id,worldMarkers.TargetsByStepId,
   s=>fixedGuide.LiveCompletionState(s,sample),
   s=>fixedGuide.IsUnavailable(s)||fixedGuide.IsManuallySkipped(s.id)||fixedGuide.IsNgPlusExcluded(s),
   out var matchErr);
  if(matched==null){
   hoverProbe.SetFailed(matchErr,null,hover,pMap,pPos);
   PlayHoverCue(false);RefreshHoverProbeUi();
   Log("hover_probe_rejected",new{at=DateTimeOffset.UtcNow,stage="match",reason=matchErr,hoverRow=hover.origRowId,hoverText=hover.text});
   return;
  }
  if(!RoutePlaybackController.SameFrame(pMap,matched.map)){
   var err=UiI18n.T($"跨图，不可直连 ({pMap} → {matched.map})｜{matched.stepTitle}",$"Cross-map ({pMap}->{matched.map}) | {matched.stepTitle}");
   hoverProbe.SetFailed(err,matched,hover,pMap,pPos);
   PlayHoverCue(false);RefreshHoverProbeUi();
   Log("hover_probe_done",new{at=DateTimeOffset.UtcNow,ok=false,reason="cross_map",fromMap=pMap,toMap=matched.map,stepId=matched.stepId,isCrossModule=matched.isCrossModule});
   return;
  }
  hoverProbeUserCancelled=false;
  try{hoverProbeCts?.Cancel();}catch{}
  var cts=new System.Threading.CancellationTokenSource(TimeSpan.FromSeconds(60));
  hoverProbeCts=cts;
  hoverProbe.BeginProbe(matched.stepTitle,matched.isCrossModule,guideMap?.IsMapOpen==true,pPos);
  RefreshHoverProbeUi();
  var fromStep=new PlaybackStep("player_now",UiI18n.T("当前位置","Here"),pMap,pPos,"player",false,fixedGuide.Module.id,fixedGuide.Module.title);
  var toStep=new PlaybackStep(matched.stepId,matched.stepTitle,matched.map,matched.position,matched.kind,false,matched.moduleId,matched.moduleTitle,matched.flag);
  var sw=System.Diagnostics.Stopwatch.StartNew();
  OfflineRoute? r=null;
  try{
   r=await worldMarkers.PlanPlaybackLegAsync(fromStep,toStep,cts.Token,timeoutSeconds:60);
  }catch(OperationCanceledException){}
  sw.Stop();
  if(!ReferenceEquals(hoverProbeCts,cts))return;
  if(cts.IsCancellationRequested){
   if(hoverProbeUserCancelled)return;
   hoverProbe.SetFailed(UiI18n.T($"60s 超时，未算出连通路线｜{matched.stepTitle}",$"60s timeout | {matched.stepTitle}"),matched,hover,pMap,pPos);
   PlayHoverCue(false);RefreshHoverProbeUi();
   Log("hover_probe_done",new{at=DateTimeOffset.UtcNow,ok=false,reason="timeout_60s",stepId=matched.stepId,isCrossModule=matched.isCrossModule,elapsedMs=sw.Elapsed.TotalMilliseconds});
   return;
  }
  if(r?.points is not {Length:>=2}){
   hoverProbe.SetFailed(UiI18n.T($"未连通 ({sw.Elapsed.TotalSeconds:F1}s)｜{matched.stepTitle}",$"Disconnected ({sw.Elapsed.TotalSeconds:F1}s) | {matched.stepTitle}"),matched,hover,pMap,pPos);
   PlayHoverCue(false);RefreshHoverProbeUi();
   Log("hover_probe_done",new{at=DateTimeOffset.UtcNow,ok=false,reason="disconnected",stepId=matched.stepId,isCrossModule=matched.isCrossModule,elapsedMs=sw.Elapsed.TotalMilliseconds});
   return;
  }
  hoverProbe.SetReady(hover,matched,r,pMap,pPos,sw.Elapsed.TotalMilliseconds);
  SyncHoverPreviewPins();
  if(guideMap!=null)guideMap.SetRouteOverlay(r,pMap,pPos,Array.Empty<EnRouteItem>(),mapRouteConfig,new[]{RouteChainBuilder.FromRoute(r,matched.stepTitle,0)});
  PlayHoverCue(true);RefreshHoverProbeUi();
  Log("hover_probe_done",new{at=DateTimeOffset.UtcNow,ok=true,stepId=matched.stepId,moduleId=matched.moduleId,isCrossModule=matched.isCrossModule,distM=Math.Round(hoverProbe.LastResult!.distanceM,2),elapsedMs=Math.Round(sw.Elapsed.TotalMilliseconds,1),hoverRow=hover.origRowId});
 }
 void HandleHoverAcceptHotkey(){
  if(!DebugToolsSettings.Load(Root).hoverReorderTools)return;
  MfgHoverSnapshot? liveHover=null;
  MfgHoverReader.TryRead(Root,out liveHover,out _);
  if(!hoverProbe.CanAcceptCurrentHover(liveHover,out var reason)){
   RefreshHoverProbeUi(reason,transientError:true);
   PlayHoverCue(false);return;
  }
  var last=hoverProbe.LastResult!;
  var m=last.matched!;
  if(!fixedGuide.SetSessionOverride(m.stepId)){
   RefreshHoverProbeUi(UiI18n.T("目标无法设为临时插队（未发布或不存在）","Target cannot be prepended (not ready)"),transientError:true);
   PlayHoverCue(false);return;
  }
  var curModSteps=fixedGuide.Module.steps;
  int curIdx=string.IsNullOrEmpty(fixedActive)?-1:curModSteps.FindIndex(s=>s.id==fixedActive);
  string? prevStepId=curIdx>0?curModSteps[curIdx-1].id:null;
  string? curStepTitle=curIdx>=0?curModSteps[curIdx].title:null;
  var trueFlags=new List<string>();
  if(latestSample.ValueKind==JsonValueKind.Object&&latestSample.TryGetProperty("flags",out var flEl)&&flEl.ValueKind==JsonValueKind.Object){
   foreach(var prop in flEl.EnumerateObject())if(prop.Value.ValueKind==JsonValueKind.True&&trueFlags.Count<512)trueFlags.Add(prop.Name);
  }
  var eid=hoverProbe.RecordReorderAndActivate(Root,fixedGuide.Profile.id,fixedGuide.CurrentSlot,fixedGuide.Module.id,fixedGuide.Module.title,string.IsNullOrEmpty(fixedActive)?null:fixedActive,curStepTitle,prevStepId,trueFlags.ToArray());
  if(!routePlayback.Active)guideMap?.SetPlaybackPoints(null,null);
  fixedUiKey="";lastMapRouteEvalMs=0;
  PlayHoverCue(true);RefreshHoverProbeUi();
  Log("hover_reorder_accepted",new{at=DateTimeOffset.UtcNow,entryId=eid,insertStepId=m.stepId,insertModuleId=m.moduleId,currentModuleId=fixedGuide.Module.id,currentStepId=fixedActive,isCrossModule=m.isCrossModule,distM=Math.Round(last.distanceM,2)});
 }
 void UndoSessionReorder(){
  fixedGuide.SetSessionOverride(null);
  hoverProbe.RecordUndo(Root);
  if(!routePlayback.Active)guideMap?.SetPlaybackPoints(null,null);
  fixedUiKey="";lastMapRouteEvalMs=0;
  RefreshHoverProbeUi();
  Log("hover_reorder_undone",new{at=DateTimeOffset.UtcNow});
 }
 void RebuildNgExtraCache(){
  ngExtraStepIds=NgSimulation.BuildExtraStepIds(fixedGuide.Library);
  ngExtraMapPoints=guideMap!=null?NgSimulation.BuildExtraMapPoints(fixedGuide.Library,guideMap.TargetsData,ngExtraStepIds):new List<GuideMapPoint>();
 }
 void RefreshPlaybackUi(){
  bool en=UiI18n.IsEnglish;
  bool pbOn=DebugToolsSettings.Load(Root).playbackTools;
  HudUiPerf.SetVisibility(playbackBar,pbOn?Visibility.Visible:Visibility.Collapsed);
  if(!pbOn){HudUiPerf.SetVisibility(playbackStatus,Visibility.Collapsed);return;}
  updatingSimNg=true;
  simNgToggle.IsChecked=routePlayback.SimulateNg;
  simNgToggle.Content=en?$"Sim NG ({ngExtraStepIds.Count})":$"模拟一周目({ngExtraStepIds.Count})";
  updatingSimNg=false;
  HudUiPerf.SetContent(playNextButton,routePlayback.Active?(en?"▶ Next (Ctrl+X)":"▶ 下一段(Ctrl+X)"):(en?"▶ Play (Ctrl+X)":"▶ 播放(Ctrl+X)"));
  HudUiPerf.SetToolTip(playPrevButton,en?"Previous leg (previous step → current step)":"播放上一段（前一个目标 → 当前目标）");
  HudUiPerf.SetToolTip(playNextButton,en?"Click or press Ctrl+X: preview the route from current step to the next without modifying real progress.":"点击或按 Ctrl+X：画出当前目标到下一目标的一条路线，HUD 模拟推进到下一目标（不改真实进度），同时写 wg-playback-hide.json 通知 MapForGoblins 临时隐藏已播目标。");
  HudUiPerf.SetToolTip(playStopButton,en?"Exit playback and resume live navigation":"退出单段播放，恢复实时导航");
  HudUiPerf.SetToolTip(simNgToggle,en?"Read-only NG simulation (never modifies save/progress): highlights NG-only pickups (magenta ★) and steps through the NG route.":"只读模拟一周目（不改存档/进度）：在地图上用紫红色★标出所有一周目独有物品（含提灯与 28 件商人限量装备/大蛇狩猎矛），并让“▶ 播放”按一周目路线逐段验收。");
  HudUiPerf.SetVisibility(playStopButton,routePlayback.Active?Visibility.Visible:Visibility.Collapsed);
  HudUiPerf.SetEnabled(playPrevButton,routePlayback.Active&&routePlayback.Index>0);
  HudUiPerf.SetVisibility(nextNgExtraButton,routePlayback.SimulateNg?Visibility.Visible:Visibility.Collapsed);
  HudUiPerf.SetContent(nextNgExtraButton,en?"Next NG★":"下一独有");
  HudUiPerf.SetToolTip(nextNgExtraButton,en?"Jump to the next NG-only target and preview its connecting route":"跳到下一个一周目独有目标并画出它到下一目标（或前一目标到它）的路线");
  var msg=routePlayback.StatusText;
  if(string.IsNullOrEmpty(msg)&&routePlayback.SimulateNg){
   var mfgHint=MapForGoblinsBridge.LoadedCount>0?UiI18n.T($"MFG坐标已接入({MapForGoblinsBridge.LoadedCount})",$"MFG linked ({MapForGoblinsBridge.LoadedCount})"):UiI18n.T("MFG导出未就绪(沿用向导坐标)","MFG export pending (guide coords)");
   msg=en?$"NG Sim: {ngExtraMapPoints.Count} NG-only (★) · {mfgHint}. Press Ctrl+X / ▶ Play.":$"模拟一周目：{ngExtraMapPoints.Count} 个紫红★独有 · {mfgHint}。按 Ctrl+X 或点播放。";
  }
  HudUiPerf.SetText(playbackStatus,msg);
  HudUiPerf.SetVisibility(playbackStatus,string.IsNullOrEmpty(msg)?Visibility.Collapsed:Visibility.Visible);
 }
 void SyncPlaybackMapPins(){
  if(guideMap==null)return;
  if(ngExtraMapPoints.Count==0&&ngExtraStepIds.Count>0)ngExtraMapPoints=NgSimulation.BuildExtraMapPoints(fixedGuide.Library,guideMap.TargetsData,ngExtraStepIds);
  guideMap.SetNgExtraPoints(routePlayback.SimulateNg?ngExtraMapPoints:Array.Empty<GuideMapPoint>());
  if(!routePlayback.Active){guideMap.SetPlaybackPoints(null,null);return;}
  GuideMapPoint? MakePin(PlaybackStep? st,string kind,string prefix){
   if(st==null)return null;
   if(!guideMap.TryProjectWorld(st.map,st.position[0],st.position[2],out var u,out var v,out var pg))return null;
   var tag=st.isNgExtra?UiI18n.T("★一周目 ","★NG "):"";
   return new GuideMapPoint(st.id,"",prefix+tag+st.title,u,v,pg,st.position[1],st.map,kind,st.id,"playback");
  }
  guideMap.SetPlaybackPoints(MakePin(routePlayback.FromStep,"pb_start",UiI18n.T("起点｜","Start | ")),MakePin(routePlayback.ToStep,"pb_end",UiI18n.T("终点｜","End | ")));
 }
 async void RequestPlaybackLegPlan(){
  playbackCts?.Cancel();
  var cts=new System.Threading.CancellationTokenSource();
  playbackCts=cts;
  int legIdx=routePlayback.Index;
  var from=routePlayback.FromStep;
  var to=routePlayback.ToStep;
  SyncPlaybackMapPins();
  RefreshPlaybackUi();
  if(from==null||to==null||worldMarkers==null){routePlayback.ApplyLegResult(legIdx,null,UiI18n.T("组件未就绪","Nav not ready"));RefreshPlaybackUi();return;}
  if(!RoutePlaybackController.SameFrame(from.map,to.map)){
   routePlayback.ApplyLegResult(legIdx,null,UiI18n.T($"跨图 {from.map}→{to.map}",$"Cross-map {from.map}->{to.map}"));
   RefreshPlaybackUi();return;
  }
  var r=await worldMarkers.PlanPlaybackLegAsync(from,to,cts.Token);
  if(cts.IsCancellationRequested)return;
  routePlayback.ApplyLegResult(legIdx,r,r==null?UiI18n.T("规划未连通","Disconnected"):"");
  SyncPlaybackMapPins();
  RefreshPlaybackUi();
  if(guideMap!=null)guideMap.SetRouteOverlay(r,from.map,from.position,Array.Empty<EnRouteItem>(),mapRouteConfig,r!=null?new[]{RouteChainBuilder.FromRoute(r,to.title,0)}:Array.Empty<RouteSegment>());
 }
 object[] cachedNgExtraCoords=Array.Empty<object>();
 void SyncMfgPlaybackBridge(){
  if(routePlayback.SimulateNg&&cachedNgExtraCoords.Length==0&&worldMarkers!=null){
   if(ngExtraStepIds.Count==0)RebuildNgExtraCache();
   var allExtras=NgSimulation.BuildAllNgExtraSteps(fixedGuide.Library,worldMarkers.TargetsByStepId,ngExtraStepIds);
   var pages=new Dictionary<string,int>(StringComparer.Ordinal);
   foreach(var p in ngExtraMapPoints)pages.TryAdd(p.stepId,p.page);
   cachedNgExtraCoords=MapForGoblinsBridge.BuildNgExtraCoords(allExtras,pages);
  }
  MapForGoblinsBridge.WritePlaybackHideList(Root,routePlayback.Active,routePlayback.HiddenSimulatedSteps,routePlayback.SimulateNg,cachedNgExtraCoords);
 }
 void StartOrAdvancePlayback(){
  if(!DebugToolsSettings.Load(Root).playbackTools)return;
  if(!routePlayback.Active){
   if(worldMarkers==null)return;
   if(ngExtraStepIds.Count==0)RebuildNgExtraCache();
   if(routePlayback.SimulateNg)MapForGoblinsBridge.TryLoadMarkers(Root);
   var sampleSnap=latestSample;
   Func<GuideStep,bool>? skipLive=routePlayback.SimulateNg?null:s=>fixedGuide.IsManuallySkipped(s.id)||fixedGuide.IsNgPlusExcluded(s)||fixedGuide.LiveCompletionState(s,sampleSnap)==true||fixedGuide.IsUnavailable(s);
   var queue=NgSimulation.BuildPlaybackQueue(fixedGuide.Library,fixedGuide.Profile,fixedGuide.Module.id,string.IsNullOrEmpty(fixedActive)?null:fixedActive,routePlayback.SimulateNg,worldMarkers.TargetsByStepId,ngExtraStepIds,shouldSkipLive:skipLive,preferMfgPositions:routePlayback.SimulateNg);
   RouteChainBuilder.PlaybackActive=queue.Count>=2;
   routePlayback.Start(queue,0);
   SyncMfgPlaybackBridge();
   fixedUiKey="";
   if(routePlayback.Active)RequestPlaybackLegPlan();
   else{RouteChainBuilder.PlaybackActive=false;RefreshPlaybackUi();}
   return;
  }
  if(routePlayback.Step(1)){
   SyncMfgPlaybackBridge();
   fixedUiKey="";
   RequestPlaybackLegPlan();
  }
 }
 void JumpNextNgExtraPlayback(){
  if(worldMarkers==null)return;
  if(ngExtraStepIds.Count==0)RebuildNgExtraCache();
  if(!routePlayback.SimulateNg){routePlayback.SetSimulateNg(true);SyncPlaybackMapPins();}
  var allExtras=NgSimulation.BuildAllNgExtraSteps(fixedGuide.Library,worldMarkers.TargetsByStepId,ngExtraStepIds);
  if(allExtras.Count==0)return;
  routePlayback.NgJumpCursor=(routePlayback.NgJumpCursor+1)%allExtras.Count;
  var target=allExtras[routePlayback.NgJumpCursor];
  var queue=NgSimulation.BuildPlaybackQueue(fixedGuide.Library,fixedGuide.Profile,target.moduleId,target.id,true,worldMarkers.TargetsByStepId,ngExtraStepIds);
  RouteChainBuilder.PlaybackActive=queue.Count>=2;
  routePlayback.Start(queue,0);
  SyncMfgPlaybackBridge();
  if(routePlayback.Active)RequestPlaybackLegPlan();
  else{RouteChainBuilder.PlaybackActive=false;RefreshPlaybackUi();}
 }
 void StopPlayback(){
  playbackCts?.Cancel();
  RouteChainBuilder.PlaybackActive=false;
  routePlayback.Stop();
  SyncMfgPlaybackBridge();
  SyncPlaybackMapPins();
  RefreshPlaybackUi();
  fixedUiKey="";
  lastMapRouteEvalMs=0;
 }
 void AddPlaybackUi(StackPanel grid){
  RebuildNgExtraCache();
  MapForGoblinsBridge.TryLoadMarkers(Root);
  playNextButton.Click+=(_,_)=>StartOrAdvancePlayback();
  playPrevButton.Click+=(_,_)=>{if(routePlayback.Step(-1)){SyncMfgPlaybackBridge();fixedUiKey="";RequestPlaybackLegPlan();}};
  playStopButton.Click+=(_,_)=>StopPlayback();
  nextNgExtraButton.Click+=(_,_)=>JumpNextNgExtraPlayback();
  simNgToggle.Checked+=(_,_)=>{if(updatingSimNg)return;MapForGoblinsBridge.TryLoadMarkers(Root);cachedNgExtraCoords=Array.Empty<object>();routePlayback.SetSimulateNg(true);if(routePlayback.Active)StopPlayback();else SyncMfgPlaybackBridge();SyncPlaybackMapPins();RefreshPlaybackUi();};
  simNgToggle.Unchecked+=(_,_)=>{if(updatingSimNg)return;routePlayback.SetSimulateNg(false);cachedNgExtraCoords=Array.Empty<object>();if(routePlayback.Active)StopPlayback();else SyncMfgPlaybackBridge();SyncPlaybackMapPins();RefreshPlaybackUi();};
  playbackBar.Children.Add(playPrevButton);
  playbackBar.Children.Add(playNextButton);
  playbackBar.Children.Add(playStopButton);
  playbackBar.Children.Add(simNgToggle);
  playbackBar.Children.Add(nextNgExtraButton);
  grid.Children.Add(playbackBar);
  grid.Children.Add(playbackStatus);
  RefreshPlaybackUi();
 }
 readonly HashSet<string> seenFixedCompleted=new();string historyContext="";bool historyPrimed;
 void AddGuidePickers(StackPanel grid){
  DetectorIntegrity.Validate(fixedGuide.Library,Root);
  nearbyCollectibles=new(fixedGuide.Library,Root);
  File.WriteAllText(Path.Combine(Root,"loaded-content-status.json"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,processId=Environment.ProcessId,ready=fixedGuide.Library.modules.Sum(m=>m.steps.Count(s=>s.status=="ready")),modules=fixedGuide.Library.modules.ToDictionary(m=>m.id,m=>m.steps.Count(s=>s.status=="ready")),librarySha256=Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(File.ReadAllBytes(Path.Combine(Root,"data/guides/library.json"))))}));
  var catalog=File.ReadAllText(Path.Combine(Root,"data/detection-catalog.json"));
  foreach(var s in fixedGuide.Library.modules.SelectMany(m=>m.steps).Where(s=>s.status=="ready"))Acceptance.Parse(JsonSerializer.Serialize(s.plan),catalog);
  guidePicker.ItemsSource=fixedGuide.Library.guides;grid.Children.Add(guidePicker);grid.Children.Add(chapterPicker);grid.Children.Add(visitSummary);grid.Children.Add(nearbyToggle);nearbyToggle.Click+=(_,_)=>{worldMarkers?.ToggleNearby();nearbyToggle.Content=worldMarkers?.Settings.nearbyItems==true?UiI18n.T("附近物品标记：开","Nearby Items: On"):UiI18n.T("附近物品标记：关","Nearby Items: Off");};AddManualSkipControl(grid);AddChoiceControl(grid);AddCollectionFilterControl(grid);AddStoryIndexBrowserControl(grid);
  var archives=new Button{Content=UiI18n.T("自动存档：选择与恢复…","Auto-Saves: Browse & Restore..."),Margin=new Thickness(0,3,0,2)};archivesButton=archives;
  archives.Click+=(_,_)=>{try{System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo(SaveHotkeysPath.Resolve(),"--browse-auto"){UseShellExecute=true,WindowStyle=System.Diagnostics.ProcessWindowStyle.Hidden});}catch(Exception ex){MessageBox.Show(ex.Message,UiI18n.T("自动存档管理","Auto-Save Manager"));}};grid.Children.Add(archives);
  var resetSlot=new Button{Content=UiI18n.T("重置本槽向导（重新核对进度）","Reset Slot Progress"),Margin=new Thickness(0,3,0,2),ToolTip=UiI18n.T("清除当前槽位的向导缓存并保留备份，随后按游戏中的真实完成记录重新接续。不会重置游戏进度，也不会影响其他角色槽位。","Clears guide cache for this save slot (backing it up) and re-syncs from live game flags.")};resetSlotButton=resetSlot;
  resetSlot.Click+=(_,_)=>{if(!fixedGuide.ResetCurrentSlot())return;todos.ResetCurrentSlot("manual-reset");fixedActive="";fixedUiKey="";fixedWatch="";historyPrimed=false;seenFixedCompleted.Clear();worldMarkers?.ClearTargets();guideMap?.ClearTargets();RefreshGuidePickers();Log("guide_slot_reset",new{slot=fixedGuide.CurrentSlot});};grid.Children.Add(resetSlot);AddRouteSafety(grid);RefreshGuidePickers();
  guidePicker.SelectionChanged+=(_,_)=>{if(updatingPickers||guidePicker.SelectedItem is not PickerItem p)return;fixedGuide.Select(p.id,map);fixedActive="";fixedUiKey="";fixedWatch="";RefreshGuidePickers();Log("fixed_guide_selected",new{p.id,p.title});};
  chapterPicker.SelectionChanged+=(_,_)=>{if(updatingPickers||chapterPicker.SelectedItem is not PickerItem m)return;fixedGuide.SelectModule(m.id);fixedActive="";fixedUiKey="";fixedWatch="";Log("fixed_chapter_selected",new{m.id});};
 }
 async System.Threading.Tasks.Task ApplyHotReloadedContent(GuideLibrary library,VisitPlans? newVisits,bool navChanged){
  var prevSlot=fixedGuide.CurrentSlot;
  fixedGuide=new FixedGuide(library,Path.Combine(Root,"fixed-guide-progress.json"),newVisits);
  if(prevSlot is int s)fixedGuide.Initialize(s,map,null);
  nearbyCollectibles=new(fixedGuide.Library,Root);
  ApplyReleaseVersionBadge(versionBadgeText,versionBadge,Root);
  try{File.WriteAllText(Path.Combine(Root,"loaded-content-status.json"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,processId=Environment.ProcessId,hotReloaded=true,ready=fixedGuide.Library.modules.Sum(m=>m.steps.Count(x=>x.status=="ready")),modules=fixedGuide.Library.modules.ToDictionary(m=>m.id,m=>m.steps.Count(x=>x.status=="ready")),librarySha256=Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(File.ReadAllBytes(Path.Combine(Root,"data/guides/library.json"))))}));}catch{}
  fixedActive="";fixedUiKey="";fixedWatch="";historyPrimed=false;seenFixedCompleted.Clear();cachedSafetyPolicies=null;lastRouteSafetyKey="";
  try{guideMap?.Close();guideMap=new GuideMapOverlay();}catch(Exception ex){Log("map_overlay_reload_failed",new{error=ex.Message});}
  RebuildNgExtraCache();SyncPlaybackMapPins();RefreshPlaybackUi();
  try{
   var oldMarkers=worldMarkers;
   var prevPid=oldMarkers?.AttemptedPid??0;
   OfflineNavigator? reused=(!navChanged&&oldMarkers!=null)?oldMarkers.DetachNavigator():null;
   if(oldMarkers!=null){await oldMarkers.StopAsync();oldMarkers.Dispose();}
   worldMarkers=new WorldMarkerBridge(reused,prevPid,library);
   UpdateWorldToggle();
  }catch(Exception ex){Log("world_markers_reload_failed",new{error=ex.Message});}
  RefreshGuidePickers();
 }
 void UpdateMapRouteOverlays(JsonElement sample,string? activeGoalId,bool hide){
  if(hide||!sample.TryGetProperty("position",out var posEl)){
   minimapRoute?.ClearState();
   return;
  }
  var pPos=new[]{posEl.GetProperty("x").GetSingle(),posEl.GetProperty("y").GetSingle(),posEl.GetProperty("z").GetSingle()};
  if(hoverProbe.Probing){
   if(hoverProbe.StartedWithOverlayMapOpen&&guideMap?.IsMapOpen==false){CancelHoverProbe(UiI18n.T("已关闭大地图，自动取消连通测试","Map closed; probe cancelled"));}
   else if(hoverProbe.ProbeStartPlayerPos is {Length:3} sp&&Math.Sqrt(Math.Pow(pPos[0]-sp[0],2)+Math.Pow(pPos[2]-sp[2],2))>3.0){CancelHoverProbe(UiI18n.T("角色已移动，自动取消连通测试","Player moved; probe cancelled"));}
  }
  var liveCfg=minimapRoute?.CurrentConfig??mapRouteConfig;
  if(liveCfg!=mapRouteConfig)mapRouteConfig=liveCfg;
  RouteChainBuilder.OrderDebugMode=liveCfg.orderDebugMode;
  if(hoverProbe.HasPreview){
   if(guideMap?.IsMapOpen==true){
    SyncHoverPreviewPins();
    var hpRoute=hoverProbe.LastResult?.route;
    var hpSegs=hpRoute!=null?new[]{RouteChainBuilder.FromRoute(hpRoute,hoverProbe.LastResult?.matched?.stepTitle??"",0)}:Array.Empty<RouteSegment>();
    guideMap.SetRouteOverlay(hpRoute,hoverProbe.LastResult?.playerMap??map,hoverProbe.LastResult?.playerPos??pPos,Array.Empty<EnRouteItem>(),liveCfg,hpSegs);
    minimapRoute?.UpdateState(hpRoute,map,pPos,Array.Empty<EnRouteItem>(),0,hpSegs);
    return;
   }
   ClearHoverPreviewOnly();
  }
  if(routePlayback.Active){
   SyncPlaybackMapPins();
   var pbRoute=routePlayback.CurrentRoute;
   var pbSegs=pbRoute!=null?new[]{RouteChainBuilder.FromRoute(pbRoute,routePlayback.ToStep?.title??"",0)}:Array.Empty<RouteSegment>();
   guideMap?.SetRouteOverlay(pbRoute,routePlayback.FromStep?.map??map,routePlayback.FromStep?.position??pPos,Array.Empty<EnRouteItem>(),liveCfg,pbSegs);
   minimapRoute?.UpdateState(pbRoute,map,pPos,Array.Empty<EnRouteItem>(),0,pbSegs);
   return;
  }
  if(routePlayback.SimulateNg)SyncPlaybackMapPins();
  var route=WorldMarkerBridge.LastRoute;
  var segments=WorldMarkerBridge.LastRouteSegments;
  var nowMs=Environment.TickCount64;
  int qx=(int)MathF.Round(pPos[0]/2f),qy=(int)MathF.Round(pPos[1]/2f),qz=(int)MathF.Round(pPos[2]/2f);
  var evalKey=$"{map}|{qx},{qy},{qz}|{route?.goalId}:{route?.points?.Length??0}|{segments.Count}|{activeGoalId}|{liveCfg.preset}|{liveCfg.enRouteItems}|{liveCfg.enRouteMaxHorizM:F1}|{liveCfg.enRouteMaxVertM:F1}|{liveCfg.orderDebugMode}";
  if(liveCfg.preset!="off"&&liveCfg.enRouteItems&&nearbyCollectibles!=null&&(evalKey!=lastMapRouteEvalKey||nowMs-lastMapRouteEvalMs>=400)){
   lastMapRouteEvalKey=evalKey;
   lastMapRouteEvalMs=nowMs;
   double radarR=Math.Max(140.0,(minimapRoute?.CurrentJourneySettings.range??100.0)+30.0);
   var (snaps,watchIds)=nearbyCollectibles.ObserveForMapOverlay(fixedGuide,sample,route,radarR,45.0,activeGoalId);
   cachedMapRouteWatchIds=watchIds;
   cachedEnRouteItems=EnRouteEvaluator.Evaluate(snaps,route,map,pPos,liveCfg);
  }else if(liveCfg.preset=="off"||!liveCfg.enRouteItems){
   cachedEnRouteItems=Array.Empty<EnRouteItem>();
   cachedMapRouteWatchIds=Array.Empty<string>();
  }
  guideMap?.SetRouteOverlay(route,map,pPos,cachedEnRouteItems,liveCfg,segments);
  minimapRoute?.UpdateState(route,map,pPos,cachedEnRouteItems,0,segments);
 }
 void RefreshGuidePickers(){updatingPickers=true;var gItems=fixedGuide.Library.guides.Select(g=>new PickerItem(g.id,UiI18n.GuideTitle(g))).ToArray();guidePicker.ItemsSource=gItems;guidePicker.SelectedItem=gItems.FirstOrDefault(x=>x.id==fixedGuide.Profile.id);var mItems=fixedGuide.Profile.modules.Select(id=>fixedGuide.Library.modules.Single(m=>m.id==id)).Select(m=>new PickerItem(m.id,UiI18n.ModuleTitle(m))).ToArray();chapterPicker.ItemsSource=mItems;chapterPicker.SelectedItem=mItems.FirstOrDefault(x=>x.id==fixedGuide.Module.id);updatingPickers=false;}
 void TickFixedGuide(JsonElement sample){
  using var _flagScope=SampleFlags.BeginScope(sample);
  UpdateRouteSafety(map);
  if(!sample.TryGetProperty("saveSlot",out var slot)||slot.ValueKind!=JsonValueKind.Number){natural.Reset();HudUiPerf.SetText(state,UiI18n.T("等待有效角色槽","Waiting for character slot"));displayedGoalSlot=null;HudUiPerf.SetHitTestAndFocus(currentCheck,false);return;}
  todos.UseSlot(slot.GetInt32());   // ✓ history follows the character in the save slot
  var prior=fixedGuide.Module.id;var priorSlot=fixedGuide.CurrentSlot;fixedGuide.Initialize(slot.GetInt32(),map,acceptance.Plan?.target);
  int? observedClearCount=sample.TryGetProperty("clearCount",out var ccEl)&&ccEl.ValueKind==JsonValueKind.Number&&ccEl.TryGetInt32(out var ccv)?ccv:null;
  var ngAutoReset=fixedGuide.SyncPlaythrough(observedClearCount,out var prevClearCount,out var guideAutoSwitched);
  var freshSlotReset=!ngAutoReset&&fixedGuide.SyncFreshNewGameSlot(sample);
  if(ngAutoReset||freshSlotReset){todos.ResetCurrentSlot(freshSlotReset?"fresh-new-character":"ng-reset");Log("guide_auto_reset_new_journey",new{slot=fixedGuide.CurrentSlot,previousClearCount=prevClearCount,newClearCount=observedClearCount,playthrough=(observedClearCount??0)+1,guide=fixedGuide.Profile.id,reason=freshSlotReset?"fresh_chapel_character":"clear_count_incremented"});}
  else if(guideAutoSwitched){Log("guide_auto_selected_by_playthrough",new{slot=fixedGuide.CurrentSlot,clearCount=observedClearCount,playthrough=observedClearCount+1,guide=fixedGuide.Profile.id,module=fixedGuide.Module.id});}
  if(priorSlot!=fixedGuide.CurrentSlot||ngAutoReset||freshSlotReset||guideAutoSwitched){fixedActive="";fixedUiKey="";fixedWatch="";fixedWatchKey="";fixedSuppressedDoorsKey="";historyPrimed=false;seenFixedCompleted.Clear();worldMarkers?.ClearTargets();guideMap?.ClearTargets();}if(prior!=fixedGuide.Module.id||priorSlot!=fixedGuide.CurrentSlot||ngAutoReset||freshSlotReset||guideAutoSwitched)RefreshGuidePickers();
  var inRemoteWorld=FixedGuide.IsRemoteWorld(sample);
  if(sample.TryGetProperty("hp",out var liveHpEl)&&liveHpEl.ValueKind==JsonValueKind.Number&&liveHpEl.TryGetInt32(out var liveHpVal)&&liveHpVal<=0)worldMarkers?.NotifyPlayerDeath();
  worldMarkers?.SetRemoteWorld(inRemoteWorld);
  var decision=doorDispatch.Resolve(fixedGuide,fixedGuide.Evaluate(sample,DateTimeOffset.UtcNow),sample);
  if(hoverProbe.ActiveOverrideStepId!=null&&fixedGuide.SessionOverrideStepId==null){hoverProbe.ClearOverrideCompleted();RefreshHoverProbeUi();}
  ObserveNatural(sample,decision);
  var nearby=!inRemoteWorld&&worldMarkers?.Settings.nearbyItems==true?nearbyCollectibles!.Observe(fixedGuide,sample,decision.kind=="active"?decision.step?.id:null):new NearbyResult(Array.Empty<WorldAnnotation>(),Array.Empty<string>(),0,inRemoteWorld?"remote_world":"disabled");
  var nearestGraces=worldMarkers?.NearestGraces(decision.step)??Array.Empty<RecoveryGrace>();
  var activeTravelGrace=worldMarkers?.ActiveTravelGrace(decision.step);
  var watchNowMs=Environment.TickCount64;
  unchecked{
   int watchHash=17;
   foreach(var ng in nearestGraces)watchHash=watchHash*31+StringComparer.Ordinal.GetHashCode(ng.flag??"");
   foreach(var nw in nearby.watchIds)watchHash=watchHash*31+StringComparer.Ordinal.GetHashCode(nw??"");
   foreach(var mw in cachedMapRouteWatchIds)watchHash=watchHash*31+StringComparer.Ordinal.GetHashCode(mw??"");
   var watchInputKey=fixedGuide.Module.id+"|"+decision.step?.id+"|"+map+"|"+(activeTravelGrace?.flag??"")+"|"+nearestGraces.Length+"|"+nearby.watchIds.Length+"|"+cachedMapRouteWatchIds.Length+"|"+watchHash+"|tv:"+todos.Version;
   if(fixedWatch.Length==0||watchInputKey!=fixedWatchKey||watchNowMs-lastWatchRebuildMs>=5000){
    fixedWatchKey=watchInputKey;lastWatchRebuildMs=watchNowMs;
    var nearestGraceFlags=nearestGraces.Select(g=>g.flag).Concat(activeTravelGrace!=null?new[]{activeTravelGrace.flag}:Array.Empty<string>());
    var recentTodoFlags=RecentCompletedTodoWatchIds(fixedGuide.Library,todos.Items);
    var ids=fixedGuide.WatchIds().Concat(recentTodoFlags).Concat(NpcSummonSigns.WatchIds(hudSummonSigns)).Concat(RyaManorApproach.Watch(decision.step?.id)).Concat(RoderikaRoundtableApproach.Watch(decision.step?.id)).Concat(JarburgDiallosApproach.Watch(decision.step?.id)).Concat(FiaThroneReloadApproach.Watch(decision.step?.id)).Concat(NpcGraceReloadApproach.Watch(decision.step?.id)).Concat(GreatJarTrialApproach.Watch(decision.step?.id)).Concat(AcademyGateApproach.Watch(decision.step?.id)).Concat(NavigationCombatGate.WatchIds(map)).Concat(worldMarkers?.TraversalWatchIds()??Array.Empty<string>()).Concat(nearestGraceFlags).Concat(nearby.watchIds).Concat(cachedMapRouteWatchIds).Distinct().ToArray();var watch=string.Join(',',ids);if(watch!=fixedWatch){DetectorResearch.Watch(ids);fixedWatch=watch;}
   }
  }
  var suppressedIds=fixedGuide.ManualSkipped.Select(s=>s.id).ToArray();
  var suppressedKey=string.Join(',',suppressedIds);
  if(suppressedKey!=fixedSuppressedDoorsKey){fixedSuppressedDoorsKey=suppressedKey;worldMarkers?.SetSuppressedDoorOperations(suppressedIds);}
  HudUiPerf.SetText(visitSummary,fixedGuide.VisitSummary);HudUiPerf.SetToolTip(visitSummary,fixedGuide.VisitDescription);
  guideMap?.SetTraversalEnabled(worldMarkers?.Settings.pathDots==true);
  var rodPhase=decision.kind=="active"?RoderikaRoundtableApproach.Resolve(decision.step?.id,sample):null;
  var jarburgPhase=decision.kind=="active"?JarburgDiallosApproach.Resolve(decision.step?.id,sample):null;
  var fiaReloadPhase=decision.kind=="active"?FiaThroneReloadApproach.Resolve(decision.step?.id,sample):null;
  var npcReloadPhase=decision.kind=="active"?NpcGraceReloadApproach.Resolve(decision.step?.id,sample):null;
  var jarPhase=decision.kind=="active"?GreatJarTrialApproach.Resolve(decision.step?.id,sample):null;
  var markerSteps=decision.kind=="active"&&decision.step!=null?(decision.step.collectionVisit!=null?fixedGuide.CollectionVisitSteps(decision.step):new[]{decision.step}.Concat(decision.next.Take(2)).ToArray()):Array.Empty<GuideStep>();
  markerSteps=rodPhase!=null||jarburgPhase!=null||fiaReloadPhase!=null||npcReloadPhase!=null?new[]{decision.step!}:decision.step?.instructionOnly==true?Array.Empty<GuideStep>():markerSteps.Where(s=>!s.instructionOnly&&fixedGuide.PrerequisitesMet(s)&&!fixedGuide.IsUnavailable(s)).ToArray();
  if(CalibrationTick(sample)){}   // manual calibration mode owns the world-marker target
  else if(inRemoteWorld||decision.kind=="remote_world"){guideMap?.ClearTargets();minimapRoute?.ClearState();worldMarkers?.ClearTargets();}
  else if(decision.kind=="visit_return"&&fixedGuide.ReturnAnchor is VisitAnchor returnAnchor){guideMap?.ClearTargets();minimapRoute?.ClearState();worldMarkers?.SetReturnTarget(returnAnchor,sample);}
  else if(markerSteps.Length>0){guideMap?.SetTargets(markerSteps,sample,nearestGraces,activeTravelGrace);var prefetchSteps=fixedGuide.UpcomingPrefetchSteps(decision.step,mapRouteConfig.orderDebugMode?24:16);worldMarkers?.SetTargets(prefetchSteps.Length>0?prefetchSteps:new[]{decision.step!},sample);}else{guideMap?.ClearTargets();minimapRoute?.ClearState();worldMarkers?.ClearTargets();}
  UpdateMapRouteOverlays(sample,decision.kind=="active"?decision.step?.id:null,inRemoteWorld||decision.kind=="remote_world");
  worldMarkers?.SetAnnotations(nearby,sample);
  var nearbyOn=worldMarkers?.Settings.nearbyItems==true;
  var nearbyLegendText=UiI18n.T("附近80米：◆固定物品　▲怪物掉落　○其他掉落\n红＝当前目标　蓝＝本段　橙＝后续／回访　白＝未收录　灰＝状态未读","Within 80m: ◆Fixed  ▲Enemy Drop  ○Other\nRed=Active  Blue=Chapter  Orange=Later  White=Unlisted  Gray=Unknown")+(nearby.candidates>NearbyCollectibles.Limit?UiI18n.T($"\n仅显示最近{NearbyCollectibles.Limit}处，共{nearby.candidates}处",$"\nShowing nearest {NearbyCollectibles.Limit} of {nearby.candidates}"):"")+(nearby.groundState is "ready" or "nearest_64"?"":UiI18n.T("\n掉落来源暂未读到，收录标记仍可显示","\nDrop source unread; catalog markers active"));
  HudUiPerf.SetText(nearbyLegend,nearbyLegendText);
  HudUiPerf.SetContent(nearbyToggle,nearbyOn?UiI18n.T("附近物品标记：开","Nearby Items: On"):UiI18n.T("附近物品标记：关","Nearby Items: Off"));
  HudUiPerf.SetVisibility(nearbyLegend,nearbyOn?Visibility.Visible:Visibility.Collapsed);
  HudUiPerf.SetToolTip(nearbyLegend,UiI18n.T("标记随实际拾取状态消失；墙后或80米外不显示。橙色包含正常后续顺路收集和明确回访，不代表该物品现在一定无法取得。","Markers clear automatically when looted; hidden behind walls or beyond 80m."));
  if(chapterPicker.SelectedItem is not PickerItem selected||selected.id!=fixedGuide.Module.id||guidePicker.SelectedItem is not PickerItem selectedGuide||selectedGuide.id!=fixedGuide.Profile.id)RefreshGuidePickers();
  var context=fixedGuide.Profile.id+":"+slot.GetInt32();
  if(context!=historyContext){historyContext=context;historyPrimed=false;seenFixedCompleted.Clear();}
  if(!historyPrimed&&decision.kind!="waiting"){
   foreach(var s in fixedGuide.Completed){seenFixedCompleted.Add(s.id);if(s.plan!=null&&acceptance.Plan?.target==s.plan.target)todos.RecordDetectedCompletion(s.plan.instruction,true,s.id);}
   historyPrimed=true;
  }else if(historyPrimed){
   var liveDone=fixedGuide.NewlyCompleted.Where(d=>d.plan!=null).ToArray();
   foreach(var done in liveDone){todos.RecordDetectedCompletion(done.plan!.instruction,false,done.id);Log("fixed_guide_completed",new{guide=fixedGuide.Profile.id,step=done.id,outOfOrder=done.id!=fixedActive});TrajectoryBuffer.FlushAsync(Hud.Root,"pickup:"+done.id);}
   if(liveDone.Length>0&&!routePlayback.Active&&!routePlayback.SimulateNg)StepSaveNotifier.Enqueue(slot.GetInt32(),liveDone);
  }
  var ptPrefix=fixedGuide.Playthrough is int livePt?UiI18n.T($"第 {livePt} 周目 · ",livePt==1?"NG · ":$"NG+{livePt-1} · "):"";
  var nextStateText=ptPrefix+(decision.kind switch{"active"=>UiI18n.T("攻略进行中 · 完成后自动补位","Active · Auto-Advancing"),"remote_world"=>UiI18n.T("入侵/协助世界中 · 已暂停指引","Invasion / Summon World · Nav Paused"),"waiting"=>UiI18n.T("等待角色状态","Waiting for character"),"content_pending"=>UiI18n.T("后续路线待补齐","Route pending review"),"prerequisites_pending"=>UiI18n.T("等待前置进度","Waiting for prerequisites"),"story_unavailable"=>UiI18n.T("当前剧情阶段受限","Gated by story state"),"irreversible_pending"=>UiI18n.T("不可逆操作前检查未通过","Irreversible check pending"),"choice_pending"=>UiI18n.T("等你选择剧情分支","Choose story branch"),"visit_return"=>UiI18n.T("本次访问完成 · 回返接续","Visit complete · Return"),"visit_review_required"=>UiI18n.T("后续访问流程待复核","Visit review pending"),"guide_complete"=>UiI18n.T("本周目已全部收集完毕 · 可以开启新周目","Playthrough 100% Complete"),_=>UiI18n.T("已编排的目标已完成","Planned goals complete")});
  HudUiPerf.SetText(state,nextStateText);
  var nextBufferText=decision.kind=="guide_complete"?UiI18n.T("全部章节已收齐 · 可以开启新周目","All chapters complete"):decision.kind=="remote_world"?UiI18n.T("入侵/协助世界中 · 地面箭头已暂停，返回本世界自动恢复","Paused in invasion/summon world · Auto-resumes on return"):decision.kind=="visit_return"?UiI18n.T("返回入口后接续 · 按当前回程指引操作","Return to entrance to resume"):decision.step!=null?UiI18n.T($"显示 {1+Math.Min(2,decision.next.Count)} 条待办 · 按访问顺序接续",$"Showing {1+Math.Min(2,decision.next.Count)} tasks in visit order"):UiI18n.T("当前没有可下发的待办","No pending tasks");
  HudUiPerf.SetText(bufferInfo,nextBufferText);
  HudUiPerf.SetToolTip(bufferInfo,UiI18n.GuideDescription(fixedGuide.Profile)+"\n"+UiI18n.ModuleCoverageNote(fixedGuide.Module));
  if(fixedActive.Length>0&&fixedGuide.Completed.Any(s=>s.id==fixedActive)){
   acceptance.Consume();fixedActive="";
  }
  if(decision.kind=="active"&&decision.step is GuideStep current&&current.id!=fixedActive){
   fixedActive=current.id;chatGoal.SetLocal(current.plan!.instruction);acceptance.Install(current.plan,sample);todos.SetCurrent(current.plan.instruction,false,current.id);Log("fixed_guide_step",new{guide=fixedGuide.Profile.id,module=fixedGuide.Module.id,step=current.id,plan=current.plan});
  }
  if(!inRemoteWorld&&decision.kind!="waiting"&&sample.TryGetProperty("hp",out var doneHpEl)&&doneHpEl.ValueKind==JsonValueKind.Number&&doneHpEl.TryGetInt32(out var doneHpVal)&&doneHpVal>0){
   var pruneStepId=decision.step?.id??"";
   if(context!=lastTodoPruneContext||todos.Version!=lastTodoPruneVersion||pruneStepId!=lastTodoPruneStepId||watchNowMs-lastTodoPruneMs>=1500){
    lastTodoPruneContext=context;lastTodoPruneVersion=todos.Version;lastTodoPruneStepId=pruneStepId;lastTodoPruneMs=watchNowMs;
    todos.PruneStaleDone(entry=>{var st=ResolveCompletedStep(fixedGuide.Library,entry);return st!=null&&fixedGuide.LiveCompletionState(st,sample)==false;});
   }
  }
  TodoEntry? lastValidDone=null;
  var todoItems=todos.Items;
  for(int ti=todoItems.Count-1;ti>=0;ti--){var cand=todoItems[ti];if(cand.Done&&IsDisplayableCompletedTodo(fixedGuide,cand,sample)){lastValidDone=cand;break;}}
  var trackedCompletions=fixedGuide.Completed.Where(s=>s.trackAcrossChapters).Select(s=>new{s.id,s.title}).ToArray();
  var key=UiI18n.Language+":"+fixedGuide.BloodstainViewed+":"+fixedGuide.RogierMargitSummonStuck+":"+decision.kind+":"+decision.step?.id+":"+rodPhase?.Id+":"+jarburgPhase?.Id+":"+fiaReloadPhase?.Id+":"+jarPhase?.Id+":"+decision.completed+":"+showFixedOverview+":"+todos.Version+":"+(lastValidDone?.Id??"")+":"+string.Join(',',decision.next.Take(2).Select(s=>s.id))+":"+string.Join(',',trackedCompletions.Select(s=>s.id))+":"+string.Join("|",fixedGuide.VisitBacklog);
  var changed=key!=fixedUiKey;
  if(changed){fixedUiKey=key;completedRows.Children.Clear();if(lastValidDone is {} done){
   var matchedStep=ResolveCompletedStep(fixedGuide.Library,done);
   var title=matchedStep!=null?UiI18n.StepTitle(matchedStep):done.Text;
   completedRows.Children.Add(new TextBlock{Text="✓ "+title,TextWrapping=TextWrapping.NoWrap,TextTrimming=TextTrimming.CharacterEllipsis,MaxWidth=350,TextDecorations=TextDecorations.Strikethrough,Foreground=new SolidColorBrush(Color.FromRgb(145,160,175)),FontSize=11.5,Margin=new Thickness(0,0,0,4),ToolTip=matchedStep!=null?UiI18n.StepFullInstruction(matchedStep):done.Text});
  }var statusPayload=JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,playthrough=fixedGuide.Playthrough,clearCount=fixedGuide.ClearCount,guide=fixedGuide.Profile.title,module=fixedGuide.Module.title,kind=decision.kind,current=decision.step?.id,decision.completed,decision.total,decision.unresolved,pendingChoice=fixedGuide.PendingChoice?.id,manualSkipped=fixedGuide.ManualSkipped.Select(s=>new{s.id,s.title}),detectedCompleted=fixedGuide.Completed.Select(s=>s.id),bloodstainViewed=fixedGuide.BloodstainViewed,next=decision.next.Select(s=>s.id),trackedCompletions,visitSummary=fixedGuide.VisitSummary,visitBacklog=fixedGuide.VisitBacklog,modelRequests=0});HudUiPerf.WriteTextAtomicAsync(Path.Combine(Root,"fixed-guide-status.json"),statusPayload);if(decision.kind!="waiting"&&fixedGuide.CurrentSlot!=null)ExportProgressSummaryIfDue(forceCheck:true);}
  else if(decision.kind!="waiting"&&fixedGuide.CurrentSlot!=null)ExportProgressSummaryIfDue(forceCheck:false);
  HudUiPerf.SetChecked(currentCheck,false);displayedGoalSlot=fixedGuide.CurrentSlot;var canSkip=!showFixedOverview&&decision.kind=="active"&&decision.step?.id==fixedActive;HudUiPerf.SetHitTestAndFocus(currentCheck,canSkip);HudUiPerf.SetToolTip(currentCheck,UiI18n.T("仅点击左侧勾选框可手动跳过当前目标（点击文字不会跳过）；可在“手动跳过记录”撤销。","Click the checkbox only to skip this goal (clicking text will not skip); undo in Skipped Steps."));HudUiPerf.SetContent(manualSkipHistory,UiI18n.T($"手动跳过记录（{fixedGuide.ManualSkipped.Length}）",$"Skipped Steps ({fixedGuide.ManualSkipped.Length})"));UpdateChoicePanel(decision.step);UpdateBossDetailsButton(decision.step,showFixedOverview);
  if(changed){bossOverviewRows.Children.Clear();if(showFixedOverview)foreach(var encounter in fixedGuide.Module.steps.Where(HasBossDetails)){bossOverviewRows.Children.Add(new TextBlock{Text=UiI18n.StepTitle(encounter),Foreground=Brushes.LightGray});bossOverviewRows.Children.Add(BossButton(encounter));}}
  var rowsVis=showFixedOverview?Visibility.Collapsed:Visibility.Visible;
  HudUiPerf.SetVisibility(completedRows,rowsVis);
  HudUiPerf.SetVisibility(upcomingRows,rowsVis);
  if(changed){upcomingRows.Children.Clear();
  if(!showFixedOverview&&decision.step!=null){foreach(var queued in decision.next.Take(2)){
   var locked=!fixedGuide.PrerequisitesMet(queued);
   var text=new TextBlock{Text=UiI18n.StepTitle(queued)+(locked?"\n"+UiI18n.T(queued.storyRequires is {Length:>0}?"为保留剧情，先完成：":"需先完成：",queued.storyRequires is {Length:>0}?"Story req: ":"Requires: ")+fixedGuide.PrerequisiteNames(queued):""),TextWrapping=TextWrapping.Wrap,TextTrimming=TextTrimming.CharacterEllipsis,MaxWidth=350,MaxHeight=52,LineHeight=18,FontSize=12.5,Foreground=new SolidColorBrush(Color.FromRgb(185,196,208)),Opacity=locked?0.62:0.88};
   upcomingRows.Children.Add(new CheckBox{Content=text,IsChecked=false,IsHitTestVisible=false,Focusable=false,Foreground=Brushes.LightGray,Margin=new Thickness(2,7,0,0),ToolTip=UiI18n.StepFullInstruction(queued)});if(HasBossDetails(queued))upcomingRows.Children.Add(BossButton(queued));
  }}}
  var nextHintText=showFixedOverview?string.Join("\n",fixedGuide.Module.steps.Select(s=>(fixedGuide.Completed.Any(d=>d.id==s.id)?"✓ ":fixedGuide.IsUnavailable(s)?UiI18n.T("当前剧情不可执行 · ","Unavailable · "):s.status=="ready"?"□ ":UiI18n.T("待核对 · ","Pending · "))+UiI18n.StepTitle(s)))+(fixedGuide.PendingReviewTitles.Length>0?UiI18n.T("\n\n前段仍有未核对收集点：\n","\n\nPrior pending items:\n")+string.Join("\n",fixedGuide.PendingReviewTitles):""):rodPhase!=null?rodPhase.Title+"\n"+rodPhase.Instruction:jarburgPhase!=null?jarburgPhase.Title+"\n"+jarburgPhase.Instruction:fiaReloadPhase!=null?fiaReloadPhase.Title+"\n"+fiaReloadPhase.Instruction:jarPhase!=null?jarPhase.Title+"\n"+jarPhase.Instruction:decision.step!=null?UiI18n.StepTitle(decision.step)+"\n"+UiI18n.StepInstruction(decision.step):UiI18n.TranslateDecisionMessage(decision.message,decision.kind);
  if(!showFixedOverview&&decision.step?.plan?.mode=="all_geometry_true"&&sample.TryGetProperty("geometry",out var geometry)){var points=decision.step.plan.target.Split(',');var acquired=points.Count(id=>geometry.TryGetProperty(id,out var value)&&value.ValueKind==JsonValueKind.True);nextHintText=UiI18n.StepTitle(decision.step)+UiI18n.T($" · 已确认 {acquired}/{points.Length} 处\n",$" · Confirmed {acquired}/{points.Length}\n")+UiI18n.StepFullInstruction(decision.step);}
  if(!showFixedOverview&&decision.step?.plan?.mode==BellBearingsHeld.Mode){nextHintText=UiI18n.StepTitle(decision.step)+"\n"+BellBearingsHeld.FormatDynamicInstruction(sample,UiI18n.IsEnglish);}
  UpdatePreparation(sample);
  var nextNavText=worldMarkers?.NavigationStatus??UiI18n.T("导航：尚未初始化","Nav: Initializing");
  var nextNavTip=worldMarkers?.RouteHint;
  UpdateDamageExpectedBanner();
  UpdateSummonBanner(showFixedOverview?null:decision.step,sample);
  var agOut=decision.kind=="active"?AcademyGateApproach.ResolveOutside(decision.step?.id,sample):null;
  var nextGraceText=showFixedOverview||inRemoteWorld?"":rodPhase!=null?RoderikaRoundtableApproach.GraceAdvice(rodPhase,sample):jarburgPhase!=null?JarburgDiallosApproach.GraceAdvice(jarburgPhase,sample):fiaReloadPhase!=null?FiaThroneReloadApproach.GraceAdvice(fiaReloadPhase):npcReloadPhase!=null?NpcGraceReloadApproach.GraceAdvice(npcReloadPhase):agOut!=null?AcademyGateApproach.GraceAdvice(agOut,sample):NearestGraceAdvice.Text(decision.step,sample,nearestGraces,activeTravelGrace);
  var nextGraceVis=nextGraceText.Length==0?Visibility.Collapsed:Visibility.Visible;
  if(!showFixedOverview&&!inRemoteWorld&&worldMarkers?.ShowDisconnectedGrace==true&&decision.step is {} disconnectedStep){
   var chosen=NearestGraceAdvice.Pick(disconnectedStep,sample,nearestGraces,activeTravelGrace);
   if(chosen!=null&&NearestGraceAdvice.Flags(disconnectedStep).Contains(chosen.flag)){
    nextNavText=nextGraceText+UiI18n.T(" · 当前路线未连通"," · Route disconnected");
    nextGraceVis=Visibility.Collapsed;
   }
  }
  if(HudUiPerf.ShouldCommitThrottledNavStatus(nextNavText,navigationStatus.Text,Environment.TickCount64,ref lastNavStatusCommitMs,500)){HudUiPerf.SetText(navigationStatus,nextNavText);}HudUiPerf.SetToolTip(navigationStatus,nextNavTip);
  HudUiPerf.SetText(graceReference,nextGraceText);HudUiPerf.SetVisibility(graceReference,nextGraceVis);
  if(!showFixedOverview&&decision.step?.collectionVisit!=null){var group=fixedGuide.CollectionVisitSteps(decision.step);var completedIds=fixedGuide.Completed.Select(s=>s.id).ToHashSet();nextHintText=UiI18n.StepVisitTitle(decision.step)+UiI18n.T($" · 已确认 {group.Count(s=>completedIds.Contains(s.id))}/{group.Length} 处\n",$" · {group.Count(s=>completedIds.Contains(s.id))}/{group.Length} found\n")+UiI18n.StepTitle(decision.step)+UiI18n.T("\n本处所有未取得点已同时标在地图上；不同等级物品在同一趟收完。","\nAll remaining items here are marked on the map; collect them in one visit.");}
  var uncheckedPoints=fixedGuide.Module.steps.Count(s=>s.status!="ready");
  var nextNoteText=decision.kind=="active"?UiI18n.T(fixedGuide.HasVisitPlan?"按本次访问顺序推进。":"完成任意一条后自动补位。",fixedGuide.HasVisitPlan?"Advancing in visit order.":"Auto-advancing on completion.")+(uncheckedPoints>0?UiI18n.T($"本段仍有 {uncheckedPoints} 项待核对，详见概览。",$" {uncheckedPoints} pending in overview."):"")+(fixedGuide.PendingReviewTitles.Length>0?UiI18n.T("前段待核对点也已保留。"," Prior pending items kept."):""):UiI18n.TranslateDecisionMessage(decision.message,decision.kind);
  if(fixedGuide.ReturnHint.Length>0)nextNoteText=UiI18n.T(fixedGuide.ReturnHint+"。此处未完成探索保留，之后可传送回来。","Return to entrance to resume; remaining items here are preserved for later.");
  if(fixedGuide.Unavailable.Length>0)nextNoteText+=UiI18n.T(" 本段有 "+fixedGuide.Unavailable.Length+" 项受剧情状态限制，保留为未完成。",$" ({fixedGuide.Unavailable.Length} story-gated item(s) kept pending.)");
  if(fixedGuide.CurrentModuleCategorySkippedCount>0)nextNoteText+=UiI18n.T(" 本段已按收集筛选跳过 "+fixedGuide.CurrentModuleCategorySkippedCount+" 项。",$" ({fixedGuide.CurrentModuleCategorySkippedCount} filtered out in this section.)");
  if(fixedGuide.CurrentModuleNgPlusSkippedCount>0)nextNoteText+=UiI18n.T(" 二周目+已自动跳过 "+fixedGuide.CurrentModuleNgPlusSkippedCount+" 件商人限量服装。",$" ({fixedGuide.CurrentModuleNgPlusSkippedCount} finite merchant armor item(s) auto-skipped in NG+.)");
  if(decision.kind=="active"&&worldMarkers?.RouteHint is {Length:>0} routeHint)nextNoteText=routeHint;
  if(rodPhase!=null)nextNoteText=UiI18n.T("剧情目标 · 已实时检测罗德莉卡／修古当前阶段并自动细分步骤。","Story objective · Live-tracking Roderika / Hewg dialogue phase automatically.");
  else if(jarburgPhase!=null)nextNoteText=UiI18n.T("壶村剧情 · 已实时检测狄亚罗斯／小壶刷新状态，未刷出时自动指向赐福提示刷新。","Jarburg story · Live-tracking Diallos / Jar-Bairn spawn & 5-reload counter.");
  else if(decision.step?.instructionOnly==true)nextNoteText=UiI18n.T("剧情目标 · 按交谈完成标志自动推进。圆桌需从地图传送；未校准NPC坐标，当前使用文字方位指引。","Story objective · Auto-advances on dialogue flag. Follow text guidance.");
  HudUiPerf.SetText(note,nextNoteText);
  HudUiPerf.SetToolTip(note,decision.step?.plan?.evidence+"\n"+decision.step?.plan?.limitation);
  if(!showFixedOverview&&decision.step?.navigation is {Length:>0} via){
   var pickedGrace=NearestGraceAdvice.Pick(decision.step,sample,nearestGraces,activeTravelGrace);
   var reqVia=via.Where(n=>n.accessStatus=="required").ToArray();
   if(pickedGrace!=null&&pickedGrace.state!=true&&reqVia.Any(n=>n.flag==pickedGrace.flag)){
    nextHintText+=pickedGrace.state==false?UiI18n.T($"\n中转赐福未激活：{pickedGrace.name}（地图橙色标注）。已从其他路线到达时，无需折返。",$"\nTransit Grace Unlit: {UiI18n.GraceName(pickedGrace.flag,pickedGrace.name)} (orange on map)."):UiI18n.T($"\n中转赐福状态未读：{pickedGrace.name}（地图橙色标注）。",$"\nTransit Grace Unknown: {UiI18n.GraceName(pickedGrace.flag,pickedGrace.name)} (orange on map).");
   }
  }
  if(!showFixedOverview&&fixedGuide.Module.id=="stormveil.basement"&&(decision.kind=="visit_return"||decision.step?.id=="native.pickup.10007940"))nextHintText+=fixedGuide.BloodstainViewed?"\n已自动确认罗杰尔血迹影像播放完成；可沿长梯回城，之后在圆桌厅堂询问罗杰尔。":"\n剧情提醒：离开前触碰死王子遗骸面前的血迹，观看罗杰尔影像（不是普通玩家血迹）。之后可在圆桌厅堂询问罗杰尔；无需在向导点击确认。尚未读到播放完成标志；此提醒不阻挡攻略。";
  if(!showFixedOverview&&decision.step?.id=="stormveil.rogier"&&fixedGuide.RogierMargitSummonStuck)nextHintText+=UiI18n.T("\n【实时检测】因恶兆战召唤了罗杰尔（临时旗标 10002164 未清零），教堂内罗杰尔当前处于隐藏状态。请「退出到标题画面重登游戏」即可刷出罗杰尔（切勿坐赐福休息，否则会导致葛托克跟踪点消失）。","\n[Live Check] Rogier is currently hidden in the chapel because his Margit summon flag (10002164) is still set. Quit to Title and reload to spawn him (do NOT rest at a Site of Grace, or Gatekeeper Gostoc's stalking spot will disappear).");

  if(routePlayback.Active){
   HudUiPerf.SetChecked(currentCheck,false);
   HudUiPerf.SetHitTestAndFocus(currentCheck,false);
   var pbKey=$"pb:{routePlayback.Version}:{routePlayback.Index}:{routePlayback.SimulateNg}:{UiI18n.Language}";
   if(pbKey!=fixedUiKey){
    fixedUiKey=pbKey;
    completedRows.Children.Clear();
    if(routePlayback.Index>0&&routePlayback.Queue[routePlayback.Index-1] is {} pbDone){
     completedRows.Children.Add(new TextBlock{Text="✓ "+UiI18n.T("[播放模拟] ","[Sim] ")+pbDone.title,TextWrapping=TextWrapping.NoWrap,TextTrimming=TextTrimming.CharacterEllipsis,MaxWidth=350,TextDecorations=TextDecorations.Strikethrough,Foreground=new SolidColorBrush(Color.FromRgb(145,180,205)),FontSize=11.5,Margin=new Thickness(0,0,0,4)});
    }
    upcomingRows.Children.Clear();
    for(int pi=routePlayback.Index+1;pi<Math.Min(routePlayback.Queue.Count,routePlayback.Index+3);pi++){
     var q=routePlayback.Queue[pi];
     var tag=q.isNgExtra?UiI18n.T("★一周目｜","★NG | "):"";
     var txt=new TextBlock{Text=tag+q.title,TextWrapping=TextWrapping.Wrap,TextTrimming=TextTrimming.CharacterEllipsis,MaxWidth=350,MaxHeight=46,LineHeight=18,FontSize=12.5,Foreground=new SolidColorBrush(q.isNgExtra?Color.FromRgb(255,168,242):Color.FromRgb(185,196,208)),Opacity=0.92};
     upcomingRows.Children.Add(new CheckBox{Content=txt,IsChecked=false,IsHitTestVisible=false,Focusable=false,Margin=new Thickness(2,7,0,0)});
    }
    var cur=routePlayback.FromStep;
    var curTag=cur?.isNgExtra==true?UiI18n.T("★一周目独有 ","★NG "):"";
    var mfgNote=cur?.usesMfgPosition==true?UiI18n.T($" · 已采用MFG坐标(偏差{cur.mfgDriftM:F1}m)",$" · MFG pos (Δ{cur.mfgDriftM:F1}m)"):"";
    var pbTitle=cur!=null?UiI18n.T($"[播放 {routePlayback.Index+1}/{Math.Max(1,routePlayback.Queue.Count-1)}] {curTag}{cur.title}{mfgNote}\n{cur.instruction}",$"[Play {routePlayback.Index+1}/{Math.Max(1,routePlayback.Queue.Count-1)}] {curTag}{cur.title}{mfgNote}\n{cur.instruction}"):routePlayback.StatusText;
    HudUiPerf.SetText(hint,pbTitle);
    HudUiPerf.SetVisibility(completedRows,Visibility.Visible);
    HudUiPerf.SetVisibility(upcomingRows,Visibility.Visible);
    HudUiPerf.SetText(note,UiI18n.T("播放模拟中（不改真实进度/存档）· Ctrl+X 播下一段并模拟推进 · 点 ■ 恢复真实目标","Playback simulation (read-only) · Ctrl+X advances · ■ restores live goal"));
   }
   HudUiPerf.SetContent(next,UiI18n.T("重新核对","Recheck"));HudUiPerf.SetEnabled(next,true);
   return;
  }
  HudUiPerf.SetText(hint,nextHintText);
  HudUiPerf.SetToolTip(hint,rodPhase!=null?rodPhase.Title+"\n"+rodPhase.Instruction:decision.step!=null?UiI18n.StepFullInstruction(decision.step):nextHintText);
  HudUiPerf.SetContent(next,UiI18n.T("重新核对","Recheck"));HudUiPerf.SetEnabled(next,true);
 }
 // v0.2.37 (ticket 20261225-215720-0e3f8b42): notify EldenSaveHotkeys to snapshot once per live completed HUD step burst.
internal static class StepSaveNotifier {
 internal static string ResolveRequestDir(string? exeOverride=null){
  var exe=exeOverride??SaveHotkeysPath.Resolve();
  var dir=Path.GetDirectoryName(exe);
  return string.IsNullOrWhiteSpace(dir)?Path.Combine(Hud.Root,"requests"):Path.GetFullPath(Path.Combine(dir,"..","requests"));
 }
 public static bool Enqueue(int slot,IReadOnlyCollection<GuideStep> steps,bool inSimulation=false,string? requestDirOverride=null){
  if(UiI18n.InSelfTest&&requestDirOverride==null)return false;
  if(inSimulation||slot is <0 or >9||steps.Count==0)return false;
  try{
   var payload=steps.Where(s=>!string.IsNullOrWhiteSpace(s.id)).Select(s=>new{id=s.id,title=string.IsNullOrWhiteSpace(s.title)?s.id:s.title}).ToArray();
   if(payload.Length==0)return false;
   var dir=requestDirOverride??ResolveRequestDir();
   Directory.CreateDirectory(dir);
   var target=Path.Combine(dir,$"step-complete-{DateTimeOffset.UtcNow:yyyyMMddHHmmssfff}-{Guid.NewGuid():N}.request");
   var json=JsonSerializer.Serialize(new{kind="step_complete",slot,steps=payload,at=DateTimeOffset.UtcNow});
   HudUiPerf.WriteTextAtomic(target,json);
   return true;
  }catch{return false;}
 }
 internal static void Tests(){
  var tmp=Path.Combine(Path.GetTempPath(),"wg-stepsave-test-"+Guid.NewGuid().ToString("N"));
  try{
   var step=new GuideStep("test.step.1","测试赐福",new("","flag_true","1","",""),"ready",true,true,true,Array.Empty<string>(),Array.Empty<string>());
   if(Enqueue(1,new[]{step},inSimulation:true,requestDirOverride:tmp))throw new Exception("Simulation mode must not enqueue step save");
   if(Enqueue(-1,new[]{step},inSimulation:false,requestDirOverride:tmp))throw new Exception("Negative slot must not enqueue step save");
   if(Enqueue(1,Array.Empty<GuideStep>(),inSimulation:false,requestDirOverride:tmp))throw new Exception("Empty steps must not enqueue step save");
   if(!Enqueue(1,new[]{step},inSimulation:false,requestDirOverride:tmp))throw new Exception("Valid live step completion failed to enqueue");
   var files=Directory.GetFiles(tmp,"step-complete-*.request");
   if(files.Length!=1)throw new Exception("Expected exactly 1 request file, got "+files.Length);
   using var doc=JsonDocument.Parse(File.ReadAllText(files[0]));
   if(doc.RootElement.GetProperty("kind").GetString()!="step_complete"||doc.RootElement.GetProperty("slot").GetInt32()!=1||doc.RootElement.GetProperty("steps").GetArrayLength()!=1)throw new Exception("Step save request payload malformed");
  }finally{try{Directory.Delete(tmp,true);}catch{}}
 }
}
sealed class CompletedStepIndex {
  public readonly Dictionary<string,GuideStep> ById=new(StringComparer.Ordinal);
  public readonly Dictionary<string,GuideStep> ByInstruction=new(StringComparer.Ordinal);
  public static CompletedStepIndex Build(GuideLibrary lib){
   var idx=new CompletedStepIndex();
   foreach(var m in lib.modules)foreach(var s in m.steps){
    if(!string.IsNullOrEmpty(s.id))idx.ById.TryAdd(s.id,s);
    if(s.plan?.instruction is string instr)idx.ByInstruction.TryAdd(instr,s);
   }
   return idx;
  }
 }
 static readonly System.Runtime.CompilerServices.ConditionalWeakTable<GuideLibrary,CompletedStepIndex> completedStepIndexes=new();
 internal static GuideStep? ResolveCompletedStep(GuideLibrary lib,TodoEntry done){
  var idx=completedStepIndexes.GetValue(lib,CompletedStepIndex.Build);
  if(!string.IsNullOrWhiteSpace(done.StepId)&&idx.ById.TryGetValue(done.StepId,out var byId))return byId;
  return done.Text!=null&&idx.ByInstruction.TryGetValue(done.Text,out var byText)?byText:null;
 }
 internal static string[] RecentCompletedTodoWatchIds(GuideLibrary lib,IReadOnlyList<TodoEntry> items,int maxEntries=6)=>
  items.Where(x=>x.Done).TakeLast(maxEntries).Select(x=>ResolveCompletedStep(lib,x)).Where(s=>s?.plan!=null&&s.detectorReady).SelectMany(s=>FixedGuide.Flags(s!.plan)).Distinct(StringComparer.Ordinal).ToArray();
 internal static bool IsDisplayableCompletedTodo(FixedGuide guide,TodoEntry done,JsonElement sample){
  var step=ResolveCompletedStep(guide.Library,done);
  if(step==null)return true;
  var live=guide.LiveCompletionState(step,sample);
  if(live==false)return false;
  if(live==true)return true;
  return !guide.IsStrictlyFutureModuleStep(step);
 }
 void ApplyTransparentButtons(){
  EventManager.RegisterClassHandler(typeof(ComboBoxItem),UIElement.PreviewMouseLeftButtonUpEvent,new MouseButtonEventHandler((sender,e)=>{
   if(sender is ComboBoxItem item&&ItemsControl.ItemsControlFromItemContainer(item) is ComboBox owner){owner.SelectedItem=owner.ItemContainerGenerator.ItemFromContainer(item);owner.IsDropDownOpen=false;e.Handled=true;}
  }));
  Resources[typeof(ComboBox)]=(Style)XamlReader.Parse("""
   <Style xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml" TargetType="ComboBox">
    <Setter Property="Foreground" Value="#F3F6FA"/><Setter Property="Background" Value="#551A232E"/><Setter Property="BorderBrush" Value="#66C8A86C"/><Setter Property="BorderThickness" Value="1"/>
    <Setter Property="ItemContainerStyle"><Setter.Value><Style TargetType="ComboBoxItem"><Setter Property="Foreground" Value="#F3F6FA"/><Setter Property="Background" Value="Transparent"/><Setter Property="Padding" Value="8,5"/><Style.Triggers><Trigger Property="IsHighlighted" Value="True"><Setter Property="Background" Value="#7043586E"/></Trigger></Style.Triggers></Style></Setter.Value></Setter>
    <Setter Property="Template"><Setter.Value><ControlTemplate TargetType="ComboBox"><Grid>
     <Border Background="{TemplateBinding Background}" BorderBrush="{TemplateBinding BorderBrush}" BorderThickness="{TemplateBinding BorderThickness}" CornerRadius="5"/>
     <TextBlock Text="{Binding SelectedItem.title,RelativeSource={RelativeSource TemplatedParent}}" Foreground="{TemplateBinding Foreground}" Margin="8,2,24,2" VerticalAlignment="Center" IsHitTestVisible="False" TextTrimming="CharacterEllipsis"/>
     <ToggleButton Focusable="False" IsChecked="{Binding IsDropDownOpen,RelativeSource={RelativeSource TemplatedParent},Mode=TwoWay}"><ToggleButton.Template><ControlTemplate TargetType="ToggleButton"><Border Background="Transparent"><Path Data="M 0 0 L 4 4 L 8 0" Stroke="#C8E8D09B" StrokeThickness="1.2" HorizontalAlignment="Right" VerticalAlignment="Center" Margin="0,0,8,0"/></Border></ControlTemplate></ToggleButton.Template></ToggleButton>
     <Popup x:Name="PART_Popup" Placement="Bottom" IsOpen="{TemplateBinding IsDropDownOpen}" AllowsTransparency="True" Focusable="False"><Border Background="#F5141C24" BorderBrush="#88C8A86C" BorderThickness="1" CornerRadius="5" MinWidth="{Binding ActualWidth,RelativeSource={RelativeSource TemplatedParent}}"><ScrollViewer MaxHeight="300"><ItemsPresenter/></ScrollViewer></Border></Popup>
    </Grid></ControlTemplate></Setter.Value></Setter>
   </Style>
   """);
  var style=new Style(typeof(Button));
  style.Setters.Add(new Setter(Control.BackgroundProperty,new SolidColorBrush(Color.FromArgb(88,26,35,46))));
  style.Setters.Add(new Setter(Control.BorderBrushProperty,new SolidColorBrush(Color.FromArgb(105,200,168,108))));
  style.Setters.Add(new Setter(Control.BorderThicknessProperty,new Thickness(1)));
  style.Setters.Add(new Setter(Control.ForegroundProperty,new SolidColorBrush(Color.FromRgb(240,244,248))));
  var border=new FrameworkElementFactory(typeof(Border));border.SetValue(Border.CornerRadiusProperty,new CornerRadius(5));
  foreach(var (target,source) in new[]{(Border.BackgroundProperty,"Background"),(Border.BorderBrushProperty,"BorderBrush"),(Border.BorderThicknessProperty,"BorderThickness"),(Border.PaddingProperty,"Padding")})border.SetBinding(target,new Binding(source){RelativeSource=new RelativeSource(RelativeSourceMode.TemplatedParent)});
  var content=new FrameworkElementFactory(typeof(ContentPresenter));content.SetValue(ContentPresenter.ContentSourceProperty,"Content");content.SetValue(FrameworkElement.HorizontalAlignmentProperty,HorizontalAlignment.Center);content.SetValue(FrameworkElement.VerticalAlignmentProperty,VerticalAlignment.Center);border.AppendChild(content);
  style.Setters.Add(new Setter(Control.TemplateProperty,new ControlTemplate(typeof(Button)){VisualTree=border}));
  var hover=new Trigger{Property=UIElement.IsMouseOverProperty,Value=true};hover.Setters.Add(new Setter(Control.BackgroundProperty,new SolidColorBrush(Color.FromArgb(135,54,70,88))));hover.Setters.Add(new Setter(Control.BorderBrushProperty,new SolidColorBrush(Color.FromArgb(185,232,208,155))));style.Triggers.Add(hover);
  var disabled=new Trigger{Property=UIElement.IsEnabledProperty,Value=false};disabled.Setters.Add(new Setter(UIElement.OpacityProperty,0.35));style.Triggers.Add(disabled);Resources[typeof(Button)]=style;
  Resources[typeof(CheckBox)]=(Style)XamlReader.Parse("""
   <Style xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml" TargetType="CheckBox">
    <Setter Property="Background" Value="#551A232E"/>
    <Setter Property="BorderBrush" Value="#88C8A86C"/>
    <Setter Property="BorderThickness" Value="1"/>
    <Setter Property="VerticalContentAlignment" Value="Center"/>
    <Setter Property="Cursor" Value="Hand"/>
    <Setter Property="Template"><Setter.Value><ControlTemplate TargetType="CheckBox">
     <Grid Background="Transparent" VerticalAlignment="{TemplateBinding VerticalContentAlignment}">
      <Grid.ColumnDefinitions><ColumnDefinition Width="Auto"/><ColumnDefinition Width="*"/></Grid.ColumnDefinitions>
      <Border x:Name="Box" Grid.Column="0" Width="13" Height="13" CornerRadius="3" Background="{TemplateBinding Background}" BorderBrush="{TemplateBinding BorderBrush}" BorderThickness="{TemplateBinding BorderThickness}" VerticalAlignment="Center" Margin="0,0,5,0">
       <Path x:Name="Mark" Data="M 1.5 4.8 L 3.8 7.2 L 8.5 1.8" Width="10" Height="9" Stretch="None" HorizontalAlignment="Center" VerticalAlignment="Center" Stroke="#FFF2D69A" StrokeThickness="1.7" StrokeStartLineCap="Round" StrokeEndLineCap="Round" StrokeLineJoin="Round" Visibility="Collapsed"/>
      </Border>
      <ContentPresenter Grid.Column="1" VerticalAlignment="Center" HorizontalAlignment="Left" RecognizesAccessKey="True"/>
     </Grid>
     <ControlTemplate.Triggers>
      <Trigger Property="IsChecked" Value="True">
       <Setter TargetName="Box" Property="Background" Value="#88584422"/>
       <Setter TargetName="Box" Property="BorderBrush" Value="#FFE8D09B"/>
       <Setter TargetName="Mark" Property="Visibility" Value="Visible"/>
      </Trigger>
      <Trigger Property="IsMouseOver" Value="True">
       <Setter TargetName="Box" Property="BorderBrush" Value="#FFE8D09B"/>
      </Trigger>
      <Trigger Property="IsEnabled" Value="False">
       <Setter Property="Opacity" Value="0.4"/>
      </Trigger>
     </ControlTemplate.Triggers>
    </ControlTemplate></Setter.Value></Setter>
   </Style>
   """);
 }
}
