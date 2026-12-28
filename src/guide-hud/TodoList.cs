using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace GuideTestHud;
sealed record TodoEntry(string Id,string Text,bool Done,string CompletionSource,string? StepId=null);
sealed class TodoList {
 readonly string? baseFile;string? file;int? slotInUse;readonly Dictionary<int,List<TodoEntry>> memory=new();
 public List<TodoEntry> Items{get;private set;}=new();
 public TodoEntry? Current=>Items.LastOrDefault();
 public int Version{get;private set;}
 public TodoList(string? file){baseFile=file;this.file=file;Load();}
 void Load(){Items=new();if(file!=null&&File.Exists(file))try{Items=JsonSerializer.Deserialize<List<TodoEntry>>(File.ReadAllText(file))??new();}catch{}}
 // Claude 2026-10-27 (feedback 20261027-191251 '为何我切换角色，显示的已完成仍然是旧角色的'): the history is kept per save slot. The
 // shared todo-progress.json mixed every character's completions, so after a switch the ✓ rows showed the previous character's.
 // A slot's history lives in todo-progress-slot<N>.json; the old shared file is left untouched (not migrated: its owner is unknown).
 public static string SlotFile(string baseFile,int slot)=>Path.Combine(Path.GetDirectoryName(baseFile)??"",Path.GetFileNameWithoutExtension(baseFile)+"-slot"+slot+Path.GetExtension(baseFile));
 public void UseSlot(int slot){
  if(slotInUse==slot)return;
  if(slotInUse is int prior&&baseFile==null)memory[prior]=Items;
  slotInUse=slot;
  if(baseFile!=null){file=SlotFile(baseFile,slot);Load();}else Items=memory.TryGetValue(slot,out var kept)?kept:new();
  Version++;
 }
 public void SetCurrent(string text,bool refinement=false,string? stepId=null){
  if(string.IsNullOrWhiteSpace(text)||(Current?.Text==text&&(stepId==null||Current?.StepId==stepId)))return;
  if(refinement&&Current is {Done:false})Items[^1]=Current with{Text=text,StepId=stepId??Current.StepId};
  else Items.Add(new(Guid.NewGuid().ToString("N"),text,false,"",stepId));
  Save();
 }
 public void Complete(string text,bool detected,bool alreadySatisfied=false){
  SetCurrent(text);if(Current==null||Current.Done)return;
  var source=detected?(alreadySatisfied?"detected_preexisting":"detected"):"user_confirmed";
  if(!detected&&text.Contains("地图碎片")&&text.Contains("宁姆格福")&&(text.Contains("（东）")||text.Contains("(东)"))&&File.Exists(Path.Combine(Hud.Root,"map-east-review.json")))source="user_confirmed_unverified";
  Items[^1]=Current with{Done=true,CompletionSource=source};Save();
 }
 public void RecordDetectedCompletion(string text,bool preexisting=false,string? stepId=null){
  var index=!string.IsNullOrWhiteSpace(stepId)
   ?Items.FindLastIndex(x=>x.StepId==stepId||(x.StepId==null&&x.Text==text&&!x.Done))
   :Items.FindLastIndex(x=>x.Text==text);
  if(index>=0&&Items[index].Done)return;
  var item=index>=0?Items[index]:new TodoEntry(Guid.NewGuid().ToString("N"),text,false,"",stepId);
  if(index>=0)Items.RemoveAt(index);
  var insert=Current is {Done:false}?Items.Count-1:Items.Count;
  Items.Insert(insert,item with{Done=true,CompletionSource=preexisting?"detected_preexisting":"detected",StepId=stepId??item.StepId});Save();
 }
 public int PruneStaleDone(Func<TodoEntry,bool> shouldRemove){
  if(Items.Count==0)return 0;
  var removed=Items.RemoveAll(x=>x.Done&&shouldRemove(x));
  if(removed>0)Save();
  return removed;
 }
 public void ResetCurrentSlot(string reason="reset"){
  if(file!=null&&File.Exists(file)&&Items.Count>0){
   try{
    var dir=Path.GetDirectoryName(file)??"";
    var stem=Path.GetFileNameWithoutExtension(file);
    var ext=Path.GetExtension(file);
    File.Copy(file,Path.Combine(dir,$"{stem}.{reason}-{DateTime.UtcNow:yyyyMMddHHmmssfff}{ext}"),true);
   }catch{}
  }
  Items=new();
  if(slotInUse is int s&&baseFile==null)memory[s]=Items;
  Save();
 }
 void Save(){Version++;if(file==null)return;var temp=file+".tmp";File.WriteAllText(temp,JsonSerializer.Serialize(Items,new JsonSerializerOptions{WriteIndented=true}));File.Move(temp,file,true);}
 public static void Tests(){
  var t=new TodoList(null);t.SetCurrent("A");t.SetCurrent("A");if(t.Items.Count!=1||t.Current!.Done)throw new Exception("Todo duplicate");
  t.Complete("A",true);t.Complete("A",true);if(t.Items.Count!=1||t.Current!.CompletionSource!="detected")throw new Exception("Todo completion");
  t.SetCurrent("B");t.SetCurrent("B refined",true);if(t.Items.Count!=2||t.Current!.Done)throw new Exception("Todo refinement");
  t.Complete("B refined",false);if(t.Current!.CompletionSource!="user_confirmed")throw new Exception("Todo evidence source");
  var parallel=new TodoList(null);parallel.SetCurrent("first");parallel.RecordDetectedCompletion("second");parallel.RecordDetectedCompletion("third");
  if(parallel.Current?.Text!="first"||!parallel.Items.Where(x=>x.Done).Select(x=>x.Text).SequenceEqual(new[]{"second","third"}))throw new Exception("Out-of-order completion replaced current or reordered history");
  parallel.RecordDetectedCompletion("first");if(parallel.Items.Where(x=>x.Done).Last().Text!="first")throw new Exception("Completion history is not chronological");
  var slots=new TodoList(null);slots.UseSlot(0);slots.SetCurrent("zero");slots.RecordDetectedCompletion("zero done");var v=slots.Version;slots.UseSlot(3);
  if(slots.Items.Count!=0||slots.Version==v)throw new Exception("Todo history leaked across save slots");
  slots.SetCurrent("three");slots.UseSlot(0);if(!slots.Items.Any(x=>x.Text=="zero done")||slots.Items.Any(x=>x.Text=="three"))throw new Exception("Todo history of a slot was lost or mixed after switching back");
  slots.ResetCurrentSlot("ng-reset");if(slots.Items.Count!=0)throw new Exception("Todo ResetCurrentSlot did not clear active slot");
  slots.UseSlot(3);if(!slots.Items.Any(x=>x.Text=="three"))throw new Exception("Todo ResetCurrentSlot touched another slot");
  // R213 (Ticket 20261206-144201-822b97ca): distinct steps sharing identical generic instruction must not collide or shadow each other
  var shared=new TodoList(null);shared.SetCurrent("按已核对的原生目标拾取或触发本项，以游戏内真实完成状态为准。",false,"liurnia.academy.14007220");
  shared.RecordDetectedCompletion("按已核对的原生目标拾取或触发本项，以游戏内真实完成状态为准。",false,"liurnia.academy.14007150");
  shared.RecordDetectedCompletion("按已核对的原生目标拾取或触发本项，以游戏内真实完成状态为准。",false,"liurnia.academy.540272");
  var sharedDone=shared.Items.Where(x=>x.Done).ToArray();
  if(sharedDone.Length!=2||sharedDone[^1].StepId!="liurnia.academy.540272")throw new Exception("Shared-instruction step completion was shadowed by earlier step");
  // Ticket 5f4dcec8: PruneStaleDone removes rolled-back / uncompleted steps after loading an earlier save on the same slot
  var rolled=new TodoList(null);rolled.UseSlot(1);
  rolled.RecordDetectedCompletion("绝路地下墓地｜墓地铃兰【２】",false,"limgrave.deathtouched.1");
  rolled.RecordDetectedCompletion("雷亚卢卡利亚魔法学院｜失色锻造石【３】",false,"liurnia.academy.14007200");
  rolled.SetCurrent("绝路地下墓地｜墓地铃兰【３】",false,"limgrave.deathtouched.2");
  var pruned=rolled.PruneStaleDone(e=>e.StepId=="liurnia.academy.14007200");
  if(pruned!=1||rolled.Items.Where(x=>x.Done).Select(x=>x.StepId).Single()!="limgrave.deathtouched.1"||rolled.Current?.StepId!="limgrave.deathtouched.2")throw new Exception("PruneStaleDone failed to remove rolled-back completion or touched active item");
  File.WriteAllText(Path.Combine(Hud.Root,"todo-tests.json"),"{\"passed\":11,\"failed\":0}");
 }
}
