using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;

namespace GuideTestHud;

internal static class HudUiPerf {
 public static bool SetText(TextBlock tb,string? value){
  var next=value??"";
  if(string.Equals(tb.Text,next,StringComparison.Ordinal))return false;
  tb.Text=next;
  return true;
 }
 public static bool SetContent(ContentControl cc,object? value){
  if(Equals(cc.Content,value))return false;
  cc.Content=value;
  return true;
 }
 public static bool SetToolTip(FrameworkElement fe,object? value){
  if(Equals(fe.ToolTip,value))return false;
  fe.ToolTip=value;
  return true;
 }
 public static bool SetVisibility(UIElement el,Visibility value){
  if(el.Visibility==value)return false;
  el.Visibility=value;
  return true;
 }
 public static bool SetEnabled(UIElement el,bool value){
  if(el.IsEnabled==value)return false;
  el.IsEnabled=value;
  return true;
 }
 public static bool SetChecked(ToggleButton tb,bool? value){
  if(tb.IsChecked==value)return false;
  tb.IsChecked=value;
  return true;
 }
 public static bool SetHitTestAndFocus(UIElement el,bool interactive){
  bool changed=false;
  if(el.IsHitTestVisible!=interactive){el.IsHitTestVisible=interactive;changed=true;}
  if(el.Focusable!=interactive){el.Focusable=interactive;changed=true;}
  return changed;
 }
 public static bool SetTag(FrameworkElement fe,object? value){
  if(Equals(fe.Tag,value))return false;
  fe.Tag=value;
  return true;
 }

 public static void WriteTextAtomic(string path,string content){
  var tmp=path+".tmp."+Environment.ProcessId+"."+Thread.CurrentThread.ManagedThreadId;
  File.WriteAllText(tmp,content);
  try{
   File.Move(tmp,path,overwrite:true);
  }catch{
   try{File.WriteAllText(path,content);}catch{}
   try{if(File.Exists(tmp))File.Delete(tmp);}catch{}
  }
 }

 sealed class CoalescedFileWriter {
  readonly object gate=new();
  string? pending;
  bool draining;
  public void Enqueue(string path,string content){
   bool start=false;
   lock(gate){
    pending=content;
    if(!draining){draining=true;start=true;}
   }
   if(!start)return;
   _=Task.Run(()=>{
    while(true){
     string? next;
     lock(gate){
      next=pending;
      pending=null;
      if(next==null){draining=false;return;}
     }
     try{WriteTextAtomic(path,next);}catch{}
    }
   });
  }
  public bool IsBusy{get{lock(gate)return draining||pending!=null;}}
 }
 static readonly ConcurrentDictionary<string,CoalescedFileWriter> asyncWriters=new(StringComparer.OrdinalIgnoreCase);

 public static void WriteTextAtomicAsync(string path,string content){
  var full=Path.GetFullPath(path);
  asyncWriters.GetOrAdd(full,_=>new CoalescedFileWriter()).Enqueue(full,content);
 }

 internal static void WaitForPendingAsyncWrite(string path,int timeoutMs=5000){
  var full=Path.GetFullPath(path);
  if(!asyncWriters.TryGetValue(full,out var w))return;
  var deadline=Environment.TickCount64+timeoutMs;
  while(w.IsBusy&&Environment.TickCount64<deadline)Thread.Sleep(5);
 }

 public static bool ApplyBelowNormalPriority(Process? proc){
  if(proc==null)return false;
  try{
   if(proc.HasExited)return false;
   if(proc.PriorityClass!=ProcessPriorityClass.BelowNormal)proc.PriorityClass=ProcessPriorityClass.BelowNormal;
   return proc.PriorityClass==ProcessPriorityClass.BelowNormal;
  }catch{
   return false;
  }
 }

 public sealed class ProbeSampleCoalescer:IDisposable {
  readonly object gate=new();
  readonly Queue<JsonDocument> priorityQueue=new();
  JsonDocument? latestSample;
  bool disposed;
  int coalescedDrops;
  public int CoalescedDrops{get{lock(gate)return coalescedDrops;}}

  public bool Enqueue(JsonDocument doc,bool urgent){
   lock(gate){
    if(disposed){doc.Dispose();return false;}
    if(urgent){
     priorityQueue.Enqueue(doc);
     return true;
    }
    if(latestSample!=null){
     latestSample.Dispose();
     coalescedDrops++;
    }
    latestSample=doc;
    return true;
   }
  }

  public JsonDocument? TryDequeue()=>TryDequeue(out _);

  public JsonDocument? TryDequeue(out bool wasUrgent){
   lock(gate){
    if(priorityQueue.Count>0){wasUrgent=true;return priorityQueue.Dequeue();}
    if(latestSample!=null){wasUrgent=false;var d=latestSample;latestSample=null;return d;}
    wasUrgent=false;
    return null;
   }
  }

  public void Dispose(){
   lock(gate){
    disposed=true;
    while(priorityQueue.Count>0)priorityQueue.Dequeue().Dispose();
    latestSample?.Dispose();
    latestSample=null;
   }
  }
 }

 public static bool ShouldRunSteadySampleTick(bool urgent,long nowMs,ref long lastTickMs,long minIntervalMs=60){
  if(urgent||lastTickMs==0||nowMs-lastTickMs>=minIntervalMs){
   lastTickMs=nowMs;
   return true;
  }
  return false;
 }

 public static string StripDistanceSuffix(string? text){
  if(string.IsNullOrEmpty(text))return "";
  int idx=text.LastIndexOf(" · 距目的地 ",StringComparison.Ordinal);
  if(idx>=0)return text[..idx];
  idx=text.LastIndexOf(" · ",StringComparison.Ordinal);
  if(idx>=0&&text.EndsWith(" m",StringComparison.Ordinal)){
   var span=text.AsSpan(idx+3,text.Length-idx-5);
   if(span.Length>0){
    bool numeric=true;
    for(int i=0;i<span.Length;i++){char c=span[i];if(!((c>='0'&&c<='9')||c=='.')){numeric=false;break;}}
    if(numeric)return text[..idx];
   }
  }
  return text;
 }

 public static bool ShouldCommitThrottledNavStatus(string? nextText,string? currentText,long nowMs,ref long lastCommitMs,long distanceThrottleMs=500){
  var next=nextText??"";
  var cur=currentText??"";
  if(string.Equals(next,cur,StringComparison.Ordinal))return false;
  var nextBase=StripDistanceSuffix(next);
  var curBase=StripDistanceSuffix(cur);
  if(!string.Equals(nextBase,curBase,StringComparison.Ordinal)||lastCommitMs==0||nowMs-lastCommitMs>=distanceThrottleMs){
   lastCommitMs=nowMs;
   return true;
  }
  return false;
 }

 public static void Tests(){
  // 1. Change-guarded UI mutation tests (no-op suppression + zero double-flip)
  int textWrites=0;
  var tb=new TextBlock{Text="initial"};
  if(SetText(tb,"initial"))throw new Exception("SetText mutated on identical string");
  if(!SetText(tb,"updated"))throw new Exception("SetText failed on changed string");
  textWrites++;
  if(SetText(tb,"updated"))throw new Exception("SetText mutated second time on identical string");
  if(tb.Text!="updated"||textWrites!=1)throw new Exception("SetText state mismatch");

  var cc=new Button{Content="A"};
  if(SetContent(cc,"A"))throw new Exception("SetContent mutated on identical content");
  if(!SetContent(cc,"B")||!Equals(cc.Content,"B"))throw new Exception("SetContent failed on change");
  if(SetToolTip(cc,null))throw new Exception("SetToolTip mutated on identical null");
  if(!SetToolTip(cc,"tip"))throw new Exception("SetToolTip failed on change");
  if(SetToolTip(cc,"tip"))throw new Exception("SetToolTip mutated on identical string");
  if(SetVisibility(cc,Visibility.Visible))throw new Exception("SetVisibility mutated on identical Visible");
  if(!SetVisibility(cc,Visibility.Collapsed)||cc.Visibility!=Visibility.Collapsed)throw new Exception("SetVisibility failed");
  if(SetEnabled(cc,true))throw new Exception("SetEnabled mutated on identical true");
  if(!SetEnabled(cc,false)||cc.IsEnabled)throw new Exception("SetEnabled failed");
  if(!SetHitTestAndFocus(cc,false)||cc.IsHitTestVisible||cc.Focusable)throw new Exception("SetHitTestAndFocus failed");
  if(SetHitTestAndFocus(cc,false))throw new Exception("SetHitTestAndFocus mutated on identical state");
  if(!SetTag(cc,"tag1")||!Equals(cc.Tag,"tag1"))throw new Exception("SetTag failed");
  if(SetTag(cc,"tag1"))throw new Exception("SetTag mutated on identical tag");

  // 2. Verify FixedMode state.Text never double-flips on unchanged tick
  var fixedState=new TextBlock{Text="NG+2 · Active · Auto-Advancing"};
  if(SetText(fixedState,"NG+2 · Active · Auto-Advancing"))throw new Exception("FixedMode state.Text double-flipped on identical sample");

  // 3. ProbeSampleCoalescer: normal samples coalesce to latest; urgent (attachment / death) preserved in order
  using(var coal=new ProbeSampleCoalescer()){
   coal.Enqueue(JsonDocument.Parse("{\"type\":\"attachment\",\"id\":1}"),urgent:true);
   coal.Enqueue(JsonDocument.Parse("{\"type\":\"sample\",\"seq\":1,\"hp\":2000}"),urgent:false);
   coal.Enqueue(JsonDocument.Parse("{\"type\":\"sample\",\"seq\":2,\"hp\":2000}"),urgent:false);
   coal.Enqueue(JsonDocument.Parse("{\"type\":\"sample\",\"seq\":3,\"hp\":0}"),urgent:true);
   coal.Enqueue(JsonDocument.Parse("{\"type\":\"sample\",\"seq\":4,\"hp\":2000}"),urgent:false);
   if(coal.CoalescedDrops!=2)throw new Exception("Expected exactly 2 coalesced sample drops (seq 1 & 2 superseded by seq 4), got "+coal.CoalescedDrops);
   using var d0=coal.TryDequeue()??throw new Exception("Missing urgent attachment");
   using var d1=coal.TryDequeue()??throw new Exception("Missing urgent death sample");
   using var d2=coal.TryDequeue()??throw new Exception("Missing latest coalesced sample");
   if(d0.RootElement.GetProperty("type").GetString()!="attachment")throw new Exception("Attachment not delivered first");
   if(d1.RootElement.GetProperty("hp").GetInt32()!=0)throw new Exception("Urgent death sample not preserved");
   if(d2.RootElement.GetProperty("seq").GetInt32()!=4)throw new Exception("Latest sample seq mismatch: "+d2.RootElement.GetProperty("seq").GetInt32());
   if(coal.TryDequeue()!=null)throw new Exception("Coalescer queue not empty");
  }

  // 4. Atomic file write helper
  var tmpPath=Path.Combine(Path.GetTempPath(),"hud-perf-atomic-"+Guid.NewGuid().ToString("N")+".json");
  try{
   WriteTextAtomic(tmpPath,"{\"ok\":true}");
   if(File.ReadAllText(tmpPath)!="{\"ok\":true}")throw new Exception("Atomic write content mismatch");
   for(int i=0;i<50;i++)WriteTextAtomicAsync(tmpPath,$"{{\"seq\":{i}}}");
   WaitForPendingAsyncWrite(tmpPath);
   if(File.ReadAllText(tmpPath)!="{\"seq\":49}")throw new Exception("Coalesced WriteTextAtomicAsync lost final payload: "+File.ReadAllText(tmpPath));
  }finally{
   try{if(File.Exists(tmpPath))File.Delete(tmpPath);}catch{}
  }

  // 5. GuideMapOverlay adaptive polling & no-op redraw suppression checks
  if(GuideMapOverlay.AdaptivePollIntervalMs(hasView:false)!=200)throw new Exception("Map overlay closed poll interval must be 200ms");
  if(GuideMapOverlay.AdaptivePollIntervalMs(hasView:true)!=33)throw new Exception("Map overlay open poll interval must be 33ms");
  var vA=new MapView(100,200,2,100,200,0,0,0,10496,10496);
  var vB=vA with{panX=101};
  if(GuideMapOverlay.ShouldRedraw(vA,vA,0,0,1920,1080,0,0,1920,1080,5,5,wasVisible:true))throw new Exception("Map overlay redrew on identical view/rect/version");
  if(!GuideMapOverlay.ShouldRedraw(vA,vB,0,0,1920,1080,0,0,1920,1080,5,5,wasVisible:true))throw new Exception("Map overlay skipped redraw on pan change");
  if(!GuideMapOverlay.ShouldRedraw(vA,vA,0,0,1920,1080,0,0,1920,1080,5,6,wasVisible:true))throw new Exception("Map overlay skipped redraw on targets version change");
  if(!GuideMapOverlay.ShouldRedraw(vA,vA,0,0,1920,1080,0,0,1920,1080,5,5,wasVisible:false))throw new Exception("Map overlay skipped redraw when becoming visible");

  // 6. OfflineNavigator status-write dedup check
  string lastKey="";
  if(!OfflineNavigator.ShouldWriteStatusPayload(ref lastKey,"goalA|ready|hash1"))throw new Exception("Initial status write suppressed");
  if(OfflineNavigator.ShouldWriteStatusPayload(ref lastKey,"goalA|ready|hash1"))throw new Exception("Duplicate status write not suppressed");
  if(!OfflineNavigator.ShouldWriteStatusPayload(ref lastKey,"goalA|ready|hash2"))throw new Exception("Changed status write suppressed");

  // 7. ApplyBelowNormalPriority safety on null
  if(ApplyBelowNormalPriority(null))throw new Exception("ApplyBelowNormalPriority(null) should return false");

  // 8. Steady-state 16.6Hz sample tick throttle & immediate urgent passthrough
  long lastTick=0;
  if(!ShouldRunSteadySampleTick(false,1000,ref lastTick,60))throw new Exception("Initial steady tick blocked");
  if(ShouldRunSteadySampleTick(false,1030,ref lastTick,60))throw new Exception("Steady tick fired before 60ms interval");
  if(!ShouldRunSteadySampleTick(true,1035,ref lastTick,60))throw new Exception("Urgent tick blocked during cooldown");
  if(ShouldRunSteadySampleTick(false,1080,ref lastTick,60))throw new Exception("Steady tick fired 45ms after urgent");
  if(!ShouldRunSteadySampleTick(false,1095,ref lastTick,60))throw new Exception("Steady tick did not fire after 60ms");

  // 9. Distance-only nav status throttling (prevents 15-20Hz UpdateLayeredWindow DWM redraws while walking)
  long lastNav=0;
  if(!ShouldCommitThrottledNavStatus("导航 [ERNav]：路线已生成 · 距目的地 74 米","",1000,ref lastNav,500))throw new Exception("Initial nav status blocked");
  if(ShouldCommitThrottledNavStatus("导航 [ERNav]：路线已生成 · 距目的地 74 米","导航 [ERNav]：路线已生成 · 距目的地 74 米",1600,ref lastNav,500))throw new Exception("Identical nav status committed");
  if(ShouldCommitThrottledNavStatus("导航 [ERNav]：路线已生成 · 距目的地 73 米","导航 [ERNav]：路线已生成 · 距目的地 74 米",1200,ref lastNav,500))throw new Exception("Distance-only change committed before 500ms");
  if(!ShouldCommitThrottledNavStatus("导航 [ERNav]：路线已生成 · 距目的地 72 米","导航 [ERNav]：路线已生成 · 距目的地 74 米",1500,ref lastNav,500))throw new Exception("Distance-only change did not commit at 500ms");
  if(!ShouldCommitThrottledNavStatus("导航：需先完成接驳 · 传送赐福","导航 [ERNav]：路线已生成 · 距目的地 72 米",1550,ref lastNav,500))throw new Exception("Prefix/state change was throttled");
  if(ShouldCommitThrottledNavStatus("Nav [ERNav]: Route ready · 73 m","Nav [ERNav]: Route ready · 74 m",1700,ref lastNav,500))throw new Exception("EN distance-only change committed before 500ms");

  Console.WriteLine("15 HUD UI perf, coalescing, 16Hz throttle, nav-distance throttle, adaptive map overlay & status dedup checks passed");
 }
}

// Per-tick O(1) cache for System.Text.Json snapshot "flags" / "geometry" objects.
// Eliminates O(N^2) linear UTF-8 scans over 3,494+ live flag keys during TickFixedGuide.
internal static class SampleFlags {
 internal sealed class Cache {
  public readonly Dictionary<string,bool?> Flags=new(StringComparer.Ordinal);
  public readonly Dictionary<string,bool?> Geometry=new(StringComparer.Ordinal);
  public Cache(JsonElement sample){
   if(sample.ValueKind!=JsonValueKind.Object)return;
   if(sample.TryGetProperty("flags",out var fl)&&fl.ValueKind==JsonValueKind.Object){
    foreach(var prop in fl.EnumerateObject()){
     Flags[prop.Name]=prop.Value.ValueKind==JsonValueKind.True?true:prop.Value.ValueKind==JsonValueKind.False?false:null;
    }
   }
   if(sample.TryGetProperty("geometry",out var geo)&&geo.ValueKind==JsonValueKind.Object){
    foreach(var prop in geo.EnumerateObject()){
     Geometry[prop.Name]=prop.Value.ValueKind==JsonValueKind.True?true:prop.Value.ValueKind==JsonValueKind.False?false:null;
    }
   }
  }
 }
 [ThreadStatic] static Cache? current;
 public readonly struct Scope:IDisposable {
  readonly Cache? prev;
  internal Scope(Cache next){prev=current;current=next;}
  public void Dispose(){current=prev;}
 }
 public static Scope BeginScope(JsonElement sample)=>new(new Cache(sample));
 public static Dictionary<string,bool?>? CurrentFlags=>current?.Flags;
 public static bool TryGetFlagBool(JsonElement sample,string id,out bool value){
  if(current!=null){
   if(current.Flags.TryGetValue(id,out var cv)&&cv.HasValue){value=cv.Value;return true;}
   value=false;return false;
  }
  if(sample.ValueKind==JsonValueKind.Object&&sample.TryGetProperty("flags",out var f)&&f.ValueKind==JsonValueKind.Object&&f.TryGetProperty(id,out var v)&&v.ValueKind is JsonValueKind.True or JsonValueKind.False){
   value=v.GetBoolean();return true;
  }
  value=false;return false;
 }
 public static bool? GetFlag(JsonElement sample,string id){
  if(current!=null)return current.Flags.TryGetValue(id,out var cv)?cv:null;
  if(sample.ValueKind==JsonValueKind.Object&&sample.TryGetProperty("flags",out var f)&&f.ValueKind==JsonValueKind.Object&&f.TryGetProperty(id,out var v))
   return v.ValueKind==JsonValueKind.True?true:v.ValueKind==JsonValueKind.False?false:null;
  return null;
 }
 public static bool TryGetGeometryBool(JsonElement sample,string id,out bool value){
  if(current!=null){
   if(current.Geometry.TryGetValue(id,out var cv)&&cv.HasValue){value=cv.Value;return true;}
   value=false;return false;
  }
  if(sample.ValueKind==JsonValueKind.Object&&sample.TryGetProperty("geometry",out var g)&&g.ValueKind==JsonValueKind.Object&&g.TryGetProperty(id,out var v)&&v.ValueKind is JsonValueKind.True or JsonValueKind.False){
   value=v.GetBoolean();return true;
  }
  value=false;return false;
 }
 public static bool? GetGeometry(JsonElement sample,string id){
  if(current!=null)return current.Geometry.TryGetValue(id,out var cv)?cv:null;
  if(sample.ValueKind==JsonValueKind.Object&&sample.TryGetProperty("geometry",out var g)&&g.ValueKind==JsonValueKind.Object&&g.TryGetProperty(id,out var v))
   return v.ValueKind==JsonValueKind.True?true:v.ValueKind==JsonValueKind.False?false:null;
  return null;
 }
 public static bool? GetFlagOrGeometry(JsonElement sample,string id)=>
  id.StartsWith("geo|",StringComparison.Ordinal)?GetGeometry(sample,id[4..]):GetFlag(sample,id);
}
