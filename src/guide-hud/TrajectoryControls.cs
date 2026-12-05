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
 // Same persist path the visible HUD button uses. Isolated tests call this directly (no WPF click).
 internal static bool PersistTrajectoryToggle(string root){
  var previous=TrajectorySettings.Load(root);
  var next=previous with{enabled=!previous.enabled};
  var path=TrajectorySettings.PathFor(root);
  var temporary=path+".tmp";
  File.WriteAllText(temporary,JsonSerializer.Serialize(next.Bounded(),new JsonSerializerOptions{WriteIndented=true}));
  File.Move(temporary,path,true);
  return next.enabled;
 }
 void AddTrajectoryControls(Panel panel){
  var button=new Button{Content=TrajectoryToggleLabel(false),HorizontalAlignment=HorizontalAlignment.Left,Padding=new Thickness(8,3,8,3),Margin=new Thickness(0,0,8,6),ToolTip=UiI18n.T("只开关角色实走轨迹采集（写入 field-traces）。不影响目标检测、自动推进、导航、反馈或 Probe。关闭后不再新增采样或导出；已有记录保留。开启后按原语义续记。","Toggles local trajectory trace capture only.")};trajectoryButton=button;
  button.Content=TrajectoryToggleLabel(TrajectorySettings.Load(Root).enabled);
  button.Click+=async(_,_)=>{button.IsEnabled=false;try{var enabled=await Task.Run(()=>PersistTrajectoryToggle(Root));button.Content=TrajectoryToggleLabel(enabled);}catch(Exception ex){note.Text="记录设置未保存："+ex.Message;}finally{button.IsEnabled=true;}};
  panel.Children.Add(button);
 }
}
