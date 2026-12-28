using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace GuideTestHud;
sealed record GoalPlan(string instruction,string mode,string target,string evidence,string limitation);
sealed class Acceptance {
 public GoalPlan? Plan{get;private set;}
 public bool Fired{get;private set;}
 public string CompletionBasis=>armed?"observed_condition_change":"already_satisfied";
 public static string Key(GoalPlan p)=>p.mode+":"+string.Join(",",p.target.Split(',',StringSplitOptions.TrimEntries|StringSplitOptions.RemoveEmptyEntries).OrderBy(x=>x));
 int streak;DateTime installed;DateTimeOffset previousSample;bool armed;
 readonly string file;
 public Acceptance(string? file=null){this.file=file??Path.Combine(Hud.Root,"active-goal-contract.json");try{using var doc=JsonDocument.Parse(File.ReadAllText(this.file));Plan=doc.RootElement.GetProperty("plan").Deserialize<GoalPlan>();Fired=doc.RootElement.GetProperty("fired").GetBoolean();armed=doc.RootElement.TryGetProperty("armed",out var a)&&a.GetBoolean();installed=DateTime.UtcNow;}catch{}}
 public static readonly object Schema=new {
  type="object",additionalProperties=false,required=new[]{"instruction","mode","target","evidence","limitation"},
  properties=new {
   instruction=new {type="string"},mode=new {type="string",@enum=new[]{"flag_true","flag_false","all_flags_true","any_flags_true","geometry_true","all_geometry_true","weapon_upgrade","map_arrival","region_arrival",ShopStock.Mode,BellBearingsHeld.Mode,"manual"}},
   target=new {type="string"},evidence=new {type="string"},limitation=new {type="string"}
  }
 };
 public static GoalPlan Parse(string json,string catalog,string? dataRoot=null){
  var p=ModelJson.Object(json,"instruction").Deserialize<GoalPlan>()??throw new Exception("目标格式为空");
  if(string.IsNullOrWhiteSpace(p.instruction)||p.instruction.Length>700||string.IsNullOrWhiteSpace(p.evidence))throw new Exception("目标或检测说明无效");
  PlanQuality.RequireAction(p);
  using var c=JsonDocument.Parse(catalog);
  p=DialogueGroups.Resolve(p,c.RootElement);
  // The scoped outcome is Sellen's shop unlock, not inventory ownership or a purchase.
  // Runtime ShopLineupParam rows 100061/100062 both reference release flag 1044369245.
  if(p.mode=="manual"&&p.instruction.Contains("瑟濂")&&p.instruction.Contains("王室卷轴")&&Regex.IsMatch(p.instruction,"交付|交给")&&p.instruction.Contains("解锁")&&c.RootElement.GetProperty("flags").EnumerateArray().Any(x=>x.GetProperty("id").GetString()=="1044369245"))
   p=p with{mode="flag_true",target="1044369245",evidence="瑟濂商店王室卷轴对应商品解锁标记1044369245；本机ShopLineupParam行100061/100062均指向此标记。",limitation="验收瑟濂的辉剑圆阵与卡利亚迅剑商品解锁；不代表已购买或当前拥有魔法。交付置位时机待本次实测。"};
  // Acquisition is observable; using the gesture to call Blaidd is a different goal.
  if(p.mode=="manual"&&Regex.IsMatch(p.instruction,@"(取得|学会|获得)[^。；\n]{0,16}弹指")&&c.RootElement.GetProperty("flags").EnumerateArray().Any(x=>x.GetProperty("id").GetString()=="60830"))
   p=p with{mode="flag_true",target="60830",evidence="弹指获取标记60830开启并连续三次读取一致",limitation="已完成一次用户动作与前后标记对照；不代表已使用弹指或已与布莱泽交谈。"};
  if(p.mode=="flag_true"||p.mode=="flag_false"||p.mode=="all_flags_true"||p.mode=="any_flags_true"){
   var targets=p.target.Split(',',StringSplitOptions.TrimEntries|StringSplitOptions.RemoveEmptyEntries);
   if(targets.Length==0||targets.Length>4||((p.mode=="flag_true"||p.mode=="flag_false")&&targets.Length!=1)||targets.Distinct().Count()!=targets.Length)throw new Exception("无效的标记组合");
   foreach(var target in targets)if(!c.RootElement.GetProperty("flags").EnumerateArray().Any(x=>x.GetProperty("id").GetString()==target))throw new Exception("拒绝没有来源的事件ID");
  }else if(p.mode==ShopStock.Mode){if(!ShopStock.Registered(p.target,c.RootElement,dataRoot))throw new Exception("商店库存计数未登记或身份不一致");}else if(p.mode is "geometry_true" or "all_geometry_true"){if(!c.RootElement.TryGetProperty("geometry",out var geo)||!p.target.Split(',').All(id=>geo.EnumerateArray().Any(x=>x.GetProperty("id").GetString()==id)))throw new Exception("未知固定采集点");}else if(p.mode=="map_arrival"){
   if(!c.RootElement.GetProperty("maps").EnumerateArray().Any(x=>x.GetProperty("id").GetString()==p.target))throw new Exception("拒绝未知地图ID");
   if(Regex.IsMatch(p.instruction,"交谈|对话|交付|领取|拾取|击败|激活|接受|购买|获得"))throw new Exception("地图到达不能验收交互动作，需拆分目标");
  }else if(p.mode=="region_arrival"){if(!c.RootElement.TryGetProperty("regions",out var regions)||!regions.EnumerateArray().Any(r=>r.GetProperty("id").GetString()==p.target))throw new Exception("拒绝未知到达区域");if(Regex.IsMatch(p.instruction,"交谈|对话|交付|领取|拾取|击败|激活|接受|购买|获得"))throw new Exception("区域到达不能验收交互动作，需拆分目标");}else if(p.mode=="weapon_upgrade"){if(p.target is not ("8030000:3" or "8030000:4"))throw new Exception("未核定的强化目标");}else if(p.mode==BellBearingsHeld.Mode){if(p.target!=BellBearingsHeld.TargetAll)throw new Exception("未核定的铃珠检查目标");}else if(p.mode!="manual")throw new Exception("未知验收模式");
  return p;
 }
 public void Install(GoalPlan plan,JsonElement sample,bool save=true){Plan=plan;Fired=false;streak=0;previousSample=default;installed=DateTime.UtcNow;armed=Known(plan,sample)&&!Matches(plan,sample);if(save)Save();}
 public void BreakContinuity(){streak=0;previousSample=default;}
 public bool Observe(JsonElement sample,DateTimeOffset now){
  if(Plan==null||Fired||Plan.mode=="manual"||sample.ValueKind!=JsonValueKind.Object)return false;
  if(!sample.TryGetProperty("at",out var a)||!a.TryGetDateTimeOffset(out var at)||now-at>TimeSpan.FromSeconds(3)||at>now.AddSeconds(1)||at<=previousSample){BreakContinuity();return false;}
  if(previousSample!=default&&at-previousSample>TimeSpan.FromSeconds(3))streak=0;previousSample=at;
  if(!sample.TryGetProperty("hp",out var hp)||hp.GetInt32()<=0){streak=0;return false;}
  if(!Known(Plan,sample)){streak=0;return false;}
  if(!Matches(Plan,sample)){armed=true;streak=0;return false;}
  // A goal can have been finished while planning was in progress. Accept its current
  // state after fresh stable samples, but retain that this is not a newly observed action.
  streak++;return streak>=3&&(DateTime.UtcNow-installed).TotalSeconds>=2;
 }
 public void Consume(){Fired=true;Save();}
 public void Save()=>File.WriteAllText(file,JsonSerializer.Serialize(new {plan=Plan,fired=Fired,armed,completionBasis=CompletionBasis},new JsonSerializerOptions{WriteIndented=true}));
 public static bool Known(GoalPlan p,JsonElement s){if(s.ValueKind!=JsonValueKind.Object)return false;if(p.mode==BellBearingsHeld.Mode)return BellBearingsHeld.Known(p,s);if(GoodsHeld.For(p)!=null)return GoodsHeld.Known(p,s);if(p.mode==ShopStock.Mode)return ShopStock.Known(p.target,s);if(p.mode=="region_arrival")return ArrivalRegions.Known(p.target,s);if(p.mode=="weapon_upgrade")return s.TryGetProperty("preparation",out var prep)&&prep.TryGetProperty("known",out var known)&&known.ValueKind==JsonValueKind.True&&prep.TryGetProperty("equipmentIds",out var equipment)&&equipment.ValueKind==JsonValueKind.Array;if(p.mode=="map_arrival")return s.TryGetProperty("map",out var m)&&m.ValueKind==JsonValueKind.String;if(p.mode is "geometry_true" or "all_geometry_true")return p.target.Split(',').All(id=>SampleFlags.TryGetGeometryBool(s,id,out _));var ids=p.target.Split(',',StringSplitOptions.TrimEntries|StringSplitOptions.RemoveEmptyEntries);return ids.Length>0&&((p.mode=="any_flags_true"&&ids.Any(id=>SampleFlags.TryGetFlagBool(s,id,out var yes)&&yes))||ids.All(id=>SampleFlags.TryGetFlagBool(s,id,out _)));}
 public static bool Matches(GoalPlan p,JsonElement s){if(!Known(p,s))return false;if(p.mode==BellBearingsHeld.Mode)return BellBearingsHeld.Matches(p,s);if(GoodsHeld.For(p)!=null)return GoodsHeld.Matches(p,s);if(p.mode==ShopStock.Mode)return ShopStock.Matches(p.target,s);if(p.mode=="region_arrival")return ArrivalRegions.Matches(p.target,s);if(p.mode=="weapon_upgrade"){var pair=p.target.Split(':');return EquipmentReadiness.Met(new WeaponReadiness(uint.Parse(pair[0]),int.Parse(pair[1]),"猎犬长牙"),s);}return p.mode=="flag_false"?SampleFlags.TryGetFlagBool(s,p.target,out var fv)&&!fv:p.mode=="any_flags_true"?p.target.Split(',').Any(id=>SampleFlags.TryGetFlagBool(s,id,out var av)&&av):p.mode is "geometry_true" or "all_geometry_true"?p.target.Split(',').All(id=>SampleFlags.TryGetGeometryBool(s,id,out var gv)&&gv):p.mode=="map_arrival"?s.GetProperty("map").GetString()==p.target:p.target.Split(',',StringSplitOptions.TrimEntries|StringSplitOptions.RemoveEmptyEntries).All(id=>SampleFlags.TryGetFlagBool(s,id,out var bv)&&bv);}
 public string Label=>Plan==null?"正在准备验收条件":Plan.mode=="manual"?"手动兜底："+Plan.evidence:Fired?"完成事件已记录，正在推进":"自动验收（试用）："+Plan.evidence;
 public static void Tests(){
  var reinforcement=Parse("{\"instruction\":\"购买缺少的矿石并强化、装备猎犬长牙。\",\"mode\":\"weapon_upgrade\",\"target\":\"8030000:4\",\"evidence\":\"装备读数\",\"limitation\":\"fixture\"}","{\"flags\":[],\"maps\":[]}");
  JsonElement UpgradeSample(uint weapon,bool known=true)=>JsonSerializer.SerializeToElement(new{preparation=new{known,equipmentIds=new[]{weapon},inventory=new[]{new{id=1073751986,quantity=3}}}});
  if(!Known(reinforcement,UpgradeSample(8030002))||Matches(reinforcement,UpgradeSample(8030002))||Matches(reinforcement,UpgradeSample(8030003))||!Matches(reinforcement,UpgradeSample(8030004))||Known(reinforcement,UpgradeSample(8030004,false)))throw new Exception("Upgrade goal accepted stones instead of equipped reinforcement");

  var catalog="{\"flags\":[{\"id\":\"73011\"}],\"maps\":[{\"id\":\"m30_11_00_00\"}]}";
  GoalPlan Flag()=>new("激活该赐福。","flag_true","73011","赐福标记开启","实验");
  var p=Parse(JsonSerializer.Serialize(Flag()),catalog);if(p.target!="73011")throw new Exception("Parsing");
  var rejected=false;try{Parse(JsonSerializer.Serialize(Flag() with{target="999"}),catalog);}catch{rejected=true;}if(!rejected)throw new Exception("Unknown ID accepted");
  rejected=false;try{Parse(JsonSerializer.Serialize(new GoalPlan("到达并交谈。","map_arrival","m30_11_00_00","到达","")),catalog);}catch{rejected=true;}if(!rejected)throw new Exception("Composite arrival accepted");
  JsonElement Sample(bool? enabled,int millis=0)=>JsonSerializer.SerializeToElement(new{at=DateTimeOffset.UtcNow.AddMilliseconds(millis),hp=100,flags=new System.Collections.Generic.Dictionary<string,bool?>{{"73011",enabled}}});
  var e=new Acceptance(Path.Combine(Hud.Root,"unused-test-goal.json"));var yes=Sample(true);e.Install(p,yes,false);e.installed=DateTime.UtcNow.AddSeconds(-5);
  for(int i=0;i<2;i++)if(e.Observe(Sample(true,i),DateTimeOffset.UtcNow.AddMilliseconds(i)))throw new Exception("Early completion before stable confirmation");
  if(!e.Observe(Sample(true,2),DateTimeOffset.UtcNow.AddMilliseconds(2))||e.CompletionBasis!="already_satisfied")throw new Exception("Precompleted goal not reconciled");
  e.Fired=true;if(e.Observe(Sample(true,3),DateTimeOffset.UtcNow.AddMilliseconds(3)))throw new Exception("Precompleted goal duplicated");
  e.Install(p,Sample(false),false);e.installed=DateTime.UtcNow.AddSeconds(-5);e.Observe(Sample(true),DateTimeOffset.UtcNow);e.Observe(Sample(null,1),DateTimeOffset.UtcNow.AddMilliseconds(1));if(e.Observe(Sample(true,2),DateTimeOffset.UtcNow.AddMilliseconds(2)))throw new Exception("Unknown did not reset");
  e.Observe(Sample(true,3),DateTimeOffset.UtcNow.AddMilliseconds(3));if(!e.Observe(Sample(true,4),DateTimeOffset.UtcNow.AddMilliseconds(4)))throw new Exception("Stable change not accepted");
  e.Fired=true;if(e.Observe(Sample(true,5),DateTimeOffset.UtcNow.AddMilliseconds(5)))throw new Exception("Duplicate fired");
  var gestureCatalog="{\"flags\":[{\"id\":\"60830\"}],\"maps\":[]}";
  var acquisition=new GoalPlan("与咖列交谈，取得肢体动作「弹指」。","manual","","等待确认","");if(Parse(JsonSerializer.Serialize(acquisition),gestureCatalog).target!="60830")throw new Exception("Gesture acquisition mapping");
  if(Parse(JsonSerializer.Serialize(acquisition with{instruction="在雾林使用弹指召唤布莱泽。"}),gestureCatalog).mode!="manual")throw new Exception("Gesture use confused with ownership");
  var combination=new GoalPlan("完成初次交谈。","all_flags_true","1,2,3","三个标记一致", "试验");
  var partial=JsonSerializer.SerializeToElement(new{flags=new System.Collections.Generic.Dictionary<string,bool?>{{"1",true},{"2",true},{"3",false}}});
  if(Matches(combination,partial))throw new Exception("Partial combination accepted");
  var missing=JsonSerializer.SerializeToElement(new{flags=new System.Collections.Generic.Dictionary<string,bool?>{{"1",true},{"2",true}}});if(Known(combination,missing))throw new Exception("Missing combination accepted");
  var full=JsonSerializer.SerializeToElement(new{flags=new System.Collections.Generic.Dictionary<string,bool?>{{"1",true},{"2",true},{"3",true}}});if(!Matches(combination,full))throw new Exception("Full combination rejected");
  var geoPlan=new GoalPlan("采集两处铃兰。","all_geometry_true","g1,g2","真实几何身份","fixture");
  var geoPartial=JsonSerializer.SerializeToElement(new{geometry=new System.Collections.Generic.Dictionary<string,bool?>{{"g1",true},{"g2",false}}});if(!Known(geoPlan,geoPartial)||Matches(geoPlan,geoPartial))throw new Exception("Partial geometry collection accepted");
  var geoUnknown=JsonSerializer.SerializeToElement(new{geometry=new System.Collections.Generic.Dictionary<string,bool?>{{"g1",true},{"g2",null}}});if(Known(geoPlan,geoUnknown))throw new Exception("Unreadable geometry became known");
  var geoAll=JsonSerializer.SerializeToElement(new{geometry=new System.Collections.Generic.Dictionary<string,bool?>{{"g1",true},{"g2",true}}});if(!Matches(geoPlan,geoAll))throw new Exception("Collected geometry not recognized");
  var alternative=new GoalPlan("听完当前阶段对话。","any_flags_true","1,2,3","对话阶段任选其一","fixture");if(!Matches(alternative,partial)||Matches(alternative,JsonSerializer.SerializeToElement(new{flags=new System.Collections.Generic.Dictionary<string,bool>{{"1",false},{"2",false},{"3",false}}})))throw new Exception("Alternative dialogue conditions failed");
  var patchesPlan=FixedGuide.Load().modules.SelectMany(m=>m.steps).Single(s=>s.id=="patches.bandits").plan!;
  var repeatedPatches=JsonSerializer.SerializeToElement(new{flags=new System.Collections.Generic.Dictionary<string,bool>{{"31009228",true},{"31009230",true},{"31009231",true},{"31009244",false}}});
  if(!Matches(patchesPlan,repeatedPatches))throw new Exception("Repeated Patches dialogue rejected after topic option disappeared");
  var unfinishedPatches=JsonSerializer.SerializeToElement(new{flags=new System.Collections.Generic.Dictionary<string,bool>{{"31009228",true},{"31009230",false},{"31009231",false},{"31009244",true}}});
  if(Matches(patchesPlan,unfinishedPatches))throw new Exception("Patches topic availability mistaken for completed dialogue");
  GoodsHeld.Tests();
  BellBearingsHeld.Tests();
  File.WriteAllText(Path.Combine(Hud.Root,"acceptance-tests.json"),"{\"passed\":13,\"failed\":0}");
 }
}
