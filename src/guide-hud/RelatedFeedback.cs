using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
namespace GuideTestHud;
sealed partial class FeedbackWindow {
 static string? Field(JsonElement s,string name)=>s.ValueKind==JsonValueKind.Object&&s.TryGetProperty(name,out var v)&&v.ValueKind==JsonValueKind.String?v.GetString():null;
 internal static List<FeedbackEntry> Related(FeedbackStore store,string id,string map,string module){
  var result=new List<FeedbackEntry>();if(string.IsNullOrWhiteSpace(id)||string.IsNullOrWhiteSpace(map)||string.IsNullOrWhiteSpace(module))return result;
  foreach(var e in store.List())try{
   if(!IssueBridge.ValidIssue(e.id)||string.CompareOrdinal(e.id[..8],"20261111")<0||e.status==FeedbackStore.Withdrawn||string.IsNullOrEmpty(e.categoryId))continue;
   using var doc=JsonDocument.Parse(File.ReadAllBytes(Path.Combine(e.folder,"at-open/fixed-guide-status.json")));var g=doc.RootElement;if(Field(g,"current")!=id||Field(g,"module")!=module)continue;
   using var shot=JsonDocument.Parse(File.ReadAllText(Path.Combine(e.folder,"click-context.json")));if(Field(shot.RootElement.GetProperty("snapshot"),"map")==map)result.Add(e);
  }catch(IOException){}catch(JsonException){}catch(KeyNotFoundException){}return result;
 }
 void AddRelatedControls(StackPanel panel){
  var box=new ComboBox{MaxWidth=700,DisplayMemberPath="Display",HorizontalAlignment=HorizontalAlignment.Left};var button=new Button{Content=UiI18n.T("还是这个问题：追加当前现场","Same Issue: Append Snapshot"),HorizontalAlignment=HorizontalAlignment.Left};var tip=new TextBlock{TextWrapping=TextWrapping.Wrap};var row=new StackPanel{Visibility=Visibility.Collapsed};row.Children.Add(tip);row.Children.Add(box);row.Children.Add(button);panel.Children.Add(row);var matches=new List<FeedbackEntry>();
  void Update(){var cat=category.SelectedValue as string;var list=matches.Where(r=>string.IsNullOrEmpty(cat)||r.categoryId==cat).ToArray();row.Visibility=list.Length>0&&boundIssue==null?Visibility.Visible:Visibility.Collapsed;box.ItemsSource=list;box.SelectedIndex=list.Length==1?0:-1;tip.Text=UiI18n.T($"此目标、地图与步骤有 {list.Length} 张相关单，请核对原问题；若不同，仍用下方提交新单。",$"{list.Length} related ticket(s) found for this target/map. Append if identical, or submit a new ticket below.");button.IsEnabled=box.SelectedItem!=null;}
  box.SelectionChanged+=(_,_)=>button.IsEnabled=box.SelectedItem!=null;category.SelectionChanged+=(_,_)=>Update();
  Loaded+=async(_,_)=>{try{if(draft.openedFiles==null||!draft.openedFiles.TryGetValue("fixed-guide-status.json",out var bytes))return;using var doc=JsonDocument.Parse(bytes);var id=Field(doc.RootElement,"current");var mod=Field(doc.RootElement,"module");var map=Field(draft.openedSnapshot,"map");if(id==null||map==null||mod==null)return;matches=await Task.Run(()=>Related(store,id,map,mod));if(IsVisible)Update();}catch(Exception ex){status.Text=UiI18n.T("未能查询相关反馈；仍可提交独立反馈。","Could not look up related tickets; you can still submit a standalone report. ")+ex.Message;}};
  button.Click+=async(_,_)=>{if(submitting||submitted||IsRetestSubmission||box.SelectedItem is not FeedbackEntry e)return;submitting=true;row.IsEnabled=false;submit.IsEnabled=false;try{
   var report=Path.Combine(store.Root,e.id,"report.json");var hash=Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(report)));var attempt=Guid.NewGuid().ToString("N");var folder=Path.GetDirectoryName(report)!;var body=string.IsNullOrWhiteSpace(description.Text)?UiI18n.T("正常游玩中再次遇到原问题。","Encountered the same issue again during normal play."):description.Text.Trim();var state=snapshot();var sink=new FeedbackStore(Path.Combine(folder,"retests",attempt,"evidence"));var ev=await sink.Save("问题",body,draft,state,goal(),Hud.Root);var path=Path.GetRelativePath(folder,ev.folder).Replace('\\','/');int? slot=draft.openedSnapshot.TryGetProperty("saveSlot",out var v)&&v.TryGetInt32(out var n)?n:null;
   bridge.ConfirmUserResult(new(attempt,"user-result",e.id,DateTimeOffset.UtcNow,outcome:"fail",body:body,reportSha256:hash),path,bridge.RuntimeVersions(),slot);submitted=true;submit.IsEnabled=false;description.IsReadOnly=true;status.Text=UiI18n.T($"现场已追加到 #{e.id}，原单已回到待处理，没有新建反馈。",$"Snapshot appended to #{e.id}; reopened without creating a duplicate.");Refresh();
  }catch(Exception ex){status.Text=UiI18n.T("追加未完成：","Append failed: ")+ex.Message;}finally{submitting=false;row.IsEnabled=!submitted;submit.IsEnabled=!submitted&&catalog.CanSubmit(description.Text,category.SelectedValue as string);}};
 }
}
