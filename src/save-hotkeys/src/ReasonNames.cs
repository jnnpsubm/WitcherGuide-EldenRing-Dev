using System.Text.Json;
namespace EldenSaveHotkeys;
static class ReasonNames {
 static readonly Lazy<Dictionary<uint,string>> names=new(()=>LoadTable(Program.DataFile("item-names.json")));
 internal static Dictionary<uint,string> LoadTable(string path){
  try{using var d=JsonDocument.Parse(File.ReadAllText(path));return d.RootElement.GetProperty("items").EnumerateObject().ToDictionary(p=>uint.Parse(p.Name),p=>p.Value.GetString()!);}catch{return new();}
 }
 internal static bool IsFallbackName(string? name)=>string.IsNullOrWhiteSpace(name)||name.StartsWith("物品 #",StringComparison.Ordinal)||name.StartsWith("Item #",StringComparison.Ordinal);
 internal static string Item(uint id,IReadOnlyDictionary<uint,string> table){
  if(table.TryGetValue(id,out var name))return name;
  if((id>>28)==0){var reinforcement=id%100;var basic=id-reinforcement;
   if(!table.TryGetValue(basic,out name))table.TryGetValue(id/10000*10000,out name);
   if(name!=null)return name+(reinforcement>0?$"＋{reinforcement}":"");
  }
  return $"物品 #{id}";
 }
 public static AutoReason Resolve(AutoReason reason)=>ResolveWith(reason,names.Value);
 internal static AutoReason ResolveWith(AutoReason reason,IReadOnlyDictionary<uint,string> table)=>!IsFallbackName(reason.name)?reason:reason.kind=="item_gain"&&uint.TryParse(reason.identity,out var id)?reason with{name=Item(id,table)}:reason;
 public static void Tests(){
  var n=new Dictionary<uint,string>{{1073751924,"锻造石【１】"},{8030000,"猎犬长牙"},{1073752730,"墓地铃兰【７】"}};
  if(Item(1073751924,n)!="锻造石【１】"||Item(8030005,n)!="猎犬长牙＋5"||Item(999999999,n)!="物品 #999999999")throw new Exception("Packed inventory names lost category, reinforcement or unknown identity");
  var legacy=ResolveWith(new AutoReason("item_gain","1073752730",1,"物品 #1073752730"),n);
  if(legacy.name!="墓地铃兰【７】")throw new Exception("Legacy fallback item name was not re-resolved: "+legacy.name);
  var tmp=Path.Combine(Path.GetTempPath(),"esh-r222-"+Guid.NewGuid().ToString("N"));
  try{
   var portDir=Path.Combine(tmp,"app","save-hotkeys");
   var portData=Path.Combine(portDir,"data","item-names.json");
   Directory.CreateDirectory(Path.GetDirectoryName(portData)!);
   File.WriteAllText(portData,"{\"items\":{\"1073751924\":\"锻造石【１】\"}}");
   var pResolved=Program.DataFileFrom(portDir,Path.Combine(tmp,"app"),"item-names.json");
   if(pResolved!=portData)throw new Exception("Portable flat-dir DataFile resolution failed: "+pResolved);
   var tbl=LoadTable(pResolved);
   if(Item(1073751924,tbl)!="锻造石【１】")throw new Exception("Portable table lookup failed");
   var devBase=Path.Combine(tmp,"dev","bin");
   var devData=Path.Combine(tmp,"dev","data","item-names.json");
   Directory.CreateDirectory(devBase);Directory.CreateDirectory(Path.GetDirectoryName(devData)!);
   File.WriteAllText(devData,"{\"items\":{\"1073751924\":\"锻造石【１】\"}}");
   var dResolved=Program.DataFileFrom(devBase,Path.Combine(tmp,"dev"),"item-names.json");
   if(dResolved!=devData)throw new Exception("Dev bin/-dir DataFile resolution failed: "+dResolved);
  }finally{try{Directory.Delete(tmp,true);}catch{}}
  var realPath=Program.DataFile("item-names.json");
  if(!File.Exists(realPath))throw new Exception("Real item-names.json missing at "+realPath);
  var realTable=LoadTable(realPath);
  if(realTable.Count<1000||Item(1073751924,realTable)!="锻造石【１】"||Item(1073752730,realTable)!="墓地铃兰【７】")throw new Exception("Real item-names.json failed to load/resolve: count="+realTable.Count);
  var realLegacy=ResolveWith(new AutoReason("item_gain","1073752730",1,"物品 #1073752730"),realTable);
  if(realLegacy.name!="墓地铃兰【７】")throw new Exception("Real table legacy fallback re-resolution failed: "+realLegacy.name);
 }
}
