using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
namespace GuideTestHud;
sealed partial class Hud {
 static JsonElement[]? cachedSafetyPolicies;
 static JsonElement[] SafetyPolicies(){if(cachedSafetyPolicies!=null)return cachedSafetyPolicies;try{using var d=JsonDocument.Parse(File.ReadAllText(Path.Combine(Root,"data/guides/route-safety-policy.json")));return cachedSafetyPolicies=d.RootElement.GetProperty("checkpoints").EnumerateArray().Select(x=>x.Clone()).ToArray();}catch{return Array.Empty<JsonElement>();}}
 string lastRouteSafetyKey="";
 readonly TextBlock safetyWarning=new(){TextWrapping=TextWrapping.Wrap,Foreground=Brushes.Orange,Margin=new Thickness(0,5,0,5),Visibility=Visibility.Collapsed};
 Button? safetyButton;
 void AddRouteSafety(StackPanel panel){
  var b=new Button{Content=UiI18n.T("机关／不可逆检查","Safety & Progression Check"),HorizontalAlignment=HorizontalAlignment.Left,Margin=new Thickness(0,3,0,3)};safetyButton=b;
  b.Click+=(_,_)=>{var entries=SafetyPolicies();var text=UiI18n.T("尚不能确认王城或 DLC 全收集完成。此页的地区提醒已启用；具体晚期机关顺序及逐件受影响清单仍待编排。\n\n","Progression safety reminders active:\n\n")+string.Join("\n\n",entries.Select(e=>{var id=e.TryGetProperty("id",out var idEl)?idEl.GetString():null;var (t,w)=UiI18n.TranslateSafetyPolicy(id,e.GetProperty("title").GetString()??"",e.GetProperty("warning").GetString()??"");return t+"\n"+w;}));
   var path=Path.Combine(Root,"data/guides/whole-guide-traversal-audit.json");if(File.Exists(path)){using var audit=JsonDocument.Parse(File.ReadAllText(path));var a=audit.RootElement;var counts=a.GetProperty("legCounts");text+=$"\n\n全攻略静态检查：{a.GetProperty("modules")} 章，{a.GetProperty("steps")} 步。\n静态连通 {counts.GetProperty("static_connected")} 段；含跳跃／下落 {counts.GetProperty("candidate_requires_live_check")} 段；未连通 {counts.GetProperty("navmesh_disconnected")} 段；跨地图待核对 {counts.GetProperty("cross_map_access_review")} 段；端点需核对 {counts.GetProperty("endpoint_off_navmesh")} 段；缺缓存 {counts.GetProperty("cache_missing")} 段\n静态连通不代表已验证机关状态或现场通路。";}
   MessageBox.Show(this,text,UiI18n.T("机关与不可逆操作检查","Safety & Irreversible Check"),MessageBoxButton.OK,MessageBoxImage.Warning);
  };panel.Children.Add(b);panel.Children.Add(safetyWarning);
 }
 void UpdateRouteSafety(string currentMap){var k=currentMap+"|"+UiI18n.Language;if(k==lastRouteSafetyKey)return;lastRouteSafetyKey=k;var warnings=SafetyPolicies().Where(e=>e.GetProperty("maps").EnumerateArray().Any(m=>m.GetString()==currentMap)).Select(e=>{var id=e.TryGetProperty("id",out var idEl)?idEl.GetString():null;var (t,w)=UiI18n.TranslateSafetyPolicy(id,e.GetProperty("title").GetString()??"",e.GetProperty("warning").GetString()??"");return t+": "+w;}).ToArray();HudUiPerf.SetText(safetyWarning,string.Join("\n",warnings));HudUiPerf.SetVisibility(safetyWarning,warnings.Length>0?Visibility.Visible:Visibility.Collapsed);}
}
