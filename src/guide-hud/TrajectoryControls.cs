using System;
using System.IO;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;

namespace GuideTestHud;
sealed partial class Hud {
 Button? trajectoryButton;
 internal static string TrajectoryToggleLabel(bool enabled)=>enabled?UiI18n.T("角色实走记录：开","Trace Recording: On"):UiI18n.T("角色实走记录：关","Trace Recording: Off");
 internal static string TrajectoryModeLabel(string? mode)=>TrajectorySettings.NormalizeMode(mode,false) switch{
  TrajectorySettings.ModeVerifyOnly=>UiI18n.T("角色实走记录：按需验收","Trace Recording: Verify Only"),
  TrajectorySettings.ModeFull=>UiI18n.T("角色实走记录：全量录制","Trace Recording: Full"),
  _=>UiI18n.T("角色实走记录：关闭","Trace Recording: Off")
 };
 internal static string TrajectoryModeTooltip()=>UiI18n.T(
  "切换角色实走轨迹采集模式（写入 field-traces，不影响检测/导航/反馈）：\n• 关闭：零采样零磁盘写入；\n• 按需验收（推荐，极低 CPU/磁盘开销）：仅在待验收/未核验步骤连续落盘并抑制静止刷屏；已验证稳定步骤零连续写入，仅在内存保留 30 秒环形缓冲并在大幅掉血（≥15%）或手动反馈导出时落盘；\n• 全量录制：全程录制（已启用静止 0.5Hz 节流，移动/跳落仍保持 25Hz）。",
  "Cycles local trace recording mode (writes field-traces only; never affects detection/nav/feedback):\n• Off: zero sampling & disk I/O;\n• Verify Only (Low CPU/Disk): continuous stream only on unverified/pending steps with stationary suppression; verified stable steps do zero continuous disk writes (keeps 30s RAM ring flushed only on >=15% HP drop or manual export);\n• Full: continuous stream with stationary 0.5Hz throttling (full 25Hz during movement/falls/HP drop).");
 // Legacy 2-state toggle kept intact for existing tests & scripts.
 internal static bool PersistTrajectoryToggle(string root){
  var previous=TrajectorySettings.Load(root);
  var nextMode=previous.enabled?TrajectorySettings.ModeOff:TrajectorySettings.ModeFull;
  var next=(previous with{enabled=nextMode!=TrajectorySettings.ModeOff,mode=nextMode}).Bounded();
  var path=TrajectorySettings.PathFor(root);
  var temporary=path+".tmp";
  File.WriteAllText(temporary,JsonSerializer.Serialize(next,new JsonSerializerOptions{WriteIndented=true}));
  File.Move(temporary,path,true);
  return next.enabled;
 }
 // 3-mode HUD cycle: off -> verify_only -> full -> off.
 internal static string CycleTrajectoryMode(string root){
  var previous=TrajectorySettings.Load(root);
  var nextMode=TrajectorySettings.NextMode(previous.EffectiveMode);
  var next=(previous with{mode=nextMode,enabled=nextMode!=TrajectorySettings.ModeOff}).Bounded();
  var path=TrajectorySettings.PathFor(root);
  var temporary=path+".tmp";
  File.WriteAllText(temporary,JsonSerializer.Serialize(next,new JsonSerializerOptions{WriteIndented=true}));
  File.Move(temporary,path,true);
  return next.EffectiveMode;
 }
 void AddTrajectoryControls(Panel panel){
  var button=new Button{Content=TrajectoryModeLabel(TrajectorySettings.ModeOff),HorizontalAlignment=HorizontalAlignment.Left,Padding=new Thickness(8,3,8,3),Margin=new Thickness(0,0,8,6),ToolTip=TrajectoryModeTooltip()};trajectoryButton=button;
  button.Content=TrajectoryModeLabel(TrajectorySettings.Load(Root).EffectiveMode);
  button.Click+=async(_,_)=>{button.IsEnabled=false;try{var mode=await Task.Run(()=>CycleTrajectoryMode(Root));button.Content=TrajectoryModeLabel(mode);}catch(Exception ex){note.Text="记录设置未保存："+ex.Message;}finally{button.IsEnabled=true;}};
  panel.Children.Add(button);
 }
}
