using System.Diagnostics;
using System.Text.Json;
namespace EldenSaveHotkeys;
sealed class Controller {
 public static string Guide=>Path.GetFullPath(Path.Combine(Program.Root,"../elden-guide-lab"));
 public static string SavePath=>Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),"EldenRing/YOUR_STEAM64_ID/ER0000.sl2");
 readonly Store store=new(Path.Combine(Program.Root,"snapshots"),SavePath,Guide);
 readonly Action<string> notify;
 public Controller(Action<string> notify){this.notify=notify;}
 public static void Log(string kind,object detail)=>File.AppendAllText(Path.Combine(Program.Root,"operations.jsonl"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,kind,detail})+Environment.NewLine);
 static async Task Wait(Func<bool> condition,int seconds,string error){var until=DateTime.UtcNow.AddSeconds(seconds);while(DateTime.UtcNow<until){if(condition())return;await Task.Delay(200);}throw new Exception(error);}
 async Task<byte[]> Settled(Game g,DateTime? newerThan=null,bool title=false){
  var last=DateTime.MinValue;var stable=0;byte[]? result=null;
  await Wait(()=>{try{var s=g.Inspect();var stamp=File.GetLastWriteTimeUtc(SavePath);
   if((title?s.loaded:s.saveRequested)||s.saveState!=0||(newerThan.HasValue&&stamp<=newerThan.Value)){stable=0;return false;}
   stable=stamp==last?stable+1:0;last=stamp;if(stable<7)return false;
   var bytes=Store.ReadSave(SavePath);if(File.GetLastWriteTimeUtc(SavePath)!=stamp){stable=0;return false;}result=bytes;return true;
  }catch(IOException){stable=0;return false;}},30,"未确认原生保存完成，没有覆盖F5快照。");return result!;
 }
 async Task<Dictionary<string,byte[]>> GuideSnapshot(){
  for(var i=0;i<10;i++){try{var a=store.ReadGuide();await Task.Delay(150);var b=store.ReadGuide();if(a.Count==b.Count&&a.All(p=>b.TryGetValue(p.Key,out var value)&&Store.Hash(p.Value)==Store.Hash(value)))return a;}catch(IOException){}catch(JsonException){}await Task.Delay(100);}
  throw new Exception("攻略状态仍在更新，请稍后重按F5；已有快照保留。");
 }
 public async Task Save(){
  using var g=new Game(true);var s=g.Inspect();var stamp=File.GetLastWriteTimeUtc(SavePath);
  notify("F5：请求游戏保存…");Log("save_requested",s);g.Save();
  var data=await Settled(g,stamp);RequireSameCharacter(s,g.Inspect());var guide=await GuideSnapshot();RequireSameCharacter(s,g.Inspect());var snap=store.Create(data,s.slot,true,guide);
  Log("save_completed",snap);notify("F5 已保存 · "+snap.at.ToLocalTime().ToString("HH:mm:ss"));
 }
 public async Task SaveAutomatic(AutoSample expected,AutoReason[] reasons){
  reasons=reasons.Select(ReasonNames.Resolve).ToArray();
  using var g=new Game(true);var before=g.Inspect();
  if(before.pid!=expected.pid||before.slot!=expected.slot||!before.loaded||before.hp<=0)throw new Exception("Automatic save context changed");
  var stamp=File.GetLastWriteTimeUtc(SavePath);g.Save();var data=await Settled(g,stamp);var after=g.Inspect();
  if(after.pid!=before.pid||after.slot!=before.slot||!after.loaded||after.hp<=0)throw new Exception("角色切换或死亡，本次未生成自动快照");
  var guide=await GuideSnapshot();RequireSameCharacter(before,g.Inspect());var automatic=new Store(Path.Combine(Program.Root,"auto-snapshots","slot-"+before.slot),SavePath,Guide,true);
  var snapshot=automatic.Create(data,before.slot,true,guide);Store.WriteDurable(Path.Combine(automatic.Folder(snapshot.id),"trigger.json"),JsonSerializer.SerializeToUtf8Bytes(new{reasons,character=AutoArchive.SafeCharacter(data,before.slot),observedPid=before.pid,slot=before.slot}));
  Log("automatic_save_completed",new{snapshot,reasons,folder=automatic.Folder(snapshot.id)});
  try{var removed=AutoRetention.Prune(Path.Combine(Program.Root,"auto-snapshots"));if(removed>0)Log("automatic_retention",new{limit=AutoRetention.Limit,removed});}catch(Exception e){Log("automatic_retention_deferred",new{error=e.Message});}
 }
 // v0.2.37 (ticket 20261225-215720-0e3f8b42): auto-save triggered once per completed HUD guide step instead of noisy kill/pickup polling.
 public async Task SaveGuideStep(int expectedSlot,AutoReason[] reasons){
  if(expectedSlot<0||reasons.Length==0)throw new Exception("无效的步骤存档请求");
  using var g=new Game(true);var before=g.Inspect();
  if(!before.loaded||before.hp<=0||before.slot!=expectedSlot)throw new Exception("角色未加载、已死亡或槽位已切换，本次未生成步骤快照");
  var stamp=File.GetLastWriteTimeUtc(SavePath);g.Save();var data=await Settled(g,stamp);var after=g.Inspect();
  if(after.pid!=before.pid||after.slot!=before.slot||!after.loaded||after.hp<=0)throw new Exception("角色切换或死亡，本次未生成步骤快照");
  var guide=await GuideSnapshot();RequireSameCharacter(before,g.Inspect());var automatic=new Store(Path.Combine(Program.Root,"auto-snapshots","slot-"+before.slot),SavePath,Guide,true);
  var snapshot=automatic.Create(data,before.slot,true,guide);
  Store.WriteDurable(Path.Combine(automatic.Folder(snapshot.id),"trigger.json"),JsonSerializer.SerializeToUtf8Bytes(new{kind="guide_step",reasons,character=AutoArchive.SafeCharacter(data,before.slot),observedPid=before.pid,slot=before.slot}));
  Log("guide_step_save_completed",new{snapshot,reasons,folder=automatic.Folder(snapshot.id)});
  try{var removed=AutoRetention.Prune(Path.Combine(Program.Root,"auto-snapshots"));if(removed>0)Log("automatic_retention",new{limit=AutoRetention.Limit,removed});}catch(Exception e){Log("automatic_retention_deferred",new{error=e.Message});}
 }
 // Claude 2026-10-20 (Xiannan): F11 window "save current character with a note" for test reloads. Same native save path as the
 // automatic snapshot; stored in auto-snapshots/slot-N with trigger.json {kind:"user_note",note}; restored like any automatic snapshot.
 public const int NoteLimit=200;
 public async Task<Snapshot> SaveNoted(string note){
  note=(note??"").Trim();if(note.Length==0)throw new Exception("请输入备注。");if(note.Length>NoteLimit)throw new Exception($"备注最多 {NoteLimit} 字。");
  using var g=new Game(true);var before=g.Inspect();
  if(!before.loaded||before.hp<=0||before.slot<0)throw new Exception("没有已加载的角色（或角色已死亡），未保存。");
  notify("备注存档：请求游戏保存…");Log("noted_save_requested",new{before.pid,before.slot,note});
  var stamp=File.GetLastWriteTimeUtc(SavePath);g.Save();var data=await Settled(g,stamp);var after=g.Inspect();
  if(after.pid!=before.pid||after.slot!=before.slot||!after.loaded||after.hp<=0)throw new Exception("角色切换或死亡，本次未生成备注存档。");
  var guide=await GuideSnapshot();RequireSameCharacter(before,g.Inspect());var noted=new Store(Path.Combine(Program.Root,"auto-snapshots","slot-"+before.slot),SavePath,Guide,true);
  var snapshot=noted.Create(data,before.slot,false,guide);
  Store.WriteDurable(Path.Combine(noted.Folder(snapshot.id),"trigger.json"),JsonSerializer.SerializeToUtf8Bytes(new{kind="user_note",note,reasons=Array.Empty<AutoReason>(),character=AutoArchive.SafeCharacter(data,before.slot),observedPid=before.pid,slot=before.slot}));
  Log("noted_save_completed",new{snapshot,note,folder=noted.Folder(snapshot.id)});notify("备注存档已保存 · "+snapshot.at.ToLocalTime().ToString("HH:mm:ss"));
  return snapshot;
 }
 // Claude 2026-10-21 (Xiannan): feedback tickets carry the character at submit time; acceptance loads it back.
 public async Task<Snapshot> SaveFeedback(string id){
  var folder=FeedbackSaves.Folder(id);if(!Directory.Exists(folder))throw new Exception("反馈文件夹不存在，未附加存档。");
  using var g=new Game(true);var before=g.Inspect();
  if(!before.loaded||before.hp<=0||before.slot<0)throw new Exception("没有已加载的角色（或角色已死亡），反馈未附加存档。");
  Log("feedback_save_requested",new{id,before.pid,before.slot});
  var stamp=File.GetLastWriteTimeUtc(SavePath);g.Save();var data=await Settled(g,stamp);var after=g.Inspect();
  if(after.pid!=before.pid||after.slot!=before.slot||!after.loaded||after.hp<=0)throw new Exception("角色切换或死亡，反馈未附加存档。");
  var guide=await GuideSnapshot();RequireSameCharacter(before,g.Inspect());var target=FeedbackSaves.OpenStore();var snapshot=target.Create(data,before.slot,false,guide);var character=AutoArchive.SafeCharacter(data,before.slot);
  Store.WriteDurable(Path.Combine(target.Folder(snapshot.id),"feedback.json"),JsonSerializer.SerializeToUtf8Bytes(new{feedbackId=id,character,slot=before.slot}));
  FeedbackSaves.WriteStatus(id,"character-save.json",new{state="saved",at=snapshot.at,snapshotId=snapshot.id,slot=before.slot,character,sha256=snapshot.sha256,store="elden-save-hotkeys/feedback-snapshots"});
  Log("feedback_save_completed",new{id,snapshot,character});notify("反馈已附带角色存档 · "+character);return snapshot;
 }
 public async Task RestoreFeedback(string id){
  var target=FeedbackSaves.OpenStore();var snapshot=FeedbackSaves.Read(id);target.Validate(snapshot);
  Game.State current;using(var g=new Game(true))current=g.Inspect();
  string? noted=null;
  // Keep the character being played: a noted F11 snapshot, findable by its note, before going to the title screen.
  if(current.loaded){if(current.hp<=0)throw new Exception("角色死亡中，未保存当前角色，也未载入反馈角色；复活后再试。");noted=(await SaveNoted($"验收反馈 {id} 前自动保存的当前角色")).id;}
  FeedbackSaves.WriteStatus(id,"character-restore.json",new{state="loading",at=DateTimeOffset.UtcNow,notedSnapshot=noted,currentSaved=noted!=null});
  await RestoreFrom(target,snapshot,"反馈角色");
  FeedbackSaves.WriteStatus(id,"character-restore.json",new{state="loaded",at=DateTimeOffset.UtcNow,notedSnapshot=noted,currentSaved=noted!=null,snapshot=snapshot.id});
 }
 public Task Restore(){using var g=new Game();var state=g.Inspect();return RestoreFrom(store,store.Latest(state.loaded?state.slot:null),"F9 / F5 单角色快照");}
 public Task RestoreAutomatic(AutoEntry entry)=>RestoreFrom(entry.Store,entry.Snapshot,"自动快照");
 async Task RestoreFrom(Store source,Snapshot snapshot,string label){
  var targetCharacter=source.Validate(snapshot);SingleCharacterSave.Merge(Store.ReadSave(SavePath),targetCharacter);using var g=new Game(true);var start=g.Inspect();var resumeGuide=false;var restored=false;var stage="stop_guide";
  try{
   GuideProcesses.Stop(ref resumeGuide);
   stage="return_to_title";
   notify(label+"：准备加载 "+snapshot.at.ToLocalTime().ToString("HH:mm:ss")+"，返回标题…");Log("restore_started",new{snapshot.id,snapshot.sha256,path=source.Folder(snapshot.id),pid=start.pid});
   if(start.loaded)g.Title();
   var titleSamples=0;var logged=DateTime.MinValue;await Wait(()=>{var s=g.Inspect();if((DateTime.UtcNow-logged).TotalSeconds>=2){Log("waiting_for_title",s);logged=DateTime.UtcNow;}titleSamples=TitleReady(s)?titleSamples+1:0;return titleSamples>=10;},45,"未确认已返回标题，未替换存档。");
   _=await Settled(g,title:true);
   Log("single_character_restore_prepared",new{snapshot.id,slot=snapshot.slot,character=targetCharacter.Name,scope="target_character_only"});
   // Hold a deny-write handle to confirm no game writer is active before atomic replacement.
   using(var lease=new FileStream(SavePath,FileMode.Open,FileAccess.Read,FileShare.Read)){
    var check=g.Inspect();if(!TitleReady(check))throw new Exception("游戏离开标题或开始保存，停止恢复。");
   }
   stage="replace_snapshot";notify(label+"：仅恢复目标角色与其攻略进度…");var receipt=source.Restore(snapshot,()=>TitleReady(g.Inspect()));restored=true;
   Log("snapshot_file_restored",new{snapshot.id,slot=snapshot.slot,expected=receipt.expectedFullSha256,actual=Store.Hash(Store.ReadSave(SavePath)),receipt.transactionFolder,receipt.preservedOtherSlots,receipt.preservedGlobalSha256,savePath=SavePath});
   // Ensure the title screen did not immediately overwrite the restored file.
   await Task.Delay(700);if(Store.Hash(Store.ReadSave(SavePath))!=receipt.expectedFullSha256)throw new Exception("标题界面重新写入了存档，已停止自动加载；恢复前备份已保留。");
   stage="resume_character";var automaticContinue=ShouldAutoContinue(start,snapshot.slot);notify(automaticContinue?label+"：请切回游戏，通过标题提示后继续…":$"已仅恢复 {targetCharacter.Name}（槽 {snapshot.slot+1}）。请在标题的载入游戏中选择这个角色；不会替你盲按继续。");
   var deadline=DateTime.UtcNow.AddSeconds(90);var nextInput=DateTime.UtcNow.AddSeconds(1);var presses=0;var loadedSamples=0;
   while(DateTime.UtcNow<deadline){
    var s=g.Inspect();
    if(s.loaded){if(s.slot!=snapshot.slot)throw new Exception("加载的角色槽不匹配，未标记恢复成功。");if(++loadedSamples>=5)break;}
    else{loadedSamples=0;if(automaticContinue&&presses<6&&DateTime.UtcNow>=nextInput){if(await TitleNavigation.Confirm(g)){presses++;Log("title_confirm",new{presses,snapshot.slot});}nextInput=DateTime.UtcNow.AddSeconds(3);}}
    await Task.Delay(200);
   }
   if(loadedSamples<5)throw new Exception($"目标角色数据与攻略已恢复，但尚未确认载入。请在标题选择 {targetCharacter.Name}（槽 {snapshot.slot+1}）；其他角色未回退。");
   Log("restore_completed",new{snapshot.id,pid=g.Process.Id,slot=snapshot.slot,restarted=false});notify(label+" 已加载");
  }catch(Exception e){Log("restore_failed",new{error=e.Message,exception=e.GetType().Name,stage,fileRestored=restored});throw;}
  finally{if(resumeGuide&&!GuideProcesses.Start())notify("存档已载入，但向导没能自动重新打开，请手动打开向导。");}
 }
 internal static bool ShouldAutoContinue(Game.State before,int targetSlot)=>before.loaded&&before.slot==targetSlot;
 static void RequireSameCharacter(Game.State before,Game.State after){if(before.pid!=after.pid||before.slot!=after.slot||!after.loaded||after.hp<=0)throw new Exception("保存期间角色切换或死亡，未更新角色快照。");}
 internal static bool TitleReady(Game.State s)=>!s.loaded&&s.saveState==0&&s.requestedSlot==-1;
 public static void Tests(){
  var title=new Game.State(1,0,-1,0,true,false,false,false,0);
  if(!TitleReady(title))throw new Exception("Sticky save-request title rejected");
  if(TitleReady(title with{loaded=true})||TitleReady(title with{saveState=1})||TitleReady(title with{requestedSlot=0}))throw new Exception("Unsafe title state accepted");
 }
}

