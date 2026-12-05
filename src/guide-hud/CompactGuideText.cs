using System;
using System.Linq;
using System.Text.RegularExpressions;
namespace GuideTestHud;
static class CompactGuideText {
 public static string Instruction(GuideStep step){
  var text=step.plan?.instruction??"";
  var pickup=step.plan?.mode is "geometry_true" or "all_geometry_true"||step.id.Contains("pickup.")||step.id.StartsWith("deeproot.")&&Regex.IsMatch(step.id,@"\d{7,}$");
  if(!pickup)return text;if(UiI18n.IsEnglish)return text;
  // Coordinates and generic walking prose are redundant with the route. Keep
  // interaction, traversal and safety clauses; the full text stays in Details.
  return string.Join("。",Regex.Split(text,"[。；]").Where(s=>Regex.IsMatch(s,"跳|下落|电梯|升降|机关|门|打碎|钥匙|交付|不可逆|不要|必须|先|注意|气流|梯子")));
 }
}
