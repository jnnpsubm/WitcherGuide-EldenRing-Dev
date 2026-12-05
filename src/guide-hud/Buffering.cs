using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text.Json;
using System.Threading.Tasks;
using System.Collections.Generic;
using System.Windows.Controls;
using System.Windows.Media;

namespace GuideTestHud;
sealed record Forecast(GoalPlan plan,string searchQuery);
sealed partial class Hud {
 readonly GoalBuffer goalBuffer=new(Path.Combine(Root,"ready-goals.json"));
 readonly Backend bufferBackend=new("prefetch-codex-session.json");
 bool fillingBuffer;string bufferSession="",bufferProblem="";int bufferFailures;
 DateTime bufferRetryAt=DateTime.MinValue;
 string bufferWatchedMap="";
 readonly List<string> rejectedDrafts=new();
 readonly TextBlock bufferInfo=new(){FontSize=11,Foreground=Brushes.LightBlue,Margin=new System.Windows.Thickness(0,0,0,6)};
 string bufferStage="尚未开始";DateTime bufferStageAt=DateTime.UtcNow;
 static string[] GoalFlags(GoalPlan? p)=>p?.mode==ShopStock.Mode?ShopStock.Flags(p.target):p?.mode is "flag_true" or "all_flags_true"?p.target.Split(','):Array.Empty<string>();
 void WatchBuffered()=>DetectorResearch.Watch(GoalFlags(acceptance.Plan).Concat(goalBuffer.Items.SelectMany(x=>GoalFlags(x.plan))).Concat(AreaChecklist.Flags(map)));
 void EnsureBuffer(){
  if(FixedMode)return;
  if(closing||!running||!validated||latestSample.ValueKind!=JsonValueKind.Object||!chatGoal.HasGoal)return;
  if(bufferWatchedMap!=map){bufferWatchedMap=map;WatchBuffered();}
  var facts=Path.Combine(Root,"user-confirmed-progress.json");
  var key=TestedHash+":"+bufferSession+":"+(latestSample.TryGetProperty("saveSlot",out var slot)?slot.ToString():"未知槽位")+":"+(File.Exists(facts)?Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(facts))):"");
  if(goalBuffer.Align(key,chatGoal.Text)){bufferFailures=0;bufferProblem="";bufferRetryAt=DateTime.MinValue;WatchBuffered();Log("缓冲已重置",new{anchor=chatGoal.Text});}
  if(fillingBuffer||requestingNext||goalBuffer.Count>=GoalBuffer.Capacity||bufferFailures>=3||DateTime.UtcNow<bufferRetryAt||acceptance.Plan?.instruction!=chatGoal.Text||acceptance.Plan.mode=="manual"||acceptance.Fired)return;
  _=FillBuffer();
 }
 static object ForecastSchema(int count)=>new{type="object",additionalProperties=false,required=new[]{"steps"},properties=new{steps=new{type="array",minItems=count,maxItems=count,items=new{type="object",additionalProperties=false,required=new[]{"plan","searchQuery"},properties=new{plan=Acceptance.Schema,searchQuery=new{type="string"}}}}}};
 async Task FillBuffer(){
  fillingBuffer=true;bufferProblem="";var epoch=goalBuffer.Epoch;var count=GoalBuffer.Capacity-goalBuffer.Count;var predecessor=goalBuffer.Tail;
  try{
   var current=chatGoal.Text;var catalog=DetectorResearch.Prepare(predecessor,map,false);
   var factsPath=Path.Combine(Root,"user-confirmed-progress.json");var facts=File.Exists(factsPath)?File.ReadAllText(factsPath):"";
   var prompt=$"为单线攻略提前准备后续{count}个小步骤，用于五步缓冲。当前正在执行的任务尚未完成：{current}。\n已准备但尚未执行的后续任务："+JsonSerializer.Serialize(goalBuffer.Items)+"\n从上述链条末尾之后继续。只把前序完成作为未来执行的前提，不声明玩家已经完成。每步instruction不超过120字，不重复当前、缓存或已完成目标。不能为凑数量随意改路线，避免互斥或不可逆选择。每步提供英文物品/NPC/地点名searchQuery供本地检索。验收条件应对应真实可测结果，不能用地点证明交互，也不能用拥有证明使用或交付。没有ID依据时暂填manual，后续会研究，不能编造ID。\n已完成："+JsonSerializer.Serialize(todos.Items.Where(x=>x.Done).TakeLast(18))+"\n用户确认："+facts+"\n当前真实快照（不是未来状态）："+latestSample.GetRawText()+"\n来源目录："+catalog;
   WriteBufferStatus("规划后续步骤");
   prompt+="\n"+DialogueGroups.Context;
   prompt+="\n"+PlanQuality.Policy+"\n此前失败草稿与原因（必须修正，不得照抄重试）："+JsonSerializer.Serialize(rejectedDrafts.TakeLast(8));
   prompt+="\n离开区域前的固定拾取检查（必须优先补齐，不按价值静默省略）："+AreaChecklist.Context(map,latestSample);
   var reply=await bufferBackend.AskAsync(prompt,ForecastSchema(count));
   var response=ModelJson.Object(reply,"steps");var forecasts=response.GetProperty("steps").Deserialize<Forecast[]>()??throw new Exception("缓存规划为空");
   if(forecasts.Length!=count)throw new Exception("缓存规划数量不符");
   foreach(var forecast in forecasts){
    if(closing||goalBuffer.Epoch!=epoch||goalBuffer.Tail!=predecessor)return;
    if(PlanQuality.IsSurvey(forecast.plan)){rejectedDrafts.Add(forecast.plan.instruction+"：后台调查，禁止作为玩家待办");Log("缓冲草稿已拒绝",new{forecast.plan.instruction,reason="后台调查非玩家行动"});throw new Exception("草稿把后台调查当作玩家行动，正在重新规划具体目标。");}
    WriteBufferStatus("准备检测："+forecast.plan.instruction);
    catalog=DetectorResearch.Prepare(forecast.plan.instruction+" "+forecast.searchQuery,map,false);
    var plan=forecast.plan;
    // Validate all forecasts against their own retrieved sources. Manual proposals get
    // research before admission; they never occupy a ready slot.
    if(plan.mode=="manual"){
     var refined=await bufferBackend.AskAsync("为以下未来任务准备自动验收，不改变instruction。不能把假设执行当已完成。使用附带源码及运行时表映射；仅能选择有依据的flag_true/all_flags_true/map_arrival。确实无依据则manual。\n任务："+JsonSerializer.Serialize(plan)+"\n检测依据："+catalog,Acceptance.Schema);
     plan=Acceptance.Parse(refined,catalog);
    }else plan=Acceptance.Parse(JsonSerializer.Serialize(plan),catalog);
    if(plan.instruction!=forecast.plan.instruction)throw new Exception("检测研究改变了预备任务");
    var revised=false;
    if(plan.mode=="manual"){
     // Drafts have not been issued to the player. A compound future goal may be
     // narrowed to its first observable milestone, then its old suffix is discarded.
     var narrowed=await bufferBackend.AskAsync("这条尚未下发的预备任务无法整体自动验收。请按实际证据调整验收范围；同NPC快速连续对话应合并到有依据的最终回应，不再逐句切碎。其他复合任务可缩小到原路线的首个可观测里程碑。允许改写instruction以准确匹配证据；不得跳过前置步骤或仅为凑数量换路线。确实无依据仍manual，旧后缀将重新计算。\n"+DialogueGroups.Context+"\n原任务："+JsonSerializer.Serialize(plan)+"\n前序任务："+predecessor+"\n证据："+catalog,Acceptance.Schema);
     plan=Acceptance.Parse(narrowed,catalog);revised=true;
    }
    if(consumedConditions.Contains(Acceptance.Key(plan))||Acceptance.Key(plan)==(acceptance.Plan==null?"":Acceptance.Key(acceptance.Plan)))throw new Exception("预备任务重复已验收或当前检测条件");
    AreaChecklist.CheckExit(plan,map,latestSample,GoalFlags(acceptance.Plan).Concat(goalBuffer.Items.SelectMany(x=>GoalFlags(x.plan))));
    await DetectorResearch.Preflight(plan);
    if(closing||goalBuffer.Epoch!=epoch||!running)return;
    if(!goalBuffer.Add(epoch,predecessor,plan,DateTimeOffset.UtcNow))return;
    predecessor=plan.instruction;bufferFailures=0;WatchBuffered();WriteBufferStatus("检测已准备");Log("缓冲目标就绪",new{plan,count=goalBuffer.Count});
    if(revised)return;
   }
  }catch(Exception ex){if(!closing&&goalBuffer.Epoch==epoch){bufferFailures++;rejectedDrafts.Add(bufferStage+"；失败原因："+ex.Message);bufferRetryAt=DateTime.UtcNow.AddSeconds(5*bufferFailures);bufferProblem=ex.Message;Log("缓冲填充失败",new{error=ex.Message,count=goalBuffer.Count,attempt=bufferFailures});}}
  finally{fillingBuffer=false;if(!closing)WriteBufferStatus(bufferProblem.Length>0?"等待补齐检测":"就绪");}
 }
 bool TryAdvanceBuffered(bool automatic,bool recovery){
  if(goalBuffer.Count==0||goalBuffer.Anchor!=chatGoal.Text||!running||closing||latestSample.ValueKind!=JsonValueKind.Object||(DateTime.UtcNow-lastSample).TotalSeconds>3)return false;
  try{Acceptance.Parse(JsonSerializer.Serialize(goalBuffer.Items[0].plan),File.ReadAllText(Path.Combine(Root,"data/detection-catalog.json")));}
  catch(Exception ex){goalBuffer.Clear();bufferProblem="已丢弃失效缓存："+ex.Message;Log("缓冲校验失败",new{error=ex.Message});return false;}
  var previous=chatGoal.Text;var already=automatic&&acceptance.CompletionBasis=="already_satisfied";
  var item=goalBuffer.Take(previous);if(item==null)return false;
  todos.Complete(previous,automatic,already);
  var learningTask=recovery?Task.FromResult("恢复推进，不重复学习"):learning.Complete(previous,automatic?(already?"状态已满足":"自动检测完成"):"手动确认完成");
  var plan=item.plan;chatGoal.SetLocal(plan.instruction);acceptance.Install(plan,latestSample);attemptedContract=plan.instruction;learningStartedFor=plan.instruction;
  todos.SetCurrent(plan.instruction);RenderTodos();hint.Text=plan.instruction;note.Text=acceptance.Label;
  preparationProblem="";preparationRetries=0;retryAfter=DateTime.MaxValue;bufferFailures=0;bufferRetryAt=DateTime.MinValue;bufferProblem="";
  var pending=Path.Combine(Root,"pending-plan.json");if(File.Exists(pending))File.Delete(pending);
  WatchBuffered();Log("缓冲命中切换",new{previous,plan,remaining=goalBuffer.Count,preflightAt=item.preflightAt});WriteBufferStatus("已切换并补充");
  _=FinishBufferedLearning(learningTask,previous,plan.instruction);EnsureBuffer();return true;
 }
 async Task FinishBufferedLearning(Task<string> completion,string previous,string current){try{var result=await completion;Log("学习已完成",new{goal=previous,result});if(!closing&&chatGoal.Text==current&&!acceptance.Fired)await learning.Begin(current);}catch(Exception ex){Log("缓冲学习失败",new{error=ex.Message});}}
 void RenderBufferStatus(){
  if(FixedMode)return;
  var stage=fillingBuffer?(bufferStage.StartsWith("规划")?"规划中":"检测准备中"):(bufferProblem.Length>0?"准备受阻":"就绪");
  bufferInfo.Text=$"后续已准备 {goalBuffer.Count}/5 · {stage}"+(fillingBuffer?$" {Math.Max(0,(int)(DateTime.UtcNow-bufferStageAt).TotalSeconds)}秒":bufferProblem.Length>0?$"（尝试{bufferFailures}/3）":"");
  bufferInfo.ToolTip=bufferProblem.Length>0?bufferProblem:bufferStage;
 }
 void WriteBufferStatus(string stage){bufferStage=stage;bufferStageAt=DateTime.UtcNow;RenderBufferStatus();try{File.WriteAllText(Path.Combine(Root,"buffer-status.json"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,ready=goalBuffer.Count,capacity=GoalBuffer.Capacity,preparing=fillingBuffer,stage,error=bufferProblem,anchor=goalBuffer.Anchor}));}catch(IOException){}}
}
