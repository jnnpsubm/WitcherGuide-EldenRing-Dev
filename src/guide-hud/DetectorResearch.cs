using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
using System.Diagnostics;
using System.Threading.Tasks;

namespace GuideTestHud;
static class DetectorResearch {
 static string Data=>Path.Combine(Hud.Root,"data");
 static JsonArray? index;
 public static string Prepare(string instruction,string? map=null,bool updateWatch=true){
  if(index==null){
   index=JsonNode.Parse(File.ReadAllText(Path.Combine(Data,"detector-source-index.json")))!["records"]!.AsArray();
   var lots=JsonNode.Parse(File.ReadAllText(Path.Combine(Data,"itemlot-detectors.json")))!["records"]!.AsArray();
   foreach(var row in lots)index.Add(row!.DeepClone());
   var shops=JsonNode.Parse(File.ReadAllText(Path.Combine(Data,"shop-detectors.json")))!["records"]!.AsArray();
   foreach(var row in shops)index.Add(row!.DeepClone());
   var labels=JsonNode.Parse(File.ReadAllText(Path.Combine(Data,"flag-labels.json")))!.AsArray();
   foreach(var label in labels.Where(n=>n?["category"]?.GetValue<string>() is "boss" or "grace")){
    var name=label!["name"]!.GetValue<string>();var category=label["category"]!.GetValue<string>();var aliases=new JsonArray(name,label["location"]?.GetValue<string>()??"");
    if(label["id"]!.GetValue<string>()=="1044360800"){aliases.Add("发狂南瓜头士兵");aliases.Add("驿站街遗迹");}
    index.Add(new JsonObject{["id"]=label["id"]!.DeepClone(),["name"]=name+(category=="boss"?" defeated":" grace activated"),["aliases"]=aliases,["expectedValue"]=1,["source"]="@zebbedaja/er-save-parser@0.1.14 event flag "+category+" table; vendor/package/dist/index.mjs",["line"]=0,["validation"]="source_mapping_not_all_runtime_tested"});
   }
  }
  var prefix="";var match=Regex.Match(map??"",@"^m(\d+)_(\d+)_(\d+)_");if(match.Success){var area=int.Parse(match.Groups[1].Value);prefix=area==60?"10"+match.Groups[2].Value+match.Groups[3].Value:match.Groups[1].Value+match.Groups[2].Value;}
  var found=index.Where(n=>n!=null).Select(n=>n!).Where(n=>n["expectedValue"]==null||n["expectedValue"]!.GetValue<int>()==1)
   .Select(n=>new{node=n,id=n["id"]!.GetValue<string>(),score=Score(n,instruction,prefix)})
   .Where(x=>x.score>0).OrderByDescending(x=>x.score).GroupBy(x=>x.id).Select(g=>g.First()).Take(80).ToArray();
  var catalogPath=Path.Combine(Data,"detection-catalog.json");var catalog=JsonNode.Parse(File.ReadAllText(catalogPath))!;var all=catalog["flags"]!.AsArray();
  foreach(var f in found)if(!all.Any(n=>n?["id"]?.GetValue<string>()==f.id))all.Add(new JsonObject{["id"]=f.id,["name"]=f.node["name"]!.GetValue<string>(),["category"]="source_researched",["source"]=f.node["source"]!.GetValue<string>(),["line"]=f.node["line"]!.GetValue<int>(),["validation"]="experimental_source_only"});
  AtomicWrite(catalogPath,catalog.ToJsonString(new JsonSerializerOptions{WriteIndented=true}));
  // Keep enough source context for the model to distinguish phases and transient side effects.
  var context=new JsonObject{["flags"]=new JsonArray(all.Where(n=>n?["category"]?.GetValue<string>()!="source_researched"||found.Any(f=>f.id==n?["id"]?.GetValue<string>())).Select(n=>n!.DeepClone()).ToArray()),["maps"]=catalog["maps"]!.DeepClone(),["researchEvidence"]=new JsonArray(found.Select(f=>f.node.DeepClone()).ToArray()),["rule"]="仅可用有来源的具体ID作为实验条件；对话片段、跳下、相识、获取物品是不同语义。multiFlagObservation为混杂观察，不能把整组当成充分条件。资料不是实机验证。"};
  if(updateWatch)Watch(found.Select(f=>f.id));
  var audit=new{at=DateTimeOffset.UtcNow,instruction,map,candidates=found.Select(f=>new{id=f.id,description=f.node["name"]!.GetValue<string>(),source=f.node["source"]!.GetValue<string>(),line=f.node["line"]!.GetValue<int>()})};
  File.AppendAllText(Path.Combine(Hud.Root,"detector-research.jsonl"),JsonSerializer.Serialize(audit)+Environment.NewLine);
  return context.ToJsonString();
 }
 static int Score(JsonNode n,string task,string prefix){
  var name=n["name"]!.GetValue<string>();
  // Do not confuse being attacked, hostile, or dead with successfully talking to an NPC.
  if(Regex.IsMatch(name,"攻撃された|敵対|キャラ状態フラグ_死亡"))return 0;
  var score=0;foreach(var a in n["aliases"]?.AsArray()??new JsonArray()){var alias=a?.GetValue<string>();if(!string.IsNullOrWhiteSpace(alias)&&task.Contains(alias,StringComparison.OrdinalIgnoreCase))score+=20;}
  // Paramdex often prefixes item names with [enemy - location]. Search queries use
  // the item name and location separately, so requiring the full label loses matches.
  var tagged=Regex.Match(name,@"^\[([^\]]+)\]\s*(.+)$");
  if(tagged.Success&&task.Contains(tagged.Groups[2].Value,StringComparison.OrdinalIgnoreCase)){
   score+=40;
   foreach(var place in Regex.Split(tagged.Groups[1].Value,@"\s+-\s+|\s*/\s*|,\s*"))if(place.Length>=4&&task.Contains(place,StringComparison.OrdinalIgnoreCase))score+=30;
  }
  if(n["rowId"]!=null&&prefix.Length>0&&n["id"]!.GetValue<string>().StartsWith(prefix))score+=10;
  if(prefix.Length>0&&n["id"]!.GetValue<string>().StartsWith(prefix))score+=2;
  if(task.Contains("布莱泽")&&new[]{"1045372707","1045379205","1045379208","1045379206"}.Contains(n["id"]!.GetValue<string>()))score+=80;
  if(score>0&&name.Contains("フェーズ1"))score+=4;
 return score;
 }
 public static async Task Preflight(GoalPlan plan){
  if(plan.mode=="manual")throw new Exception("检测尚未准备好：未找到可用的自动验收条件，目标暂不下发。");
  var psi=new ProcessStartInfo(Path.Combine(Hud.Root,"memory-bin/MemoryProbe.exe")){UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true};
  psi.ArgumentList.Add("--read-only");psi.ArgumentList.Add("--seconds");psi.ArgumentList.Add("1");
  if(plan.mode==ShopStock.Mode){psi.ArgumentList.Add("--flags");psi.ArgumentList.Add(string.Join(",",ShopStock.Flags(plan.target)));}
  else if(plan.mode is "flag_true" or "all_flags_true"){psi.ArgumentList.Add("--flags");psi.ArgumentList.Add(plan.target);}
  using var process=Process.Start(psi)??throw new Exception("检测预检无法启动");
  var output=process.StandardOutput.ReadToEndAsync();var error=process.StandardError.ReadToEndAsync();
  try{await process.WaitForExitAsync().WaitAsync(TimeSpan.FromSeconds(15));}catch{try{process.Kill();}catch{}throw;}
  var samples=0;var correctBuild=false;
  var expectedHash=JsonNode.Parse(File.ReadAllText(Path.Combine(Data,"itemlot-detectors.json")))!["exeHash"]!.GetValue<string>();
  foreach(var line in (await output).Split('\n',StringSplitOptions.RemoveEmptyEntries)){
   using var doc=JsonDocument.Parse(line);var s=doc.RootElement;
   if(s.TryGetProperty("type",out var t)){
    if(t.GetString()=="attachment")correctBuild=s.GetProperty("exeHash").GetString()==expectedHash;
    if(t.GetString()=="sample"&&correctBuild&&DateTimeOffset.UtcNow-s.GetProperty("at").GetDateTimeOffset()<TimeSpan.FromSeconds(3)&&Acceptance.Known(plan,s))samples++;
   }
  }
  if(process.ExitCode!=0||samples<3)throw new Exception("检测预检未通过：条件尚不能稳定读取。"+await error);
  File.AppendAllText(Path.Combine(Hud.Root,"detector-preflight.jsonl"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,plan.mode,plan.target,samples,correctBuild,result="passed"})+Environment.NewLine);
 }
 public static void Tests(){
  var refused=false;try{Preflight(new GoalPlan("取物品","manual","","无映射","")).GetAwaiter().GetResult();}catch(Exception ex){refused=ex.Message.Contains("目标暂不下发");}
  if(!refused)throw new Exception("Manual plan passed issuance gate");
  var rows=JsonNode.Parse(File.ReadAllText(Path.Combine(Data,"itemlot-detectors.json")))!["records"]!.AsArray();
  foreach(var expected in new[]{(1044350010,"1044357010",8851),(1044350900,"1044357900",6020000)}){
   var r=rows.Single(n=>n!["rowId"]!.GetValue<int>()==expected.Item1)!;
   if(r["id"]!.GetValue<string>()!=expected.Item2||r["items"]![0]!["itemId"]!.GetValue<int>()!=expected.Item3)throw new Exception("Item lot identity mismatch");
  }
  var shops=JsonNode.Parse(File.ReadAllText(Path.Combine(Data,"shop-detectors.json")))!["records"]!.AsArray();
  foreach(var row in new[]{100061,100062})if(shops.Single(n=>n!["rowId"]!.GetValue<int>()==row)!["id"]!.GetValue<string>()!="1044369245")throw new Exception("Sellen release mapping mismatch");
  if(shops.Single(n=>n!["rowId"]!.GetValue<int>()==100406)!["id"]!.GetValue<string>()=="1044369245")throw new Exception("Different teacher shops conflated");
  var scarab=JsonNode.Parse("{\"id\":\"540652\",\"name\":\"[Teardrop Scarab - Siofra River] Oracle Bubbles\",\"aliases\":[]}")!;
  if(Score(scarab,"Oracle Bubbles Siofra River Well Depths Teardrop Scarab","")==0)throw new Exception("Tagged item label not found");
  if(Score(scarab,"Oracle Bubbles Siofra River","")<=Score(scarab,"Oracle Bubbles Limgrave",""))throw new Exception("Location not ranked");
  File.WriteAllText(Path.Combine(Hud.Root,"detector-preflight-tests.json"),"{\"passed\":8,\"failed\":0}");
 }
 public static void Watch(IEnumerable<string> ids){
  var baseIds=JsonSerializer.Deserialize<string[]>(File.ReadAllText(Path.Combine(Data,"base-live-flag-ids.json")))??Array.Empty<string>();
  var watch=ids.Concat(baseIds).Distinct().ToArray();if(watch.Length>DetectionLimits.MaxBatch)throw new Exception($"检测窗口超过{DetectionLimits.MaxBatch}项，拒绝静默截断");AtomicWrite(Path.Combine(Data,"live-flag-ids.json"),JsonSerializer.Serialize(watch));
 }
 static void AtomicWrite(string file,string text){var temp=file+".tmp";File.WriteAllText(temp,text);File.Move(temp,file,true);}
}
