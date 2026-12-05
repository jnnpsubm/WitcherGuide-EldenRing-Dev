using System;
using System.IO;
using System.Linq;
using System.Text.Json;
namespace GuideTestHud;
sealed class MechanismRevision {
 readonly (string map,string flag)[] flags;
 string pending="",accepted="";int count;
 public long Revision{get;private set;}
 public MechanismRevision(){
  try{using var d=JsonDocument.Parse(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/catacomb-levers.json")));flags=d.RootElement.GetProperty("records").EnumerateArray().Select(r=>(r.GetProperty("map").GetString()!,r.GetProperty("flag").GetString()!)).ToArray();}catch{flags=Array.Empty<(string,string)>();}
 }
 public string[] WatchIds(string map)=>flags.Where(f=>f.map==map).Select(f=>f.flag).Distinct().ToArray();
 internal static string TopologyScope(string map){
  if(map is "m12_02_00_00" or "m12_07_00_00")return "siofra-nokron-shared";
  if(map.Length==12&&(map.StartsWith("m60_")||map.StartsWith("m61_"))&&int.TryParse(map.AsSpan(10,2),out var version))return map[..3]+":phase:"+(version/16);
  return map;
 }
 public void Update(string map,JsonElement sample,WorldLift[] lifts,TraversalLadder[] ladders){
  string Read(string id)=>sample.TryGetProperty("flags",out var f)&&f.TryGetProperty(id,out var v)&&v.ValueKind is JsonValueKind.True or JsonValueKind.False?v.GetBoolean()?"1":"0":"?";
  var scope=TopologyScope(map);
  Observe(scope+"|"+string.Join(',',WatchIds(map).Select(id=>id+":"+Read(id)))+"|"+string.Join(',',lifts.Where(l=>TopologyScope(l.map)==scope||l.stateOnly&&l.otherMap!=null&&TopologyScope(l.otherMap)==scope).OrderBy(l=>l.id).Select(l=>l.id+":"+l.state+":"+l.dockState))+"|"+string.Join(',',ladders.Where(l=>TopologyScope(l.map)==scope).Select(l=>l.id).OrderBy(x=>x)));
 }
 internal void Observe(string value){if(value!=pending){pending=value;count=1;}else count++;if(count>=3&&accepted!=value){accepted=value;Revision++;}}
 static void MapBoundaryTests(){
  var r=new MechanismRevision();var sample=JsonSerializer.SerializeToElement(new{flags=new System.Collections.Generic.Dictionary<string,bool>()});
  void Tile(string map){for(int i=0;i<3;i++)r.Update(map,sample,Array.Empty<WorldLift>(),Array.Empty<TraversalLadder>());}
  Tile("m60_49_37_00");var n=r.Revision;Tile("m60_50_37_00");Tile("m60_12_09_02");
  if(r.Revision!=n)throw new Exception("Ordinary overworld tile/LOD switch cleared valid route");
  Tile("m60_50_37_16");if(r.Revision!=n+1)throw new Exception("Changed world phase retained stale route");
  Tile("m14_00_00_00");if(r.Revision!=n+2)throw new Exception("Interior coordinate transition ignored");
 }
 public static void Tests(){NavigationHandoffs.Tests();MapBoundaryTests();var m=new MechanismRevision();m.Observe("closed");m.Observe("closed");m.Observe("closed");var n=m.Revision;m.Observe("open");m.Observe("closed");if(m.Revision!=n)throw new Exception("Transient mechanism sample invalidated route");m.Observe("open");m.Observe("open");m.Observe("open");if(m.Revision!=n+1)throw new Exception("Mechanism change retained stale route");m.Observe("closed");m.Observe("closed");m.Observe("closed");if(m.Revision!=n+2)throw new Exception("Reverse operation did not invalidate route");}
}
