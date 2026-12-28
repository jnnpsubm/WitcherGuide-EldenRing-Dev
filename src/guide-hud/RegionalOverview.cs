using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace GuideTestHud;
sealed class RegionalOverview:Window {
 sealed record Entry(string Name,string StatusCode,string Status,string Section,string? Module,string Search,string Detail){public string Display=>Name+"\n"+Status+" · "+Section;}
 sealed record FilterOpt(string Code,string Label){public override string ToString()=>Label;}
 readonly List<Entry> entries=new();readonly TextBox search=new(){Margin=new Thickness(0,0,10,0),MinWidth=340};readonly ComboBox filter=new(){MinWidth=180};readonly ListBox list=new(){DisplayMemberPath="Display",Background=Brushes.Transparent,Foreground=Brushes.White};readonly TextBlock summary=new(){TextWrapping=TextWrapping.Wrap};
 public RegionalOverview(FixedGuide guide,Action<string> select){
  bool en=UiI18n.IsEnglish;
  Title=UiI18n.T("区域清单 · 当前已编排攻略","Region Index · Planned Guide");Width=920;Height=700;MinWidth=660;MinHeight=400;Background=new SolidColorBrush(Color.FromRgb(24,33,43));Foreground=Brushes.White;FontFamily=UiI18n.Font;FontSize=14;WindowStartupLocation=WindowStartupLocation.CenterScreen;
  using var doc=JsonDocument.Parse(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/regional-registry.json")));
  var done=guide.Completed.Select(s=>s.id).ToHashSet();
  var modsById=guide.Library.modules.ToDictionary(m=>m.id);
  foreach(var row in doc.RootElement.GetProperty("entries").EnumerateArray()){
   var code=row.GetProperty("disposition").GetString()??"";if(code=="outside-current-region")continue;
   var itemNames=row.GetProperty("items").EnumerateArray().Select(i=>UiI18n.EquipmentName(i.GetProperty("name").GetString())).Where(n=>!string.IsNullOrEmpty(n));
   var name=string.Join(en?", ":"、",itemNames);if(name.Length==0)name=UiI18n.T("待核对的资料点","Pending Entry");
   var module=row.TryGetProperty("moduleId",out var mi)?mi.GetString():null;
   var sectionZh=row.TryGetProperty("moduleTitle",out var mt)?mt.GetString()??"区域资料":"区域资料";
   var section=module!=null&&modsById.TryGetValue(module,out var modObj)?UiI18n.ModuleTitle(modObj):UiI18n.T(sectionZh,"Region Entry");
   var stepId=row.TryGetProperty("stepId",out var idEl)?idEl.GetString()??"":"";
   var statusCode=code switch{"scheduled"=>"scheduled","scheduled-return"=>"scheduled-return","story-protected"=>"story-protected","material-reference"=>"material-reference",_=>"review"};
   if(!string.IsNullOrEmpty(stepId)&&done.Contains(stepId))statusCode="done";
   var status=statusCode switch{
    "scheduled"=>UiI18n.T("已安排","Scheduled"),
    "scheduled-return"=>UiI18n.T("强化后回访","Revisit After Upgrade"),
    "story-protected"=>UiI18n.T("剧情分支保留","Story Branch"),
    "material-reference"=>UiI18n.T("普通材料另列","Materials (Ref)"),
    "done"=>UiI18n.T("已确认完成","Completed"),
    _=>UiI18n.T("待核对","Pending Review")
   };
   var rowDetail=code switch{
    "route-review-required"=>UiI18n.T("物品检测已绑定，但访问流程仍待核对，暂不自动下发。","Detection bound, visit path still pending review."),
    "authored-draft"=>UiI18n.T("此项仍在编排，暂不作为当前行动下发。","Still being authored; not dispatched yet."),
    "story-protected"=>UiI18n.T("需要对应剧情或分支条件，不为收集而安排击杀友好角色。","Requires story progression; does not instruct killing friendly NPCs."),
    "material-reference"=>UiI18n.T("普通材料资料单列，不用反复采集来填充固定目标。","Common crafting materials listed separately for reference."),
    "source-discrepancy"=>UiI18n.T("此处资料存在差异，仍需核对，暂不下发猜测目标。","Source discrepancy under review; held back from active route."),
    _=>UiI18n.T("已接入攻略；到达对应章节后按游戏状态核对，已取得的会自动跳过。","Included in guide; checked against live flags and auto-skipped if collected.")
   };
   var stepTitleZh=row.TryGetProperty("stepTitle",out var st)?st.GetString()??"":"";
   var stepTitle=!string.IsNullOrEmpty(stepId)?UiI18n.StepTitleById(stepId,stepTitleZh):stepTitleZh;
   if(stepTitleZh.Contains("圣甲虫"))name=stepTitle;
   entries.Add(new(name,statusCode,status,section,module,(name+" "+section+" "+stepTitle+" "+stepTitleZh).Normalize(System.Text.NormalizationForm.FormKC),rowDetail));
  }
  var grid=new Grid{Margin=new Thickness(20)};Content=grid;grid.RowDefinitions.Add(new(){Height=GridLength.Auto});grid.RowDefinitions.Add(new(){Height=GridLength.Auto});grid.RowDefinitions.Add(new());grid.RowDefinitions.Add(new(){Height=GridLength.Auto});
  var heading=new DockPanel{Margin=new Thickness(0,0,0,14)};grid.Children.Add(heading);var references=new Button{Content=UiI18n.T("更多攻略资料（本体＋DLC）","More References (Base + DLC)"),Padding=new Thickness(10,6,10,6),Margin=new Thickness(15,0,0,0)};DockPanel.SetDock(references,Dock.Right);heading.Children.Add(references);heading.Children.Add(summary);references.Click+=(_,_)=>{try{new GuideReferences(guide,id=>{select(id);Close();}).Show();}catch(Exception ex){summary.Text=UiI18n.T("资料库暂时无法读取：","Failed to load reference library: ")+ex.Message;}};
  var controls=new DockPanel{Margin=new Thickness(0,0,0,12)};Grid.SetRow(controls,1);grid.Children.Add(controls);filter.ItemsSource=new[]{
   new FilterOpt("planned",UiI18n.T("固定目标与回访","Scheduled & Revisits")),
   new FilterOpt("story-protected",UiI18n.T("剧情分支保留","Story Branch")),
   new FilterOpt("material-reference",UiI18n.T("普通材料另列","Materials (Ref)")),
   new FilterOpt("review",UiI18n.T("待核对","Pending Review")),
   new FilterOpt("all",UiI18n.T("全部","All"))
  };filter.SelectedIndex=0;DockPanel.SetDock(filter,Dock.Right);controls.Children.Add(filter);controls.Children.Add(search);
  var itemStyle=new Style(typeof(ListBoxItem));itemStyle.Setters.Add(new Setter(Control.PaddingProperty,new Thickness(10,8,10,8)));itemStyle.Setters.Add(new Setter(Control.HorizontalContentAlignmentProperty,HorizontalAlignment.Stretch));list.ItemContainerStyle=itemStyle;Grid.SetRow(list,2);grid.Children.Add(list);
  var bottom=new DockPanel{Margin=new Thickness(0,12,0,0)};Grid.SetRow(bottom,3);grid.Children.Add(bottom);
  var jump=new Button{Content=UiI18n.T("查看对应章节","Jump to Chapter"),Padding=new Thickness(16,7,16,7),IsEnabled=false};DockPanel.SetDock(jump,Dock.Right);bottom.Children.Add(jump);var detail=new TextBlock{TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,12,0)};bottom.Children.Add(detail);
  void Render(){var text=search.Text.Trim().Normalize(System.Text.NormalizationForm.FormKC);var mode=(filter.SelectedItem as FilterOpt)?.Code??"all";var rows=entries.Where(e=>(text.Length==0||e.Search.Contains(text,StringComparison.OrdinalIgnoreCase))&&(mode=="all"||mode=="planned"?mode=="all"||e.StatusCode is "scheduled" or "scheduled-return" or "done":e.StatusCode==mode)).ToArray();list.ItemsSource=rows;summary.Text=UiI18n.T($"当前显示 {rows.Length} 条固定点或行动记录。这里列的是安排状态；取得情况在对应章节实时核对。",$"Showing {rows.Length} planned/reference entries. Completion is checked live inside each chapter.");}
  search.TextChanged+=(_,_)=>Render();filter.SelectionChanged+=(_,_)=>Render();list.SelectionChanged+=(_,_)=>{var e=list.SelectedItem as Entry;jump.IsEnabled=e?.Module!=null;detail.Text=e?.Detail??"";};jump.Click+=(_,_)=>{if(list.SelectedItem is Entry{Module:not null} e){select(e.Module);Close();}};Render();
 }
}
