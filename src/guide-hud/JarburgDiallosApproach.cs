using System;
using System.Collections.Generic;
using System.Text.Json;

namespace GuideTestHud;

// Tickets 20261216-154851-f805473d, 20261216-155119-25be7bcb, 20261216-155214-40c9d4ea,
// 20261216-155415-1b081c1e, 20261216-155553-9a11ae99, 20261216-155707-fdd87dc9, 20261216-160258-a71c46c3:
// Live EMEVD-verified state machine for the Jarburg Diallos / Jar-Bairn questline (m60_39_44_00):
// - common.emevd EVENT 3459 (Diallos: 3456 + 1039449263 -> rest -> 3450 [shack]; 3827 -> 3451 [wounded]; 1039449285 -> rest -> 1039449316 [loot])
// - common.emevd EVENT 3839 (Jar-Bairn: 3825 + 1039449258 + (1043399313|3663) -> 3826; 3826 + 1039449278 -> rest -> 3827 [moved]; 3827 + 3443 + 1039449270 -> rest -> 3828 [kneeling]; 1039449285 -> rest -> 1039449296 [porch])
// - m60_39_44_00.emevd EVENT 1039443727 (RestartOnRest 5-reload counter while 3450 ON: 1039449274 -> 9275 -> 9276 -> 9277 -> 9278; NO nighttime check!)
// Whenever the expected actor or loot has NOT yet spawned in live memory, HUD & map marker automatically redirect to Jarburg Grace (76245) or the missing prerequisite NPC with exact progress.
internal static class JarburgDiallosApproach {
 internal const string GoalShack="revisit.diallos-jarburg";
 internal const string GoalPorchJarBairn="revisit.diallos-jarburg.jarbairn";
 internal const string GoalGraceReload="revisit.diallos-jarburg.grace-reload";
 internal const string GoalWounded="revisit.diallos-jarburg.wounded";
 internal const string GoalAfterRaidJarBairn="revisit.diallos-jarburg.jarbairn-after-raid";
 internal const string GoalKneelingJarBairn="revisit.diallos-jarburg.jarbairn-kneeling";
 internal const string GoalRemains="revisit.diallos-remains";

 internal sealed record Phase(
  string StepId,
  string Flag,
  string Id,
  string TitleZh,
  string TitleEn,
  string InstructionZh,
  string InstructionEn,
  string Map,
  float[] Position,
  double U,
  double V,
  int Page,
  string Kind,
  string SourceId,
  string GraceFlag,
  string GraceNameZh,
  string GraceNameEn
 ){
  public string Title=>UiI18n.T(TitleZh,TitleEn);
  public string Instruction=>UiI18n.T(InstructionZh,InstructionEn);
  public string GraceName=>UiI18n.T(GraceNameZh,GraceNameEn);
 }

 const string JarburgMap="m60_39_44_00";
 const string JarburgGraceFlag="76245";
 const string JarburgGraceZh="壶村赐福";
 const string JarburgGraceEn="Jarburg Grace";
 static readonly float[] GracePos=new[]{47.52f,221.25f,-59.60f};
 const double GraceU=2991.52,GraceV=5307.60;
 static readonly float[] PorchPos=new[]{22.071f,224.758f,-26.869f};
 const double PorchU=2966.07,PorchV=5274.87;
 static readonly float[] MovedJarPos=new[]{47.612f,213.177f,-18.088f};
 const double MovedJarU=2991.61,MovedJarV=5266.09;
 static readonly float[] KneelJarPos=new[]{42.549f,212.208f,5.392f};
 const double KneelJarU=2986.55,KneelJarV=5242.61;

 static readonly string[] AllWatchFlags=new[]{
  "3440","3443","3450","3451","3456",
  "3820","3825","3826","3827","3828",
  "1039449258","1039449263","1039449265","1039449266",
  "1039449270","1039449274","1039449275","1039449276","1039449277","1039449278",
  "1039449285","1039449296","1039449305","1039449315","1039449316",
  "1039442715","400451","400452","76245"
 };

 internal static bool Handles(string? goal)=>goal is GoalShack or GoalPorchJarBairn or GoalGraceReload or GoalWounded or GoalAfterRaidJarBairn or GoalKneelingJarBairn or GoalRemains;

 internal static string[] Watch(string? goal)=>Handles(goal)?AllWatchFlags:Array.Empty<string>();

 static bool? Flag(JsonElement f,string id)=>f.TryGetProperty(id,out var v)&&v.ValueKind is JsonValueKind.True or JsonValueKind.False?v.GetBoolean():null;

 static int ReloadCounter(JsonElement f){
  int n=0;
  if(Flag(f,"1039449274")==true)n++;
  if(Flag(f,"1039449275")==true)n++;
  if(Flag(f,"1039449276")==true)n++;
  if(Flag(f,"1039449277")==true)n++;
  if(Flag(f,"1039449278")==true)n++;
  return n;
 }

 static Phase GracePhase(string stepId,string flag,string id,string titleZh,string titleEn,string instrZh,string instrEn)=>new(
  stepId,flag,id,titleZh,titleEn,instrZh,instrEn,
  JarburgMap,GracePos,GraceU,GraceV,0,"grace",
  "m60_39_44_00:object:bonfire:1039441950 (grace 76245)",
  JarburgGraceFlag,JarburgGraceZh,JarburgGraceEn
 );

 static Phase NpcPhase(string stepId,string flag,string id,string titleZh,string titleEn,string instrZh,string instrEn,float[] pos,double u,double v,string sourceId)=>new(
  stepId,flag,id,titleZh,titleEn,instrZh,instrEn,
  JarburgMap,pos,u,v,0,"npc",sourceId,
  JarburgGraceFlag,JarburgGraceZh,JarburgGraceEn
 );

 static Phase BuildRaidReloadPhase(string stepId,JsonElement f){
  // EVENT 3839 requires 3826 ON + 1039449278 ON -> rest -> 3827 ON -> EVENT 3459 sets 3451 ON.
  if(Flag(f,"3825")==true&&Flag(f,"3826")!=true&&Flag(f,"3827")!=true&&Flag(f,"3828")!=true){
   if(Flag(f,"1039449258")==false){
    return NpcPhase(
     stepId,"1039449258","raid_need_jarbairn_alex_talk",
     "壶村遇袭前置｜先找台阶上的小壶谈完亚历山大",
     "Jarburg Raid Prereq · Exhaust Jar-Bairn's Earlier Dialogue",
     "实时检测：小壶尚未进入 3826 阶段（缺少 1039449258）。请先与屋前台阶上的小壶交谈到台词重复，再回赐福刷新。",
     "Live check: Jar-Bairn is still in stage 3825 (1039449258 not set). Exhaust Jar-Bairn's dialogue on the porch first, then rest at the grace.",
     PorchPos,PorchU,PorchV,"m60_39_44_00:actor:c4491_9000 (1039440705)"
    );
   }
   return GracePhase(
    stepId,"3826","raid_need_stage_3826_reload",
    "壶村遇袭前置｜在「壶村」赐福刷新一次（推进小壶阶段）",
    "Jarburg Raid Prereq · Rest at Jarburg Grace (Advance Stage)",
    "实时检测：小壶阶段尚未推进到 3826。请在「壶村」赐福坐下休息或消磨时间刷新一次（并确保已在红狮子城/拉塔恩战场与亚历山大对话过）。",
    "Live check: Jar-Bairn stage has not advanced to 3826 yet. Rest or pass time at Jarburg Grace once (also ensure you spoke with Alexander after Radahn)."
   );
  }
  int cnt=ReloadCounter(f);
  if(Flag(f,"1039449278")==true){
   return GracePhase(
    stepId,"3451","raid_reload_final",
    "壶村遇袭刷新（5/5）｜再在「壶村」赐福刷新最后 1 次",
    "Jarburg Raid Reload (5/5) · Rest 1 Final Time at Jarburg Grace",
    "实时检测：壶村 5 次重载计数已满（5/5）！现在在「壶村」赐福坐下休息或消磨时间刷新最后 1 次（无需特定时段），即可触发偷猎者遇袭并刷出负伤的狄亚罗斯。",
    "Live check: Jarburg 5/5 reload counter complete! Rest or pass time at Jarburg Grace one final time (any time of day) to trigger the raid and spawn wounded Diallos."
   );
  }
  return GracePhase(
   stepId,"1039449278",$"raid_reload_{cnt}_of_5",
   $"壶村遇袭刷新（{cnt}/5）｜在「壶村」赐福消磨时间刷新",
   $"Jarburg Raid Reload ({cnt}/5) · Pass Time at Jarburg Grace",
   $"实时检测：原版事件 1039443727 需在壶村累计刷新 5 次才触发遇袭（当前 {cnt}/5）。游戏并无「必须夜晚」判定——坐「壶村」赐福选「消磨时间」（任意时段）即可触发区域重载并 +1，重复至 5/5 后再刷 1 次即可。",
   $"Live check: Native EMEVD 1039443727 requires 5 area reloads in Jarburg before the raid triggers (currently {cnt}/5). Nighttime is NOT required—pass time to any period at Jarburg Grace to reload and increment (+1), then reload once more after 5/5."
  );
 }

 internal static Phase? Resolve(string? goal,JsonElement sample){
  if(!Handles(goal)||sample.ValueKind!=JsonValueKind.Object||!sample.TryGetProperty("flags",out var f)||f.ValueKind!=JsonValueKind.Object)return null;

  if(goal==GoalShack){
   if(Flag(f,"1039449305")==true||Flag(f,"3451")==true||Flag(f,"1039449315")==true)return null;
   if(Flag(f,"3450")==false){
    if(Flag(f,"1039449263")==false){
     return NpcPhase(
      GoalShack,"1039449263","shack_need_poacher_talk",
      "回访壶村｜先与台阶上的小壶谈完「偷猎者」",
      "Jarburg · Talk to Jar-Bairn About Poachers First",
      "实时检测：狄亚罗斯尚未出现在小屋旁（缺少小壶关于偷猎者的对话 1039449263）。先到台阶上与小壶对话直到重复，再去赐福刷新即可让狄亚罗斯出现。",
      "Live check: Diallos has not arrived at the shack yet because Jar-Bairn's poacher dialogue (1039449263) is incomplete. Exhaust Jar-Bairn's dialogue on the porch first, then reload at the grace.",
      PorchPos,PorchU,PorchV,"m60_39_44_00:actor:c4491_9000 (1039440705)"
     );
    }
    return GracePhase(
     GoalShack,"3450","shack_need_grace_reload",
     "回访壶村｜目标未刷新，请先到「壶村」赐福休息刷新",
     "Jarburg · Diallos Not Spawned Yet, Rest at Jarburg Grace",
     "实时检测：小屋旁的狄亚罗斯尚未刷新（状态 3450 未激活）。请前往「壶村」赐福坐下休息或消磨时间刷新一次（无需切特定时段），刷新后狄亚罗斯即会出现在小屋旁。",
     "Live check: Diallos at the shack has not spawned yet (flag 3450 OFF). Rest or pass time once at Jarburg Grace (any time of day) to reload the area and spawn him."
    );
   }
   return null;
  }

  if(goal==GoalPorchJarBairn){
   if(Flag(f,"1039449265")==true||Flag(f,"1039449270")==true||Flag(f,"1039449315")==true)return null;
   if(Flag(f,"1039442715")==true&&Flag(f,"3827")!=true&&Flag(f,"3451")!=true){
    return GracePhase(
     GoalPorchJarBairn,"1039442715","porch_jarbairn_sleeping",
     "回访壶村｜小壶正在睡觉，先去「壶村」赐福刷新醒来",
     "Jarburg · Jar-Bairn Is Asleep, Reload at Grace",
     "实时检测：小壶当前处于随机睡眠状态（1039442715）。请前往「壶村」赐福坐下休息或消磨时间刷新一次让他醒来，再回屋前台阶与他谈狄亚罗斯。",
     "Live check: Jar-Bairn is currently in his random sleeping state (1039442715). Rest or pass time at Jarburg Grace once to wake him, then talk to him on the porch."
    );
   }
   return null;
  }

  if(goal==GoalGraceReload){
   if(Flag(f,"3451")==true||Flag(f,"3827")==true||Flag(f,"1039449315")==true)return null;
   return BuildRaidReloadPhase(GoalGraceReload,f);
  }

  if(goal==GoalWounded){
   if(Flag(f,"1039449315")==true)return null;
   if(Flag(f,"3451")==false){
    return BuildRaidReloadPhase(GoalWounded,f);
   }
   return null;
  }

  if(goal==GoalAfterRaidJarBairn){
   if(Flag(f,"1039449270")==true||Flag(f,"3828")==true||Flag(f,"1039449285")==true||Flag(f,"1039449316")==true)return null;
   if(Flag(f,"3827")==false){
    return BuildRaidReloadPhase(GoalAfterRaidJarBairn,f);
   }
   return null;
  }

  if(goal==GoalKneelingJarBairn){
   if(Flag(f,"1039449285")==true||Flag(f,"1039449296")==true||Flag(f,"1039449316")==true)return null;
   if(Flag(f,"3828")==false){
    if(Flag(f,"1039449270")==false&&Flag(f,"3827")==true){
     return NpcPhase(
      GoalKneelingJarBairn,"1039449270","kneel_need_after_raid_talk",
      "回访壶村｜先与村中北侧的小壶交谈",
      "Jarburg · Talk to Jar-Bairn in Town First",
      "实时检测：尚未完成遇袭后村中小壶的对话（1039449270）。先与村中北侧的小壶对话完毕，再去赐福刷新一次，他才会跪在狄亚罗斯遗体旁。",
      "Live check: Post-raid Jar-Bairn talk (1039449270) is not done yet. Talk to Jar-Bairn in the middle of town first, then reload at the grace.",
      MovedJarPos,MovedJarU,MovedJarV,"m60_39_44_00:actor:c4491_9000 (1039440706)"
     );
    }
    return GracePhase(
     GoalKneelingJarBairn,"3828","kneel_need_grace_reload",
     "回访壶村｜小壶尚未移动到遗体旁，先去「壶村」赐福刷新",
     "Jarburg · Reload at Jarburg Grace for Kneeling Jar-Bairn",
     "实时检测：小壶尚未移动到狄亚罗斯遗体旁（状态 3828 未激活）。请前往「壶村」赐福坐下休息或消磨时间刷新一次，小壶即会跪在遗体旁。",
     "Live check: Jar-Bairn has not moved beside Diallos yet (flag 3828 OFF). Rest or pass time once at Jarburg Grace to reload and advance him."
    );
   }
   return null;
  }

  if(goal==GoalRemains){
   if(Flag(f,"400451")==true&&Flag(f,"400452")==true)return null;
   if(Flag(f,"1039449316")==false){
    if(Flag(f,"1039449285")==true||Flag(f,"1039449296")==true){
     return GracePhase(
      GoalRemains,"1039449316","remains_need_grace_reload",
      "回访壶村｜遗物尚未掉落，请到「壶村」赐福刷新一次",
      "Jarburg · Reload at Jarburg Grace to Spawn Diallos's Loot",
      "实时检测：小壶告别对话已完成，但狄亚罗斯遗物尚未刷新（1039449316 未激活）。请前往「壶村」赐福坐下休息或消磨时间刷新一次（无需切特定时段），刷新后即可回原处拾取面具、稀人卢恩与霍斯劳花瓣鞭。",
      "Live check: Jar-Bairn's farewell dialogue is done, but Diallos's loot has not spawned yet (1039449316 OFF). Rest or pass time once at Jarburg Grace (any time of day), then pick up his Mask, Numen's Rune, and Hoslow's Petal Whip."
     );
    }
    if(Flag(f,"3828")==true){
     return NpcPhase(
      GoalRemains,"1039449285","remains_need_kneel_talk",
      "回访壶村｜先与跪在遗体旁的小壶交谈，再刷新拿遗物",
      "Jarburg · Talk to Kneeling Jar-Bairn Before Loot Spawns",
      "实时检测：小壶仍跪在狄亚罗斯遗体旁，需先与他对话完毕（1039449285）再去赐福刷新一次，狄亚罗斯遗物才会掉落。",
      "Live check: Jar-Bairn is still kneeling beside Diallos. Exhaust his dialogue (1039449285) first, then reload at the grace to spawn Diallos's loot.",
      KneelJarPos,KneelJarU,KneelJarV,"m60_39_44_00:actor:c4491_9000 (1039440707)"
     );
    }
    return GracePhase(
     GoalRemains,"1039449316","remains_need_stage_reload",
     "回访壶村｜遗物尚未刷新，先到「壶村」赐福休息刷新",
     "Jarburg · Reload at Jarburg Grace to Advance Remains",
     "实时检测：狄亚罗斯遗物尚未掉落（1039449316 未激活）。请先前往「壶村」赐福坐下休息或消磨时间刷新，推进小壶剧情后再拾取遗物。",
     "Live check: Diallos's loot has not spawned yet (1039449316 OFF). Rest or pass time at Jarburg Grace to advance Jar-Bairn's scene first."
    );
   }
   return null;
  }

  return null;
 }

 internal static GuideMapPoint MapPoint(Phase p)=>new(p.StepId,p.Flag,p.Title,p.U,p.V,p.Page,p.Position[1],p.Map,p.Kind,p.SourceId,"native-phase-actor");
 internal static WorldTarget Target(Phase p)=>new(p.StepId,p.Map,p.Position,p.Kind);

 internal static string GraceAdvice(Phase p,JsonElement sample){
  bool? lit=sample.ValueKind==JsonValueKind.Object&&sample.TryGetProperty("flags",out var f)&&f.ValueKind==JsonValueKind.Object?Flag(f,p.GraceFlag):null;
  var state=lit switch{true=>UiI18n.T("（已激活）"," (Lit)"),false=>UiI18n.T("（未激活）"," (Unlit)"),_=>""};
  return UiI18n.T($"推荐传送赐福：{p.GraceName}{state}",$"Recommended Grace: {p.GraceName}{state}");
 }

 public static void Tests(){
  JsonElement S(Dictionary<string,bool> flags)=>JsonSerializer.SerializeToElement(new{flags});
  if(Resolve("other",S(new()))!=null)throw new Exception("Jarburg matched wrong goal");
  // 1. Shack Diallos not spawned yet -> grace reload (or poacher talk if 1039449263 false)
  if(Resolve(GoalShack,S(new(){{"3450",false},{"1039449263",false}}))?.Id!="shack_need_poacher_talk")throw new Exception("Jarburg shack missing poacher talk failed");
  if(Resolve(GoalShack,S(new(){{"3450",false},{"1039449263",true}}))?.Id!="shack_need_grace_reload")throw new Exception("Jarburg shack grace reload failed");
  if(Resolve(GoalShack,S(new(){{"3450",true},{"1039449305",false}}))!=null)throw new Exception("Jarburg shack active should return null");
  // 2. Grace reload 5-counter progress (0/5 -> 2/5 -> 5/5 -> done)
  if(Resolve(GoalGraceReload,S(new(){{"3826",true},{"3451",false},{"3827",false}}))?.Id!="raid_reload_0_of_5")throw new Exception("Jarburg raid 0/5 failed");
  if(Resolve(GoalGraceReload,S(new(){{"3826",true},{"3451",false},{"1039449274",true},{"1039449275",true}}))?.Id!="raid_reload_2_of_5")throw new Exception("Jarburg raid 2/5 failed");
  if(Resolve(GoalGraceReload,S(new(){{"3826",true},{"3451",false},{"1039449274",true},{"1039449275",true},{"1039449276",true},{"1039449277",true},{"1039449278",true}}))?.Id!="raid_reload_final")throw new Exception("Jarburg raid 5/5 final failed");
  if(Resolve(GoalGraceReload,S(new(){{"3451",true}}))!=null)throw new Exception("Jarburg raid already active should return null");
  // 3. Wounded Diallos not spawned yet -> redirects to grace counter
  if(Resolve(GoalWounded,S(new(){{"3826",true},{"3451",false},{"1039449315",false}}))?.Kind!="grace")throw new Exception("Jarburg wounded missing should redirect to grace");
  if(Resolve(GoalWounded,S(new(){{"3451",true},{"1039449315",false}}))!=null)throw new Exception("Jarburg wounded spawned should return null");
  // 4. Kneeling Jar-Bairn needs reload after 1039449270
  if(Resolve(GoalKneelingJarBairn,S(new(){{"3827",true},{"3828",false},{"1039449270",true},{"1039449285",false}}))?.Id!="kneel_need_grace_reload")throw new Exception("Jarburg kneeling reload failed");
  if(Resolve(GoalKneelingJarBairn,S(new(){{"3828",true},{"1039449285",false}}))!=null)throw new Exception("Jarburg kneeling active should return null");
  // 5. Remains need kneeling talk or grace reload until 1039449316
  if(Resolve(GoalRemains,S(new(){{"3828",true},{"1039449285",false},{"1039449316",false}}))?.Id!="remains_need_kneel_talk")throw new Exception("Jarburg remains kneel prereq failed");
  if(Resolve(GoalRemains,S(new(){{"1039449285",true},{"1039449316",false}}))?.Id!="remains_need_grace_reload")throw new Exception("Jarburg remains grace reload failed");
  if(Resolve(GoalRemains,S(new(){{"1039449316",true},{"400451",false}}))!=null)throw new Exception("Jarburg remains spawned should return null");
  Console.WriteLine("14 Jarburg Diallos / Jar-Bairn live phase checks passed");
 }
}
