using System;
using System.Collections.Generic;
using System.Text.Json;

namespace GuideTestHud;

// Tickets 20261203-142633-e932e2dd, 20261203-142805-1a562f1b & 20261205-171833-eaecd82c:
// Live flag-driven sub-step guidance and cyan map/3D markers for:
// 1. story.godrick.roderika-at-roundtable (3 phases: Memento -> Stormhill Shack -> Roundtable)
// 2. story.godrick.roderika-hewg (6 phases verified from t320001110, t213001110 & common.emevd:
//    Roderika fireplace 11109255 -> Hewg 'About Roderika' 11109210 -> Roderika fireplace relay 11109256
//    -> Hewg 'Please look after Roderika' 11109213 -> Reload Roundtable 3707->3708 -> Roderika across from Hewg 11109265).
internal static class RoderikaRoundtableApproach {
 internal const string Goal="story.godrick.roderika-at-roundtable";
 internal const string HewgGoal="story.godrick.roderika-hewg";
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

 // --- story.godrick.roderika-at-roundtable (3 phases) ---
 internal static readonly Phase NeedMemento=new(
  Goal,"3707","need_memento",
  "罗德莉卡（1/3）｜先拾取「蛹群的遗物」",
  "Roderika (1/3) · Pick up Chrysalids' Memento",
  "实时检测：尚未取得「蛹群的遗物」。先前往史东薇尔城内拾取遗物，地图与地面已标出青色定位。",
  "Live check: Chrysalids' Memento not yet collected. Pick it up in Stormveil Castle (marked in cyan on map).",
  "m10_00_00_00",new[]{-203.436f,68.713f,96.886f},3127.947,6713.445,0,"item",
  "sv-audit:【アイテム光】 イベントアイテム 兵舎中庭",
  "71005","城墙塔赐福","Rampart Tower Grace"
 );

 internal static readonly Phase DeliverAtShack=new(
  Goal,"3707","deliver_at_shack",
  "罗德莉卡（2/3）｜去风暴山丘破屋交付遗物",
  "Roderika (2/3) · Deliver Memento at Stormhill Shack",
  "实时检测：已拿到「蛹群的遗物」，罗德莉卡仍在风暴山丘破屋。传送「风暴山丘的破屋」赐福，将遗物交给她并把对话说完。",
  "Live check: Memento collected; Roderika is still at Stormhill Shack. Warp to Stormhill Shack Grace, give her Chrysalids' Memento, and exhaust her dialogue.",
  "m60_41_38_00",new[]{36.141f,204.649f,9.768f},3492.141,6774.232,0,"npc",
  "m60_41_38_00:actor:c0000_9000",
  "76102","风暴山丘的破屋赐福","Stormhill Shack Grace"
 );

 internal static readonly Phase TravelRoundtable=new(
  Goal,"3707","travel_roundtable",
  "罗德莉卡（3/3）｜传送圆桌厅堂汇合",
  "Roderika (3/3) · Travel to Roundtable Hold",
  "实时检测：已交付「蛹群的遗物」！打开地图传送至「大赐福（圆桌厅堂）」或在赐福休息一次，罗德莉卡迁入圆桌后自动完成。",
  "Live check: Memento delivered! Warp to Roundtable Hold (Table of Lost Grace) or rest at a grace; completes automatically once she moves.",
  "m11_10_00_00",new[]{-317.393f,-21.96f,-314.887f},1578.33,8367.78,0,"npc",
  "m11_10_00_00:actor:c0000_9010",
  "71190","大赐福赐福","Table of Lost Grace"
 );

 // --- story.godrick.roderika-hewg (6 live dialogue phases, ticket 20261205-171833-eaecd82c) ---
 internal static readonly Phase Hewg1RoderikaFireplace=new(
  HewgGoal,"11109265","hewg_1_roderika_fireplace",
  "调灵开启（1/6）｜先在壁炉旁找罗德莉卡交谈",
  "Spirit Tuning (1/6) · Talk to Roderika by the Fireplace",
  "实时检测：罗德莉卡当前在大厅壁炉旁（尚未迁往走廊）。先到壁炉旁与她对话听完初到圆桌的台词；若已交付蛹群遗物可连聊两次顺手拿黄金种子。",
  "Live check: Roderika is by the main hall fireplace. Talk to her there first (talk twice if you delivered the Memento to also receive her Golden Seed).",
  "m11_10_00_00",new[]{-317.393f,-21.96f,-314.887f},1578.33,8367.78,0,"npc",
  "m11_10_00_00:actor:c0000_9010",
  "71190","大赐福赐福","Table of Lost Grace"
 );

 internal static readonly Phase Hewg2AskHewg=new(
  HewgGoal,"11109265","hewg_2_ask_hewg",
  "调灵开启（2/6）｜去走廊找铁匠修古谈「关于罗德莉卡」",
  "Spirit Tuning (2/6) · Talk to Master Hewg About Roderika",
  "实时检测：已和壁炉旁的罗德莉卡交谈完毕。沿导航前往东侧走廊找铁匠修古，在交谈中选择「关于罗德莉卡」，听完他评价她具备调灵资质的台词。",
  "Live check: Initial fireplace talk done. Walk down the east hallway to Smithing Master Hewg and choose 'About Roderika'.",
  "m11_10_00_00",new[]{-286.72f,-22.12f,-313.56f},1578.33,8367.78,0,"npc",
  "m11_10_00_00:enemy:11100715",
  "71190","大赐福赐福","Table of Lost Grace"
 );

 internal static readonly Phase Hewg3RelayRoderika=new(
  HewgGoal,"11109265","hewg_3_relay_roderika",
  "调灵开启（3/6）｜回壁炉旁向罗德莉卡转告修古的话",
  "Spirit Tuning (3/6) · Tell Roderika What Hewg Said",
  "实时检测：已向铁匠修古打听完毕。返回大厅壁炉旁找罗德莉卡，选择转告铁匠修古的话，听完对话。",
  "Live check: Hewg mentioned her gift. Return to Roderika by the fireplace and relay what Master Hewg said.",
  "m11_10_00_00",new[]{-317.393f,-21.96f,-314.887f},1578.33,8367.78,0,"npc",
  "m11_10_00_00:actor:c0000_9010",
  "71190","大赐福赐福","Table of Lost Grace"
 );

 internal static readonly Phase Hewg4HewgTeach=new(
  HewgGoal,"11109265","hewg_4_hewg_teach",
  "调灵开启（4/6）｜再去走廊请铁匠修古教导罗德莉卡",
  "Spirit Tuning (4/6) · Ask Master Hewg to Teach Roderika",
  "实时检测：已向罗德莉卡转告完毕。再次前往走廊找铁匠修古，选择请他照料并教导罗德莉卡，听完他答应收徒的台词。",
  "Live check: Relayed Hewg's words to Roderika. Return to Master Hewg and ask him to take Roderika under his wing.",
  "m11_10_00_00",new[]{-286.72f,-22.12f,-313.56f},1578.33,8367.78,0,"npc",
  "m11_10_00_00:enemy:11100715",
  "71190","大赐福赐福","Table of Lost Grace"
 );

 internal static readonly Phase Hewg5ReloadRoundtable=new(
  HewgGoal,"11109265","hewg_5_reload_roundtable",
  "调灵开启（5/6）｜刷新圆桌厅堂（坐大赐福或重新传送）",
  "Spirit Tuning (5/6) · Reload Roundtable Hold",
  "实时检测：修古已答应教导罗德莉卡！打开地图重新传送一次「大赐福」（或在中央大赐福休息并刷新区域），罗德莉卡就会搬到修古对面。",
  "Live check: Hewg agreed to teach Roderika! Fast-travel to Table of Lost Grace via the map to reload Roundtable Hold so she moves across from Hewg.",
  "m11_10_00_00",new[]{-322.811f,-21.985f,-308.012f},1578.33,8367.78,0,"grace",
  "AEG099_060 bonfire of grace 71190",
  "71190","大赐福赐福","Table of Lost Grace"
 );

 internal static readonly Phase Hewg6RoderikaTuner=new(
  HewgGoal,"11109265","hewg_6_roderika_tuner",
  "调灵开启（6/6）｜在修古对面找罗德莉卡开启调灵",
  "Spirit Tuning (6/6) · Talk to Roderika Across from Hewg",
  "实时检测：罗德莉卡已搬到铁匠修古对面！沿导航走过去与她交谈，听完成为调灵师的台词、解锁调灵菜单后本目标自动完成。",
  "Live check: Roderika has moved across from Master Hewg! Talk to her there to unlock Spirit Tuning and complete this goal.",
  "m11_10_00_00",new[]{-298.37f,-21.59f,-310.92f},1578.33,8367.78,0,"npc",
  "m11_10_00_00:actor:c0000_9011",
  "71190","大赐福赐福","Table of Lost Grace"
 );

 internal static string[] Watch(string? goal)=>goal==Goal
  ?new[]{"10007450","1041389412","3705","3707","3708","3709","76102","71190","71005"}
  :goal==HewgGoal
   ?new[]{"3707","3708","3709","11109255","11109258","11109210","11109256","11109213","11109265","1041389412","400191","71190"}
   :Array.Empty<string>();

 static bool? Flag(JsonElement f,string id)=>f.TryGetProperty(id,out var v)&&v.ValueKind is JsonValueKind.True or JsonValueKind.False?v.GetBoolean():null;

 internal static Phase? Resolve(string? goal,JsonElement sample){
  if((goal!=Goal&&goal!=HewgGoal)||sample.ValueKind!=JsonValueKind.Object||!sample.TryGetProperty("flags",out var f)||f.ValueKind!=JsonValueKind.Object)return null;
  if(goal==Goal){
   if(Flag(f,"3707")==true||Flag(f,"3708")==true||Flag(f,"3709")==true)return null;
   if(Flag(f,"1041389412")==true)return TravelRoundtable;
   if(Flag(f,"10007450")==false)return NeedMemento;
   return DeliverAtShack;
  }
  // goal == HewgGoal (story.godrick.roderika-hewg)
  if(Flag(f,"11109265")==true)return null;
  if(Flag(f,"3708")==true||Flag(f,"3709")==true)return Hewg6RoderikaTuner;
  if(Flag(f,"11109213")==true)return Hewg5ReloadRoundtable;
  if(Flag(f,"11109256")==true)return Hewg4HewgTeach;
  if(Flag(f,"11109210")==true)return Hewg3RelayRoderika;
  if(Flag(f,"11109255")==true)return Hewg2AskHewg;
  return Hewg1RoderikaFireplace;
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
  if(Resolve("other",S(new()))!=null)throw new Exception("Roderika phase matched wrong goal");
  if(Resolve(Goal,S(new(){{"3707",true}}))!=null)throw new Exception("Roderika at Roundtable should return null");
  if(Resolve(Goal,S(new(){{"3708",true}}))!=null)throw new Exception("Roderika spirit tuner should return null");
  if(Resolve(Goal,S(new(){{"10007450",false},{"1041389412",false},{"3707",false}}))?.Id!="need_memento")throw new Exception("Roderika phase 1 failed");
  if(Resolve(Goal,S(new(){{"10007450",true},{"1041389412",false},{"3707",false}}))?.Id!="deliver_at_shack")throw new Exception("Roderika phase 2 failed");
  if(Resolve(Goal,S(new(){{"10007450",true},{"1041389412",true},{"3707",false}}))?.Id!="travel_roundtable")throw new Exception("Roderika phase 3 failed");
  var mp=MapPoint(DeliverAtShack);if(mp.map!="m60_41_38_00"||mp.page!=0)throw new Exception("Roderika phase 2 map point mismatch");
  var wt=Target(DeliverAtShack);if(wt.map!="m60_41_38_00"||wt.kind!="npc")throw new Exception("Roderika phase 2 world target mismatch");
  // Ticket 20261205-171833-eaecd82c: 6-phase spirit-tuning state machine tests
  var p1=Resolve(HewgGoal,S(new(){{"3707",true},{"3708",false},{"11109265",false}}));
  if(p1?.Id!="hewg_1_roderika_fireplace"||Math.Abs(p1.Position[0]-(-317.393f))>0.01f)throw new Exception("Hewg phase 1 (fireplace Roderika) failed");
  var p2=Resolve(HewgGoal,S(new(){{"3707",true},{"11109255",true},{"11109210",false},{"11109265",false}}));
  if(p2?.Id!="hewg_2_ask_hewg"||Math.Abs(p2.Position[0]-(-286.72f))>0.01f)throw new Exception("Hewg phase 2 (ask Hewg) failed");
  var p3=Resolve(HewgGoal,S(new(){{"3707",true},{"11109255",false},{"11109210",true},{"11109256",false}}));
  if(p3?.Id!="hewg_3_relay_roderika"||Math.Abs(p3.Position[0]-(-317.393f))>0.01f)throw new Exception("Hewg phase 3 (relay to Roderika, even if Hewg talked first) failed");
  var p4=Resolve(HewgGoal,S(new(){{"3707",true},{"11109210",true},{"11109256",true},{"11109213",false}}));
  if(p4?.Id!="hewg_4_hewg_teach"||Math.Abs(p4.Position[0]-(-286.72f))>0.01f)throw new Exception("Hewg phase 4 (ask Hewg to teach) failed");
  var p5=Resolve(HewgGoal,S(new(){{"3707",true},{"11109213",true},{"3708",false},{"3709",false}}));
  if(p5?.Id!="hewg_5_reload_roundtable"||p5.Kind!="grace")throw new Exception("Hewg phase 5 (reload Roundtable) failed");
  var p6=Resolve(HewgGoal,S(new(){{"3708",true},{"11109265",false}}));
  if(p6?.Id!="hewg_6_roderika_tuner"||Math.Abs(p6.Position[0]-(-298.37f))>0.01f)throw new Exception("Hewg phase 6 (Roderika across from Hewg) failed");
  if(Resolve(HewgGoal,S(new(){{"3708",true},{"11109265",true}}))!=null)throw new Exception("Completed spirit tuning should return null");
  Console.WriteLine("15 Roderika & Hewg live phase checks passed");
 }
}
