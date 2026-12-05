using System.ComponentModel;
using System.Diagnostics;

namespace EldenSaveHotkeys;
static class GuideProcesses {
 static string Expected=>Path.GetFullPath(Path.Combine(Controller.Guide,"hud-bin/GuideTestHud.exe"));
 // Windows can retain an exited process in name enumeration. MainModule on
 // that process throws ERROR_PARTIAL_COPY before restoration even begins.
 internal static bool Owned(Func<bool> exited,Func<string?> executable,string expected){
  if(exited())return false;
  try{return string.Equals(executable(),expected,StringComparison.OrdinalIgnoreCase)&&!exited();}
  catch(Exception e) when(e is Win32Exception or InvalidOperationException){if(exited())return false;throw;}
 }
 static bool IsOwned(Process p)=>Owned(()=>p.HasExited,()=>p.MainModule?.FileName,Expected);
 public static object Inspect(){
  var rows=new List<object>();foreach(var p in Process.GetProcessesByName("GuideTestHud"))using(p){var exited=p.HasExited;rows.Add(new{pid=p.Id,exited,owned=!exited&&IsOwned(p)});}return rows;
 }
 public static void Stop(ref bool resume){
  foreach(var p in Process.GetProcessesByName("GuideTestHud"))using(p){
   if(!IsOwned(p)){Controller.Log("guide_stop_skipped_not_owned",new{pid=p.Id});continue;}resume=true;
   try{p.Kill(true);var exited=p.WaitForExit(5000);Controller.Log("guide_stopped",new{pid=p.Id,exited});if(!exited)throw new Exception("向导尚未关闭，未替换存档。");}
   catch(Exception e) when(e is Win32Exception or InvalidOperationException){if(!p.HasExited)throw;}
  }
  if(!resume)Controller.Log("guide_not_running_before_restore",new{});
 }
 // Claude 2026-10-21 (Xiannan 19:49): the HUD did not come back after a feedback-character load and nothing showed why.
 // Log every launch, confirm the process is still alive a few seconds later, retry once without the hidden window style.
 public static bool Start(){
  foreach(var p in Process.GetProcessesByName("GuideTestHud"))using(p)if(IsOwned(p)){Controller.Log("guide_start_skipped_running",new{pid=p.Id});return true;}
  for(var attempt=1;attempt<=2;attempt++){
   try{
    using var launched=Process.Start(new ProcessStartInfo(Expected){UseShellExecute=true,WorkingDirectory=Path.GetDirectoryName(Expected)!,WindowStyle=attempt==1?ProcessWindowStyle.Hidden:ProcessWindowStyle.Normal});
    var pid=launched?.Id;Thread.Sleep(4000);
    bool alive=false;foreach(var p in Process.GetProcessesByName("GuideTestHud"))using(p)if(IsOwned(p))alive=true;
    int? exit=null;try{if(launched is {HasExited:true})exit=launched.ExitCode;}catch{}
    Controller.Log("guide_started",new{attempt,pid,alive,exitCode=exit});
    if(alive)return true;
   }catch(Exception e){Controller.Log("guide_start_failed",new{attempt,error=e.Message,exception=e.GetType().Name});}
  }
  return false;
 }
 public static void Tests(){
  const string expected="C:/guide/GuideTestHud.exe";var touched=false;
  if(Owned(()=>true,()=>{touched=true;throw new Win32Exception(299);},expected)||touched)throw new Exception("Exited guide module was read");
  bool gone=false;if(Owned(()=>gone,()=>{gone=true;throw new Win32Exception(299);},expected))throw new Exception("Exit race treated as live guide");
  bool failed=false;try{Owned(()=>false,()=>throw new Win32Exception(5),expected);}catch(Win32Exception){failed=true;}if(!failed)throw new Exception("Unreadable live guide silently ignored");
  if(!Owned(()=>false,()=>expected,expected)||Owned(()=>false,()=>"C:/other/GuideTestHud.exe",expected))throw new Exception("Guide executable ownership lost");
 }
}
