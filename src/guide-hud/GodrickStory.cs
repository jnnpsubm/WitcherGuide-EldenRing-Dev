using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
namespace GuideTestHud;
sealed record StoryCheck(string title,string[] flags,string instruction);
sealed record GodrickStoryData(int schemaVersion,string[] sources,StoryCheck[] before,StoryCheck[] after,string afterReminder,string limitation);
static class GodrickStory {
 internal static readonly GodrickStoryData Data=JsonSerializer.Deserialize<GodrickStoryData>(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/godrick-story-checklist.json")))!;
 internal static bool Relevant(string module)=>module is "stormveil.godrick" or "liurnia.cliffs";
 internal static string[] Flags(string module)=>Relevant(module)?Data.before.Concat(Data.after).SelectMany(x=>x.flags).Append("10000800").Distinct().ToArray():Array.Empty<string>();
 internal static bool Done(StoryCheck row,JsonElement sample)=>sample.TryGetProperty("flags",out var flags)&&row.flags.Length>0&&row.flags.All(id=>flags.TryGetProperty(id,out var v)&&v.ValueKind==JsonValueKind.True);
 internal static void Tests(){
  var row=new StoryCheck("test",new[]{"1","2"},"");
  if(Done(row,JsonSerializer.SerializeToElement(new{flags=new{}})))throw new Exception("Unknown story flag completed dialogue");
  using var partial=JsonDocument.Parse("{\"flags\":{\"1\":true,\"2\":false}}");using var full=JsonDocument.Parse("{\"flags\":{\"1\":true,\"2\":true}}");
  if(Done(row,partial.RootElement)||!Done(row,full.RootElement))throw new Exception("Story dialogue group completion failed");
  if(Flags("stormveil.godrick").Length==0||Flags("liurnia.cliffs").Length==0||Flags("stormveil.basement").Length!=0)throw new Exception("Story checklist leaked beyond its authored visits");
 }
}
sealed partial class Hud {
 readonly Expander godrickStoryPanel=new(){Visibility=Visibility.Collapsed,Foreground=Brushes.LightGoldenrodYellow,Margin=new Thickness(0,5,0,5)};
 readonly TextBlock godrickStoryText=new(){TextWrapping=TextWrapping.Wrap,FontSize=12,Foreground=Brushes.LightGray};
 void AddGodrickStory(StackPanel grid){godrickStoryPanel.Content=new ScrollViewer{Content=godrickStoryText,MaxHeight=240,VerticalScrollBarVisibility=ScrollBarVisibility.Auto};grid.Children.Add(godrickStoryPanel);}
 void UpdateGodrickStory(JsonElement sample){
  if(!GodrickStory.Relevant(fixedGuide.Module.id)){godrickStoryPanel.Visibility=Visibility.Collapsed;return;}
  var boss=GodrickStory.Done(new("",new[]{"10000800"},""),sample);var data=GodrickStory.Data;var rows=boss?data.after:data.before;var pending=rows.FirstOrDefault(x=>!GodrickStory.Done(x,sample));
  godrickStoryPanel.Visibility=Visibility.Visible;
  godrickStoryPanel.Header=(boss?"战后圆桌":"战前圆桌")+$" · 已确认 {rows.Count(x=>GodrickStory.Done(x,sample))}/{rows.Length} · 展开剧情顺序";
  godrickStoryPanel.ToolTip=pending?.instruction??"本轮已确认的交谈均完成";
  godrickStoryText.Text=(boss?data.afterReminder:"建议先完成本轮圆桌初访，再回深处小房间挑战葛瑞克；已完成项自动标记，提醒不会锁住攻略。")+"\n\n"+string.Join("\n\n",rows.Select(x=>(GodrickStory.Done(x,sample)?"✓ 已确认 · ":"○ 待核对 · ")+x.title+"\n"+x.instruction))+"\n\n"+(boss?"战前未确认事项仍可顺路核对："+string.Join("、",data.before.Where(x=>!GodrickStory.Done(x,sample)).Select(x=>x.title))+"\n":"")+data.limitation;
  if(pending!=null)hint.Text+="\n"+(boss?"战后圆桌接续：":"战前剧情建议：")+pending.title+"（展开上方剧情顺序查看）";
 }
}
