using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace GuideTestHud;
sealed class Learning {
 readonly SemaphoreSlim gate=new(1,1);readonly string dir=Path.Combine(Hud.Root,"observations");
 public string Status{get;private set;}="";
 static string Key(string text)=>Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(text))).Substring(0,20);
 public async Task Begin(string goal){
  await gate.WaitAsync();try{
   Directory.CreateDirectory(dir);var active=Path.Combine(dir,"active.json");
   if(File.Exists(active)){using var d=JsonDocument.Parse(File.ReadAllText(active));if(d.RootElement.GetProperty("goalKey").GetString()==Key(goal)&&!d.RootElement.GetProperty("completed").GetBoolean()){Status="任务前快照已记录，等待完成样本";return;}}
   var id=DateTime.UtcNow.ToString("yyyyMMdd-HHmmss-fff")+"-"+Key(goal);var before=await Capture();var beforePath=Path.Combine(dir,id+"-before.json");await File.WriteAllTextAsync(beforePath,before);
   await File.WriteAllTextAsync(active,JsonSerializer.Serialize(new {id,goalKey=Key(goal),goal,beforePath,completed=false}));Status="任务前快照已记录，等待完成样本";
  }catch(Exception e){Status="学习快照暂不可用："+e.Message;}finally{gate.Release();}
 }
 public async Task<string> Complete(string goal,string source){
  await gate.WaitAsync();try{
   var active=Path.Combine(dir,"active.json");if(!File.Exists(active))return "没有任务前快照，不能反推候选条件。";
   using var meta=JsonDocument.Parse(await File.ReadAllTextAsync(active));var m=meta.RootElement;
   if(m.GetProperty("goalKey").GetString()!=Key(goal)||m.GetProperty("completed").GetBoolean())return "任务基线不匹配或已经记录，未重复采样。";
   var id=m.GetProperty("id").GetString()!;var beforePath=m.GetProperty("beforePath").GetString()!;var after=await Capture();await File.WriteAllTextAsync(Path.Combine(dir,id+"-after.json"),after);
   if(source is "state_already_satisfied" or "状态已满足"){
    await File.WriteAllTextAsync(Path.Combine(dir,id+"-comparison.json"),JsonSerializer.Serialize(new{goal,completionSource=source,causalLearningAllowed=false,notes="当前状态已满足，不把这段窗口内的其他变化当作该动作的因果标记。"}));
    await File.WriteAllTextAsync(active,JsonSerializer.Serialize(new{id,goalKey=Key(goal),goal,beforePath,completed=true}));return "已记录提前完成，不用于推断新的触发标记。";
   }
   using var first=JsonDocument.Parse(await File.ReadAllTextAsync(beforePath));using var second=JsonDocument.Parse(after);
   var a=first.RootElement;var b=second.RootElement;
   if(a.GetProperty("exeHash").GetString()!=b.GetProperty("exeHash").GetString()||a.GetProperty("processId").GetInt32()!=b.GetProperty("processId").GetInt32()||a.GetProperty("processStart").GetString()!=b.GetProperty("processStart").GetString())throw new Exception("游戏会话已变化，不配对这两次采样");
   var changes=Diff(a.GetProperty("snapshot"),b.GetProperty("snapshot"));
   using var labelsDoc=JsonDocument.Parse(File.ReadAllText(Path.Combine(Hud.Root,"data/flag-labels.json")));
   var labels=labelsDoc.RootElement.EnumerateArray().GroupBy(x=>x.GetProperty("id").GetString()!).ToDictionary(g=>g.Key,g=>g.First().Clone());
   var candidates=changes.Select(c=>{
    var known=labels.TryGetValue(c.id.ToString(),out var label);var category=known&&label.TryGetProperty("category",out var cat)&&cat.ValueKind==JsonValueKind.String?cat.GetString():"unknown";
    return new {c.id,c.before,c.after,name=known?label.GetProperty("name").GetString():null,category,likelyBackgroundChange=new[]{"time","weather","weatherGroup","other"}.Contains(category),status="candidate_not_proven",observations=1};
   }).ToArray();
   var report=new {goal,completionSource=source,at=DateTimeOffset.UtcNow,exeHash=b.GetProperty("exeHash").GetString(),beforeFile=Path.GetFileName(beforePath),afterFile=id+"-after.json",candidates,atomic=false,rulePromoted=false,notes="前后相关性不是因果证明；需排除路途中变化、对照未完成样本，并在重复动作/重玩验证。"};
   await File.WriteAllTextAsync(Path.Combine(dir,id+"-comparison.json"),JsonSerializer.Serialize(report,new JsonSerializerOptions{WriteIndented=true}));
   await File.WriteAllTextAsync(active,JsonSerializer.Serialize(new {id,goalKey=Key(goal),goal,beforePath,completed=true}));
   Status=$"已记录 {changes.Count} 个变化，等待筛选复验";
   return Status+"；尚未升级成检测规则。";
  }catch(Exception e){Status="完成样本未配对："+e.Message;return Status;}finally{gate.Release();}
 }
 static async Task<string> Capture(){
  var probePath=Path.Combine(Hud.Root,"memory-bin/MemoryProbe.exe");
  if(!File.Exists(probePath))throw new Exception("离线全量旗标采集工具未安装（精简包不含 MemoryProbe.exe）");
  var psi=new ProcessStartInfo(probePath){UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true};psi.ArgumentList.Add("--read-only");psi.ArgumentList.Add("--capture-flags");
  using var p=Process.Start(psi)??throw new Exception("无法启动只读采样");var output=p.StandardOutput.ReadToEndAsync();var error=p.StandardError.ReadToEndAsync();
  try{await p.WaitForExitAsync().WaitAsync(TimeSpan.FromSeconds(20));}catch{try{p.Kill();}catch{}throw;}
  if(p.ExitCode!=0)throw new Exception(await error);return await output;
 }
 internal record Change(uint id,bool before,bool after);
 public static List<Change> Diff(JsonElement first,JsonElement second){
  if(!first.GetProperty("complete").GetBoolean()||!second.GetProperty("complete").GetBoolean())throw new Exception("事件快照不完整");
  var divisor=first.GetProperty("divisor").GetUInt32();if(divisor!=second.GetProperty("divisor").GetUInt32())throw new Exception("事件布局改变");
  var changes=new List<Change>();var after=second.GetProperty("groups");
  foreach(var pair in first.GetProperty("groups").EnumerateObject()){
   if(!after.TryGetProperty(pair.Name,out var value))continue; // Newly allocated/missing blocks are unknown, not zero.
   var left=Convert.FromBase64String(pair.Value.GetString()!);var right=Convert.FromBase64String(value.GetString()!);if(left.Length!=right.Length)throw new Exception("事件组长度改变");
   for(var i=0;i<left.Length;i++){var difference=left[i]^right[i];if(difference==0)continue;for(var bit=0;bit<8;bit++){if((difference&(1<<(7-bit)))==0||i*8+bit>=divisor)continue;changes.Add(new(checked(uint.Parse(pair.Name)*divisor+(uint)(i*8+bit)),(left[i]&(1<<(7-bit)))!=0,(right[i]&(1<<(7-bit)))!=0));}}
  }if(changes.Count>4096)throw new Exception("变化过多，可能切换角色或回档，拒绝学习");return changes;
 }
 public static void Tests(){
  JsonElement Snapshot(byte b,bool complete=true)=>JsonSerializer.SerializeToElement(new{complete,divisor=8,groups=new Dictionary<string,string>{{"10",Convert.ToBase64String(new[]{b})}}});
  var c=Diff(Snapshot(0),Snapshot(0x81));if(c.Count!=2||c[0].id!=80||c[1].id!=87||c.Any(x=>x.before||!x.after))throw new Exception("Flag diff MSB test");
  if(Diff(Snapshot(0x81),Snapshot(0x81)).Count!=0)throw new Exception("Duplicate diff");
  var rejected=false;try{Diff(Snapshot(0,false),Snapshot(1));}catch{rejected=true;}if(!rejected)throw new Exception("Partial snapshot accepted");
  File.WriteAllText(Path.Combine(Hud.Root,"learning-tests.json"),"{\"passed\":3,\"failed\":0}");
 }
}
