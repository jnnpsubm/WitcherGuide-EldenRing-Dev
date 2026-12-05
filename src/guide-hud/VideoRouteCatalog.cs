using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Text.Json;
namespace GuideTestHud;

// Source-reviewed video/field routes are an explicit first-delivery layer.
// They don't assert baked connectivity, completion flags, or field acceptance.
static class VideoRouteCatalog {
 internal static OfflineRoute? Resolve(string root,WorldTarget[] targets,IReadOnlyDictionary<string,bool?> flags,int? characterSlot=null){
  if(targets.Length==0)return null;
  var catalog=Path.Combine(root,"data/guides/video-route-catalog.json");if(!File.Exists(catalog))return null;
  if(new FileInfo(catalog).Length>262144)throw new InvalidDataException("Oversize video route catalog");
  using var doc=JsonDocument.Parse(File.ReadAllBytes(catalog));var top=doc.RootElement;
  if(top.GetProperty("schemaVersion").GetInt32()!=1)throw new InvalidDataException("Video route catalog schema");
  var goal=targets[0];var world=goal.map.StartsWith("m60_")||goal.map.StartsWith("m61_")?goal.map[..3]+"_00_00_00":goal.map;
  foreach(var row in top.GetProperty("routes").EnumerateArray()){
   if(!row.GetProperty("enabled").GetBoolean()||row.GetProperty("goalId").GetString()!=goal.id)continue;
   if(row.TryGetProperty("characterSlot",out var slot)&&characterSlot!=slot.GetInt32())continue;
   if(row.GetProperty("validationState").GetString()!="awaiting_field")throw new InvalidDataException("Video route acceptance state");
   if(row.GetProperty("requiredFlags").EnumerateArray().Any(x=>!flags.TryGetValue(x.GetString()!,out var v)||v!=true))return null;
   if(row.GetProperty("forbiddenFlags").EnumerateArray().Any(x=>flags.TryGetValue(x.GetString()!,out var v)&&v==true))return null;
   var rel=row.GetProperty("file").GetString()!;var basePath=Path.GetFullPath(Path.Combine(root,"data/guides"))+Path.DirectorySeparatorChar;
   var path=Path.GetFullPath(Path.Combine(basePath,rel));if(Path.IsPathRooted(rel)||!path.StartsWith(basePath,StringComparison.OrdinalIgnoreCase))throw new InvalidDataException("Video route path escape");
   if(new FileInfo(path).Length>190000)throw new InvalidDataException("Oversize video route");
   var bytes=File.ReadAllBytes(path);if(bytes.Length>190000||Convert.ToHexStringLower(SHA256.HashData(bytes))!=row.GetProperty("sha256").GetString())throw new InvalidDataException("Video route source mismatch");
   var route=JsonSerializer.Deserialize<OfflineRoute>(bytes)??throw new InvalidDataException("Empty video route");
   bool Vec(float[]? v)=>v is {Length:3}&&v.All(float.IsFinite);
   var kinds=new[]{"walk_gap","entrance","step_jump","jump","mount_jump","drop","drop_move","ladder","lift_a","lift_b","spring"};
   if(route.goalId!=goal.id||route.map!=world||route.points.Length<2||route.points.Length>2048||route.actions.Length>2047||!Vec(route.target)||route.points.Any(p=>!Vec(p))||route.actions.Any(a=>!Vec(a.from)||!Vec(a.to)||!kinds.Contains(a.kind)))throw new InvalidDataException("Video route wire contract");
   var target=(float[])goal.position.Clone();if(world!=goal.map){var origin=WorldMapFrame.Origin(goal.map);for(int i=0;i<3;i++)target[i]+=origin[i];}
   double Dist(float[] a,float[] b)=>Math.Sqrt(a.Zip(b,(x,y)=>(double)(x-y)*(x-y)).Sum());
   if(Dist(route.target,target)>1.5||Dist(route.points[^1],route.target)>.01)throw new InvalidDataException("Video route wrong terminal");
   return route;
  }
  return null;
 }
}
