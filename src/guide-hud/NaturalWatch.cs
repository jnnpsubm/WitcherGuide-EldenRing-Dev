using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
namespace GuideTestHud;
sealed class NaturalWatch {
 internal const string Hill="boss.1037510800",Next="altus.1036517700",Ticket="20261115-153625-f33d9c73",Map="m60_37_51_00";
 string? who,branch;DateTimeOffset last,start,changed,stable;int negative,positive;bool armed,latched;
 internal bool Watching=>who!=null;
 internal void Reset(){who=null;branch=null;negative=positive=0;armed=latched=false;}
 internal record Result(string outcome,string identity,DateTimeOffset beforeAt,DateTimeOffset firstTrueAt,DateTimeOffset at,string current,bool detected);
 internal Result? Tick(string identity,DateTimeOffset at,string? goal,bool? retreat,bool? killA,bool? killB,bool? second,bool detected,bool skipped){
  if(who!=identity||at<=last||at-last>TimeSpan.FromSeconds(3))Reset();last=at;
  if(skipped||retreat==null||killA!=false||killB!=false||second!=false){Reset();return null;}
  if(retreat==false){if(goal!=Hill){Reset();return null;}if(armed||latched)Reset();if(who==null){who=identity;start=at;}negative++;return null;}
  if(who==null||negative<2||latched)return null;if(!armed){armed=true;changed=at;}
  var result=goal==Next&&detected?"pass":goal==Hill&&!detected?"fail":null;
  if(result==null){positive=0;branch=null;if(at-changed>TimeSpan.FromSeconds(25))Reset();return null;}
  if(branch!=result){branch=result;stable=at;positive=0;}positive++;if(positive<3||at-stable<TimeSpan.FromSeconds(result=="pass"?2:15))return null;
  latched=true;return new(result,identity,start,changed,at,goal!,detected);
 }
}
sealed partial class Hud {
 readonly NaturalWatch natural=new();int naturalGamePid;string? naturalVersion;DateTimeOffset versionCheck;
 static bool? NaturalFlag(JsonElement flags,string k)=>flags.TryGetProperty(k,out var v)&&v.ValueKind is JsonValueKind.True or JsonValueKind.False?v.GetBoolean():null;
 void ObserveNatural(JsonElement s,FixedDecision decision){
  try{var goal=decision.kind=="active"?decision.step?.id:null;if(goal!=NaturalWatch.Hill&&!natural.Watching)return;
   if(naturalGamePid<=0||map!=NaturalWatch.Map||fixedGuide.Module.id!="altus.sweep.76302"||!s.TryGetProperty("hp",out var hp)||hp.GetInt32()<=0||!s.TryGetProperty("flags",out var flags)||flags.ValueKind!=JsonValueKind.Object||!s.TryGetProperty("at",out var stamp)||!stamp.TryGetDateTimeOffset(out var at)||(at-DateTimeOffset.UtcNow).Duration()>TimeSpan.FromSeconds(3)){natural.Reset();return;}
   if(DateTimeOffset.UtcNow>=versionCheck){versionCheck=DateTimeOffset.UtcNow.AddSeconds(5);var loaded=JsonNode.Parse(File.ReadAllText(Path.Combine(Root,"loaded-content-status.json")));naturalVersion=loaded?["processId"]?.GetValue<int>()==Environment.ProcessId?loaded?["librarySha256"]?.GetValue<string>():null;}
   var plan=fixedGuide.Module.steps.Single(x=>x.id==NaturalWatch.Hill).plan;if(string.IsNullOrWhiteSpace(naturalVersion)||plan?.mode!="flag_true"||plan.target!="1037510810"){natural.Reset();return;}
   var ret=NaturalFlag(flags,"1037510810");var r=natural.Tick($"{naturalGamePid}/{fixedGuide.CurrentSlot}/{fixedGuide.Profile.id}/{naturalVersion}",at,goal,ret,NaturalFlag(flags,"1037510800"),NaturalFlag(flags,"1041520800"),NaturalFlag(flags,"1041520820"),ret==true&&fixedGuide.Completed.Any(x=>x.id==NaturalWatch.Hill),fixedGuide.ManualSkipped.Any(x=>x.id==NaturalWatch.Hill));if(r==null)return;
   var body=r.outcome=="pass"?"自然游玩：山丘古龙撤退后已检测完成并接续下一目标，未击杀。这不是用户手动验收。":"自然游玩：撤退旗标已稳定置位至少15秒，向导仍要求山丘首战；原问题再次出现。";
   var folder=Path.Combine(Root,"feedback",NaturalWatch.Ticket);var path=Path.Combine(folder,"report.json");var before=File.ReadAllBytes(path);var report=JsonNode.Parse(File.ReadAllText(path))!.AsObject();var prior=report["status"]?.GetValue<string>();if(prior==FeedbackStore.Withdrawn||report["id"]?.GetValue<string>()!=NaturalWatch.Ticket)return;
   var eventId=Guid.NewGuid().ToString("N");var entry=new{eventId,issueId=NaturalWatch.Ticket,attemptId=eventId,at,kind="result",outcome=r.outcome,body,captureMode="natural_observation",rule="hill-retreat-v1",observed=r,slot=fixedGuide.CurrentSlot,journey=(int?)null,map,gamePid=naturalGamePid,flags=new{retreat=true,killA=false,killB=false,second=false},runtime=issueBridge.RuntimeVersions()};IssueBridge.Atomic(Path.Combine(folder,"retests",eventId,"result.json"),entry,false);
   if(r.outcome=="fail"&&!FeedbackStore.IsUserMark(prior)&&prior!="待处理"&&File.ReadAllBytes(path).SequenceEqual(before)){report["status"]="待处理";report["lastNaturalEvent"]=eventId;var e=JsonSerializer.Deserialize<FeedbackEntry>(report.ToJsonString())!;report["display"]=FeedbackStore.DisplayText(e.createdAt,e.kind,"待处理",e.description);IssueBridge.Atomic(path,report);issueLabel.Text="古龙首战问题已复现，已追加原单，无需再提。";}
  }catch(Exception ex){natural.Reset();if(lastNaturalError!=ex.Message){lastNaturalError=ex.Message;Log("natural_watch_error",new{reason=ex.Message});}}
 }
 string? lastNaturalError;
}
