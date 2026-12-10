using System;
using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
namespace GuideTestHud;
sealed partial class Hud {
 PreparationAdvisor? preparationAdvisor;
 PreparationSettings budgetSettings=new();
 readonly TextBlock preparationSummary=new(){FontSize=11,TextWrapping=TextWrapping.Wrap,Foreground=Brushes.LightCyan,Margin=new Thickness(0,0,0,6)};
 TextBlock? preparationDetail;Window? preparationWindow;DateTime lastPreparationRender;string lastPreparationKey="";
 void AddPreparationUi(Panel panel){try{preparationAdvisor=new();var p=Path.Combine(Root,"preparation-settings.json");if(File.Exists(p))budgetSettings=JsonSerializer.Deserialize<PreparationSettings>(File.ReadAllText(p))??new();}catch{preparationSummary.Text=UiI18n.T("装备预算：资料尚未就绪","Gear Budget: Data unavailable");}panel.Children.Add(preparationSummary);}
 void UpdatePreparation(JsonElement sample){
  if(preparationAdvisor==null)return;
  if(!settingsExpander.IsExpanded&&preparationWindow==null&&lastPreparationKey.Length>0)return;
  if((DateTime.UtcNow-lastPreparationRender).TotalMilliseconds<500)return;lastPreparationRender=DateTime.UtcNow;
  var result=preparationAdvisor.Evaluate(sample,fixedGuide.Module,budgetSettings);HudUiPerf.SetText(preparationSummary,result.summary);HudUiPerf.SetToolTip(preparationSummary,result.detail);if(preparationDetail!=null)HudUiPerf.SetText(preparationDetail,result.detail);
  var key=JsonSerializer.Serialize(result);if(key!=lastPreparationKey){lastPreparationKey=key;HudUiPerf.WriteTextAtomicAsync(Path.Combine(Root,"preparation-status.json"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,result}));}
 }
 void OpenPreparation(){
  if(preparationWindow!=null){preparationWindow.Activate();return;}
  var panel=new StackPanel{Margin=new Thickness(16)};var reserve=new CheckBox{Content=UiI18n.T("预留下一次当前右手武器强化费用","Reserve runes for next right-hand weapon upgrade"),IsChecked=budgetSettings.reserveNextWeaponUpgrade,Foreground=Brushes.White,Margin=new Thickness(0,0,0,10)};panel.Children.Add(reserve);
  panel.Children.Add(new TextBlock{Text=UiI18n.T("额外保留卢恩（用于角色升级、补给等）","Additional Rune Reserve (levels, supplies, etc.)")});var amount=new TextBox{Text=budgetSettings.additionalRuneReserve.ToString(),Width=170,HorizontalAlignment=HorizontalAlignment.Left,Margin=new Thickness(0,6,0,6)};panel.Children.Add(amount);
  var save=new Button{Content=UiI18n.T("保存预留设置","Save Reserve"),HorizontalAlignment=HorizontalAlignment.Left,Padding=new Thickness(10,5,10,5)};panel.Children.Add(save);
  var error=new TextBlock{Foreground=Brushes.OrangeRed,TextWrapping=TextWrapping.Wrap};panel.Children.Add(error);
  preparationDetail=new TextBlock{TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,12,0,0),FontSize=14,LineHeight=22};panel.Children.Add(preparationDetail);
  save.Click+=(_,_)=>{if(!int.TryParse(amount.Text,out var n)||n<0||n>999999999){error.Text=UiI18n.T("请输入0至999999999之间的卢恩数。","Enter a value between 0 and 999999999.");return;}budgetSettings=new(reserve.IsChecked==true,n);File.WriteAllText(Path.Combine(Root,"preparation-settings.json"),JsonSerializer.Serialize(budgetSettings,new JsonSerializerOptions{WriteIndented=true}));error.Text=UiI18n.T("已保存；只影响预算提示，不会花费卢恩。","Saved (display-only; never spends runes).");lastPreparationRender=default;if(latestSample.ValueKind==JsonValueKind.Object)UpdatePreparation(latestSample);};
  preparationWindow=new Window{Title=UiI18n.T("装备与卢恩预算","Equipment & Rune Budget"),Width=560,Height=730,Owner=this,WindowStartupLocation=WindowStartupLocation.Manual,Left=Left+Width+16,Top=Top,Topmost=true,Content=new ScrollViewer{Content=panel,VerticalScrollBarVisibility=ScrollBarVisibility.Auto},Background=new SolidColorBrush(Color.FromRgb(25,30,36)),Foreground=Brushes.White,FontFamily=UiI18n.Font};
  preparationWindow.Closed+=(_,_)=>{preparationWindow=null;preparationDetail=null;};preparationWindow.Show();lastPreparationRender=default;if(latestSample.ValueKind==JsonValueKind.Object)UpdatePreparation(latestSample);
 }
}
