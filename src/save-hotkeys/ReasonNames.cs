using System.Text.Json;
namespace EldenSaveHotkeys;
static class ReasonNames {
 static readonly Lazy<Dictionary<uint,string>> names=new(()=>{
  try{using var d=JsonDocument.Parse(File.ReadAllText(Path.Combine(Program.Root,"data/item-names.json")));return d.RootElement.GetProperty("items").EnumerateObject().ToDictionary(p=>uint.Parse(p.Name),p=>p.Value.GetString()!);}catch{return new();}
 });
 internal static string Item(uint id,IReadOnlyDictionary<uint,string> table){
  if(table.TryGetValue(id,out var name))return name;
  if((id>>28)==0){var reinforcement=id%100;var basic=id-reinforcement;
   if(!table.TryGetValue(basic,out name))table.TryGetValue(id/10000*10000,out name);
   if(name!=null)return name+(reinforcement>0?$"＋{reinforcement}":"");
  }
  return $"物品 #{id}";
 }
 public static AutoReason Resolve(AutoReason reason)=>!string.IsNullOrWhiteSpace(reason.name)?reason:reason.kind=="item_gain"&&uint.TryParse(reason.identity,out var id)?reason with{name=Item(id,names.Value)}:reason;
 public static void Tests(){
  var n=new Dictionary<uint,string>{{1073751924,"锻造石【１】"},{8030000,"猎犬长牙"}};
  if(Item(1073751924,n)!="锻造石【１】"||Item(8030005,n)!="猎犬长牙＋5"||Item(999999999,n)!="物品 #999999999")throw new Exception("Packed inventory names lost category, reinforcement or unknown identity");
 }
}
