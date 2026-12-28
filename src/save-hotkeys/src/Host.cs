using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text.Json;
namespace EldenSaveHotkeys;
sealed class Host:ApplicationContext {
 readonly NotifyIcon tray;readonly HotkeyWindow window;readonly System.Windows.Forms.Timer timer;
 readonly Controller controller;bool busy;bool registered;bool bindingErrorShown;
 readonly Toast toast=new();AutoArchiveForm? archive;
 void Browse(){if(archive is not {IsDisposed:false})archive=new AutoArchiveForm(RestoreAutomatic,SaveNoted);archive.Show();ShowWindow(archive.Handle,5);archive.Activate();}
 async Task RestoreAutomatic(AutoEntry entry){if(busy||sampling)throw new Exception("当前正在保存或读取状态，请稍后重试。");busy=true;autoEpoch++;try{await Task.Run(()=>controller.RestoreAutomatic(entry));}catch(Exception e){Controller.Log("selected_restore_failed",new{snapshot=entry.Snapshot.id,error=e.Message,exception=e.GetType().Name});throw;}finally{auto.Reset();busy=false;AutoStatus("selected_restore_finished");window.OnUi(DrainManual);}}
 async Task SaveNoted(string note){if(busy||sampling)throw new Exception("当前正在保存或读取状态，请稍后重试。");busy=true;autoEpoch++;try{await Task.Run(()=>controller.SaveNoted(note));}catch(Exception e){Controller.Log("noted_save_failed",new{error=e.Message,exception=e.GetType().Name});throw;}finally{auto.Reset();busy=false;AutoStatus("noted_save_finished");window.OnUi(DrainManual);}}
 internal static bool TryParseNotedRequest(string raw,out string note,out bool expired,DateTimeOffset? now=null){
  note="";expired=false;var trimmed=(raw??"").Trim();if(trimmed.Length==0)return false;
  var clock=now??DateTimeOffset.UtcNow;
  if(trimmed.StartsWith('{')){
   try{
    using var doc=JsonDocument.Parse(trimmed);var root=doc.RootElement;
    if(!root.TryGetProperty("note",out var nEl)||nEl.ValueKind!=JsonValueKind.String)return false;
    note=(nEl.GetString()??"").Trim();if(note.Length==0)return false;
    if(root.TryGetProperty("at",out var atEl)&&atEl.ValueKind==JsonValueKind.String&&DateTimeOffset.TryParse(atEl.GetString(),out var at)){
     var age=clock-at;if(age>TimeSpan.FromMinutes(2)||age<TimeSpan.FromMinutes(-5))expired=true;
    }
    return true;
   }catch{return false;}
  }
  note=trimmed;return true;
 }
 void PollNotedRequest(){
  var reqPath=Path.Combine(Program.Root,"save-noted.request");if(!File.Exists(reqPath))return;
  string raw;try{raw=File.ReadAllText(reqPath);}catch{return;}
  try{File.Delete(reqPath);}catch{return;}
  if(!TryParseNotedRequest(raw,out var note,out var expired)){Controller.Log("noted_request_invalid",new{length=raw.Length});return;}
  if(expired){Controller.Log("noted_request_expired",new{note});return;}
  if(note.Length>Controller.NoteLimit)note=note[..Controller.NoteLimit];
  _=RunNotedRequest(note);
 }
 async Task RunNotedRequest(string note){
  busy=true;autoEpoch++;
  try{await Task.Run(()=>controller.SaveNoted(note));}
  catch(Exception e){Controller.Log("noted_save_failed",new{note,error=e.Message,exception=e.GetType().Name});Show(e.Message);}
  finally{auto.Reset();busy=false;AutoStatus("noted_save_finished");window.OnUi(DrainManual);}
 }
 internal static bool TryParseStepCompleteRequest(string raw,out int slot,out AutoReason[] reasons,out bool expired,DateTimeOffset? now=null){
  slot=-1;reasons=Array.Empty<AutoReason>();expired=false;var trimmed=(raw??"").Trim();if(trimmed.Length==0||!trimmed.StartsWith('{'))return false;
  var clock=now??DateTimeOffset.UtcNow;
  try{
   using var doc=JsonDocument.Parse(trimmed);var root=doc.RootElement;
   if(root.TryGetProperty("kind",out var kd)&&kd.ValueKind==JsonValueKind.String&&kd.GetString()!="step_complete")return false;
   if(!root.TryGetProperty("slot",out var sl)||sl.ValueKind!=JsonValueKind.Number||!sl.TryGetInt32(out slot)||slot is <0 or >9)return false;
   if(!root.TryGetProperty("steps",out var arr)||arr.ValueKind!=JsonValueKind.Array)return false;
   var list=new List<AutoReason>();
   foreach(var item in arr.EnumerateArray()){
    if(item.ValueKind!=JsonValueKind.Object)continue;
    var id=item.TryGetProperty("id",out var idEl)&&idEl.ValueKind==JsonValueKind.String?(idEl.GetString()??"").Trim():"";
    var title=item.TryGetProperty("title",out var tEl)&&tEl.ValueKind==JsonValueKind.String?(tEl.GetString()??"").Trim():"";
    if(id.Length==0&&title.Length==0)continue;
    list.Add(new AutoReason("guide_step",id.Length>0?id:title,1,title.Length>0?title:id));
   }
   if(list.Count==0)return false;
   if(root.TryGetProperty("at",out var atEl)&&atEl.ValueKind==JsonValueKind.String&&DateTimeOffset.TryParse(atEl.GetString(),out var at)){
    var age=clock-at;if(age>TimeSpan.FromMinutes(2)||age<TimeSpan.FromMinutes(-5))expired=true;
   }
   reasons=list.ToArray();return true;
  }catch{return false;}
 }
 internal static (bool guideStepEnabled,bool legacyKillItemEnabled) LoadAutoSettings(string settingPath){
  bool guideStep=true,legacyKillItem=false;
  try{
   if(File.Exists(settingPath)){
    using var doc=JsonDocument.Parse(File.ReadAllText(settingPath));var r=doc.RootElement;
    if(r.TryGetProperty("guideStepEnabled",out var gs)&&gs.ValueKind is JsonValueKind.True or JsonValueKind.False)guideStep=gs.GetBoolean();
    if(r.TryGetProperty("legacyKillItemEnabled",out var lk)&&lk.ValueKind is JsonValueKind.True or JsonValueKind.False)legacyKillItem=lk.GetBoolean();
   }
  }catch{}
  return (guideStep,legacyKillItem);
 }
 DateTime nextStepSaveAt;
 void PollStepComplete(){
  var dir=FeedbackSaves.RequestDir;if(!Directory.Exists(dir))return;
  if(guideStepEnabled&&DateTime.UtcNow<nextStepSaveAt)return;
  string[] files;try{files=Directory.EnumerateFiles(dir,"step-complete-*.request").OrderBy(File.GetLastWriteTimeUtc).ToArray();}catch{return;}
  if(files.Length==0)return;
  var batchReasons=new List<AutoReason>();int targetSlot=-1;
  foreach(var fp in files){
   string raw;try{raw=File.ReadAllText(fp);}catch{continue;}
   try{File.Delete(fp);}catch{continue;}
   if(!guideStepEnabled)continue;
   if(!TryParseStepCompleteRequest(raw,out var sl,out var rs,out var exp)){Controller.Log("step_save_request_invalid",new{length=raw.Length});continue;}
   if(exp){Controller.Log("step_save_request_expired",new{slot=sl,count=rs.Length});continue;}
   if(targetSlot<0)targetSlot=sl;
   if(sl==targetSlot)batchReasons.AddRange(rs);
  }
  if(!guideStepEnabled||targetSlot<0||batchReasons.Count==0)return;
  var dedup=batchReasons.GroupBy(r=>r.identity).Select(g=>g.First()).ToArray();
  _=RunStepComplete(targetSlot,dedup);
 }
 async Task RunStepComplete(int slot,AutoReason[] reasons){
  busy=true;autoEpoch++;AutoStatus("saving_step",new{slot,reasons});
  try{await Task.Run(()=>controller.SaveGuideStep(slot,reasons));nextStepSaveAt=DateTime.UtcNow.AddSeconds(3);AutoStatus("saved_step",new{slot,reasons});}
  catch(Exception e){Controller.Log("guide_step_save_deferred",new{slot,reasons,error=e.Message});nextStepSaveAt=DateTime.UtcNow.AddSeconds(3);AutoStatus("step_deferred",e.Message);}
  finally{auto.Reset();busy=false;window.OnUi(DrainManual);}
 }
 internal static void Tests(){
  var now=new DateTimeOffset(2026,12,12,1,0,0,TimeSpan.Zero);
  if(!TryParseNotedRequest("{\"note\":\"[待验P1] deadbeef\",\"at\":\"2026-12-12T00:59:30Z\"}",out var n1,out var exp1,now)||n1!="[待验P1] deadbeef"||exp1)throw new Exception("Fresh noted request failed");
  if(!TryParseNotedRequest("{\"note\":\"[待验P1] stale\",\"at\":\"2026-12-12T00:55:00Z\"}",out var n2,out var exp2,now)||n2!="[待验P1] stale"||!exp2)throw new Exception("Stale noted request not marked expired");
  if(!TryParseNotedRequest("plain note",out var n3,out var exp3,now)||n3!="plain note"||exp3)throw new Exception("Plain text noted request failed");
  if(TryParseNotedRequest("   ",out _,out _,now)||TryParseNotedRequest("{\"note\":\"\"}",out _,out _,now))throw new Exception("Empty noted request accepted");
  // v0.2.37 (0e3f8b42): guide-step autosave request validation, default modes, and archive description.
  if(!TryParseStepCompleteRequest("{\"kind\":\"step_complete\",\"slot\":1,\"steps\":[{\"id\":\"s1\",\"title\":\"龙教堂赐福\"}],\"at\":\"2026-12-12T00:59:45Z\"}",out var s1,out var r1,out var se1,now)||s1!=1||r1.Length!=1||se1||r1[0].kind!="guide_step"||r1[0].name!="龙教堂赐福")throw new Exception("Fresh step-complete request failed");
  if(!TryParseStepCompleteRequest("{\"kind\":\"step_complete\",\"slot\":1,\"steps\":[{\"id\":\"s1\",\"title\":\"old\"}],\"at\":\"2026-12-12T00:55:00Z\"}",out _,out _,out var se2,now)||!se2)throw new Exception("Stale step-complete request not marked expired");
  if(TryParseStepCompleteRequest("{\"kind\":\"step_complete\",\"slot\":-1,\"steps\":[{\"id\":\"s1\",\"title\":\"x\"}]}",out _,out _,out _,now))throw new Exception("Negative slot step request accepted");
  if(TryParseStepCompleteRequest("{\"kind\":\"step_complete\",\"slot\":1,\"steps\":[]}",out _,out _,out _,now))throw new Exception("Empty steps request accepted");
  var desc=AutoArchive.Describe(new[]{new AutoReason("guide_step","s1",1,"龙教堂赐福"),new AutoReason("guide_step","s1",1,"龙教堂赐福")});
  if(desc!="完成步骤：龙教堂赐福")throw new Exception("Unexpected guide_step description: "+desc);
  var tmpCfg=Path.Combine(Path.GetTempPath(),"wg-autosave-cfg-"+Guid.NewGuid().ToString("N")+".json");
  try{
   File.WriteAllText(tmpCfg,"{\"enabled\":true}");
   var (gs,lk)=LoadAutoSettings(tmpCfg);
   if(!gs||lk)throw new Exception("Legacy autosave config must migrate to guideStepEnabled=true, legacyKillItemEnabled=false");
   File.WriteAllText(tmpCfg,"{\"guideStepEnabled\":false,\"legacyKillItemEnabled\":true}");
   (gs,lk)=LoadAutoSettings(tmpCfg);
   if(gs||!lk)throw new Exception("Explicit autosave settings ignored");
  }finally{try{File.Delete(tmpCfg);}catch{}}
 }
 void PollFeedback(){
  FeedbackSaves.Request? r;try{r=FeedbackSaves.Next();}catch{return;}if(r==null)return;try{File.Delete(r.path);}catch{return;}
  if(r.expired){Controller.Log("feedback_request_expired",new{r.kind,r.id,r.at});try{FeedbackSaves.WriteStatus(r.id,r.kind=="save"?"character-save.json":"character-restore.json",new{state="failed",at=DateTimeOffset.UtcNow,error="请求已过期，未执行（存档工具当时未运行？）"});}catch{}return;}
  _=RunFeedback(r.kind,r.id);
 }
 async Task RunFeedback(string kind,string id){busy=true;autoEpoch++;try{if(kind=="save")await Task.Run(()=>controller.SaveFeedback(id));else await Task.Run(()=>controller.RestoreFeedback(id));}
  catch(Exception e){Controller.Log("feedback_"+kind+"_failed",new{id,error=e.Message,exception=e.GetType().Name});Show(e.Message);try{FeedbackSaves.WriteStatus(id,kind=="save"?"character-save.json":"character-restore.json",new{state="failed",at=DateTimeOffset.UtcNow,error=e.Message});}catch{}}
  finally{auto.Reset();busy=false;AutoStatus("feedback_operation_finished");window.OnUi(DrainManual);}}
 readonly AutoMonitor auto=new();bool guideStepEnabled=true,autoEnabled=false,sampling;bool? queuedManual;DateTime nextAutoRead;int autoEpoch;int killWarnedPid,killSourceLoggedPid;DateTime? actorUnknownSince;
 void DrainManual(){if(!busy&&queuedManual is bool save){queuedManual=null;Run(save);}}
 void AutoStatus(string state,object? detail=null){try{Store.Atomic(Path.Combine(Program.Root,"autosave-status.json"),JsonSerializer.SerializeToUtf8Bytes(new{at=DateTimeOffset.UtcNow,state,enabled=guideStepEnabled||autoEnabled,guideStepEnabled,legacyKillItemEnabled=autoEnabled,busy,automaticLimit=AutoRetention.Limit,browserHotkey="F11",hotkeysRegistered=registered,detail}));}catch{}}
 public Host(){
  window=new HotkeyWindow();controller=new Controller(Show);
  tray=new NotifyIcon{Icon=System.Drawing.SystemIcons.Information,Visible=true,Text="法环存档 · F5 保存 / F9 加载 / F11 管理"};
  var menu=new ContextMenuStrip();menu.Items.Add("F5 保存 / F9 标题读档（游戏前台生效）").Enabled=false;
  menu.Items.Add("打开快照目录",null,(_,_)=>Process.Start(new ProcessStartInfo(Path.Combine(Program.Root,"snapshots")){UseShellExecute=true}));
  var settingPath=Path.Combine(Program.Root,"autosave-settings.json");
  (guideStepEnabled,autoEnabled)=LoadAutoSettings(settingPath);
  void SaveSettings()=>Store.Atomic(settingPath,JsonSerializer.SerializeToUtf8Bytes(new{enabled=guideStepEnabled||autoEnabled,guideStepEnabled,legacyKillItemEnabled=autoEnabled}));
  var stepAuto=new ToolStripMenuItem("向导完成步骤后自动保存"){Checked=guideStepEnabled,CheckOnClick=true};stepAuto.CheckedChanged+=(_,_)=>{guideStepEnabled=stepAuto.Checked;SaveSettings();AutoStatus("setting_changed");};menu.Items.Add(stepAuto);
  var automatic=new ToolStripMenuItem("（旧版）击杀／获得物品后自动保存"){Checked=autoEnabled,CheckOnClick=true};automatic.CheckedChanged+=(_,_)=>{autoEnabled=automatic.Checked;autoEpoch++;auto.Reset();SaveSettings();AutoStatus("setting_changed");};menu.Items.Add(automatic);
  menu.Items.Add("F11 自动存档管理 / 选择恢复…",null,(_,_)=>Browse());tray.DoubleClick+=(_,_)=>Browse();
  menu.Items.Add("打开自动快照目录",null,(_,_)=>{var dir=Path.Combine(Program.Root,"auto-snapshots");Directory.CreateDirectory(dir);Process.Start(new ProcessStartInfo(dir){UseShellExecute=true});});
  menu.Items.Add("退出快捷存档",null,(_,_)=>{if(!busy)ExitThread();});tray.ContextMenuStrip=menu;
  window.Pressed+=key=>{if(key==3)Browse();else if(key is 1 or 2)Run(key==1);};
  timer=new System.Windows.Forms.Timer{Interval=100};timer.Tick+=(_,_)=>{
   if(File.Exists(Path.Combine(Program.Root,"browse-auto.request"))){File.Delete(Path.Combine(Program.Root,"browse-auto.request"));Browse();}
   if(File.Exists(Path.Combine(Program.Root,"shutdown.request"))&&!busy&&!sampling){File.Delete(Path.Combine(Program.Root,"shutdown.request"));ExitThread();return;}
   if(!busy&&!sampling)PollNotedRequest();
   if(!busy&&!sampling)PollFeedback();
   if(!busy&&!sampling)PollStepComplete();
   if(autoEnabled&&!busy&&!sampling&&DateTime.UtcNow>=nextAutoRead)_=PollAutomatic();
   GetWindowThreadProcessId(GetForegroundWindow(),out var pid);bool active=false;try{using var p=Process.GetProcessById((int)pid);active=p.ProcessName=="eldenring";}catch{}
   if(active&&!registered){var a=RegisterHotKey(window.Handle,1,0x4000,0x74);var b=RegisterHotKey(window.Handle,2,0x4000,0x78);var c=RegisterHotKey(window.Handle,3,0x4000,0x7A);registered=a&&b&&c;if(!registered){foreach(var key in new[]{1,2,3})UnregisterHotKey(window.Handle,key);if(!bindingErrorShown){bindingErrorShown=true;Show("F5、F9或F11被其他程序占用，快捷键暂不可用。");}}}
   if(!active&&registered){foreach(var key in new[]{1,2,3})UnregisterHotKey(window.Handle,key);registered=false;}
  };timer.Start();
 }
 void Show(string text){window.OnUi(()=>{tray.Text=text.Length>63?text[..63]:text;toast.Present(text);tray.ShowBalloonTip(3500,"法环快捷存档",text,ToolTipIcon.Info);});}
 async Task PollAutomatic(){
  sampling=true;nextAutoRead=DateTime.UtcNow.AddMilliseconds(500);var epoch=autoEpoch;
  try{
   var sample=await Task.Run(()=>auto.Read());if(epoch!=autoEpoch||busy||!autoEnabled)return;
   auto.Events.Observe(sample,DateTimeOffset.UtcNow);var reasons=auto.Events.Due(DateTimeOffset.UtcNow);
   AutoStatus("monitoring",new{sample.pid,sample.slot,items=sample.items.Count,enemies=sample.enemies?.Count,killDetection=sample.actorVector??"unavailable",killDetectionError=sample.actorError,killFlags=sample.flags?.Count(p=>p.Value!=null),pending=reasons.Length});
   // Claude 2026-10-28: one log line per game process naming the kill source in use (per-build list offset, flag count).
   if(sample.actorVector!=null&&killSourceLoggedPid!=sample.pid){killSourceLoggedPid=sample.pid;Controller.Log("kill_detection_source",new{sample.pid,build=Game.Hash,actorList=sample.actorVector,bossFlags=auto.Flags?.Ids.Length??0,bossFlagsKnown=sample.flags?.Count(p=>p.Value!=null)});}
   // Warn once per process only after a full minute of samples in which the list did not validate.
   if(sample.enemies==null){actorUnknownSince??=DateTime.UtcNow;if(killWarnedPid!=sample.pid&&(DateTime.UtcNow-actorUnknownSince.Value).TotalSeconds>60){killWarnedPid=sample.pid;Controller.Log("kill_detection_unavailable",new{sample.pid,build=Game.Hash,error=sample.actorError});Show("自动存档：击杀检测暂不可用（敌人列表校验没通过），拾取物品触发仍正常。");}}
   else actorUnknownSince=null;
   if(reasons.Length==0)return;busy=true;AutoStatus("saving",new{sample.slot,reasons});
   try{await Task.Run(()=>controller.SaveAutomatic(sample,reasons));auto.Events.Saved(DateTimeOffset.UtcNow);AutoStatus("saved",new{sample.slot,reasons});}
   catch(Exception e){Controller.Log("automatic_save_deferred",new{error=e.Message});AutoStatus("deferred",e.Message);nextAutoRead=DateTime.UtcNow.AddSeconds(5);}
   finally{busy=false;}
  }catch(Exception e){
   // AutoMonitor decides what an error resets (see AutoMonitor.Read); a transient read error keeps the baseline.
   AutoStatus("waiting",e.Message);nextAutoRead=DateTime.UtcNow.AddSeconds(!auto.Attached?5:e is NotStableException?2:1);
  }
  finally{sampling=false;window.OnUi(DrainManual);}
 }
 async void Run(bool save){if(busy){queuedManual=save;Show(save?"保存操作进行中，F5 已排队。":"保存操作进行中，F9 已排队。");return;}busy=true;autoEpoch++;try{await Task.Run(()=>save?controller.Save():controller.Restore());}catch(Exception e){Controller.Log("operation_failed",new{save,error=e.Message});Show(e.Message);}finally{auto.Reset();busy=false;AutoStatus("manual_operation_finished");window.OnUi(DrainManual);}}
 protected override void ExitThreadCore(){timer.Stop();auto.Dispose();foreach(var key in new[]{1,2,3})UnregisterHotKey(window.Handle,key);tray.Visible=false;tray.Dispose();window.DestroyHandle();base.ExitThreadCore();}
 [DllImport("user32.dll")]static extern bool RegisterHotKey(IntPtr h,int id,uint modifiers,uint key);
 [DllImport("user32.dll")]static extern bool ShowWindow(IntPtr h,int command);
 [DllImport("user32.dll")]static extern bool UnregisterHotKey(IntPtr h,int id);
 [DllImport("user32.dll")]static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")]static extern uint GetWindowThreadProcessId(IntPtr h,out uint pid);
 sealed class HotkeyWindow:NativeWindow {
  readonly Control dispatcher=new();public event Action<int>? Pressed;
  public HotkeyWindow(){_ = dispatcher.Handle;CreateHandle(new CreateParams{Caption="EldenSaveHotkeys",Parent=new IntPtr(-3)});}
  public void OnUi(Action action){if(dispatcher.InvokeRequired)dispatcher.BeginInvoke(action);else action();}
  protected override void WndProc(ref Message m){if(m.Msg==0x312)Pressed?.Invoke(m.WParam.ToInt32());base.WndProc(ref m);}
 }
}
