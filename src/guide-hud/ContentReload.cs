using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows.Threading;
namespace GuideTestHud;
partial class Hud {
 readonly DispatcherTimer contentReloadTimer=new(){Interval=TimeSpan.FromSeconds(1.5)};
 volatile bool contentReloadBusy;
 Dictionary<string,string> loadedReleaseHashes=new(StringComparer.OrdinalIgnoreCase);
 static Dictionary<string,string> ReadReleaseHashes(string path){
  var map=new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
  if(!File.Exists(path))return map;
  using var d=JsonDocument.Parse(File.ReadAllText(path));
  foreach(var e in d.RootElement.GetProperty("files").EnumerateObject())
   map[e.Name]=e.Value.GetString()??"";
  return map;
 }
 static bool IsHudBinaryKey(string k)=>k.StartsWith("hud-bin/",StringComparison.OrdinalIgnoreCase)&&!k.EndsWith(".pdb",StringComparison.OrdinalIgnoreCase);
 static bool IsProbeBinaryKey(string k)=>k.StartsWith("memory-bin/",StringComparison.OrdinalIgnoreCase)&&!k.EndsWith(".pdb",StringComparison.OrdinalIgnoreCase);
 static readonly HashSet<string> PureUiGuideFiles=new(StringComparer.OrdinalIgnoreCase){"content-release.json","library.json","visit-plans.json","collection-categories.json","goal-groups.json","goal-group-index.json","map-targets.json","world-marker-targets.json","npc-summon-signs.json","finite-pot-shop-verification.json"};
 internal static bool IsNavRuntimeKey(string k){
  if(k.StartsWith("navigation/",StringComparison.OrdinalIgnoreCase)||k.StartsWith("data/navmesh/",StringComparison.OrdinalIgnoreCase)||k.StartsWith("data/guides/surfaces/",StringComparison.OrdinalIgnoreCase))return true;
  if(k.StartsWith("data/guides/",StringComparison.OrdinalIgnoreCase)&&k.EndsWith(".json",StringComparison.OrdinalIgnoreCase)){
   var rel=k["data/guides/".Length..];
   return !PureUiGuideFiles.Contains(rel);
  }
  return false;
 }
 internal static bool IsProbeConfigKey(string k)=>k.Equals("data/guides/moving-passages.json",StringComparison.OrdinalIgnoreCase)||k.Equals("data/guides/live-tracked-targets.json",StringComparison.OrdinalIgnoreCase)||k.Equals("data/guides/geometry-nodes.json",StringComparison.OrdinalIgnoreCase);
 void WatchContentRelease(){
  var path=Path.Combine(Root,"data/guides/content-release.json");
  var observed=File.Exists(path)?File.GetLastWriteTimeUtc(path):DateTime.MinValue;
  try{loadedReleaseHashes=ReadReleaseHashes(path);}catch{}
  contentReloadTimer.Tick+=async(_,_)=>{
   if(closing||contentReloadBusy||!File.Exists(path))return;
   var current=File.GetLastWriteTimeUtc(path);if(current==observed)return;
   contentReloadBusy=true;
   var sw=Stopwatch.StartNew();
   try{
    var prior=loadedReleaseHashes;
    var prep=await Task.Run(()=>{
     var next=ReadReleaseHashes(path);
     var rootFull=Path.GetFullPath(Root)+Path.DirectorySeparatorChar;
     var errs=new ConcurrentBag<string>();
     Parallel.ForEach(next,kv=>{
      var full=Path.GetFullPath(Path.Combine(Root,kv.Key));
      if(!full.StartsWith(rootFull,StringComparison.OrdinalIgnoreCase)){errs.Add("更新文件超出向导目录："+kv.Key);return;}
      if(!File.Exists(full)){errs.Add("更新文件缺失："+kv.Key);return;}
      var actual=Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(full)));
      if(!string.Equals(actual,kv.Value,StringComparison.OrdinalIgnoreCase))errs.Add("更新文件尚未写入完整："+kv.Key);
     });
     if(!errs.IsEmpty)throw new Exception(errs.First());
     var changedKeys=next.Where(kv=>!prior.TryGetValue(kv.Key,out var oldVal)||!string.Equals(oldVal,kv.Value,StringComparison.OrdinalIgnoreCase)).Select(kv=>kv.Key).Concat(prior.Keys.Where(k=>!next.ContainsKey(k))).Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
     var hudBinChanged=prior.Count==0||changedKeys.Any(IsHudBinaryKey);
     var probeBinChanged=changedKeys.Any(k=>IsProbeBinaryKey(k)||IsProbeConfigKey(k));
     var navChanged=changedKeys.Any(IsNavRuntimeKey);
     var library=FixedGuide.Load();FixedGuide.Validate(library);DetectorIntegrity.Validate(library,Root);
     var visits=VisitPlans.Load(library,Root);visits.Validate(library);
     return (next,library,visits,hudBinChanged,probeBinChanged,navChanged,changedCount:changedKeys.Length);
    });
    if(closing)return;
    observed=current;
    loadedReleaseHashes=prep.next;
    if(!prep.hudBinChanged){
     await ApplyHotReloadedContent(prep.library,prep.visits,prep.navChanged);
     if(prep.probeBinChanged){
      try{if(probe is {HasExited:false})probe.Kill(entireProcessTree:true);}catch{}
      probe?.Dispose();probe=null;running=false;reconnectAfter=DateTime.UtcNow;
     }
     sw.Stop();
     Log("content_release_hot_reloaded",new{at=DateTimeOffset.UtcNow,elapsedMs=sw.ElapsedMilliseconds,changedFiles=prep.changedCount,navChanged=prep.navChanged,probeRestarted=prep.probeBinChanged});
     note.Text=UiI18n.T($"已无感热更新（{sw.ElapsedMilliseconds} ms，无需重启 HUD）",$"Hot-reloaded in {sw.ElapsedMilliseconds} ms");
     return;
    }
    sw.Stop();
    Log("content_release_reload",new{at=DateTimeOffset.UtcNow,elapsedMs=sw.ElapsedMilliseconds,changedFiles=prep.changedCount,reason="hud_binary_changed"});
    try{if(probe is {HasExited:false})probe.Kill(entireProcessTree:true);}catch{}
    probe?.Dispose();probe=null;
    try{if(worldMarkers!=null){await worldMarkers.StopAsync();worldMarkers.Dispose();worldMarkers=null;}}catch{}
    Process.Start(new ProcessStartInfo(Environment.ProcessPath!){UseShellExecute=false,CreateNoWindow=true,Arguments="--wait-for-hud "+Environment.ProcessId});
    contentReloadTimer.Stop();Close();
   }catch(Exception ex){
    note.Text="攻略更新未载入："+ex.Message;Log("content_release_rejected",ex.Message);
   }finally{
    contentReloadBusy=false;
   }
  };
  Closed+=(_,_)=>contentReloadTimer.Stop();contentReloadTimer.Start();
 }
 internal static void ContentReloadTests(){
  if(!IsNavRuntimeKey("data/guides/surfaces/m60.json"))throw new Exception("surfaces/*.json must trigger nav reload");
  if(!IsNavRuntimeKey("data/guides/ernav-regions.json"))throw new Exception("ernav-regions.json must trigger nav reload");
  if(!IsNavRuntimeKey("data/navmesh/source-manifest.json"))throw new Exception("data/navmesh/* must trigger nav reload");
  if(IsNavRuntimeKey("data/guides/library.json"))throw new Exception("library.json should allow fast nav reuse");
  if(!IsProbeConfigKey("data/guides/moving-passages.json"))throw new Exception("moving-passages.json must trigger probe reload");
 }
}
