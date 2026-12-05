using System;
using System.IO;
using System.Linq;
using System.Text.Json;
namespace GuideTestHud;
static class DialogueGroups {
 public const string Kenneth="向肯尼斯汇报夺回海德要塞并领取黄铜短刀，继续交谈，选择愿意为他效力，听完接受后的回应。";
 public const string Policy="同一NPC同一次交互内能快速连续完成的对话应合成一个有最终验收结果的目标，不按第一段、第二段、出现选项拆成多个待办，不为凑五步缓存拆碎对话。涉及互斥选择、不同NPC、不同地点或必须独立验收的奖励时才拆开；不得把提前规划说成玩家已完成。";
 public static string Context=>Policy+"\n已审阅的肯尼斯交差对话组，若尚未完成且此阶段适用，请原样使用instruction："+Kenneth+" 验收用400221（黄铜短刀）与1045389222（接受效力后的回应）同时为true。这是来源映射加本次用户确认/状态对照的试用组合，不证明任何未来阶段或穷尽全部台词。已经完成这组时继续真正后续目标，不拆开重复下发。";
 public static GoalPlan Resolve(GoalPlan p,JsonElement catalog){
  if(p.instruction!=Kenneth)return p;
  foreach(var id in new[]{"400221","1045389222"})if(!catalog.GetProperty("flags").EnumerateArray().Any(x=>x.GetProperty("id").GetString()==id))throw new Exception("合并对话缺少来源标记");
  return p with{mode="all_flags_true",target="400221,1045389222",evidence="共同核对领奖400221及接受效力后的回应1045389222。来源SaveForge v1.8.1 quests.go 432/435行；本规则曾作一次用户报告与状态核对，当前是否完成由实时读数判断。",limitation="试用对话组合；435行属于混杂观察，不将其全部标记自动推广为通用充分条件。仅核对本组终点，不证明后续要塞对话或全部台词穷尽。"};
 }
 public static void Tests(){
  using var c=JsonDocument.Parse("{\"flags\":[{\"id\":\"400221\"},{\"id\":\"1045389222\"}]}");
  var p=new GoalPlan(Kenneth,"manual","","候选","");var combined=Resolve(p,c.RootElement);
  var rewardOnly=JsonSerializer.SerializeToElement(new{flags=new System.Collections.Generic.Dictionary<string,bool>{{"400221",true},{"1045389222",false}}});
  if(Acceptance.Matches(combined,rewardOnly))throw new Exception("Reward alone completed service dialogue");
  if(Resolve(p with{instruction="选择拒绝为肯尼斯效力。"},c.RootElement).mode!="manual")throw new Exception("Different choice rewritten");
  if(Resolve(p with{instruction="返回海德要塞与肯尼斯谈后续。"},c.RootElement).mode!="manual")throw new Exception("Future phase conflated");
  File.WriteAllText(Path.Combine(Hud.Root,"dialogue-group-tests.json"),"{\"passed\":3,\"failed\":0}");
 }
}
