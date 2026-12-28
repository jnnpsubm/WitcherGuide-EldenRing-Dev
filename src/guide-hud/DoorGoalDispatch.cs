using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
namespace GuideTestHud;
sealed class DoorGoalDispatch {
 sealed record StateRule(string flag,bool expected,string operationStepId);
 string owner="",operation="";int? slot;DateTimeOffset ignoreBefore;readonly string file,stateFile;
 DateTime lastStateWriteUtc=DateTime.MinValue;long lastStateLength=-1;
 Dictionary<string,List<StateRule>> stateRulesByGoal=new(StringComparer.Ordinal);
 DateTime lastStatusWriteUtc=DateTime.MinValue;long lastStatusLength=-1;
 public DoorGoalDispatch(string? statusFile=null,string? statesFile=null){file=statusFile??Path.Combine(Hud.Root,"offline-navigation-status.json");stateFile=statesFile??Path.Combine(Hud.Root,"data/guides/state-navigation.json");}
 Dictionary<string,List<StateRule>> GetStateRules(){
  if(!File.Exists(stateFile)){if(stateRulesByGoal.Count>0)stateRulesByGoal=new(StringComparer.Ordinal);lastStateWriteUtc=DateTime.MinValue;lastStateLength=-1;return stateRulesByGoal;}
  var info=new FileInfo(stateFile);
  if(info.LastWriteTimeUtc==lastStateWriteUtc&&info.Length==lastStateLength)return stateRulesByGoal;
  var next=new Dictionary<string,List<StateRule>>(StringComparer.Ordinal);
  using var states=JsonDocument.Parse(File.ReadAllText(stateFile));
  foreach(var rule in states.RootElement.GetProperty("rules").EnumerateArray()){
   var sr=new StateRule(rule.GetProperty("flag").GetString()!,rule.GetProperty("value").GetBoolean(),rule.GetProperty("operationStepId").GetString()!);
   foreach(var gid in rule.GetProperty("goalIds").EnumerateArray()){
    var g=gid.GetString();if(string.IsNullOrEmpty(g))continue;
    if(!next.TryGetValue(g,out var bucket)){bucket=new List<StateRule>();next[g]=bucket;}
    bucket.Add(sr);
   }
  }
  stateRulesByGoal=next;lastStateWriteUtc=info.LastWriteTimeUtc;lastStateLength=info.Length;
  return stateRulesByGoal;
 }
 public FixedDecision Resolve(FixedGuide guide,FixedDecision decision,JsonElement sample){
  if(decision.step==null||decision.kind!="active"){owner="";operation="";return decision;}
  // Reversible mechanisms are checked from their actual state; skipping a
  // guide checkbox cannot make the inverted/normal level physically exist.
  if(GetStateRules().TryGetValue(decision.step.id,out var matchedRules)){
   for(var ri=0;ri<matchedRules.Count;ri++){
    var rule=matchedRules[ri];
    if(!sample.TryGetProperty("flags",out var fs)||!fs.TryGetProperty(rule.flag,out var v)||v.ValueKind is not (JsonValueKind.True or JsonValueKind.False))return decision with{kind="waiting",step=null,message=UiI18n.T("正在读取门或机关实际状态，暂不指向未确认通路","Reading live door/mechanism state; holding route until confirmed.")};
    if(v.GetBoolean()!=rule.expected){var stateAction=guide.StepsById[rule.operationStepId];if(stateAction.requires.Any(required=>!guide.Completed.Any(x=>x.id==required)))return decision with{kind="prerequisites_pending",step=null,message=UiI18n.T("此操作需要先完成："+guide.PrerequisiteNames(stateAction),"Complete prerequisite first: "+guide.PrerequisiteNames(stateAction))};return decision with{step=stateAction,next=new(){decision.step},message=UiI18n.T("先完成门或机关操作，确认后继续："+decision.step.title,"Complete the door/mechanism action first, then continue to: "+UiI18n.StepTitle(decision.step))};}
   }
  }
  if(owner!=decision.step.id||slot!=guide.CurrentSlot){owner=decision.step.id;operation="";slot=guide.CurrentSlot;ignoreBefore=DateTimeOffset.UtcNow;lastStatusWriteUtc=DateTime.MinValue;lastStatusLength=-1;}
  if(operation.Length==0){
   try{
    if(!File.Exists(file))return decision;
    var info=new FileInfo(file);
    if(info.LastWriteTimeUtc==lastStatusWriteUtc&&info.Length==lastStatusLength)return decision;
    lastStatusWriteUtc=info.LastWriteTimeUtc;lastStatusLength=info.Length;
    using var doc=JsonDocument.Parse(File.ReadAllText(file));var state=doc.RootElement;var at=state.GetProperty("at").GetDateTimeOffset();
    if(at<=ignoreBefore||DateTimeOffset.UtcNow-at>TimeSpan.FromSeconds(6)||state.GetProperty("goal").GetString()!=owner)return decision;
    if(state.GetProperty("result").TryGetProperty("gateOperation",out var op)&&op.GetProperty("ownerGoal").GetString()==owner)operation=op.GetProperty("stepId").GetString()??"";
   }catch{return decision;}
  }
  if(operation.Length==0||!guide.StepsById.TryGetValue(operation,out var step)){operation="";return decision;}
  if(guide.Completed.Any(s=>s.id==step.id)){operation="";return decision;}
  if(guide.IsManuallySkipped(step.id)){operation="";return decision;}
  var action=step;var visited=new HashSet<string>();
  while(visited.Add(action.id)){
   var dependency=action.requires.FirstOrDefault(id=>!guide.Completed.Any(s=>s.id==id)&&!guide.IsManuallySkipped(id));
   if(dependency==null)break;
   action=guide.StepsById[dependency];
  }
  return decision with{step=action,next=action.id==step.id?new(){decision.step}:new(){step,decision.step},message=UiI18n.T("先完成开门／机关目标，确认开启后自动返回："+decision.step.title,"Complete the door/mechanism objective first; returns automatically to: "+UiI18n.StepTitle(decision.step))};
 }
 public static void Tests(){
  StateTests();
  GuideStep S(string id,string flag)=>new(id,id,new(id,"flag_true",flag,"fixture",""),"ready",true,true,true,new[]{"fixture"},Array.Empty<string>());
  var item=S("loot","1");var door=S("open","2");var guide=new FixedGuide(new(1,"test",new(){new("test","test","","","",new[]{"main"})},new(){new("main","main",Array.Empty<string>(),true,"",new(){item}),new("navigation.doors","doors",Array.Empty<string>(),true,"",new(){door})}),visitPlans:new VisitPlans(Array.Empty<VisitPlan>()));guide.Initialize(0,"map",null);
  var path=Path.Combine(Hud.Root,"door-dispatch-test-"+Guid.NewGuid().ToString("N")+".json");var dispatch=new DoorGoalDispatch(path);var stamp=DateTimeOffset.UtcNow;
  JsonElement Shot(int i,bool opened)=>JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(i*200),hp=100,flags=new System.Collections.Generic.Dictionary<string,bool>{{"1",false},{"2",opened}}});
  try{FixedDecision d=null!;for(int i=0;i<3;i++)d=guide.Evaluate(Shot(i,false),stamp.AddMilliseconds(i*200));dispatch.Resolve(guide,d,Shot(2,false));
   File.WriteAllText(path,JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow.AddMilliseconds(10),goal="loot",result=new{gateOperation=new{ownerGoal="loot",stepId="open"}}}));
   if(dispatch.Resolve(guide,d,Shot(2,false)).step?.id!="open")throw new Exception("Opening goal not inserted");
   File.WriteAllText(path,JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,goal="open",result=new{}}));if(dispatch.Resolve(guide,d,Shot(2,false)).step?.id!="open")throw new Exception("Opening goal flickered back to loot");
   for(int i=3;i<6;i++)d=guide.Evaluate(Shot(i,true),stamp.AddMilliseconds(i*200));if(dispatch.Resolve(guide,d,Shot(5,true)).step?.id!="loot")throw new Exception("Door completion did not resume original goal");
  }finally{if(File.Exists(path))File.Delete(path);}
 }
 static void StateTests(){
  var loot=new GuideStep("state-loot","loot",new("拾取物品","flag_true","1","fixture",""),"ready",true,true,true,new[]{"fixture"},Array.Empty<string>());
  var operation=loot with{id="state-normal",plan=new("取回颠倒像","flag_false","2","fixture","")};
  var guide=new FixedGuide(new(1,"test",new(){new("test","test","","","",new[]{"main"})},new(){new("main","main",Array.Empty<string>(),true,"",new(){loot}),new("navigation.doors","states",Array.Empty<string>(),true,"",new(){operation})}),visitPlans:new VisitPlans(Array.Empty<VisitPlan>()));guide.Initialize(0,"map",null);
  var path=Path.Combine(Path.GetTempPath(),"elden-state-test-"+Guid.NewGuid().ToString("N")+".json");
  File.WriteAllText(path,JsonSerializer.Serialize(new{rules=new[]{new{goalIds=new[]{loot.id},flag="2",value=false,operationStepId=operation.id}}}));
  try{
   var dispatch=new DoorGoalDispatch(path+".missing",path);var stamp=DateTimeOffset.UtcNow;FixedDecision decision=null!;
   JsonElement Shot(int i,bool? bit)=>JsonSerializer.SerializeToElement(new{at=stamp.AddMilliseconds(i*200),hp=100,flags=new System.Collections.Generic.Dictionary<string,bool?>{{"1",false},{"2",bit}}});
   for(int i=0;i<3;i++)decision=guide.Evaluate(Shot(i,true),stamp.AddMilliseconds(i*200));
   if(dispatch.Resolve(guide,decision,Shot(2,true)).step?.id!=operation.id)throw new Exception("Reverse-state operation not inserted");
   guide.SkipManually(operation.id,0);if(dispatch.Resolve(guide,decision,Shot(2,true)).step?.id!=operation.id)throw new Exception("Checkbox fabricated a physical state change");
   if(dispatch.Resolve(guide,decision,Shot(3,null)).step!=null||Acceptance.Known(operation.plan!,Shot(3,null)))throw new Exception("Unknown mechanism treated as normal");
   if(!Acceptance.Matches(operation.plan!,Shot(4,false))||Acceptance.Matches(operation.plan!,Shot(4,true))||!FixedGuide.Flags(operation.plan).Contains("2"))throw new Exception("False-state detector or watch identity failed");
   if(dispatch.Resolve(guide,decision,Shot(4,false)).step?.id!=loot.id)throw new Exception("Physical restoration failed to resume original goal");
  }finally{File.Delete(path);}
 }
}

