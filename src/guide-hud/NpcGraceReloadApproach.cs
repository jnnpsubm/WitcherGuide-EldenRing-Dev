using System;
using System.Text.Json;

namespace GuideTestHud;

// Tickets 20261222-123607-d22a926b (#03) & 20261222-214856-586fbed3 (#55):
// Live grace-reload guidance when quest prerequisite is met, reward is not yet looted,
// and the post-reload spawn/dialogue flag is still false:
// - revisit.iji-remains (400240,400241): after telling Iji about Blaidd's death (1034499242),
//   if Iji-dead/reload flag 1034495002 is still false, point directly to Road to the Manor grace (76213).
// - revisit.patches-magma-whip (400182): after delivering Bull-Goat request (16009358 & 16002721),
//   if post-reload dialogue option flag 16009366 (and completion 16009367) are still false,
//   point directly to Volcano Manor grace (71602).
internal static class NpcGraceReloadApproach {
 internal const string GoalIjiRemains="revisit.iji-remains";
 internal const string GoalPatchesMagmaWhip="revisit.patches-magma-whip";

 static readonly float[] IjiGracePos=new[]{180.060f,272.870f,-196.560f};
 const string IjiMapId="m60_08_12_02";
 const string IjiGraceFlag="76213";
 const double IjiGraceU=1716.06,IjiGraceV=4036.56,IjiGraceHeight=272.87;

 static readonly float[] PatchesGracePos=new[]{40.880f,4.950f,-60.270f};
 const string PatchesMapId="m16_00_00_00";
 const string PatchesGraceFlag="71602";
 const double PatchesGraceU=2228.78,PatchesGraceV=2894.41,PatchesGraceHeight=4.95;

 static readonly string[] IjiWatchFlags=new[]{"1034499242","1034495002","1034495006","400240","400241","76213"};
 static readonly string[] PatchesWatchFlags=new[]{"16009358","16002721","16009366","16009367","400182","71602"};

 internal sealed record Phase(
  string StepId,
  string Id,
  string MapId,
  float[] GracePos,
  double GraceU,
  double GraceV,
  double GraceHeight,
  int GracePage,
  string SourceId,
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

 internal static bool Handles(string? goal)=>goal is GoalIjiRemains or GoalPatchesMagmaWhip;
 internal static string[] Watch(string? goal)=>goal==GoalIjiRemains?IjiWatchFlags:goal==GoalPatchesMagmaWhip?PatchesWatchFlags:Array.Empty<string>();

 internal static Phase? Resolve(string? goal,JsonElement sample){
  if(!Handles(goal)||sample.ValueKind!=JsonValueKind.Object)return null;
  if(goal==GoalIjiRemains){
   var gotBoth=SampleFlags.TryGetFlagBool(sample,"400240",out var b0)&&b0
               &&SampleFlags.TryGetFlagBool(sample,"400241",out var b1)&&b1;
   if(!gotBoth
      &&SampleFlags.TryGetFlagBool(sample,"1034499242",out var told)&&told
      &&SampleFlags.TryGetFlagBool(sample,"1034495002",out var ijiDead)&&!ijiDead){
    return new(
     GoalIjiRemains,"iji_remains_need_grace_reload",
     IjiMapId,IjiGracePos,IjiGraceU,IjiGraceV,IjiGraceHeight,0,
     "m60_08_12_02:object:m60_34_49_00-AEG099_060_9000",
     "伊吉遗物｜在「通往城寨的道路」赐福休息刷新",
     "Iji's Remains · Rest at Grace to Reload",
     "已向伊吉告知布莱泽的结局，遗物尚未刷新。请前往「通往城寨的道路」赐福坐下休息或传送重进一次，再回铁砧旁拾取伊吉铃珠与镜面盔。",
     "You told Iji about Blaidd's fate, but his remains have not spawned yet. Rest at Road to the Manor Grace (or fast-travel back) to reload, then loot his anvil.",
     IjiGraceFlag,"通往城寨的道路赐福","Road to the Manor Grace"
    );
   }
   return null;
  }
  if(goal==GoalPatchesMagmaWhip){
   if(SampleFlags.TryGetFlagBool(sample,"16009358",out var done1)&&done1
      &&SampleFlags.TryGetFlagBool(sample,"16002721",out var done2)&&done2
      &&SampleFlags.TryGetFlagBool(sample,"400182",out var gotWhip)&&!gotWhip
      &&SampleFlags.TryGetFlagBool(sample,"16009366",out var optReady)&&!optReady
      &&!(SampleFlags.TryGetFlagBool(sample,"16009367",out var claimed)&&claimed)){
    return new(
     GoalPatchesMagmaWhip,"patches_magma_whip_need_grace_reload",
     PatchesMapId,PatchesGracePos,PatchesGraceU,PatchesGraceV,PatchesGraceHeight,0,
     "BonfireWarpParam:160002",
     "熔岩烛台鞭｜在「火山官邸」赐福休息刷新",
     "Magma Whip · Rest at Grace to Reload",
     "已向帕奇交付大角委托，领奖对话尚未刷新。请前往「火山官邸」赐福坐下休息或传送重进一次，再回去找帕奇选「报酬呢？」领取熔岩烛台鞭。",
     "Bull-Goat request turned in, but Patches' reward dialogue is not ready yet. Rest at Volcano Manor Grace to reload, then ask for your reward.",
     PatchesGraceFlag,"火山官邸赐福","Volcano Manor Grace"
    );
   }
  }
  return null;
 }

 internal static WorldTarget Target(Phase p)=>new(p.StepId,p.MapId,p.GracePos,"grace");
 internal static GuideMapPoint MapPoint(Phase p)=>new(p.StepId,p.GraceFlag,p.Title,p.GraceU,p.GraceV,p.GracePage,p.GraceHeight,p.MapId,"grace",p.SourceId,"game-data-point");
 internal static string GraceAdvice(Phase p)=>UiI18n.T($"刷新赐福：{p.GraceName}（坐下休息刷新一次）",$"Reload Grace: {p.GraceName} (rest once to spawn)");
}
