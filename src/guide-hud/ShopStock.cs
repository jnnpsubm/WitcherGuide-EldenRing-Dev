using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
namespace GuideTestHud;

sealed record ShopStockCounter(string id,int rowId,int itemId,int equipType,uint stockFlag,int bitCount,int quantity,int setNum,int price,string sourceId,string map,float[] position,string evidence,string sourceHash);
static class ShopStock {
 public const string Mode="shop_stock_exhausted";
 static Dictionary<string,ShopStockCounter>? cached;
 public static ShopStockCounter[] Load(string root){var p=Path.Combine(root,"data/shop-stock-detectors.json");return File.Exists(p)?JsonSerializer.Deserialize<ShopStockCounter[]>(File.ReadAllText(p))??Array.Empty<ShopStockCounter>():Array.Empty<ShopStockCounter>();}
 static ShopStockCounter? Find(string id){cached??=Load(Hud.Root).ToDictionary(x=>x.id);return cached.GetValueOrDefault(id);}
 public static string[] Flags(string id)=>Find(id) is { } row?Enumerable.Range(0,row.bitCount).Select(i=>(row.stockFlag+i).ToString()).ToArray():Array.Empty<string>();
 // Native _GetSellQuantity reads eight consecutive event flags, least significant
 // bit first, then clamps sellQuantity - purchased to zero. No inventory inference.
 internal static int? Purchased(ShopStockCounter row,JsonElement sample){
  if(row.bitCount!=8||!sample.TryGetProperty("flags",out var flags))return null;
  int count=0;for(int i=0;i<row.bitCount;i++){
   if(!flags.TryGetProperty((row.stockFlag+i).ToString(),out var bit)||bit.ValueKind is not (JsonValueKind.True or JsonValueKind.False))return null;
   if(bit.GetBoolean())count|=1<<i;
  }return count;
 }
 public static bool Known(string id,JsonElement sample)=>Find(id) is { } row&&Purchased(row,sample)!=null;
 public static bool Matches(string id,JsonElement sample)=>Find(id) is { } row&&Purchased(row,sample) is int count&&count>=row.quantity;
 public static bool Registered(string id,JsonElement catalog,string? root=null){var row=root==null?Find(id):Load(root).SingleOrDefault(x=>x.id==id);return row!=null&&catalog.TryGetProperty("shopStocks",out var rows)&&rows.EnumerateArray().Any(x=>x.GetProperty("id").GetString()==id&&JsonSerializer.Serialize(x.Deserialize<ShopStockCounter>())==JsonSerializer.Serialize(row));}
 public static void Validate(GuideLibrary library,string root,JsonElement catalog){
  var rows=Load(root);if(rows.Select(x=>x.id).Distinct().Count()!=rows.Length)throw new Exception("重复商店库存检测ID");
  using var source=JsonDocument.Parse(File.ReadAllText(Path.Combine(root,"data/shop-stock-sources.json")));
  var world=JsonSerializer.Deserialize<WorldTargetLibrary>(File.ReadAllText(Path.Combine(root,"data/guides/world-marker-targets.json")))!;
  foreach(var step in library.modules.SelectMany(m=>m.steps).Where(s=>s.plan?.mode==Mode)){
   var row=rows.SingleOrDefault(x=>x.id==step.plan!.target);
   if(row==null||row.id!=row.rowId.ToString()||row.bitCount!=8||row.quantity is <1 or >255||row.setNum!=1||row.stockFlag==0||row.position.Length!=3||!row.position.All(float.IsFinite)||string.IsNullOrWhiteSpace(row.evidence)||row.sourceHash.Length!=64)throw new Exception("商店计数缺少核实的定义："+step.id);
   if(!catalog.TryGetProperty("shopStocks",out var registered)||!registered.EnumerateArray().Any(x=>x.GetProperty("id").GetString()==row.id&&JsonSerializer.Serialize(x.Deserialize<ShopStockCounter>())==JsonSerializer.Serialize(row)))throw new Exception("商店检测目录与运行时表不一致："+step.id);
   var native=source.RootElement.GetProperty("rows").EnumerateArray().SingleOrDefault(x=>x.GetProperty("row").GetInt32()==row.rowId);
   if(native.ValueKind!=JsonValueKind.Object||native.GetProperty("stockFlag").GetUInt32()!=row.stockFlag||native.GetProperty("itemId").GetInt32()!=row.itemId||native.GetProperty("equipType").GetInt32()!=row.equipType||native.GetProperty("quantity").GetInt32()!=row.quantity||native.GetProperty("setNum").GetInt32()!=row.setNum||native.GetProperty("priceOverride").GetInt32()!=row.price)throw new Exception("商店库存来源身份不一致："+step.id);
   if(!world.targets.Any(t=>t.stepId==step.id&&t.kind=="npc"&&t.sourceId==row.sourceId&&t.map==row.map&&t.flag=="shop|"+row.id&&t.position.SequenceEqual(row.position)))throw new Exception("商店购买目标缺少对应商人的导航："+step.id);
  }
 }
}
