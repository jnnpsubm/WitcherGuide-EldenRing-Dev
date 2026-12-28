using System;
using System.Text.Json;

namespace GuideTestHud;

// Tickets 20261221-213430-50586a5e (#29) & 20261221-214307-c37a8dbb (#30):
// Live reload guidance at Prince of Death's Throne (m12_03_00_00, grace 71230):
// - revisit.fia-armor (400339): after obtaining Mending Rune (9502), if spawn flag 12039162 is still false,
//   point directly to Prince of Death's Throne grace (71230) so the player rests/reloads to spawn Fia's armor.
// - revisit.d-brother-remains (400348): after exhausting D's brother final talk (12039005), if spawn flag 4067 is still false,
//   point directly to Prince of Death's Throne grace (71230) so the player rests/reloads to spawn the Inseparable Sword & Twinned set.
internal static class FiaThroneReloadApproach {
 internal const string GoalFiaArmor="revisit.fia-armor";
 internal const string GoalDBrotherRemains="revisit.d-brother-remains";
 const string MapId="m12_03_00_00";
 const string GraceFlag="71230";
 const string GraceNameZh="死王子宝座赐福";
 const string GraceNameEn="Prince of Death's Throne Grace";
 static readonly float[] GracePos=new[]{-379.070f,149.572f,-201.848f};
 const double GraceU=4452.282,GraceV=3117.924,GraceHeight=546.946;
 const int GracePage=1;
 static readonly string[] AllWatchFlags=new[]{"9502","12039162","400339","4066","4067","12039005","400348","71230"};

 internal sealed record Phase(
  string StepId,
  string Id,
  string TitleZh,
  string TitleEn,
  string InstructionZh,
  string InstructionEn,
  string GraceFlag,
  string GraceNameZh,
  string GraceNameEn
 ){
  public string Title=>UiI18n.T(TitleZh,TitleEn);
  public string Instruction=>UiI18n.T(InstructionZh,InstructionEn);
  public string GraceName=>UiI18n.T(GraceNameZh,GraceNameEn);
 }

 internal static bool Handles(string? goal)=>goal is GoalFiaArmor or GoalDBrotherRemains;
 internal static string[] Watch(string? goal)=>Handles(goal)?AllWatchFlags:Array.Empty<string>();

 internal static Phase? Resolve(string? goal,JsonElement sample){
  if(!Handles(goal)||sample.ValueKind!=JsonValueKind.Object)return null;
  if(goal==GoalFiaArmor){
   if(SampleFlags.TryGetFlagBool(sample,"9502",out var gotRune)&&gotRune
      &&SampleFlags.TryGetFlagBool(sample,"400339",out var gotArmor)&&!gotArmor
      &&SampleFlags.TryGetFlagBool(sample,"12039162",out var armorReady)&&!armorReady){
    return new(
     GoalFiaArmor,"fia_armor_need_grace_reload",
     "菲雅套装｜在「死王子宝座」赐福休息刷新",
     "Fia's Set · Rest at Grace to Reload",
     "已取得死王子修复卢恩，套装尚未刷新。请前往「死王子宝座」赐福坐下休息或传送重进一次，随后即可在宝座旁拾取菲雅套装。",
     "Mending Rune obtained, but Fia's Set has not spawned yet. Rest at Prince of Death's Throne Grace (or fast-travel back) to reload, then loot the armor.",
     GraceFlag,GraceNameZh,GraceNameEn
    );
   }
   return null;
  }
  if(goal==GoalDBrotherRemains){
   if(SampleFlags.TryGetFlagBool(sample,"12039005",out var talked)&&talked
      &&SampleFlags.TryGetFlagBool(sample,"400348",out var gotSword)&&!gotSword
      &&SampleFlags.TryGetFlagBool(sample,"4067",out var spawned)&&!spawned){
    return new(
     GoalDBrotherRemains,"d_brother_need_grace_reload",
     "紧密孪生剑｜在「死王子宝座」赐福休息刷新",
     "Inseparable Sword · Rest at Grace to Reload",
     "已完成D的弟弟最后对话，遗物尚未刷新。请前往「死王子宝座」赐福坐下休息或传送重进一次，随后即可拾取紧密孪生剑和归还的孪生套装。",
     "D's brother's final dialogue is complete, but the loot has not spawned yet. Rest at Prince of Death's Throne Grace (or fast-travel back) to reload, then pick up the Inseparable Sword.",
     GraceFlag,GraceNameZh,GraceNameEn
    );
   }
  }
  return null;
 }

 internal static WorldTarget Target(Phase p)=>new(p.StepId,MapId,GracePos,"grace");
 internal static GuideMapPoint MapPoint(Phase p)=>new(p.StepId,p.GraceFlag,p.Title,GraceU,GraceV,GracePage,GraceHeight,MapId,"grace","m12_03_00_00:object:AEG099_060_9000","game-data-point");
 internal static string GraceAdvice(Phase p)=>UiI18n.T($"刷新赐福：{p.GraceName}（坐下休息刷新一次）",$"Reload Grace: {p.GraceName} (rest once to spawn)");
}
