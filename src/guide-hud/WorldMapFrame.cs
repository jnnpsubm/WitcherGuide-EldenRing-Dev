using System;
using System.Collections.Concurrent;
using System.Linq;
namespace GuideTestHud;

// Runtime BlockId prints version bits as decimal: _16 is file variant _10.
// V44 cannot rebase that suffix. Adapt outgoing render data only; planning stays global.
static class WorldMapFrame {
 static readonly ConcurrentDictionary<string,(float x,float z)> OriginCache=new(StringComparer.Ordinal);
 internal static WorldTarget[] AlignWithRoute(string map,WorldTarget[] targets,OfflineRoute? route){
  var world=map.StartsWith("m60_")||map.StartsWith("m61_")?map[..3]+"_00_00_00":map;
  if(targets.Length==0||route==null||route.goalId!=targets[0].id||route.map!=world)return targets;
  // The current interaction can be in the same map as the eventual goal.
  // Align only outgoing render data: the logical target still drives replans
  // and completion. The native renderer compares both target and frame.
  return new[]{targets[0] with{map=route.map,position=route.target,bounds=null}};
 }
 internal static (float x,float z) OriginXZ(string map){
  if(OriginCache.TryGetValue(map,out var cached))return cached;
  var p=map[1..].Split('_').Select(int.Parse).ToArray();
  var lod=p[3]>=16?p[3]&15:p[3];
  if(lod>2)throw new ArgumentException("Unsupported map scale");
  var scale=1<<lod;
  var value=((p[1]+.5f)*scale*256-128,(p[2]+.5f)*scale*256-128);
  OriginCache[map]=value;
  return value;
 }
 internal static bool TryOriginXZ(string map,out float x,out float z){
  try{var v=OriginXZ(map);x=v.x;z=v.z;return true;}catch{x=0;z=0;return false;}
 }
 internal static float[] Origin(string map){
  var (x,z)=OriginXZ(map);
  return new[]{x,0f,z};
 }
 internal static (WorldTarget[],OfflineRoute?) ForV44(string map,WorldTarget[] targets,OfflineRoute? route){
  if(map.Length!=12||!(map.StartsWith("m60_")||map.StartsWith("m61_"))||!int.TryParse(map.AsSpan(10,2),out var version)||version<16)return(targets,route);
  var origin=Origin(map);var world=map[..3]+"_00_00_00";
  float[] Local(float[] p)=>new[]{p[0]-origin[0],p[1],p[2]-origin[2]};
  float[] TargetLocal(string source,float[] p){var o=Origin(source);return Local(new[]{p[0]+o[0],p[1],p[2]+o[2]});}
  var adapted=targets.Select(t=>t.map.StartsWith(map[..4],StringComparison.Ordinal)?t with{
   map=world,position=TargetLocal(t.map,t.position),
   bounds=t.bounds==null?null:new AccessRegion(world,TargetLocal(t.bounds.map,t.bounds.min),TargetLocal(t.bounds.map,t.bounds.max))
  }:t).ToArray();
  var output=route?.map==world?route with{target=Local(route.target),points=route.points.Select(Local).ToArray(),actions=route.actions.Select(a=>a with{from=Local(a.from),to=Local(a.to)}).ToArray()}:route;
  return(adapted,output);
 }
 internal static void Tests(){
  var academy=new[]{new WorldTarget("academy","m14_00_00_00",new[]{1f,50f,2f},"item")};var stage=new OfflineRoute("academy","m60_00_00_00",new[]{8854f,321f,11719f},new[]{new[]{9070f,271f,11482f}},1,1,Array.Empty<OfflineAction>());
  var staged=AlignWithRoute("m60_35_45_00",academy,stage);if(staged[0].map!=stage.map||!staged[0].position.SequenceEqual(stage.target)||academy[0].map!="m14_00_00_00")throw new Exception("Cross-map transport render target lost frame or changed planner target");
  if(AlignWithRoute("m60_35_45_00",academy,stage with{goalId="other"})[0].map!="m14_00_00_00")throw new Exception("Another goal's route adapted the current marker");
  var sameMap=new[]{new WorldTarget("academy","m60_35_45_00",new[]{1f,50f,2f},"item")};
  var portal=AlignWithRoute("m60_35_45_00",sameMap,stage);
  if(portal[0].map!=stage.map||!portal[0].position.SequenceEqual(stage.target)||sameMap[0].map!="m60_35_45_00")throw new Exception("Same-map interaction stage kept the distant render marker or mutated the logical goal");
  if(!Origin("m60_45_36_16").SequenceEqual(Origin("m60_45_36_00")))throw new Exception("Map phase treated as LOD");
  if(!Origin("m60_22_18_17").SequenceEqual(Origin("m60_22_18_01")))throw new Exception("Phase LOD1 mismatch");
  var t=new[]{new WorldTarget("test","m60_45_36_00",new[]{-41f,-64f,79f},"entrance")};
  var r=new OfflineRoute("test","m60_00_00_00",new[]{11479f,-64f,9295f},new[]{new[]{11546f,-15f,9228f},new[]{11479f,-64f,9295f}},1,0,new[]{new OfflineAction(new[]{11546f,-15f,9228f},new[]{11479f,-64f,9295f},"drop_move")});
  var(a,b)=ForV44("m60_45_36_16",t,r);
  if(a[0].map!="m60_00_00_00"||!a[0].position.SequenceEqual(new[]{-41f,-64f,79f})||!b!.target.SequenceEqual(a[0].position)||!b.points[0].SequenceEqual(new[]{26f,-15f,12f})||!b.actions[0].from.SequenceEqual(b.points[0]))throw new Exception("V44 phase render frame mismatch");
  if(r.points[0][0]!=11546||t[0].map!="m60_45_36_00")throw new Exception("Renderer adaptation mutated planner data");
 }
}
