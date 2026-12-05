using System;
using System.IO;
using System.Text.RegularExpressions;
namespace GuideTestHud;
static class PlanQuality {
 public const string Policy="清单核对、资料研究、检查是否有遗漏、记录可见宝箱/尸体/光点属于后台规划工作，不能转嫁成玩家待办，也不能当成五步缓冲的一格。只能下发有具体对象及完成事件的行动；缺资料时保留后台未核对记录，不编造东西、不让玩家空转调查、不宣称全收集。已明确列出的未拿物品必须保留。";
 public static bool IsSurvey(GoalPlan p)=>Regex.IsMatch(p.instruction,"检查|核对|记录|调查|清点|搜索|搜查|确认.*遗漏")&&!Regex.IsMatch(p.instruction,"拾取|取得|领取|击败|激活|交付|交给|交谈|购买|接受|学会");
 public static void RequireAction(GoalPlan p){if(IsSurvey(p))throw new Exception("清单调查属于后台工作，不能作为自动验收目标："+p.instruction);}
 public static void Tests(){
  GoalPlan P(string text)=>new(text,"manual","","待研究","");
  if(!IsSurvey(P("留在石盆旁，检查树脚一圈，记录看到的宝箱、尸体及固定光点位置。")))throw new Exception("Survey accepted");
  if(IsSurvey(P("检查塔内宝箱并拾取锻造石【2】。")))throw new Exception("Concrete pickup rejected");
  if(IsSurvey(P("前往雾林废墟入口。")))throw new Exception("Arrival rejected");
  File.WriteAllText(Path.Combine(Hud.Root,"plan-quality-tests.json"),"{\"passed\":3,\"failed\":0}");
 }
}
