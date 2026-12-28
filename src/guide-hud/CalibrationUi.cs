using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
namespace GuideTestHud;
// P1-1 movement calibration mode. Manual only: off at every HUD start, never persisted.
// While on, the HUD shows the calibration checklist/prompt and draws arrows to the current
// test point (via the existing return-anchor route). The checklist, completion detection and
// recording run in claude/tools/calibration/calibration_session.py, a read-only memory
// reader started by this switch. Guide evaluation keeps running unchanged; guide progress,
// game memory and navigation data are never written by this mode.
sealed partial class Hud {
 readonly CheckBox calibrationToggle=new(){Content=new TextBlock{Text=UiI18n.T("移动能力标定模式（手动开启）","Movement Calibration Mode (Manual)"),Foreground=Brushes.Gold,FontWeight=FontWeights.Bold},Margin=new Thickness(0,6,0,2),IsChecked=false};
 readonly TextBlock calibrationText=new(){TextWrapping=TextWrapping.Wrap,Foreground=Brushes.LightSkyBlue,Margin=new Thickness(0,2,0,4),Visibility=Visibility.Collapsed};
 readonly StackPanel calibrationButtons=new(){Orientation=Orientation.Horizontal,Visibility=Visibility.Collapsed};
 Process? calibrationProcess;int calibrationSeq=(int)(DateTime.UtcNow.Ticks%100000);
 static string RepoRoot=>Path.GetFullPath(Path.Combine(Root,"..",".."));
 static string CalibrationLive=>Path.Combine(RepoRoot,"work","calibration","live");
 // Shown only when this exe runs from the calibration candidate folder; the production HUD (hud-bin) is unchanged.
 static bool CalibrationBuild=>AppContext.BaseDirectory.Contains("hud-candidate-calibration",StringComparison.OrdinalIgnoreCase);
 void AddCalibrationTop(StackPanel grid){
  if(!CalibrationBuild)return;
  Title=UiI18n.T("向导 HUD — 标定候选版","Guide HUD — Calibration Build");
  grid.Children.Add(new TextBlock{Text=UiI18n.T("【标定候选版】\n勾选下面的开关开始移动能力实测","[Calibration Build]\nCheck the box below to start movement tests"),Foreground=Brushes.Gold,FontWeight=FontWeights.Bold,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,0,2)});
  AddCalibration(grid);
 }
 void AddCalibration(StackPanel panel){
  panel.Children.Add(calibrationToggle);panel.Children.Add(calibrationText);panel.Children.Add(calibrationButtons);
  foreach(var (label,cmd) in new[]{(UiI18n.T("跳过此项","Skip"),"跳过"),(UiI18n.T("暂停","Pause"),"暂停"),(UiI18n.T("继续","Resume"),"继续")}){var b=new Button{Content=label,Margin=new Thickness(0,0,6,0)};b.Click+=(_,_)=>CalibrationCommand(cmd);calibrationButtons.Children.Add(b);}
  calibrationToggle.Checked+=(_,_)=>StartCalibration();calibrationToggle.Unchecked+=(_,_)=>StopCalibration();
  Closed+=(_,_)=>{if(calibrationToggle.IsChecked==true)StopCalibration();};   // closing the HUD also stops and saves the controller
 }
 void CalibrationCommand(string cmd){try{Directory.CreateDirectory(CalibrationLive);var tmp=Path.Combine(CalibrationLive,"command.json.tmp");File.WriteAllText(tmp,JsonSerializer.Serialize(new{seq=++calibrationSeq,cmd,at=DateTimeOffset.Now}));File.Move(tmp,Path.Combine(CalibrationLive,"command.json"),true);}catch(Exception ex){calibrationText.Text=UiI18n.T("标定命令写入失败：","Failed to send calibration command: ")+ex.Message;}}
 void StartCalibration(){
  try{
   if(calibrationProcess is {HasExited:false})return;
   Directory.CreateDirectory(CalibrationLive);try{File.Delete(Path.Combine(CalibrationLive,"state.json"));}catch{}
   var python=Path.Combine(RepoRoot,"work","offline-nav-tools","python313","python.exe");var script=Path.Combine(RepoRoot,"claude","tools","calibration","calibration_session.py");
   var psi=new ProcessStartInfo(python){WorkingDirectory=RepoRoot,UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true};
   psi.ArgumentList.Add("-X");psi.ArgumentList.Add("utf8");psi.ArgumentList.Add(script);
   calibrationProcess=Process.Start(psi);calibrationProcess!.OutputDataReceived+=(_,_)=>{};calibrationProcess.ErrorDataReceived+=(_,e)=>{if(e.Data!=null)try{File.AppendAllText(Path.Combine(CalibrationLive,"controller-stderr.log"),e.Data+"\n");}catch{}};
   calibrationProcess.BeginOutputReadLine();calibrationProcess.BeginErrorReadLine();
   calibrationText.Visibility=Visibility.Visible;calibrationButtons.Visibility=Visibility.Visible;calibrationText.Text=UiI18n.T("标定模式：正在连接只读记录器…","Calibration: connecting to read-only recorder…");
   Log("标定模式",new{已开启=true});
  }catch(Exception ex){calibrationText.Visibility=Visibility.Visible;calibrationText.Text=UiI18n.T("标定模式无法启动：","Failed to start calibration: ")+ex.Message;calibrationToggle.IsChecked=false;}
 }
 void StopCalibration(){
  CalibrationCommand("停止");var p=calibrationProcess;calibrationProcess=null;
  if(p!=null)System.Threading.Tasks.Task.Run(()=>{try{if(!p.WaitForExit(5000))p.Kill();}catch{}});
  calibrationText.Visibility=Visibility.Collapsed;calibrationButtons.Visibility=Visibility.Collapsed;worldMarkers?.ClearTargets();guideMap?.ClearTargets();
  Log("标定模式",new{已开启=false});
 }
 static JsonElement CalProp(JsonElement obj,string zh,string fallback)=>obj.TryGetProperty(zh,out var v)?v:obj.GetProperty(fallback);
 // Returns true while calibration mode owns the world-marker target (guide targets are not set).
 bool CalibrationTick(JsonElement sample){
  if(calibrationToggle.IsChecked!=true)return false;
  try{
   var path=Path.Combine(CalibrationLive,"state.json");
   if(!File.Exists(path)){calibrationText.Text=calibrationProcess is {HasExited:true}?UiI18n.T("标定记录器已退出（见 work/calibration/live/controller-stderr.log）。","Calibration recorder exited (see work/calibration/live/controller-stderr.log)."):UiI18n.T("标定模式：等待记录器…","Calibration: waiting for recorder…");worldMarkers?.ClearTargets();return true;}
   using var d=JsonDocument.Parse(File.ReadAllText(path));var s=d.RootElement;
   var head=UiI18n.T($"标定 {CalProp(s,"进度","progress").GetString()}",$"Calibration {CalProp(s,"进度","progress").GetString()}")+(CalProp(s,"已暂停","paused").GetBoolean()?UiI18n.T(" · 已暂停"," · Paused"):"");var notice=CalProp(s,"提示","notice").GetString()??"";
   var curEl=CalProp(s,"当前项","current");
   if(CalProp(s,"已完成","finished").GetBoolean()||curEl.ValueKind!=JsonValueKind.Object){calibrationText.Text=head+"\n"+UiI18n.T("全部项目已完成或已停止。可以关闭标定模式。","All items finished or stopped. You may disable calibration mode.")+(notice.Length>0?"\n"+notice:"");worldMarkers?.ClearTargets();guideMap?.ClearTargets();return true;}
   var t=CalProp(curEl,"目标","target");var pos=CalProp(t,"坐标","position").EnumerateArray().Select(x=>x.GetSingle()).ToArray();
   var status=CalProp(curEl,"状态","status").GetString();var hasDist=curEl.TryGetProperty("距离",out var dv)||curEl.TryGetProperty("distance",out dv);var dist=hasDist&&dv.ValueKind==JsonValueKind.Number?UiI18n.T($" · 距离 {dv.GetDouble():0} 米",$" · {dv.GetDouble():0}m"):"";
   var title=CalProp(curEl,"标题","title").GetString();var prompt=CalProp(curEl,"引导语","prompt").GetString();var itemId=CalProp(curEl,"编号","id").GetString();
   calibrationText.Text=$"{head} · {title}{(status is "已到位" or "ready"?UiI18n.T(" · 已到位，请操作"," · Ready — perform test"):UiI18n.T(" · 按箭头前往"," · Follow arrow"))}{dist}\n{prompt}"+(notice.Length>0?UiI18n.T("\n上一项：","\nPrevious: ")+notice:"");
   guideMap?.ClearTargets();worldMarkers?.SetReturnTarget(new VisitAnchor("标定:"+itemId,title??"",CalProp(t,"地图","map").GetString()??"",pos),sample);
   return true;
  }catch(Exception ex){calibrationText.Text=UiI18n.T("标定状态读取中：","Reading calibration state: ")+ex.Message;return true;}
 }
}
