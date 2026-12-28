using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;
namespace GuideTestHud;
sealed record PreparationSettings(bool reserveNextWeaponUpgrade=true,int additionalRuneReserve=0);
sealed record PreparationAdvice(bool known,string summary,string detail,int? runes=null,int? upgradeReserve=null,int? shoppingBudget=null,float? equipmentWeight=null,float? baselineLoadLimit=null);
sealed class PreparationAdvisor {
 readonly JsonDocument catalog;
 public PreparationAdvisor(string? json=null){catalog=JsonDocument.Parse(json??File.ReadAllText(Path.Combine(Hud.Root,"data/preparation-catalog.json")));}
 public static string ClassifyBaseLoad(float weight,float limit)=>weight>=limit?UiI18n.T("超重","Overloaded"):weight>=limit*0.7f?UiI18n.T("重","Heavy"):weight>=limit*0.3f?UiI18n.T("中","Medium"):UiI18n.T("轻","Light");
 public static int Budget(int runes,int upgrade,int extra)=>Math.Max(0,runes-Math.Max(0,upgrade)-Math.Max(0,extra));
 public PreparationAdvice Evaluate(JsonElement sample,GuideModule? module,PreparationSettings settings){
  try{
   if(sample.ValueKind!=JsonValueKind.Object||!sample.TryGetProperty("at",out var at)||!at.TryGetDateTimeOffset(out var time)||DateTimeOffset.UtcNow-time>TimeSpan.FromSeconds(3))return new(false,UiI18n.T("装备预算：等待新鲜读数","Gear Budget: Stale snapshot"),UiI18n.T("数据已过期，不以旧卢恩数安排购物。","Snapshot expired; waiting for fresh rune read."));
   if(!sample.TryGetProperty("preparation",out var p)||p.ValueKind!=JsonValueKind.Object||!p.TryGetProperty("known",out var known)||!known.GetBoolean())return new(false,UiI18n.T("装备预算：状态未知","Gear Budget: Unknown"),UiI18n.T("当前没有可核对的装备与随身库存读数。","Equipment and inventory data unavailable."));
   var runes=p.GetProperty("runes").GetInt32();var ids=p.GetProperty("equipmentIds").EnumerateArray().Select(x=>x.GetUInt32()).ToArray();if(ids.Length!=22)throw new Exception(UiI18n.T("装备槽读数不完整","Incomplete equipment slot snapshot"));
   var table=catalog.RootElement.GetProperty("equipment");
   bool Item(uint id,out JsonElement item){if(id==uint.MaxValue){item=default;return false;}var baseId=id<0x10000000?id-id%100:id;return table.TryGetProperty(baseId.ToString(),out item);}
   float weight=0;bool allWeights=true;var gear=new List<string>();
   foreach(var slot in new[]{0,1,2,3,4,5,12,13,14,15,17,18,19,20}){if(ids[slot]==uint.MaxValue)continue;if(!Item(ids[slot],out var item)){allWeights=false;continue;}var w=item.GetProperty("weight").GetSingle();weight+=w;if(w>0)gear.Add(UiI18n.EquipmentName(item.GetProperty("name").GetString())+UiI18n.T($"：{w:0.0}",$": {w:0.0}"));}
   var slotRight=p.GetProperty("rightSlot").GetInt32();if(slotRight<0||slotRight>2)throw new Exception(UiI18n.T("当前持用武器槽未知","Unknown right-hand weapon slot"));
   var weaponId=ids[1+slotRight*2];var level=(int)(weaponId%100);var hasWeapon=Item(weaponId,out var weapon)&&weapon.GetProperty("kind").GetString()=="weapon"&&weaponId!=110000;
   var weaponName=hasWeapon?UiI18n.EquipmentName(weapon.GetProperty("name").GetString())+$" +{level}":UiI18n.T("右手当前未持用可核对的武器","No tracked right-hand weapon");
   var lines=new List<string>{UiI18n.T("当前装备","Current Loadout"),weaponName!,"",UiI18n.T($"持有卢恩：{runes}",$"Runes Held: {runes}")};
   var endurance=p.GetProperty("effectiveEndurance").GetInt32();float? limit=BaseLoadLimit(endurance);
   var weightType=p.GetProperty("weightType").GetInt32();
   // Only the currently observed game enum value (2 = medium) has been
   // cross-checked. Other values stay unknown rather than inventing enum labels.
   var tier=weightType==2?UiI18n.T("中（已与游戏界面核对）","Medium (verified vs. game UI)"):UiI18n.T("当前档位待核对","Load tier pending check");
   var weightText=allWeights?UiI18n.T($"负重 {weight:0.0} · {tier}",$"Equip Load {weight:0.0} · {tier}"):UiI18n.T("装备重量：部分槽位未知","Equip Load: Some slots unknown");
   lines.Add(weightText);if(limit!=null)lines.Add(UiI18n.T($"按有效耐力计算的基础上限：{limit:0.0}；不包含临时增益或负重护符倍率。",$"Base load limit from Endurance: {limit:0.0} (excludes buffs and load talismans)."));
   if(allWeights&&limit!=null){lines.Add(UiI18n.T($"基础负重比：{weight/limit:P1}（仅作基础估算）",$"Base load ratio: {weight/limit:P1} (estimate only)"));if(weight>=limit*0.7f)lines.Add(UiI18n.T("按基础上限已达重负重范围；先核对游戏装备页，再考虑卸下不用的副武器或更换轻装备。","At Heavy Load threshold based on base limit; verify in equipment menu before swapping gear."));else if(weight>=limit*0.65f)lines.Add(UiI18n.T("已接近基础上限的70%；换更重的装备前先看游戏中的负重档位。","Approaching 70% of base limit; check your load status before equipping heavier gear."));}
   int upgrade=0;bool upgradeKnown=false;bool materialEnough=false;
   if(hasWeapon){
    var effective=sample.GetProperty("stats");var req=weapon.GetProperty("requirements");var missing=new List<string>();
    var labels=new Dictionary<string,string>{{"strength",UiI18n.T("力气","STR")},{"dexterity",UiI18n.T("灵巧","DEX")},{"intelligence",UiI18n.T("智力","INT")},{"faith",UiI18n.T("信仰","FAI")},{"arcane",UiI18n.T("感应","ARC")}};
    foreach(var entry in req.EnumerateObject()){var have=p.TryGetProperty("effectiveStats",out var es)&&es.TryGetProperty(entry.Name,out var ev)?ev.GetInt32():effective.GetProperty(entry.Name).GetInt32();if(entry.Name=="strength"&&p.GetProperty("armStyle").GetInt32()==3)have=have*3/2;if(have<entry.Value.GetInt32())missing.Add($"{labels[entry.Name]} {have}/{entry.Value.GetInt32()}");}
    lines.Add(missing.Count==0?UiI18n.T("当前持用方式满足武器属性需求。","Current stance meets all weapon stat requirements."):UiI18n.T("武器需求不足："+string.Join("、",missing),"Missing stats: "+string.Join(", ",missing)));
    var next=weapon.GetProperty("upgrades").EnumerateArray().FirstOrDefault(u=>u.GetProperty("level").GetInt32()==level+1);
    if(next.ValueKind==JsonValueKind.Object){upgrade=next.GetProperty("runes").GetInt32();upgradeKnown=true;materialEnough=true;lines.Add("");lines.Add(UiI18n.T($"下一次强化：+{level} → +{level+1}，预计 {upgrade} 卢恩（以铁匠菜单为准）。",$"Next upgrade: +{level} → +{level+1}, est. {upgrade} runes (confirm at smith)."));
     var inventory=p.GetProperty("inventory").EnumerateArray().GroupBy(x=>x.GetProperty("id").GetUInt32()).ToDictionary(g=>g.Key,g=>g.Sum(x=>x.GetProperty("quantity").GetInt32()));
     foreach(var material in next.GetProperty("materials").EnumerateArray()){var id=material.GetProperty("id").GetUInt32()|0x40000000;var needed=material.GetProperty("quantity").GetInt32();var owned=inventory.GetValueOrDefault(id);if(owned<needed)materialEnough=false;lines.Add(UiI18n.T($"{material.GetProperty("name").GetString()}：随身 {owned}/{needed}",$"{UiI18n.EquipmentName(material.GetProperty("name").GetString())}: {owned}/{needed} on hand"));}
     lines.Add(materialEnough&&runes>=upgrade?UiI18n.T("随身材料与预计费用足够，可在安全休整时找铁匠确认强化。","Materials and estimated runes are ready for the next upgrade."):UiI18n.T("材料或费用尚不足；取得矿石不代表已经强化武器。","Not enough materials or runes yet for the next upgrade."));
    }else lines.Add(UiI18n.T("下一次强化资料不可用或已到此强化分支上限；不猜测费用。","Next upgrade data unavailable or weapon is already at max level."));
   }
   var reserve=settings.reserveNextWeaponUpgrade&&upgradeKnown?upgrade:0;var budget=Budget(runes,reserve,settings.additionalRuneReserve);
   lines.AddRange(new[]{"",UiI18n.T($"预算：持有 {runes} − 强化预留 {reserve} − 其他预留 {settings.additionalRuneReserve} = 可购物 {budget}",$"Budget: {runes} held − {reserve} upgrade − {settings.additionalRuneReserve} other = {budget} spendable"),UiI18n.T("角色升级费用及消耗品需求未自动计入；可在本窗口设置其他预留。","Level-up costs and consumables are not deducted automatically; set an extra reserve here.")});
   if(module!=null){int costs=0;var shopping=new List<string>();var uncertain=false;
    foreach(var step in module.steps){var match=Regex.Match(step.id,@"^(?:reference\.shop\.|pending\.shop\.goods9500\.row)(\d+)$");if(!match.Success)continue;if(step.plan!=null&&Acceptance.Known(step.plan,sample)&&Acceptance.Matches(step.plan,sample))continue;
     if(!catalog.RootElement.GetProperty("shops").TryGetProperty(match.Groups[1].Value,out var shop)||shop.GetProperty("price").GetInt32()<0){uncertain=true;continue;}
     var q=step.status=="draft"?Math.Max(1,shop.GetProperty("quantity").GetInt32()):1;var price=shop.GetProperty("price").GetInt32()*q;costs+=price;shopping.Add(UiI18n.StepTitle(step)+UiI18n.T($"：最多 {price} 卢恩",$": up to {price} runes"));if(step.status=="draft")uncertain=true;
    }
    if(shopping.Count>0){lines.Add("");lines.Add(UiI18n.T("本段购物估算","Chapter Shopping Estimate"));lines.AddRange(shopping);lines.Add(UiI18n.T($"本段已知价格合计上限 {costs}；",$"Known price total cap: {costs}; ")+(costs>budget?UiI18n.T($"超出可购物预算 {costs-budget}，建议先延后非必需购买。",$"exceeds spendable budget by {costs-budget}."):UiI18n.T("当前预留后余额可覆盖该估算。","covered by remaining spendable runes.")));if(uncertain)lines.Add(UiI18n.T("部分库存/已购数量未知，此金额是上限，不代表还必须买这些数量。","Some stock counts are unknown; total is an upper bound."));}
   }
   lines.AddRange(new[]{"",UiI18n.T("装备重量明细（所有已装备栏位，包括备用武器）","Equipment Weight Breakdown (all equipped slots)"),string.Join("\n",gear),"",UiI18n.T("这里只给准备建议，不修改装备、花费卢恩或阻止你挑战头目。","Read-only advice: never changes gear, spends runes, or blocks encounters.")});
   return new(true,UiI18n.T($"{weaponName} · {(allWeights?$"负重 {weight:0.0}"+(weightType==2?"（中）":""):"负重未知")}\n卢恩 {runes} · 强化预留 {reserve} · 可购物 {budget}",$"{weaponName} · {(allWeights?$"Load {weight:0.0}"+(weightType==2?" (Med)":""):"Load Unknown")}\nRunes {runes} · Upgrade {reserve} · Spendable {budget}"),string.Join("\n",lines),runes,reserve,budget,allWeights?weight:null,limit);
  }catch(Exception e){return new(false,UiI18n.T("装备预算：部分数据待核对","Gear Budget: Partial data pending"),UiI18n.T("无法生成可靠准备建议："+e.Message,"Could not compute reliable budget advice: "+e.Message));}
 }
 float? BaseLoadLimit(int endurance){if(endurance<1||endurance>99)return null;var g=catalog.RootElement.GetProperty("equipLoadCurve");for(int i=0;i<4;i++){var lo=g.GetProperty("stageMaxVal"+i).GetSingle();var hi=g.GetProperty("stageMaxVal"+(i+1)).GetSingle();if(endurance>hi)continue;var a=g.GetProperty("stageMaxGrowVal"+i).GetSingle();var b=g.GetProperty("stageMaxGrowVal"+(i+1)).GetSingle();var exponent=g.GetProperty("adjPt_maxGrowVal"+i).GetSingle();return a+(b-a)*MathF.Pow(Math.Clamp((endurance-lo)/(hi-lo),0,1),exponent);}return null;}
 public static void Tests(){if(Budget(500,1280,0)!=0||Budget(3000,1280,1000)!=720||ClassifyBaseLoad(33.2f,48.2f)!="中"||ClassifyBaseLoad(35,48.2f)!="重")throw new Exception("Preparation budgets/load thresholds failed");var a=new PreparationAdvisor();using var empty=JsonDocument.Parse("{}");if(a.Evaluate(empty.RootElement,null,new()).known)throw new Exception("Unknown preparation guessed ready");var fixture=System.Text.Json.Nodes.JsonNode.Parse(File.ReadAllText(Path.Combine(Hud.Root,"fixtures/preparation-observed.json")))!;
fixture["at"]=DateTimeOffset.UtcNow;
PreparationAdvice EvaluateFixture(){using var doc=JsonDocument.Parse(fixture.ToJsonString());return a.Evaluate(doc.RootElement,null,new());}
var live=EvaluateFixture();if(!live.known||live.upgradeReserve!=1280||Math.Abs(live.equipmentWeight!.Value-33.2f)>0.01||!live.summary.Contains("+2"))throw new Exception("Observed equipment fixture mismatch");
fixture["preparation"]!["inventory"]!.AsArray().Add(System.Text.Json.Nodes.JsonNode.Parse("{\"id\":1073751986,\"quantity\":1}"));
var acquired=EvaluateFixture();if(acquired.upgradeReserve!=1280||!acquired.summary.Contains("+2"))throw new Exception("Owning upgrade material falsely upgraded equipped weapon");
fixture["preparation"]!["equipmentIds"]![1]=8030003;
var upgraded=EvaluateFixture();if(upgraded.upgradeReserve!=1600||!upgraded.summary.Contains("+3"))throw new Exception("Actual weapon reinforcement failed to update budget");
fixture["preparation"]!["runes"]=100;
if(EvaluateFixture().shoppingBudget!=0)throw new Exception("Low rune balance produced shopping funds");
fixture["at"]=DateTimeOffset.UtcNow.AddSeconds(-10);if(EvaluateFixture().known)throw new Exception("Stale inventory accepted for preparation");
File.WriteAllText(Path.Combine(Hud.Root,"preparation-tests.json"),"{\"passed\":10,\"failed\":0}");}
}
