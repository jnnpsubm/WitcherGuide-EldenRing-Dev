using System;
using System.IO;
using System.Linq;
using System.Text.Json;
namespace GuideTestHud;
static class LinkedLiftRoutes {
 internal static bool Supports(WorldTarget target,string map){
  var file=Path.Combine(Hud.Root,"data/guides/linked-lift-routes.json");if(!File.Exists(file))return false;
  using var data=JsonDocument.Parse(File.ReadAllText(file));
  string World(string m)=>m.StartsWith("m60_")||m.StartsWith("m61_")?m[..3]+"_00_00_00":m;
  var targetMap=World(target.map);var here=World(map);var point=target.position;
  if(targetMap!=target.map){var o=WorldMapFrame.Origin(target.map);point=new[]{point[0]+o[0],point[1],point[2]+o[2]};}
  foreach(var row in data.RootElement.GetProperty("routes").EnumerateArray()){
   var from=row.GetProperty("fromMap").GetString();var to=row.GetProperty("toMap").GetString();
   if(targetMap!=to||here!=from&&here!=to||!row.GetProperty("goalIds").EnumerateArray().Any(x=>x.GetString()==target.id))continue;
   var bounds=row.GetProperty("targetBounds");if(Enumerable.Range(0,3).All(i=>point[i]>=bounds.GetProperty("min")[i].GetSingle()&&point[i]<=bounds.GetProperty("max")[i].GetSingle()))return true;
  }return false;
 }
}
