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
 bool updatingPickers,showFixedOverview;string fixedWatch="",fixedUiKey="",fixedActive="",fixedWatchKey="",fixedSuppressedDoorsKey="";long lastWatchRebuildMs,lastNavStatusCommitMs;
 readonly HashSet<string> seenFixedCompleted=new();string historyContext="";bool historyPrimed;
 void AddGuidePickers(StackPanel grid){
  DetectorIntegrity.Validate(fixedGuide.Library,Root);
  nearbyCollectibles=new(fixedGuide.Library,Root);
  File.WriteAllText(Path.Combine(Root,"loaded-content-status.json"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,processId=Environment.ProcessId,ready=fixedGuide.Library.modules.Sum(m=>m.steps.Count(s=>s.status=="ready")),modules=fixedGuide.Library.modules.ToDictionary(m=>m.id,m=>m.steps.Count(s=>s.status=="ready")),librarySha256=Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(File.ReadAllBytes(Path.Combine(Root,"data/guides/library.json"))))}));
  var catalog=File.ReadAllText(Path.Combine(Root,"data/detection-catalog.json"));
  foreach(var s in fixedGuide.Library.modules.SelectMany(m=>m.steps).Where(s=>s.status=="ready"))Acceptance.Parse(JsonSerializer.Serialize(s.plan),catalog);
  guidePicker.ItemsSource=fixedGuide.Library.guides;grid.Children.Add(guidePicker);grid.Children.Add(chapterPicker);grid.Children.Add(visitSummary);grid.Children.Add(nearbyToggle);nearbyToggle.Click+=(_,_)=>{worldMarkers?.ToggleNearby();nearbyToggle.Content=worldMarkers?.Settings.nearbyItems==true?UiI18n.T("附近物品标记：开","Nearby Items: On"):UiI18n.T("附近物品标记：关","Nearby Items: Off");};AddManualSkipControl(grid);AddChoiceControl(grid);AddCollectionFilterControl(grid);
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
 void RefreshGuidePickers(){updatingPickers=true;var gItems=fixedGuide.Library.guides.Select(g=>new PickerItem(g.id,UiI18n.GuideTitle(g))).ToArray();guidePicker.ItemsSource=gItems;guidePicker.SelectedItem=gItems.FirstOrDefault(x=>x.id==fixedGuide.Profile.id);var mItems=fixedGuide.Profile.modules.Select(id=>fixedGuide.Library.modules.Single(m=>m.id==id)).Select(m=>new PickerItem(m.id,UiI18n.ModuleTitle(m))).ToArray();chapterPicker.ItemsSource=mItems;chapterPicker.SelectedItem=mItems.FirstOrDefault(x=>x.id==fixedGuide.Module.id);updatingPickers=false;}
 void TickFixedGuide(JsonElement sample){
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
  ObserveNatural(sample,decision);
  var nearby=!inRemoteWorld&&worldMarkers?.Settings.nearbyItems==true?nearbyCollectibles!.Observe(fixedGuide,sample,decision.kind=="active"?decision.step?.id:null):new NearbyResult(Array.Empty<WorldAnnotation>(),Array.Empty<string>(),0,inRemoteWorld?"remote_world":"disabled");
  var nearestGraces=worldMarkers?.NearestGraces(decision.step)??Array.Empty<RecoveryGrace>();
  var activeTravelGrace=worldMarkers?.ActiveTravelGrace(decision.step);
  var watchNowMs=Environment.TickCount64;
  unchecked{
   int watchHash=17;
   foreach(var ng in nearestGraces)watchHash=watchHash*31+StringComparer.Ordinal.GetHashCode(ng.flag??"");
   foreach(var nw in nearby.watchIds)watchHash=watchHash*31+StringComparer.Ordinal.GetHashCode(nw??"");
   var watchInputKey=fixedGuide.Module.id+"|"+decision.step?.id+"|"+map+"|"+(activeTravelGrace?.flag??"")+"|"+nearestGraces.Length+"|"+nearby.watchIds.Length+"|"+watchHash;
   if(fixedWatch.Length==0||watchInputKey!=fixedWatchKey||watchNowMs-lastWatchRebuildMs>=5000){
    fixedWatchKey=watchInputKey;lastWatchRebuildMs=watchNowMs;
    var nearestGraceFlags=nearestGraces.Select(g=>g.flag).Concat(activeTravelGrace!=null?new[]{activeTravelGrace.flag}:Array.Empty<string>());
    var ids=fixedGuide.WatchIds().Concat(NpcSummonSigns.WatchIds(hudSummonSigns)).Concat(RyaManorApproach.Watch(decision.step?.id)).Concat(RoderikaRoundtableApproach.Watch(decision.step?.id)).Concat(AcademyGateApproach.Watch(decision.step?.id)).Concat(NavigationCombatGate.WatchIds(map)).Concat(worldMarkers?.TraversalWatchIds()??Array.Empty<string>()).Concat(nearestGraceFlags).Concat(nearby.watchIds).Distinct().ToArray();var watch=string.Join(',',ids);if(watch!=fixedWatch){DetectorResearch.Watch(ids);fixedWatch=watch;}
   }
  }
  var suppressedIds=fixedGuide.ManualSkipped.Select(s=>s.id).ToArray();
  var suppressedKey=string.Join(',',suppressedIds);
  if(suppressedKey!=fixedSuppressedDoorsKey){fixedSuppressedDoorsKey=suppressedKey;worldMarkers?.SetSuppressedDoorOperations(suppressedIds);}
  HudUiPerf.SetText(visitSummary,fixedGuide.VisitSummary);HudUiPerf.SetToolTip(visitSummary,fixedGuide.VisitDescription);
  guideMap?.SetTraversalEnabled(worldMarkers?.Settings.pathDots==true);
  var rodPhase=decision.kind=="active"?RoderikaRoundtableApproach.Resolve(decision.step?.id,sample):null;
  var markerSteps=decision.kind=="active"&&decision.step!=null?(decision.step.collectionVisit!=null?fixedGuide.CollectionVisitSteps(decision.step):new[]{decision.step}.Concat(decision.next.Take(2)).ToArray()):Array.Empty<GuideStep>();
  markerSteps=rodPhase!=null?new[]{decision.step!}:decision.step?.instructionOnly==true?Array.Empty<GuideStep>():markerSteps.Where(s=>!s.instructionOnly&&fixedGuide.PrerequisitesMet(s)&&!fixedGuide.IsUnavailable(s)).ToArray();
  if(CalibrationTick(sample)){}   // manual calibration mode owns the world-marker target
  else if(inRemoteWorld||decision.kind=="remote_world"){guideMap?.ClearTargets();worldMarkers?.ClearTargets();}
  else if(decision.kind=="visit_return"&&fixedGuide.ReturnAnchor is VisitAnchor returnAnchor){guideMap?.ClearTargets();worldMarkers?.SetReturnTarget(returnAnchor,sample);}
  else if(markerSteps.Length>0){guideMap?.SetTargets(markerSteps,sample,nearestGraces,activeTravelGrace);worldMarkers?.SetTargets(new[]{decision.step!},sample);}else{guideMap?.ClearTargets();worldMarkers?.ClearTargets();}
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
   foreach(var done in fixedGuide.NewlyCompleted)if(done.plan!=null){todos.RecordDetectedCompletion(done.plan.instruction,false,done.id);Log("fixed_guide_completed",new{guide=fixedGuide.Profile.id,step=done.id,outOfOrder=done.id!=fixedActive});TrajectoryBuffer.FlushAsync(Hud.Root,"pickup:"+done.id);}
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
  var trackedCompletions=fixedGuide.Completed.Where(s=>s.trackAcrossChapters).Select(s=>new{s.id,s.title}).ToArray();
  var key=UiI18n.Language+":"+fixedGuide.BloodstainViewed+":"+decision.kind+":"+decision.step?.id+":"+rodPhase?.Id+":"+decision.completed+":"+showFixedOverview+":"+todos.Version+":"+string.Join(',',decision.next.Take(2).Select(s=>s.id))+":"+string.Join(',',trackedCompletions.Select(s=>s.id))+":"+string.Join("|",fixedGuide.VisitBacklog);
  var changed=key!=fixedUiKey;
  if(changed){fixedUiKey=key;completedRows.Children.Clear();foreach(var done in todos.Items.Where(x=>x.Done).TakeLast(1)){
   var matchedStep=ResolveCompletedStep(fixedGuide.Library,done);
   var title=matchedStep!=null?UiI18n.StepTitle(matchedStep):done.Text;
   completedRows.Children.Add(new TextBlock{Text="✓ "+title,TextWrapping=TextWrapping.NoWrap,TextTrimming=TextTrimming.CharacterEllipsis,MaxWidth=350,TextDecorations=TextDecorations.Strikethrough,Foreground=new SolidColorBrush(Color.FromRgb(145,160,175)),FontSize=11.5,Margin=new Thickness(0,0,0,4),ToolTip=matchedStep!=null?UiI18n.StepFullInstruction(matchedStep):done.Text});
  }var statusPayload=JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,playthrough=fixedGuide.Playthrough,clearCount=fixedGuide.ClearCount,guide=fixedGuide.Profile.title,module=fixedGuide.Module.title,kind=decision.kind,current=decision.step?.id,decision.completed,decision.total,decision.unresolved,pendingChoice=fixedGuide.PendingChoice?.id,manualSkipped=fixedGuide.ManualSkipped.Select(s=>new{s.id,s.title}),detectedCompleted=fixedGuide.Completed.Select(s=>s.id),bloodstainViewed=fixedGuide.BloodstainViewed,next=decision.next.Select(s=>s.id),trackedCompletions,visitSummary=fixedGuide.VisitSummary,visitBacklog=fixedGuide.VisitBacklog,modelRequests=0});HudUiPerf.WriteTextAtomicAsync(Path.Combine(Root,"fixed-guide-status.json"),statusPayload);}
  HudUiPerf.SetChecked(currentCheck,false);displayedGoalSlot=fixedGuide.CurrentSlot;var canSkip=!showFixedOverview&&decision.kind=="active"&&decision.step?.id==fixedActive;HudUiPerf.SetHitTestAndFocus(currentCheck,canSkip);HudUiPerf.SetToolTip(currentCheck,UiI18n.T("勾选可手动跳过当前目标，接续下一项；不代表自动检测完成。可在“手动跳过记录”撤销。","Check to manually skip this goal (can be undone in Skipped Steps)."));HudUiPerf.SetContent(manualSkipHistory,UiI18n.T($"手动跳过记录（{fixedGuide.ManualSkipped.Length}）",$"Skipped Steps ({fixedGuide.ManualSkipped.Length})"));UpdateChoicePanel(decision.step);UpdateBossDetailsButton(decision.step,showFixedOverview);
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
  var nextHintText=showFixedOverview?string.Join("\n",fixedGuide.Module.steps.Select(s=>(fixedGuide.Completed.Any(d=>d.id==s.id)?"✓ ":fixedGuide.IsUnavailable(s)?UiI18n.T("当前剧情不可执行 · ","Unavailable · "):s.status=="ready"?"□ ":UiI18n.T("待核对 · ","Pending · "))+UiI18n.StepTitle(s)))+(fixedGuide.PendingReviewTitles.Length>0?UiI18n.T("\n\n前段仍有未核对收集点：\n","\n\nPrior pending items:\n")+string.Join("\n",fixedGuide.PendingReviewTitles):""):rodPhase!=null?rodPhase.Title+"\n"+rodPhase.Instruction:decision.step!=null?UiI18n.StepTitle(decision.step)+"\n"+UiI18n.StepInstruction(decision.step):UiI18n.TranslateDecisionMessage(decision.message,decision.kind);
  if(!showFixedOverview&&decision.step?.plan?.mode=="all_geometry_true"&&sample.TryGetProperty("geometry",out var geometry)){var points=decision.step.plan.target.Split(',');var acquired=points.Count(id=>geometry.TryGetProperty(id,out var value)&&value.ValueKind==JsonValueKind.True);nextHintText=UiI18n.StepTitle(decision.step)+UiI18n.T($" · 已确认 {acquired}/{points.Length} 处\n",$" · Confirmed {acquired}/{points.Length}\n")+UiI18n.StepFullInstruction(decision.step);}
  UpdatePreparation(sample);
  var nextNavText=worldMarkers?.NavigationStatus??UiI18n.T("导航：尚未初始化","Nav: Initializing");
  var nextNavTip=worldMarkers?.RouteHint;
  UpdateDamageExpectedBanner();
  UpdateSummonBanner(showFixedOverview?null:decision.step,sample);
  var agOut=decision.kind=="active"?AcademyGateApproach.ResolveOutside(decision.step?.id,sample):null;
  var nextGraceText=showFixedOverview||inRemoteWorld?"":rodPhase!=null?RoderikaRoundtableApproach.GraceAdvice(rodPhase,sample):agOut!=null?AcademyGateApproach.GraceAdvice(agOut,sample):NearestGraceAdvice.Text(decision.step,sample,nearestGraces,activeTravelGrace);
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

  HudUiPerf.SetText(hint,nextHintText);
  HudUiPerf.SetToolTip(hint,rodPhase!=null?rodPhase.Title+"\n"+rodPhase.Instruction:decision.step!=null?UiI18n.StepFullInstruction(decision.step):nextHintText);
  HudUiPerf.SetContent(next,UiI18n.T("重新核对","Recheck"));HudUiPerf.SetEnabled(next,true);
 }
 internal static GuideStep? ResolveCompletedStep(GuideLibrary lib,TodoEntry done){
  var all=lib.modules.SelectMany(m=>m.steps);
  if(!string.IsNullOrWhiteSpace(done.StepId))return all.FirstOrDefault(s=>s.id==done.StepId)??all.FirstOrDefault(s=>s.plan?.instruction==done.Text);
  return all.FirstOrDefault(s=>s.plan?.instruction==done.Text);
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
 }
}
