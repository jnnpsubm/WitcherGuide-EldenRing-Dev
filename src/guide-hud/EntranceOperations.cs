using System;
using System.IO;
using System.Linq;
using System.Text.Json;
namespace GuideTestHud;
sealed record EntranceRoom(string map,float[] position,float width,float depth,float height,float yaw);
sealed record EntranceOperation(string id,string[] stepIds,string map,float[] position,string instruction,string? openFlag=null,float? releaseBelow=null,float radius=35,AccessRegion? releaseRegion=null,EntranceRoom[]? releaseRooms=null,string? activeFlag=null,string? releaseFlag=null);
sealed record EntranceOperationLibrary(int schemaVersion,EntranceOperation[] operations);
static class EntranceOperations {
 public static EntranceOperation[] Load()=>JsonSerializer.Deserialize<EntranceOperationLibrary>(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/entrance-operations.json")))!.operations;
 public static WorldTarget[] Resolve(WorldTarget[] targets,JsonElement sample,EntranceOperation[] operations,out string hint){
  hint="";if(targets.Length==0)return targets;
  var map=sample.GetProperty("map").GetString()??"";
  foreach(var op in operations.Where(x=>x.stepIds.Contains(targets[0].id))){
   if(map!=op.map&&!(map.StartsWith("m60_")&&op.map.StartsWith("m60_")))continue;
   // Generated boss-fog stages apply only while the native entry fog is actually active
   // (common9005811 activeFlag); unknown/false keeps ordinary terrain navigation.
   if(op.activeFlag!=null&&!(sample.TryGetProperty("flags",out var af)&&af.TryGetProperty(op.activeFlag,out var av)&&av.ValueKind==JsonValueKind.True))continue;
   bool complete=op.openFlag!=null&&sample.TryGetProperty("flags",out var flags)&&flags.TryGetProperty(op.openFlag,out var f)&&f.ValueKind==JsonValueKind.True;
   // Native battle-start flag (common9005800 arg4) is set once the player has passed the fog.
   if(op.releaseFlag!=null&&sample.TryGetProperty("flags",out var rf)&&rf.TryGetProperty(op.releaseFlag,out var rv)&&rv.ValueKind==JsonValueKind.True)complete=true;
   if(op.releaseBelow!=null&&sample.TryGetProperty("position",out var p)){
    var here=new[]{p.GetProperty("x").GetSingle(),p.GetProperty("y").GetSingle(),p.GetProperty("z").GetSingle()};var there=(float[])op.position.Clone();
    if(map!=op.map){here=WorldPosition(map,here);there=WorldPosition(op.map,there);}
    var dx=here[0]-there[0];var dz=here[2]-there[2];complete|=here[1]<op.releaseBelow&&dx*dx+dz*dz<op.radius*op.radius;
   }
   if(op.releaseRegion is AccessRegion region&&sample.TryGetProperty("position",out var location)){
    var here=new[]{location.GetProperty("x").GetSingle(),location.GetProperty("y").GetSingle(),location.GetProperty("z").GetSingle()};var lo=(float[])region.min.Clone();var hi=(float[])region.max.Clone();
    bool compatible=map==region.map||map.StartsWith("m60_")&&region.map.StartsWith("m60_");
    if(compatible&&map!=region.map){here=WorldPosition(map,here);lo=WorldPosition(region.map,lo);hi=WorldPosition(region.map,hi);}
    // This releases only a navigation stage after the player enters the native
    // room. The objective still requires its original detector (e.g. boss kill).
    complete|=compatible&&Enumerable.Range(0,3).All(i=>here[i]>=lo[i]&&here[i]<=hi[i]);
   }
   if(op.releaseRooms is {Length:>0} rooms&&sample.TryGetProperty("position",out var roomLocation)){
    var here=new[]{roomLocation.GetProperty("x").GetSingle(),roomLocation.GetProperty("y").GetSingle(),roomLocation.GetProperty("z").GetSingle()};
    complete|=rooms.Any(room=>InsideRoom(map,here,room));
   }
   if(complete)continue;
   hint=op.instruction;return new[]{targets[0] with{map=op.map,position=op.position,kind="entrance_operation",continuation=null,bounds=null}};
  }return targets;
 }
 static bool InsideRoom(string map,float[] position,EntranceRoom room){
  if(position.Length!=3||room.position.Length!=3||position.Any(v=>!float.IsFinite(v))||room.position.Any(v=>!float.IsFinite(v))||!float.IsFinite(room.yaw)||!float.IsFinite(room.width)||!float.IsFinite(room.depth)||!float.IsFinite(room.height)||room.width<=0||room.depth<=0||room.height<=0)return false;
  if(map!=room.map&&!(map.StartsWith("m60_")&&room.map.StartsWith("m60_")))return false;
  var here=(float[])position.Clone();var center=(float[])room.position.Clone();
  if(map!=room.map){here=WorldPosition(map,here);center=WorldPosition(room.map,center);}
  var radians=room.yaw*Math.PI/180;var dx=here[0]-center[0];var dz=here[2]-center[2];
  var x=dx*Math.Cos(radians)-dz*Math.Sin(radians);var z=dx*Math.Sin(radians)+dz*Math.Cos(radians);
  return Math.Abs(x)<=room.width/2&&Math.Abs(z)<=room.depth/2&&here[1]>=center[1]&&here[1]<=center[1]+room.height;
 }
 static float[] WorldPosition(string map,float[] p){
  if(map.StartsWith("m60_")){var a=map[1..].Split('_').Select(int.Parse).ToArray();var scale=1<<(a[3]&15);p[0]+=(a[1]+.5f)*scale*256-128;p[2]+=(a[2]+.5f)*scale*256-128;}return p;
 }
 public static void Tests(){
  var t=new[]{new WorldTarget("loot","m60_39_41_00",new float[]{0,0,0},"item")};var ops=new[]{new EntranceOperation("door",new[]{"loot"},t[0].map,new float[]{1,2,3},"open","10")};
  foreach(var state in new[]{false,true}){var sample=JsonSerializer.SerializeToElement(new{map=t[0].map,flags=new System.Collections.Generic.Dictionary<string,bool>{{"10",state}}});var r=Resolve(t,sample,ops,out _);if((r[0].kind=="item")!=state)throw new Exception("Door operation released without opening");}
  var fog=ops[0] with{releaseRegion=new AccessRegion(t[0].map,new[]{8f,78.8f,24.4f},new[]{28f,90.8f,48.4f})};
  foreach(var c in new[]{(z:52f,y:80f,inside:false),(z:45f,y:80f,inside:true),(z:45f,y:99f,inside:false)}){
   var sample=JsonSerializer.SerializeToElement(new{map=t[0].map,position=new{x=18f,y=c.y,z=c.z},flags=new System.Collections.Generic.Dictionary<string,bool>{{"10",false}}});var r=Resolve(t,sample,new[]{fog},out _);if((r[0].kind=="item")!=c.inside)throw new Exception("Fog entrance stage ignored native room bounds or height");
  }
  var nativeRooms=new[]{new EntranceRoom("m31_15_00_00",new[]{14.747f,-32.95f,-114.961f},53.83f,73.8f,20,18.06f),new EntranceRoom("m31_15_00_00",new[]{19.168f,-32.95f,-78.946f},7.83f,3.8f,20,9.575f)};
  foreach(var c in new[]{(p:new[]{19.871f,-28.254f,-75.226f},inside:false),(p:new[]{19.168f,-28.8f,-78.946f},inside:true),(p:new[]{30.939f,-29.33f,-99.891f},inside:true),(p:new[]{30.939f,0f,-99.891f},inside:false)})
   if(nativeRooms.Any(room=>InsideRoom("m31_15_00_00",c.p,room))!=c.inside)throw new Exception("Native rotated boss room must distinguish exterior, entry, interior and wrong height");
  if(InsideRoom("m31_00_00_00",new[]{19.168f,-28.8f,-78.946f},nativeRooms[1]))throw new Exception("Native room leaked across maps");
  var grove=new EntranceRoom("m31_03_00_00",new[]{-117.487f,85.536f,79.109f},49,45.84f,9,-39.7f);
  var boss=new EntranceOperation("fog",new[]{"loot"},t[0].map,new float[]{1,2,3},"fog","10",activeFlag:"11",releaseFlag:"12");
  foreach(var c in new[]{(a:(bool?)null,r:false,item:true),(a:false,r:false,item:true),(a:true,r:false,item:false),(a:true,r:true,item:true)}){var fl=new System.Collections.Generic.Dictionary<string,bool>{{"10",false},{"12",c.r}};if(c.a is bool av2)fl["11"]=av2;var sample=JsonSerializer.SerializeToElement(new{map=t[0].map,position=new{x=50f,y=50f,z=50f},flags=fl});var res=Resolve(t,sample,new[]{boss},out _);if((res[0].kind=="item")!=c.item)throw new Exception("Boss fog stage ignored native active/battle flags");}
  if(InsideRoom(grove.map,new[]{-97.11467f,89.89591f,65.82203f},grove)||!InsideRoom(grove.map,new[]{-120.769f,88.181f,80.797f},grove))throw new Exception("Fog release must cover the full native arena, not just the narrow entry trigger");
 }
}
