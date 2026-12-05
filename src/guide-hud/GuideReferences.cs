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
 public string Display=>name+"\n"+kind+" · "+scope+" · "+(stepId==null?"参考资料":"已接入自动攻略")+"\n"+(location?.Length>46?location[..46]+"…":location);
 public string PrecisionLabel=>precision switch{"landmark_or_route"=>"有地标或路线说明","named_target_or_farm_area"=>"指定目标或刷取区域","crafting_or_purchase_method"=>"制作或购买方法","tailoring_transformation"=>"服装转换","landmark_partial"=>"地标不完整，细位置待核对","acquisition_unresolved"=>"取得方法待核对","automatic_initial_unlock"=>"开局自动取得或解锁","mechanism_fact_source_checked"=>"转换机制已按来源核对，其余见核验说明",_=>precision};
 public string Search=>string.Join(" ",name,english,kind,scope,region,method,location,prerequisites,risk,branch,rewards).Normalize(NormalizationForm.FormKC);
 public bool Matches(string text)=>text.Normalize(NormalizationForm.FormKC).Split((char[]?)null,StringSplitOptions.RemoveEmptyEntries).All(word=>Search.Contains(word,StringComparison.OrdinalIgnoreCase));
}
sealed record ReferenceLibrary(int schemaVersion,List<GuideReference> entries){
 public static ReferenceLibrary Load(){var data=JsonSerializer.Deserialize<ReferenceLibrary>(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/reference-library.json")))??throw new Exception("资料库为空");if(data.schemaVersion!=1||data.entries.Select(e=>e.id).Distinct().Count()!=data.entries.Count)throw new Exception("资料格式或记录ID无效");return data;}
 public static void Tests(){
  var r=new GuideReference("fixture","fixture","取得途径","流浪战士的制作笔记【１】","Nomadic Warrior's Cookbook [1]","本体","宁姆格福","商店购买","咖列出售","","","","","","","",false,Array.Empty<string>(),true);
  if(!r.Matches("制作笔记 1 咖列")||r.Matches("制作笔记 2")||!r.Matches("NOMADIC 咖列"))throw new Exception("资料多词/全角搜索失败");
  var live=Load();var library=FixedGuide.Load();foreach(var row in live.entries.Where(r=>r.stepId!=null))if(!library.modules.Any(m=>m.id==row.moduleId&&m.steps.Any(s=>s.id==row.stepId&&s.status=="ready")))throw new Exception("资料关联了未发布目标");
  File.WriteAllText(Path.Combine(Hud.Root,"reference-library-tests.json"),JsonSerializer.Serialize(new{passed=4,failed=0,entries=live.entries.Count}));
 }
}

sealed class GuideReferences:Window {
 public GuideReferences(FixedGuide guide,Action<string> select){
  Title=UiI18n.T("攻略资料库 · 本体与黄金树幽影","Reference Library · Base & Shadow of the Erdtree");Width=1120;Height=780;MinWidth=850;MinHeight=540;WindowStartupLocation=WindowStartupLocation.CenterScreen;Background=new SolidColorBrush(Color.FromRgb(24,33,43));Foreground=Brushes.White;FontFamily=UiI18n.Font;FontSize=14;
  var data=ReferenceLibrary.Load();
  var grid=new Grid{Margin=new Thickness(20)};Content=grid;grid.RowDefinitions.Add(new(){Height=GridLength.Auto});grid.RowDefinitions.Add(new(){Height=GridLength.Auto});grid.RowDefinitions.Add(new());
  var summary=new TextBlock{TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,0,12)};grid.Children.Add(summary);
  var controls=new DockPanel{Margin=new Thickness(0,0,0,12)};Grid.SetRow(controls,1);grid.Children.Add(controls);
  var region=new ComboBox{ItemsSource=new[]{"全部地区","宁姆格福与啜泣半岛相关","本体","黄金树幽影"},SelectedIndex=0,MinWidth=200,Margin=new Thickness(10,0,0,0)};DockPanel.SetDock(region,Dock.Right);controls.Children.Add(region);
  var kind=new ComboBox{ItemsSource=new[]{"全部类型","取得途径","人物任务","成长强化","服装转换","已接入自动攻略"},SelectedIndex=0,MinWidth=160,Margin=new Thickness(10,0,0,0)};DockPanel.SetDock(kind,Dock.Right);controls.Children.Add(kind);
  var search=new TextBox{MinWidth=240,ToolTip="输入物品、人物、区域或前置；空格分隔多个关键词"};controls.Children.Add(search);
  var body=new Grid();body.ColumnDefinitions.Add(new(){Width=new GridLength(390)});body.ColumnDefinitions.Add(new());Grid.SetRow(body,2);grid.Children.Add(body);
  var list=new ListBox{Background=Brushes.Transparent,Foreground=Brushes.White,BorderBrush=Brushes.SlateGray};body.Children.Add(list);ScrollViewer.SetHorizontalScrollBarVisibility(list,ScrollBarVisibility.Disabled);
  var label=new FrameworkElementFactory(typeof(TextBlock));label.SetBinding(TextBlock.TextProperty,new Binding("Display"));label.SetValue(TextBlock.TextWrappingProperty,TextWrapping.Wrap);list.ItemTemplate=new DataTemplate{VisualTree=label};
  var style=new Style(typeof(ListBoxItem));style.Setters.Add(new Setter(Control.PaddingProperty,new Thickness(8)));style.Setters.Add(new Setter(Control.HorizontalContentAlignmentProperty,HorizontalAlignment.Stretch));list.ItemContainerStyle=style;
  var panel=new StackPanel{Margin=new Thickness(20,0,0,0)};var scroll=new ScrollViewer{Content=panel,VerticalScrollBarVisibility=ScrollBarVisibility.Auto};Grid.SetColumn(scroll,1);body.Children.Add(scroll);
  void Text(string value,bool heading=false){if(string.IsNullOrWhiteSpace(value))return;panel.Children.Add(new TextBlock{Text=value,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,heading?12:4,0,4),FontSize=heading?16:14,FontWeight=heading?FontWeights.SemiBold:FontWeights.Normal,Foreground=heading?Brushes.Wheat:Brushes.White});}
  void Field(string title,string value){if(string.IsNullOrWhiteSpace(value))return;Text(title,true);Text(value);}
  void Detail(){panel.Children.Clear();if(list.SelectedItem is not GuideReference row){Text("选择左侧条目，查看位置、前置与错过风险。");return;}
   Text(row.name,true);Text(row.english);Text(row.kind+" · "+row.scope+" · "+(row.stepId==null?"参考资料，尚未绑定自动检测":"已接入自动攻略，完成情况由游戏状态核对"));
   if(row.sourceConflict)Text("此条来源存在分类或位置冲突，请结合下方核验说明。");
   if(row.moduleId!=null){var m=guide.Library.modules.FirstOrDefault(m=>m.id==row.moduleId);if(m!=null){var jump=new Button{Content="查看攻略章节："+m.title,Padding=new Thickness(10,6,10,6),Margin=new Thickness(0,10,0,0),HorizontalAlignment=HorizontalAlignment.Left};jump.Click+=(_,_)=>{select(m.id);Close();};panel.Children.Add(jump);}}
   Field("位置与取得方法",row.location);Field("区域／地点",row.region);Field("取得方式",row.method);Field("前置条件",row.prerequisites);Field("错过风险／截止点",row.risk);Field("分支与收藏限制",row.branch);Field("奖励",row.rewards);Field("定位精度",row.PrecisionLabel);Field("资料核验说明",row.verification);Field("版本备注（来源记录）",row.version);
   Text("来源",true);foreach(var url in row.sources){if(!Uri.TryCreate(url,UriKind.Absolute,out var uri)||uri.Scheme is not ("https" or "http"))continue;var link=new Button{Content=new TextBlock{Text=url,TextWrapping=TextWrapping.Wrap},HorizontalContentAlignment=HorizontalAlignment.Left,Margin=new Thickness(0,3,0,3),Padding=new Thickness(6)};link.Click+=(_,_)=>{try{Process.Start(new ProcessStartInfo(url){UseShellExecute=true});}catch{Text("无法打开链接，可按条目名称查询原始资料。");}};panel.Children.Add(link);}Text("来源记录："+row.sourceRecordId);
  }
  void Render(){var selectedId=(list.SelectedItem as GuideReference)?.id;var mode=kind.SelectedItem?.ToString();var area=region.SelectedItem?.ToString();var rows=data.entries.Where(e=>e.Matches(search.Text)&&(mode=="全部类型"||(mode=="已接入自动攻略"?e.stepId!=null:e.kind==mode))&&(area=="全部地区"||(area=="宁姆格福与啜泣半岛相关"?e.regional:e.scope==area))).ToArray();list.ItemsSource=rows;summary.Text=$"共 {data.entries.Count} 条来源记录，当前显示 {rows.Length} 条。资料条数不等于物品种数或完成率；只有明确标注的项目已接入自动攻略。";list.SelectedItem=rows.FirstOrDefault(r=>r.id==selectedId)??rows.FirstOrDefault();Detail();}
  search.TextChanged+=(_,_)=>Render();kind.SelectionChanged+=(_,_)=>Render();region.SelectionChanged+=(_,_)=>Render();list.SelectionChanged+=(_,_)=>Detail();Render();
 }
}
