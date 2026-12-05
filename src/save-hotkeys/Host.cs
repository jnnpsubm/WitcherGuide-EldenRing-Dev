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
 void PollFeedback(){
  FeedbackSaves.Request? r;try{r=FeedbackSaves.Next();}catch{return;}if(r==null)return;try{File.Delete(r.path);}catch{return;}
  if(r.expired){Controller.Log("feedback_request_expired",new{r.kind,r.id,r.at});try{FeedbackSaves.WriteStatus(r.id,r.kind=="save"?"character-save.json":"character-restore.json",new{state="failed",at=DateTimeOffset.UtcNow,error="请求已过期，未执行（存档工具当时未运行？）"});}catch{}return;}
  _=RunFeedback(r.kind,r.id);
 }
 async Task RunFeedback(string kind,string id){busy=true;autoEpoch++;try{if(kind=="save")await Task.Run(()=>controller.SaveFeedback(id));else await Task.Run(()=>controller.RestoreFeedback(id));}
  catch(Exception e){Controller.Log("feedback_"+kind+"_failed",new{id,error=e.Message,exception=e.GetType().Name});Show(e.Message);try{FeedbackSaves.WriteStatus(id,kind=="save"?"character-save.json":"character-restore.json",new{state="failed",at=DateTimeOffset.UtcNow,error=e.Message});}catch{}}
  finally{auto.Reset();busy=false;AutoStatus("feedback_operation_finished");window.OnUi(DrainManual);}}
 readonly AutoMonitor auto=new();bool autoEnabled=true,sampling;bool? queuedManual;DateTime nextAutoRead;int autoEpoch;int killWarnedPid,killSourceLoggedPid;DateTime? actorUnknownSince;
 void DrainManual(){if(!busy&&queuedManual is bool save){queuedManual=null;Run(save);}}
 void AutoStatus(string state,object? detail=null){try{Store.Atomic(Path.Combine(Program.Root,"autosave-status.json"),JsonSerializer.SerializeToUtf8Bytes(new{at=DateTimeOffset.UtcNow,state,enabled=autoEnabled,busy,automaticLimit=AutoRetention.Limit,browserHotkey="F11",hotkeysRegistered=registered,detail}));}catch{}}
 public Host(){
  window=new HotkeyWindow();controller=new Controller(Show);
  tray=new NotifyIcon{Icon=System.Drawing.SystemIcons.Information,Visible=true,Text="法环存档 · F5 保存 / F9 加载 / F11 管理"};
  var menu=new ContextMenuStrip();menu.Items.Add("F5 保存 / F9 标题读档（游戏前台生效）").Enabled=false;
  menu.Items.Add("打开快照目录",null,(_,_)=>Process.Start(new ProcessStartInfo(Path.Combine(Program.Root,"snapshots")){UseShellExecute=true}));
  var settingPath=Path.Combine(Program.Root,"autosave-settings.json");try{if(File.Exists(settingPath))autoEnabled=JsonDocument.Parse(File.ReadAllText(settingPath)).RootElement.GetProperty("enabled").GetBoolean();}catch{}
  var automatic=new ToolStripMenuItem("击杀／获得物品后自动保存"){Checked=autoEnabled,CheckOnClick=true};automatic.CheckedChanged+=(_,_)=>{autoEnabled=automatic.Checked;autoEpoch++;auto.Reset();Store.Atomic(settingPath,JsonSerializer.SerializeToUtf8Bytes(new{enabled=autoEnabled}));AutoStatus("setting_changed");};menu.Items.Add(automatic);
  menu.Items.Add("F11 自动存档管理 / 选择恢复…",null,(_,_)=>Browse());tray.DoubleClick+=(_,_)=>Browse();
  menu.Items.Add("打开自动快照目录",null,(_,_)=>{var dir=Path.Combine(Program.Root,"auto-snapshots");Directory.CreateDirectory(dir);Process.Start(new ProcessStartInfo(dir){UseShellExecute=true});});
  menu.Items.Add("退出快捷存档",null,(_,_)=>{if(!busy)ExitThread();});tray.ContextMenuStrip=menu;
  window.Pressed+=key=>{if(key==3)Browse();else if(key is 1 or 2)Run(key==1);};
  timer=new System.Windows.Forms.Timer{Interval=100};timer.Tick+=(_,_)=>{
   if(File.Exists(Path.Combine(Program.Root,"browse-auto.request"))){File.Delete(Path.Combine(Program.Root,"browse-auto.request"));Browse();}
   if(File.Exists(Path.Combine(Program.Root,"shutdown.request"))&&!busy&&!sampling){File.Delete(Path.Combine(Program.Root,"shutdown.request"));ExitThread();return;}
   if(!busy&&!sampling)PollFeedback();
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
