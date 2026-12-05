using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace GuideTestHud;

// Reusable held-goods supplement: keep the historical flag_true purchase path,
// and complete when a reliable key-inventory sample shows goodsId quantity >= min.
// Unknown/stale/torn samples never count as 0 or complete. Opening a shop is ignored.
static class GoodsHeld {
 public const uint GoodsPrefix=0x40000000;
 public const uint IdMask=0x0FFFFFFF;
 internal sealed record Supplement(string stepId,string flagTarget,uint goodsId,int minQuantity);
 static readonly Supplement[] Rows={
  new("liurnia.academy-gate.68220","68220",9422,1)
 };
 public static Supplement? For(GoalPlan p)=>p.mode=="flag_true"?Rows.FirstOrDefault(r=>r.flagTarget==p.target):null;
 static readonly string[] Containers={"keyInventory","storageKeyInventory"};

 public static bool FlagReadable(GoalPlan p,JsonElement s){
  if(!s.TryGetProperty("flags",out var flags))return false;
  var ids=p.target.Split(',',StringSplitOptions.TrimEntries|StringSplitOptions.RemoveEmptyEntries);
  return ids.Length>0&&ids.All(id=>flags.TryGetProperty(id,out var f)&&f.ValueKind is JsonValueKind.True or JsonValueKind.False);
 }
 public static bool FlagTrue(GoalPlan p,JsonElement s)=>
  FlagReadable(p,s)&&p.target.Split(',',StringSplitOptions.TrimEntries|StringSplitOptions.RemoveEmptyEntries).All(id=>s.GetProperty("flags").GetProperty(id).GetBoolean());

 // Null = cannot decide. Positive if any known container already meets min, even if another container is unknown.
 public static int? ReliableQuantity(uint goodsId,int min,JsonElement sample){
  if(sample.ValueKind!=JsonValueKind.Object||!sample.TryGetProperty("preparation",out var prep)||prep.ValueKind!=JsonValueKind.Object)return null;
  if(!prep.TryGetProperty("known",out var known)||known.ValueKind!=JsonValueKind.True)return null;
  var qty=0;var allKnown=true;var anyKnown=false;
  foreach(var name in Containers){
   if(!prep.TryGetProperty(name,out var c)||c.ValueKind!=JsonValueKind.Object){allKnown=false;continue;}
   if(!c.TryGetProperty("known",out var ck)||ck.ValueKind!=JsonValueKind.True){allKnown=false;continue;}
   if(!c.TryGetProperty("items",out var items)||items.ValueKind!=JsonValueKind.Array){allKnown=false;continue;}
   anyKnown=true;
   foreach(var item in items.EnumerateArray()){
    if(!item.TryGetProperty("id",out var idEl)||!item.TryGetProperty("quantity",out var qEl))continue;
    if(!TryGoodsId(idEl,out var id)||qEl.ValueKind!=JsonValueKind.Number)continue;
    var q=qEl.GetInt32();if(q<1||q>9999)continue;
    if(id==goodsId)qty=checked(qty+q);
   }
  }
  if(qty>=min)return qty;
  if(anyKnown&&allKnown)return qty;
  return null;
 }
 public static bool ReliablyAtLeast(uint goodsId,int min,JsonElement sample)=>ReliableQuantity(goodsId,min,sample) is int q&&q>=min;
 public static bool Known(GoalPlan p,JsonElement s){
  var row=For(p);if(row==null)return false;
  return FlagReadable(p,s)||ReliablyAtLeast(row.goodsId,row.minQuantity,s);
 }
 public static bool Matches(GoalPlan p,JsonElement s){
  var row=For(p);if(row==null||!Known(p,s))return false;
  return FlagTrue(p,s)||ReliablyAtLeast(row.goodsId,row.minQuantity,s);
 }
 static bool TryGoodsId(JsonElement idEl,out uint id){
  id=0;
  uint raw;
  if(idEl.ValueKind==JsonValueKind.Number){
   if(!idEl.TryGetUInt32(out raw))return false;
  }else if(idEl.ValueKind==JsonValueKind.String){
   if(!uint.TryParse(idEl.GetString(),out raw))return false;
  }else return false;
  if((raw&0xF0000000)==GoodsPrefix){id=raw&IdMask;return id!=0;}
  if((raw&0xF0000000)==0){id=raw;return id!=0;}
  return false;
 }
 public static void Validate(GuideLibrary library){
  if(Rows.Select(r=>r.stepId).Distinct().Count()!=Rows.Length)throw new Exception("重复的持有补判目标");
  foreach(var row in Rows){
   if(row.minQuantity<1||row.goodsId==0||string.IsNullOrWhiteSpace(row.stepId)||string.IsNullOrWhiteSpace(row.flagTarget))throw new Exception("持有补判定义无效："+row.stepId);
   var step=library.modules.SelectMany(m=>m.steps).SingleOrDefault(s=>s.id==row.stepId);
   if(step?.plan==null||step.plan.mode!="flag_true"||step.plan.target!=row.flagTarget)throw new Exception("持有补判未对准原购买标记："+row.stepId);
  }
 }

 public static void Tests(){
  var plan=new GoalPlan("沿正门东南桥面向下，在隐居商人处购买法力斯的制作笔记【２】（3500卢恩）。","flag_true","68220","ShopLineupParam row100675 flag68220. Purchases only; opening shop is not completion.","fixture");
  if(For(plan) is not {} row||row.goodsId!=9422||row.minQuantity!=1)throw new Exception("Cookbook 2 supplement missing");
  var other=new GoalPlan("激活该赐福。","flag_true","73011","赐福标记开启","实验");
  if(For(other)!=null)throw new Exception("Unrelated flag gained a held supplement");

  JsonElement Sample(bool? flag,object? preparation,string? ui=null,int millis=0){
   var flags=new Dictionary<string,bool?>{{"68220",flag}};
   var body=new Dictionary<string,object?>{
    ["at"]=DateTimeOffset.UtcNow.AddMilliseconds(millis),
    ["hp"]=100,
    ["flags"]=flags,
    ["ui"]=ui??"none"
   };
   if(preparation!=null)body["preparation"]=preparation;
   return JsonSerializer.SerializeToElement(body);
  }
  object Prep(bool known,object? key,object? storage)=>new{known,keyInventory=key,storageKeyInventory=storage};
  object List(bool known,params (uint id,int qty)[] items)=>known
   ? new{known=true,items=items.Select(x=>new{id=x.id,quantity=x.qty}).ToArray()}
   : new{known=false,reason="unread",items=Array.Empty<object>()};
  uint Enc(uint id)=>GoodsPrefix|id;
  object HeldKey(uint id=9422,int qty=1,bool encoded=true)=>Prep(true,List(true,(encoded?Enc(id):id,qty)),List(true));
  object EmptyBoth()=>Prep(true,List(true),List(true));

  // 1. held + flag false -> complete
  if(!Known(plan,Sample(false,HeldKey()))||!Matches(plan,Sample(false,HeldKey())))throw new Exception("Held 9422 with flag false not completed");
  if(!Matches(plan,Sample(false,HeldKey(encoded:false))))throw new Exception("Decoded 9422 id not recognized");
  // storage-only hold also completes
  if(!Matches(plan,Sample(false,Prep(true,List(true),List(true,(Enc(9422),1))))))throw new Exception("Storage-only 9422 not completed");
  // 2. not held + flag false -> not complete
  var empty=Sample(false,EmptyBoth());
  if(!Known(plan,empty)||Matches(plan,empty))throw new Exception("Empty key lists with flag false were completed");
  // 3. open shop only -> not complete
  if(Matches(plan,Sample(false,EmptyBoth(),ui:"shop")))throw new Exception("Opening the shop counted as purchase");
  // 4. flag true -> complete, even without inventory
  if(!Known(plan,Sample(true,null))||!Matches(plan,Sample(true,null)))throw new Exception("Flag 68220 true path lost");
  if(!Matches(plan,Sample(true,Prep(false,List(false),List(false)))))throw new Exception("Flag true required a held sample");
  // 5. failed / torn / stale held sample must not false-complete when flag is false
  if(Matches(plan,Sample(false,Prep(false,List(false),List(false)))))throw new Exception("Torn preparation completed");
  if(Matches(plan,Sample(false,Prep(true,List(false),List(false)))))throw new Exception("Unknown key lists counted as zero-complete");
  if(Matches(plan,Sample(false,Prep(true,List(true),List(false)))))throw new Exception("Unknown storage with empty player key completed");
  if(Known(plan,Sample(null,Prep(true,List(true),List(true))))&&!FlagReadable(plan,Sample(null,EmptyBoth()))){}
  if(Matches(plan,Sample(null,EmptyBoth())))throw new Exception("Unknown flag and empty hold completed");
  // player key already >=1 may complete even if storage is unknown
  if(!Matches(plan,Sample(false,Prep(true,List(true,(Enc(9422),1)),List(false)))))throw new Exception("Known player hold blocked by unread storage");
  // missing preparation on an old sample + flag false -> not complete
  if(Matches(plan,Sample(false,null)))throw new Exception("Old sample without key inventory completed");
  // param max must not be used; quantity 0 is not a hold
  if(Matches(plan,Sample(false,Prep(true,List(true,(Enc(9422),0)),List(true)))))throw new Exception("Zero quantity counted as held");

  // 6. feedback snapshot under new rules must not false-complete
  var feedback=Path.Combine(Hud.Root,"feedback","20261113-191036-a87edfed");
  var snapPath=Directory.Exists(feedback)?Directory.GetFiles(feedback,"*",SearchOption.AllDirectories).FirstOrDefault(p=>Path.GetFileName(p).Contains("submit")||Path.GetFileName(p).Contains("sample")||Path.GetFileName(p).EndsWith(".json")):null;
  if(snapPath!=null){
   using var doc=JsonDocument.Parse(File.ReadAllText(snapPath));
   var root=doc.RootElement;
   JsonElement sample=root;
   if(root.ValueKind==JsonValueKind.Object){
    foreach(var name in new[]{"sample","snapshot","submitContext","context"}) if(root.TryGetProperty(name,out var inner)&&inner.ValueKind==JsonValueKind.Object){sample=inner;break;}
   }
   if(sample.ValueKind==JsonValueKind.Object&&sample.TryGetProperty("flags",out var ff)&&ff.TryGetProperty("68220",out var flagEl)){
    if(Matches(plan,sample))throw new Exception("Feedback snapshot false-completed under new rules: "+snapPath);
   }
  }

  // Observe still needs three fresh matches; a single held true does not latch
  var e=new Acceptance(Path.Combine(Hud.Root,"unused-test-goods-held.json"));
  e.Install(plan,Sample(false,EmptyBoth()),false);
  e.GetType().GetField("installed",System.Reflection.BindingFlags.Instance|System.Reflection.BindingFlags.NonPublic)!.SetValue(e,DateTime.UtcNow.AddSeconds(-5));
  if(e.Observe(Sample(false,HeldKey(),millis:0),DateTimeOffset.UtcNow))throw new Exception("Single held sample latched completion");
  if(e.Observe(Sample(false,HeldKey(),millis:1),DateTimeOffset.UtcNow.AddMilliseconds(1)))throw new Exception("Second held sample latched completion");
  if(!e.Observe(Sample(false,HeldKey(),millis:2),DateTimeOffset.UtcNow.AddMilliseconds(2)))throw new Exception("Stable held samples did not complete");
  e.Install(plan,Sample(false,EmptyBoth()),false);
  e.GetType().GetField("installed",System.Reflection.BindingFlags.Instance|System.Reflection.BindingFlags.NonPublic)!.SetValue(e,DateTime.UtcNow.AddSeconds(-5));
  e.Observe(Sample(false,HeldKey(),millis:0),DateTimeOffset.UtcNow);
  if(e.Observe(Sample(false,Prep(false,List(false),List(false)),millis:1),DateTimeOffset.UtcNow.AddMilliseconds(1)))throw new Exception("Unknown sample did not break held streak");
  File.WriteAllText(Path.Combine(Hud.Root,"goods-held-tests.json"),"{\"passed\":true,\"failed\":0}");
 }
}
