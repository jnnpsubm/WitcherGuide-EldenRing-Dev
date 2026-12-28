using System;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
namespace GuideTestHud;
sealed partial class Hud {
 int? displayedGoalSlot;
 readonly Button manualSkipHistory=new(){Content=UiI18n.T("手动跳过记录","Skipped Steps"),Margin=new Thickness(0,3,0,2),ToolTip=UiI18n.T("仅影响本角色的向导顺序；可撤销并返回目标，不修改游戏存档或事件旗标。","Affects only this character's guide queue; never writes game saves or flags.")};
 void AddManualSkipControl(StackPanel panel){manualSkipHistory.Click+=(_,_)=>ShowManualSkipped();panel.Children.Add(manualSkipHistory);}
 void ClearAfterManualChange(){fixedActive="";fixedUiKey="";fixedWatch="";currentCheck.IsChecked=false;worldMarkers?.ClearTargets();guideMap?.ClearTargets();RefreshGuidePickers();}
 void SkipDisplayedGoal(){
  var id=fixedActive;var slot=displayedGoalSlot;currentCheck.IsChecked=false;
  if(showFixedOverview||id.Length==0||slot is not int selected)return;
  var deps=fixedGuide.CascadeDependents(id);
  if(deps.Length>0){
   var names=string.Join("\n• ",deps.Take(6).Select(UiI18n.StepTitle));
   var more=deps.Length>6?UiI18n.T($"\n• …等共 {deps.Length} 项",$"\n• ... ({deps.Length} total)"):"";
   var msg=UiI18n.T($"跳过此目标将一并暂隐以下依赖步骤：\n• {names}{more}\n\n确定要跳过吗？",$"Skipping this goal will also hide dependent steps:\n• {names}{more}\n\nSkip anyway?");
   if(MessageBox.Show(this,msg,UiI18n.T("确认跳过目标","Confirm Skip"),MessageBoxButton.YesNo,MessageBoxImage.Warning)!=MessageBoxResult.Yes)return;
  }
  if(!fixedGuide.SkipManually(id,selected))return;
  ClearAfterManualChange();state.Text=UiI18n.T("已手动跳过，正在接续下一目标","Skipped; advancing to next goal");Log("fixed_guide_manual_skip",new{step=id,slot=selected,source="user_skip_not_detected"});
 }
 void ShowManualSkipped(){
  if(fixedGuide.CurrentSlot is not int selected)return;
  var rows=new StackPanel{Margin=new Thickness(12)};
  var window=new Window{Title=UiI18n.T("本角色 · 手动跳过记录","Skipped Steps (This Character)"),FontFamily=UiI18n.Font,Width=530,Height=420,Owner=this,Content=new ScrollViewer{Content=rows,VerticalScrollBarVisibility=ScrollBarVisibility.Auto}};
  void Render(){
   rows.Children.Clear();rows.Children.Add(new TextBlock{Text=UiI18n.T("这些目标仅由玩家跳过，不计为自动检测完成。撤销后返回该章节重新核对。","Manually skipped steps are not counted as completed. Undo to resume checking them."),TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,0,10)});
   if(fixedGuide.CurrentSlot!=selected){rows.Children.Add(new TextBlock{Text="角色已切换，请关闭后重新打开。"});return;}
   foreach(var item in fixedGuide.ManualSkipped.Reverse()){
    var text=new TextBlock{Text=item.title,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,8,0,2)};rows.Children.Add(text);
    var undo=new Button{Content=UiI18n.T("撤销跳过并返回","Undo Skip & Return"),HorizontalAlignment=HorizontalAlignment.Left,Padding=new Thickness(8,4,8,4)};
    undo.Click+=(_,_)=>{if(fixedGuide.UndoManualSkip(item.id,selected)){ClearAfterManualChange();Log("fixed_guide_manual_skip_undone",new{step=item.id,slot=selected});}Render();};rows.Children.Add(undo);
   }
  }
  Render();window.Show();
 }
}
