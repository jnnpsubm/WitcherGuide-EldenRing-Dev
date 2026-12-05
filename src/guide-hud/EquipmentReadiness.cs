using System;
using System.Text.Json;
namespace GuideTestHud;
sealed record WeaponReadiness(uint baseId,int level,string name,bool onlyWhenEquipped=false);
static class EquipmentReadiness {
 public static bool? BuildEquipped(uint baseId,JsonElement sample){
  if(!sample.TryGetProperty("preparation",out var p)||!p.TryGetProperty("known",out var k)||k.ValueKind!=JsonValueKind.True||!p.TryGetProperty("equipmentIds",out var ids)||ids.ValueKind!=JsonValueKind.Array)return null;
  foreach(var id in ids.EnumerateArray())if(id.TryGetUInt32(out var weapon)&&weapon>=baseId&&weapon<=baseId+25)return true;return false;
 }
 public static bool Met(WeaponReadiness? requirement,JsonElement sample){
  if(requirement==null)return true;
  if(!sample.TryGetProperty("preparation",out var p)||!p.TryGetProperty("known",out var k)||k.ValueKind!=JsonValueKind.True||!p.TryGetProperty("equipmentIds",out var ids)||ids.ValueKind!=JsonValueKind.Array)return false;
  bool equipped=false;foreach(var id in ids.EnumerateArray())if(id.TryGetUInt32(out var weapon)&&weapon>=requirement.baseId&&weapon<=requirement.baseId+10)equipped=true;
  if(requirement.onlyWhenEquipped&&!equipped)return true;
  foreach(var id in ids.EnumerateArray())if(id.TryGetUInt32(out var weapon)&&weapon>=requirement.baseId+(uint)requirement.level&&weapon<=requirement.baseId+10)return true;
  return false;
 }
 public static void Tests(){
  var r=new WeaponReadiness(8030000,4,"猎犬长牙");
  JsonElement S(uint weapon,bool known=true)=>JsonSerializer.SerializeToElement(new{preparation=new{known,equipmentIds=new[]{weapon},inventory=new[]{new{id=1073751986,quantity=5}}}});
  var adaptive=r with{onlyWhenEquipped=true};if(!Met(adaptive,S(10000004))||Met(adaptive,S(8030003))||!Met(adaptive,S(8030004))||Met(adaptive,S(10000004,false)))throw new Exception("Build-specific requirement leaked into another loadout");
  if(Met(r,S(8030002))||Met(r,S(8030003))||!Met(r,S(8030004))||!Met(r,S(8030005))||Met(r,S(8030004,false))||Met(r,S(10000004)))throw new Exception("Weapon upgrade readiness confused with stones or another weapon");
 }
}
