using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Text.Json;
namespace GuideTestHud;
sealed record DoorSource(string id,string map,float[] position,float yaw,float halfWidth,float height,string openFlag,bool staticBarrier=false,float[]? rotation=null,float halfDepth=0.25f);
sealed record DoorLibrary(int schemaVersion,DoorSource[] links);
sealed record WorldDoor(string id,string map,float[] position,float yaw,float halfWidth,float height,string state,float[]? rotation=null,float halfDepth=0.25f);
static class DoorTopology {
 public static DoorSource[] Load()=>JsonSerializer.Deserialize<DoorLibrary>(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/door-links.json")))?.links??Array.Empty<DoorSource>();
 // Ticket 20261125-094028-da4c0c8a (P1 regression, Raya Lucaria door:14001552 / 56 closed doors corrupted on slot 1):
 // The legacy disk latch (data/door-latch.json, originally added 2026-10-20 for Stormveil door:10000562 which was removed
 // the same day in bd602eb as a freely openable door) persisted opened doors solely by saveSlot and overrode live memory
 // flags reading false back to "open". Whenever a player entered NG+2, reloaded a backup save, or loaded a late-game
 // retest snapshot on the same slot, every previously opened door stayed falsely latched "open" and routed straight into
 // closed shortcut doors. Every non-static door in door-links.json has a persistent CSFD4VirtualMemoryFlag openFlag read
 // live from game memory, so Resolve() must NEVER override a live false/unknown flag using stale disk latch state.
 static readonly object latchGate=new();
 static Dictionary<string,HashSet<string>>? latch;
 internal static string LatchFile=Path.Combine(Hud.Root,"data/door-latch.json");
 static Dictionary<string,HashSet<string>> Latch(){
  if(latch!=null)return latch;
  try{latch=File.Exists(LatchFile)?JsonSerializer.Deserialize<Dictionary<string,HashSet<string>>>(File.ReadAllText(LatchFile))??new():new();}catch{latch=new();}
  return latch;
 }
 static void SaveLatch(Dictionary<string,HashSet<string>> l){try{var tmp=LatchFile+".tmp";File.WriteAllText(tmp,JsonSerializer.Serialize(l));File.Move(tmp,LatchFile,true);}catch{}}
 public static void ClearSlot(int slot){
  lock(latchGate){var l=Latch();if(!l.Remove(slot.ToString()))return;SaveLatch(l);}
 }
 internal static (string file,Dictionary<string,HashSet<string>>? cache) SwapLatchForTest(string tempFile){
  lock(latchGate){var prev=(LatchFile,latch);LatchFile=tempFile;latch=null;return prev;}
 }
 internal static void RestoreLatchForTest((string file,Dictionary<string,HashSet<string>>? cache) prev){
  lock(latchGate){LatchFile=prev.file;latch=prev.cache;}
 }
 public static WorldDoor Resolve(DoorSource door,JsonElement sample){
  var state="unknown";
  if(door.staticBarrier)state="closed";
  else if(sample.TryGetProperty("flags",out var f)&&f.TryGetProperty(door.openFlag,out var v)&&v.ValueKind is JsonValueKind.True or JsonValueKind.False)state=v.GetBoolean()?"open":"closed";
  return new(door.id,door.map,door.position,door.yaw,door.halfWidth,door.height,state,door.rotation,door.halfDepth);
 }
 public static void Tests(){
  var d=new DoorSource("door","map",new float[]{0,0,0},0,2,4,"1");
  foreach(var pair in new[]{("{}","unknown"),("{\"flags\":{\"1\":false}}","closed"),("{\"flags\":{\"1\":true}}","open")}){
   using var doc=JsonDocument.Parse(pair.Item1);if(Resolve(d,doc.RootElement).state!=pair.Item2)throw new Exception("Door state mapping failed");
  }
  var keepFile=LatchFile;var keep=latch;LatchFile=Path.Combine(Path.GetTempPath(),"door-latch-test-"+Guid.NewGuid().ToString("N")+".json");latch=null;
  try{
   File.WriteAllText(LatchFile,"{\"1\":[\"door:14001552\",\"door\"],\"2\":[\"door\",\"door:10001560\",\"door:10001566\"]}");
   using var opened=JsonDocument.Parse("{\"saveSlot\":2,\"flags\":{\"1\":true}}");
   using var reset=JsonDocument.Parse("{\"saveSlot\":2,\"flags\":{\"1\":false}}");
   using var unknown=JsonDocument.Parse("{\"saveSlot\":2,\"flags\":{}}");
   if(Resolve(d,opened.RootElement).state!="open")throw new Exception("Live open door did not resolve open");
   if(Resolve(d,reset.RootElement).state!="closed")throw new Exception("Live closed door was overridden by stale latch");
   if(Resolve(d,unknown.RootElement).state!="unknown")throw new Exception("Unknown door flag was overridden by stale latch");
   if(Resolve(d with{staticBarrier=true},opened.RootElement).state!="closed")throw new Exception("Static barrier resolved open");
   foreach(var (map,id,flag) in new[]{("m14_00_00_00","door:14001552","14008552"),("m10_00_00_00","door:10001560","10000560"),("m10_00_00_00","door:10001566","10000566")}){
    var shortcut=d with{id=id,openFlag=flag,map=map};
    foreach(var (reads,expected) in new[]{("{}","unknown"),("{\""+flag+"\":false}","closed"),("{\""+flag+"\":true}","open")}){
     using var shot=JsonDocument.Parse("{\"saveSlot\":1,\"flags\":"+reads+"}");
     if(Resolve(shortcut,shot.RootElement).state!=expected)throw new Exception("Shortcut door reused stale slot latch: "+id);
    }
   }
   ClearSlot(2);
   using var docAfterClear=JsonDocument.Parse(File.ReadAllText(LatchFile));
   if(docAfterClear.RootElement.TryGetProperty("2",out _))throw new Exception("ClearSlot did not remove legacy slot latch");
   if(!docAfterClear.RootElement.TryGetProperty("1",out _))throw new Exception("ClearSlot affected another save slot");
  }finally{try{File.Delete(LatchFile);}catch{}LatchFile=keepFile;latch=keep;}
 }
}
