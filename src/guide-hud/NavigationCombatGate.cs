using System;
using System.Text.Json;
namespace GuideTestHud;
// Uses the common FrontEnd boss-tag display list, not per-boss event flags.
sealed class NavigationCombatGate {
 long lastBoss=long.MinValue;string lastMap="";
 public static string[] WatchIds(string map)=>Array.Empty<string>();
 public bool Hidden(JsonElement sample,long milliseconds){
  var map=sample.TryGetProperty("map",out var m)?m.GetString()??"":"";
  if(map!=lastMap){lastMap=map;lastBoss=long.MinValue;}
  if(sample.TryGetProperty("presentation",out var p)&&p.TryGetProperty("known",out var k)&&k.ValueKind==JsonValueKind.True&&p.TryGetProperty("bossBarVisible",out var bar)&&bar.ValueKind==JsonValueKind.True)lastBoss=milliseconds;
  // Short bounded hold covers phase swaps and a briefly unreadable sample.
  return lastBoss!=long.MinValue&&milliseconds-lastBoss<1000;
 }
 public static void Tests(){
  var gate=new NavigationCombatGate();
  JsonElement Sample(bool known,bool bar,string map="m60_38_41_00")=>JsonSerializer.SerializeToElement(new{map,combat=new{known=true,active=true},presentation=new{known,bossBarVisible=bar}});
  if(gate.Hidden(Sample(true,false),0))throw new Exception("Ordinary aggro hid route");
  if(!gate.Hidden(Sample(true,true),10)||!gate.Hidden(Sample(false,false),500)||gate.Hidden(Sample(true,false),1010))throw new Exception("Generic boss display/recovery failed");
  if(!gate.Hidden(Sample(true,true,"m21_00_00_00"),1100)||gate.Hidden(Sample(true,false,"m60_38_41_00"),1101))throw new Exception("DLC display or map reset failed");
  if(new NavigationCombatGate().Hidden(Sample(false,false),0))throw new Exception("Unknown UI hid ordinary navigation");
 }
}
