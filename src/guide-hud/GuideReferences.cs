using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Media;

namespace GuideTestHud;

sealed record GuideReference(string id,string sourceRecordId,string kind,string name,string english,string scope,string region,string method,string location,string prerequisites,string risk,string branch,string rewards,string precision,string verification,string version,bool sourceConflict,string[] sources,bool regional,string? moduleId=null,string? stepId=null){
 public string DisplayName=>UiI18n.IsEnglish&&!string.IsNullOrWhiteSpace(english)?english:name;
 public string KindLabel=>kind switch{"取得途径"=>UiI18n.T("取得途径","Acquisition"),"人物任务"=>UiI18n.T("人物任务","NPC Quest"),"成长强化"=>UiI18n.T("成长强化","Progression"),"服装转换"=>UiI18n.T("服装转换","Tailoring"),_=>kind};
 public string ScopeLabel=>scope switch{"本体"=>UiI18n.T("本体","Base Game"),"黄金树幽影"=>UiI18n.T("黄金树幽影","Shadow of the Erdtree"),_=>scope};
 public string Display=>DisplayName+"\n"+KindLabel+" · "+ScopeLabel+" · "+(stepId==null?UiI18n.T("参考资料","Reference"):UiI18n.T("已接入自动攻略","In Auto-Guide"))+"\n"+(location?.Length>46?location[..46]+"…":location);
 public string PrecisionLabel=>precision switch{"landmark_or_route"=>UiI18n.T("有地标或路线说明","Landmark / route description"),"named_target_or_farm_area"=>UiI18n.T("指定目标或刷取区域","Named target / farm area"),"crafting_or_purchase_method"=>UiI18n.T("制作或购买方法","Crafting / purchase method"),"tailoring_transformation"=>UiI18n.T("服装转换","Tailoring transformation"),"landmark_partial"=>UiI18n.T("地标不完整，细位置待核对","Partial landmark; exact spot pending"),"acquisition_unresolved"=>UiI18n.T("取得方法待核对","Method pending verification"),"automatic_initial_unlock"=>UiI18n.T("开局自动取得或解锁","Unlocked automatically at start"),"mechanism_fact_source_checked"=>UiI18n.T("转换机制已按来源核对，其余见核验说明","Mechanic source-checked"),"来源中文路线"=>UiI18n.T("来源中文路线","Chinese route source"),_=>precision.StartsWith("任务索引；",StringComparison.Ordinal)&&UiI18n.IsEnglish?precision.Replace("任务索引；完整步骤见原攻略 ","Quest index; see source guide "):precision};
 public string Search=>string.Join(" ",name,english,kind,scope,region,method,location,prerequisites,risk,branch,rewards).Normalize(NormalizationForm.FormKC);
 public bool Matches(string text)=>text.Normalize(NormalizationForm.FormKC).Split((char[]?)null,StringSplitOptions.RemoveEmptyEntries).All(word=>Search.Contains(word,StringComparison.OrdinalIgnoreCase));
}
sealed record ReferenceLibrary(int schemaVersion,List<GuideReference> entries){
 public static ReferenceLibrary Load(){var data=JsonSerializer.Deserialize<ReferenceLibrary>(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/reference-library.json")))??throw new Exception(UiI18n.T("资料库为空","Reference library is empty"));if(data.schemaVersion!=1||data.entries.Select(e=>e.id).Distinct().Count()!=data.entries.Count)throw new Exception(UiI18n.T("资料格式或记录ID无效","Invalid reference library schema or duplicate ID"));return data;}
 public static void Tests(){
  var r=new GuideReference("fixture","fixture","取得途径","流浪战士的制作笔记【１】","Nomadic Warrior's Cookbook [1]","本体","宁姆格福","商店购买","咖列出售","","","","","","","",false,Array.Empty<string>(),true);
  if(!r.Matches("制作笔记 1 咖列")||r.Matches("制作笔记 2")||!r.Matches("NOMADIC 咖列"))throw new Exception("资料多词/全角搜索失败");
  var live=Load();var library=FixedGuide.Load();foreach(var row in live.entries.Where(r=>r.stepId!=null))if(!library.modules.Any(m=>m.id==row.moduleId&&m.steps.Any(s=>s.id==row.stepId&&s.status=="ready")))throw new Exception("资料关联了未发布目标");
  File.WriteAllText(Path.Combine(Hud.Root,"reference-library-tests.json"),JsonSerializer.Serialize(new{passed=4,failed=0,entries=live.entries.Count}));
 }
}

sealed class GuideReferences:Window {
 sealed record Opt(string Code,string Label){public override string ToString()=>Label;}
 public GuideReferences(FixedGuide guide,Action<string> select){
  Title=UiI18n.T("攻略资料库 · 本体与黄金树幽影","Reference Library · Base & Shadow of the Erdtree");Width=1120;Height=780;MinWidth=850;MinHeight=540;WindowStartupLocation=WindowStartupLocation.CenterScreen;Background=new SolidColorBrush(Color.FromRgb(24,33,43));Foreground=Brushes.White;FontFamily=UiI18n.Font;FontSize=14;
  var data=ReferenceLibrary.Load();
  var grid=new Grid{Margin=new Thickness(20)};Content=grid;grid.RowDefinitions.Add(new(){Height=GridLength.Auto});grid.RowDefinitions.Add(new(){Height=GridLength.Auto});grid.RowDefinitions.Add(new());
  var summary=new TextBlock{TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,0,12)};grid.Children.Add(summary);
  var controls=new DockPanel{Margin=new Thickness(0,0,0,12)};Grid.SetRow(controls,1);grid.Children.Add(controls);
  var region=new ComboBox{ItemsSource=new[]{new Opt("all",UiI18n.T("全部地区","All Regions")),new Opt("regional",UiI18n.T("宁姆格福与啜泣半岛相关","Limgrave & Weeping")),new Opt("本体",UiI18n.T("本体","Base Game")),new Opt("黄金树幽影",UiI18n.T("黄金树幽影","Shadow of the Erdtree"))},SelectedIndex=0,MinWidth=200,Margin=new Thickness(10,0,0,0)};DockPanel.SetDock(region,Dock.Right);controls.Children.Add(region);
  var kind=new ComboBox{ItemsSource=new[]{new Opt("all",UiI18n.T("全部类型","All Types")),new Opt("取得途径",UiI18n.T("取得途径","Acquisition")),new Opt("人物任务",UiI18n.T("人物任务","NPC Quests")),new Opt("成长强化",UiI18n.T("成长强化","Progression")),new Opt("服装转换",UiI18n.T("服装转换","Tailoring")),new Opt("auto",UiI18n.T("已接入自动攻略","In Auto-Guide"))},SelectedIndex=0,MinWidth=160,Margin=new Thickness(10,0,0,0)};DockPanel.SetDock(kind,Dock.Right);controls.Children.Add(kind);
  var search=new TextBox{MinWidth=240,ToolTip=UiI18n.T("输入物品、人物、区域或前置；空格分隔多个关键词","Search item, NPC, region, or prereq (space-separated keywords)")};controls.Children.Add(search);
  var body=new Grid();body.ColumnDefinitions.Add(new(){Width=new GridLength(390)});body.ColumnDefinitions.Add(new());Grid.SetRow(body,2);grid.Children.Add(body);
  var list=new ListBox{Background=Brushes.Transparent,Foreground=Brushes.White,BorderBrush=Brushes.SlateGray};body.Children.Add(list);ScrollViewer.SetHorizontalScrollBarVisibility(list,ScrollBarVisibility.Disabled);
  var label=new FrameworkElementFactory(typeof(TextBlock));label.SetBinding(TextBlock.TextProperty,new Binding("Display"));label.SetValue(TextBlock.TextWrappingProperty,TextWrapping.Wrap);list.ItemTemplate=new DataTemplate{VisualTree=label};
  var style=new Style(typeof(ListBoxItem));style.Setters.Add(new Setter(Control.PaddingProperty,new Thickness(8)));style.Setters.Add(new Setter(Control.HorizontalContentAlignmentProperty,HorizontalAlignment.Stretch));list.ItemContainerStyle=style;
  var panel=new StackPanel{Margin=new Thickness(20,0,0,0)};var scroll=new ScrollViewer{Content=panel,VerticalScrollBarVisibility=ScrollBarVisibility.Auto};Grid.SetColumn(scroll,1);body.Children.Add(scroll);
  void Text(string value,bool heading=false){if(string.IsNullOrWhiteSpace(value))return;panel.Children.Add(new TextBlock{Text=value,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,heading?12:4,0,4),FontSize=heading?16:14,FontWeight=heading?FontWeights.SemiBold:FontWeights.Normal,Foreground=heading?Brushes.Wheat:Brushes.White});}
  void Field(string title,string value){if(string.IsNullOrWhiteSpace(value))return;Text(title,true);Text(value);}
  void Detail(){panel.Children.Clear();if(list.SelectedItem is not GuideReference row){Text(UiI18n.T("选择左侧条目，查看位置、前置与错过风险。","Select an entry on the left to inspect location, prerequisites, and missable risk."));return;}
   Text(row.DisplayName,true);if(UiI18n.IsEnglish&&!string.IsNullOrWhiteSpace(row.name)&&row.name!=row.DisplayName)Text(row.name);else if(!UiI18n.IsEnglish)Text(row.english);
   Text(row.KindLabel+" · "+row.ScopeLabel+" · "+(row.stepId==null?UiI18n.T("参考资料，尚未绑定自动检测","Reference only (no auto-check bound)"):UiI18n.T("已接入自动攻略，完成情况由游戏状态核对","Integrated into auto-guide (tracked via live flags)")));
   if(row.sourceConflict)Text(UiI18n.T("此条来源存在分类或位置冲突，请结合下方核验说明。","Source conflict noted; check verification notes below."));
   if(row.moduleId!=null){var m=guide.Library.modules.FirstOrDefault(m=>m.id==row.moduleId);if(m!=null){var jump=new Button{Content=UiI18n.T("查看攻略章节："+m.title,"Open Chapter: "+UiI18n.ModuleTitle(m)),Padding=new Thickness(10,6,10,6),Margin=new Thickness(0,10,0,0),HorizontalAlignment=HorizontalAlignment.Left};jump.Click+=(_,_)=>{select(m.id);Close();};panel.Children.Add(jump);}}
   if(UiI18n.IsEnglish)Text("Note: Raw archived source fields below are preserved from the original Chinese reference database.");
   Field(UiI18n.T("位置与取得方法","Location & Method"),row.location);Field(UiI18n.T("区域／地点","Region / Area"),row.region);Field(UiI18n.T("取得方式","Acquisition"),row.method);Field(UiI18n.T("前置条件","Prerequisites"),row.prerequisites);Field(UiI18n.T("错过风险／截止点","Missable Risk / Cutoff"),row.risk);Field(UiI18n.T("分支与收藏限制","Branches & Limits"),row.branch);Field(UiI18n.T("奖励","Rewards"),row.rewards);Field(UiI18n.T("定位精度","Location Precision"),row.PrecisionLabel);Field(UiI18n.T("资料核验说明","Verification Notes"),row.verification);Field(UiI18n.T("版本备注（来源记录）","Version Notes"),row.version);
   Text(UiI18n.T("来源","Sources"),true);foreach(var url in row.sources){if(!Uri.TryCreate(url,UriKind.Absolute,out var uri)||uri.Scheme is not ("https" or "http"))continue;var link=new Button{Content=new TextBlock{Text=url,TextWrapping=TextWrapping.Wrap},HorizontalContentAlignment=HorizontalAlignment.Left,Margin=new Thickness(0,3,0,3),Padding=new Thickness(6)};link.Click+=(_,_)=>{try{Process.Start(new ProcessStartInfo(url){UseShellExecute=true});}catch{Text(UiI18n.T("无法打开链接，可按条目名称查询原始资料。","Could not open link; search the source entry name manually."));}};panel.Children.Add(link);}Text(UiI18n.T("来源记录：","Source record: ")+row.sourceRecordId);
  }
  void Render(){var selectedId=(list.SelectedItem as GuideReference)?.id;var mode=(kind.SelectedItem as Opt)?.Code??"all";var area=(region.SelectedItem as Opt)?.Code??"all";var rows=data.entries.Where(e=>e.Matches(search.Text)&&(mode=="all"||(mode=="auto"?e.stepId!=null:e.kind==mode))&&(area=="all"||(area=="regional"?e.regional:e.scope==area))).ToArray();list.ItemsSource=rows;summary.Text=UiI18n.T($"共 {data.entries.Count} 条来源记录，当前显示 {rows.Length} 条。资料条数不等于物品种数或完成率；只有明确标注的项目已接入自动攻略。",$"Showing {rows.Length} of {data.entries.Count} source records. Record count does not equal item count or completion rate; only marked entries are tracked automatically.");list.SelectedItem=rows.FirstOrDefault(r=>r.id==selectedId)??rows.FirstOrDefault();Detail();}
  search.TextChanged+=(_,_)=>Render();kind.SelectionChanged+=(_,_)=>Render();region.SelectionChanged+=(_,_)=>Render();list.SelectionChanged+=(_,_)=>Detail();Render();
 }
}
