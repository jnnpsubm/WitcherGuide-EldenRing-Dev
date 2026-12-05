using System;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Media;
namespace GuideTestHud;
// Claude 2026-11-11 (ticket 20261110-204237) + Antigravity 2026-11-27 (ticket 20261127-150553-7e7bb38d):
// story-branch choice rendered outside on the main HUD panel as side-by-side RadioButtons whenever a choice is pending
// or the active step belongs to an undecided-in-game branch group. Nothing is written to the game.
sealed partial class Hud {
 readonly StackPanel choiceRows=new(){Visibility=Visibility.Collapsed,Margin=new Thickness(0,4,0,6)};
 readonly Button choiceHistory=new(){Content=UiI18n.T("剧情／结局分支选择","Story / Ending Branches"),Margin=new Thickness(0,3,0,2),Visibility=Visibility.Collapsed,ToolTip=UiI18n.T("只决定本角色的向导走哪一支；不修改游戏存档或事件旗标，不算完成。游戏里尚未不可逆锁定的分支与结局可随时点击改选。","Selects which guide branch to follow for this character without modifying save data.")};
 string choiceUiKey="";
 void AddChoiceControl(StackPanel panel){choiceHistory.Click+=(_,_)=>ShowChoices();panel.Children.Add(choiceHistory);}
 static string ChoiceOptionText(ChoiceOption option)=>option.title+(option.summary.Length>0?"："+option.summary:"");
 internal static GuideChoice? ResolveVisibleChoiceGroup(FixedGuide guide,GuideStep? activeStep,bool overview){
  if(overview)return null;
  if(guide.PendingChoice is {} pending)return pending;
  if(activeStep?.choice is {} sc&&guide.ChoiceFlagsKnown(sc.group)&&guide.ChoiceDecidedByFlag(sc.group)==null)
   return guide.Choices.FirstOrDefault(c=>c.id==sc.group);
  return null;
 }
 void ApplyChoice(GuideChoice group,ChoiceOption option,int slot){
  if(!fixedGuide.Choose(group.id,option.id,slot))return;
  ClearAfterManualChange();choiceUiKey="";state.Text=UiI18n.T("已选择：","Selected: ")+UiI18n.ChoiceOptionText(group,option).title;Log("fixed_guide_choice",new{group=group.id,option=option.id,slot,source="user_choice_no_game_write"});
 }
 void UpdateChoicePanel(GuideStep? activeStep=null){
  var groups=fixedGuide.Choices;choiceHistory.Visibility=groups.Length>0?Visibility.Visible:Visibility.Collapsed;
  var group=ResolveVisibleChoiceGroup(fixedGuide,activeStep,showFixedOverview);var slot=fixedGuide.CurrentSlot;
  var saved=group!=null?fixedGuide.SavedChoice(group.id):null;
  var key=group==null?"":group.id+":"+slot+":"+(saved??"-");
  if(key==choiceUiKey)return;
  choiceUiKey=key;choiceRows.Children.Clear();
  if(group==null||slot is not int selected){choiceRows.Visibility=Visibility.Collapsed;return;}
  choiceRows.Visibility=Visibility.Visible;
  var border=new Border{Background=new SolidColorBrush(Color.FromArgb(48,30,42,52)),BorderBrush=new SolidColorBrush(Color.FromArgb(110,218,185,95)),BorderThickness=new Thickness(1),CornerRadius=new CornerRadius(4),Padding=new Thickness(8,6,8,6)};
  var box=new StackPanel();
  box.Children.Add(new TextBlock{Text=UiI18n.T(saved==null?"请选择分支：":"分支选择（未锁定前可随时切换）：",saved==null?"Choose Branch: ":"Branch (Changeable): ")+UiI18n.ChoiceTitle(group),FontSize=12.5,FontWeight=FontWeights.Bold,Foreground=Brushes.Gold,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,0,4),ToolTip=group.warning.Length>0?group.warning:null});
  if(saved==null&&group.warning.Length>0)box.Children.Add(new TextBlock{Text=group.warning,FontSize=11.5,Foreground=Brushes.LightSalmon,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,0,4)});
  var rowGrid=new UniformGrid{Columns=Math.Max(1,Math.Min(2,group.options.Count)),Margin=new Thickness(0,2,0,2)};
  foreach(var option in group.options){
   var isChecked=saved==option.id;
   var radio=new RadioButton{
    GroupName="hud_choice_"+group.id,
    IsChecked=isChecked,
    Foreground=isChecked?Brushes.Gold:Brushes.White,
    VerticalContentAlignment=VerticalAlignment.Center,
    Margin=new Thickness(0,2,8,2),
    ToolTip=ChoiceOptionText(option),
    Content=new TextBlock{Text=option.title,FontSize=12.5,Foreground=isChecked?Brushes.Gold:Brushes.White,TextWrapping=TextWrapping.Wrap}
   };
   radio.Click+=(_,_)=>{if(saved!=option.id)ApplyChoice(group,option,selected);else radio.IsChecked=true;};
   rowGrid.Children.Add(radio);
  }
  box.Children.Add(rowGrid);
  var chosenSummary=group.options.FirstOrDefault(o=>o.id==saved)?.summary;
  if(!string.IsNullOrWhiteSpace(chosenSummary))box.Children.Add(new TextBlock{Text=chosenSummary,FontSize=11,Foreground=Brushes.LightGray,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,2,0,0)});
  border.Child=box;
  choiceRows.Children.Add(border);
 }
 void ShowChoices(){
  if(fixedGuide.CurrentSlot is not int selected)return;
  var rows=new StackPanel{Margin=new Thickness(12)};
  var window=new Window{Title=UiI18n.T("本角色 · 剧情／结局分支选择","Story / Ending Branch Selection"),FontFamily=UiI18n.Font,Width=560,Height=460,Owner=this,Content=new ScrollViewer{Content=rows,VerticalScrollBarVisibility=ScrollBarVisibility.Auto}};
  void Render(){
   rows.Children.Clear();rows.Children.Add(new TextBlock{Text=UiI18n.T("这里只决定向导给你走哪一支：不修改游戏存档，不算完成。游戏里已经做出的选择以游戏为准，不能改选。","Only controls guide routing for this character; does not modify game saves or flags."),TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,0,10)});
   if(fixedGuide.CurrentSlot!=selected){rows.Children.Add(new TextBlock{Text="角色已切换，请关闭后重新打开。"});return;}
   foreach(var group in fixedGuide.Choices){
    rows.Children.Add(new TextBlock{Text=group.title,FontWeight=FontWeights.Bold,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,10,0,2)});
    if(group.warning.Length>0)rows.Children.Add(new TextBlock{Text=group.warning,TextWrapping=TextWrapping.Wrap,Foreground=Brushes.Firebrick});
    var known=fixedGuide.ChoiceFlagsKnown(group.id);var byFlag=fixedGuide.ChoiceDecidedByFlag(group.id);var saved=fixedGuide.SavedChoice(group.id);
    string Title(string? id)=>group.options.FirstOrDefault(o=>o.id==id)?.title??"";
    rows.Children.Add(new TextBlock{Text=!known?"状态：还没读到游戏里的真实状态，稍后再选。":byFlag!=null?"状态：游戏里已经定了「"+Title(byFlag)+"」，不可逆，不能改选。":saved!=null?"状态：你选了「"+Title(saved)+"」（游戏里还没发生，可以改选）。":"状态：未定。走到这一步时向导会停下来等你选。",TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,2,0,4)});
    if(known&&byFlag==null){
     var radioRow=new UniformGrid{Columns=Math.Max(1,Math.Min(2,group.options.Count)),Margin=new Thickness(0,4,0,4)};
     foreach(var option in group.options){
      var rb=new RadioButton{GroupName="dlg_choice_"+group.id,IsChecked=saved==option.id,Margin=new Thickness(0,2,10,2),ToolTip=ChoiceOptionText(option),Content=new TextBlock{Text=option.title,TextWrapping=TextWrapping.Wrap}};
      rb.Click+=(_,_)=>{if(saved!=option.id){ApplyChoice(group,option,selected);Render();}};
      radioRow.Children.Add(rb);
     }
     rows.Children.Add(radioRow);
    }
    foreach(var option in group.options){
     rows.Children.Add(new TextBlock{Text=ChoiceOptionText(option),FontSize=12,Foreground=Brushes.DimGray,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,2,0,1)});
    }
    if(known&&byFlag==null&&saved!=null){
     var clear=new Button{Content=UiI18n.T("取消选择（回到未定）","Clear Choice"),HorizontalAlignment=HorizontalAlignment.Left,Padding=new Thickness(8,4,8,4),Margin=new Thickness(0,6,0,0)};
     clear.Click+=(_,_)=>{if(fixedGuide.ClearChoice(group.id,selected)){ClearAfterManualChange();choiceUiKey="";Log("fixed_guide_choice_cleared",new{group=group.id,slot=selected});}Render();};rows.Children.Add(clear);
    }
   }
  }
  Render();window.Show();
 }
}
