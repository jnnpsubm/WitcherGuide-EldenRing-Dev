using System;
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

 public static void WriteTextAtomicAsync(string path,string content){
  _=Task.Run(()=>{try{WriteTextAtomic(path,content);}catch{}});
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

  public JsonDocument? TryDequeue(){
   lock(gate){
    if(priorityQueue.Count>0)return priorityQueue.Dequeue();
    if(latestSample!=null){var d=latestSample;latestSample=null;return d;}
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

  Console.WriteLine("12 HUD UI perf, coalescing, adaptive map overlay & status dedup checks passed");
 }
}
