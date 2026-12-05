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
 public static string ClassifyBaseLoad(float weight,float limit)=>weight>=limit?"超重":weight>=limit*0.7f?"重":weight>=limit*0.3f?"中":"轻";
 public static int Budget(int runes,int upgrade,int extra)=>Math.Max(0,runes-Math.Max(0,upgrade)-Math.Max(0,extra));
 public PreparationAdvice Evaluate(JsonElement sample,GuideModule? module,PreparationSettings settings){
  try{
   if(sample.ValueKind!=JsonValueKind.Object||!sample.TryGetProperty("at",out var at)||!at.TryGetDateTimeOffset(out var time)||DateTimeOffset.UtcNow-time>TimeSpan.FromSeconds(3))return new(false,UiI18n.T("装备预算：等待新鲜读数","Gear Budget: Stale snapshot"),UiI18n.T("数据已过期，不以旧卢恩数安排购物。","Snapshot expired; waiting for fresh rune read."));
   if(!sample.TryGetProperty("preparation",out var p)||p.ValueKind!=JsonValueKind.Object||!p.TryGetProperty("known",out var known)||!known.GetBoolean())return new(false,UiI18n.T("装备预算：状态未知","Gear Budget: Unknown"),UiI18n.T("当前没有可核对的装备与随身库存读数。","Equipment and inventory data unavailable."));
   var runes=p.GetProperty("runes").GetInt32();var ids=p.GetProperty("equipmentIds").EnumerateArray().Select(x=>x.GetUInt32()).ToArray();if(ids.Length!=22)throw new Exception("装备槽读数不完整");
   var table=catalog.RootElement.GetProperty("equipment");
   bool Item(uint id,out JsonElement item){if(id==uint.MaxValue){item=default;return false;}var baseId=id<0x10000000?id-id%100:id;return table.TryGetProperty(baseId.ToString(),out item);}
   float weight=0;bool allWeights=true;var gear=new List<string>();
   foreach(var slot in new[]{0,1,2,3,4,5,12,13,14,15,17,18,19,20}){if(ids[slot]==uint.MaxValue)continue;if(!Item(ids[slot],out var item)){allWeights=false;continue;}var w=item.GetProperty("weight").GetSingle();weight+=w;if(w>0)gear.Add(item.GetProperty("name").GetString()+$"：{w:0.0}");}
   var slotRight=p.GetProperty("rightSlot").GetInt32();if(slotRight<0||slotRight>2)throw new Exception("当前持用武器槽未知");
   var weaponId=ids[1+slotRight*2];var level=(int)(weaponId%100);var hasWeapon=Item(weaponId,out var weapon)&&weapon.GetProperty("kind").GetString()=="weapon"&&weaponId!=110000;
   var weaponName=hasWeapon?UiI18n.EquipmentName(weapon.GetProperty("name").GetString())+$" +{level}":UiI18n.T("右手当前未持用可核对的武器","No tracked right-hand weapon");
   var lines=new List<string>{"当前装备",weaponName!,"",$"持有卢恩：{runes}"};
   var endurance=p.GetProperty("effectiveEndurance").GetInt32();float? limit=BaseLoadLimit(endurance);
   var weightType=p.GetProperty("weightType").GetInt32();
   // Only the currently observed game enum value (2 = medium) has been
   // cross-checked. Other values stay unknown rather than inventing enum labels.
   var tier=weightType==2?"中（已与游戏界面核对）":"当前档位待核对";
   var weightText=allWeights?$"负重 {weight:0.0} · {tier}":"装备重量：部分槽位未知";
   lines.Add(weightText);if(limit!=null)lines.Add($"按有效耐力计算的基础上限：{limit:0.0}；不包含临时增益或负重护符倍率。");
   if(allWeights&&limit!=null){lines.Add($"基础负重比：{weight/limit:P1}（仅作基础估算）");if(weight>=limit*0.7f)lines.Add("按基础上限已达重负重范围；先核对游戏装备页，再考虑卸下不用的副武器或更换轻装备。");else if(weight>=limit*0.65f)lines.Add("已接近基础上限的70%；换更重的装备前先看游戏中的负重档位。");}
   int upgrade=0;bool upgradeKnown=false;bool materialEnough=false;
   if(hasWeapon){
    var effective=sample.GetProperty("stats");var req=weapon.GetProperty("requirements");var missing=new List<string>();
    var labels=new Dictionary<string,string>{{"strength","力气"},{"dexterity","灵巧"},{"intelligence","智力"},{"faith","信仰"},{"arcane","感应"}};
    foreach(var entry in req.EnumerateObject()){var have=p.TryGetProperty("effectiveStats",out var es)&&es.TryGetProperty(entry.Name,out var ev)?ev.GetInt32():effective.GetProperty(entry.Name).GetInt32();if(entry.Name=="strength"&&p.GetProperty("armStyle").GetInt32()==3)have=have*3/2;if(have<entry.Value.GetInt32())missing.Add($"{labels[entry.Name]} {have}/{entry.Value.GetInt32()}");}
    lines.Add(missing.Count==0?"当前持用方式满足武器属性需求。":"武器需求不足："+string.Join("、",missing));
    var next=weapon.GetProperty("upgrades").EnumerateArray().FirstOrDefault(u=>u.GetProperty("level").GetInt32()==level+1);
    if(next.ValueKind==JsonValueKind.Object){upgrade=next.GetProperty("runes").GetInt32();upgradeKnown=true;materialEnough=true;lines.Add("");lines.Add($"下一次强化：+{level} → +{level+1}，预计 {upgrade} 卢恩（以铁匠菜单为准）。");
     var inventory=p.GetProperty("inventory").EnumerateArray().GroupBy(x=>x.GetProperty("id").GetUInt32()).ToDictionary(g=>g.Key,g=>g.Sum(x=>x.GetProperty("quantity").GetInt32()));
     foreach(var material in next.GetProperty("materials").EnumerateArray()){var id=material.GetProperty("id").GetUInt32()|0x40000000;var needed=material.GetProperty("quantity").GetInt32();var owned=inventory.GetValueOrDefault(id);if(owned<needed)materialEnough=false;lines.Add($"{material.GetProperty("name").GetString()}：随身 {owned}/{needed}" );}
     lines.Add(materialEnough&&runes>=upgrade?"随身材料与预计费用足够，可在安全休整时找铁匠确认强化。":"材料或费用尚不足；取得矿石不代表已经强化武器。");
    }else lines.Add("下一次强化资料不可用或已到此强化分支上限；不猜测费用。");
   }
   var reserve=settings.reserveNextWeaponUpgrade&&upgradeKnown?upgrade:0;var budget=Budget(runes,reserve,settings.additionalRuneReserve);
   lines.AddRange(new[]{"",$"预算：持有 {runes} − 强化预留 {reserve} − 其他预留 {settings.additionalRuneReserve} = 可购物 {budget}","角色升级费用及消耗品需求未自动计入；可在本窗口设置其他预留。"});
   if(module!=null){int costs=0;var shopping=new List<string>();var uncertain=false;
    foreach(var step in module.steps){var match=Regex.Match(step.id,@"^(?:reference\.shop\.|pending\.shop\.goods9500\.row)(\d+)$");if(!match.Success)continue;if(step.plan!=null&&Acceptance.Known(step.plan,sample)&&Acceptance.Matches(step.plan,sample))continue;
     if(!catalog.RootElement.GetProperty("shops").TryGetProperty(match.Groups[1].Value,out var shop)||shop.GetProperty("price").GetInt32()<0){uncertain=true;continue;}
     var q=step.status=="draft"?Math.Max(1,shop.GetProperty("quantity").GetInt32()):1;var price=shop.GetProperty("price").GetInt32()*q;costs+=price;shopping.Add(step.title+$"：最多 {price} 卢恩");if(step.status=="draft")uncertain=true;
    }
    if(shopping.Count>0){lines.Add("");lines.Add("本段购物估算");lines.AddRange(shopping);lines.Add($"本段已知价格合计上限 {costs}；"+(costs>budget?$"超出可购物预算 {costs-budget}，建议先延后非必需购买。":"当前预留后余额可覆盖该估算。"));if(uncertain)lines.Add("部分库存/已购数量未知，此金额是上限，不代表还必须买这些数量。");}
   }
   lines.AddRange(new[]{"","装备重量明细（所有已装备栏位，包括备用武器）",string.Join("\n",gear),"","这里只给准备建议，不修改装备、花费卢恩或阻止你挑战头目。"});
   return new(true,UiI18n.T($"{weaponName} · {(allWeights?$"负重 {weight:0.0}"+(weightType==2?"（中）":""):"负重未知")}\n卢恩 {runes} · 强化预留 {reserve} · 可购物 {budget}",$"{weaponName} · {(allWeights?$"Load {weight:0.0}"+(weightType==2?" (Med)":""):"Load Unknown")}\nRunes {runes} · Upgrade {reserve} · Spendable {budget}"),string.Join("\n",lines),runes,reserve,budget,allWeights?weight:null,limit);
  }catch(Exception e){return new(false,"装备预算：部分数据待核对","无法生成可靠准备建议："+e.Message);}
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
