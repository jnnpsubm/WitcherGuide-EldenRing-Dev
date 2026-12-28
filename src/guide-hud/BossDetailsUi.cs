using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
namespace GuideTestHud;
sealed record BossDamage(string name,double negation);
sealed record BossStatus(string name,string state,int baseThreshold,int[] immunityEffects);
sealed record BossVariant(int npcParamId,string model,string map,long? entity,BossDamage[] damage,BossStatus[] statuses,int[] permanentEffects);
sealed record BossDetail(string stepId,string title,string area,string[] strategy,BossVariant[] variants,string source,string limitations);
sealed record BossLibrary(int schema,string regulationSha256,BossDetail[] entries,string[] unresolved);
sealed partial class Hud {
 readonly Dictionary<string,BossDetail> bossDetails=LoadBossDetails();
 readonly Button bossDetailsButton=new(){Content=UiI18n.T("查看详细","Boss Details"),HorizontalAlignment=HorizontalAlignment.Left,Padding=new Thickness(10,4,10,4),Visibility=Visibility.Collapsed};
 readonly StackPanel bossOverviewRows=new();
 Window? bossWindow;ComboBox? bossPicker;bool bossWindowHiddenByMenu;
 static Dictionary<string,BossDetail> LoadBossDetails(){try{return JsonSerializer.Deserialize<BossLibrary>(File.ReadAllText(Path.Combine(Root,"data/guides/boss-details.json")))!.entries.ToDictionary(x=>x.stepId);}catch{return new();}}
 bool HasBossDetails(GuideStep s)=>bossDetails.ContainsKey(s.id)||s.id.EndsWith(".boss",StringComparison.Ordinal);
 void UpdateBossDetailsButton(GuideStep? step,bool overview){HudUiPerf.SetTag(bossDetailsButton,step?.id);HudUiPerf.SetVisibility(bossDetailsButton,step!=null&&HasBossDetails(step)&&!overview?Visibility.Visible:Visibility.Collapsed);}
 Button BossButton(GuideStep step){var b=new Button{Content=UiI18n.T("查看详细","Boss Details"),HorizontalAlignment=HorizontalAlignment.Left,Padding=new Thickness(8,3,8,3),Margin=new Thickness(20,0,0,4),ToolTip=step.title};b.Click+=(_,_)=>OpenBossDetails(step.id);return b;}
 void SetBossMenuHidden(bool hidden){if(hidden&&bossWindow?.IsVisible==true){bossWindowHiddenByMenu=true;bossWindow.Hide();}else if(!hidden&&bossWindowHiddenByMenu){bossWindowHiddenByMenu=false;bossWindow?.Show();}}
 void OpenBossDetails(string stepId){
  var step=fixedGuide.Library.modules.SelectMany(m=>m.steps).FirstOrDefault(s=>s.id==stepId);
  if(!bossDetails.TryGetValue(stepId,out var selected))selected=new(stepId,step!=null?UiI18n.StepTitle(step):"Boss",UiI18n.ModuleTitle(fixedGuide.Module),new[]{step!=null?UiI18n.StepFullInstruction(step):UiI18n.T("专属攻略尚待补充。","Boss strategy pending.")},Array.Empty<BossVariant>(),UiI18n.T("待核对","Pending"),UiI18n.T("抗性数据尚未核定，不显示猜测数值。","Resistance data pending."));selected=UiI18n.TranslateBossDetail(selected);
  if(bossWindow!=null){bossPicker!.SelectedItem=bossDetails.GetValueOrDefault(stepId)??selected;bossWindow.Show();return;}
  var panel=new DockPanel{Margin=new Thickness(22)};
  var top=new StackPanel();DockPanel.SetDock(top,Dock.Top);panel.Children.Add(top);
  top.Children.Add(new TextBlock{Text=UiI18n.T("Boss 详细攻略","Boss Strategy & Resistances"),FontSize=24,FontWeight=FontWeights.Bold,Margin=new Thickness(0,0,0,12)});
  bossPicker=new ComboBox{ItemsSource=bossDetails.Values.Append(selected).DistinctBy(x=>x.stepId).ToArray(),DisplayMemberPath="title",Foreground=Brushes.Black,Background=Brushes.White,MinHeight=32,Margin=new Thickness(0,0,0,12)};top.Children.Add(bossPicker);
  var content=new StackPanel();panel.Children.Add(new ScrollViewer{Content=content,VerticalScrollBarVisibility=ScrollBarVisibility.Auto});
  void Text(string text,double size=15,Brush? color=null){content.Children.Add(new TextBlock{Text=text,FontSize=size,TextWrapping=TextWrapping.Wrap,Foreground=color??Brushes.White,Margin=new Thickness(0,0,0,12),LineHeight=size+7});}
  void Render(BossDetail boss){
   boss=UiI18n.TranslateBossDetail(boss);
   content.Children.Clear();Text(boss.area,14,Brushes.LightGray);
   Text(CurrentBossAdvice(boss,latestSample),16,Brushes.LightCyan);
   if(boss.variants.Length>0){var status=boss.variants.SelectMany(v=>v.statuses).GroupBy(s=>s.name).Select(g=>g.Key+": "+(g.Select(s=>s.state).Distinct().Count()==1?g.First().state:UiI18n.T("个体不同","Varies")));Text(UiI18n.T("异常速览\n","Status Overview\n")+string.Join(UiI18n.T("　｜　"," | "),status),15,Brushes.LightGreen);}
   Text(UiI18n.T("打法","Strategy"),19,Brushes.Gold);for(int i=0;i<boss.strategy.Length;i++)Text((i+1)+". "+boss.strategy[i]);
   foreach(var variant in boss.variants){
    if(boss.variants.Length>1)Text(UiI18n.T("遭遇个体 ","Phase / Variant ")+(Array.IndexOf(boss.variants,variant)+1),17,Brushes.Gold);
    var elements=variant.damage.Skip(4).ToArray();var min=elements.Min(x=>x.negation);
    Text(elements.All(x=>x.negation==min)?UiI18n.T("四种元素的基础减伤相同。","All four elemental negations are equal."):UiI18n.T("元素相对优选："+string.Join("、",elements.Where(x=>x.negation==min).Select(x=>x.name))+"。这是减伤更低，不代表附魔一定胜过你的物理输出。","Lowest elemental negation: "+string.Join(", ",elements.Where(x=>x.negation==min).Select(x=>x.name))+". Lower negation does not always beat pure physical damage."),15,Brushes.LightCyan);
    Text(UiI18n.T("伤害属性｜基础减伤越低越有利，负值表示易伤","Damage Negations (Lower is better; negative = weak)"),17,Brushes.Gold);
    var grid=new Grid{Margin=new Thickness(0,0,0,14)};grid.ColumnDefinitions.Add(new(){Width=new GridLength(120)});grid.ColumnDefinitions.Add(new());
    foreach(var d in variant.damage){int row=grid.RowDefinitions.Count;grid.RowDefinitions.Add(new(){Height=GridLength.Auto});var label=new TextBlock{Text=d.name,Margin=new Thickness(5),FontSize=16};var value=new TextBlock{Text=$"{d.negation:0.#}%",Margin=new Thickness(5),FontSize=16,Foreground=d.negation<0?Brushes.LightGreen:Brushes.White};Grid.SetRow(label,row);Grid.SetRow(value,row);Grid.SetColumn(value,1);grid.Children.Add(label);grid.Children.Add(value);}content.Children.Add(grid);
    Text(UiI18n.T("异常状态","Status Resistances"),17,Brushes.Gold);
    foreach(var status in variant.statuses){bool isSleep=status.name is "睡眠" or "催眠" or "Sleep";bool isSusc=status.state is "可积累" or "Susceptible";bool isImm=status.state is "免疫" or "Immune";Text(status.name+UiI18n.T("：",": ")+status.state+(isSleep&&isSusc?UiI18n.T("，可能仅造成短暂硬直"," (may only cause a brief stagger)"):""),16,isImm?Brushes.Salmon:isSusc?Brushes.LightGreen:Brushes.LightGray);}
   }
   Text(boss.limitations,13,Brushes.LightGray);Text(UiI18n.T("来源：本机游戏参数与固定攻略。装备建议使用打开或切换此页时的读数。此窗口不会暂停游戏。","Source: Local game parameters and guide data. Equipment advice reflects the snapshot when opened/switched. This window does not pause the game."),12,Brushes.Gray);
  }
  bossPicker.SelectionChanged+=(_,_)=>{if(bossPicker.SelectedItem is BossDetail b)Render(b);};bossPicker.SelectedItem=selected;
  bossWindow=new Window{Title=UiI18n.T("Boss 详细攻略","Boss Strategy & Resistances"),Width=720,Height=780,MinWidth=520,MinHeight=450,Owner=this,ShowActivated=false,Topmost=true,Content=panel,Background=new SolidColorBrush(Color.FromRgb(24,31,42)),Foreground=Brushes.White,FontFamily=UiI18n.Font,WindowStartupLocation=WindowStartupLocation.CenterScreen};
  bossWindow.Closed+=(_,_)=>{bossWindow=null;bossPicker=null;bossWindowHiddenByMenu=false;};bossWindow.Show();
 }
 internal static string CurrentBossAdvice(BossDetail boss,JsonElement sample){
  if(sample.ValueKind!=JsonValueKind.Object||!sample.TryGetProperty("at",out var stamp)||!stamp.TryGetDateTimeOffset(out var at)||DateTimeOffset.UtcNow-at>TimeSpan.FromSeconds(3)||!sample.TryGetProperty("preparation",out var p)||!p.TryGetProperty("known",out var k)||k.ValueKind!=JsonValueKind.True)return UiI18n.T("当前装备读数暂不可用，以下为该遭遇的固定攻略与基础抗性。","Live equipment unread; showing fixed strategy and base resistances.");
  var fang=p.GetProperty("equipmentIds").EnumerateArray().Select(x=>x.GetUInt32()).FirstOrDefault(x=>x>=8030000&&x<=8030010);
  if(fang==0)return UiI18n.T("以下为该遭遇的固定攻略与基础抗性。当前武器的专属建议尚未编排。","Showing fixed strategy and base resistances for this encounter.");
  var text=new StringBuilder(UiI18n.T($"当前装备：猎犬长牙＋{fang-8030000}。\n",$"Equipped: Bloodhound's Fang +{fang-8030000}.\n"));var states=boss.variants.SelectMany(v=>v.statuses).ToArray();
  if(states.Any(s=>s.name is "出血" or "Blood Loss"&&s.state is "免疫" or "Immune"))text.AppendLine(UiI18n.T("本遭遇存在出血免疫个体：长牙仍可造成物理伤害，但不要靠出血爆发，也不必涂血油脂。","At least one target is immune to Blood Loss: physical damage still applies, so skip Blood Grease."));
  else if(states.Any(s=>s.name is "出血" or "Blood Loss"&&s.state is "可积累" or "Susceptible"))text.AppendLine(UiI18n.T("出血可积累，猎犬长牙能利用这一点；不要为连续命中而硬吃连招。","Susceptible to Blood Loss — Bloodhound's Fang works well here; avoid trading into combos."));
  text.Append(UiI18n.T("战技第一段后先观察；只有收招窗口足够时再接重攻击追击。","Pause after the first skill hit; only follow up with the heavy attack when recovery is safe."));
  if(boss.stepId is "field.crucible" or "field.bellhunter"&&fang<8030004)text.Append(UiI18n.T(" 当前强化偏低，这两场已安排至＋4后回访。"," Upgrade level is low; these two fights are scheduled for a +4 revisit."));return text.ToString();
 }
 internal static void BossDetailsTests(){
  var data=LoadBossDetails();if(data.Count<31)throw new Exception("Boss detail coverage missing");var knight=data["field.crucible"];
  if(!knight.variants.Any(v=>v.statuses.Any(s=>s.name=="出血"&&s.state=="免疫"))||knight.variants[0].damage.Single(d=>d.name=="火").negation!=20)throw new Exception("Crucible weakness binding mismatch");
  var sample=JsonSerializer.SerializeToElement(new{at=DateTimeOffset.UtcNow,preparation=new{known=true,equipmentIds=new uint[]{8030002}}});var advice=CurrentBossAdvice(knight,sample);if(!advice.Contains("免疫")||!advice.Contains("＋4"))throw new Exception("Current weapon advice mismatch");
 }
}
