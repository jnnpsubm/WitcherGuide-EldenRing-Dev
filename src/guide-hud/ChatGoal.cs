using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace GuideTestHud;
sealed class ChatGoal {
 public string Text{get;private set;}="";
 public bool HasGoal=>Text.Length>0;
 public bool RecognizedDestination=>IsBestialGoal(Text);
 public bool Arrived{get;private set;}
 public bool ManuallyAdvanced{get;private set;}
 DateTime lastRead=DateTime.MinValue;
 string lastExternalText="";
 public ChatGoal(){try{using var d=JsonDocument.Parse(File.ReadAllText(Path.Combine(Hud.Root,"hud-goal.json")));Text=d.RootElement.GetProperty("text").GetString()??"";lastExternalText=d.RootElement.GetProperty("externalText").GetString()??"";}catch{}}
 public void SetLocal(string text){SetText(text);Save();}
 void Save(){File.WriteAllText(Path.Combine(Hud.Root,"hud-goal.json"),JsonSerializer.Serialize(new {text=Text,externalText=lastExternalText}));}
 public static bool IsBestialGoal(string text)=>Regex.IsMatch(text.Replace("*",""),@"前往\s*野兽神殿");
 public void Refresh(){
  if((DateTime.UtcNow-lastRead).TotalSeconds<1)return;lastRead=DateTime.UtcNow;
  var file=Path.GetFullPath(Path.Combine(Hud.Root,"..","elden-codex","conversation.json"));
  try {using var doc=JsonDocument.Parse(File.ReadAllText(file));var latest=doc.RootElement.EnumerateArray().LastOrDefault(x=>x.GetProperty("Role").GetString()=="Codex");if(latest.ValueKind!=JsonValueKind.Object)return;var text=latest.GetProperty("Text").GetString()??"";if(text!=lastExternalText){lastExternalText=text;SetText(text);Save();}}catch(IOException){}catch(JsonException){}
 }
 public void SetText(string text){if(text==Text)return;Text=text;Arrived=false;ManuallyAdvanced=false;}
 public bool Observe(string map){var before=Arrived;if(RecognizedDestination&&(map=="m60_51_43_00"||map=="m60_25_21_01"))Arrived=true;return !before&&Arrived;}
 public string Hint=>ManuallyAdvanced?"已记录你的手动补推。当前这段建议的后续奖励检测还未接入，不会据此标记交付或获取完成。":Arrived?"已到达野兽神殿所在区域。接下来进殿激活赐福，与古兰格交谈，按当前聊天建议交付 1 个死根并核对奖励。交付与奖励尚未自动验证。":Text.Replace("**","").Replace("\n\n","\n");
 public string Status=>Arrived?"已到达 · 野兽神殿区域":RecognizedDestination?"当前目标 · 野兽神殿":"聊天建议已同步 · 到达条件待接入";
 public void Next(){ManuallyAdvanced=true;}
 public void Back(){ManuallyAdvanced=false;}
 public static void Tests(){
  var g=new ChatGoal();g.SetText("下一步：使用传送门前往 **野兽神殿**。");if(!g.RecognizedDestination)throw new Exception("Goal parsing");
  if(g.Observe("m60_46_38_00"))throw new Exception("Wrong area arrival");if(!g.Observe("m60_51_43_00"))throw new Exception("Arrival not detected");if(g.Observe("m60_51_43_00"))throw new Exception("Duplicate arrival");
  if(!g.Hint.Contains("尚未自动验证"))throw new Exception("Composite objective falsely completed");
  g.SetText("不要前往其他地点，先核对背包。");if(g.Arrived||g.RecognizedDestination)throw new Exception("New goal did not reset");
  g.Next();if(!g.Hint.Contains("手动补推"))throw new Exception("Manual fallback");g.Back();if(g.ManuallyAdvanced)throw new Exception("Undo");
  File.WriteAllText(Path.Combine(Hud.Root,"chat-goal-tests.json"),"{\"passed\":7,\"failed\":0}");
 }
}
