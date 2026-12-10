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
 static string ChoiceOptionText(GuideChoice group,ChoiceOption option){var t=UiI18n.ChoiceOptionText(group,option);return t.title+(t.summary.Length>0?UiI18n.T("：",": ")+t.summary:"");}
 internal static GuideChoice? ResolveVisibleChoiceGroup(FixedGuide guide,GuideStep? activeStep,bool overview){
  if(overview)return null;
  if(guide.PendingChoice is {} pending&&guide.IsChoiceInteractive(pending))return pending;
  if(activeStep?.choice is {} sc&&guide.IsChoiceInteractive(sc.group)&&guide.ChoiceFlagsKnown(sc.group)&&guide.ChoiceDecidedByFlag(sc.group)==null)
   return guide.Choices.FirstOrDefault(c=>c.id==sc.group);
  if(activeStep?.plan!=null){
   var stepFlags=FixedGuide.Flags(activeStep.plan);
   if(stepFlags.Length>0){
    var matched=guide.Choices.FirstOrDefault(g=>guide.IsChoiceInteractive(g)&&guide.ChoiceFlagsKnown(g.id)&&guide.ChoiceDecidedByFlag(g.id)==null&&guide.Module.steps.Any(s=>s.choice?.group==g.id)&&g.options.Any(o=>FixedGuide.OptionFlags(o).Any(f=>stepFlags.Contains(f))));
    if(matched!=null)return matched;
   }
  }
  return null;
 }
 void ApplyChoice(GuideChoice group,ChoiceOption option,int slot){
  if(!fixedGuide.Choose(group.id,option.id,slot))return;
  ClearAfterManualChange();choiceUiKey="";state.Text=UiI18n.T("已选择：","Selected: ")+UiI18n.ChoiceOptionText(group,option).title;Log("fixed_guide_choice",new{group=group.id,option=option.id,slot,source="user_choice_no_game_write"});
 }
 void UpdateChoicePanel(GuideStep? activeStep=null){
  var groups=fixedGuide.Choices.Where(fixedGuide.IsChoiceInteractive).ToArray();HudUiPerf.SetVisibility(choiceHistory,groups.Length>0?Visibility.Visible:Visibility.Collapsed);
  var group=ResolveVisibleChoiceGroup(fixedGuide,activeStep,showFixedOverview);var slot=fixedGuide.CurrentSlot;
  var saved=group!=null?fixedGuide.SavedChoice(group.id):null;
  var key=group==null?"":UiI18n.Language+":"+group.id+":"+slot+":"+(saved??"-");
  if(key==choiceUiKey)return;
  choiceUiKey=key;choiceRows.Children.Clear();
  if(group==null||slot is not int selected){choiceRows.Visibility=Visibility.Collapsed;return;}
  choiceRows.Visibility=Visibility.Visible;
  var warningText=UiI18n.ChoiceWarning(group);
  var border=new Border{Background=new SolidColorBrush(Color.FromArgb(48,30,42,52)),BorderBrush=new SolidColorBrush(Color.FromArgb(110,218,185,95)),BorderThickness=new Thickness(1),CornerRadius=new CornerRadius(4),Padding=new Thickness(8,6,8,6)};
  var box=new StackPanel();
  box.Children.Add(new TextBlock{Text=UiI18n.T(saved==null?"请选择分支：":"分支选择（未锁定前可随时切换）：",saved==null?"Choose Branch: ":"Branch (Changeable): ")+UiI18n.ChoiceTitle(group),FontSize=12.5,FontWeight=FontWeights.Bold,Foreground=Brushes.Gold,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,0,4),ToolTip=warningText.Length>0?warningText:null});
  if(saved==null&&warningText.Length>0)box.Children.Add(new TextBlock{Text=warningText,FontSize=11.5,Foreground=Brushes.LightSalmon,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,0,4)});
  var rowGrid=new UniformGrid{Columns=Math.Max(1,Math.Min(2,group.options.Count)),Margin=new Thickness(0,2,0,2)};
  foreach(var option in group.options){
   var isChecked=saved==option.id;
   var loc=UiI18n.ChoiceOptionText(group,option);
   var radio=new RadioButton{
    GroupName="hud_choice_"+group.id,
    IsChecked=isChecked,
    Foreground=isChecked?Brushes.Gold:Brushes.White,
    VerticalContentAlignment=VerticalAlignment.Center,
    Margin=new Thickness(0,2,8,2),
    ToolTip=ChoiceOptionText(group,option),
    Content=new TextBlock{Text=loc.title,FontSize=12.5,Foreground=isChecked?Brushes.Gold:Brushes.White,TextWrapping=TextWrapping.Wrap}
   };
   radio.Click+=(_,_)=>{if(saved!=option.id)ApplyChoice(group,option,selected);else radio.IsChecked=true;};
   rowGrid.Children.Add(radio);
  }
  box.Children.Add(rowGrid);
  var chosenOpt=group.options.FirstOrDefault(o=>o.id==saved);
  var chosenSummary=chosenOpt!=null?UiI18n.ChoiceOptionText(group,chosenOpt).summary:null;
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
   if(fixedGuide.CurrentSlot!=selected){rows.Children.Add(new TextBlock{Text=UiI18n.T("角色已切换，请关闭后重新打开。","Character slot changed; please close and reopen.")});return;}
   foreach(var group in fixedGuide.Choices.Where(fixedGuide.IsChoiceInteractive)){
    rows.Children.Add(new TextBlock{Text=UiI18n.ChoiceTitle(group),FontWeight=FontWeights.Bold,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,10,0,2)});
    var dlgWarning=UiI18n.ChoiceWarning(group);
    if(dlgWarning.Length>0)rows.Children.Add(new TextBlock{Text=dlgWarning,TextWrapping=TextWrapping.Wrap,Foreground=Brushes.Firebrick});
    var known=fixedGuide.ChoiceFlagsKnown(group.id);var byFlag=fixedGuide.ChoiceDecidedByFlag(group.id);var saved=fixedGuide.SavedChoice(group.id);
    string Title(string? id)=>group.options.FirstOrDefault(o=>o.id==id) is {} opt?UiI18n.ChoiceOptionText(group,opt).title:"";
    rows.Children.Add(new TextBlock{Text=!known?UiI18n.T("状态：还没读到游戏里的真实状态，稍后再选。","Status: Waiting for live game flags."):byFlag!=null?UiI18n.T("状态：游戏里已经定了「"+Title(byFlag)+"」，不可逆，不能改选。","Status: Locked in-game as \""+Title(byFlag)+"\"."):saved!=null?UiI18n.T("状态：你选了「"+Title(saved)+"」（游戏里还没发生，可以改选）。","Status: Selected \""+Title(saved)+"\" (changeable until committed in-game)."):UiI18n.T("状态：未定。走到这一步时向导会停下来等你选。","Status: Undecided. Guide will pause for your choice when reached."),TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,2,0,4)});
    if(known&&byFlag==null){
     var radioRow=new UniformGrid{Columns=Math.Max(1,Math.Min(2,group.options.Count)),Margin=new Thickness(0,4,0,4)};
     foreach(var option in group.options){
      var loc=UiI18n.ChoiceOptionText(group,option);
      var rb=new RadioButton{GroupName="dlg_choice_"+group.id,IsChecked=saved==option.id,Margin=new Thickness(0,2,10,2),ToolTip=ChoiceOptionText(group,option),Content=new TextBlock{Text=loc.title,TextWrapping=TextWrapping.Wrap}};
      rb.Click+=(_,_)=>{if(saved!=option.id){ApplyChoice(group,option,selected);Render();}};
      radioRow.Children.Add(rb);
     }
     rows.Children.Add(radioRow);
    }
    foreach(var option in group.options){
     rows.Children.Add(new TextBlock{Text=ChoiceOptionText(group,option),FontSize=12,Foreground=Brushes.DimGray,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,2,0,1)});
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
