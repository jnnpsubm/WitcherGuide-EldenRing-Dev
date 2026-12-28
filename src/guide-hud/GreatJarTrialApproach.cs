using System;
using System.Text.Json;

namespace GuideTestHud;

// Ticket ext-20261213-185219-4135f5b5:
// Great-Jar's Arsenal (npc.great-jar.arsenal) live stage guidance.
// Verified from m60_47_41_00 EMEVD + MSB:
//   - 1047419200: Great Jar talked to / trial started (three red duel signs appear)
//   - 1047412220: Red duel sign #1 (m60_47_41_00:region:1047412200 [-4.089, 141.882, 92.231])
//   - 1047412221: Red duel sign #2 (m60_47_41_00:region:1047412201 [-1.261, 141.242, 90.604])
//   - 1047412222: Red duel sign #3 (m60_47_41_00:region:1047412202 [-6.498, 141.409, 90.294])
//   - 1047419201: All three Knights of the Great Jar defeated -> return to Great Jar for 400470.
internal static class GreatJarTrialApproach {
 internal const string Goal="npc.great-jar.arsenal";
 internal const string Map="m60_47_41_00";
 internal const string FlagStarted="1047419200";
 internal const string FlagAllDefeated="1047419201";
 internal const string FlagSign1="1047412220";
 internal const string FlagSign2="1047412221";
 internal const string FlagSign3="1047412222";
 internal const string FlagComplete="400470";

 internal sealed record Phase(
  string Id,
  string TitleZh,
  string TitleEn,
  string InstructionZh,
  string InstructionEn,
  float[] Position,
  double U,
  double V,
  string Kind,
  string SourceId
 ){
  public string Title=>UiI18n.T(TitleZh,TitleEn);
  public string Instruction=>UiI18n.T(InstructionZh,InstructionEn);
 }

 // Base tile page 0 (X=47, Z=41): u = 256*47 - 7040 + x = 4992 + x, v = 16512 - 256*41 - z = 6016 - z
 internal static readonly Phase Sign1=new(
  "sign_1",
  "大壶的试炼（1/3）｜触碰第 1 个红色召唤记号并击败大壶骑士",
  "Great Jar Trial (1/3) · Touch Red Summon Sign #1 & Defeat Knight",
  "实时检测：三处红色召唤记号已出现。先前往第 1 个红色召唤记号，触碰召唤并击败大壶骑士（中途死亡会重置试炼）。",
  "Live check: Red duel signs are active. Go to Red Summon Sign #1, summon, and defeat the Knight of the Great Jar (dying resets the trial).",
  new[]{-4.089f,141.882f,92.231f},4987.911,5923.769,"enemy-guaranteed","m60_47_41_00:region:1047412200"
 );

 internal static readonly Phase Sign2=new(
  "sign_2",
  "大壶的试炼（2/3）｜触碰第 2 个红色召唤记号并击败大壶骑士",
  "Great Jar Trial (2/3) · Touch Red Summon Sign #2 & Defeat Knight",
  "实时检测：前往第 2 个红色召唤记号，触碰召唤并击败大壶骑士。",
  "Live check: Go to Red Summon Sign #2, summon, and defeat the Knight of the Great Jar.",
  new[]{-1.261f,141.242f,90.604f},4990.739,5925.396,"enemy-guaranteed","m60_47_41_00:region:1047412201"
 );

 internal static readonly Phase Sign3=new(
  "sign_3",
  "大壶的试炼（3/3）｜触碰第 3 个红色召唤记号并击败大壶骑士",
  "Great Jar Trial (3/3) · Touch Red Summon Sign #3 & Defeat Knight",
  "实时检测：前往最后 1 个红色召唤记号，触碰召唤并击败第 3 名大壶骑士。",
  "Live check: Go to Red Summon Sign #3, summon, and defeat the final Knight of the Great Jar.",
  new[]{-6.498f,141.409f,90.294f},4985.502,5925.706,"enemy-guaranteed","m60_47_41_00:region:1047412202"
 );

 internal static readonly Phase ClaimReward=new(
  "claim_reward",
  "大壶的试炼（完成）｜返回与大壶交谈领取「大壶众武护符」",
  "Great Jar Trial (Done) · Return to Great Jar for Great-Jar's Arsenal",
  "实时检测：三名大壶骑士已全部击败！返回大壶身前交谈，领取「大壶众武护符」。",
  "Live check: All three Knights of the Great Jar defeated! Speak to the Great Jar to claim Great-Jar's Arsenal.",
  new[]{-9.41f,145.06f,121.07f},4982.59,5894.93,"npc","m60_23_20_01:actor:m60_47_41_00-c4492_9000 (talk 221006000)"
 );

 internal static string[] Watch(string? stepId)=>
  stepId==Goal?new[]{FlagStarted,FlagAllDefeated,FlagSign1,FlagSign2,FlagSign3,FlagComplete}:Array.Empty<string>();

 static bool? Flag(JsonElement sample,string flag){
  if(sample.ValueKind!=JsonValueKind.Object||!sample.TryGetProperty("flags",out var f)||f.ValueKind!=JsonValueKind.Object)return null;
  return f.TryGetProperty(flag,out var v)&&v.ValueKind is JsonValueKind.True or JsonValueKind.False?v.GetBoolean():null;
 }

 internal static Phase? Resolve(string? stepId,JsonElement sample){
  if(stepId!=Goal)return null;
  if(Flag(sample,FlagComplete)==true)return null;
  if(Flag(sample,FlagAllDefeated)==true)return ClaimReward;
  // Once the player has accepted the trial (1047419200=true) — or any sign flag is already triggered — guide through the 3 red signs sequentially.
  var started=Flag(sample,FlagStarted)==true;
  var s1=Flag(sample,FlagSign1)==true;
  var s2=Flag(sample,FlagSign2)==true;
  var s3=Flag(sample,FlagSign3)==true;
  if(!started&&!s1&&!s2&&!s3)return null;
  if(!s1)return Sign1;
  if(!s2)return Sign2;
  if(!s3)return Sign3;
  return ClaimReward;
 }

 internal static WorldTarget Target(Phase p)=>new(Goal,Map,p.Position,p.Kind);

 internal static GuideMapPoint MapPoint(Phase p)=>new(
  Goal,FlagComplete,p.Title,p.U,p.V,0,p.Position[1],Map,p.Kind,p.SourceId,"game-data-point"
 );

 public static void Tests(){
  using var before=JsonDocument.Parse("{\"flags\":{\"1047419200\":false,\"1047419201\":false,\"400470\":false}}");
  if(Resolve(Goal,before.RootElement)!=null)throw new Exception("GreatJarTrialApproach activated before trial started");
  using var atStart=JsonDocument.Parse("{\"flags\":{\"1047419200\":true,\"1047419201\":false,\"1047412220\":false,\"1047412221\":false,\"1047412222\":false}}");
  if(Resolve(Goal,atStart.RootElement)?.Id!="sign_1")throw new Exception("GreatJarTrialApproach did not point to sign_1");
  using var after1=JsonDocument.Parse("{\"flags\":{\"1047419200\":true,\"1047419201\":false,\"1047412220\":true,\"1047412221\":false,\"1047412222\":false}}");
  if(Resolve(Goal,after1.RootElement)?.Id!="sign_2")throw new Exception("GreatJarTrialApproach did not advance to sign_2");
  using var after2=JsonDocument.Parse("{\"flags\":{\"1047419200\":true,\"1047419201\":false,\"1047412220\":true,\"1047412221\":true,\"1047412222\":false}}");
  if(Resolve(Goal,after2.RootElement)?.Id!="sign_3")throw new Exception("GreatJarTrialApproach did not advance to sign_3");
  using var done3=JsonDocument.Parse("{\"flags\":{\"1047419200\":true,\"1047419201\":true,\"400470\":false}}");
  if(Resolve(Goal,done3.RootElement)?.Id!="claim_reward")throw new Exception("GreatJarTrialApproach did not return to Great Jar after 3 defeats");
  using var claimed=JsonDocument.Parse("{\"flags\":{\"1047419200\":true,\"1047419201\":true,\"400470\":true}}");
  if(Resolve(Goal,claimed.RootElement)!=null)throw new Exception("GreatJarTrialApproach stayed active after 400470 claimed");
  if(Resolve("other.step",atStart.RootElement)!=null)throw new Exception("GreatJarTrialApproach leaked to unrelated step");
 }
}
