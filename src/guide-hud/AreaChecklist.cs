using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
namespace GuideTestHud;
static class AreaChecklist {
 static List<JsonElement>? cached;
 static JsonElement? Area(string map){
  if(cached==null){cached=new();foreach(var name in new[]{"fort-haight","mistwood-ruins"}){var p=Path.GetFullPath(Path.Combine(Hud.Root,"../elden-ring-kb/areas/"+name+".json"));if(!File.Exists(p))continue;using var d=JsonDocument.Parse(File.ReadAllText(p));cached.Add(d.RootElement.Clone());}}
  foreach(var area in cached)if(area.GetProperty("map").GetString()==map)return area;return null;
 }
 public static string[] Flags(string map)=>Area(map) is JsonElement a?a.GetProperty("required").EnumerateArray().Select(x=>x.GetProperty("flag").GetString()!).ToArray():Array.Empty<string>();
 public static string Context(string map,JsonElement sample){
  var policy=File.ReadAllText(Path.Combine(Hud.Root,"data/collection-policy.json"));
  var notesPath=Path.Combine(Hud.Root,"data/location-notes.json");
  if(File.Exists(notesPath)){using var notes=JsonDocument.Parse(File.ReadAllText(notesPath));if(notes.RootElement.TryGetProperty(map,out var local))policy+="\n已核对的局部点位说明（非完整区域清单）："+local.GetRawText();}
  if(Area(map) is not JsonElement a)return policy+"\n此区尚无已核对的场所级固定拾取清单。先研究并核对候选点，不能只列重要奖励或声明全收集。";
  return policy+"\n"+a.GetRawText()+"\n各固定点当前读数："+JsonSerializer.Serialize(Flags(map).ToDictionary(x=>x,x=>State(sample,x)));
 }
 static bool? State(JsonElement sample,string id)=>sample.ValueKind==JsonValueKind.Object&&sample.TryGetProperty("flags",out var f)&&f.TryGetProperty(id,out var v)&&v.ValueKind is JsonValueKind.True or JsonValueKind.False?v.GetBoolean():null;
 public static void CheckExit(GoalPlan plan,string map,JsonElement sample,IEnumerable<string> alreadyPlanned){
  var flags=Flags(map);if(flags.Length==0)return;
  if(plan.mode is "flag_true" or "all_flags_true" && plan.target.Split(',').Any(flags.Contains))return;
  var covered=alreadyPlanned.ToHashSet();var missing=flags.Where(id=>State(sample,id)!=true&&!covered.Contains(id)).ToArray();
  if(missing.Length>0)throw new Exception("当前区域还有未核对或未安排的固定拾取，先补齐再离开："+string.Join(",",missing));
 }
 public static void Tests(){
  const string map="m60_46_36_00";var ids=Flags(map);if(ids.Length!=7)throw new Exception("Fort checklist incomplete");
  var sample=JsonSerializer.SerializeToElement(new{flags=ids.ToDictionary(x=>x,x=>true)});
  var leave=new GoalPlan("返回肯尼斯处领取报酬","flag_true","400221","来源","");CheckExit(leave,map,sample,Array.Empty<string>());
  var missing=JsonSerializer.SerializeToElement(new{flags=ids.ToDictionary(x=>x,x=>x!="1046367000")});
  var rejected=false;try{CheckExit(leave,map,missing,Array.Empty<string>());}catch{rejected=true;}if(!rejected)throw new Exception("Skipped smithing stone");
  CheckExit(leave,map,missing,new[]{"1046367000"});
  CheckExit(leave with{target="1046367000"},map,missing,Array.Empty<string>());
  File.WriteAllText(Path.Combine(Hud.Root,"area-checklist-tests.json"),"{\"passed\":4,\"failed\":0}");
 }
}
