using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace GuideTestHud;
sealed record GuideNavigationGrace(string flag,string title,string accessStatus="reference_only");
sealed record GuideStep(string id,string title,GoalPlan? plan,string status,bool detectorReady,bool locationVerified,bool required,string[] sources,string[] requires,GuideNavigationGrace[]? navigation=null,string[]? unavailableIf=null,string? unavailableReason=null,string[]? storyRequires=null,bool trackAcrossChapters=false,string? collectionVisit=null,string? collectionVisitTitle=null,WeaponReadiness? equipmentRequirement=null,IrreversibleCheckpoint? irreversibleCheckpoint=null,bool instructionOnly=false,string[]? phaseFlags=null,string[]? phaseAnyFlags=null,uint? buildWeaponBaseId=null,string[]? unavailableUnless=null,string[]? unavailableWhenAll=null,uint? actorEntity=null,string? nativeSourceId=null,bool deferDuringVisit=false,string[]? revisitWhenFlags=null,JsonElement? backfill=null,GuardUnlock[]? guardUnlocks=null,StepChoice? choice=null,int? maxClearCount=null,bool immediateOnSameMap=false);
// TRI-009: an unavailableUnless flag that native logic sets once the listed steps of the step's own requires chain are really completed.
sealed record GuardUnlock(string flag,string[] bySteps,string evidence);
sealed record CollectionInsertion(string beforeStepId,string[] stepIds,string[]? outsideMaps=null,ArrivalRegion? whenPassing=null);
sealed record GuideModule(string id,string title,string[] maps,bool coverageComplete,string coverageNote,List<GuideStep> steps,bool isolatedVisit=false,bool temporaryRevisit=false,string[]? catchUpBefore=null,string[]? catchUpOutsideMaps=null,bool orderedCollection=false,List<CollectionInsertion>? collectionInsertions=null);
sealed record GuideProfile(string id,string title,string ending,string collection,string description,string[] modules,bool followProfileOrder=false,int? minClearCount=null);
sealed record CollectionCatchUp(string id,string afterModuleId,string[] stepIds,string[] startMapPrefixes,string[] visitMaps,string[]? startMaps=null);
sealed record GuideLibrary(int schemaVersion,string defaultGuideId,List<GuideProfile> guides,List<GuideModule> modules,List<ModuleRelocation>? relocations=null,List<GuideChoice>? choices=null,List<CollectionCatchUp>? collectionCatchUps=null);
// Claude 2026-11-11 (ticket 20261110-204237): player-chosen story branches. A step with `choice` belongs to one option of a group.
// The game's own result flag (decidedByFlag) always wins; without it the player's saved choice selects the branch; with neither the
// group is undecided and neither branch is dispatched. A choice never writes a game flag and never counts as completion.
sealed record StepChoice(string group,string option);
sealed record ChoiceOption(string id,string title,string summary,string decidedByFlag,string[]? decidedByAnyFlags=null);
sealed record GuideChoice(string id,string title,string warning,List<ChoiceOption> options,int? minClearCount=null,string? defaultOptionBelowMinClearCount=null);
sealed record FixedProgress(string guideId,string moduleId,int? slot,string? preferredStep,List<string>? pendingReviews=null,string? returnAfterStep=null,string? returnToModule=null,List<string>? storyAcknowledgements=null,string? returnToStep=null,List<string>? deferredVisitModules=null,List<string>? manualSkips=null,List<string>? observedArrivals=null,List<string>? appliedRelocations=null,Dictionary<string,string>? choices=null,[property:System.Text.Json.Serialization.JsonIgnore(Condition=System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull)] string? activeCollectionCatchUp=null,[property:System.Text.Json.Serialization.JsonIgnore(Condition=System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull)] int? clearCount=null,[property:System.Text.Json.Serialization.JsonIgnore(Condition=System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull)] List<string>? disabledCategories=null,[property:System.Text.Json.Serialization.JsonIgnore(Condition=System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull)] List<string>? releasedRevisits=null,[property:System.Text.Json.Serialization.JsonIgnore(Condition=System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull)] List<string>? moduleConfirmedDone=null,[property:System.Text.Json.Serialization.JsonIgnore(Condition=System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull)] string? preferredStepOrderHash=null);
// fb 20261014-131739: a module moved later in the guide order must not leave saved progress parked at its new (later) position.
sealed record ModuleRelocation(string id,string moduleId,string resumeAt);
sealed record FixedDecision(string kind,GuideStep? step,int completed,int total,int unresolved,List<GuideStep> next,string message);

// Deterministic runtime: authored data -> fresh flag states -> stable completion -> next.
// This class has no model, network, process-write, or player-input dependencies.
sealed partial class FixedGuide {
 readonly VisitPlans visits;
 public string VisitSummary=>visits.Summary(Module.id);
 public string VisitDescription=>visits.Description(Module.id)+(VisitBacklog.Length>0?"\n已确认需要回访：\n"+string.Join("\n",VisitBacklog):"");
 public string[] VisitBacklog=>Profile.modules.TakeWhile(id=>id!=Module.id).Where(id=>visits.For(id)!=null).Select(id=>modulesById[id]).Select(m=>new{m.title,n=m.steps.Count(s=>stable.ContainsKey(s.id)&&PublishedDefinition(s)&&!IsDone(s)&&!IsUnavailable(s))}).Where(x=>x.n>0).Select(x=>x.title+"："+x.n+"项未完成").ToArray();
 public VisitAnchor? ReturnAnchor=>visits.For(Module.id)?.exit.anchor;
 public bool HasVisitPlan=>visits.For(Module.id)!=null;
 public GuideLibrary Library{get;}
 readonly Dictionary<string,GuideProfile> guidesById=new(StringComparer.Ordinal);
 readonly Dictionary<string,GuideModule> modulesById=new(StringComparer.Ordinal);
 readonly Dictionary<string,GuideStep> stepsById=new(StringComparer.Ordinal);
 readonly Dictionary<string,GuideModule> stepOwnerById=new(StringComparer.Ordinal);
 readonly Dictionary<string,HashSet<string>> profileModuleSets=new(StringComparer.Ordinal);
 readonly Dictionary<string,Dictionary<string,int>> profileModuleIndices=new(StringComparer.Ordinal);
 readonly Dictionary<string,GuideStep[]> trackedStepsByGuide=new(StringComparer.Ordinal);
 readonly Dictionary<string,Dictionary<string,int>> completedPoolOrderByGuide=new(StringComparer.Ordinal);
 readonly Dictionary<string,GuideChoice> choicesById=new(StringComparer.Ordinal);
 readonly string[] allChoiceFlags;
 readonly GuideStep[] phasedSteps;
 readonly GuideStep[] doorSteps;
 internal IReadOnlyDictionary<string,GuideStep> StepsById=>stepsById;
 internal IReadOnlySet<string> ProfileModuleSet=>profileModuleSets[progress.guideId];
 internal bool IsManuallySkipped(string stepId)=>progress.manualSkips is {Count:>0} skips&&skips.Contains(stepId);
 // Ticket 5f4dcec8: verify whether a completed TodoEntry still matches the currently loaded save (same-slot snapshot rollback protection)
 internal bool? LiveCompletionState(GuideStep step,JsonElement sample){
  if(IsManuallySkipped(step.id))return true;
  if(stable.TryGetValue(step.id,out var settled))return settled;
  if(step.plan!=null&&step.detectorReady&&sample.ValueKind==JsonValueKind.Object&&Acceptance.Known(step.plan,sample))
   return Acceptance.Matches(step.plan,sample);
  return null;
 }
 internal bool IsStrictlyFutureModuleStep(GuideStep step){
  if(!stepOwnerById.TryGetValue(step.id,out var owner))return false;
  var ownerIdx=ProfileModuleIndex(owner.id);
  var curIdx=ProfileModuleIndex(Module.id);
  if(ownerIdx<0||curIdx<0||ownerIdx<=curIdx)return false;
  if(progress.returnToModule is string retMod&&ProfileModuleIndex(retMod) is int retIdx&&retIdx>=ownerIdx)return false;
  if(step.trackAcrossChapters)return false;
  return true;
 }
 int ProfileModuleIndex(string moduleId)=>profileModuleIndices[progress.guideId].TryGetValue(moduleId,out var idx)?idx:-1;
 bool ProfileContainsModule(string moduleId)=>profileModuleSets[progress.guideId].Contains(moduleId);
 public GuideProfile Profile=>guidesById[progress.guideId];
 public GuideModule Module=>modulesById[progress.moduleId];
 readonly string? file;FixedProgress progress;bool initialized;readonly Dictionary<int,FixedProgress> slotProgress=new();
 public int? CurrentSlot=>progress.slot;
 public int? ClearCount=>progress.clearCount;
 public int? Playthrough=>progress.clearCount is int cc?cc+1:null;
 readonly Dictionary<string,(bool value,int count)> samples=new();
 readonly Dictionary<string,bool> stable=new();DateTimeOffset lastSample;
 readonly HashSet<string> observedGeometry=new();
 readonly HashSet<string> sessionConfirmedCompleted=new();   // R219 Ticket 560db0db: survives >3s Reset() across death/save-reload screens so flag rollbacks clear stale preferredStep
 readonly Dictionary<string,string> revisitHold=new();   // due revisit step -> module the player was working in when it became due
 readonly HashSet<string> executionGoals=new();
 string? sessionOverrideStepId;
 public string? SessionOverrideStepId=>sessionOverrideStepId;
 public bool SetSessionOverride(string? stepId){
  if(string.IsNullOrEmpty(stepId)){sessionOverrideStepId=null;return true;}
  if(!stepsById.TryGetValue(stepId,out var st)||!PublishedDefinition(st))return false;
  sessionOverrideStepId=stepId;
  return true;
 }
 public GuideStep? LastDispatchedStep=>lastDispatchedStep;
 GuideStep? lastDispatchedStep;
 public static bool IsRemoteWorld(JsonElement sample)=>sample.ValueKind==JsonValueKind.Object&&sample.TryGetProperty("session",out var ses)&&ses.ValueKind==JsonValueKind.Object&&ses.TryGetProperty("remote",out var rem)&&rem.ValueKind==JsonValueKind.True;
 public void ResetDetectedSession(){observedGeometry.Clear();sessionConfirmedCompleted.Clear();lastDispatchedStep=null;Reset();}
 public List<GuideStep> NewlyCompleted{get;}=new();
 public FixedGuide(GuideLibrary library,string? file=null,VisitPlans? visitPlans=null,CollectionCatalog? collectionCatalogOverride=null,string[]? defaultDisabledCategories=null){
  Library=library;this.file=file;Validate(library);
  foreach(var g in library.guides)guidesById[g.id]=g;
  var phasedList=new List<GuideStep>();
  var doorList=new List<GuideStep>();
  foreach(var m in library.modules){
   modulesById[m.id]=m;
   var isDoors=m.id=="navigation.doors";
   foreach(var s in m.steps){
    stepsById[s.id]=s;
    stepOwnerById[s.id]=m;
    if(isDoors)doorList.Add(s);
    if(s.phaseFlags is {Length:>0}||s.phaseAnyFlags is {Length:>0}||s.revisitWhenFlags is {Length:>0})phasedList.Add(s);
   }
  }
  phasedSteps=phasedList.ToArray();
  doorSteps=doorList.ToArray();
  foreach(var ch in library.choices??new())choicesById[ch.id]=ch;
  allChoiceFlags=(library.choices??new()).SelectMany(c=>c.options).SelectMany(OptionFlags).Distinct(StringComparer.Ordinal).ToArray();
  visits=visitPlans??VisitPlans.Load(library);visits.Validate(library);
  var dependencyStack=new Stack<string>(visits.DeclaredPrerequisiteGoals);
  while(dependencyStack.TryPop(out var dependencyId)){if(!executionGoals.Add(dependencyId))continue;var dependency=stepsById[dependencyId];foreach(var child in dependency.requires.Concat(visits.PrerequisiteIds(dependencyId)))dependencyStack.Push(child);}
  foreach(var g in library.guides){
   var modSet=new HashSet<string>(g.modules,StringComparer.Ordinal);
   profileModuleSets[g.id]=modSet;
   var idxMap=new Dictionary<string,int>(g.modules.Length,StringComparer.Ordinal);
   for(var i=0;i<g.modules.Length;i++)idxMap[g.modules[i]]=i;
   profileModuleIndices[g.id]=idxMap;
   var tracked=new List<GuideStep>();
   var seenTracked=new HashSet<string>(StringComparer.Ordinal);
   foreach(var m in library.modules){if(!modSet.Contains(m.id))continue;foreach(var s in m.steps)if(s.trackAcrossChapters&&seenTracked.Add(s.id))tracked.Add(s);}
   foreach(var s in doorSteps)if(seenTracked.Add(s.id))tracked.Add(s);
   trackedStepsByGuide[g.id]=tracked.ToArray();
   var poolOrder=new Dictionary<string,int>(StringComparer.Ordinal);
   var ord=0;
   void AddPoolStep(GuideStep st){if(!poolOrder.ContainsKey(st.id))poolOrder[st.id]=ord++;}
   var seenPoolMod=new HashSet<string>(StringComparer.Ordinal);
   foreach(var mid in g.modules)if(seenPoolMod.Add(mid)&&modulesById.TryGetValue(mid,out var pm))foreach(var st in pm.steps)AddPoolStep(st);
   if(seenPoolMod.Add("navigation.doors"))foreach(var st in doorSteps)AddPoolStep(st);
   foreach(var m in library.modules)foreach(var st in m.steps)if(st.phaseFlags is {Length:>0}||st.phaseAnyFlags is {Length:>0}||st.revisitWhenFlags is {Length:>0}||executionGoals.Contains(st.id))AddPoolStep(st);
   completedPoolOrderByGuide[g.id]=poolOrder;
  }
  var profile=guidesById[library.defaultGuideId];progress=new(profile.id,profile.modules[0],null,null);
  if(file!=null)try{var saved=JsonSerializer.Deserialize<FixedProgress>(File.ReadAllText(file));if(saved!=null){var relocated=Relocate(saved);if(library.guides.Any(x=>x.id==relocated.guideId&&x.modules.Contains(relocated.moduleId)))progress=ReconcilePreferredStepOrder(relocated);}}catch{}
  if(file!=null)try{var savedSlots=JsonSerializer.Deserialize<Dictionary<int,FixedProgress>>(File.ReadAllText(file+".slots.json"));if(savedSlots!=null)foreach(var pair in savedSlots)if(pair.Key is >=0 and <=9&&pair.Value.slot==pair.Key){var relocated=Relocate(pair.Value);if(library.guides.Any(g=>g.id==relocated.guideId&&g.modules.Contains(relocated.moduleId)))slotProgress[pair.Key]=ReconcilePreferredStepOrder(relocated);}}catch{}
  if(progress.slot is int migrated){if(slotProgress.TryGetValue(migrated,out var own))progress=own;else slotProgress[migrated]=progress;}progress=ReconcilePreferredStepOrder(Relocate(progress));foreach(var k in slotProgress.Keys.ToList())slotProgress[k]=ReconcilePreferredStepOrder(Relocate(slotProgress[k]));
  InitCollectionFilter(file!=null?Path.GetDirectoryName(file):null,collectionCatalogOverride,defaultDisabledCategories);
 }
 // Claude 2026-11-03 (Codex ACC-C30 URGENT 19:42Z): saved records are relocated BEFORE the membership check, so a record parked on a module
 // that a reorder removed from the guide (dlc1.sweep.76805 after the 紫雨 rebuild) is moved to its relocation target instead of being dropped
 // (which restarted the journey at the first module).
 // Claude 2026-11-03 (ticket 20261103-134537): a relocation also ends a catch-up / revisit in progress (slot 3 was taken from inside the
 // catacomb to the forge; relocated back, a kept returnToModule would have blocked every later catch-up for good).
 // Progress saved before a relocation existed and parked on the moved module resumes at the module that now follows its old position. Applied once per record; Save() marks records so a later legitimate arrival is never moved back.
 // User 2026-12-22: saved progress binds to completed steps, not an uncompleted goal pinned under an older module order.
 // Drop preferredStep on load whenever its module order hash is missing (legacy pre-v0.2.34 save/snapshot) or differs from current library.json.
 static string ModuleOrderHash(GuideModule m)=>Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(m.id+"\n"+string.Join("\n",m.steps.Select(s=>s.id))))).Substring(0,16).ToLowerInvariant();
 FixedProgress ReconcilePreferredStepOrder(FixedProgress p){
  if(p.preferredStep==null)return p.preferredStepOrderHash==null?p:p with{preferredStepOrderHash=null};
  if(!modulesById.TryGetValue(p.moduleId,out var mod))return p with{preferredStep=null,preferredStepOrderHash=null};
  var hash=ModuleOrderHash(mod);
  return string.Equals(p.preferredStepOrderHash,hash,StringComparison.Ordinal)?p:p with{preferredStep=null,preferredStepOrderHash=null};
 }
 FixedProgress Relocate(FixedProgress p){foreach(var r in Library.relocations??new()){if(p.appliedRelocations?.Contains(r.id)??false)continue;var g=Library.guides.SingleOrDefault(x=>x.id==p.guideId);if(p.moduleId==r.moduleId&&g!=null&&g.modules.Contains(r.resumeAt))p=p with{moduleId=r.resumeAt,preferredStep=null,preferredStepOrderHash=null,returnToModule=null,returnAfterStep=null,returnToStep=null,moduleConfirmedDone=null};p=p with{appliedRelocations=(p.appliedRelocations??new()).Append(r.id).ToList()};}return p;}
 public static GuideLibrary Load()=>JsonSerializer.Deserialize<GuideLibrary>(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/library.json")))??throw new Exception("固定攻略库为空");
 public static void Validate(GuideLibrary l){
  if(l.schemaVersion!=1||l.guides.Count==0||l.modules.Count==0)throw new Exception("攻略库格式错误");
  if(l.guides.Select(x=>x.id).Distinct().Count()!=l.guides.Count||l.modules.Select(x=>x.id).Distinct().Count()!=l.modules.Count)throw new Exception("重复攻略/模块ID");
  var steps=l.modules.SelectMany(m=>m.steps).ToArray();if(steps.Select(x=>x.id).Distinct().Count()!=steps.Length)throw new Exception("步骤ID必须全库唯一，共用步骤应引用公共模块");
  var catchups=l.collectionCatchUps??new();
  if(catchups.Select(c=>c.id).Distinct().Count()!=catchups.Count)throw new Exception("补收计划ID重复");
  foreach(var c in catchups){
   if(string.IsNullOrWhiteSpace(c.id)||c.stepIds.Length==0||c.stepIds.Distinct().Count()!=c.stepIds.Length||c.stepIds.Any(id=>!steps.Any(s=>s.id==id))||!l.modules.Any(m=>m.id==c.afterModuleId)||c.startMapPrefixes.Length==0||c.startMapPrefixes.Any(x=>x is not ("m60_" or "m61_"))||c.visitMaps.Length==0||c.startMaps is {Length:0}||c.startMaps!=null&&(c.startMaps.Distinct().Count()!=c.startMaps.Length||c.startMaps.Any(x=>string.IsNullOrWhiteSpace(x)||!c.startMapPrefixes.Any(prefix=>x.StartsWith(prefix,StringComparison.Ordinal)))))throw new Exception("野外补收计划引用无效："+c.id);
   foreach(var profile in l.guides.Where(g=>g.modules.Contains(c.afterModuleId)))if(c.stepIds.Any(id=>!l.modules.Any(m=>profile.modules.Contains(m.id)&&m.steps.Any(s=>s.id==id))))throw new Exception("补收目标不属于当前攻略："+c.id);
  }
  foreach(var m in l.modules)foreach(var insertion in m.collectionInsertions??new()){
   if(insertion.whenPassing is {} near && (near.min is not {Length:3} || near.max is not {Length:3} || !near.min.Zip(near.max,(a,b)=>float.IsFinite(a)&&float.IsFinite(b)&&a<=b).All(x=>x) || string.IsNullOrWhiteSpace(near.map) || string.IsNullOrWhiteSpace(near.sourceId) || (near.completedByFlags?.Length??0)!=0))throw new Exception("顺路收集缺少有效位置范围："+m.id);
   if(!m.steps.Any(s=>s.id==insertion.beforeStepId)||insertion.stepIds.Length==0||insertion.stepIds.Distinct().Count()!=insertion.stepIds.Length||insertion.stepIds.Any(id=>id==insertion.beforeStepId||!steps.Any(s=>s.id==id)))throw new Exception("收集顺序修正引用无效："+m.id);
   foreach(var g in l.guides.Where(g=>g.modules.Contains(m.id)))foreach(var id in insertion.stepIds){var source=l.modules.Single(x=>x.steps.Any(s=>s.id==id));var si=Array.IndexOf(g.modules,source.id);var mi=Array.IndexOf(g.modules,m.id);if(si<0||insertion.whenPassing==null&&(si>mi||si==mi&&m.steps.FindIndex(s=>s.id==id)>=m.steps.FindIndex(s=>s.id==insertion.beforeStepId)))throw new Exception("收集顺序修正必须指向已提前的目标："+id);}
  }
  var choiceGroups=l.choices??new();if(choiceGroups.Select(c=>c.id).Distinct().Count()!=choiceGroups.Count)throw new Exception("重复的剧情分支选择ID");
  foreach(var c in choiceGroups){
   if(string.IsNullOrWhiteSpace(c.id)||string.IsNullOrWhiteSpace(c.title)||c.warning==null||c.options==null||c.options.Count<2||c.options.Select(o=>o.id).Distinct().Count()!=c.options.Count||c.options.Select(o=>o.decidedByFlag).Distinct().Count()!=c.options.Count||c.options.Any(o=>string.IsNullOrWhiteSpace(o.id)||string.IsNullOrWhiteSpace(o.title)||o.summary==null||!uint.TryParse(o.decidedByFlag,out _)||(o.decidedByAnyFlags!=null&&(o.decidedByAnyFlags.Length==0||o.decidedByAnyFlags.Any(f=>!uint.TryParse(f,out _))))))throw new Exception("剧情分支选择格式错误："+c.id);
   if(c.minClearCount is int minCc&&(minCc<1||string.IsNullOrWhiteSpace(c.defaultOptionBelowMinClearCount)||c.options.All(o=>o.id!=c.defaultOptionBelowMinClearCount)))throw new Exception("剧情分支多周目配置错误："+c.id);
  }
  foreach(var s in steps.Where(s=>s.choice!=null))if(choiceGroups.FirstOrDefault(c=>c.id==s.choice!.group) is not {} g||g.options.All(o=>o.id!=s.choice!.option))throw new Exception("步骤引用了未知的剧情分支选项："+s.id);
  foreach(var g in l.guides)if(g.modules.Length==0||g.modules.Any(id=>l.modules.All(m=>m.id!=id)))throw new Exception("攻略引用了未知模块");
  foreach(var m in l.modules)foreach(var id in m.catchUpBefore??Array.Empty<string>()){
   if(id==m.id||l.modules.All(x=>x.id!=id))throw new Exception("补充回访引用无效："+m.id);
   var child=l.modules.Single(x=>x.id==id);
   if(child.catchUpBefore is {Length:>0}&&(child.catchUpOutsideMaps is not {Length:>0}||child.catchUpBefore.Any(entry=>Array.IndexOf(m.catchUpBefore!,entry)<0||Array.IndexOf(m.catchUpBefore!,entry)>=Array.IndexOf(m.catchUpBefore!,id))))throw new Exception("补充回访必须先列出入口访问："+m.id);
   foreach(var g in l.guides.Where(g=>g.modules.Contains(m.id)))if(Array.IndexOf(g.modules,id)<0||Array.IndexOf(g.modules,id)>=Array.IndexOf(g.modules,m.id))throw new Exception("补充回访必须指向已经过的章节："+m.id);
  }
  foreach(var s in steps){
   if(s.status is not ("ready" or "draft"))throw new Exception("步骤状态缺失或未知（仅允许 ready/draft）："+s.id);
   if(s.status=="ready"&&s.plan!=null)PlanQuality.RequireAction(s.plan);
   if(s.status=="ready"&&(!s.detectorReady||!s.locationVerified||s.plan==null||s.plan.mode=="manual"||s.sources.Length==0))throw new Exception("未准备好的步骤不能发布："+s.id);
   if(s.requires.Concat(s.storyRequires??Array.Empty<string>()).Concat(s.irreversibleCheckpoint?.affectedSteps??Array.Empty<string>()).Any(id=>steps.All(p=>p.id!=id)||id==s.id))throw new Exception("无效步骤依赖："+s.id);
  }
  var visiting=new HashSet<string>();var seen=new HashSet<string>();
  void Visit(GuideStep s){if(seen.Contains(s.id))return;if(!visiting.Add(s.id))throw new Exception("攻略依赖成环");foreach(var id in s.requires.Concat(s.storyRequires??Array.Empty<string>()).Concat(s.irreversibleCheckpoint?.affectedSteps??Array.Empty<string>()))Visit(steps.Single(x=>x.id==id));visiting.Remove(s.id);seen.Add(s.id);}
  foreach(var s in steps)Visit(s);
  // A guard may only be waived for dispatch when the step's own declared requires chain provably sets it: every unlocking step lies in
  // that chain and has a real completion flag. A same-flag step elsewhere, an instruction-only step or an unexplained guard is rejected.
  foreach(var s in steps.Where(s=>s.guardUnlocks is {Length:>0})){
   var chain=new HashSet<string>();var open=new Stack<string>(s.requires);while(open.TryPop(out var id))if(chain.Add(id))foreach(var child in steps.Single(x=>x.id==id).requires)open.Push(child);
   if(s.guardUnlocks!.Select(u=>u.flag).Distinct().Count()!=s.guardUnlocks!.Length)throw new Exception("可用条件解锁重复："+s.id);
   foreach(var u in s.guardUnlocks){
    if(!(s.unavailableUnless??Array.Empty<string>()).Contains(u.flag)||u.bySteps.Length==0||string.IsNullOrWhiteSpace(u.evidence))throw new Exception("可用条件解锁定义不完整："+s.id);
    foreach(var id in u.bySteps){var by=chain.Contains(id)?steps.Single(x=>x.id==id):null;if(by==null||!PublishedDefinition(by)||by.instructionOnly||by.plan?.mode is not ("flag_true" or "all_flags_true"))throw new Exception("可用条件解锁步骤不是本步前置链上的真实完成目标："+s.id+" <- "+id);}
   }
  }
 }
 public void Select(string guideId,string? map=null){var p=Library.guides.Single(x=>x.id==guideId);var module=p.modules.Contains(progress.moduleId)?progress.moduleId:p.modules.First();var keptStep=module==progress.moduleId&&Library.modules.Single(m=>m.id==module).steps.Any(s=>s.id==progress.preferredStep)?progress.preferredStep:null;progress=new(p.id,module,progress.slot,keptStep,progress.pendingReviews,storyAcknowledgements:progress.storyAcknowledgements,manualSkips:progress.manualSkips,observedArrivals:progress.observedArrivals,choices:progress.choices,clearCount:progress.clearCount,disabledCategories:progress.disabledCategories,releasedRevisits:progress.releasedRevisits,moduleConfirmedDone:module==progress.moduleId?progress.moduleConfirmedDone:null);initialized=true;Reset();Save();}
 public void SelectModule(string id){
  if(!Profile.modules.Contains(id))throw new Exception("章节不属于所选攻略");
  var destination=Library.modules.Single(m=>m.id==id);var origin=Module.id;var originStep=progress.preferredStep;
  bool detour=destination.temporaryRevisit&&id!=origin;
  progress=progress with{moduleId=id,preferredStep=null,activeCollectionCatchUp=null,returnAfterStep=null,returnToModule=detour?(progress.returnToModule??origin):null,returnToStep=detour?(progress.returnToStep??originStep):null,deferredVisitModules=progress.deferredVisitModules?.Where(m=>m!=id).ToList(),moduleConfirmedDone=id==origin?progress.moduleConfirmedDone:null};initialized=true;Reset();Save();
 }
 public void Initialize(int? slot,string map,string? legacyTarget){
  if(slot is not int current||current<0||current>9)return;
  if(initialized&&progress.slot==slot)return;
  var switched=progress.slot!=slot;
  if(switched){
   revisitHold.Clear();sessionConfirmedCompleted.Clear();sessionOverrideStepId=null;freshCharSamples=0;
   if(progress.slot is int prior){slotProgress[prior]=progress;Save();}
   if(slotProgress.TryGetValue(current,out var own))progress=own;
   else{var profile=Library.guides.Single(p=>p.id==Library.defaultGuideId);progress=new(profile.id,profile.modules[0],current,null);ApplyDefaultDisabledIfUnset();}
   RebuildCategoryProtection();
  }
  if(!switched&&progress.preferredStep==null&&legacyTarget!=null){var match=Module.steps.FirstOrDefault(x=>x.plan?.target==legacyTarget);if(match!=null)progress=progress with{preferredStep=match.id};}
  initialized=true;ResetDetectedSession();NewlyCompleted.Clear();Save();
 }
 public bool ResetCurrentSlot(int? clearCountOverride=null,string? guideIdOverride=null){
  if(progress.slot is not int current)return false;
  if(file!=null)File.WriteAllText(file+".reset-"+DateTime.UtcNow.ToString("yyyyMMddHHmmssfff")+".json",JsonSerializer.Serialize(progress));
  DoorTopology.ClearSlot(current);
  revisitHold.Clear();sessionOverrideStepId=null;
  var targetProfile=guideIdOverride!=null?Library.guides.Single(g=>g.id==guideIdOverride):Profile;
  progress=new(targetProfile.id,targetProfile.modules[0],current,null,clearCount:clearCountOverride??progress.clearCount,disabledCategories:progress.disabledCategories);RebuildCategoryProtection();initialized=true;ResetDetectedSession();NewlyCompleted.Clear();Save();return true;
 }
 GuideProfile? RecommendedNgPlusGuide(int clearCount)=>Profile.id==Library.defaultGuideId?Library.guides.FirstOrDefault(g=>g.minClearCount is int min&&clearCount>=min):null;
 // Ticket 20261122-205444-0c81779b, 20261122-224909-bd5c8a60 & 20261122-234534-5a4043ee:
 // automatically reset slot progress when clearCount increases (new NG+ journey), and always align the default/NG+ guide
 // with the character's live clearCount so NG+2+ characters never need to select the NG+ guide manually.
 public bool SyncPlaythrough(int? observedClearCount,out int? previousClearCount)=>SyncPlaythrough(observedClearCount,out previousClearCount,out _);
 public bool SyncPlaythrough(int? observedClearCount,out int? previousClearCount,out bool guideAutoSwitched){
  previousClearCount=progress.clearCount;guideAutoSwitched=false;
  if(!initialized||progress.slot is null||observedClearCount is not int cc||cc<0||cc>9999)return false;
  if(progress.clearCount is int priorCc&&cc>priorCc){
   var ngGuide=RecommendedNgPlusGuide(cc);
   guideAutoSwitched=ngGuide!=null&&ngGuide.id!=Profile.id;
   ResetCurrentSlot(cc,ngGuide?.id);
   return true;
  }
  GuideProfile? targetGuide=null;
  if(cc>=1&&Profile.id==Library.defaultGuideId)targetGuide=RecommendedNgPlusGuide(cc);
  else if(Profile.minClearCount is int min&&cc<min)targetGuide=Library.guides.Single(g=>g.id==Library.defaultGuideId);
  if(targetGuide!=null&&targetGuide.id!=Profile.id){
   var targetMod=targetGuide.modules.Contains(progress.moduleId)?progress.moduleId:progress.moduleId=="preparation.lantern"&&targetGuide.modules.Contains("shared.groveside")?"shared.groveside":targetGuide.modules[0];
   var keptStep=targetMod==progress.moduleId&&Library.modules.Single(m=>m.id==targetMod).steps.Any(s=>s.id==progress.preferredStep)?progress.preferredStep:null;
   progress=progress with{guideId=targetGuide.id,moduleId=targetMod,preferredStep=keptStep,clearCount=cc};
   Reset();Save();guideAutoSwitched=true;return false;
  }
  if(progress.clearCount is null){progress=progress with{clearCount=cc};Save();}
  return false;
 }
 int freshCharSamples;
 // Ticket 20261127-213512-320a6bc2: if a save slot previously held a mid-game character and the player deletes/overwrites that slot
 // with a brand-new NG character (clearCount == 0, inside Chapel of Anticipation m10_01_00_00 before picking up Tarnished's Wizened Finger
 // 60210 or arriving at Stranded Graveyard 101), reset the stale slot progress to birth.chapel. Four Belfries return has 60210/101 == true.
 public bool SyncFreshNewGameSlot(JsonElement sample){
  if(!initialized||progress.slot is null||IsRemoteWorld(sample))return false;
  var map=sample.TryGetProperty("map",out var mp)&&mp.ValueKind==JsonValueKind.String?mp.GetString():null;
  int? cc=sample.TryGetProperty("clearCount",out var ccEl)&&ccEl.ValueKind==JsonValueKind.Number&&ccEl.TryGetInt32(out var ccv)?ccv:null;
  bool fingerFalse=sample.TryGetProperty("flags",out var fl)&&fl.ValueKind==JsonValueKind.Object&&fl.TryGetProperty("60210",out var f1)&&f1.ValueKind==JsonValueKind.False;
  bool graveFalse=sample.TryGetProperty("flags",out var fl2)&&fl2.ValueKind==JsonValueKind.Object&&fl2.TryGetProperty("101",out var f2)&&f2.ValueKind==JsonValueKind.False;
  var defaultGuide=Library.guides.Single(g=>g.id==Library.defaultGuideId);
  if(cc==0&&map=="m10_01_00_00"&&fingerFalse&&graveFalse&&(progress.guideId!=defaultGuide.id||progress.moduleId!=defaultGuide.modules[0])){
   if(++freshCharSamples>=3){freshCharSamples=0;return ResetCurrentSlot(0,defaultGuide.id);}
   return false;
  }
  freshCharSamples=0;return false;
 }
 string? NextModuleOf(VisitPlan plan){
  if(!Profile.followProfileOrder)return plan.nextModule;
  var i=ProfileModuleIndex(Module.id);if(i<0)return null;
  for(var j=i+1;j<Profile.modules.Length;j++){var m=modulesById[Profile.modules[j]];if(m.steps.Count==0&&m.catchUpBefore is not {Length:>0})continue;return m.id;}
  return null;
 }
 // 2026-10-15 Yura regression: a pin set while an earlier ordered step was guarded off
 // (e.g. NPC state flag still flipping right after an invasion) must not keep that step
 // skipped once its guard clears. In an ordered visit an earlier dispatchable step wins.
 bool OrderedEarlierPending(GuideStep pinned)=>(Module.orderedCollection||visits.For(Module.id) is {ordered:true})&&Module.steps.Any(s=>s.id==pinned.id)&&Module.steps.TakeWhile(s=>s.id!=pinned.id).Any(s=>PublishedDefinition(s)&&!IsDone(s)&&(!IsUnavailable(s)||GuardUnlockable(s)&&visits.PrerequisiteIds(s.id).Length>0)&&(PrerequisitesMet(s)||visits.PrerequisiteIds(s.id).Length>0)&&GuardsKnown(s)&&stable.ContainsKey(s.id));
 static bool PublishedDefinition(GuideStep s)=>s.status=="ready"&&s.locationVerified&&s.detectorReady&&s.plan!=null;
 IEnumerable<GuideModule> WindowModules(){
  if(visits.For(Module.id) is VisitPlan plan){yield return Module;var nextId=NextModuleOf(plan);if(plan.dispatchReady&&!Module.steps.Any(s=>PublishedDefinition(s)&&!IsDone(s)&&!IsUnavailable(s)&&!PhaseDeferred(s))&&nextId!=null&&ProfileContainsModule(nextId))yield return modulesById[nextId];yield break;}
  var start=ProfileModuleIndex(Module.id);var pendingModules=0;for(var i=start;i<Profile.modules.Length;i++){var m=modulesById[Profile.modules[i]];if(m.steps.Count==0){if(i==start)yield return m;continue;}if(i>start&&pendingModules>0&&(m.isolatedVisit||Module.isolatedVisit))yield break;if(i>start&&!m.steps.Any(PublishedDefinition))yield break;var pending=m.steps.Any(s=>PublishedDefinition(s)&&!IsDone(s)&&!IsUnavailable(s)&&!PhaseDeferred(s));if(i==start||pending)yield return m;if(!m.steps.Any(PublishedDefinition))yield break;if(pending)pendingModules++;if(m.isolatedVisit&&pending)yield break;if(pendingModules>=3)yield break;}}
 IEnumerable<GuideStep> Relevant(){
  var found=new HashSet<string>(StringComparer.Ordinal);
  var pending=new Stack<GuideStep>();
  var modSet=profileModuleSets[progress.guideId];
  foreach(var c in EligibleCollectionCatchUps())foreach(var id in c.stepIds)pending.Push(stepsById[id]);
  if(sessionOverrideStepId is string ovWatchId&&stepsById.TryGetValue(ovWatchId,out var ovWatchStep))pending.Push(ovWatchStep);
  foreach(var s in phasedSteps)pending.Push(s);
  foreach(var m in WindowModules())foreach(var s in m.steps)pending.Push(s);
  foreach(var s in trackedStepsByGuide[progress.guideId])pending.Push(s);
  if(HasVisitPlan){
   foreach(var id in Profile.modules){
    if(id==Module.id)break;
    if(visits.For(id)!=null)foreach(var s in modulesById[id].steps)pending.Push(s);
   }
  }
  if(Module.catchUpBefore is {Length:>0} cb)foreach(var id in cb)if(modSet.Contains(id))foreach(var s in modulesById[id].steps)pending.Push(s);
  if(Module.collectionInsertions is {Count:>0} ins)foreach(var r in ins)foreach(var id in r.stepIds)pending.Push(stepsById[id]);
  while(pending.Count>0){
   var s=pending.Pop();
   if(!found.Add(s.id))continue;
   yield return s;
   foreach(var id in s.requires)pending.Push(stepsById[id]);
   foreach(var id in visits.PrerequisiteIds(s.id))pending.Push(stepsById[id]);
   if(s.storyRequires is {Length:>0} sr)foreach(var id in sr)pending.Push(stepsById[id]);
   if(s.irreversibleCheckpoint?.affectedSteps is {Length:>0} af)foreach(var id in af)pending.Push(stepsById[id]);
  }
 }
 public string[] PendingReviewTitles=>progress.pendingReviews is not {Count:>0}?Array.Empty<string>():progress.pendingReviews.Distinct().Where(ProfileContainsModule).Select(id=>modulesById[id].title).ToArray();
 public string ReturnHint=>progress.returnToModule!=null&&ProfileContainsModule(progress.returnToModule)?"完成当前回访后，恢复："+modulesById[progress.returnToModule].title:"";
 public void ScheduleReturn(string afterStep,string moduleId,string? returnStep=null){if(!Profile.modules.Contains(moduleId)||!Module.steps.Any(s=>s.id==afterStep))throw new Exception("回访计划引用无效");progress=progress with{returnAfterStep=afterStep,returnToModule=moduleId,returnToStep=returnStep};Save();}
 public bool BloodstainViewed=>stable.GetValueOrDefault("story:rogier-bloodstain");
 public bool RogierMargitSummonStuck=>stable.GetValueOrDefault("story:rogier-margit-summon-stuck");
 public static IEnumerable<string> GuardFlags(GuideStep s)=>(s.unavailableIf??Array.Empty<string>()).Concat(s.unavailableUnless??Array.Empty<string>()).Concat(s.phaseFlags??Array.Empty<string>()).Concat(s.phaseAnyFlags??Array.Empty<string>()).Concat(s.revisitWhenFlags??Array.Empty<string>()).Concat((s.unavailableWhenAll??Array.Empty<string>()).Select(x=>x.TrimStart('!')));
 public IEnumerable<string> WatchIds()=>Relevant().Where(x=>x.plan!=null&&x.detectorReady).SelectMany(s=>Flags(s.plan).Concat((s.navigation??Array.Empty<GuideNavigationGrace>()).Select(n=>n.flag)).Concat(NearestGraceAdvice.Flags(s)).Concat(GuardFlags(s))).Concat(Module.id=="stormveil.basement"?new[]{"10000764"}:Array.Empty<string>()).Concat(Module.id=="stormveil.missed-collection"?new[]{"10002164"}:Array.Empty<string>()).Concat(new[]{"60210","101"}).Concat(ChoiceFlags()).Distinct();
 bool ConjunctionUnavailable(GuideStep s)=>s.unavailableWhenAll is {Length:>0}&&s.unavailableWhenAll.All(condition=>stable.TryGetValue("guard:"+condition.TrimStart('!'),out var value)&&value==!condition.StartsWith('!'));
 public bool IsNgPlusExcluded(GuideStep s)=>s.maxClearCount is int maxCc&&progress.clearCount is int curCc&&curCc>maxCc;
 public int CurrentModuleNgPlusSkippedCount=>Module.steps.Count(s=>PublishedDefinition(s)&&!IsDone(s)&&IsNgPlusExcluded(s));
 public (int completed,int total) OverallCycleProgress(){
  var curIdx=ProfileModuleIndex(Module.id);
  var seen=new HashSet<string>(StringComparer.Ordinal);
  int completed=0,total=0;
  var mods=Profile.modules;
  for(int i=0;i<mods.Length;i++){
   var mod=modulesById[mods[i]];
   bool isPast=curIdx>=0&&i<curIdx;
   foreach(var s in mod.steps){
    if(!seen.Add(s.id))continue;
    if(!PublishedDefinition(s))continue;
    if(IsManuallySkipped(s.id)||IsCascadeSkipped(s)||IsCategoryFiltered(s)||IsNgPlusExcluded(s)||ChoiceExcluded(s))continue;
    total++;
    if(IsDetected(s)||(isPast&&!IsUnavailable(s)))completed++;
   }
  }
  if(completed>total)completed=total;
  return (completed,total);
 }
 bool OwnGuardUnavailable(GuideStep s){
  if(s.buildWeaponBaseId!=null&&stable.TryGetValue("build:"+s.id,out var equipped)&&!equipped)return true;
  if(s.unavailableUnless is {Length:>0} uu){for(var i=0;i<uu.Length;i++)if(stable.TryGetValue("guard:"+uu[i],out var available)&&!available)return true;}
  if(s.unavailableIf is {Length:>0} ui){for(var i=0;i<ui.Length;i++)if(stable.GetValueOrDefault("guard:"+ui[i]))return true;}
  return ConjunctionUnavailable(s)||ChoiceExcluded(s)||IsCategoryFiltered(s)||IsNgPlusExcluded(s);
 }
 // ---- story branch choices (StepChoice / GuideChoice) ----
 GuideChoice? ChoiceGroup(string id)=>choicesById.GetValueOrDefault(id);
 internal static IEnumerable<string> OptionFlags(ChoiceOption o)=>(o.decidedByAnyFlags is {Length:>0}?o.decidedByAnyFlags:new[]{o.decidedByFlag}).Where(f=>!string.IsNullOrWhiteSpace(f)).Distinct();
 IEnumerable<string> ChoiceFlags()=>allChoiceFlags;
 public bool IsChoiceInteractive(GuideChoice g)=>g.minClearCount is not int minCc||(progress.clearCount??0)>=minCc;
 public bool IsChoiceInteractive(string group)=>ChoiceGroup(group) is {} g&&IsChoiceInteractive(g);
 public bool ChoiceFlagsKnown(string group)=>ChoiceGroup(group)?.options.All(o=>OptionFlags(o).All(f=>stable.ContainsKey("guard:"+f)))??true;
 // The option the game itself has already fixed (its result flag is stably on); null while none is.
 public string? ChoiceDecidedByFlag(string group)=>ChoiceGroup(group)?.options.FirstOrDefault(o=>OptionFlags(o).Any(f=>stable.GetValueOrDefault("guard:"+f)))?.id;
 public string? SavedChoice(string group)=>progress.choices is {} saved&&saved.TryGetValue(group,out var o)&&(ChoiceGroup(group)?.options.Any(x=>x.id==o)??false)?o:null;
 // Flag first, then NG0 default if below minClearCount, then the player's saved choice; null = undecided.
 public string? ChosenOption(string group){
  if(ChoiceDecidedByFlag(group) is string byFlag)return byFlag;
  if(ChoiceGroup(group) is {} g&&!IsChoiceInteractive(g)&&!string.IsNullOrWhiteSpace(g.defaultOptionBelowMinClearCount))return g.defaultOptionBelowMinClearCount;
  return SavedChoice(group);
 }
 // A step of the branch that was not taken is unavailable: not dispatched, not a wall, not complete.
 bool ChoiceExcluded(GuideStep s)=>s.choice is {} c&&ChosenOption(c.group) is string o&&o!=c.option;
 public GuideChoice[] Choices=>(Library.choices??new()).ToArray();
 public GuideChoice? PendingChoice{get;private set;}
 public bool Choose(string group,string option,int expectedSlot){
  if(!initialized||progress.slot!=expectedSlot||ChoiceGroup(group) is not {} g||!IsChoiceInteractive(g)||!g.options.Any(o=>o.id==option)||!ChoiceFlagsKnown(group)||ChoiceDecidedByFlag(group)!=null)return false;
  progress=progress with{choices=new Dictionary<string,string>(progress.choices??new()){[group]=option},preferredStep=null};Save();return true;
 }
 public bool ClearChoice(string group,int expectedSlot){
  if(progress.slot!=expectedSlot||!(progress.choices?.ContainsKey(group)??false)||!ChoiceFlagsKnown(group)||ChoiceDecidedByFlag(group)!=null)return false;
  var kept=new Dictionary<string,string>(progress.choices!);kept.Remove(group);progress=progress with{choices=kept,preferredStep=null};Save();return true;
 }
 public bool IsUnavailable(GuideStep s){
  if(IsDone(s))return false;
  if(OwnGuardUnavailable(s))return true;
  for(var i=0;i<s.requires.Length;i++){var r=stepsById[s.requires[i]];if(IsUnavailable(r)&&!GuardUnlockable(r))return true;}
  return false;
 }
 // A declared guard-unlock path remains recoverable after its prerequisites are detected: the native transition may still await a
 // refresh. This only preserves the parent's resolver path; the guarded goal itself stays unavailable. Resolve checks unknown flags,
 // phase, actual completion, equipment and irreversible protection before dispatch, and never turns a manual skip into completion.
 bool GuardUnlockable(GuideStep s){
  if(IsDetected(s)||s.guardUnlocks is not {Length:>0}||s.buildWeaponBaseId!=null&&stable.TryGetValue("build:"+s.id,out var equipped)&&!equipped||(s.unavailableIf??Array.Empty<string>()).Any(id=>stable.GetValueOrDefault("guard:"+id))||ConjunctionUnavailable(s))return false;
  var closed=(s.unavailableUnless??Array.Empty<string>()).Where(id=>stable.TryGetValue("guard:"+id,out var available)&&!available).ToArray();
  return closed.Length>0&&closed.All(id=>s.guardUnlocks.Any(u=>u.flag==id))
   &&s.requires.All(id=>{var r=stepsById[id];return !IsUnavailable(r)||GuardUnlockable(r);});
 }
 bool AwaitingGuardRefresh(GuideStep s)=>GuardUnlockable(s)&&GuardsKnown(s)&&PhaseKnown(s)&&PhaseActive(s)&&s.guardUnlocks!.SelectMany(u=>u.bySteps).All(id=>IsDetected(stepsById[id]));
 bool GuardsKnown(GuideStep s){
  if(s.buildWeaponBaseId!=null&&!stable.ContainsKey("build:"+s.id))return false;
  if(s.unavailableUnless is {Length:>0} uu){for(var i=0;i<uu.Length;i++)if(!stable.ContainsKey("guard:"+uu[i]))return false;}
  if(s.unavailableIf is {Length:>0} ui){for(var i=0;i<ui.Length;i++)if(!stable.ContainsKey("guard:"+ui[i]))return false;}
  if(s.unavailableWhenAll is {Length:>0} uw){for(var i=0;i<uw.Length;i++)if(!stable.ContainsKey("guard:"+uw[i].TrimStart('!')))return false;}
  return true;
 }
  public GuideStep[] Unavailable=>Module.steps.Where(s=>IsUnavailable(s)&&!IsCategoryFiltered(s)&&!IsNgPlusExcluded(s)).ToArray();
  /// <summary>
  /// R234 (Ticket 2bb3104e): Returns active step followed by upcoming pending steps from the current module
  /// and rolling into the next module in the active profile so cross-map dungeon prefetch warms up early.
  /// </summary>
  public GuideStep[] UpcomingPrefetchSteps(GuideStep? active,int maxCount=5){
   var list=new List<GuideStep>(maxCount);
   var seen=new HashSet<string>(StringComparer.Ordinal);
   // R235 (Ticket efe11772): Always keep the active step at index 0 even if instructionOnly==true
   // (e.g. story.godrick.roderika-at-roundtable resolves its live 3D target via RoderikaRoundtableApproach).
   if(active!=null&&maxCount>0&&seen.Add(active.id))list.Add(active);
   void AddStep(GuideStep? s){if(s==null||s.instructionOnly||list.Count>=maxCount||!seen.Add(s.id))return;list.Add(s);}
   foreach(var s in Module.steps){if(list.Count>=maxCount)break;if(PublishedDefinition(s)&&!IsDone(s)&&!IsUnavailable(s)&&!PhaseDeferred(s))AddStep(s);}
   if(list.Count<maxCount){
    var idx=ProfileModuleIndex(Module.id);
    if(idx>=0){
     for(var i=idx+1;i<Profile.modules.Length&&list.Count<maxCount;i++){
      if(!modulesById.TryGetValue(Profile.modules[i],out var nextMod))continue;
      foreach(var s in nextMod.steps){if(list.Count>=maxCount)break;if(PublishedDefinition(s)&&!IsDone(s)&&!IsUnavailable(s)&&!PhaseDeferred(s))AddStep(s);}
     }
    }
   }
   return list.ToArray();
  }
 public static string[] Flags(GoalPlan? p)=>p?.mode==ShopStock.Mode?ShopStock.Flags(p.target):p?.mode=="region_arrival"?ArrivalRegions.Flags(p.target):p?.mode is "geometry_true" or "all_geometry_true"?p.target.Split(',').Select(id=>"geo|"+id).ToArray():p?.mode is "flag_true" or "flag_false" or "all_flags_true" or "any_flags_true"?p.target.Split(',',StringSplitOptions.TrimEntries|StringSplitOptions.RemoveEmptyEntries):Array.Empty<string>();
 public void Reset(){samples.Clear();stable.Clear();lastSample=default;readSince=default;readModule=null;sectionSeen.Clear();}
 DateTimeOffset readSince;
 // Claude 2026-10-30 (ticket 20261030-203221): the 20 s settle window also restarts when the guide enters another section.
 string? readModule;DateTimeOffset moduleSince;readonly Dictionary<string,DateTimeOffset> sectionSeen=new();
 // Claude 2026-10-27 (user 22:0x '前者，减少回头路，其他类似情况也是如此处理，比如拿到绘画，不可能跳过当前场景直接去绘画地点，需要统筹安排'):
 // a revisit that becomes due (a grape for Hyetta, a painting reward, a prepared boss) no longer cuts in at once. It waits until the
 // section the player was working in when it became due has no available goal left, then comes next. The hold is per step and
 // per character slot; Reset() (sample gaps) keeps it.
 bool SectionBusy(GuideModule m)=>m.steps.Any(s=>PublishedDefinition(s)&&!IsDone(s)&&!IsUnavailable(s)&&!PhaseDeferred(s)&&PrerequisitesMet(s)&&GuardsKnown(s));
 static string? StepPrimaryMap(GuideStep s){
  if(s.backfill is JsonElement bf&&bf.ValueKind==JsonValueKind.Object&&bf.TryGetProperty("nearestGrace",out var ng)&&ng.ValueKind==JsonValueKind.Object&&ng.TryGetProperty("map",out var mp)&&mp.ValueKind==JsonValueKind.String)return mp.GetString();
  return null;
 }
 bool RevisitHoldReleased(GuideStep s,string? currentMap=null){
  // R219 Ticket 882d6b68: a revisit already released and dispatched before restarting the game/HUD stays released
  // so restarting does not re-hold it behind the later active module (e.g. Blaidd flipping to 粗大兽骨×2).
  if(progress.releasedRevisits?.Contains(s.id)??false){revisitHold[s.id]="";return true;}
  if(s.immediateOnSameMap&&!string.IsNullOrEmpty(currentMap)){
   var stepMap=StepPrimaryMap(s);
   var ownerMapMatch=string.IsNullOrEmpty(stepMap)&&(stepOwnerById.TryGetValue(s.id,out var ownerM)&&ownerM.maps.Contains(currentMap));
   if((!string.IsNullOrEmpty(stepMap)&&stepMap==currentMap)||ownerMapMatch){revisitHold[s.id]="";return true;}
  }
  // Ticket 20261126-175414-f8929393 & 20261130-125157-e38a7a57: follow-up steps in a multi-step revisit chain
  // (e.g. Blaidd -> Iji, or Dung Eater feed -> rune -> relog armor even across a fresh HUD process restart)
  // inherit their prerequisite's revisitHold or release immediately when a sibling revisit prerequisite is already completed.
  if(!revisitHold.TryGetValue(s.id,out var mid)){
   var inh=s.requires.Select(r=>revisitHold.GetValueOrDefault(r)).FirstOrDefault(m=>m!=null);
   if(inh==null&&s.requires.Any(r=>progress.releasedRevisits?.Contains(r)??false))inh="";
   if(inh==null){
    if(stepOwnerById.TryGetValue(s.id,out var owner)&&s.requires.Any(r=>owner.steps.Any(p=>p.id==r&&(p.phaseFlags is {Length:>0}||p.phaseAnyFlags is {Length:>0}||p.revisitWhenFlags is {Length:>0})&&IsDetected(p))))inh="";
   }
   revisitHold[s.id]=mid=inh??Module.id;
  }
  var m=modulesById.GetValueOrDefault(mid);
  return m==null||!SectionBusy(m)||Module.id!=mid;   // the section is collected, or the guide has already left it: no endless hold
 }
 bool PhaseActive(GuideStep step){
  if(step.phaseFlags is {Length:>0} pf){for(var i=0;i<pf.Length;i++)if(!stable.GetValueOrDefault("guard:"+pf[i]))return false;}
  if(step.phaseAnyFlags is {Length:>0} paf){var any=false;for(var i=0;i<paf.Length;i++)if(stable.GetValueOrDefault("guard:"+paf[i])){any=true;break;}if(!any)return false;}
  return true;
 }
 bool PhaseKnown(GuideStep step){
  if(step.phaseFlags is {Length:>0} pf){for(var i=0;i<pf.Length;i++)if(!stable.ContainsKey("guard:"+pf[i]))return false;}
  if(step.phaseAnyFlags is {Length:>0} paf){for(var i=0;i<paf.Length;i++)if(!stable.ContainsKey("guard:"+paf[i]))return false;}
  return true;
 }
 bool PhaseDeferred(GuideStep step)=>PhaseKnown(step)&&!PhaseActive(step);
 bool IsDetected(GuideStep step)=>stable.TryGetValue(step.id,out var v)&&v&&PhaseActive(step);
 // Ticket ext-20261214-000101-b073c313: manually skipping a prerequisite cascades to downstream `requires` dependents
 // without marking them detected or satisfying PrerequisitesMet/guardUnlocks/irreversibleCheckpoint; Undo restores the chain.
 bool IsCascadeSkipped(GuideStep step){
  if(IsDetected(step)||IsManuallySkipped(step.id)||progress.manualSkips is not {Count:>0})return false;
  if(step.guardUnlocks is {Length:>0}||visits.PrerequisiteIds(step.id).Length>0)return false;
  var seen=new HashSet<string>();
  bool HasSkippedReq(GuideStep cur){
   if(cur.guardUnlocks is {Length:>0}||visits.PrerequisiteIds(cur.id).Length>0)return false;
   for(var i=0;i<cur.requires.Length;i++){
    var rid=cur.requires[i];if(!seen.Add(rid))continue;
    var r=stepsById[rid];if(IsDetected(r))continue;
    if(IsManuallySkipped(r.id)||HasSkippedReq(r))return true;
   }
   return false;
  }
  return HasSkippedReq(step);
 }
 bool IsDone(GuideStep step)=>IsDetected(step)||IsManuallySkipped(step.id)||IsCascadeSkipped(step);
 // A known unavailable phase deliberately has no completion sample. It is
 // deferred, not unread and not completed; keep its guards watched for revisit.
 bool VisitResolved(GuideStep s)=>PublishedDefinition(s)&&GuardsKnown(s)&&(IsUnavailable(s)||PhaseDeferred(s)||(stable.ContainsKey(s.id)&&IsDone(s)));
 public GuideStep[] CascadeDependents(string stepId){
  if(!stepsById.TryGetValue(stepId,out var root)||IsDetected(root))return Array.Empty<GuideStep>();
  var found=new List<GuideStep>();var visited=new HashSet<string>{stepId};
  var q=new Queue<string>();q.Enqueue(stepId);
  while(q.Count>0){
   var cur=q.Dequeue();
   foreach(var s in stepsById.Values){
    if(!PublishedDefinition(s)||IsDetected(s)||IsManuallySkipped(s.id)||visited.Contains(s.id))continue;
    if(s.guardUnlocks is {Length:>0}||visits.PrerequisiteIds(s.id).Length>0)continue;
    if(s.requires.Contains(cur)){visited.Add(s.id);found.Add(s);q.Enqueue(s.id);}
   }
  }
  return found.ToArray();
 }
 public GuideStep[] ManualSkipped=>progress.manualSkips is not {Count:>0}?Array.Empty<GuideStep>():progress.manualSkips.Where(stepsById.ContainsKey).Select(id=>stepsById[id]).ToArray();
 public bool SkipManually(string id,int expectedSlot){
  if(!initialized||progress.slot!=expectedSlot||DateTimeOffset.UtcNow-lastSample>TimeSpan.FromSeconds(3))return false;
  if(!stepsById.TryGetValue(id,out var step)||!PublishedDefinition(step)||IsDone(step)||!PrerequisitesMet(step))return false;
  progress=progress with{manualSkips=(progress.manualSkips??new()).Append(id).Distinct().ToList(),preferredStep=progress.preferredStep==id?null:progress.preferredStep};Save();return true;
 }
 public bool UndoManualSkip(string id,int expectedSlot){
  if(progress.slot!=expectedSlot||!(progress.manualSkips?.Contains(id)??false))return false;
  var owner=stepOwnerById[id];
  progress=progress with{manualSkips=progress.manualSkips!.Where(s=>s!=id).ToList()};
  var ownerIdx=ProfileModuleIndex(owner.id);
  var currentIdx=ProfileModuleIndex(progress.moduleId);
  if(ownerIdx>=0&&(currentIdx<0||ownerIdx<=currentIdx))progress=progress with{moduleId=owner.id,preferredStep=id};
  Reset();Save();return true;
 }
 public bool PrerequisitesMet(GuideStep step){
  if(step.irreversibleCheckpoint!=null&&!IrreversibleChecks.Cleared(step.irreversibleCheckpoint,id=>IsDetected(stepsById[id])))return false;
  for(var i=0;i<step.requires.Length;i++)if(!IsDetected(stepsById[step.requires[i]]))return false;
  var vPrereqs=visits.PrerequisiteIds(step.id);
  for(var i=0;i<vPrereqs.Length;i++)if(!IsDetected(stepsById[vPrereqs[i]]))return false;
  if(step.storyRequires is {Length:>0} sr){for(var i=0;i<sr.Length;i++){var s=stepsById[sr[i]];if(!IsDone(s)&&!IsUnavailable(s))return false;}}
  return true;
 }
 public GuideStep[] CollectionVisitSteps(GuideStep step)=>step.collectionVisit==null?new[]{step}:new[]{step}.Concat(Library.modules.Where(m=>ProfileContainsModule(m.id)).SelectMany(m=>m.steps).Where(s=>s.id!=step.id&&s.collectionVisit==step.collectionVisit&&PublishedDefinition(s)).OrderBy(IsDetected)).ToArray();
 public string PrerequisiteNames(GuideStep step)=>string.Join("、",step.requires.Concat(visits.PrerequisiteIds(step.id)).Concat(step.storyRequires??Array.Empty<string>()).Concat(step.irreversibleCheckpoint?.affectedSteps??Array.Empty<string>()).Distinct().Select(id=>stepsById[id].title))+(step.irreversibleCheckpoint is {coverageComplete:false}?"；不可逆操作的受影响清单尚未核对完整":"");
 // Visit execution dependencies reuse the global atomic goal definitions. The
 // interrupted goal stays pinned in its original module; no completion or
 // chapter position is manufactured when dispatching a prerequisite.
 FixedDecision? ExecutionPrerequisiteDecision(GuideStep[] pending,JsonElement snapshot,int done){
  var ordered=Module.orderedCollection||visits.For(Module.id)?.ordered==true;
  bool Retain(GuideStep s)=>!IsUnavailable(s)||GuardUnlockable(s)&&visits.PrerequisiteIds(s.id).Length>0;
  var parent=ordered?Module.steps.FirstOrDefault(s=>PublishedDefinition(s)&&!IsDone(s)&&Retain(s)&&!(PhaseDeferred(s)&&visits.PrerequisiteIds(s.id).Length==0)):
   pending.FirstOrDefault(s=>s.id==progress.preferredStep&&Retain(s))??pending.FirstOrDefault(s=>PublishedDefinition(s)&&Retain(s)&&!(PhaseDeferred(s)&&visits.PrerequisiteIds(s.id).Length==0));
  if(parent==null||visits.PrerequisiteIds(parent.id).Length==0||IsDone(parent)||!Retain(parent))return null;
  if(parent.choice is {} pc&&ChoiceGroup(pc.group) is {} pg&&IsChoiceInteractive(pg)){
   if(!ChoiceFlagsKnown(pc.group))return new("waiting",null,done,Module.steps.Count,0,new(){parent},"正在读取“"+pg.title+"”的真实状态");
   if(ChosenOption(pc.group)==null)return new("choice_pending",null,done,Module.steps.Count,1,new(){parent},"请先选择："+pg.title);
  }
  var all=stepsById;var chain=new HashSet<string>();
  FixedDecision Block(string kind,string detail,List<GuideStep>? retained=null)=>new(kind,null,done,Module.steps.Count,1,retained??new(){parent},detail+"。");
  FixedDecision? Resolve(string id,List<GuideStep> following){
   if(!chain.Add(id))return Block("prerequisites_pending","前置依赖出现循环，停止下发");
   try{
    if(!all.TryGetValue(id,out var step)||!PublishedDefinition(step))return Block("prerequisites_pending","前置目标尚未独立验收："+id);
    if(IsDetected(step))return null;
    if(step.instructionOnly)return Block("prerequisites_pending","前置目标尚未独立验收导航，不自动下发："+id);
    if(!GuardsKnown(step)||!PhaseKnown(step))return Block("waiting","正在读取前置目标“"+step.title+"”的剧情状态");
    if(!PhaseActive(step))return Block("prerequisites_pending","前置目标“"+step.title+"”尚未进入可执行剧情阶段");
    if((IsUnavailable(step)||OwnGuardUnavailable(step))&&!GuardUnlockable(step))return Block("prerequisites_pending","前置目标“"+step.title+"”受当前剧情状态限制");
    if(!stable.ContainsKey(step.id))return Block("waiting","正在读取前置目标“"+step.title+"”的状态");
    foreach(var child in step.requires.Concat(visits.PrerequisiteIds(step.id)).Distinct()){
     var nested=Resolve(child,new[]{step}.Concat(following).ToList());if(nested!=null)return nested;
    }
    if(IsUnavailable(step)||OwnGuardUnavailable(step))return AwaitingGuardRefresh(step)?Block("prerequisites_pending","前置目标“"+step.title+"”的前置条件已满足，请先完成当前区域访问，再换区或重载刷新后返回继续",new[]{step}.Concat(following).DistinctBy(s=>s.id).Take(5).ToList()):Block("prerequisites_pending","前置目标“"+step.title+"”受当前剧情状态限制");
    if(!PrerequisitesMet(step))return Block("prerequisites_pending","前置目标“"+step.title+"”仍有剧情条件待满足");
    if(!EquipmentReadiness.Met(step.equipmentRequirement,snapshot))return Block("equipment_pending","前置目标“"+step.title+"”的装备要求尚未满足");
    if(!IrreversibleChecks.Cleared(step.irreversibleCheckpoint,x=>IsDetected(all[x])))return Block("irreversible_pending","前置目标“"+step.title+"”的不可逆检查尚未通过");
    return new("active",step,done,Module.steps.Count,0,following.DistinctBy(s=>s.id).Take(5).ToList(),"补前置："+visits.PrerequisiteReason(parent.id)+"；完成后恢复“"+parent.title+"”。");
   }finally{chain.Remove(id);}
  }
  foreach(var id in visits.PrerequisiteIds(parent.id)){
   if(!GuardsKnown(parent)||!PhaseKnown(parent))return Block("waiting","正在读取“"+parent.title+"”的剧情状态");
   if(!PhaseActive(parent))return Block("prerequisites_pending","“"+parent.title+"”尚未进入可执行的剧情阶段");
   var result=Resolve(id,new(){parent});if(result!=null)return result;
  }
  if(AwaitingGuardRefresh(parent))return Block("prerequisites_pending","“"+parent.title+"”的前置条件已满足，请先完成当前区域访问，再换区或重载刷新后返回继续");
  return null;
 }
 // Catch-up groups reuse the normal atomic steps. Chapter, pinned goal and
 // completion records are preserved; only the active group is saved per slot.
 IEnumerable<CollectionCatchUp> EligibleCollectionCatchUps()=> (Library.collectionCatchUps??new()).Where(c=>c.id==progress.activeCollectionCatchUp||ProfileModuleIndex(c.afterModuleId) is int ai&&ai>=0&&ProfileModuleIndex(Module.id)>ai);
 FixedDecision? CollectionCatchUpDecision(JsonElement snapshot){
  var map=snapshot.TryGetProperty("map",out var m)&&m.ValueKind==JsonValueKind.String?m.GetString():null;
  if(map==null)return null;
  bool Field(CollectionCatchUp c)=>c.startMapPrefixes.Any(prefix=>map.StartsWith(prefix,StringComparison.Ordinal))&&(c.startMaps==null||c.startMaps.Contains(map));
  var groups=EligibleCollectionCatchUps().ToArray();
  var selected=groups.FirstOrDefault(c=>c.id==progress.activeCollectionCatchUp);
  if(progress.activeCollectionCatchUp!=null&&selected==null){progress=progress with{activeCollectionCatchUp=null};Save();}
  if(selected!=null&&!selected.startMapPrefixes.Any(prefix=>map.StartsWith(prefix,StringComparison.Ordinal))&&!selected.visitMaps.Contains(map))return null;
  var all=stepsById;
  FixedDecision Wait(GuideStep step)=>new("waiting",null,Module.steps.Count(IsDone),Module.steps.Count,0,new(){step},"正在核对补收物品的真实状态，原攻略进度保持不变。");
  foreach(var group in selected!=null?new[]{selected}:groups.Where(Field)){
   if(selected==null&&progress.returnToModule!=null)break;
   var rows=group.stepIds.Select(id=>all[id]).ToArray();
   var unknown=rows.FirstOrDefault(s=>!GuardsKnown(s)||!PhaseKnown(s)||!IsUnavailable(s)&&!PhaseDeferred(s)&&!stable.ContainsKey(s.id));
   if(unknown!=null)return Wait(unknown);
   var next=rows.FirstOrDefault(s=>PublishedDefinition(s)&&!IsDone(s)&&!IsUnavailable(s)&&!PhaseDeferred(s));
   if(next==null){if(selected!=null){progress=progress with{activeCollectionCatchUp=null};Save();}continue;}
   if(!PrerequisitesMet(next)||!EquipmentReadiness.Met(next.equipmentRequirement,snapshot)){
    if(selected!=null)return new("prerequisites_pending",null,Module.steps.Count(IsDone),Module.steps.Count,1,new(){next},"补收前置尚未满足："+PrerequisiteNames(next)+"；保留原攻略进度。");
    continue;
   }
   if(selected==null){progress=progress with{activeCollectionCatchUp=group.id};Save();}
   return new("active",next,Module.steps.Count(IsDone),Module.steps.Count,0,rows.SkipWhile(s=>s.id!=next.id).Skip(1).Where(s=>!IsDone(s)&&!IsUnavailable(s)).Take(5).ToList(),"补收已遗漏的物品；完成后自动接续原目标。仅从指定野外区域开始，不打断地下城收集。");
  }
  return null;
 }
 // Undecided branch: the dispatcher would hand out a step of a choice group that neither the game nor the player has decided.
 // Stop on the choice instead; nothing of either branch is dispatched and no line is drawn until the player chooses.
 public FixedDecision Evaluate(JsonElement snapshot,DateTimeOffset now){
  var d=EvaluateCore(snapshot,now);PendingChoice=null;
  if(d.kind=="choice_pending"&&d.next.FirstOrDefault()?.choice is {} pc&&ChoiceGroup(pc.group) is {} pg&&IsChoiceInteractive(pg)){PendingChoice=pg;return d;}
  if(d.kind=="active"&&d.step!=null)lastDispatchedStep=d.step;
  if(d.kind!="active"||d.step?.choice is not {} c||ChoiceGroup(c.group) is not {} g)return d;
  if(!IsChoiceInteractive(g))return d;
  if(!ChoiceFlagsKnown(c.group))return new("waiting",null,d.completed,d.total,d.unresolved,new(){d.step},"正在读取“"+g.title+"”的真实状态");
  if(ChosenOption(c.group)!=null)return d;
  PendingChoice=g;return new("choice_pending",null,d.completed,d.total,1,new(){d.step},"请先选择："+g.title);
 }
 FixedDecision EvaluateCore(JsonElement snapshot,DateTimeOffset now){
  NewlyCompleted.Clear();
  if(!snapshot.TryGetProperty("at",out var t)||!t.TryGetDateTimeOffset(out var at)||now-at>TimeSpan.FromSeconds(3)||at>now.AddSeconds(1)||at<=lastSample)return new("waiting",null,0,Module.steps.Count,0,new(),"等待新鲜游戏状态");
  if(lastSample!=default&&at-lastSample>TimeSpan.FromSeconds(3))Reset();if(lastSample==default)readSince=at;lastSample=at;
  // Tickets 20261206-103659-66a3eb8a & 20261206-103829-a79ab6ee: while in a remote invasion / red-sign assist world
  // (GameMan+0xbca == 1), CSFD4VirtualMemoryFlag holds the host/invasion world's flags rather than the player's own world.
  // Preserve current active goal & progress without reading host flags, and pause ground navigation until returning home.
  if(IsRemoteWorld(snapshot)){
   var kept=(progress.preferredStep!=null&&stepsById.TryGetValue(progress.preferredStep,out var ps)?ps:null)??lastDispatchedStep;
   return new("remote_world",kept,Module.steps.Count(IsDone),Module.steps.Count,0,new(),"当前处于入侵/协助世界，已暂停导航与旗标判定，返回本世界后自动恢复。");
  }
  if(!snapshot.TryGetProperty("hp",out var hp)||hp.GetInt32()<=0)return new("waiting",null,0,Module.steps.Count,0,new(),"角色死亡或加载中，暂不推进");
  if(SampleFlags.TryGetFlagBool(snapshot,"10000764",out var viewedVal)){var key="story:rogier-bloodstain";var prior=samples.GetValueOrDefault(key);var count=prior.count>0&&prior.value==viewedVal?prior.count+1:1;samples[key]=(viewedVal,count);if(count>=3)stable[key]=viewedVal;}else {stable.Remove("story:rogier-bloodstain");samples.Remove("story:rogier-bloodstain");}
  if(SampleFlags.TryGetFlagBool(snapshot,"10002164",out var summonedVal)){var key="story:rogier-margit-summon-stuck";var prior=samples.GetValueOrDefault(key);var count=prior.count>0&&prior.value==summonedVal?prior.count+1:1;samples[key]=(summonedVal,count);if(count>=3)stable[key]=summonedVal;}else {stable.Remove("story:rogier-margit-summon-stuck");samples.Remove("story:rogier-margit-summon-stuck");}
  var knownBefore=stable.Keys.ToHashSet();var completedBefore=Completed.Select(s=>s.id).ToHashSet();var rollback=false;
  foreach(var id in Relevant().SelectMany(GuardFlags).Concat(ChoiceFlags()).Distinct()){
   var key="guard:"+id;
   if(!SampleFlags.TryGetFlagBool(snapshot,id,out var value)){samples.Remove(key);stable.Remove(key);continue;}
   var old=samples.GetValueOrDefault(key);var count=old.count>0&&old.value==value?old.count+1:1;samples[key]=(value,count);if(count>=3)stable[key]=value;
  }
  foreach(var step in Relevant().Where(s=>s.buildWeaponBaseId!=null)){
   var key="build:"+step.id;var value=EquipmentReadiness.BuildEquipped(step.buildWeaponBaseId!.Value,snapshot);
   if(value==null){samples.Remove(key);stable.Remove(key);continue;}var previous=samples.GetValueOrDefault(key);var count=previous.count>0&&previous.value==value.Value?previous.count+1:1;samples[key]=(value.Value,count);if(count>=3)stable[key]=value.Value;
  }
  var modDoneSet=new HashSet<string>(progress.moduleConfirmedDone??new());
  var modStepIds=Module.steps.Select(x=>x.id).ToHashSet();
  var modDoneDirty=false;
  var crossResetRollbacks=new List<GuideStep>();
  foreach(var s in Relevant().Where(s=>s.plan!=null&&s.detectorReady)){
   if(!PhaseActive(s)){samples.Remove(s.id);stable.Remove(s.id);observedGeometry.Remove(s.id);continue;}
   if(s.plan!.mode=="region_arrival"&&(progress.observedArrivals?.Contains(s.id)??false)){stable[s.id]=true;continue;}
   if(!Acceptance.Known(s.plan!,snapshot)){samples.Remove(s.id);if(observedGeometry.Contains(s.id))stable[s.id]=true;else stable.Remove(s.id);continue;}
   var value=Acceptance.Matches(s.plan!,snapshot);var prior=samples.GetValueOrDefault(s.id);
   var count=prior.count>0&&prior.value==value?prior.count+1:1;samples[s.id]=(value,count);if(count>=3){
    if(!value){
     if(stable.GetValueOrDefault(s.id))rollback=true;
     else if(modStepIds.Contains(s.id)&&(sessionConfirmedCompleted.Contains(s.id)||modDoneSet.Contains(s.id)))crossResetRollbacks.Add(s);
    }
    stable[s.id]=value;
    if(value){
     sessionConfirmedCompleted.Add(s.id);
     if(modStepIds.Contains(s.id)&&modDoneSet.Add(s.id))modDoneDirty=true;
    }
    if(value&&s.plan!.mode=="region_arrival"){progress=progress with{observedArrivals=(progress.observedArrivals??new()).Append(s.id).Distinct().ToList()};Save();}
    if(s.plan!.mode is "geometry_true" or "all_geometry_true"){if(value)observedGeometry.Add(s.id);else observedGeometry.Remove(s.id);}
   }
  }
  // R219 Ticket 560db0db: clear stale preferredStep after >3s death/save-reload Reset() or HUD restart ONLY when
  // a previously confirmed step in Module.steps reverted to false AND is dispatchable (PrerequisitesMet), preserving
  // bbed4ca6 invasion-world protection where host-world story flags drop PrerequisitesMet to false.
  foreach(var rbStep in crossResetRollbacks){
   if(PublishedDefinition(rbStep)&&!IsUnavailable(rbStep)&&!PhaseDeferred(rbStep)&&PrerequisitesMet(rbStep)){
    rollback=true;sessionConfirmedCompleted.Remove(rbStep.id);if(modDoneSet.Remove(rbStep.id))modDoneDirty=true;
   }
  }
  List<string>? prunedRevisits=progress.releasedRevisits;
  bool revisitsDirty=false;
  if(progress.releasedRevisits is {Count:>0}){
   var keptRev=progress.releasedRevisits.Where(id=>stepsById.TryGetValue(id,out var st)&&!IsDone(st)&&!IsUnavailable(st)).ToList();
   if(keptRev.Count!=progress.releasedRevisits.Count){prunedRevisits=keptRev.Count>0?keptRev:null;revisitsDirty=true;}
  }
  List<string>? prunedSkips=progress.manualSkips;
  bool skipsDirty=false;
  string? resurfaceMod=null;string? resurfaceStep=null;
  if(progress.manualSkips is {Count:>0}){
   var guardUnlockSuppliers=stepsById.Values.SelectMany(s=>s.guardUnlocks??Array.Empty<GuardUnlock>()).SelectMany(g=>g.bySteps).ToHashSet();
   var clearedSkips=progress.manualSkips.Where(id=>!guardUnlockSuppliers.Contains(id)&&stepsById.TryGetValue(id,out var st)&&IsDetected(st)&&stepsById.Values.Any(d=>PublishedDefinition(d)&&!IsDone(d)&&d.requires.Contains(id)&&(d.guardUnlocks is not {Length:>0})&&visits.PrerequisiteIds(d.id).Length==0)).ToList();
   if(clearedSkips.Count>0){
    var clearedSet=clearedSkips.ToHashSet();
    prunedSkips=progress.manualSkips.Where(id=>!clearedSet.Contains(id)).ToList();
    skipsDirty=true;
    var curIdx=ProfileModuleIndex(progress.moduleId);
    var bestIdx=curIdx;
    foreach(var s in stepsById.Values){
     if(!PublishedDefinition(s)||IsDone(s)||IsUnavailable(s)||PhaseDeferred(s)||!PrerequisitesMet(s))continue;
     if(!s.requires.Any(clearedSet.Contains))continue;
     var sIdx=ProfileModuleIndex(stepOwnerById[s.id].id);
     if(sIdx>=0&&sIdx<bestIdx){bestIdx=sIdx;resurfaceMod=stepOwnerById[s.id].id;resurfaceStep=s.id;}
    }
   }
  }
  if(rollback||modDoneDirty||revisitsDirty||skipsDirty){
   var nextMod=resurfaceMod??progress.moduleId;
   var nextPref=resurfaceStep??(rollback?null:progress.preferredStep);
   progress=progress with{moduleId=nextMod,preferredStep=nextPref,moduleConfirmedDone=modDoneSet.Count>0?modDoneSet.ToList():null,releasedRevisits=prunedRevisits,manualSkips=prunedSkips};
   Save();
  }
  // Every assignment keeps the pinned goal inside the current module. A pin outside it was saved under an older library in which the
  // goal has since moved to another module (TRI-001: Harp Bow 580320 moved behind the Shaded Castle visit); drop it so the moved goal
  // waits for its new place instead of pre-empting this chapter. Completion records and manual skips are untouched.
  if(progress.preferredStep is string pin&&!modStepIds.Contains(pin)){progress=progress with{preferredStep=null};Save();}
  NewlyCompleted.AddRange(Completed.Where(s=>knownBefore.Contains(s.id)&&!completedBefore.Contains(s.id)));
  if(sessionOverrideStepId is string ovId){
   if(!stepsById.TryGetValue(ovId,out var ovStep)||IsDone(ovStep)||IsUnavailable(ovStep)||!PublishedDefinition(ovStep)){
    sessionOverrideStepId=null;
   }else{
    var ovOwner=stepOwnerById[ovStep.id];
    var ovCross=ovOwner.id!=Module.id;
    var ovNext=Module.steps.Where(s=>s.id!=ovStep.id&&PublishedDefinition(s)&&!IsDone(s)&&!IsUnavailable(s)&&!PhaseDeferred(s)).Take(5).ToList();
    return new("active",ovStep,Module.steps.Count(IsDone),Module.steps.Count,0,ovNext,ovCross?$"临时插队（跨模块：{ovOwner.title}）· 完成后自动回到原目标":"临时插队 · 完成后自动回到原目标");
   }
  }
  var isolatedCollectionBusy=Module.isolatedVisit&&Module.steps.DistinctBy(s=>s.collectionVisit is string cv?"visit:"+cv:"step:"+s.id).SelectMany(CollectionVisitSteps).DistinctBy(s=>s.id).Any(s=>PublishedDefinition(s)&&!IsDetected(s)&&!IsUnavailable(s));
  var localBusy=isolatedCollectionBusy||Module.orderedCollection&&SectionBusy(Module)||visits.For(Module.id) is VisitPlan localVisit&&(Module.steps.Any(s=>PublishedDefinition(s)&&!IsDone(s)&&!IsUnavailable(s)&&PrerequisitesMet(s)&&GuardsKnown(s)&&EquipmentReadiness.Met(s.equipmentRequirement,snapshot)&&IrreversibleChecks.Cleared(s.irreversibleCheckpoint,id=>IsDetected(stepsById[id])))||!VisitPlans.AtExit(localVisit,snapshot));
  var collectionCatchUp=CollectionCatchUpDecision(snapshot);if(collectionCatchUp!=null)return collectionCatchUp;
  var curMap=snapshot.TryGetProperty("map",out var curMapEl)&&curMapEl.ValueKind==JsonValueKind.String?curMapEl.GetString():null;
  var revisit=phasedSteps.FirstOrDefault(s=>(!s.deferDuringVisit||!localBusy)&&(s.revisitWhenFlags is not {Length:>0}||s.revisitWhenFlags.All(f=>stable.GetValueOrDefault("guard:"+f)))&&!modStepIds.Contains(s.id)&&PublishedDefinition(s)&&PhaseActive(s)&&stable.ContainsKey(s.id)&&!IsDone(s)&&!IsUnavailable(s)&&PrerequisitesMet(s)&&RevisitHoldReleased(s,curMap));
  if(revisit!=null){
   if(!(progress.releasedRevisits?.Contains(revisit.id)??false)){progress=progress with{releasedRevisits=(progress.releasedRevisits??new()).Append(revisit.id).Distinct().ToList()};Save();}
   var revOwner=stepOwnerById.GetValueOrDefault(revisit.id);var revChain=new HashSet<string>{revisit.id};var revNext=new List<GuideStep>();
   if(revOwner!=null)foreach(var rs in revOwner.steps.SkipWhile(x=>x.id!=revisit.id).Skip(1))if(rs.requires.Any(revChain.Contains)&&PublishedDefinition(rs)&&!IsDone(rs)&&!IsUnavailable(rs)){revChain.Add(rs.id);if(revNext.Count<5)revNext.Add(rs);}
   return new("active",revisit,Module.steps.Count(IsDone),Module.steps.Count,0,revNext,"剧情变化后的回访收集；完成后返回原攻略目标。");
  }
  // Claude 2026-11-03 (ticket 20261103-104153, 紫雨 DLC leftovers): a catch-up into a loose module (no visit plan, e.g. dlc.zy.p02.b) had no
  // exit to wait for, so it never returned: the window walked forward from it and returnToModule/returnAfterStep stayed set for good (stale
  // "完成当前回访后，恢复" hint, later catch-ups blocked). A loose catch-up returns once every published goal of it is done or unavailable.
  var completedReturnVisit=progress.returnAfterStep=="visit:"+Module.id&&(visits.For(Module.id) is VisitPlan returnVisit?VisitPlans.AtExit(returnVisit,snapshot)&&Module.steps.All(s=>VisitResolved(s)):Module.steps.All(s=>!PublishedDefinition(s)||IsDone(s)||IsUnavailable(s)));
  if(progress.returnAfterStep!=null&&progress.returnToModule!=null&&ProfileContainsModule(progress.returnToModule)&&(completedReturnVisit||(stepsById.TryGetValue(progress.returnAfterStep,out var retSt)&&IsDone(retSt)&&PrerequisitesMet(retSt)))){
   var visits=new List<string>(progress.pendingReviews??new());visits.Add(Module.id);
   var deferred=new List<string>(progress.deferredVisitModules??new());if(Module.temporaryRevisit)deferred.Add(Module.id);
   progress=progress with{moduleId=progress.returnToModule,preferredStep=progress.returnToStep,pendingReviews=visits.Distinct().ToList(),returnAfterStep=null,returnToModule=null,returnToStep=null,deferredVisitModules=deferred.Distinct().ToList(),moduleConfirmedDone=null};Reset();Save();
   return new("waiting",null,0,Module.steps.Count,0,new(),"回访已完成，正在恢复原攻略进度");
  }
  // A released extension may lie before a character's current chapter.
  // Enter only explicitly authored catch-up visits with an observed outstanding
  // target, and resume this chapter after the whole visit and its physical exit.
  if(progress.returnToModule==null&&Module.catchUpBefore is {Length:>0}&&(Module.catchUpOutsideMaps is not {Length:>0}||snapshot.TryGetProperty("map",out var catchupMap)&&catchupMap.ValueKind==JsonValueKind.String&&!Module.catchUpOutsideMaps.Contains(catchupMap.GetString()!))){
   var catchup=Module.catchUpBefore.Where(ProfileContainsModule).Select(id=>modulesById[id]).FirstOrDefault(m=>m.steps.Any(s=>PublishedDefinition(s)&&stable.ContainsKey(s.id)&&GuardsKnown(s)&&!IsDone(s)&&!IsUnavailable(s)));
   if(catchup!=null){var origin=Module.id;progress=progress with{moduleId=catchup.id,preferredStep=null,returnAfterStep="visit:"+catchup.id,returnToModule=origin,returnToStep=progress.preferredStep,moduleConfirmedDone=null};Reset();Save();return new("waiting",null,0,Module.steps.Count,0,new(),"接入已确认遗漏的补充区域："+catchup.title+"；清理并离开后自动恢复原流程。");}
  }
  // A streaming boundary can temporarily remove a detector, not the goal.
  // Keep the issued task until actual completion, a verified rollback, or a
  // player selection. Do not replace it with whichever nearby asset loads first.
  // Authored insertion repairs preserve the old pin and real completion data.
  // They are scoped to the reported anchor, not every unfinished older goal.
  foreach(var insertion in Module.collectionInsertions??new()){
   if(insertion.beforeStepId!=progress.preferredStep)continue;
   if(insertion.whenPassing is {} near && !ArrivalRegions.Matches(near,snapshot))continue;
   if(insertion.outsideMaps is {Length:>0}&&snapshot.TryGetProperty("map",out var currentMap)&&insertion.outsideMaps.Contains(currentMap.GetString()!))continue;
   foreach(var id in insertion.stepIds){
    var earlier=stepsById[id];
    if(!PublishedDefinition(earlier)||IsDone(earlier)||IsUnavailable(earlier)||!PrerequisitesMet(earlier))continue;
    if(!stable.ContainsKey(id)||!GuardsKnown(earlier)||!PhaseKnown(earlier))return new("waiting",null,Module.steps.Count(IsDone),Module.steps.Count,0,new(){earlier},"正在读取前面顺路收集项的状态，请稍候。");
    return new("active",earlier,Module.steps.Count(IsDone),Module.steps.Count,0,new(),"先完成本段调整到前面的收集，完成后接续原目标。");
   }
  }
  if(Module.orderedCollection){
   var firstOrdered=Module.steps.FirstOrDefault(s=>PublishedDefinition(s)&&!IsDone(s)&&!IsUnavailable(s)&&!PhaseDeferred(s)&&PrerequisitesMet(s));
   if(firstOrdered!=null&&(!stable.ContainsKey(firstOrdered.id)||!GuardsKnown(firstOrdered)||!PhaseKnown(firstOrdered)))return new("waiting",null,Module.steps.Count(IsDone),Module.steps.Count,0,new(){firstOrdered},"正在核对前面的收集项，确认后按顺序接续。");
  }
  var pinned=progress.preferredStep!=null&&stepsById.TryGetValue(progress.preferredStep,out var pinnedStep)?pinnedStep:null;
  if(pinned!=null&&PublishedDefinition(pinned)&&!IsDone(pinned)&&!IsUnavailable(pinned)&&!PhaseDeferred(pinned)&&PrerequisitesMet(pinned)&&EquipmentReadiness.Met(pinned.equipmentRequirement,snapshot)&&!OrderedEarlierPending(pinned)){
   if((pinned.id is "story.blaidd-howl" or "story.finger-snap" or "story.blaidd-first") &&
      (!GuardsKnown(pinned)||!stable.ContainsKey(pinned.id)))
    return new("waiting",null,Module.steps.Count(IsDone),Module.steps.Count,0,new(){pinned},UiI18n.T("正在核对布莱泽的当前阶段与雾林目标。","Checking Blaidd's current quest stage and Mistwood steps."));
   var following=WindowModules().SelectMany(m=>m.steps).SkipWhile(s=>s.id!=pinned.id).Skip(1).Where(s=>PublishedDefinition(s)&&!IsDone(s)&&!IsUnavailable(s)&&!PhaseDeferred(s)).Take(5).ToList();
   return new("active",pinned,Module.steps.Count(IsDone),Module.steps.Count,0,following,stable.ContainsKey(pinned.id)?"保持当前目标，完成后接续":"目标暂未加载，保留原导航等待检测恢复");
  }
  if(visits.For(Module.id) is VisitPlan currentVisit){
   if(!currentVisit.dispatchReady)return new("visit_review_required",null,Module.steps.Count(IsDone),Module.steps.Count,Module.steps.Count(s=>!IsDone(s)),new(),currentVisit.reviewReason+" 已收集记录保留，未核对的路线不冒充可通行。");
   if(!Module.steps.Any(s=>PublishedDefinition(s)&&!IsDone(s)&&!IsUnavailable(s)&&!PhaseDeferred(s))&&!VisitPlans.AtExit(currentVisit,snapshot))return new("visit_return",null,Module.steps.Count(IsDone),Module.steps.Count,0,new(),(currentVisit.exit.mode!="walk_return"?"本段收集完成。"+currentVisit.exit.description:"本段收集完成。徒步返回“"+currentVisit.exit.anchor!.title+"”接续下一段；抵达附近即可，无需休息、传送或再次触碰赐福。")+currentVisit.recovery);
  }
  var done=Module.steps.Count(IsDone);
  // A pre-collected next visit has no pending step to trigger the normal
  // handoff. Advance one observed-complete visit at a time, preserving its
  // exit gate and requiring fresh observations before proceeding farther.
  if(visits.For(Module.id) is {dispatchReady:true} completeVisit&&NextModuleOf(completeVisit) is string completeNextId&&VisitPlans.AtExit(completeVisit,snapshot)&&Module.steps.All(s=>VisitResolved(s))){
   var nextVisit=visits.For(completeNextId);var nextModule=modulesById[completeNextId];
   if(nextVisit?.dispatchReady==true&&ProfileContainsModule(nextModule.id)&&nextModule.steps.Count==0&&nextModule.catchUpBefore is {Length:>0}){
    progress=progress with{moduleId=nextModule.id,preferredStep=null,moduleConfirmedDone=null};Reset();Save();
    return new("waiting",null,0,0,0,new(),"开始核对已安排的补充回访；不会把未完成区域标为完成。");
   }
   if(nextVisit?.dispatchReady==true&&ProfileContainsModule(nextModule.id)&&nextModule.steps.Count>0&&nextModule.steps.All(s=>VisitResolved(s))){
    progress=progress with{moduleId=nextModule.id,preferredStep=null,moduleConfirmedDone=null};Save();
    return new("waiting",null,nextModule.steps.Count(IsDone),nextModule.steps.Count,0,new(),"下一段已按实际标记收集完成，正在接续后续访问。");
   }
   // Claude 2026-10-26 (user: fix the stuck "利耶尼亚｜按遗漏情况接续补充区域"): a complete visit whose exit module has no visit plan (a loose
   // sweep) handed over nothing, so the guide sat at content_pending although later modules still had goals (slot 3: 302 done, 303 pending).
   // Hand over to that module; the loose-module window then scans forward past completed modules. An empty catch-up visit hands over only
   // after every catch-up goal it watches has a settled reading, so an outstanding catch-up is still dispatched first.
   bool CatchUpSettled(){if(Module.catchUpBefore is not {Length:>0})return true;var watched=Relevant().Select(s=>s.id).ToHashSet();return Module.catchUpBefore.Where(ProfileContainsModule).SelectMany(id=>modulesById[id].steps).Where(s=>PublishedDefinition(s)&&watched.Contains(s.id)).All(s=>stable.ContainsKey(s.id)&&GuardsKnown(s));}
   if(nextVisit==null&&ProfileContainsModule(nextModule.id)&&CatchUpSettled()){
    progress=progress with{moduleId=nextModule.id,preferredStep=null,moduleConfirmedDone=null};Save();
    return new("waiting",null,nextModule.steps.Count(IsDone),nextModule.steps.Count,0,new(),"本段已完成，接续后续区域。");
   }
  }
  // When a loose module and every intervening module up to an empty catch-up hub are already resolved,
  // hand over to the catch-up hub directly instead of scanning past it into distant modules whose detectors may still be unread.
  if(visits.For(Module.id)==null&&Module.steps.Count>0&&Module.steps.All(s=>!PublishedDefinition(s)||VisitResolved(s))){
   var curIdx=ProfileModuleIndex(Module.id);
   if(curIdx>=0){
    for(var j=curIdx+1;j<Profile.modules.Length;j++){
     var nextM=modulesById[Profile.modules[j]];
     if(nextM.steps.Count==0&&nextM.catchUpBefore is {Length:>0}){
      progress=progress with{moduleId=nextM.id,preferredStep=null,moduleConfirmedDone=null};Reset();Save();
      return new("waiting",null,0,0,0,new(),"开始核对已安排的补充回访；不会把未完成区域标为完成。");
     }
     if(nextM.steps.Count==0)continue;
     if(!nextM.steps.All(s=>!PublishedDefinition(s)||VisitResolved(s)))break;
    }
   }
  }
  var pending=WindowModules().SelectMany(m=>m.steps).Where(s=>!IsDone(s)).ToArray();
  var injected=ExecutionPrerequisiteDecision(pending,snapshot,done);if(injected!=null)return injected;
  // Claude 2026-10-29 (ticket 20261029-162757; CLAUDE.md 9: 读不全玩家状态时不下发): never issue a new goal from a partly read section. After a
  // load the reader settles flags in batches; twice in one hour slot 3 got a goal from further down 王城 .1b (08:22 the west rampart grace
  // ahead of five pickups, 09:00 the rampart lever ahead of four) because the first goal whose flag had settled was issued and then pinned.
  // Wait until every flag goal of this section has a settled reading, at most 20 s after reading started, so a goal the reader cannot
  // see does not stall the guide. Goals of an inactive phase or unavailable ones do not count; goals with unmet prerequisites do (09:14 the
  // grace a group of goals requires settled after the pickups, and the guide issued a later goal). A kept (pinned) goal is returned
  // above and is not delayed.
  // Claude 2026-10-30 (ticket 20261030-203221 "当前无导航，也没有最近赐福点提示"): the same holds when the guide moves on to another section
  // during play. At 12:27:32Z slot 3 finished outskirts.west-altus-tower-return and the guide entered mountaintops.sweep.76504 at once: the
  // flags of its first two goals (大风帽, 催眠苔药) had not been sampled yet, the heretic-tower seal's flag was already settled (it is watched
  // for its door), so the seal was issued and pinned from the other end of the map, out of planner range and without a grace hint.
  // The settle window therefore also counts from the moment this section became current.
  if(readModule!=Module.id){readModule=Module.id;moduleSince=lastSample;}
  if((lastSample-readSince<TimeSpan.FromSeconds(20)||lastSample-moduleSince<TimeSpan.FromSeconds(20))&&Module.steps.Any(s=>PublishedDefinition(s)&&s.detectorReady&&s.plan is {mode:"flag_true" or "all_flags_true" or "any_flags_true"}&&!stable.ContainsKey(s.id)&&PhaseActive(s)&&!IsUnavailable(s)))
   return new("waiting",null,done,Module.steps.Count,0,new(),"正在核对本段目标的完成状态");
  if(Module.steps.Any(s=>PublishedDefinition(s)&&s.detectorReady&&!IsDone(s)&&s.plan is {mode:"flag_true" or "all_flags_true" or "any_flags_true" or "region_arrival"}&&!stable.ContainsKey(s.id)&&PhaseActive(s)&&!IsUnavailable(s)&&PrerequisitesMet(s)&&Acceptance.Known(s.plan,snapshot)))
   return new("waiting",null,done,Module.steps.Count,0,new(),"正在核对本段目标的完成状态");
  bool Published(GuideStep s)=>s.status=="ready"&&s.locationVerified&&s.detectorReady&&s.plan!=null&&(stable.ContainsKey(s.id)||s.plan.mode is "geometry_true" or "all_geometry_true");
  bool Ready(GuideStep s){
   var owner=stepOwnerById[s.id];var contract=visits.For(owner.id);
   // Ticket 20261123-142824-9b9b6133: a PhaseDeferred step (e.g. story.gostoc.stalker.talk-1 placed inside ordered stormveil.side-path
   // with phaseAnyFlags=[10009510,10009511,10009513,10009360]) has no stable sample while its phase is inactive; ordered dispatch must skip
   // PhaseDeferred steps just like VisitResolved does, and OrderedEarlierPending will preempt as soon as its phase flag turns on.
   if(contract!=null&&(!contract.dispatchReady||contract.ordered&&owner.steps.FirstOrDefault(x=>PublishedDefinition(x)&&!IsDone(x)&&!IsUnavailable(x)&&!PhaseDeferred(x))?.id!=s.id))return false;
   return IrreversibleChecks.Cleared(s.irreversibleCheckpoint,id=>IsDetected(stepsById[id]))&&EquipmentReadiness.Met(s.equipmentRequirement,snapshot)&&Published(s)&&!IsDone(s)&&PrerequisitesMet(s)&&!IsUnavailable(s)&&GuardsKnown(s);
  }
  if(visits.For(Module.id) is VisitPlan finished&&!Module.steps.Any(s=>PublishedDefinition(s)&&!IsDone(s)&&!IsUnavailable(s)&&!PhaseDeferred(s))&&NextModuleOf(finished) is string finishedNextId&&visits.For(finishedNextId) is {dispatchReady:false} unreviewed){
   if(!(progress.pendingReviews??new()).Contains(unreviewed.moduleId)){var reviews=(progress.pendingReviews??new()).Append(unreviewed.moduleId).Distinct().ToList();progress=progress with{pendingReviews=reviews};Save();}
   return new("visit_review_required",null,done,Module.steps.Count,unreviewed.stepIds.Length,new(),"下一段“"+modulesById[unreviewed.moduleId].title+"”尚未核对访问流程。"+unreviewed.reviewReason);
  }
  var ready=pending.Where(Ready).ToList();
  var previousStep=progress.preferredStep!=null&&stepsById.TryGetValue(progress.preferredStep,out var prevSt)?prevSt:null;if(previousStep?.collectionVisit is string visit){var local=ready.Where(s=>s.collectionVisit==visit).ToList();if(local.Count>0)ready=local.Concat(ready.Where(s=>s.collectionVisit!=visit)).ToList();}
  var preferred=ready.FirstOrDefault(s=>s.id==progress.preferredStep);if(preferred!=null&&!HasVisitPlan&&!Module.orderedCollection){ready.Remove(preferred);ready.Insert(0,preferred);}
  if(Module.orderedCollection||visits.For(Module.id) is {ordered:true}){var first=Module.steps.FirstOrDefault(s=>PublishedDefinition(s)&&!IsDone(s)&&!IsUnavailable(s)&&!PhaseDeferred(s));if(first!=null)ready=Ready(first)?new(){first}:new();}
  if(ready.Count>0){
   var owner=stepOwnerById[ready[0].id];
   // Claude 2026-10-30 (ticket 20261030-203221): moving on to the next section picks ready[0] and switches in the same evaluation, so the
   // settle wait above (which looks at the current section) never saw 76504. Before switching, give the next section the same 20 s for
   // the flags of its goals to settle, counted from the first time the guide looked at it.
   if(owner.id!=Module.id){
    if(!sectionSeen.TryGetValue(owner.id,out var seen))sectionSeen[owner.id]=seen=lastSample;
    if(lastSample-seen<TimeSpan.FromSeconds(20)&&owner.steps.Any(s=>PublishedDefinition(s)&&s.detectorReady&&s.plan is {mode:"flag_true" or "all_flags_true" or "any_flags_true"}&&!stable.ContainsKey(s.id)&&PhaseActive(s)&&!IsUnavailable(s)))
     return new("waiting",null,done,Module.steps.Count,0,new(),"正在核对下一段目标的完成状态");
   }
   if(owner.id!=Module.id&&Module.steps.Any(s=>PublishedDefinition(s)&&!IsDone(s)&&(!PhaseKnown(s)||!GuardsKnown(s)||!IsUnavailable(s)&&!PhaseDeferred(s)&&!stable.ContainsKey(s.id))))return new("waiting",null,done,Module.steps.Count,0,new(),"正在核对尚未读取的目标与人物状态");
   if(owner.id!=Module.id){
    var sIdx=ProfileModuleIndex(Module.id);var eIdx=ProfileModuleIndex(owner.id);
    if(sIdx>=0&&eIdx>sIdx+1&&Profile.modules.Skip(sIdx+1).Take(eIdx-sIdx-1).Select(id=>modulesById[id]).SelectMany(m=>m.steps).Any(s=>PublishedDefinition(s)&&(s.phaseFlags is {Length:>0}||s.phaseAnyFlags is {Length:>0})&&(!PhaseKnown(s)||!GuardsKnown(s)||PhaseActive(s)&&!IsDone(s)&&!IsUnavailable(s)&&!stable.ContainsKey(s.id))))
     return new("waiting",null,done,Module.steps.Count,0,new(),"正在核对中间章节的阶段状态");
   }
   // Ticket 20261122-145322-bbed4ca6: during an NPC invasion or phantom session (e.g. Magnus in varre.questline),
   // the host/invasion EventFlag table temporarily reads the player's own story prerequisites as false. Never skip
   // out of the current module to a later chapter while the pinned goal is still unfinished and only lost its prerequisites.
   if(owner.id!=Module.id&&pinned!=null&&PublishedDefinition(pinned)&&!IsDone(pinned)&&!IsUnavailable(pinned)&&!PhaseDeferred(pinned)&&!PrerequisitesMet(pinned))
    return new("prerequisites_pending",null,done,Module.steps.Count,1,new(){pinned},"当前目标前置状态暂未读到（如处于入侵/协助世界），保留原章节进度；返回本世界后自动接续。");
   if(owner.id!=Module.id){
    var start=ProfileModuleIndex(Module.id);var end=ProfileModuleIndex(owner.id);
    var catchUpHub=end>start?Profile.modules.Skip(start+1).Take(end-start-1).Select(id=>modulesById[id]).FirstOrDefault(m=>m.steps.Count==0&&m.catchUpBefore is {Length:>0}):null;
    if(catchUpHub!=null){progress=progress with{moduleId=catchUpHub.id,preferredStep=null,moduleConfirmedDone=null};Reset();Save();return new("waiting",null,0,0,0,new(),"开始核对已安排的补充回访；不会把未完成区域标为完成。");}
    var reviews=new List<string>(progress.pendingReviews??new());
    foreach(var skippedId in Profile.modules.Skip(start).Take(end-start)){var skipped=modulesById[skippedId];if(skipped.steps.Count>0&&(!skipped.coverageComplete||skipped.steps.Any(s=>s.required&&!IsDone(s))))reviews.Add(skipped.id);}
    var autoDetour=owner.temporaryRevisit&&!Profile.followProfileOrder;
    progress=progress with{moduleId=owner.id,pendingReviews=reviews.Distinct().ToList(),preferredStep=null,returnToModule=autoDetour?(progress.returnToModule??Module.id):progress.returnToModule,returnToStep=autoDetour?(progress.returnToStep??progress.preferredStep):progress.returnToStep,returnAfterStep=autoDetour?ready[0].id:progress.returnAfterStep,moduleConfirmedDone=null};Save();
   }
   if(Module.temporaryRevisit&&progress.returnToModule!=null&&progress.returnAfterStep==null){progress=progress with{returnAfterStep=ready[0].id};Save();}
   if(progress.preferredStep!=ready[0].id){progress=progress with{preferredStep=ready[0].id};Save();}
   var preview=ready.Skip(1).Concat(pending.Where(s=>Published(s)&&!PrerequisitesMet(s)&&!IsUnavailable(s))).Where(s=>ready[0].collectionVisit==null||s.collectionVisit==ready[0].collectionVisit).Take(5).ToList();
   if(HasVisitPlan)preview=Module.steps.SkipWhile(s=>s.id!=ready[0].id).Skip(1).Where(s=>Published(s)&&!IsDone(s)&&!IsUnavailable(s)&&!PhaseDeferred(s)).Take(5).ToList();
   return new("active",ready[0],Module.steps.Count(IsDone),Module.steps.Count,pending.Count(s=>s.status!="ready"),preview,"待办同时检测，完成任意一项自动补位");
  }
  if(pending.Any(s=>s.plan!=null&&s.detectorReady&&(PhaseActive(s)||!PhaseKnown(s))&&PrerequisitesMet(s)&&!IsUnavailable(s)&&!stable.ContainsKey(s.id)))return new("waiting",null,done,Module.steps.Count,0,new(),"正在读取本章检测条件");
  if(pending.Any(s=>PublishedDefinition(s)&&!GuardsKnown(s)))return new("waiting",null,done,Module.steps.Count,0,new(),"正在核对人物当前状态");
  var equipmentLocked=pending.Where(s=>Published(s)&&!EquipmentReadiness.Met(s.equipmentRequirement,snapshot)).ToArray();
  if(equipmentLocked.Length>0)return new("equipment_pending",null,done,Module.steps.Count,equipmentLocked.Length,new(),"已保留为强化后回访："+string.Join("、",equipmentLocked.Select(s=>s.equipmentRequirement!.name+"＋"+s.equipmentRequirement.level).Distinct())+"；取得矿石不等于已完成强化。继续其他已安排地点即可。");
  var unsafeStep=pending.FirstOrDefault(s=>Published(s)&&s.irreversibleCheckpoint!=null&&!IrreversibleChecks.Cleared(s.irreversibleCheckpoint,id=>IsDetected(stepsById[id])));
  if(unsafeStep!=null)return new("irreversible_pending",null,done,Module.steps.Count,1,new(),IrreversibleChecks.Explain(unsafeStep.irreversibleCheckpoint!,id=>IsDetected(stepsById[id]))+" 待核对项目："+string.Join("、",unsafeStep.irreversibleCheckpoint!.affectedSteps.Select(id=>stepsById[id]).Where(s=>!IsDone(s)).Select(s=>s.title)));
  var locked=pending.Where(s=>Published(s)&&!PrerequisitesMet(s)&&!IsUnavailable(s)).ToArray();
  if(locked.Length>0)return new("prerequisites_pending",null,done,Module.steps.Count,locked.Length,new(),"这组目标需要先完成："+string.Join("；",locked.Select(PrerequisiteNames).Distinct())+"。已保留为后续回访，不会当作已经取得。");
  if(pending.Any(IsUnavailable))return new("story_unavailable",null,done,Module.steps.Count,pending.Count(IsUnavailable),new(),"本段有受当前剧情状态限制的目标，已保留为未完成。可在区域清单查看其他已安排章节。");
  if(pending.Any(s=>s.required))return new("content_pending",null,done,Module.steps.Count,pending.Count(s=>s.required),new(),"已编排的路线暂时到这里，后续指引还需补齐；未核对的收集点已保留，没有标成全清。");
  var modPos=ProfileModuleIndex(Module.id);
  var hasLaterPending=modPos>=0&&Profile.modules.Skip(modPos+1).Select(id=>modulesById[id]).Any(m=>m.steps.Any(s=>!IsDone(s)&&((PublishedDefinition(s)&&!IsUnavailable(s)&&!PhaseDeferred(s))||s.required)));
  if(!pending.Any()&&!hasLaterPending&&VisitBacklog.Length==0&&modPos>=0&&Profile.modules.Length>1)return new("guide_complete",null,done,Module.steps.Count,0,new(),"本周目已全部收集完毕，可以开启新周目");
  if(!Module.coverageComplete)return new("content_pending",null,done,Module.steps.Count,0,new(),"已编排的路线暂时到这里，后续指引还需补齐；未核对的收集点已保留，没有标成全清。");
  if(Module.id==Profile.modules[^1]&&VisitBacklog.Length==0)return new("guide_complete",null,done,Module.steps.Count,0,new(),"本周目已全部收集完毕，可以开启新周目");
  return new("chapter_complete",null,done,Module.steps.Count,0,new(),"本章已编排项目完成，可选择下一章节");
 }
 public IEnumerable<GuideStep> Completed{
  get{
   if(stable.Count==0)return Array.Empty<GuideStep>();
   var poolOrder=completedPoolOrderByGuide[progress.guideId];
   var hits=new List<(int order,GuideStep step)>();
   foreach(var kv in stable){
    if(!kv.Value||!poolOrder.TryGetValue(kv.Key,out var ord))continue;
    var s=stepsById[kv.Key];
    if(PhaseActive(s))hits.Add((ord,s));
   }
   if(hits.Count==0)return Array.Empty<GuideStep>();
   hits.Sort(static (a,b)=>a.order.CompareTo(b.order));
   var result=new GuideStep[hits.Count];
   for(var i=0;i<hits.Count;i++)result[i]=hits[i].step;
   return result;
  }
 }
 void Save(){var orderHash=progress.preferredStep!=null&&modulesById.TryGetValue(progress.moduleId,out var pm)?ModuleOrderHash(pm):null;progress=progress with{preferredStepOrderHash=orderHash,appliedRelocations=(progress.appliedRelocations??new()).Concat((Library.relocations??new()).Select(r=>r.id)).Distinct().ToList()};if(progress.slot is int slot)slotProgress[slot]=progress;if(file==null)return;var slotsTemp=file+".slots.tmp";File.WriteAllText(slotsTemp,JsonSerializer.Serialize(slotProgress,new JsonSerializerOptions{WriteIndented=true}));File.Move(slotsTemp,file+".slots.json",true);var temp=file+".tmp";File.WriteAllText(temp,JsonSerializer.Serialize(progress,new JsonSerializerOptions{WriteIndented=true}));File.Move(temp,file,true);}
 public static void GuardUnlockTests(){
  GuideStep S(string id,string flag,string status="ready")=>new(id,id,new(id,"flag_true",flag,"fixture",""),status,true,status=="ready",true,new[]{"fixture"},Array.Empty<string>());
  var stamp=DateTimeOffset.UtcNow;
  {
   // TRI-009: a hand-in whose NPC guards are set by the NPC's own unfinished requires chain supplies that chain after the current visit,
   // deepest goal first, without moving the chapter or faking completion. A dead NPC, an unexplained or unknown guard, a same-titled goal
   // from another source and an already completed hand-in never trigger it.
   GuideStep G(string id,string flag,params string[] requires)=>S(id,flag) with{requires=requires};
   var chainA=G("chain-a","61");var chainB=G("chain-b","62","chain-a");var lookalike=G("lookalike","66") with{title="chain-b"};
   GuardUnlock[] proven={new("70",new[]{"chain-a"},"fixture: native event sets 70 once 61 is set"),new("62",new[]{"chain-b"},"fixture: completion flag of chain-b")};
   var talk=G("npc-talk","63","chain-b") with{unavailableUnless=new[]{"70","62"},unavailableIf=new[]{"71"},guardUnlocks=proven};
   GuideLibrary HL(GuideStep t)=>new(1,"hl",new(){new("hl","hl","","","",new[]{"caelid","castle","hill"})},new(){new("caelid","盖利德",new[]{"map"},true,"",new(){chainA,chainB,lookalike}),new("castle","城",new[]{"map"},true,"",new(){S("castle-item","60")}),new("hill","山丘",new[]{"map"},true,"",new(){t,G("hand-in","64","npc-talk"),S("after","65")})});
   VisitPlans HP(GuideLibrary hl){var hill=hl.modules.Single(m=>m.id=="hill");return new(new[]{new VisitPlan("hill","hill",hill.steps.Select(s=>s.id).ToArray(),true,true,"","entry","approach",new("walk",null,"exit"),"recovery",null,new[]{"fixture"},new("source_reviewed","native","fixture"),new("local",new[]{"walk_gap"},4),hill.steps.Select(s=>new VisitObservation(s.id,s.plan!.mode,s.plan.target,s.requires,Array.Empty<string>(),s.unavailableUnless)).ToArray(),new[]{new VisitPrerequisite("hand-in",new[]{"npc-talk"},"fixture hand-in needs the NPC talk",new[]{"fixture"})})});}
   FixedGuide Hill(GuideStep? t=null,int slot=0){var hl=HL(t??talk);var g=new FixedGuide(hl,visitPlans:HP(hl));g.Initialize(slot,"map",null);g.SelectModule("castle");return g;}
   var serial=0;
   FixedDecision Run(FixedGuide g,Dictionary<string,bool> f){FixedDecision r=null!;for(int i=0;i<4;i++){var at=stamp.AddSeconds(400).AddMilliseconds(serial++*200);r=g.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="map",position=new{x=0,y=0,z=0},flags=f}),at);}return r;}
   Dictionary<string,bool> F(params string[] on)=>new[]{"60","61","62","63","64","65","66","70","71"}.ToDictionary(x=>x,x=>on.Contains(x));
   var hg=Hill();var hd=Run(hg,F());
   if(hd.step?.id!="castle-item")throw new Exception("Missing NPC chain pulled the player out before the current visit finished");
   hd=Run(hg,F("60"));
   if(hd.step?.id!="chain-a"||!hd.next.Select(s=>s.id).SequenceEqual(new[]{"chain-b","npc-talk","hand-in"})||hg.Module.id!="castle"||hg.Completed.Any(s=>s.id is "chain-a" or "npc-talk"))throw new Exception("Guard-unlocking chain not supplied deepest first: "+hd.kind+" "+hd.step?.id);
   hd=Run(hg,F("60","61"));if(hd.step?.id!="chain-b")throw new Exception("Supplied chain did not continue after a real completion");
   hd=Run(hg,F("60","61","62"));
   if(hd.kind!="prerequisites_pending"||hd.step!=null||!hd.next.Select(s=>s.id).SequenceEqual(new[]{"npc-talk","hand-in"})||!hd.message.Contains("换区")||hg.Completed.Any(s=>s.id is "npc-talk" or "hand-in"))throw new Exception("Finished chain with a closed guard lost its refresh wait or faked completion: "+hd.step?.id);
   hd=Run(hg,F("60","61","62","70"));if(hd.step?.id!="npc-talk")throw new Exception("Opened guard did not restore the ordered NPC talk");
   hd=Run(hg,F("60","61","62","70","63"));if(hd.step?.id!="hand-in")throw new Exception("NPC talk did not hand off to the original hand-in");
   var dead=Hill();Run(dead,F());hd=Run(dead,F("60","71"));
   if(hd.step?.id!="after"||dead.Completed.Any(s=>s.id.StartsWith("chain")))throw new Exception("Dead NPC guard was bypassed by supplying its chain");
   var unexplained=Hill(talk with{guardUnlocks=new[]{proven[1]}});Run(unexplained,F());hd=Run(unexplained,F("60"));
   if(hd.step?.id!="after")throw new Exception("Guard without native unlock evidence was bypassed");
   var unknown=Hill();Run(unknown,F());var partial=F("60");partial.Remove("70");hd=Run(unknown,partial);
   if(hd.kind!="waiting"||hd.step!=null)throw new Exception("Unknown NPC guard was treated as satisfied or closed: "+hd.kind);
   var same=Hill();Run(same,F());hd=Run(same,F("60","66"));
   if(hd.step?.id!="chain-a"||same.PrerequisitesMet(talk))throw new Exception("Same-titled goal from another source satisfied the chain");
   var handed=Hill();Run(handed,F());hd=Run(handed,F("60","64"));
   if(hd.step?.id!="after"||!handed.Completed.Any(s=>s.id=="hand-in"))throw new Exception("Completed hand-in re-triggered its prerequisite chain");
   var slots=Hill();Run(slots,F("60"));slots.Initialize(1,"map",null);
   if(slots.Completed.Any()||slots.Module.id!="caelid")throw new Exception("Prerequisite supply leaked across character slots");
   foreach(var bad in new[]{talk with{guardUnlocks=new[]{new GuardUnlock("70",new[]{"lookalike"},"same flag elsewhere")}},talk with{guardUnlocks=new[]{new GuardUnlock("72",new[]{"chain-a"},"not a guard")}},talk with{guardUnlocks=new[]{new GuardUnlock("70",new[]{"chain-a"},"")}},talk with{guardUnlocks=new[]{new GuardUnlock("70",Array.Empty<string>(),"empty")}}}){
    var rejectedUnlock=false;try{Validate(HL(bad));}catch{rejectedUnlock=true;}if(!rejectedUnlock)throw new Exception("Unproven guard unlock accepted");
   }

   // A saved later pin from the previous scheduler must yield to the original explicit execution prerequisite.
   var oldPin=Hill();oldPin.SelectModule("hill");oldPin.progress=oldPin.progress with{preferredStep="after"};
   hd=Run(oldPin,F("60","61","62"));
   if(hd.kind!="prerequisites_pending"||hd.step!=null||!hd.next.Select(s=>s.id).SequenceEqual(new[]{"npc-talk","hand-in"})||!hd.message.Contains("换区")||oldPin.Module.id!="hill")throw new Exception("Saved later pin hid a recoverable migration wait");
   hd=Run(oldPin,F("60","61","62","70"));if(hd.step?.id!="npc-talk")throw new Exception("Migration opening did not recover the old pinned itinerary");
   // Manual skips are retained as user records, but cannot stand in for the unlocking goals' real detections.
   var skipped=Hill();skipped.progress=skipped.progress with{manualSkips=new(){"chain-a","chain-b"}};
   hd=Run(skipped,F("60"));if(hd.step?.id!="chain-a"||skipped.Completed.Any(s=>s.id.StartsWith("chain")))throw new Exception("Manual skips substituted for native unlocking completion");
   hd=Run(skipped,F("60","61"));if(hd.step?.id!="chain-b")throw new Exception("Skipped second unlocker was not supplied by real detection");
   hd=Run(skipped,F("60","61","62"));if(hd.kind!="prerequisites_pending"||!hd.message.Contains("换区")||skipped.ManualSkipped.Length!=2)throw new Exception("Real completion after skips lost the pending migration or changed skip records");
   var missingCompletion=Hill();var missingFlags=F("60");missingFlags.Remove("61");hd=Run(missingCompletion,missingFlags);
   if(hd.kind!="waiting"||hd.step!=null||missingCompletion.Completed.Any(s=>s.id=="chain-a"))throw new Exception("Missing unlocker completion flag became false or complete");
   var phaseUnknown=Hill(talk with{phaseFlags=new[]{"72"}});hd=Run(phaseUnknown,F("60"));
   if(hd.kind!="waiting"||hd.step!=null)throw new Exception("Unknown prerequisite phase was bypassed through a guard mapping");
   var phaseClosed=Hill(talk with{phaseFlags=new[]{"72"}});var closedFlags=F("60");closedFlags["72"]=false;hd=Run(phaseClosed,closedFlags);
   if(hd.kind!="prerequisites_pending"||hd.step!=null||phaseClosed.Completed.Any(s=>s.id=="npc-talk"))throw new Exception("Inactive prerequisite phase was bypassed through a guard mapping");
   // Guard evidence cannot weaken an irreversible check on an injected prerequisite.
   var protectedLibrary=HL(talk);protectedLibrary.modules[0].steps[0]=chainA with{irreversibleCheckpoint=new("protected",true,new[]{"lookalike"},"fixture irreversible boundary")};
   var protectedGuide=new FixedGuide(protectedLibrary,visitPlans:HP(protectedLibrary));protectedGuide.Initialize(0,"map",null);protectedGuide.SelectModule("castle");
   hd=Run(protectedGuide,F("60"));if(hd.step!=null||hd.kind is not ("prerequisites_pending" or "irreversible_pending"))throw new Exception("Guard supply bypassed irreversible protection");
   hd=Run(protectedGuide,F("60","66"));if(hd.step?.id!="chain-a")throw new Exception("Verified irreversible prerequisite did not release the chain");
   foreach(var node in new[]{chainA with{status="draft"},chainA with{detectorReady=false},chainA with{locationVerified=false},chainA with{instructionOnly=true}}){
    var badLibrary=HL(talk);badLibrary.modules[0].steps[0]=node;var refused=false;try{Validate(badLibrary);}catch{refused=true;}if(!refused)throw new Exception("Unpublished unlocking source accepted");
   }
   var cyclicLibrary=HL(talk);cyclicLibrary.modules[0].steps[0]=chainA with{requires=new[]{"npc-talk"}};var cycleRefused=false;try{Validate(cyclicLibrary);}catch{cycleRefused=true;}if(!cycleRefused)throw new Exception("Cyclic guard-unlocking prerequisites accepted");
   // A guarded original goal can own the execution rule itself; it must not vanish before its resolver runs.
   FixedGuide Direct(GuideStep? value=null){var lib=HL(value??talk);var plan=HP(lib).For("hill")! with{prerequisites=new[]{new VisitPrerequisite("npc-talk",new[]{"chain-b"},"direct reunion requires its real chain",new[]{"fixture"})}};var g=new FixedGuide(lib,visitPlans:new(new[]{plan}));g.Initialize(0,"map",null);g.SelectModule("hill");return g;}
   var direct=Direct();direct.progress=direct.progress with{preferredStep="after"};hd=Run(direct,F("60"));
   if(hd.step?.id!="chain-a")throw new Exception("Guarded original goal lost its own execution rule behind an old pin");
   hd=Run(direct,F("60","61","62"));if(hd.kind!="prerequisites_pending"||hd.step!=null||!hd.next.Any(s=>s.id=="npc-talk")||!hd.message.Contains("换区"))throw new Exception("Original reunion disappeared while waiting for its native migration");
   hd=Run(direct,F("60","61","62","70"));if(hd.step?.id!="npc-talk")throw new Exception("Original reunion did not resume after migration");
   var directUnknown=Direct();var ownUnknown=F("60");ownUnknown.Remove("70");hd=Run(directUnknown,ownUnknown);if(hd.kind!="waiting"||hd.step!=null)throw new Exception("Unknown original guard supplied its chain");
   var directPhase=Direct(talk with{phaseFlags=new[]{"72"}});var ownPhase=F("60");ownPhase["72"]=false;hd=Run(directPhase,ownPhase);if(hd.kind!="prerequisites_pending"||hd.step!=null)throw new Exception("Inactive original phase supplied its chain");
   var skippedTalk=Hill();skippedTalk.progress=skippedTalk.progress with{manualSkips=new(){"npc-talk"}};hd=Run(skippedTalk,F("60","61","62"));if(hd.kind!="prerequisites_pending"||hd.step!=null||!hd.message.Contains("换区"))throw new Exception("Skipped guarded prerequisite bypassed its closed native guard");
   hd=Run(skippedTalk,F("60","61","62","71"));if(hd.step!=null||hd.kind!="prerequisites_pending")throw new Exception("Skipped guarded prerequisite bypassed NPC death");
   var hard=Hill();hard.progress=hard.progress with{manualSkips=new(){"chain-a"}};Run(hard,F("60"));if(hard.PrerequisitesMet(chainB))throw new Exception("Manual skip satisfied a hard prerequisite without source completion");
   var many=Enumerable.Range(0,35).Select(i=>S("collection-"+i,(1000+i).ToString()) with{collectionVisit="fixture-group"}).ToList();var grouped=new GuideModule("grouped","grouped",new[]{"map"},true,"",many);var groupLib=new GuideLibrary(1,"groups",new(){new("groups","groups","","","",new[]{"grouped"})},new(){grouped});var gg=new FixedGuide(groupLib);gg.Initialize(0,"map",null);
   var groupFlags=many.ToDictionary(s=>s.plan!.target,s=>s.id!="collection-34");Run(gg,groupFlags);var visible=gg.CollectionVisitSteps(many[34]);
   if(visible.Length!=35||visible[0].id!="collection-34"||!GuideMapOverlay.TargetIds(visible).Contains("collection-34"))throw new Exception("Large collection lost its active map point behind the 24-point cap");
  }
 }
 public static void Tests(){GuideChoiceTests.Tests();VisitPlans.Tests();EquipmentReadiness.Tests();IrreversibleChecks.Tests();MechanismRevision.Tests();NearestGraceAdvice.Tests();HudHotkeys.Tests();LegacyLinkWatchpoints.Tests();
  GuideStep S(string id,string flag,string status="ready")=>new(id,id,new(id,"flag_true",flag,"fixture",""),status,true,status=="ready",true,new[]{"fixture"},Array.Empty<string>());
  var common=new GuideModule("shared","共享",new[]{"map"},true,"",new(){S("a","1"),S("b","2")});
  var branch=new GuideModule("stars","菈妮",Array.Empty<string>(),false,"待核对",new(){S("c","3","draft")});
  var l=new GuideLibrary(1,"ranni",new(){new("ranni","群星","群星时代","全收集","",new[]{"shared","stars"}),new("explore","探索","未定","全收集","",new[]{"shared"})},new(){common,branch});
  var e=new FixedGuide(l);e.Initialize(0,"map",null);var stamp=DateTimeOffset.UtcNow;
  {
   // TRI-001: a pin saved before its goal moved to a later module must not pre-empt the current chapter; an already obtained goal stays done.
   var wall=new GuideModule("castle-wall","城墙",new[]{"map"},true,"",new(){S("wall-item","50"),S("wall-last","51")});
   var hall=new GuideModule("castle-hall","大厅",new[]{"map"},true,"",new(){S("hall-item","52"),S("harp","53")});
   var pl=new GuideLibrary(1,"castle",new(){new("castle","城","城","全收集","",new[]{"castle-wall","castle-hall"})},new(){wall,hall});
   foreach(var harpTaken in new[]{false,true}){
    var pg=new FixedGuide(pl);pg.Initialize(0,"map",null);pg.progress=pg.progress with{moduleId="castle-wall",preferredStep="harp"};
    FixedDecision pd=null!;
    for(int i=0;i<3;i++){var at=stamp.AddMilliseconds(i*200);pd=pg.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=new Dictionary<string,bool>{{"50",true},{"51",false},{"52",false},{"53",harpTaken}}}),at);}
    if(pd.step?.id!="wall-last"||pg.progress.preferredStep=="harp")throw new Exception("Stale pin of a moved goal pre-empted the current chapter");
    if(pg.Completed.Any(s=>s.id=="harp")!=harpTaken||!pg.Completed.Any(s=>s.id=="wall-item"))throw new Exception("Dropping a stale pin changed completion records");
   }
  }
  {
   // Ticket 20261030-203221: entering the next section must not issue a later goal whose flag happened to be read first (it was watched for
   // another reason) while the section's earlier goals are still unread; once they are read the first goal comes first.
   var west=new GuideModule("west","西边",new[]{"map"},true,"",new(){S("west-item","60")});
   var north=new GuideModule("north","北边",new[]{"map"},true,"",new(){S("north-first","61"),S("north-seal","62") with{trackAcrossChapters=true}});
   var nl=new GuideLibrary(1,"walk",new(){new("walk","路","路","全收集","",new[]{"west","north"})},new(){west,north});
   var ng=new FixedGuide(nl);ng.Initialize(0,"map",null);ng.progress=ng.progress with{moduleId="west"};
   FixedDecision nd=null!;var t0=stamp.AddSeconds(30);int n=0;
   FixedDecision Feed(Dictionary<string,bool> f){var at=t0.AddMilliseconds(n++*200);return ng.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=f}),at);}
   for(int i=0;i<3;i++)nd=Feed(new(){{"60",false},{"62",false}});
   if(nd.step?.id!="west-item")throw new Exception("Section fixture did not start at its first goal");
   for(int i=0;i<4;i++){nd=Feed(new(){{"60",true},{"62",false}});if(nd.step?.id=="north-seal")throw new Exception("Next section issued a later goal before its earlier goals were read");}
   for(int i=0;i<4;i++)nd=Feed(new(){{"60",true},{"61",false},{"62",false}});
   if(nd.step?.id!="north-first")throw new Exception("Next section did not start at its first goal once its flags were read");
  }
  {
   var conditional=common with{steps=new(){S("intro","10") with{unavailableUnless=new[]{"20"}},S("loot","11")}};
   var cg=new FixedGuide(l with{modules=new(){conditional,branch}});cg.Initialize(0,"map",null);
   if(!cg.WatchIds().Contains("20"))throw new Exception("NPC availability omitted from live watch");
   FixedDecision cd=null!;
   for(int i=0;i<3;i++){var at=stamp.AddMilliseconds(i*200);cd=cg.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=new Dictionary<string,bool>{{"10",false},{"11",false},{"20",false}}}),at);}
   if(cd.step?.id!="loot"||cg.Completed.Any(s=>s.id=="intro"))throw new Exception("Absent NPC blocked visit or fabricated dialogue completion");
   cg.Reset();
   for(int i=4;i<7;i++){var at=stamp.AddMilliseconds(i*200);cg.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=new Dictionary<string,bool>{{"10",true},{"11",false},{"20",false}}}),at);}
   if(!cg.Completed.Any(s=>s.id=="intro"))throw new Exception("Later NPC relocation erased completed first dialogue");
   var prior=new GuideModule("prior","补充区",new[]{"map"},true,"",new(){S("prior-item","30")});
   var later=new GuideModule("later","原流程",new[]{"map"},true,"",new(){S("later-item","31")},catchUpBefore:new[]{"prior"});
   VisitPlan VP(GuideModule m)=>new(m.id,m.id,m.steps.Select(s=>s.id).ToArray(),true,true,"","entry","approach",new(m.id=="prior"?"walk_return":"walk","prior-item","exit",m.id=="prior"?new("prior-item","exit","map",new[]{50f,0f,0f}):null),"recovery",null,new[]{"fixture"},new("source_reviewed","native","fixture"),new("local",Array.Empty<string>(),4),m.steps.Select(s=>new VisitObservation(s.id,s.plan!.mode,s.plan.target,s.requires,Array.Empty<string>())).ToArray());
   var cl=new GuideLibrary(1,"test",new(){new("test","test","","","",new[]{"prior","later"})},new(){prior,later});
   var catchupGuide=new FixedGuide(cl,visitPlans:new(new[]{VP(prior),VP(later)}));catchupGuide.Initialize(0,"map",null);catchupGuide.SelectModule("later");
   for(int i=0;i<3;i++){var at=stamp.AddMilliseconds(i*200);catchupGuide.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="map",position=new{x=0,y=0,z=0},flags=new Dictionary<string,bool>{{"30",false},{"31",false}}}),at);}
   if(catchupGuide.Module.id!="prior")throw new Exception("Released earlier visit not scheduled for advanced character");
   for(int i=4;i<8;i++){var at=stamp.AddMilliseconds(i*200);catchupGuide.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="map",position=new{x=0,y=0,z=0},flags=new Dictionary<string,bool>{{"30",true},{"31",false}}}),at);}
   if(catchupGuide.Module.id!="prior")throw new Exception("Catchup skipped physical walk-out gate");
   {var at=stamp.AddSeconds(2);catchupGuide.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="map",position=new{x=50,y=0,z=0},flags=new Dictionary<string,bool>{{"30",true},{"31",false}}}),at);}
   if(catchupGuide.Module.id!="later")throw new Exception("Whole-visit catchup failed to resume original chapter");
   // Loose modules (no visit plans): the catch-up returns to the original chapter when its goals are done, with no stale return state.
   var loosePrior=new GuideModule("lprior","补充区",new[]{"map"},true,"",new(){S("lprior-item","32")});
   var looseMid=new GuideModule("lmid","中间段",new[]{"map"},true,"",new(){S("lmid-item","33")});
   var looseLater=new GuideModule("llater","原流程",new[]{"map"},true,"",new(){S("llater-item","34")},catchUpBefore:new[]{"lprior"});
   var ll=new GuideLibrary(1,"test",new(){new("test","test","","","",new[]{"lprior","lmid","llater"})},new(){loosePrior,looseMid,looseLater});
   var looseGuide=new FixedGuide(ll);looseGuide.Initialize(0,"map",null);looseGuide.SelectModule("llater");
   for(int i=0;i<3;i++){var at=stamp.AddMilliseconds(i*200);looseGuide.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="map",position=new{x=0,y=0,z=0},flags=new Dictionary<string,bool>{{"32",false},{"33",true},{"34",false}}}),at);}
   if(looseGuide.Module.id!="lprior")throw new Exception("Loose catch-up not scheduled for advanced character");
   for(int i=4;i<9;i++){var at=stamp.AddMilliseconds(i*200);looseGuide.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="map",position=new{x=0,y=0,z=0},flags=new Dictionary<string,bool>{{"32",true},{"33",true},{"34",false}}}),at);}
   if(looseGuide.Module.id!="llater"||looseGuide.ReturnHint!="")throw new Exception("Loose catch-up did not return to the original chapter with its return state cleared");
   {var rp=Path.Combine(Path.GetTempPath(),"guide-reloc-return-"+Guid.NewGuid().ToString("N")+".json");
    var rl=ll with{relocations=new(){new("t-catchup-back","lprior","llater")}};
    File.WriteAllText(rp,JsonSerializer.Serialize(new FixedProgress("test","lprior",null,"lprior-item",returnAfterStep:"visit:lprior",returnToModule:"llater",returnToStep:"llater-item")));
    var back=new FixedGuide(rl,rp);File.Delete(rp);
    if(back.Module.id!="llater"||back.ReturnHint!="")throw new Exception("Relocation out of a catch-up kept the stale return state");}
  }
  foreach(var complete in new[]{false,true}){
   var gated=common with{steps=new(){S("collect","1"),S("hazard","2") with{irreversibleCheckpoint=new("world change",complete,new[]{"collect"},"irreversible")}}};
   var gateGuide=new FixedGuide(l with{modules=new(){gated,branch}});gateGuide.Initialize(0,"map",null);FixedDecision gateDecision=null!;
   for(int i=0;i<3;i++){var at=stamp.AddMilliseconds(i*200);gateDecision=gateGuide.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=new Dictionary<string,bool>{{"1",true},{"2",false},{"3",false}}}),at);}
   if(complete?gateDecision.step?.id!="hazard":gateDecision.kind!="irreversible_pending")throw new Exception("Irreversible checkpoint dispatch regression");
  }
  {// Yura regression: guard-off earlier step skipped, pin moved to later item; guard clears -> earlier step must return
   var ym=new GuideModule("ym","尤拉",new[]{"map"},true,"",new(){S("inv","40"),S("talk","41") with{requires=new[]{"inv"},unavailableIf=new[]{"45"}},S("item","42")});
   VisitPlan YP(GuideModule m)=>new(m.id,m.id,m.steps.Select(s=>s.id).ToArray(),true,true,"","entry","approach",new("walk","item","exit",null),"recovery",null,new[]{"fixture"},new("source_reviewed","native","fixture"),new("local",Array.Empty<string>(),4),m.steps.Select(s=>new VisitObservation(s.id,s.plan!.mode,s.plan.target,s.requires,Array.Empty<string>())).ToArray());
   var yl=new GuideLibrary(1,"y",new(){new("y","y","","","",new[]{"ym"})},new(){ym});
   var yg=new FixedGuide(yl,visitPlans:new(new[]{YP(ym)}));yg.Initialize(0,"map",null);FixedDecision yd=null!;
   for(int i=0;i<4;i++){var at=stamp.AddMilliseconds(i*200);yd=yg.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="map",position=new{x=0,y=0,z=0},flags=new Dictionary<string,bool>{{"40",true},{"41",false},{"42",false},{"45",true}}}),at);}
   if(yd.step?.id!="item")throw new Exception("fixture: guarded talk should defer to item");
   for(int i=4;i<9;i++){var at=stamp.AddMilliseconds(i*200);yd=yg.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="map",position=new{x=0,y=0,z=0},flags=new Dictionary<string,bool>{{"40",true},{"41",false},{"42",false},{"45",false}}}),at);}
   if(yd.step?.id!="talk")throw new Exception("Pinned later step kept skipping ordered NPC talk after its guard cleared (Yura regression)");
  }
  var guardedModule=common with{steps=new(){S("hard","1") with{equipmentRequirement=new WeaponReadiness(8030000,4,"猎犬长牙")},S("easy","2")}};
  var guardedLibrary=l with{modules=new(){guardedModule,branch}};var gearGuide=new FixedGuide(guardedLibrary);gearGuide.Initialize(0,"map",null);
  FixedDecision gearDecision=null!;
  for(int i=0;i<6;i++){var strong=i>=3;var shot=JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(i*200),hp=100,flags=new Dictionary<string,bool>{{"1",false},{"2",strong},{"3",false}},preparation=new{known=true,equipmentIds=new[]{strong?8030004:8030002},inventory=new[]{new{id=1073751986,quantity=1}}}});gearDecision=gearGuide.Evaluate(shot,stamp.AddMilliseconds(i*200));if(i==2&&gearDecision.step?.id!="easy")throw new Exception("Underupgraded preferred boss blocked easier route");}
  if(gearDecision.step?.id!="hard")throw new Exception("Actual upgrade did not unlock rematch");

  JsonElement Sample(int i,bool a,bool b)=>JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(i*200),hp=100,flags=new Dictionary<string,bool>{{"1",a},{"2",b},{"3",false}}});
  FixedDecision d=null!;for(var i=0;i<3;i++)d=e.Evaluate(Sample(i,true,false),stamp.AddMilliseconds(i*200));if(d.step?.id!="b"||d.completed!=1)throw new Exception("Precompleted step reconciliation failed");
  for(var i=3;i<6;i++)d=e.Evaluate(Sample(i,true,true),stamp.AddMilliseconds(i*200));if(d.kind!="chapter_complete")throw new Exception("Local completion failed");
  var ngEnd=new FixedGuide(new GuideLibrary(1,"ng",new(){new("ng","ng","","","",new[]{"only"})},new(){common with{id="only",steps=new(){S("a","1"),S("b","2")}}}));ngEnd.Initialize(0,"map",null);
  FixedDecision ngd=null!;for(var i=0;i<3;i++)ngd=ngEnd.Evaluate(Sample(i,true,true),stamp.AddMilliseconds(i*200));
  if(ngd.kind!="guide_complete"||!ngd.message.Contains("可以开启新周目"))throw new Exception("NG-end guide completion banner failed: "+ngd.kind);
  // Ticket 20261122-205444: SyncPlaythrough auto-resets when clearCount increments (NG+ transition)
  var ngGuide=new FixedGuide(l);ngGuide.Initialize(0,"map",null);ngGuide.SelectModule("stars");
  if(ngGuide.SyncPlaythrough(0,out _)||ngGuide.Module.id!="stars")throw new Exception("Initial clearCount recording falsely reset slot");
  if(ngGuide.SyncPlaythrough(0,out _)||ngGuide.Module.id!="stars")throw new Exception("Unchanged clearCount falsely reset slot");
  if(ngGuide.SyncPlaythrough(null,out _)||ngGuide.Module.id!="stars")throw new Exception("Null clearCount falsely reset slot");
  if(!ngGuide.SyncPlaythrough(1,out var prevCc)||prevCc!=0||ngGuide.Module.id!="shared")throw new Exception("NG+ clearCount increment failed to auto-reset slot");
  if(ngGuide.SyncPlaythrough(1,out _)||ngGuide.Module.id!="shared")throw new Exception("Repeated NG+ clearCount reset twice");
  for(var i=6;i<9;i++)d=e.Evaluate(Sample(i,false,false),stamp.AddMilliseconds(i*200));if(d.step?.id!="a")throw new Exception("Rollback reconciliation failed");
  e.SelectModule("stars");for(var i=9;i<12;i++)d=e.Evaluate(Sample(i,false,false),stamp.AddMilliseconds(i*200));if(d.kind!="content_pending"||d.step!=null)throw new Exception("Draft task issued");
  e.Select("explore");if(e.Module.id!="shared")throw new Exception("Branch leaked between guides");
  var invalid=l with{modules=new(){common with{steps=new(){S("bad","4") with{locationVerified=false}}},branch}};var rejected=false;try{Validate(invalid);}catch{rejected=true;}if(!rejected)throw new Exception("Unlocated task published");
  var ordered=common with{steps=new(){S("first","1"),S("independent","2"),S("dependent","3") with{requires=new[]{"first"}}}};
  var parallel=new FixedGuide(new GuideLibrary(1,"p",new(){new("p","p","","","",new[]{"shared"})},new(){ordered}));parallel.Initialize(0,"map",null);
  JsonElement Multi(int i,bool first,bool independent,bool dependent)=>JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(i*200),hp=100,flags=new Dictionary<string,bool>{{"1",first},{"2",independent},{"3",dependent}}});
  for(var i=0;i<3;i++)d=parallel.Evaluate(Multi(i,false,false,false),stamp.AddMilliseconds(i*200));
  for(var i=3;i<6;i++)d=parallel.Evaluate(Multi(i,false,true,false),stamp.AddMilliseconds(i*200));
  if(d.step?.id!="first"||!parallel.Completed.Any(s=>s.id=="independent"))throw new Exception("Out-of-order independent completion lost");
  if(!parallel.NewlyCompleted.Any(s=>s.id=="independent"))throw new Exception("Out-of-order completion event lost");
  if(!d.next.Any(s=>s.id=="dependent")||parallel.PrerequisitesMet(ordered.steps[2]))throw new Exception("Dependency preview not locked");
  for(var i=6;i<9;i++)d=parallel.Evaluate(Multi(i,false,true,true),stamp.AddMilliseconds(i*200));
  if(!parallel.Completed.Any(s=>s.id=="dependent"))throw new Exception("Observed pickup lost because planning prerequisite was incomplete");
  for(var i=9;i<12;i++)d=parallel.Evaluate(Multi(i,true,true,false),stamp.AddMilliseconds(i*200));
  if(d.step?.id!="dependent")throw new Exception("Dependent step not released");
  var firstChapter=common with{coverageComplete=false,steps=new(){S("one","1"),S("two","2"),new("audit","后台资料核对",null,"draft",false,false,true,Array.Empty<string>(),Array.Empty<string>())}};
  var secondChapter=new GuideModule("next","下章",Array.Empty<string>(),true,"",new(){S("three","3"),S("four","4"),S("five","5")});
  var rolling=new FixedGuide(new GuideLibrary(1,"rolling",new(){new("rolling","","","","",new[]{"shared","next"})},new(){firstChapter,secondChapter}));rolling.Initialize(0,"map",null);
  JsonElement Roll(int i,bool one,bool two)=>JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(i*200),hp=100,flags=new Dictionary<string,bool>{{"1",one},{"2",two},{"3",false},{"4",false},{"5",false}}});
  for(var i=0;i<3;i++)d=rolling.Evaluate(Roll(i,false,false),stamp.AddMilliseconds(i*200));if(d.step?.id!="one"||!d.next.Take(2).Select(s=>s.id).SequenceEqual(new[]{"two","three"}))throw new Exception("Cross-chapter initial window failed");
  for(var i=3;i<6;i++)d=rolling.Evaluate(Roll(i,false,true),stamp.AddMilliseconds(i*200));if(!d.next.Take(2).Select(s=>s.id).SequenceEqual(new[]{"three","four"}))throw new Exception("Out-of-order rolling refill failed");
  for(var i=6;i<9;i++)d=rolling.Evaluate(Roll(i,true,true),stamp.AddMilliseconds(i*200));if(d.step?.id!="three"||rolling.Module.id!="next"||rolling.PendingReviewTitles.Length!=1)throw new Exception("Authoring note blocked route or was silently cleared");
  var backtrack=new FixedGuide(new GuideLibrary(1,"back",new(){new("back","","","","",new[]{"next","shared"})},new(){firstChapter,secondChapter}));backtrack.Initialize(0,"map",null);backtrack.SelectModule("shared");backtrack.ScheduleReturn("one","next");
  for(var i=0;i<3;i++)d=backtrack.Evaluate(Roll(i,false,false),stamp.AddMilliseconds(i*200));if(backtrack.Module.id!="shared")throw new Exception("Left before checkpoint acquired");
  for(var i=3;i<6;i++)d=backtrack.Evaluate(Roll(i,true,false),stamp.AddMilliseconds(i*200));if(backtrack.Module.id!="next"||backtrack.PendingReviewTitles.Length!=1||backtrack.ReturnHint.Length!=0)throw new Exception("Checkpoint return failed or remaining area lost");
  for(var i=6;i<9;i++)d=backtrack.Evaluate(Roll(i,true,false),stamp.AddMilliseconds(i*200));if(d.step?.id!="three")throw new Exception("Earlier area failed to resume after checkpoint");
  backtrack.SelectModule("shared");for(var i=9;i<12;i++)d=backtrack.Evaluate(Roll(i,true,false),stamp.AddMilliseconds(i*200));if(d.step?.id!="two")throw new Exception("Return visit failed to retain uncompleted pickup");
  var gapModules=Enumerable.Range(1,5).Select(n=>new GuideModule("gap"+n,"已完成章节后续",Array.Empty<string>(),false,"",new(){S("gap-step"+n,n.ToString())})).ToList();
  var gap=new FixedGuide(new GuideLibrary(1,"gap",new(){new("gap","","","","",gapModules.Select(m=>m.id).ToArray())},gapModules));gap.Initialize(0,"map",null);
  for(var i=0;i<12;i++){var shot=JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(i*200),hp=100,flags=Enumerable.Range(1,5).ToDictionary(n=>n.ToString(),n=>n<5)});d=gap.Evaluate(shot,stamp.AddMilliseconds(i*200));}
  if(d.kind!="active"||d.step?.id!="gap-step5")throw new Exception("Completed lookahead chapters concealed later work");
  if(gap.PendingReviewTitles.Length!=4)throw new Exception("Skipped chapters lost unresolved coverage");
  var guarded=common with{steps=new(){S("talk","1") with{unavailableIf=new[]{"9"}},S("storyBoss","2") with{storyRequires=new[]{"talk"}},S("letter","3") with{requires=new[]{"talk"}}}};
  var story=new FixedGuide(new GuideLibrary(1,"story",new(){new("story","","","","",new[]{"shared"})},new(){guarded}));story.Initialize(0,"map",null);
  JsonElement Story(int i,bool dead,bool boss)=>JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(i*200),hp=100,flags=new Dictionary<string,bool>{{"1",false},{"2",boss},{"3",false},{"9",dead}}});
  for(var i=0;i<3;i++)d=story.Evaluate(Story(i,false,false),stamp.AddMilliseconds(i*200));if(d.step?.id!="talk"||story.PrerequisitesMet(guarded.steps[1]))throw new Exception("Story order not protected");
  for(var i=3;i<6;i++)d=story.Evaluate(Story(i,true,false),stamp.AddMilliseconds(i*200));if(d.step?.id!="storyBoss"||!story.IsUnavailable(guarded.steps[2])||story.Completed.Any(s=>s.id=="talk"))throw new Exception("Missed dialogue fabricated as complete or blocked unrelated combat");
  for(var i=6;i<9;i++)d=story.Evaluate(Story(i,true,true),stamp.AddMilliseconds(i*200));if(!story.Completed.Any(s=>s.id=="storyBoss"))throw new Exception("Existing boss completion lost behind story guard");
  if(!story.WatchIds().Contains("9"))throw new Exception("Story guard not watched");
  var trackedModules=Enumerable.Range(1,4).Select(n=>new GuideModule("tracked"+n,"测试",Array.Empty<string>(),false,"",new(){S("tracked-step"+n,n.ToString()) with{trackAcrossChapters=n==4}})).ToList();
  var tracked=new FixedGuide(new GuideLibrary(1,"tracked",new(){new("tracked","","","","",trackedModules.Select(m=>m.id).ToArray())},trackedModules));tracked.Initialize(0,"map",null);
  if(!tracked.WatchIds().Contains("4"))throw new Exception("Out-of-window scarab not watched");
  for(var i=0;i<6;i++){var shot=JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(i*200),hp=100,flags=Enumerable.Range(1,4).ToDictionary(n=>n.ToString(),n=>n==4&&i<3)});d=tracked.Evaluate(shot,stamp.AddMilliseconds(i*200));if(i==2&&!tracked.Completed.Any(s=>s.id=="tracked-step4"))throw new Exception("Precompleted remote scarab not reconciled");}
  if(tracked.Completed.Any(s=>s.id=="tracked-step4")||tracked.Module.id!="tracked1")throw new Exception("Tracked scarab rollback or chapter isolation failed");
  var emptyModule=new GuideModule("empty","已移除普通采集的空章节",Array.Empty<string>(),false,"",new());
  var emptyBefore=new GuideModule("before-empty","前段",Array.Empty<string>(),false,"",new(){S("before-empty-step","1")});
  var emptyAfter=new GuideModule("after-empty","后段",Array.Empty<string>(),false,"",new(){S("after-empty-step","2")});
  var emptyRoute=new FixedGuide(new GuideLibrary(1,"empty-test",new(){new("empty-test","","","","",new[]{emptyBefore.id,emptyModule.id,emptyAfter.id})},new(){emptyBefore,emptyModule,emptyAfter}));emptyRoute.Initialize(0,"map",null);
  for(var i=0;i<3;i++)d=emptyRoute.Evaluate(Sample(i,true,false),stamp.AddMilliseconds(i*200));
  if(d.step?.id!="after-empty-step"||emptyRoute.PendingReviewTitles.Contains(emptyModule.title))throw new Exception("Empty policy chapter blocked following work or became phantom review");
  emptyRoute.SelectModule("empty");for(var i=3;i<6;i++)d=emptyRoute.Evaluate(Sample(i,true,false),stamp.AddMilliseconds(i*200));
  if(d.step?.id!="after-empty-step")throw new Exception("Starting in an empty chapter failed to resume");
  var draftFence=emptyModule with{id="draft-fence",steps=new(){S("unwritten","3","draft")}};
  var fenced=new FixedGuide(new GuideLibrary(1,"fence",new(){new("fence","","","","",new[]{emptyBefore.id,draftFence.id,emptyAfter.id})},new(){emptyBefore,draftFence,emptyAfter}));fenced.Initialize(0,"map",null);
  for(var i=0;i<3;i++)d=fenced.Evaluate(Sample(i,true,false),stamp.AddMilliseconds(i*200));
  if(d.step!=null||fenced.WatchIds().Contains("2"))throw new Exception("Unwritten chapter was mistaken for an empty directory");
  var isolated=new FixedGuide(new GuideLibrary(1,"isolated",new(){new("isolated","","","","",new[]{emptyBefore.id,emptyAfter.id})},new(){emptyBefore with{isolatedVisit=true},emptyAfter}));isolated.Initialize(0,"map",null);
  for(var i=0;i<3;i++)d=isolated.Evaluate(Sample(i,false,false),stamp.AddMilliseconds(i*200));
  if(d.step?.id!="before-empty-step"||d.next.Count!=0||isolated.WatchIds().Contains("2"))throw new Exception("Fortress visit leaked an outside target before completion");
  for(var i=3;i<10;i++)d=isolated.Evaluate(Sample(i,true,false),stamp.AddMilliseconds(i*200));
  if(d.step?.id!="after-empty-step")throw new Exception("Completed fortress failed to release next visit");
  var visits=new GuideModule("visits","场所",Array.Empty<string>(),false,"",new(){S("coffin1","1") with{collectionVisit="coffins.test"},S("elsewhere","2"),S("coffin2","3") with{collectionVisit="coffins.test"}});
  var grouped=new FixedGuide(new GuideLibrary(1,"groups",new(){new("groups","","","","",new[]{"visits"})},new(){visits}));grouped.Initialize(0,"map",null);
  for(var i=0;i<3;i++)d=grouped.Evaluate(Sample(i,false,false),stamp.AddMilliseconds(i*200));
  if(d.step?.id!="coffin1"||d.next.Any(s=>s.id=="elsewhere")||grouped.CollectionVisitSteps(d.step).Length!=2)throw new Exception("Coffin visit preview leaked another site");
  for(var i=3;i<6;i++)d=grouped.Evaluate(Sample(i,true,false),stamp.AddMilliseconds(i*200));
  if(d.step?.id!="coffin2")throw new Exception("Collected first coffin sent player away from unfinished same-site loot");
  for(var i=6;i<9;i++){var sample=JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(i*200),hp=100,flags=new Dictionary<string,bool>{{"1",true},{"2",false},{"3",true}}});d=grouped.Evaluate(sample,stamp.AddMilliseconds(i*200));}
  if(d.step?.id!="elsewhere")throw new Exception("Completed coffin visit did not release next site");
  var phaseGoal=S("replacement","8") with{phaseFlags=new[]{"9"},instructionOnly=true};
  // Feedback 20261024-211033: known inactive phases stay incomplete and watched.
  foreach(var any in new[]{false,true}){
   var deferred=S("deferred","8") with{trackAcrossChapters=true,phaseFlags=any?null:new[]{"9"},phaseAnyFlags=any?new[]{"9","10"}:null};
   var fixture=l with{modules=new(){common with{steps=new(){S("a","1"),deferred}},branch with{coverageComplete=true,steps=new(){S("next","3")}}}};
   foreach(var known in new[]{false,true}){
    var dg=new FixedGuide(fixture);dg.Initialize(0,"map",null);
    var ff=new Dictionary<string,bool>{{"1",true},{"3",false},{"8",false},{"10",false}};if(known)ff["9"]=false;
    FixedDecision dd=null!;var ts=stamp.AddSeconds(500);
    void Feed(int start,int count){for(var j=start;j<start+count;j++){var at=ts.AddMilliseconds(j*200);dd=dg.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="map",flags=ff}),at);}}
    Feed(0,8);
    if(!known){if(dd.kind!="waiting"||dg.Module.id!="shared")throw new Exception("Unknown story phase bypassed chapter read gate");continue;}
    if(dd.step?.id!="next"||dg.Completed.Any(s=>s.id=="deferred")||!dg.WatchIds().Contains("9"))throw new Exception("Known inactive phase stalled progression or lost its revisit");
    ff["9"]=true;Feed(8,5);
    // Claude 2026-10-27 (user 22:0x): a phase revisit that becomes due while the player works in another section waits for it.
    if(dd.step?.id!="next")throw new Exception("Due phase revisit cut into the unfinished section");
    ff["3"]=true;Feed(13,5);
    if(dd.step?.id!="deferred")throw new Exception("Deferred phase did not dispatch after the section was collected");
    ff["8"]=true;Feed(18,5);
    if(dd.step?.id=="deferred"||!dg.Completed.Any(s=>s.id=="deferred"))throw new Exception("Completed phase revisit was not recorded or kept the guide");
   }
  }
  {
   // Ticket 20261126-175414-f8929393: a multi-step revisit chain (r1 -> r2 -> r3) waits for the initial busy section,
   // then runs all steps back-to-back without getting re-held behind the next section.
   var r1=S("rev-blaidd","91") with{trackAcrossChapters=true,phaseFlags=new[]{"90"}};
   var r2=S("rev-iji-talk","92") with{trackAcrossChapters=true,requires=new[]{"rev-blaidd"},phaseFlags=new[]{"90"}};
   var r3=S("rev-iji-bell","93") with{trackAcrossChapters=true,requires=new[]{"rev-iji-talk"},phaseFlags=new[]{"90"}};
   var sec1=new GuideModule("sec1","段一",new[]{"map"},true,"",new(){S("s1","1")});
   var sec2=new GuideModule("sec2","段二",new[]{"map"},true,"",new(){S("s2","2")});
   var revMod=new GuideModule("rev.chain","回访链",new[]{"map"},true,"",new(){r1,r2,r3});
   var rl=new GuideLibrary(1,"rc",new(){new("rc","rc","","","",new[]{"rev.chain","sec1","sec2"})},new(){revMod,sec1,sec2});
   var rg=new FixedGuide(rl);rg.Initialize(0,"map",null);rg.SelectModule("sec1");
   var rf=new Dictionary<string,bool>{{"1",false},{"2",false},{"90",true},{"91",false},{"92",false},{"93",false}};
   FixedDecision rd=null!;var rts=stamp.AddSeconds(520);int rtick=0;
   void RFeed(int cnt){for(var j=0;j<cnt;j++){var at=rts.AddMilliseconds(rtick++*200);rd=rg.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="map",flags=rf}),at);}}
   RFeed(5);if(rd.step?.id!="s1")throw new Exception("Revisit chain cut into initial unfinished section");
   rf["1"]=true;RFeed(6);if(rd.step?.id!="rev-blaidd")throw new Exception("Revisit chain head did not dispatch after initial section: "+rd.step?.id);
   rf["91"]=true;RFeed(6);if(rd.step?.id!="rev-iji-talk")throw new Exception("Revisit chain step 2 was re-held behind sec2 instead of continuing: "+rd.step?.id);
   rf["92"]=true;RFeed(6);if(rd.step?.id!="rev-iji-bell")throw new Exception("Revisit chain step 3 was re-held behind sec2 instead of continuing: "+rd.step?.id);
   rf["93"]=true;RFeed(6);if(rd.step?.id!="s2")throw new Exception("Completed revisit chain did not resume sec2: "+rd.step?.id);
  }
  {
   // Ticket 20261130-125157-e38a7a57: Dung Eater cell feed -> rune (flag 9504) -> relog-refresh armor (phaseFlags 9504, flag 400382)
   // previews upcoming chained steps in d.next, dispatches armor immediately upon looting rune, survives quit-to-title Reset(), and resumes sec2.
   var deFeed=S("de-feed","35009333") with{trackAcrossChapters=true,phaseFlags=new[]{"4249"}};
   var deRune=S("de-rune","9504") with{trackAcrossChapters=true,requires=new[]{"de-feed"},phaseFlags=new[]{"4249"}};
   var deArmor=S("de-armor","400382") with{trackAcrossChapters=true,requires=new[]{"de-rune"},phaseFlags=new[]{"9504"}};
   var sec1=new GuideModule("de.sec1","段一",new[]{"map"},true,"",new(){S("s1","1")});
   var sec2=new GuideModule("de.sec2","段二",new[]{"map"},true,"",new(){S("s2","2")});
   var revMod=new GuideModule("de.rev","回访",new[]{"m35_00_00_00"},false,"",new(){deFeed,deRune,deArmor});
   var rl=new GuideLibrary(1,"de",new(){new("de","de","","","",new[]{"de.rev","de.sec1","de.sec2"})},new(){revMod,sec1,sec2});
   var rg=new FixedGuide(rl);rg.Initialize(0,"map",null);rg.SelectModule("de.sec1");
   var rf=new Dictionary<string,bool>{{"1",false},{"2",false},{"4249",true},{"35009333",false},{"9504",false},{"400382",false}};
   FixedDecision rd=null!;var rts=stamp.AddSeconds(560);int rtick=0;
   void RFeed(int cnt){for(var j=0;j<cnt;j++){var at=rts.AddMilliseconds(rtick++*200);rd=rg.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m35_00_00_00",flags=rf}),at);}}
   RFeed(6);
   rf["1"]=true;RFeed(6);
   if(rd.step?.id!="de-feed"||!rd.next.Select(x=>x.id).SequenceEqual(new[]{"de-rune","de-armor"}))throw new Exception("Dung Eater chain did not preview de-rune and de-armor on de-feed: "+rd.step?.id+" ["+string.Join(",",rd.next.Select(x=>x.id))+"]");
   rf["35009333"]=true;RFeed(6);
   if(rd.step?.id!="de-rune"||!rd.next.Select(x=>x.id).SequenceEqual(new[]{"de-armor"}))throw new Exception("Dung Eater chain did not advance to de-rune with de-armor preview");
   rf["9504"]=true;RFeed(6);
   if(rd.step?.id!="de-armor")throw new Exception("Dung Eater armor did not dispatch immediately upon looting rune (9504): "+rd.step?.id);
   // Simulate quit-to-title reload (>3s sample gap triggers Reset(), preserving revisitHold)
   rts=rts.AddSeconds(15);RFeed(6);
   if(rd.step?.id!="de-armor")throw new Exception("Dung Eater armor was lost or held behind sec2 after quit-to-title reload: "+rd.step?.id);
   // Simulate full HUD process restart on busy sec2 after rune (9504) is already completed
   var rgFresh=new FixedGuide(rl);rgFresh.Initialize(0,"m35_00_00_00",null);rgFresh.SelectModule("de.sec2");
   FixedDecision rdFresh=null!;
   for(var j=0;j<6;j++){var at=rts.AddSeconds(30).AddMilliseconds(j*200);rdFresh=rgFresh.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m35_00_00_00",flags=rf}),at);}
   if(rdFresh.step?.id!="de-armor")throw new Exception("Dung Eater armor was held behind sec2 on fresh HUD restart: "+rdFresh.step?.id);
   rf["400382"]=true;RFeed(6);
   if(rd.step?.id!="s2")throw new Exception("Completed Dung Eater relog chain did not resume sec2: "+rd.step?.id);
  }

  {
   var boss=S("prepared-boss","30") with{revisitWhenFlags=new[]{"31"},unavailableUnless=new[]{"31"}};
   var prep=new FixedGuide(l with{modules=new(){common,branch,new GuideModule("event.revisits","events",Array.Empty<string>(),false,"",new(){boss})}});prep.Initialize(0,"map",null);
   for(int i=0;i<3;i++){var at=stamp.AddSeconds(140).AddMilliseconds(i*200);prep.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=new Dictionary<string,bool>{{"1",false},{"2",false},{"30",true},{"31",false}}}),at);}
   if(!prep.Completed.Any(s=>s.id==boss.id))throw new Exception("Preparation eligibility erased an already defeated boss");
   prep.Reset();for(int i=4;i<7;i++){var at=stamp.AddSeconds(140).AddMilliseconds(i*200);d=prep.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=new Dictionary<string,bool>{{"1",false},{"2",false},{"30",false},{"31",true}}}),at);}
   if(d.step?.id==boss.id)throw new Exception("Due revisit cut into the unfinished section");
   prep.Reset();for(int i=8;i<11;i++){var at=stamp.AddSeconds(140).AddMilliseconds(i*200);d=prep.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=new Dictionary<string,bool>{{"1",true},{"2",true},{"30",false},{"31",true}}}),at);}
   if(d.step?.id!=boss.id)throw new Exception("Prepared unfinished boss did not return as a real goal after the section");
  }
  var phaseLibrary=l with{modules=new(){common,branch,new GuideModule("event.revisits","events",Array.Empty<string>(),false,"",new(){phaseGoal})}};
  var phases=new FixedGuide(phaseLibrary);phases.Initialize(0,"map",null);
  for(int i=0;i<21;i++){
   var at=stamp.AddMilliseconds(i*200);bool active=i>=6;bool picked=i<6||i>=12&&i<18;
   // the current section is already collected here, so this tests the revisit's own life cycle (waiting is tested above)
   d=phases.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=new Dictionary<string,bool>{{"1",true},{"2",true},{"3",false},{"8",picked},{"9",active}}}),at);
   if(i==5&&phases.Completed.Any(x=>x.id=="replacement"))throw new Exception("Pre-phase true flag falsely completed replacement loot");
   if(i==11&&d.step?.id!="replacement")throw new Exception("Newly available reward did not become a real revisit goal");
   if(i==17&&(d.step?.id=="replacement"||!phases.Completed.Any(x=>x.id=="replacement")))throw new Exception("Revisit did not release original itinerary");
   if(i==20&&d.step?.id!="replacement")throw new Exception("Reset pickup was lost after previous completion");
  }
  GuardUnlockTests();
  var shipped=Load();Validate(shipped);VisitPlans.Load(shipped).Validate(shipped);
  if(shipped.modules.SelectMany(m=>m.steps).Any(s=>s.id=="revisit.fia-weathered-dagger")){
   var captured=System.Text.Json.Nodes.JsonNode.Parse(File.ReadAllText(Path.Combine(Hud.Root,"fixtures/tower-stall.json")))!;
   var stalled=new FixedGuide(shipped);stalled.Initialize(captured["saveSlot"]!.GetValue<int>(),"m11_10_00_00",null);stalled.SelectModule("continuation.liurnia-tower");
   for(int i=0;i<8;i++){var at=stamp.AddSeconds(180).AddMilliseconds(i*200);captured["at"]=at;d=stalled.Evaluate(JsonSerializer.SerializeToElement(captured),at);}
   if(d.step?.id!="revisit.fia-weathered-dagger"||stalled.Completed.Any(s=>s.id=="revisit.fia-cursemark"))throw new Exception("Actual tower save did not recover missing Roundtable dagger prerequisite");
   captured["flags"]!["400331"]=true;
   for(int i=8;i<16;i++){var at=stamp.AddSeconds(180).AddMilliseconds(i*200);captured["at"]=at;d=stalled.Evaluate(JsonSerializer.SerializeToElement(captured),at);}
   if(d.step?.id!="revisit.fia-dagger")throw new Exception("Real dagger acquisition did not hand off to D delivery");
   captured["flags"]!["11109625"]=true;
   for(int i=16;i<24;i++){var at=stamp.AddSeconds(180).AddMilliseconds(i*200);captured["at"]=at;d=stalled.Evaluate(JsonSerializer.SerializeToElement(captured),at);}
   if(d.kind!="prerequisites_pending")throw new Exception("Inactive future D dialogue masked known missing Fia prerequisites as unread: "+d.kind);
   // Ticket 20261213-224841-91aac22e: after handing Weathered Dagger to D (11109625=true) while Roundtable has not yet reloaded
   // (Event_4139 RestartOnRest has not yet set 4043/4126), deeproot.high-roots must hold at prerequisites_pending awaiting refresh
   // instead of jumping ahead to deeproot.12030800 (Fia's Champions) before Fia leaves Roundtable.
   var hr=new FixedGuide(shipped);hr.Initialize(0,"m11_10_00_00",null);hr.SelectModule("deeproot.high-roots");
   var hrFlags=shipped.modules.SelectMany(m=>m.steps).SelectMany(s=>Flags(s.plan).Concat(GuardFlags(s))).Where(x=>!x.StartsWith("geo|")).Distinct().ToDictionary(x=>x,x=>false);
   var hrGeo=shipped.modules.Single(m=>m.id=="deeproot.high-roots").steps.Where(s=>s.plan?.mode=="geometry_true").ToDictionary(s=>s.plan!.target,s=>true);
   foreach(var s in shipped.modules.Single(m=>m.id=="deeproot.high-roots").steps.TakeWhile(s=>s.id!="revisit.fia-weathered-dagger"))foreach(var fl in Flags(s.plan).Where(x=>!x.StartsWith("geo|")))hrFlags[fl]=true;
   hrFlags["4125"]=true;hrFlags["400331"]=true;hrFlags["400332"]=true;hrFlags["11109625"]=false;hrFlags["4043"]=false;hrFlags["400349"]=false;
   for(int i=0;i<6;i++){var at=stamp.AddSeconds(195).AddMilliseconds(i*200);d=hr.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m11_10_00_00",flags=hrFlags,geometry=hrGeo}),at);}
   if(d.step?.id!="revisit.fia-dagger")throw new Exception("deeproot.high-roots did not dispatch revisit.fia-dagger: "+d.kind+" "+d.step?.id);
   hrFlags["11109625"]=true;
   for(int i=6;i<14;i++){var at=stamp.AddSeconds(195).AddMilliseconds(i*200);d=hr.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m11_10_00_00",flags=hrFlags,geometry=hrGeo}),at);if(d.step?.id=="deeproot.12030800")throw new Exception("Post-dagger transition flashed Fia's Champions on tick "+i);}
   if(d.kind!="prerequisites_pending"||d.step!=null||!d.message.Contains("重载刷新"))throw new Exception("Post-dagger Roundtable refresh wait jumped ahead: "+d.kind+" "+d.step?.id+" "+d.message);
   hrFlags["4043"]=true;hrFlags["4126"]=true;hrFlags["4125"]=false;
   for(int i=14;i<22;i++){var at=stamp.AddSeconds(195).AddMilliseconds(i*200);d=hr.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m11_10_00_00",flags=hrFlags,geometry=hrGeo}),at);}
   if(d.step?.id!="revisit.d-remains")throw new Exception("Refreshed Roundtable did not dispatch revisit.d-remains: "+d.kind+" "+d.step?.id);
   hrFlags["400349"]=true;
   for(int i=22;i<28;i++){var at=stamp.AddSeconds(195).AddMilliseconds(i*200);d=hr.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m11_10_00_00",flags=hrFlags,geometry=hrGeo}),at);}
   if(d.step?.id!="revisit.fia-roundtable-farewell")throw new Exception("After D remains did not dispatch Fia farewell: "+d.kind+" "+d.step?.id);
   hrFlags["11109015"]=true;
   for(int i=28;i<34;i++){var at=stamp.AddSeconds(195).AddMilliseconds(i*200);d=hr.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m11_10_00_00",flags=hrFlags,geometry=hrGeo}),at);}
   if(d.step?.id!="deeproot.12030800")throw new Exception("After Fia farewell did not dispatch Fia's Champions: "+d.kind+" "+d.step?.id);
   // Skipping Roundtable Fia (e.g. post-Erdtree 4125=false, 400331=false, 11109625=false, 4043=true) must still reach deeproot.12030800 cleanly.
   var hrSkip=new FixedGuide(shipped);hrSkip.Initialize(0,"m12_03_00_00",null);hrSkip.SelectModule("deeproot.high-roots");
   var skipFlags=new Dictionary<string,bool>(hrFlags){["4125"]=false,["400331"]=false,["11109625"]=false,["4043"]=true,["4126"]=false,["400349"]=false,["11109015"]=false};
   for(int i=0;i<8;i++){var at=stamp.AddSeconds(205).AddMilliseconds(i*200);d=hrSkip.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m12_03_00_00",flags=skipFlags,geometry=hrGeo}),at);}
   if(d.step?.id!="deeproot.12030800")throw new Exception("Skipped Roundtable Fia stalled before Fia's Champions: "+d.kind+" "+d.step?.id);
  }
  if(shipped.modules.Any(m=>m.id=="liurnia.academy-gate")){
   if(shipped.modules.Single(m=>m.id=="liurnia.academy").catchUpOutsideMaps is {Length:>0}){
    var outside=new FixedGuide(shipped);outside.Initialize(0,"m60_35_45_00",null);outside.SelectModule("liurnia.academy");
    var flags=shipped.modules.SelectMany(m=>m.steps).SelectMany(s=>Flags(s.plan).Concat(GuardFlags(s))).Where(x=>!x.StartsWith("geo|")).Distinct().ToDictionary(x=>x,x=>false);flags["1034457100"]=true;
    for(int i=0;i<10;i++){var at=stamp.AddSeconds(210).AddMilliseconds(i*200);d=outside.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m60_35_45_00",flags}),at);}
    if(outside.Module.id!="liurnia.academy-gate"||d.step?.id!="liurnia.academy-gate.76206")throw new Exception("Exterior Academy selection skipped the main-gate visit");
    foreach(var s in outside.Module.steps)foreach(var gateFlag in Flags(s.plan))flags[gateFlag]=true;
    for(int i=10;i<24;i++){var at=stamp.AddSeconds(210).AddMilliseconds(i*200);d=outside.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m60_35_46_00",flags}),at);}
    if(shipped.modules.Any(m=>m.id=="liurnia.frenzied-burst-early"&&m.steps.Count>0)&&outside.Profile.modules.Contains("liurnia.frenzied-burst-early")){
     if(outside.Module.id!="liurnia.frenzied-burst-early")throw new Exception("Main-gate sweep failed to reach early Frenzied Burst detour");
     foreach(var s in outside.Module.steps)foreach(var earlyFlag in Flags(s.plan))flags[earlyFlag]=true;
     for(int i=24;i<40;i++){var at=stamp.AddSeconds(210).AddMilliseconds(i*200);d=outside.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m60_35_46_00",position=new{x=-93.003f,y=321.74f,z=-32.954f},flags}),at);}
    }
    if(outside.Module.id!="liurnia.academy"||d.step?.id!="liurnia.academy.14007000")throw new Exception("Completed main-gate visit did not resume Academy entrance");
   }
   var local=new FixedGuide(shipped);local.Initialize(0,"m14_00_00_00",null);local.SelectModule("liurnia.academy");
   var f=shipped.modules.SelectMany(m=>m.steps).SelectMany(s=>Flags(s.plan).Concat(GuardFlags(s))).Where(x=>!x.StartsWith("geo|")).Distinct().ToDictionary(x=>x,x=>false);
   foreach(var id in new[]{"1034457100","76206","1035457000","1035469205"})f[id]=true;
   for(int i=0;i<4;i++){var at=stamp.AddSeconds(120).AddMilliseconds(i*200);d=local.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m14_00_00_00",position=new{x=0,y=50,z=0},flags=f}),at);}
   if(d.step?.id=="liurnia.academy-gate.7607")throw new Exception("New distant NPC revisit interrupted an unfinished local visit");
   foreach(var s in local.Module.steps)foreach(var id in Flags(s.plan))f[id]=true;
   for(int i=5;i<9;i++){var at=stamp.AddSeconds(120).AddMilliseconds(i*200);d=local.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m14_00_00_00",position=new{x=0,y=50,z=0},flags=f}),at);}
   if(d.step?.id!="liurnia.academy-gate.7607")throw new Exception("Eligible Yura revisit was lost after finishing local sweep");
  }
  {
   var lake=new FixedGuide(shipped);lake.Initialize(0,"m60_38_40_00",null);lake.SelectModule("liurnia.lakeside");
   var flags=shipped.modules.SelectMany(m=>m.steps).SelectMany(s=>Flags(s.plan).Concat(GuardFlags(s))).Where(f=>!f.StartsWith("geo|")).Distinct().ToDictionary(f=>f,f=>false);
   foreach(var s in lake.Module.steps)foreach(var f in Flags(s.plan))flags[f]=true;
   flags["400130"]=false;flags["1036419209"]=false;flags["400410"]=false;
   for(int i=0;i<12;i++){var at=stamp.AddSeconds(90).AddMilliseconds(i*200);d=lake.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m60_38_40_00",position=new{x=49.031105,y=237.88422,z=116.08719},flags}),at);}
   var nextAfterLakeside=lake.Profile.modules[Array.IndexOf(lake.Profile.modules,"liurnia.lakeside")+1];
   var firstReadyAfterLakeside=shipped.modules.Single(m=>m.id==nextAfterLakeside).steps.First(s=>s.status=="ready").id;
   if(lake.Module.id!=nextAfterLakeside||d.step?.id!=firstReadyAfterLakeside)throw new Exception("Known inactive Latenna phase stalled at chapter read instead of next visit: got "+lake.Module.id+" / "+d.step?.id);
   if(lake.Completed.Any(s=>s.id=="liurnia.lakeside.latenna-recruit"))throw new Exception("Deferred Latenna recruitment falsely completed");
   if(!lake.WatchIds().Contains("400130"))throw new Exception("Deferred Latenna prerequisite no longer watched");
  }
  {
   var compoundGoal=S("guarded","10") with{unavailableWhenAll=new[]{"20","!21"}};
   var guardModule=common with{steps=new(){compoundGoal,S("next","11")}};var guardGuide=new FixedGuide(l with{modules=new(){guardModule,branch}});guardGuide.Initialize(0,"map",null);
   var f=new Dictionary<string,bool>{{"10",false},{"11",false},{"20",true}};
   void Feed(int offset){for(int i=0;i<3;i++){var at=stamp.AddSeconds(50).AddMilliseconds((offset+i)*200);guardGuide.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=f}),at);}}
   Feed(0);if(guardGuide.IsUnavailable(compoundGoal)||!guardGuide.WatchIds().Contains("21"))throw new Exception("Unknown conjunct treated as false or omitted from watch");
   f["21"]=false;Feed(3);if(!guardGuide.IsUnavailable(compoundGoal))throw new Exception("Active conjunct did not defer unavailable story");
   f["21"]=true;Feed(6);if(guardGuide.IsUnavailable(compoundGoal))throw new Exception("Resolved conjunct did not restore story");
   f["10"]=true;f["21"]=false;Feed(9);if(guardGuide.IsUnavailable(compoundGoal)||!guardGuide.Completed.Any(s=>s.id=="guarded"))throw new Exception("Completed story lost after availability changed");
  }
  // Completing the village while Millicent is deferred must enter real content,
  // without marking the deferred boss done or depending on its post-boss phase.
  var windmillModId=shipped.modules.Single(m=>m.steps.Any(s=>s.id=="altus.windmill.530325")).id;
  var windmill=new FixedGuide(shipped);windmill.Initialize(0,"m60_42_54_00",null);windmill.SelectModule(windmillModId);
  var windmillFlags=shipped.modules.SelectMany(m=>m.steps).SelectMany(s=>Flags(s.plan).Concat(GuardFlags(s))).Where(id=>!id.StartsWith("geo|")).Distinct().ToDictionary(id=>id,id=>true);
  var windmillGeo=shipped.modules.SelectMany(m=>m.steps).SelectMany(s=>Flags(s.plan)).Where(id=>id.StartsWith("geo|")).Distinct().ToDictionary(id=>id[4..],id=>true);
  var profOrder=shipped.guides.Single(g=>g.id==shipped.defaultGuideId).modules;
  var southIdx=Array.IndexOf(profOrder,"altus.south-windmill");
  var southWindmillFirst=profOrder.Skip(southIdx).Select(id=>shipped.modules.Single(m=>m.id==id)).SelectMany(m=>m.steps).First(s=>s.status=="ready");
  foreach(var f in new[]{"1038519257","530325","76313","1042559205"}.Concat(Flags(southWindmillFirst.plan)))if(!f.StartsWith("geo|"))windmillFlags[f]=false;
  for(int i=0;i<30&&d.step?.id!=southWindmillFirst.id;i++){var at=stamp.AddMilliseconds(i*200);d=windmill.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=windmillFlags,geometry=windmillGeo}),at);}
  if(d.step?.id!=southWindmillFirst.id||windmill.Completed.Any(s=>s.id=="altus.windmill.530325"))throw new Exception("Deferred Windmill boss blocked continuation or was falsely completed: got "+windmill.Module.id+" / "+d.step?.id);
  var sweepIds=new[]{"altus.battleground-approach","altus.highway-watchtower","altus.hermit-merchant"}.Where(id=>Array.IndexOf(profOrder,id)>=0).OrderBy(id=>Array.IndexOf(profOrder,id)).ToArray();
  if(sweepIds.Length==3&&sweepIds.All(id=>shipped.modules.Any(m=>m.id==id))){
   var sweep=sweepIds.SelectMany(id=>shipped.modules.Single(m=>m.id==id).steps).Where(s=>s.status=="ready").ToArray();
   var sweepGuide=new FixedGuide(shipped);sweepGuide.Initialize(0,"m60_42_54_00",null);sweepGuide.SelectModule(sweepIds[0]);
   var sweepFlags=new Dictionary<string,bool>(windmillFlags);foreach(var f in Flags(southWindmillFirst.plan))if(!f.StartsWith("geo|"))sweepFlags[f]=true;foreach(var step in sweep)foreach(var flag in Flags(step.plan))if(!flag.StartsWith("geo|"))sweepFlags[flag]=false;
   // The fixture represents Melina still accompanying the player before the capital.
   // Supply every guard explicitly; missing guards must keep runtime state unknown.
   foreach(var step in sweep.Where(s=>s.id.StartsWith("melina."))){foreach(var f in GuardFlags(step))sweepFlags[f]=false;foreach(var f in step.unavailableUnless??Array.Empty<string>())sweepFlags[f]=true;}
   var tick=0;
   foreach(var step in sweep){
    for(int j=0;j<200;j++){var at=stamp.AddSeconds(100).AddMilliseconds(tick++*200);d=sweepGuide.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=sweepFlags,geometry=windmillGeo}),at);if(d.step?.id==step.id)break;}
    if(d.step?.id!=step.id)throw new Exception("Altus continuous sweep stopped or reordered at "+step.id+"; got "+sweepGuide.Module.id+" / "+d.step?.id);
    foreach(var flag in Flags(step.plan))if(!flag.StartsWith("geo|"))sweepFlags[flag]=true;
   }
  }
  var alternatives=new FixedGuide(phaseLibrary with{modules=new(){common,branch,new GuideModule("event.revisits","events",Array.Empty<string>(),false,"",new(){phaseGoal with{phaseAnyFlags=new[]{"10","11"}}})}});alternatives.Initialize(0,"map",null);
  if(shipped.modules.Any(m=>m.id=="liurnia.completion-return")){
   var returnGuide=new FixedGuide(shipped);returnGuide.Initialize(0,"m60_43_50_00",null);returnGuide.SelectModule("outskirts.south-church");
   var allFlags=shipped.modules.SelectMany(m=>m.steps).SelectMany(s=>Flags(s.plan).Concat(GuardFlags(s))).Where(id=>!id.StartsWith("geo|")).Distinct().ToDictionary(id=>id,id=>true);
   var allGeo=shipped.modules.SelectMany(m=>m.steps).SelectMany(s=>Flags(s.plan)).Where(id=>id.StartsWith("geo|")).Distinct().ToDictionary(id=>id[4..],id=>true);
   var roadSteps=shipped.modules.Single(m=>m.id=="liurnia.roads-end").steps;foreach(var step in roadSteps)foreach(var id in Flags(step.plan)){if(id.StartsWith("geo|"))allGeo[id[4..]]=false;else allFlags[id]=false;}allFlags["60846"]=false;
   foreach(var f in new[]{"110","35009360","11009260"})allFlags[f]=false;
   var clockTick=0;var currentMap="m60_43_50_00";var currentPosition=new{x=-110f,y=910f,z=-55f};
   void FeedReturn(int count){for(int i=0;i<count;i++){var at=stamp.AddSeconds(200).AddMilliseconds(clockTick++*200);d=returnGuide.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map=currentMap,position=currentPosition,flags=allFlags,geometry=allGeo}),at);}}
   FeedReturn(6);if(d.step?.id!="outskirts.60846")throw new Exception("Capital completion skipped final Melina objective");
   allFlags["60846"]=true;for(int w=0;w<80&&d.step?.id!="liurnia.roads-end.73003";w++)FeedReturn(1);if(d.step?.id!="liurnia.roads-end.73003")throw new Exception("Capital did not dispatch unfinished Liurnia catch-up: "+returnGuide.Module.id+" / "+d.kind+" / "+d.step?.id+" / "+d.message);
   currentMap="m30_03_00_00";currentPosition=new{x=16.752f,y=218.8f,z=-24.031f};
   foreach(var step in roadSteps){FeedReturn(6);if(d.step?.id!=step.id)throw new Exception("Road's End sequence mismatch: "+step.id+" -> "+d.step?.id);foreach(var id in Flags(step.plan)){if(id.StartsWith("geo|"))allGeo[id[4..]]=true;else allFlags[id]=true;}}
   // User 2026-10-26 ("利耶尼亚补漏" stuck -> 修): after its catch-ups the empty return visit no longer waits for future content; it hands over
   // to the following modules. It must still neither loop back into the finished catch-up nor stay parked on the empty visit.
   FeedReturn(15);if(returnGuide.Module.id is "liurnia.roads-end" or "liurnia.completion-return"||d.step?.id is string again&&roadSteps.Any(s=>s.id==again))throw new Exception("Completed catch-up looped or stayed parked on the empty return visit: "+returnGuide.Module.id+" / "+d.kind);
  }
  if(shipped.modules.Any(m=>m.id=="liurnia.lakeside")){
   var taskFlags=shipped.modules.SelectMany(m=>m.steps).SelectMany(s=>Flags(s.plan).Concat(GuardFlags(s))).Where(id=>!id.StartsWith("geo|")).Distinct().ToDictionary(id=>id,id=>true);
   var taskGeo=shipped.modules.SelectMany(m=>m.steps).SelectMany(s=>Flags(s.plan)).Where(id=>id.StartsWith("geo|")).Distinct().ToDictionary(id=>id[4..],id=>true);
   taskFlags["300"]=false;taskFlags["1045527000"]=false;taskFlags["1042527000"]=false;taskFlags["60846"]=false;
   foreach(var f in new[]{"110","35009360","11009260"})taskFlags[f]=false;
   var taskGuide=new FixedGuide(shipped);taskGuide.Initialize(0,"m60_43_50_00",null);taskGuide.SelectModule("outskirts.south-church");int taskTick=0;FixedDecision taskDecision=null!;
   void FeedTask(int count){for(int j=0;j<count;j++){var at=stamp.AddSeconds(300).AddMilliseconds(taskTick++*200);taskDecision=taskGuide.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m60_43_50_00",position=new{x=-110,y=910,z=-55},flags=taskFlags,geometry=taskGeo}),at);}}
   FeedTask(6);taskFlags["60846"]=true;for(int w=0;w<80&&taskDecision.step?.id!="outskirts.1045527000";w++)FeedTask(1);if(taskDecision.step?.id!="outskirts.1045527000")throw new Exception("First capital ledge was not dispatched: "+taskGuide.Module.id+" / "+taskDecision.step?.id);
   taskFlags["1045527000"]=true;for(int w=0;w<40&&Array.IndexOf(shipped.guides.Single(g=>g.id==shipped.defaultGuideId).modules,taskGuide.Module.id)<Array.IndexOf(shipped.guides.Single(g=>g.id==shipped.defaultGuideId).modules,"liurnia.completion-return");w++)FeedTask(1);{var prof=shipped.guides.Single(g=>g.id==shipped.defaultGuideId).modules;if(Array.IndexOf(prof,taskGuide.Module.id)<Array.IndexOf(prof,"liurnia.completion-return")||taskDecision.step?.id is "outskirts.1045527000")throw new Exception("Capital ledge detour failed to resume Liurnia hub: "+taskGuide.Module.id);}
   taskFlags["60846"]=false;taskFlags["400130"]=false;taskFlags["4103"]=false;taskFlags["1051587800"]=false;taskFlags["1036419209"]=false;taskFlags["400410"]=false;
   taskGuide=new FixedGuide(shipped);taskGuide.Initialize(0,"m60_43_50_00",null);taskGuide.SelectModule("outskirts.south-church");FeedTask(6);if(taskDecision.step?.id!="outskirts.60846")throw new Exception("Latenna revisit activated before right medallion");
   // Claude 2026-10-27 (user 22:0x): the Latenna revisit waits until the section the player is in is collected, then comes next.
   taskFlags["400130"]=true;FeedTask(10);if(taskDecision.step?.id is "liurnia.lakeside.latenna-recruit"||taskDecision.step==null)throw new Exception("Latenna revisit cut into the unfinished section");
   foreach(var f in taskGuide.Module.steps.SelectMany(s=>Flags(s.plan))){if(f.StartsWith("geo|"))taskGeo[f[4..]]=true;else taskFlags[f]=true;}
   FeedTask(10);if(taskDecision.step?.id!="liurnia.lakeside.latenna-recruit")throw new Exception("New medallion did not activate the actual Latenna revisit after the section");
   taskFlags["400410"]=true;FeedTask(6);if(taskDecision.step?.id!="liurnia.lakeside.latenna-recruit")throw new Exception("Fallback ashes incorrectly completed Latenna recruitment");
   // the section is already collected here, so finishing Latenna hands over to the next chapter (a reset) and needs fresh readings
   taskFlags["1036419209"]=true;FeedTask(12);if(taskDecision.step?.id=="liurnia.lakeside.latenna-recruit"||!taskGuide.Completed.Any(s=>s.id=="liurnia.lakeside.latenna-recruit"))throw new Exception("Latenna reward failed to release the guide: step="+taskDecision.step?.id+" kind="+taskDecision.kind+" module="+taskGuide.Module.id+" done="+taskGuide.Completed.Any(s=>s.id=="liurnia.lakeside.latenna-recruit")+" msg="+taskDecision.message);
  }
  // the current section is collected here, so only the alternative prerequisites decide (waiting is tested with the revisits above)
  for(int i=0;i<12;i++){var at=stamp.AddMilliseconds(i*200);d=alternatives.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=new Dictionary<string,bool>{{"1",true},{"2",true},{"3",false},{"8",false},{"9",true},{"10",false},{"11",i>=6}}}),at);if(i==5&&d.step?.id=="replacement")throw new Exception("Reward unlocked without any alternative prerequisite");}
  if(d.step?.id!="replacement")throw new Exception("Alternate first quest item failed to unlock followup");
  var orderedStory=new FixedGuide(shipped);orderedStory.Initialize(0,"m10_00_00_00",null);orderedStory.SelectModule("stormveil.godrick");
  var preStory=orderedStory.Module.steps.TakeWhile(s=>s.id!="stormveil.godrick").ToArray();
  var storyFlags=shipped.modules.SelectMany(m=>m.steps).SelectMany(s=>Flags(s.plan).Concat(GuardFlags(s))).Where(id=>!id.StartsWith("geo|")).Distinct().ToDictionary(id=>id,id=>true);
  storyFlags["10000800"]=false;foreach(var s in preStory){foreach(var id in Flags(s.plan))storyFlags[id]=false;foreach(var id in s.unavailableIf??Array.Empty<string>())storyFlags[id]=false;}
  for(int i=0;i<6;i++){var at=stamp.AddMilliseconds(i*200);d=orderedStory.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=storyFlags}),at);}
  if(d.step?.id is not ("story.godrick.roderika-at-roundtable" or "story.godrick.roderika-hewg")||!d.step.instructionOnly)throw new Exception("Godrick bypassed initial spirit tuning story goal: got "+d.kind+" / "+d.step?.id);
  foreach(var s in preStory)foreach(var id in Flags(s.plan))storyFlags[id]=true;
  for(int i=6;i<12;i++){var at=stamp.AddMilliseconds(i*200);d=orderedStory.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=storyFlags}),at);}
  if(d.step?.id!="stormveil.godrick")throw new Exception("Completed pre-boss story failed to release Godrick");
  var blood=new FixedGuide(shipped);blood.Initialize(0,"m10_00_00_00",null);blood.SelectModule("stormveil.basement");
  if(!blood.WatchIds().Contains("10000764"))throw new Exception("Bloodstain playback not watched");
  for(int i=0;i<6;i++){var at=stamp.AddMilliseconds(i*200);blood.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=new Dictionary<string,bool>{{"10000764",i>=3}}}),at);if(i<5&&blood.BloodstainViewed)throw new Exception("Bloodstain confirmed before stable playback completion");}
  if(!blood.BloodstainViewed)throw new Exception("Bloodstain completion not detected");
  blood.Initialize(1,"m10_00_00_00",null);if(blood.BloodstainViewed)throw new Exception("Bloodstain state leaked across characters");
  var rogCheck=new FixedGuide(shipped);rogCheck.Initialize(0,"m10_00_00_00",null);rogCheck.SelectModule("stormveil.missed-collection");
  if(!rogCheck.WatchIds().Contains("10002164"))throw new Exception("Rogier Margit summon flag 10002164 not watched in stormveil.missed-collection");
  for(int i=0;i<6;i++){var at=stamp.AddSeconds(5).AddMilliseconds(i*200);rogCheck.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=new Dictionary<string,bool>{{"10002164",i>=3}}}),at);if(i<5&&rogCheck.RogierMargitSummonStuck)throw new Exception("Rogier summon-stuck fired before 3 stable samples");}
  if(!rogCheck.RogierMargitSummonStuck)throw new Exception("Rogier Margit summon-stuck flag 10002164 not detected");
  for(int i=6;i<9;i++){var at=stamp.AddSeconds(5).AddMilliseconds(i*200);rogCheck.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=new Dictionary<string,bool>{{"10002164",false}}}),at);}
  if(rogCheck.RogierMargitSummonStuck)throw new Exception("Rogier summon-stuck flag 10002164 did not clear after reload");
  var buildStep=S("build-upgrade","1") with{plan=new("强化猎犬长牙","weapon_upgrade","8030000:3","fixture",""),buildWeaponBaseId=8030000};
  var buildModule=common with{steps=new(){buildStep,S("build-next","2") with{storyRequires=new[]{buildStep.id}}}};var buildGuide=new FixedGuide(l with{modules=new(){buildModule,branch}});buildGuide.Initialize(0,"map",null);
  for(int i=0;i<3;i++){var at=stamp.AddSeconds(20).AddMilliseconds(i*200);d=buildGuide.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,preparation=new{known=true,equipmentIds=new uint[]{10000004}},flags=new Dictionary<string,bool>{{"2",false}}}),at);}
  if(d.step?.id!="build-next"||buildGuide.Completed.Any(s=>s.id==buildStep.id)||!buildGuide.IsUnavailable(buildStep))throw new Exception("Other build was forced to upgrade Fang or falsely marked upgraded");
  var detourModule=new GuideModule("detour","临时回访",Array.Empty<string>(),true,"",new(){S("detour-boss","3"),S("other-boss","4")},temporaryRevisit:true);
  var detours=new FixedGuide(new GuideLibrary(1,"detours",new(){new("detours","","","","",new[]{"shared","detour"})},new(){common,detourModule}));detours.Initialize(0,"map",null);
  JsonElement DetourSample(int i,bool boss)=>JsonSerializer.SerializeToElement(new{at=stamp.AddSeconds(30).AddMilliseconds(i*200),hp=100,flags=new Dictionary<string,bool>{{"1",true},{"2",false},{"3",boss},{"4",false}}});
  for(int i=0;i<3;i++)d=detours.Evaluate(DetourSample(i,false),stamp.AddSeconds(30).AddMilliseconds(i*200));
  detours.SelectModule("detour");for(int i=3;i<6;i++)d=detours.Evaluate(DetourSample(i,false),stamp.AddSeconds(30).AddMilliseconds(i*200));if(detours.Module.id!="detour"||detours.progress.returnToStep!="b")throw new Exception("Detour failed to retain original target");
  for(int i=6;i<12;i++)d=detours.Evaluate(DetourSample(i,true),stamp.AddSeconds(30).AddMilliseconds(i*200));if(detours.Module.id!="shared"||d.step?.id!="b"||detours.ReturnHint!=""||detours.Completed.Any(s=>s.id=="other-boss"))throw new Exception("Boss completion failed to auto-resume original target");
  var temp=Path.GetFullPath(Path.Combine(Hud.Root,"slot-tests-"+Guid.NewGuid().ToString("N")));Directory.CreateDirectory(temp);
  var geoA=S("geo-a","map:1:1") with{plan=new("pickup a","geometry_true","map:1:1","fixture","")};
  var geoB=S("geo-b","map:1:2") with{plan=new("pickup b","geometry_true","map:1:2","fixture","")};
  var streaming=new FixedGuide(l with{modules=new(){common with{steps=new(){geoA,geoB,S("after-geo","2")}},branch}});streaming.Initialize(0,"map",null);
  JsonElement Stream(int i,bool? a,bool? b)=>JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(i*200),hp=100,map=i<3?"map":"neighbor",geometry=new Dictionary<string,bool?>{{"map:1:1",a},{"map:1:2",b}},flags=new Dictionary<string,bool>{{"2",false}}});
  for(int i=0;i<3;i++)d=streaming.Evaluate(Stream(i,true,false),stamp.AddMilliseconds(i*200));if(d.step?.id!="geo-b")throw new Exception("Geometry initial selection failed");
  for(int i=3;i<6;i++)d=streaming.Evaluate(Stream(i,null,null),stamp.AddMilliseconds(i*200));if(d.step?.id!="geo-b"||!streaming.Completed.Any(s=>s.id=="geo-a"))throw new Exception("Streaming loss changed goal or forgot confirmed collection");
  streaming.Reset();for(int i=6;i<9;i++)d=streaming.Evaluate(Stream(i,null,false),stamp.AddMilliseconds(i*200));if(d.step?.id!="geo-b")throw new Exception("Short read gap lost geometry confirmation");
  for(int i=9;i<12;i++)d=streaming.Evaluate(Stream(i,false,false),stamp.AddMilliseconds(i*200));if(d.step?.id!="geo-a")throw new Exception("Verified rollback failed to reconcile");
  streaming.Initialize(1,"map",null);if(streaming.observedGeometry.Count!=0||streaming.Completed.Any())throw new Exception("Geometry confirmation crossed roles");
  var savedLatch=DoorTopology.SwapLatchForTest(Path.Combine(temp,"door-latch.json"));
  try{
   var path=Path.Combine(temp,"progress.json");var roles=new FixedGuide(l,path);roles.Initialize(0,"map",null);roles.SelectModule("stars");roles.progress=roles.progress with{preferredStep="c",pendingReviews=new(){"shared"},returnAfterStep="c",returnToModule="shared",storyAcknowledgements=new(){"role0"}};roles.Save();roles.stable["a"]=true;roles.samples["a"]=(true,3);
   roles.Initialize(1,"map","1");if(roles.Module.id!="shared"||roles.progress.preferredStep!=null||roles.progress.pendingReviews!=null||roles.ReturnHint!=""||roles.progress.storyAcknowledgements!=null||roles.Completed.Any())throw new Exception("New slot inherited old character state");
   roles.Select("explore");roles.progress=roles.progress with{preferredStep="b"};roles.Save();roles.Initialize(0,"map",null);
   if(roles.Module.id!="stars"||roles.progress.preferredStep!="c"||roles.ReturnHint==""||roles.progress.storyAcknowledgements?.Single()!="role0")throw new Exception("Returning character lost own progress");
   var restored=new FixedGuide(l,path);restored.Initialize(1,"map",null);if(restored.Profile.id!="explore"||restored.progress.preferredStep!="b")throw new Exception("Per-slot persistence failed across restart");
   var testDoor=new DoorSource("door:reset-test","map",new float[]{0,0,0},0,2,4,"1");
   File.WriteAllText(DoorTopology.LatchFile,"{\"0\":[\"door:reset-test\"],\"1\":[\"door:reset-test\"]}");
   using(var open0=JsonDocument.Parse("{\"saveSlot\":0,\"flags\":{\"1\":true}}"))if(DoorTopology.Resolve(testDoor,open0.RootElement).state!="open")throw new Exception("Live open door failed");
   using(var open1=JsonDocument.Parse("{\"saveSlot\":1,\"flags\":{\"1\":true}}"))if(DoorTopology.Resolve(testDoor,open1.RootElement).state!="open")throw new Exception("Live open door failed");
   restored.ResetCurrentSlot();if(restored.progress.preferredStep!=null||restored.progress.pendingReviews!=null)throw new Exception("New journey reset retained old route state");
   using(var closed1=JsonDocument.Parse("{\"saveSlot\":1,\"flags\":{\"1\":false}}"))if(DoorTopology.Resolve(testDoor,closed1.RootElement).state!="closed")throw new Exception("Live closed door resolved open on reset slot");
   using(var closed0=JsonDocument.Parse("{\"saveSlot\":0,\"flags\":{\"1\":false}}"))if(DoorTopology.Resolve(testDoor,closed0.RootElement).state!="closed")throw new Exception("Live closed door resolved open from legacy latch");
   using(var latchDoc=JsonDocument.Parse(File.ReadAllText(DoorTopology.LatchFile)))if(latchDoc.RootElement.TryGetProperty("1",out _)||!latchDoc.RootElement.TryGetProperty("0",out _))throw new Exception("ResetCurrentSlot legacy latch cleanup mismatch");
   restored.Initialize(0,"map",null);if(restored.Module.id!="stars")throw new Exception("Reset touched another character");
   restored.Initialize(null,"map",null);if(restored.CurrentSlot!=0)throw new Exception("Unknown slot overwrote character identity");
   // These interaction guards use wall-clock freshness; earlier large-library
   // regressions must not make this newly constructed fixture look stale.
   stamp=DateTimeOffset.UtcNow;
   var skipFile=Path.Combine(temp,"manual.json");var manual=new FixedGuide(l,skipFile);manual.Initialize(0,"map",null);
   for(int i=0;i<3;i++)manual.Evaluate(Sample(i,false,false),stamp.AddMilliseconds(i*200));
   if(manual.SkipManually("a",1)||!manual.SkipManually("a",0)||manual.Completed.Any())throw new Exception("Manual skip identity/evidence separation failed");
   d=manual.Evaluate(Sample(3,false,false),stamp.AddMilliseconds(600));if(d.step?.id!="b")throw new Exception("Manual skip did not advance");
   manual.Initialize(1,"map",null);if(manual.ManualSkipped.Length!=0)throw new Exception("Manual skip leaked into second role");
   var resumedManual=new FixedGuide(l,skipFile);resumedManual.Initialize(0,"map",null);if(resumedManual.ManualSkipped.Single().id!="a")throw new Exception("Manual skip lost on restart");
   if(resumedManual.UndoManualSkip("a",1)||!resumedManual.UndoManualSkip("a",0))throw new Exception("Manual undo identity failure");
   for(int i=4;i<7;i++)d=resumedManual.Evaluate(Sample(i,false,false),stamp.AddMilliseconds(i*200));if(d.step?.id!="a")throw new Exception("Undo did not restore original target");
   // Undoing a skip on a LATER module must not jump forward past the current unfinished module (e.g. farum.sweep after liurnia.academy).
   var laterSkip=new FixedGuide(l,Path.Combine(temp,"later-skip.json"));laterSkip.Initialize(0,"map",null);laterSkip.progress=laterSkip.progress with{moduleId="shared",manualSkips=new(){"c"}};
   if(!laterSkip.UndoManualSkip("c",0)||laterSkip.ManualSkipped.Any()||laterSkip.Module.id!="shared")throw new Exception("UndoManualSkip jumped forward to a later module past an unfinished current module");
   var manualGate=new FixedGuide(l with{modules=new(){common with{steps=new(){S("a","1"),S("b","2") with{irreversibleCheckpoint=new("world",true,new[]{"a"},"warning")}}},branch}});manualGate.Initialize(0,"map",null);
   for(int i=0;i<3;i++)manualGate.Evaluate(Sample(i,false,false),stamp.AddMilliseconds(i*200));manualGate.SkipManually("a",0);
   d=manualGate.Evaluate(Sample(3,false,false),stamp.AddMilliseconds(600));if(d.kind!="irreversible_pending")throw new Exception("Manual skip bypassed irreversible detection");
   // Ticket ext-20261214-000101-b073c313: skipping prerequisite 'a' cascades to downstream requires chain 'b'->'c' instead of deadlocking in prerequisites_pending,
   // keeps Completed empty & PrerequisitesMet false, and restores the full chain when UndoManualSkip('a') is invoked.
   {var stepA=S("a","1");var stepB=S("b","2") with{requires=new[]{"a"}};var stepC=S("c","3") with{requires=new[]{"b"}};var stepNext=S("d","4");
    var mChain=new GuideModule("chain","链条",new[]{"map"},true,"",new(){stepA,stepB,stepC});
    var mNext=new GuideModule("after","后续",new[]{"map"},true,"",new(){stepNext});
    var chainLib=new GuideLibrary(1,"ranni",new(){new("ranni","群星","群星时代","全收集","",new[]{"chain","after"})},new(){mChain,mNext});
    var cg=new FixedGuide(chainLib,Path.Combine(temp,"cascade-skip.json"));cg.Initialize(0,"map",null);
    JsonElement ChainSample(int idx,bool fa,bool fb=false,bool fc=false,bool fd=false)=>JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(idx*200),hp=100,maxHp=100,saveSlot=0,map="map",position=new{x=0,y=0,z=0},flags=new Dictionary<string,bool>{{"1",fa},{"2",fb},{"3",fc},{"4",fd}}});
    for(int i=0;i<3;i++)d=cg.Evaluate(ChainSample(i,false),stamp.AddMilliseconds(i*200));
    if(d.step?.id!="a")throw new Exception("Cascade skip fixture did not start on 'a': "+d.step?.id);
    if(!cg.SkipManually("a",0))throw new Exception("Cascade skip fixture failed to skip 'a'");
    for(int i=3;i<6;i++)d=cg.Evaluate(ChainSample(i,false),stamp.AddMilliseconds(i*200));
    if(d.step?.id!="d"||d.kind!="active")throw new Exception("Manual skip of prerequisite deadlocked instead of cascading to downstream requires: "+d.kind+"/"+d.step?.id);
    if(cg.Completed.Any()||cg.PrerequisitesMet(stepB)||cg.PrerequisitesMet(stepC))throw new Exception("Cascade skip forged completion or satisfied PrerequisitesMet");
    if(!cg.UndoManualSkip("a",0))throw new Exception("Cascade skip fixture UndoManualSkip failed");
    for(int i=6;i<9;i++)d=cg.Evaluate(ChainSample(i,false),stamp.AddMilliseconds(i*200));
    if(d.step?.id!="a"||cg.Module.id!="chain")throw new Exception("UndoManualSkip did not restore cascaded chain: "+cg.Module.id+"/"+d.step?.id);
    for(int i=9;i<12;i++)d=cg.Evaluate(ChainSample(i,true),stamp.AddMilliseconds(i*200));
    if(d.step?.id!="b")throw new Exception("Completing 'a' after undo did not advance to 'b': "+d.step?.id);}
   manual.Initialize(0,"map",null);manual.ResetCurrentSlot();if(manual.ManualSkipped.Any())throw new Exception("New journey retained manual skips");

    {var prof=l.guides.Single(g=>g.id==l.defaultGuideId);var first=prof.modules[0];var moved=prof.modules[^1];var rl=l with{relocations=new(){new("t-move",moved,first)}};var rf=Path.Combine(temp,"reloc.json");
     File.WriteAllText(rf,JsonSerializer.Serialize(new FixedProgress(prof.id,moved,null,null)));
     var r1=new FixedGuide(rl,rf);if(r1.Module.id!=first)throw new Exception("Relocated module did not resume at its old position");
     r1.SelectModule(moved);var r2=new FixedGuide(rl,rf);if(r2.Module.id!=moved)throw new Exception("Relocation moved a legitimate later arrival back");
     File.WriteAllText(rf,JsonSerializer.Serialize(new FixedProgress(prof.id,first,null,null)));var r3=new FixedGuide(rl,rf);r3.SelectModule(moved);if(new FixedGuide(rl,rf).Module.id!=moved)throw new Exception("Fresh progress reaching the moved module was relocated");}
    {var prof=l.guides.Single(g=>g.id==l.defaultGuideId);var target=prof.modules[0];var gone=prof.modules[^1];if(target==gone)throw new Exception("Relocation test needs two modules");
     var lr=l with{guides=l.guides.Select(g=>g.id==prof.id?g with{modules=g.modules.Where(m=>m!=gone).ToArray()}:g).ToList(),relocations=new(){new("t-removed",gone,target)}};var rf=Path.Combine(temp,"reloc-removed.json");
     File.WriteAllText(rf,JsonSerializer.Serialize(new FixedProgress(prof.id,gone,null,null)));var r4=new FixedGuide(lr,rf);if(r4.Module.id!=target)throw new Exception("Progress on a removed module was dropped instead of relocated");}
  }finally{DoorTopology.RestoreLatchForTest(savedLatch);foreach(var item in Directory.GetFiles(temp)){if(Path.GetDirectoryName(Path.GetFullPath(item))!=temp)throw new Exception("Test cleanup escaped its directory");File.Delete(item);}Directory.Delete(temp);}
  {
   // Ticket 20261122-145322-bbed4ca6: NPC invasion (e.g. Magnus in varre.questline) temporarily reads all player story
   // flags as false; FixedGuide must stay in the quest module (both loose and isolated/ordered) and resume the next
   // quest step on return rather than jumping ahead to a later chapter.
   foreach(var isoMode in new[]{false,true}){
    var preMod=new GuideModule("pre-inv","前置",new[]{"map"},true,"",new(){S("pre-story","10")});
    var questMod=new GuideModule("inv-quest","支线",new[]{"map"},true,"",new(){S("q-talk","11") with{requires=new[]{"pre-story"}},S("q-magnus","12") with{requires=new[]{"q-talk"}},S("q-anoint","13") with{requires=new[]{"q-talk","q-magnus"}}},isolatedVisit:isoMode,orderedCollection:isoMode);
    var laterMod=new GuideModule("later-chap","后续",new[]{"map"},true,"",new(){S("later-loot","20")});
    var invLib=new GuideLibrary(1,"inv",new(){new("inv","inv","","","",new[]{"pre-inv","inv-quest","later-chap"})},new(){preMod,questMod,laterMod});
    var ig=new FixedGuide(invLib);ig.Initialize(0,"map",null);ig.SelectModule("inv-quest");
    var tInv=DateTimeOffset.UtcNow.AddSeconds(-30);int ti=0;FixedDecision id=null!;
    FixedDecision StepInv(Dictionary<string,bool> f,int extraSec=0){if(extraSec>0)tInv=tInv.AddSeconds(extraSec);var at=tInv.AddMilliseconds(ti++*200);return ig.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="map",flags=f}),at);}
    for(int i=0;i<4;i++)id=StepInv(new(){{"10",true},{"11",true},{"12",false},{"13",false},{"20",false}});
    if(ig.Module.id!="inv-quest"||id.step?.id!="q-magnus")throw new Exception("Invasion fixture failed to pin magnus step");
    // Enter Magnus invasion world (loading gap resets samples; host world flags all read false)
    for(int i=0;i<5;i++)id=StepInv(new(){{"10",false},{"11",false},{"12",false},{"13",false},{"20",false}},extraSec:i==0?10:0);
    if(ig.Module.id!="inv-quest"||id.kind!="prerequisites_pending"||ig.PendingReviewTitles.Length!=0)throw new Exception($"Invasion world flag drop jumped out of quest module (isolated={isoMode}): mod={ig.Module.id} kind={id.kind} step={id.step?.id}");
    // Return to player's world after defeating Magnus (12 becomes true)
    for(int i=0;i<5;i++)id=StepInv(new(){{"10",true},{"11",true},{"12",true},{"13",false},{"20",false}},extraSec:i==0?10:0);
    if(ig.Module.id!="inv-quest"||id.step?.id!="q-anoint")throw new Exception($"Quest did not resume next step after invasion return (isolated={isoMode}): mod={ig.Module.id} step={id.step?.id}");
   }
  }
  {
   // Ticket 20261122-224909-bd5c8a60: decoupled NG+ guide profile follows its own module order across VisitPlans,
   // skips NG1-only prep detours (e.g. preparation.lantern), auto-selects on NG+ transition, and leaves NG1 untouched.
   var mStart=new GuideModule("m-start","start",new[]{"map"},true,"",new(){S("s1","101")});
   var mPrep=new GuideModule("m-prep","ng1-prep",new[]{"map"},true,"",new(){S("s-prep","102")});
   var mCave=new GuideModule("m-cave","cave",new[]{"map"},true,"",new(){S("s2","103")});
   var mEmpty=new GuideModule("m-empty","placeholder",new[]{"map"},true,"",new());
   var mEnd=new GuideModule("m-end","end",new[]{"map"},true,"",new(){S("s3","104")});
   var pNg1=new GuideProfile("ng1","NG1","","","",new[]{"m-start","m-prep","m-cave","m-empty","m-end"});
   var pNgPlus=new GuideProfile("ngplus","NG+","","","",new[]{"m-start","m-cave","m-empty","m-end"},followProfileOrder:true,minClearCount:1);
   var pAlt=new GuideProfile("alt","Alt","","","",new[]{"m-start","m-prep","m-cave","m-end"});
   var ngLib=new GuideLibrary(1,"ng1",new(){pNg1,pNgPlus,pAlt},new(){mStart,mPrep,mCave,mEmpty,mEnd});
   VisitPlan VP(GuideModule m,string? next)=>new(m.id,m.id,m.steps.Select(x=>x.id).ToArray(),true,true,"","entry","approach",new("walk",null,"exit"),"recovery",next,new[]{"fixture"},new("source_reviewed","native","fixture"),new("local",new[]{"walk_gap"},4),m.steps.Select(x=>new VisitObservation(x.id,x.plan!.mode,x.plan.target,x.requires,Array.Empty<string>())).ToArray());
   var ngPlans=new VisitPlans(new[]{VP(mStart,"m-prep"),VP(mPrep,"m-cave"),VP(mCave,"m-end"),VP(mEmpty,"m-end") with{dispatchReady=false},VP(mEnd,null)});
   var ngT=DateTimeOffset.UtcNow.AddSeconds(-40);int nt=0;
   FixedDecision StepNg(FixedGuide g,Dictionary<string,bool> f){FixedDecision r=null!;for(int i=0;i<6;i++){var at=ngT.AddMilliseconds(nt++*200);r=g.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="map",position=new{x=0,y=0,z=0},flags=f}),at);}return r;}
   // 1) NG1 keeps prep detour untouched
   var g1=new FixedGuide(ngLib,visitPlans:ngPlans);g1.Initialize(0,"map",null);
   if(g1.SyncPlaythrough(0,out _)||g1.Profile.id!="ng1")throw new Exception("NG1 clearCount=0 switched away from NG1 guide");
   var d1=StepNg(g1,new(){{"101",true},{"102",false},{"103",false},{"104",false}});
   if(g1.Module.id!="m-prep"||d1.step?.id!="s-prep")throw new Exception("NG1 guide lost prep detour: "+g1.Module.id+" / "+d1.step?.id);
   // 2) Entering NG+ (0 -> 1) auto-resets AND switches defaultGuideId to NG+ guide, skipping m-prep and empty unreviewed placeholder
   if(!g1.SyncPlaythrough(1,out var prevNgCc)||prevNgCc!=0||g1.Profile.id!="ngplus"||g1.Module.id!="m-start")throw new Exception("NG+ transition did not switch to decoupled NG+ profile: "+g1.Profile.id+" / "+g1.Module.id);
   d1=StepNg(g1,new(){{"101",true},{"102",false},{"103",false},{"104",false}});
   if(g1.Module.id!="m-cave"||d1.step?.id!="s2")throw new Exception("NG+ followProfileOrder did not skip NG1 prep visit: "+g1.Module.id+" / "+d1.step?.id);
   d1=StepNg(g1,new(){{"101",true},{"102",false},{"103",true},{"104",false}});
   if(g1.Module.id!="m-end"||d1.step?.id!="s3")throw new Exception("NG+ followProfileOrder stalled on empty placeholder visit: "+g1.Module.id+" / "+d1.kind+" / "+d1.step?.id);
   // 3) Select() preserves clearCount; explicit alternate guide is not overridden on NG+ transition
   g1.Select("alt");if(g1.SyncPlaythrough(1,out _))throw new Exception("Select() dropped clearCount causing spurious NG+ reset");
   if(!g1.SyncPlaythrough(2,out _)||g1.Profile.id!="alt")throw new Exception("NG+ transition overrode user's explicit alternate guide: "+g1.Profile.id);
   // 3b) Ticket 20261122-234534-5a4043ee: mid-run NG+2 slot on NG1 guide auto-switches to NG+ without user pick or progress reset, and NG1 on NG+ guide reverts to NG1
   var gMid=new FixedGuide(ngLib,visitPlans:ngPlans);gMid.Initialize(0,"map",null);gMid.SelectModule("m-cave");
   if(gMid.SyncPlaythrough(1,out _,out var midSwitched)||!midSwitched||gMid.Profile.id!="ngplus"||gMid.Module.id!="m-cave"||gMid.Playthrough!=2)throw new Exception("Mid-run NG+2 slot did not auto-select NG+ guide while keeping chapter: "+gMid.Profile.id+" / "+gMid.Module.id+" / PT="+gMid.Playthrough);
   if(gMid.SyncPlaythrough(0,out _,out var ng1Back)||!ng1Back||gMid.Profile.id!="ng1"||gMid.Module.id!="m-cave")throw new Exception("NG1 character on NG+ guide did not auto-revert to NG1 guide: "+gMid.Profile.id);
   // 4) Shipped library check: NG1 still has preparation.lantern before shared.groveside; NG+ omits it, steps stormfoot -> groveside, and puts Tree Sentinel right after First Step
   if(shipped.guides.Any(g=>g.id=="age-of-stars-ng-plus")){
    var ng1Prof=shipped.guides.Single(g=>g.id==shipped.defaultGuideId);
    var ngpProf=shipped.guides.Single(g=>g.id=="age-of-stars-ng-plus");
    if(!ng1Prof.modules.Contains("preparation.lantern")||Array.IndexOf(ng1Prof.modules,"preparation.lantern")+1!=Array.IndexOf(ng1Prof.modules,"shared.groveside"))throw new Exception("NG1 guide lost preparation.lantern immediately before shared.groveside");
    if(ngpProf.modules.Contains("preparation.lantern")||!ngpProf.followProfileOrder||ngpProf.minClearCount!=1)throw new Exception("NG+ guide profile metadata or lantern exclusion mismatch");
    if(Array.IndexOf(ngpProf.modules,"shared.stormfoot")+1!=Array.IndexOf(ngpProf.modules,"shared.groveside"))throw new Exception("NG+ guide did not link shared.stormfoot directly to shared.groveside");
    if(shipped.modules.Any(m=>m.id=="regional.tree-sentinel")){
     if(Array.IndexOf(ngpProf.modules,"regional.story-intro")+1!=Array.IndexOf(ngpProf.modules,"regional.tree-sentinel"))throw new Exception("NG+ guide did not place Tree Sentinel immediately after regional.story-intro");
     if(Array.IndexOf(ng1Prof.modules,"regional.tree-sentinel")+1!=Array.IndexOf(ng1Prof.modules,"regional.field-bosses"))throw new Exception("NG1 guide changed Tree Sentinel position relative to regional.field-bosses");
    }
    var shipNg=new FixedGuide(shipped);shipNg.Initialize(0,"m30_02_00_00",null);shipNg.Select("age-of-stars-ng-plus");shipNg.SelectModule("shared.stormfoot");
    var sfFlags=shipped.modules.SelectMany(m=>m.steps).SelectMany(s=>Flags(s.plan).Concat(GuardFlags(s))).Where(id=>!id.StartsWith("geo|")).Distinct().ToDictionary(id=>id,id=>false);
    var sfGeo=shipped.modules.SelectMany(m=>m.steps).SelectMany(s=>Flags(s.plan)).Where(id=>id.StartsWith("geo|")).Distinct().ToDictionary(id=>id[4..],id=>false);
    foreach(var s in shipped.modules.Single(m=>m.id=="shared.stormfoot").steps)foreach(var fl in Flags(s.plan)){if(fl.StartsWith("geo|"))sfGeo[fl[4..]]=true;else sfFlags[fl]=true;}
    FixedDecision sfd=null!;for(int i=0;i<12;i++){var at=ngT.AddMilliseconds(nt++*200);sfd=shipNg.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m30_02_00_00",position=new{x=0,y=0,z=0},flags=sfFlags,geometry=sfGeo}),at);}
    if(shipNg.Module.id!="shared.groveside"||sfd.step?.id!="grove.grace")throw new Exception("Shipped NG+ guide did not advance stormfoot -> groveside(grove.grace): "+shipNg.Module.id+" / "+sfd.step?.id);
    // 5) Ticket 20261123-142824-9b9b6133 + 20261215-223313-7b0d269e + #507/#508 (Spot 2+3 optimal plan): ordered visits containing PhaseDeferred steps
    // (stormveil.rampart with Gostoc Spot 2 talk-1/talk-2 [10009511], and stormveil.armory with Gostoc Spot 3 stalker-3 [10009512])
    // must dispatch subsequent ready steps instead of deadlocking in prerequisites_pending, and must preempt when their phase flag turns on.
    var sv=new FixedGuide(shipped);sv.Initialize(0,"m10_00_00_00",null);sv.Select("age-of-stars-ng-plus");sv.SelectModule("stormveil.rampart");
    var svFlags=shipped.modules.SelectMany(m=>m.steps).SelectMany(s=>Flags(s.plan).Concat(GuardFlags(s))).Where(id=>!id.StartsWith("geo|")).Distinct().ToDictionary(id=>id,id=>false);
    svFlags["10000850"]=true;svFlags["71004"]=true;svFlags["10007500"]=true;svFlags["10007160"]=true;svFlags["10007270"]=true;svFlags["10007250"]=true;svFlags["10007220"]=true;svFlags["10009351"]=true;
    FixedDecision svd=null!;for(int i=0;i<8;i++){var at=ngT.AddMilliseconds(nt++*200);svd=sv.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m10_00_00_00",position=new{x=-229.0f,y=73.9f,z=57.9f},flags=svFlags}),at);}
    if(svd.kind!="active"||svd.step?.id!="native.pickup.10007035")throw new Exception("Ordered visit stormveil.rampart deadlocked behind PhaseDeferred Gostoc Spot 2: "+svd.kind+" / "+svd.step?.id+" / "+svd.message);
    svFlags["10009511"]=true;
    for(int i=0;i<8;i++){var at=ngT.AddMilliseconds(nt++*200);svd=sv.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m10_00_00_00",position=new{x=-229.0f,y=73.9f,z=57.9f},flags=svFlags}),at);}
    if(svd.kind!="active"||svd.step?.id!="story.gostoc.stalker.talk-1")throw new Exception("Active Gostoc stalker phase 10009511 did not preempt ordered stormveil.rampart: "+svd.kind+" / "+svd.step?.id);
    svFlags["10009360"]=true;svFlags["10009368"]=true;
    for(int i=0;i<8;i++){var at=ngT.AddMilliseconds(nt++*200);svd=sv.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m10_00_00_00",position=new{x=-229.0f,y=73.9f,z=57.9f},flags=svFlags}),at);}
    if(svd.kind!="active"||svd.step?.id!="native.pickup.10007035")throw new Exception("Completed Gostoc Spot 2 talks did not resume native.pickup.10007035: "+svd.kind+" / "+svd.step?.id);
    var sva=new FixedGuide(shipped);sva.Initialize(0,"m10_00_00_00",null);sva.Select("age-of-stars-ng-plus");sva.SelectModule("stormveil.armory");
    var svaFlags=new Dictionary<string,bool>(svFlags){["71005"]=true,["10000570"]=true,["10000514"]=true};
    FixedDecision svad=null!;for(int i=0;i<8;i++){var at=ngT.AddMilliseconds(nt++*200);svad=sva.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m10_00_00_00",position=new{x=-230.7f,y=67.4f,z=93.9f},flags=svaFlags}),at);}
    if(svad.kind!="active"||svad.step?.id!="native.pickup.10007015")throw new Exception("Ordered visit stormveil.armory deadlocked behind PhaseDeferred Gostoc Spot 3: "+svad.kind+" / "+svad.step?.id+" / "+svad.message);
    svaFlags["10009512"]=true;
    for(int i=0;i<8;i++){var at=ngT.AddMilliseconds(nt++*200);svad=sva.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m10_00_00_00",position=new{x=-230.7f,y=67.4f,z=93.9f},flags=svaFlags}),at);}
    if(svad.kind!="active"||svad.step?.id!="story.gostoc.stalker-3")throw new Exception("Active Gostoc stalker phase 10009512 did not preempt ordered stormveil.armory: "+svad.kind+" / "+svad.step?.id);
    svaFlags["10009362"]=true;
    for(int i=0;i<8;i++){var at=ngT.AddMilliseconds(nt++*200);svad=sva.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m10_00_00_00",position=new{x=-230.7f,y=67.4f,z=93.9f},flags=svaFlags}),at);}
    if(svad.kind!="active"||svad.step?.id!="native.pickup.10007015")throw new Exception("Completed Gostoc Spot 3 talk did not resume native.pickup.10007015: "+svad.kind+" / "+svad.step?.id);
    // 6) Ticket 20261127-213512-320a6bc2: brand-new character overwriting an existing save slot resets to birth.chapel, while Four Belfries return does not.
    var staleSlot=new FixedGuide(shipped);staleSlot.Initialize(0,"m10_01_00_00",null);staleSlot.SelectModule("liurnia.sweep.76207");
    if(!staleSlot.WatchIds().Contains("60210")||!staleSlot.WatchIds().Contains("101"))throw new Exception("Fresh character sentinel flags 60210/101 missing from WatchIds");
    using var belfrySample=JsonDocument.Parse("{\"map\":\"m10_01_00_00\",\"clearCount\":0,\"flags\":{\"60210\":true,\"101\":true}}");
    for(int i=0;i<4;i++)if(staleSlot.SyncFreshNewGameSlot(belfrySample.RootElement))throw new Exception("Four Belfries Chapel return falsely reset slot progress");
    using var freshSample=JsonDocument.Parse("{\"map\":\"m10_01_00_00\",\"clearCount\":0,\"flags\":{\"60210\":false,\"101\":false}}");
    if(staleSlot.SyncFreshNewGameSlot(freshSample.RootElement)||staleSlot.SyncFreshNewGameSlot(freshSample.RootElement)||!staleSlot.SyncFreshNewGameSlot(freshSample.RootElement)||staleSlot.Module.id!="birth.chapel")throw new Exception("Brand-new character in reused slot did not reset to birth.chapel: "+staleSlot.Module.id);
   }
  }
  {
   // R178 CollectionFilter unit tests: skipping upgrade_stones omits standalone stone step, protects prerequisite stone required by quest, and never skips locked story_and_quests.
   var cfMod=new GuideModule("cf-mod","cf",new[]{"map"},false,"",new(){
    S("cf-prereq-stone","701"),
    S("cf-skip-stone","702"),
    S("cf-quest","703") with { requires=new[]{"cf-prereq-stone"} },
   });
   var cfLib=new GuideLibrary(1,"cf",new(){new("cf","cf","","","",new[]{"cf-mod"})},new(){cfMod});
   var cfCat=new CollectionCatalog(1,
    new(){new("story_and_quests","主线","Story","主线","Story",true,true),new("upgrade_stones","强化石","Stones","强化石","Stones",false,true)},
    new(){new("full","全","Full",Array.Empty<string>())},
    new(){["cf-prereq-stone"]="upgrade_stones",["cf-skip-stone"]="upgrade_stones",["cf-quest"]="story_and_quests"});
   var cfGuide=new FixedGuide(cfLib,collectionCatalogOverride:cfCat,defaultDisabledCategories:new[]{"upgrade_stones","story_and_quests"});
   cfGuide.Initialize(0,"map",null);
   if(!cfGuide.IsCategoryFiltered(cfMod.steps[1]))throw new Exception("Standalone upgrade_stones step was not filtered");
   if(cfGuide.IsCategoryFiltered(cfMod.steps[0]))throw new Exception("Prerequisite upgrade_stones step required by quest lost mandatory protection");
   if(cfGuide.IsCategoryFiltered(cfMod.steps[2]))throw new Exception("Locked story_and_quests category was disabled");
   if(cfGuide.Unavailable.Any(s=>s.id=="cf-skip-stone"))throw new Exception("Category-filtered step leaked into story Unavailable list");
  }
  {
   // R211 Ticket 20261206-103436-97becda6: NG+ (clearCount >= 1) skips finite merchant clothing/armor (maxClearCount=0)
   // while preserving Stonesword Keys and other finite consumables (Lost Ash of War, Starlight Shards, etc.).
   var ngShopMod=new GuideModule("ng-shop","shop",new[]{"map"},false,"",new(){
    S("shop-lost-ash","801"),
    S("shop-stonesword","802"),
    S("shop-blue-hood","803") with { maxClearCount=0 },
    S("shop-blue-vest","804") with { maxClearCount=0 },
    S("shop-after","805"),
   },orderedCollection:true);
   var ngShopLib=new GuideLibrary(1,"ng-shop",new(){new("ng-shop","ng-shop","","","",new[]{"ng-shop"})},new(){ngShopMod});
   var t0=DateTimeOffset.UtcNow;int tk=0;
   // NG (clearCount=0): blue hood is NOT skipped
   var gNg=new FixedGuide(ngShopLib);gNg.Initialize(0,"map",null);gNg.SyncPlaythrough(0,out _);
   FixedDecision nd=null!;
   for(int i=0;i<6;i++){var at=t0.AddMilliseconds(tk++*200);nd=gNg.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=new Dictionary<string,bool>{{"801",true},{"802",true},{"803",false},{"804",false},{"805",false}}}),at);}
   if(nd.step?.id!="shop-blue-hood")throw new Exception("NG (clearCount=0) skipped merchant clothing step: "+nd.step?.id);
   // NG+2 (clearCount=2): keeps lost-ash & stonesword, skips blue-hood & blue-vest directly to shop-after, and does not pollute story Unavailable
   var gNg2=new FixedGuide(ngShopLib);gNg2.Initialize(1,"map",null);gNg2.SyncPlaythrough(2,out _);
   for(int i=0;i<6;i++){var at=t0.AddMilliseconds(tk++*200);nd=gNg2.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=new Dictionary<string,bool>{{"801",false},{"802",false},{"803",false},{"804",false},{"805",false}}}),at);}
   if(nd.step?.id!="shop-lost-ash")throw new Exception("NG+2 wrongly skipped Lost Ash of War consumable: "+nd.step?.id);
   for(int i=0;i<6;i++){var at=t0.AddMilliseconds(tk++*200);nd=gNg2.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=new Dictionary<string,bool>{{"801",true},{"802",false},{"803",false},{"804",false},{"805",false}}}),at);}
   if(nd.step?.id!="shop-stonesword")throw new Exception("NG+2 wrongly skipped Stonesword Key: "+nd.step?.id);
   for(int i=0;i<6;i++){var at=t0.AddMilliseconds(tk++*200);nd=gNg2.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=new Dictionary<string,bool>{{"801",true},{"802",true},{"803",false},{"804",false},{"805",false}}}),at);}
   if(nd.step?.id!="shop-after"||gNg2.CurrentModuleNgPlusSkippedCount!=2||gNg2.Unavailable.Any(s=>s.id=="shop-blue-hood"))throw new Exception("NG+2 did not cleanly skip merchant clothing: step="+nd.step?.id+" skipped="+gNg2.CurrentModuleNgPlusSkippedCount);
   // Verify shipped library marks 160910..160940 with maxClearCount=0 while keeping 160810 & shop.academy-gate.row100680 unmarked
   var shippedAg=shipped.modules.Single(m=>m.id=="liurnia.academy-gate");
   if(shippedAg.steps.Single(s=>s.id=="liurnia.academy-gate.160910").maxClearCount!=0||shippedAg.steps.Single(s=>s.id=="liurnia.academy-gate.160810").maxClearCount!=null||shippedAg.steps.Single(s=>s.id=="shop.academy-gate.row100680").maxClearCount!=null)
    throw new Exception("Shipped liurnia.academy-gate NG+ armor filter metadata mismatch");
   // R224 Ticket 20261209-103915-3023ebb3: Serpent-Hunter (native.pickup.16007690) is unique per character and
   // cannot respawn in NG+ once owned (EMEVD 16002695 skips 16002696 when 17030000-17030010 is held).
   // Mark maxClearCount=0 so NG0 still requires picking it up while NG+ (clearCount >= 1) cleanly skips it.
   var shippedVm=shipped.modules.Single(m=>m.id=="gelmir.volcano-manor.quest-finale");
   var shippedSpear=shippedVm.steps.Single(s=>s.id=="native.pickup.16007690");
   if(shippedSpear.maxClearCount!=0)throw new Exception("Shipped native.pickup.16007690 missing maxClearCount=0 for NG+ skip");
   var vmMod=new GuideModule("vm-test","vm",new[]{"m16_00_00_00"},false,"",new(){
    S("native.pickup.16007690","16007690") with { maxClearCount=0 },
    S("vm-rykard","16000800"),
   },orderedCollection:true);
   var vmLib=new GuideLibrary(1,"vm",new(){new("vm","vm","","","",new[]{"vm-test"})},new(){vmMod});
   var gVmNg0=new FixedGuide(vmLib);gVmNg0.Initialize(0,"m16_00_00_00",null);gVmNg0.SyncPlaythrough(0,out _);
   for(int i=0;i<6;i++){var at=t0.AddMilliseconds(tk++*200);nd=gVmNg0.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=new Dictionary<string,bool>{{"16007690",false},{"16000800",false}}}),at);}
   if(nd.step?.id!="native.pickup.16007690")throw new Exception("NG0 (clearCount=0) wrongly skipped Serpent-Hunter: "+nd.step?.id);
   var gVmNg2=new FixedGuide(vmLib);gVmNg2.Initialize(1,"m16_00_00_00",null);gVmNg2.SyncPlaythrough(2,out _);
   for(int i=0;i<6;i++){var at=t0.AddMilliseconds(tk++*200);nd=gVmNg2.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,flags=new Dictionary<string,bool>{{"16007690",false},{"16000800",false}}}),at);}
   if(nd.step?.id!="vm-rykard"||gVmNg2.CurrentModuleNgPlusSkippedCount!=1||gVmNg2.Unavailable.Any(s=>s.id=="native.pickup.16007690"))
    throw new Exception("NG+2 (clearCount=2) failed to cleanly skip Serpent-Hunter: step="+nd.step?.id+" skipped="+gVmNg2.CurrentModuleNgPlusSkippedCount);
   // Verify R211 Ticket 20261206-104053-8ea0a6b0: liurnia.academy-gate sits immediately before liurnia.academy in all guides
   foreach(var gp in shipped.guides){
    var agIdx=Array.IndexOf(gp.modules,"liurnia.academy-gate");
    var acIdx=Array.IndexOf(gp.modules,"liurnia.academy");
    if(agIdx<0||acIdx<0||agIdx+1!=acIdx)throw new Exception($"Guide {gp.id}: liurnia.academy-gate ({agIdx}) is not immediately before liurnia.academy ({acIdx})");
   }
   // R211 Tickets 20261206-103659-66a3eb8a & 20261206-103829-a79ab6ee: remote invasion/assist world freezes active goal & flags, resumes cleanly on return
   var invMod=new GuideModule("inv-bridge","bridge",new[]{"m60_35_46_00"},false,"",new(){
    S("bridge-merchant","901"),
    S("bridge-yura-assist","902"),
    S("bridge-yura-reward","903"),
   },orderedCollection:true);
   var invLib=new GuideLibrary(1,"inv",new(){new("inv","inv","","","",new[]{"inv-bridge"})},new(){invMod});
   var gInv=new FixedGuide(invLib);gInv.Initialize(0,"m60_35_46_00",null);
   FixedDecision ivd=null!;
   for(int i=0;i<6;i++){var at=t0.AddMilliseconds(tk++*200);ivd=gInv.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,session=new{known=true,online=false,remote=false},flags=new Dictionary<string,bool>{{"901",true},{"902",false},{"903",false}}}),at);}
   if(ivd.kind!="active"||ivd.step?.id!="bridge-yura-assist")throw new Exception("Pre-invasion goal mismatch: "+ivd.kind+"/"+ivd.step?.id);
   // Enter Yura's invasion world (remote=true, host world flags all read false!)
   for(int i=0;i<6;i++){var at=t0.AddMilliseconds(tk++*200);ivd=gInv.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,session=new{known=true,online=false,remote=true},flags=new Dictionary<string,bool>{{"901",false},{"902",false},{"903",false}}}),at);}
   if(ivd.kind!="remote_world"||ivd.step?.id!="bridge-yura-assist")throw new Exception("Remote invasion world regressed goal instead of pausing: "+ivd.kind+"/"+ivd.step?.id);
   for(int i=0;i<4;i++)if(gInv.SyncFreshNewGameSlot(JsonSerializer.SerializeToElement(new{map="m10_01_00_00",clearCount=0,session=new{known=true,online=false,remote=true},flags=new Dictionary<string,bool>{{"60210",false},{"101",false}}})))throw new Exception("Remote invasion world falsely triggered SyncFreshNewGameSlot");
   // Return to player's own world after defeating Ravenmount Assassin (remote=false, 901=true, 902=true)
   for(int i=0;i<6;i++){var at=t0.AddMilliseconds(tk++*200);ivd=gInv.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,session=new{known=true,online=false,remote=false},flags=new Dictionary<string,bool>{{"901",true},{"902",true},{"903",false}}}),at);}
   if(ivd.kind!="active"||ivd.step?.id!="bridge-yura-reward")throw new Exception("Post-invasion return did not auto-resume next step: "+ivd.kind+"/"+ivd.step?.id);
   // R213 Ticket 20261206-164154-638cd1c6: immediateOnSameMap releases Roundtable Ensha armor + Gideon apology immediately after Ensha invasion in m11_10_00_00
   var rtBf=JsonSerializer.SerializeToElement(new{nearestGrace=new{flag="71190",name="大赐福",map="m11_10_00_00"}});
   var enshaArmor=S("ensha-armor","400490") with{phaseFlags=new[]{"11109656"},immediateOnSameMap=true,backfill=rtBf};
   var enshaApology=S("ensha-apology","11109680") with{phaseFlags=new[]{"11109656"},requires=new[]{"ensha-armor"},unavailableIf=new[]{"9116"},immediateOnSameMap=true,backfill=rtBf};
   var rogierMod=new GuideModule("rogier-mod","rogier",new[]{"m11_10_00_00"},true,"",new(){S("rogier-1","950"),S("rogier-2","951")});
   var revMod=new GuideModule("event-revisits","revisits",Array.Empty<string>(),true,"",new(){enshaArmor,enshaApology});
   var enshaLib=new GuideLibrary(1,"el",new(){new("el","el","","","",new[]{"rogier-mod"})},new(){rogierMod,revMod});
   var gEnsha=new FixedGuide(enshaLib);gEnsha.Initialize(0,"m60_35_50_00",null);
   FixedDecision ed=null!;
   for(int i=0;i<6;i++){var at=t0.AddMilliseconds(tk++*200);ed=gEnsha.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m60_35_50_00",flags=new Dictionary<string,bool>{{"950",false},{"951",false},{"11109656",true},{"400490",false},{"11109680",false},{"9116",false}}}),at);}
   if(ed.step?.id!="rogier-1")throw new Exception("Off-map immediateOnSameMap revisit bypassed hold: "+ed.step?.id);
   for(int i=0;i<6;i++){var at=t0.AddMilliseconds(tk++*200);ed=gEnsha.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m11_10_00_00",flags=new Dictionary<string,bool>{{"950",false},{"951",false},{"11109656",true},{"400490",false},{"11109680",false},{"9116",false}}}),at);}
   if(ed.step?.id!="ensha-armor"||!ed.next.Any(x=>x.id=="ensha-apology"))throw new Exception("Same-map Ensha revisit did not dispatch armor+apology immediately: "+ed.step?.id);
   for(int i=0;i<6;i++){var at=t0.AddMilliseconds(tk++*200);ed=gEnsha.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m11_10_00_00",flags=new Dictionary<string,bool>{{"950",false},{"951",false},{"11109656",true},{"400490",true},{"11109680",false},{"9116",false}}}),at);}
   if(ed.step?.id!="ensha-apology")throw new Exception("Ensha apology did not follow immediately after Royal Remains pickup: "+ed.step?.id);
  }
  {
   // R219 Ticket 882d6b68: an already-dispatched phase revisit (Blaidd) must stay active after restarting the game & HUD
   // instead of being re-held behind the current busy module (altus.sweep.76301 / 粗大兽骨×2).
   var tmpRevFile=Path.Combine(Path.GetTempPath(),"r219-revisit-"+Guid.NewGuid().ToString("N")+".json");
   try{
    var ranniMod=new GuideModule("ranni-end","ranni",new[]{"m60_35_42_00"},true,"",new(){S("ranni-sword","400393")});
    var blaiddMod=new GuideModule("blaidd-aftermath","blaidd",new[]{"m60_35_42_00"},true,"",new(){S("blaidd-mad","400158") with{phaseFlags=new[]{"1034509406"},trackAcrossChapters=true}});
    var altusMod=new GuideModule("altus-76301","altus",new[]{"m60_39_50_00"},true,"",new(){S("beast-bone","1039507000")});
    var revLib=new GuideLibrary(1,"rl",new(){new("rl","rl","","","",new[]{"ranni-end","blaidd-aftermath","altus-76301"})},new(){ranniMod,blaiddMod,altusMod});
    var t1=DateTimeOffset.UtcNow;int k1=0;
    var g1b=new FixedGuide(revLib,tmpRevFile);g1b.Initialize(0,"m60_35_42_00",null);g1b.SelectModule("ranni-end");
    FixedDecision d1=null!;
    for(int i=0;i<6;i++){var at=t1.AddMilliseconds(k1++*200);d1=g1b.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m60_35_42_00",flags=new Dictionary<string,bool>{{"400393",true},{"1034509406",true},{"400158",false},{"1039507000",false}}}),at);}
    if(d1.step?.id!="blaidd-mad")throw new Exception("R219 T3 did not dispatch Blaidd revisit after ranni-sword: "+d1.step?.id);
    // Simulate exact user state: progress parked on altus-76301 with Blaidd already released & dispatched before restarting game+HUD.
    g1b.progress=g1b.progress with{moduleId="altus-76301",preferredStep="beast-bone",releasedRevisits=new(){"blaidd-mad"}};g1b.Save();
    var g2=new FixedGuide(revLib,tmpRevFile);g2.Initialize(0,"m60_35_42_00",null);
    for(int i=0;i<6;i++){var at=t1.AddMilliseconds(k1++*200);d1=g2.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m60_35_42_00",flags=new Dictionary<string,bool>{{"400393",true},{"1034509406",true},{"400158",false},{"1039507000",false}}}),at);}
    if(d1.kind!="active"||d1.step?.id!="blaidd-mad")throw new Exception("R219 T3 restarted HUD dropped Blaidd revisit and flipped to: "+d1.kind+"/"+d1.step?.id);
    // Once Blaidd completes, cleanly resumes beast-bone and prunes releasedRevisits.
    for(int i=0;i<6;i++){var at=t1.AddMilliseconds(k1++*200);d1=g2.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m60_35_42_00",flags=new Dictionary<string,bool>{{"400393",true},{"1034509406",true},{"400158",true},{"1039507000",false}}}),at);}
    if(d1.kind!="active"||d1.step?.id!="beast-bone"||(g2.progress.releasedRevisits?.Contains("blaidd-mad")??false))throw new Exception("R219 T3 did not resume beast-bone or prune releasedRevisits: "+d1.step?.id);
   }finally{try{File.Delete(tmpRevFile);File.Delete(tmpRevFile+".slots.json");}catch{}}
  }
  {
   // R219 Ticket 560db0db: death + save reload (>3s gap calling Reset() OR full HUD restart) reverts earlier completed flags
   // (true -> false); stale later preferredStep (boss) must clear so rolled-back earlier pickups reappear instead of vanishing.
   var tmpRbFile=Path.Combine(Path.GetTempPath(),"r219-rollback-"+Guid.NewGuid().ToString("N")+".json");
   try{
    var tunMod=new GuideModule("altus-tun","tunnel",new[]{"m32_05_00_00"},true,"",new(){S("tun-stone","32057040"),S("tun-talisman","32057030"),S("tun-boss","32050800")});
    var tunLib=new GuideLibrary(1,"tl",new(){new("tl","tl","","","",new[]{"altus-tun"})},new(){tunMod});
    var t2=DateTimeOffset.UtcNow;
    var gRb=new FixedGuide(tunLib,tmpRbFile);gRb.Initialize(0,"m32_05_00_00",null);
    FixedDecision dr=null!;
    for(int i=0;i<6;i++){var at=t2.AddMilliseconds(i*200);dr=gRb.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m32_05_00_00",flags=new Dictionary<string,bool>{{"32057040",true},{"32057030",true},{"32050800",false}}}),at);}
    if(dr.step?.id!="tun-boss")throw new Exception("R219 T9 setup did not pin boss: "+dr.step?.id);
    // (a) >3s death/save-reload gap calling Reset() wiping stable + flags rolled back to false
    var tAfterReload=t2.AddSeconds(12);
    for(int i=0;i<6;i++){var at=tAfterReload.AddMilliseconds(i*200);dr=gRb.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m32_05_00_00",flags=new Dictionary<string,bool>{{"32057040",false},{"32057030",false},{"32050800",false}}}),at);}
    if(dr.kind!="active"||dr.step?.id!="tun-stone"||!dr.next.Any(x=>x.id=="tun-talisman"))throw new Exception("R219 T9 death+reload >3s Reset() hid rolled-back goals behind stale boss pin: "+dr.step?.id);
    // (b) Re-complete stone & talisman, then full HUD restart with older save loaded
    var tReload2=tAfterReload.AddSeconds(5);
    for(int i=0;i<6;i++){var at=tReload2.AddMilliseconds(i*200);dr=gRb.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m32_05_00_00",flags=new Dictionary<string,bool>{{"32057040",true},{"32057030",true},{"32050800",false}}}),at);}
    if(dr.step?.id!="tun-boss")throw new Exception("R219 T9 re-complete did not pin boss: "+dr.step?.id);
    var gRbRestart=new FixedGuide(tunLib,tmpRbFile);gRbRestart.Initialize(0,"m32_05_00_00",null);
    var tReload3=tReload2.AddSeconds(10);
    for(int i=0;i<6;i++){var at=tReload3.AddMilliseconds(i*200);dr=gRbRestart.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m32_05_00_00",flags=new Dictionary<string,bool>{{"32057040",false},{"32057030",false},{"32050800",false}}}),at);}
    if(dr.kind!="active"||dr.step?.id!="tun-stone"||!dr.next.Any(x=>x.id=="tun-talisman"))throw new Exception("R219 T9 post-restart rollback hid earlier goals behind stale boss pin: "+dr.step?.id);
   }finally{try{File.Delete(tmpRbFile);File.Delete(tmpRbFile+".slots.json");}catch{}}
  }
  {
   // 2026-12-22: stale preferredStep from legacy save (no order hash) or reordered module clears on load while preserving completed steps.
   var tmpOrdFile=Path.Combine(Path.GetTempPath(),"ord-pin-"+Guid.NewGuid().ToString("N")+".json");
   try{
    var oldMod=new GuideModule("cloister","cloister",new[]{"m12_01_00_00"},true,"",new(){S("grace","100"),S("bell9","103"),S("seed","101")});
    var oldLib=new GuideLibrary(1,"ol",new(){new("ol","ol","","","",new[]{"cloister"})},new(){oldMod});
    var newMod=new GuideModule("cloister","cloister",new[]{"m12_01_00_00"},true,"",new(){S("grace","100"),S("seed","101"),S("bell9","103")});
    var newLib=new GuideLibrary(1,"ol",new(){new("ol","ol","","","",new[]{"cloister"})},new(){newMod});
    var tOrd=DateTimeOffset.UtcNow;
    // (a) Legacy save without preferredStepOrderHash
    File.WriteAllText(tmpOrdFile,JsonSerializer.Serialize(new FixedProgress("ol","cloister",0,"bell9",moduleConfirmedDone:new(){"grace"})));
    var gLegacy=new FixedGuide(newLib,tmpOrdFile);gLegacy.Initialize(0,"m12_01_00_00",null);
    if(gLegacy.progress.preferredStep!=null||!(gLegacy.progress.moduleConfirmedDone?.Contains("grace")??false))throw new Exception("Legacy preferredStep was not cleared or completed steps were lost");
    FixedDecision dOrd=null!;
    for(int i=0;i<4;i++){var at=tOrd.AddMilliseconds(i*200);dOrd=gLegacy.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m12_01_00_00",flags=new Dictionary<string,bool>{{"100",true},{"101",false},{"103",false}}}),at);}
    if(dOrd.step?.id!="seed")throw new Exception("Legacy reload did not dispatch reordered earlier step: "+dOrd.step?.id);
    // (b) Reordered module after save stamped old order hash
    var gOld=new FixedGuide(oldLib,tmpOrdFile);gOld.Initialize(0,"m12_01_00_00",null);
    gOld.progress=gOld.progress with{preferredStep="bell9",moduleConfirmedDone=new(){"grace"}};gOld.Save();
    var gReord=new FixedGuide(newLib,tmpOrdFile);gReord.Initialize(0,"m12_01_00_00",null);
    if(gReord.progress.preferredStep!=null||!(gReord.progress.moduleConfirmedDone?.Contains("grace")??false))throw new Exception("Reordered module kept stale preferredStep or lost completed steps");
    // (c) Same module order keeps anti-jitter preferredStep
    gReord.progress=gReord.progress with{preferredStep="bell9",moduleConfirmedDone=new(){"grace"}};gReord.Save();
    var gSame=new FixedGuide(newLib,tmpOrdFile);gSame.Initialize(0,"m12_01_00_00",null);
    if(gSame.progress.preferredStep!="bell9")throw new Exception("Same-order reload dropped valid anti-jitter preferredStep");
   }finally{try{File.Delete(tmpOrdFile);File.Delete(tmpOrdFile+".slots.json");}catch{}}
  }
  {
   // R219 Tickets 797df5fd/3c69025b/e3334512/ddd1c58a: shipped Lush Forest consolidation & Corhyn bridge nearestGrace = 76304 (穿林大桥).
   if(File.Exists(Path.Combine(Hud.Root,"data/guides/library.json"))){
    var shipped219=Load();
    var m76304=shipped219.modules.Single(m=>m.id=="altus.sweep.76304");
    var m76306=shipped219.modules.Single(m=>m.id=="altus.sweep.76306");
    if(!m76304.steps.Any(s=>s.id=="native.pickup.540308")||m76304.steps.Any(s=>s.id=="native.pickup.1039537030"))
     throw new Exception("R219 T6-8 altus.sweep.76304 step set mismatch");
    if(!m76306.orderedCollection)
     throw new Exception("R219 T6-8 altus.sweep.76306 orderedCollection mismatch");
    // v0.2.22 tickets fb40def9/8fb5168a/644b537a: 1039537070/1039537030/1039537010 moved into altus.writheblood before boss.1040530800
    var wbIds=shipped219.modules.Single(m=>m.id=="altus.writheblood").steps.Select(s=>s.id).ToList();
    if(wbIds.IndexOf("native.pickup.1039537070")<0||wbIds.IndexOf("native.pickup.1039537030")<0||wbIds.IndexOf("native.pickup.1039537010")<0||wbIds.IndexOf("native.pickup.1039537010")>=wbIds.IndexOf("boss.1040530800"))
     throw new Exception("v0.2.22 writheblood pickups (1039537070/30/10) must precede boss.1040530800");
    var corhynStep=shipped219.modules.Single(m=>m.id=="altus.corhyn-reunion").steps.Single(s=>s.id=="altus.corhyn.bridge-reunion");
    using var gSample=JsonDocument.Parse("{\"flags\":{\"76304\":true,\"76306\":true}}");
    var ngPick=NearestGraceAdvice.Pick(corhynStep,gSample.RootElement);
    if(ngPick==null||ngPick.flag!="76304")throw new Exception("R219 T10 Corhyn bridge nearest grace did not resolve to 76304 (穿林大桥): "+ngPick?.flag);
   }
  }
  {
   // R222 Tickets 644e00a5, ee74dc6c, b9b1fa00/30cb7ae9, 01cc48c0, d2133b97, 5f316f90
   if(File.Exists(Path.Combine(Hud.Root,"data/guides/library.json"))){
    var shipped222=Load();
    var sleepGrease=shipped222.modules.Single(m=>m.id=="gelmir.sweep.m31_09").steps.Single(s=>s.id=="native.pickup.1037547020");
    using var s64=JsonDocument.Parse("{\"flags\":{\"76350\":true,\"76351\":true}}");
    var ng64=NearestGraceAdvice.Pick(sleepGrease,s64.RootElement);
    if(ng64==null||ng64.flag!="76351")throw new Exception("R222 644e00a5 nearestGrace did not resolve to 76351: "+ng64?.flag);
    var manorMod=shipped222.modules.Single(m=>m.id=="gelmir.volcano-manor.m16_00");
    var mIds=manorMod.steps.Select(s=>s.id).ToList();
    if(mIds.IndexOf("story.rya.manor-teleport")<0||mIds.IndexOf("story.rya.manor-teleport")>=mIds.IndexOf("gelmir.volcano-manor.gate"))
     throw new Exception("R222 ee74dc6c story.rya.manor-teleport must precede gelmir.volcano-manor.gate");
    using var liftSample=JsonDocument.Parse("{\"map\":\"m60_37_54_00\",\"flags\":{\"1038509205\":true,\"76301\":true,\"76302\":true}}");
    if(RyaManorApproach.Resolve("story.rya.manor-teleport",liftSample.RootElement)?.Map!="m60_38_50_00")
     throw new Exception("R222 ee74dc6c RyaManorApproach failed to redirect story.rya.manor-teleport to Dectus Lift");
    using var liftLocalSample=JsonDocument.Parse("{\"map\":\"m60_38_50_00\",\"flags\":{\"1038502700\":true,\"76301\":true,\"76302\":true}}");
    if(RyaManorApproach.Resolve("story.rya.manor-teleport",liftLocalSample.RootElement)?.Map!="m60_38_50_00")
     throw new Exception("R222r2 ee74dc6c RyaManorApproach failed to redirect on Lift.Local 1038502700");
    var ryaStep=manorMod.steps.Single(s=>s.id=="story.rya.manor-teleport");
    var ngLift=NearestGraceAdvice.Pick(ryaStep,liftSample.RootElement);
    if(ngLift==null||ngLift.flag!="76301")throw new Exception("R222r2 ee74dc6c Lift nearestGrace did not resolve to 76301: "+ngLift?.flag);
    using var hillSample=JsonDocument.Parse("{\"map\":\"m60_37_54_00\",\"flags\":{\"1038509205\":false,\"1038502700\":false,\"76301\":true,\"76302\":true}}");
    var ngHill=NearestGraceAdvice.Pick(ryaStep,hillSample.RootElement);
    if(ngHill==null||ngHill.flag!="76302")throw new Exception("R222r2 ee74dc6c Hill nearestGrace did not resolve to 76302: "+ngHill?.flag);
    var ryaMp=RyaManorApproach.MapPoint(RyaManorApproach.Lift,RyaManorApproach.TeleportGoal);
    if(ryaMp.stepId!=RyaManorApproach.TeleportGoal||ryaMp.flag!="1038519205"||ryaMp.map!="m60_38_50_00")
     throw new Exception("R222r2 ee74dc6c RyaManorApproach.MapPoint(Lift, TeleportGoal) returned wrong metadata");
    if(File.Exists(Path.Combine(Hud.Root,"data/guides/map-targets.json"))){
     var mtDoc=JsonSerializer.Deserialize<GuideMapTargets>(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/map-targets.json")))!;
     var sel=GuideMapOverlay.SelectPoints(mtDoc.points,new HashSet<string>{RyaManorApproach.TeleportGoal},liftSample.RootElement,null,RyaManorApproach.TeleportGoal,"76301","亚坛高原");
     sel.RemoveAll(p=>p.stepId==RyaManorApproach.TeleportGoal&&p.kind!="navigation");
     sel.Insert(0,ryaMp);
     if(sel.Count(p=>p.kind!="navigation")!=1||sel.Count(p=>p.stepId==RyaManorApproach.Goal)!=0)
      throw new Exception("R222r2 ee74dc6c GuideMapOverlay produced duplicate/mislabeled Rya Lift map pins");
    }
    if(mIds.IndexOf("story.patches.manor-first-talk")<=mIds.IndexOf("native.pickup.16007020"))
     throw new Exception("R222 b9b1fa00/30cb7ae9 story.patches.manor-first-talk must follow native.pickup.16007020");
    // v0.2.22 tickets 4c4ab800/67cfe0d1: 16007060 & 16007160 moved before 540590
    if(!(mIds.IndexOf("native.pickup.16007120")<mIds.IndexOf("native.pickup.16007050")&&mIds.IndexOf("native.pickup.16007050")<mIds.IndexOf("native.pickup.16007060")&&mIds.IndexOf("native.pickup.16007060")<mIds.IndexOf("native.pickup.16007160")&&mIds.IndexOf("native.pickup.16007160")<mIds.IndexOf("native.pickup.540590")&&mIds.IndexOf("native.pickup.540590")<mIds.IndexOf("native.pickup.16007380")))
     throw new Exception("R222/v0.2.22 4c4ab800+67cfe0d1 Prison Town rooftops order mismatch");
    if(mIds.IndexOf("native.pickup.16007350")>=mIds.IndexOf("native.pickup.16007360"))
     throw new Exception("R222 d2133b97 16007350 must precede 16007360");
    if(mIds.IndexOf("native.pickup.16007490")>=mIds.IndexOf("native.pickup.540592"))
     throw new Exception("R222 5f316f90 16007490 must precede 540592");
    // R226 tickets: #1 diallos-jarburg 4-step atomic split, #3/#5/#7 collect_earlier reorders, #6 varre pre-Mohgwyn, #8 P1 Fire Giant grace 76509 prereq on 76510, #9 burn-erdtree-flame choice
    var evIds=shipped222.modules.Single(m=>m.id=="event.revisits").steps.Select(s=>s.id).ToList();
    if(!(evIds.IndexOf("revisit.diallos-jarburg")>=0&&evIds.IndexOf("revisit.diallos-jarburg")<evIds.IndexOf("revisit.diallos-jarburg.jarbairn")&&evIds.IndexOf("revisit.diallos-jarburg.jarbairn")<evIds.IndexOf("revisit.diallos-jarburg.grace-reload")&&evIds.IndexOf("revisit.diallos-jarburg.grace-reload")<evIds.IndexOf("revisit.diallos-jarburg.wounded")&&evIds.IndexOf("revisit.diallos-jarburg.wounded")<evIds.IndexOf("revisit.diallos-remains")))
     throw new Exception("R226 #1 revisit.diallos-jarburg 4-step atomic split order invalid");
    // v0.2.36 Snowfield reorder (183751->205531, keeping Night's Cavalry): 1248550800 & 1048557900 sit at head of snowfield.ad3-tower, 1048577800 in snowfield.sweep.76551
    var ad3Ids=shipped222.modules.Single(m=>m.id=="snowfield.ad3-tower").steps.Select(s=>s.id).ToList();
    var snowIds=shipped222.modules.Single(m=>m.id=="snowfield.sweep.76551").steps.Select(s=>s.id).ToList();
    if(ad3Ids.IndexOf("boss.1248550800")!=0||ad3Ids.IndexOf("native.pickup.1048557900")!=1||snowIds.IndexOf("native.pickup.1048577800")<0)
     throw new Exception("v0.2.36 Snowfield Night's Cavalry / Golden Seed placement invalid");
    // v0.2.36 Snowfield reorder (183751->205531): 1050577300 still precedes 1050567300, now in snowfield.ad5-ruins
    var forlornIds=shipped222.modules.Single(m=>m.id=="snowfield.ad5-ruins").steps.Select(s=>s.id).ToList();
    if(forlornIds.IndexOf("native.pickup.1050577300")<0||forlornIds.IndexOf("native.pickup.1050577300")>=forlornIds.IndexOf("native.pickup.1050567300"))
     throw new Exception("R226 #5 / v0.2.36 1050577300 must precede 1050567300 in snowfield.ad5-ruins");
    foreach(var gProf in shipped222.guides){
     var gm=gProf.modules.ToList();
     if(gm.IndexOf("varre.questline")<0||gm.IndexOf("varre.questline")>=gm.IndexOf("mohgwyn.ae1-blood-pool"))
      throw new Exception("R226 #6 varre.questline must precede mohgwyn.ae1-blood-pool in "+gProf.id);
    }
    var af6Ids=shipped222.modules.Single(m=>m.id=="haligtree.af6-rampart-1").steps.Select(s=>s.id).ToList();
    if(af6Ids.IndexOf("native.pickup.15007540")>=af6Ids.IndexOf("native.pickup.15007530"))
     throw new Exception("R226 #7 15007540 must precede 15007530 in haligtree.af6-rampart-1");
    // v0.2.36 tickets 181644+181735: native.grace.76510 moved to snowfield.sweep.m30_20[0], retaining 76509 prereq; ag.burn-erdtree uses nearestGrace 76510
    var burnMod=shipped222.modules.Single(m=>m.id=="ag.burn-erdtree");
    var m3020Mod=shipped222.modules.Single(m=>m.id=="snowfield.sweep.m30_20");
    var step76510=m3020Mod.steps.Single(s=>s.id=="native.grace.76510");
    if(m3020Mod.steps.IndexOf(step76510)!=0||!step76510.requires.Contains("native.grace.76509"))
     throw new Exception("v0.2.36 native.grace.76510 must lead snowfield.sweep.m30_20 and require native.grace.76509");
    if(!burnMod.steps.Any(s=>s.id=="ag.burn-erdtree.accept-frenzied"&&s.choice?.group=="burn-erdtree-flame"))
     throw new Exception("R226 #9 ag.burn-erdtree missing burn-erdtree-flame choice step");
    // 2026-12-10 Dragon Communion Priestess better-ending branch
    var dpChoice=shipped222.choices?.SingleOrDefault(c=>c.id=="dragon-priestess-concoction");
    if(dpChoice==null||!dpChoice.options.Any(o=>o.id=="concoction"&&o.decidedByFlag=="2049399722")||!dpChoice.options.Any(o=>o.id=="no-concoction"&&o.decidedByFlag=="400704"))
     throw new Exception("dragon-priestess-concoction choice missing or malformed in shipped library");
    var p08Ids=shipped222.modules.Single(m=>m.id=="dlc.zy.p08.a").steps.Select(s=>s.id).ToList();
    if(p08Ids.IndexOf("npc.dragon-priestess.give-concoction")!=p08Ids.IndexOf("npc.dragon-priestess.first-talk")+1)
     throw new Exception("npc.dragon-priestess.give-concoction must immediately follow first-talk in dlc.zy.p08.a");
    var p11dIds=shipped222.modules.Single(m=>m.id=="dlc.zy.p11.d").steps.Select(s=>s.id).ToList();
    if(!(p11dIds.IndexOf("native.pickup.400712")<p11dIds.IndexOf("npc.dragon-priestess.florissax-dragonbolt")&&p11dIds.IndexOf("npc.dragon-priestess.florissax-dragonbolt")<p11dIds.IndexOf("npc.dragon-priestess.florissax-ash")&&p11dIds.IndexOf("npc.dragon-priestess.florissax-ash")<p11dIds.IndexOf("native.pickup.400704")))
     throw new Exception("dlc.zy.p11.d Florissax survival steps order invalid");
    // R234 (2026-12-12): 8 route/order P2s, UpcomingPrefetchSteps cross-module lookahead, and end-of-run Bell Bearings check
    var groveStep=shipped222.modules.SelectMany(m=>m.steps).Single(s=>s.id=="grove.grace");
    var groveNgFlag=groveStep.backfill is JsonElement gbf&&gbf.TryGetProperty("nearestGrace",out var gng)&&gng.TryGetProperty("flag",out var gfl)?gfl.GetString():null;
    if(groveNgFlag!="76100")throw new Exception("R234 51ff03f1 grove.grace nearestGrace must be 76100 (Church of Elleh), got "+groveNgFlag);
    var alexIds=shipped222.modules.Single(m=>m.id=="limgrave.alexander-first").steps.Select(s=>s.id).ToList();
    if(alexIds.IndexOf("native.pickup.1042387020")<0||alexIds.IndexOf("native.pickup.1042387020")>=alexIds.IndexOf("native.grace.76118"))
     throw new Exception("R234 b52314c4 1042387020 must precede native.grace.76118 in limgrave.alexander-first");
    var impIds=shipped222.modules.Single(m=>m.id=="regional.impaler").steps.Select(s=>s.id).ToList();
    if(!(impIds.IndexOf("geometry.regional.impaler.10901.point.3")<impIds.IndexOf("native.pickup.30017020")&&impIds.IndexOf("native.pickup.30017020")<impIds.IndexOf("geometry.regional.impaler.10900.point.3")&&impIds.IndexOf("geometry.regional.impaler.10900.point.3")<impIds.IndexOf("native.pickup.30017010")&&impIds.IndexOf("native.pickup.30017010")<impIds.IndexOf("geometry.regional.impaler.10900.point.2")))
     throw new Exception("R234 e3e56476/3c134528/6e9b1be5 regional.impaler lower floor order invalid");
    var weep58Ids=shipped222.modules.Single(m=>m.id=="regional.weeping.76158").steps.Select(s=>s.id).ToList();
    if(weep58Ids.IndexOf("native.pickup.1043317350")<0||weep58Ids.IndexOf("native.pickup.1043317350")>=weep58Ids.IndexOf("native.pickup.1043317910"))
     throw new Exception("R234 f774d549 1043317350 must precede 1043317910 in regional.weeping.76158");
    var morneIds=shipped222.modules.Single(m=>m.id=="shared.morne-tunnel").steps.Select(s=>s.id).ToList();
    if(morneIds.IndexOf("morne.boluses")<0||morneIds.IndexOf("morne.boluses")>=morneIds.IndexOf("geometry.shared.morne-tunnel.10100.point.6"))
     throw new Exception("R234 d76210cb morne.boluses must precede 10100.point.6 in shared.morne-tunnel");
    var ngEndMod=shipped222.modules.Single(m=>m.id=="ng-end.remembrance-duplication");
    var bbStep=ngEndMod.steps.LastOrDefault();
    if(bbStep==null||bbStep.id!="ng-end.bell-bearings.offer-all"||bbStep.plan?.mode!=BellBearingsHeld.Mode)
     throw new Exception("R234 c6692df8 ng-end.bell-bearings.offer-all missing from end of ng-end.remembrance-duplication");
    // R234 2bb3104e: UpcomingPrefetchSteps spills across module boundary into next module
    var pfGuide=new FixedGuide(shipped222,Path.Combine(Hud.Root,"unused-prefetch-test.json"),VisitPlans.Load(shipped222,Hud.Root));
    pfGuide.Select("age-of-stars-completionist");
    var margitModId=pfGuide.Profile.modules.FirstOrDefault(mid=>mid=="limgrave.stormhill-margit")??pfGuide.Profile.modules[0];
    pfGuide.SelectModule(margitModId);
    var lastOfMod=pfGuide.Module.steps.Last(s=>s.status=="ready");
    var pfUpcoming=pfGuide.UpcomingPrefetchSteps(lastOfMod,5);
    if(pfUpcoming.Length<2||pfUpcoming[0].id!=lastOfMod.id)
     throw new Exception("R234 2bb3104e UpcomingPrefetchSteps failed to include cross-module upcoming steps");
    // R235 (Ticket efe11772): instructionOnly active step with live phase target (story.godrick.roderika-at-roundtable) must stay at index 0
    var rodStep=shipped222.modules.SelectMany(m=>m.steps).Single(s=>s.id=="story.godrick.roderika-at-roundtable");
    pfGuide.SelectModule("stormveil.godrick");
    var rodUpcoming=pfGuide.UpcomingPrefetchSteps(rodStep,5);
    if(rodUpcoming.Length<1||rodUpcoming[0].id!=rodStep.id)
     throw new Exception("R235 efe11772 UpcomingPrefetchSteps dropped instructionOnly active Roderika step");
    // R235 (243d345f, 2b51566d, 12687393) order locks
    var cbIds=shipped222.modules.Single(m=>m.id=="liurnia.cliffbottom").steps.Select(s=>s.id).ToList();
    if(cbIds.IndexOf("native.pickup.1039417020")<0||cbIds.IndexOf("native.pickup.1039417020")>=cbIds.IndexOf("liurnia.cliffbottom.outer-door"))
     throw new Exception("R235 243d345f 1039417020 must precede liurnia.cliffbottom.outer-door");
    if(cbIds.IndexOf("liurnia.cliffbottom.30067030")<0||cbIds.IndexOf("liurnia.cliffbottom.30067030")>=cbIds.IndexOf("liurnia.cliffbottom.30060540"))
     throw new Exception("R235 2b51566d 30067030 must precede liurnia.cliffbottom.30060540");
    var l76244Ids=shipped222.modules.Single(m=>m.id=="liurnia.sweep.76244").steps.Select(s=>s.id).ToList();
    if(l76244Ids.IndexOf("native.grace.76244")!=0||l76244Ids.IndexOf("native.grace.76244")>=l76244Ids.IndexOf("native.pickup.1040407000"))
     throw new Exception("R235 12687393 native.grace.76244 must be first in liurnia.sweep.76244 before 1040407000");
    // Wave 5/6 regression locks (5f4dcec8, aa6530f8, cd457203, 69efa257)
    var c76401Ids=shipped222.modules.Single(m=>m.id=="caelid.sweep.76401").steps.Select(s=>s.id).ToList();
    if(c76401Ids.IndexOf("boss.1047400800")<0||c76401Ids.IndexOf("boss.1047400800")>=c76401Ids.IndexOf("native.pickup.65100"))
     throw new Exception("aa6530f8 boss.1047400800 must precede native.pickup.65100 in caelid.sweep.76401");
    if(c76401Ids.IndexOf("native.pickup.1046397000")!=0||c76401Ids.IndexOf("native.pickup.1046397020")>=c76401Ids.IndexOf("native.pickup.1047407020"))
     throw new Exception("cd457203 coffin pickups must precede 1047407020 in caelid.sweep.76401");
    var c76410Ids=shipped222.modules.Single(m=>m.id=="caelid.sweep.76410-canyon").steps.Select(s=>s.id).ToList();
    if(c76410Ids.IndexOf("native.pickup.1048397050")!=0||c76410Ids.IndexOf("native.pickup.1048397050")>=c76410Ids.IndexOf("native.pickup.1048407060"))
     throw new Exception("69efa257 1048397050 must precede 1048407060 in caelid.sweep.76410-canyon");
    // 5f4dcec8: completed-todo display & live-save watch filter must hide stale future-chapter entries on same-slot save rollback
    pfGuide.SelectModule(pfGuide.Profile.modules[0]);
    var acadDone=new TodoEntry("t1","学院失色3",true,"detected","liurnia.academy.14007200");
    var acadStep=shipped222.modules.SelectMany(m=>m.steps).Single(s=>s.id=="liurnia.academy.14007200");
    var acadFlag=Flags(acadStep.plan)[0];
    if(!Hud.RecentCompletedTodoWatchIds(shipped222,new[]{acadDone}).Contains(acadFlag))
     throw new Exception("5f4dcec8 RecentCompletedTodoWatchIds missed last completed todo flag");
    var emptySnap=JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>()});
    var falseSnap=JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{{acadFlag,false}}});
    var trueSnap=JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{{acadFlag,true}}});
    if(Hud.IsDisplayableCompletedTodo(pfGuide,acadDone,emptySnap)||Hud.IsDisplayableCompletedTodo(pfGuide,acadDone,falseSnap)||!Hud.IsDisplayableCompletedTodo(pfGuide,acadDone,trueSnap))
     throw new Exception("5f4dcec8 IsDisplayableCompletedTodo failed rollback/future/live-true checks");
    // 2026-12-15 Mistwood 3-step stage guard & rollback checks (Codex mistwood.patch)
    var expectedMistPhases=Enumerable.Range(3607,11).Select(x=>x.ToString()).ToArray();
    foreach(var midKey in new[]{"story.blaidd-howl","story.finger-snap","story.blaidd-first"}){
     var ms=shipped222.modules.SelectMany(m=>m.steps).Single(s=>s.id==midKey);
     if(ms.unavailableIf==null||!expectedMistPhases.SequenceEqual(ms.unavailableIf))
      throw new Exception("mistwood.patch unavailableIf 3607..3617 mismatch on "+midKey);
    }
    var afterStep=shipped222.modules.SelectMany(m=>m.steps).Single(s=>s.id=="story.blaidd-after");
    if(afterStep.unavailableIf!=null&&afterStep.unavailableIf.Contains("3607"))
     throw new Exception("mistwood.patch must keep 3607 valid on story.blaidd-after");
    var mistLib=new GuideLibrary(1,"mist-test",new(){new("mist-test","Mist","none","none","desc",new[]{"m.mist"})},new(){new("m.mist","Mistwood",new[]{"m60_45_37_00"},true,"ok",new(){
     S("story.blaidd-howl","1045379206") with{unavailableIf=expectedMistPhases,unavailableReason="later"},
     S("story.blaidd-after","1043359210") with{unavailableIf=Enumerable.Range(3608,10).Select(x=>x.ToString()).ToArray(),unavailableReason="later"}
    })});
    var mistTemp=Path.Combine(Path.GetTempPath(),"elden-mistwood-test-"+Guid.NewGuid().ToString("N")+".json");
    try{
     var mg=new FixedGuide(mistLib,mistTemp,new VisitPlans(Array.Empty<VisitPlan>()));
     mg.Initialize(1,"m60_45_37_00",null);
     var mt0=DateTimeOffset.UtcNow;var mtick=0;
     FixedDecision FeedMist(Dictionary<string,bool> fl,int count){
      FixedDecision res=default!;
      for(var k=0;k<count;k++){
       var at=mt0.AddMilliseconds(mtick++*200);
       res=mg.Evaluate(JsonSerializer.SerializeToElement(new{at,hp=100,map="m60_45_37_00",flags=fl}),at);
      }
      return res;
     }
     // 1) Initial active story.blaidd-howl when all guards are stably false -> becomes pinned preferredStep
     var f3605=expectedMistPhases.ToDictionary(k=>k,_=>false);
     f3605["1045379206"]=false;f3605["1043359210"]=false;
     var dInit=FeedMist(f3605,6);
     if(dInit.kind!="active"||dInit.step?.id!="story.blaidd-howl")
      throw new Exception($"mistwood init expected active story.blaidd-howl, got {dInit.kind}/{dInit.step?.id}");
     // 2) Reload/reset with pinned story.blaidd-howl while guards are unknown -> MUST wait (Codex mistwood.patch waiting guard)
     mg.Reset();
     var dUnk=FeedMist(new Dictionary<string,bool>{{"1045379206",false}},1);
     if(dUnk.kind!="waiting")
      throw new Exception($"mistwood pinned howl should wait while guards unknown, got {dUnk.kind}/{dUnk.step?.id}");
     // 3) Stage 3607: story.blaidd-howl becomes unavailable (NOT done, NOT manually skipped), while story.blaidd-after stays active!
     var f3607=expectedMistPhases.ToDictionary(k=>k,k=>k=="3607");
     f3607["1045379206"]=false;f3607["1043359210"]=false;
     var d3607=FeedMist(f3607,8);
     if(d3607.kind!="active"||d3607.step?.id!="story.blaidd-after"||mg.IsManuallySkipped("story.blaidd-howl"))
      throw new Exception($"mistwood 3607 expected active story.blaidd-after without manualSkip, got {d3607.kind}/{d3607.step?.id}");
     // 4) Stage rollback 3607 -> 3605 (all 3607..3617 false): story.blaidd-howl is NOT falsely done/permanently missed;
     // once pinned story.blaidd-after finishes (or module is re-selected), story.blaidd-howl cleanly becomes active again (never stores max stage)
     var f3605DoneAfter=new Dictionary<string,bool>(f3605){["1043359210"]=true};
     var d3605=FeedMist(f3605DoneAfter,8);
     if(d3605.kind!="active"||d3605.step?.id!="story.blaidd-howl")
      throw new Exception($"mistwood rollback to 3605 should restore story.blaidd-howl, got {d3605.kind}/{d3605.step?.id}");
    }finally{try{File.Delete(mistTemp);File.Delete(mistTemp+".slots.json");}catch{}}
   }
  }
  // v0.2.34 tickets #03 (revisit.iji-remains) & #55 (revisit.patches-magma-whip): live grace-reload guidance
  {
   using var ijiNeed=JsonDocument.Parse("{\"flags\":{\"1034499242\":true,\"1034495002\":false,\"400240\":false,\"400241\":false}}");
   var ip=NpcGraceReloadApproach.Resolve(NpcGraceReloadApproach.GoalIjiRemains,ijiNeed.RootElement);
   if(ip==null||ip.GraceFlag!="76213"||NpcGraceReloadApproach.Target(ip).map!="m60_08_12_02")
    throw new Exception("v0.2.34 #03 revisit.iji-remains should redirect to grace 76213 while 1034495002=false");
   using var ijiDone=JsonDocument.Parse("{\"flags\":{\"1034499242\":true,\"1034495002\":true,\"400240\":false,\"400241\":false}}");
   if(NpcGraceReloadApproach.Resolve(NpcGraceReloadApproach.GoalIjiRemains,ijiDone.RootElement)!=null)
    throw new Exception("v0.2.34 #03 revisit.iji-remains must clear reload redirect once 1034495002=true");
   using var patNeed=JsonDocument.Parse("{\"flags\":{\"16009358\":true,\"16002721\":true,\"16009366\":false,\"16009367\":false,\"400182\":false}}");
   var pp=NpcGraceReloadApproach.Resolve(NpcGraceReloadApproach.GoalPatchesMagmaWhip,patNeed.RootElement);
   if(pp==null||pp.GraceFlag!="71602"||NpcGraceReloadApproach.Target(pp).map!="m16_00_00_00")
    throw new Exception("v0.2.34 #55 revisit.patches-magma-whip should redirect to grace 71602 while 16009366=false");
   using var patReady=JsonDocument.Parse("{\"flags\":{\"16009358\":true,\"16002721\":true,\"16009366\":true,\"16009367\":false,\"400182\":false}}");
   if(NpcGraceReloadApproach.Resolve(NpcGraceReloadApproach.GoalPatchesMagmaWhip,patReady.RootElement)!=null)
    throw new Exception("v0.2.34 #55 revisit.patches-magma-whip must clear reload redirect once 16009366=true");
  }
  File.WriteAllText(Path.Combine(Hud.Root,"fixed-guide-tests.json"),"{\"passed\":81,\"failed\":0}");
 }
}
