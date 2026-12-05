using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Text.Json;
namespace GuideTestHud;
static class EncounterGuidance {
 public static Dictionary<string,string> Load(){
  using var d=JsonDocument.Parse(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/encounter-guidance.json")));
  return d.RootElement.GetProperty("profiles").EnumerateArray().SelectMany(p=>p.GetProperty("stepIds").EnumerateArray().Select(s=>(id:s.GetString()!,hint:p.GetProperty("hint").GetString()!))).ToDictionary(p=>p.id,p=>p.hint);
 }
}
