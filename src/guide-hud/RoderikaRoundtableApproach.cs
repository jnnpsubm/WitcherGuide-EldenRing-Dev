using System;
using System.Collections.Generic;
using System.Text.Json;

namespace GuideTestHud;

// Tickets 20261203-142633-e932e2dd & 20261203-142805-1a562f1b:
// Live flag-driven sub-step guidance and cyan map/3D markers for story.godrick.roderika-at-roundtable.
// Uses runtime-validated native flags: 10007450 (Chrysalids' Memento), 1041389412 (Memento delivered at Stormhill Shack),
// and 3707/3708/3709 (Roderika at Roundtable Hold / Spirit Tuner / post-burn).
internal static class RoderikaRoundtableApproach {
 internal const string Goal="story.godrick.roderika-at-roundtable";
 internal sealed record Phase(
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

 internal static readonly Phase NeedMemento=new(
  "need_memento",
  "罗德莉卡（1/3）｜先拾取「蛹群的遗物」",
  "Roderika (1/3) · Pick up Chrysalids' Memento",
  "实时检测：尚未取得「蛹群的遗物」。先前往史东薇尔城内拾取遗物，地图与地面已标出青色定位。",
  "Live check: Chrysalids' Memento not yet collected. Pick it up in Stormveil Castle (marked in cyan on map).",
  "m10_00_00_00",new[]{-203.436f,68.713f,96.886f},3127.947,6713.445,0,"item",
  "sv-audit:【アイテム光】 イベントアイテム 兵舎中庭",
  "71005","城墙塔赐福","Rampart Tower Grace"
 );

 internal static readonly Phase DeliverAtShack=new(
  "deliver_at_shack",
  "罗德莉卡（2/3）｜去风暴山丘破屋交付遗物",
  "Roderika (2/3) · Deliver Memento at Stormhill Shack",
  "实时检测：已拿到「蛹群的遗物」，罗德莉卡仍在风暴山丘破屋。传送「风暴山丘的破屋」赐福，将遗物交给她并把对话说完。",
  "Live check: Memento collected; Roderika is still at Stormhill Shack. Warp to Stormhill Shack Grace, give her Chrysalids' Memento, and exhaust her dialogue.",
  "m60_41_38_00",new[]{36.141f,204.649f,9.768f},3492.141,6774.232,0,"npc",
  "m60_41_38_00:actor:c0000_9000",
  "76102","风暴山丘的破屋赐福","Stormhill Shack Grace"
 );

 internal static readonly Phase TravelRoundtable=new(
  "travel_roundtable",
  "罗德莉卡（3/3）｜传送圆桌厅堂汇合",
  "Roderika (3/3) · Travel to Roundtable Hold",
  "实时检测：已交付「蛹群的遗物」！打开地图传送至「大赐福（圆桌厅堂）」或在赐福休息一次，罗德莉卡迁入圆桌后自动完成。",
  "Live check: Memento delivered! Warp to Roundtable Hold (Table of Lost Grace) or rest at a grace; completes automatically once she moves.",
  "m11_10_00_00",new[]{-317.393f,-21.96f,-314.887f},1578.33,8367.78,0,"npc",
  "m11_10_00_00:actor:c0000_9010",
  "71190","大赐福赐福","Table of Lost Grace"
 );

 internal static string[] Watch(string? goal)=>goal==Goal
  ?new[]{"10007450","1041389412","3705","3707","3708","3709","76102","71190","71005"}
  :Array.Empty<string>();

 static bool? Flag(JsonElement f,string id)=>f.TryGetProperty(id,out var v)&&v.ValueKind is JsonValueKind.True or JsonValueKind.False?v.GetBoolean():null;

 internal static Phase? Resolve(string? goal,JsonElement sample){
  if(goal!=Goal||sample.ValueKind!=JsonValueKind.Object||!sample.TryGetProperty("flags",out var f)||f.ValueKind!=JsonValueKind.Object)return null;
  if(Flag(f,"3707")==true||Flag(f,"3708")==true||Flag(f,"3709")==true)return null;
  if(Flag(f,"1041389412")==true)return TravelRoundtable;
  if(Flag(f,"10007450")==false)return NeedMemento;
  return DeliverAtShack;
 }

 internal static GuideMapPoint MapPoint(Phase p)=>new(Goal,"3707",p.Title,p.U,p.V,p.Page,p.Position[1],p.Map,p.Kind,p.SourceId,"native-phase-actor");
 internal static WorldTarget Target(Phase p)=>new(Goal,p.Map,p.Position,p.Kind);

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
  Console.WriteLine("8 Roderika live phase checks passed");
 }
}
