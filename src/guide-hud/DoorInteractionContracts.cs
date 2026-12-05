using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Security.Cryptography;
namespace GuideTestHud;

// Native door identity, category and operable side are distinct from reachability.
static class DoorInteractionContracts {
 const string LegacyPolicySha256="7ab6e78ab2c1efdce50f1a3302bbfeab3cc7b812354443798f5a0dd5a78c9b91";
 static readonly HashSet<string> Categories=new(){"one_way","two_way","key_locked","remote_mechanism","state_switch","seal","boss_fog","permanent_barrier"};
 static readonly HashSet<string> NonInteractive=new(){"seal","boss_fog","permanent_barrier"};
 static JsonElement Get(JsonElement e,string key)=>e.ValueKind==JsonValueKind.Object&&e.TryGetProperty(key,out var v)?v:default;
 static string Text(JsonElement e,string key)=>Get(e,key).ValueKind==JsonValueKind.String?Get(e,key).GetString()!:"";
 static bool Deep(JsonElement a,JsonElement b){if(a.ValueKind is JsonValueKind.Undefined or JsonValueKind.Null)return b.ValueKind is JsonValueKind.Undefined or JsonValueKind.Null;if(b.ValueKind is JsonValueKind.Undefined or JsonValueKind.Null)return false;return JsonNode.DeepEquals(JsonNode.Parse(a.GetRawText()),JsonNode.Parse(b.GetRawText()));}
 static double[]? Vec(JsonElement e){if(e.ValueKind!=JsonValueKind.Array||e.GetArrayLength()!=3)return null;var a=e.EnumerateArray().ToArray();if(a.Any(v=>v.ValueKind!=JsonValueKind.Number||!v.TryGetDouble(out var n)||!double.IsFinite(n)))return null;return a.Select(v=>v.GetDouble()).ToArray();}
 static bool Same(JsonElement a,JsonElement b){var x=Vec(a);var y=Vec(b);return x!=null&&y!=null&&Math.Sqrt(x.Zip(y,(p,q)=>(p-q)*(p-q)).Sum())<.02;}
 static bool Angle(double a,double b)=>Math.Abs(((a-b+180)%360+360)%360-180)<.01;
 static double[] Local(double[] p,double[] c,double[] r){double x=p[0]-c[0],y=p[1]-c[1],z=p[2]-c[2],rx=r[0]*Math.PI/180,ry=r[1]*Math.PI/180,rz=r[2]*Math.PI/180;(x,z)=(Math.Cos(ry)*x-Math.Sin(ry)*z,Math.Sin(ry)*x+Math.Cos(ry)*z);(x,y)=(Math.Cos(rz)*x+Math.Sin(rz)*y,-Math.Sin(rz)*x+Math.Cos(rz)*y);(y,z)=(Math.Cos(rx)*y+Math.Sin(rx)*z,-Math.Sin(rx)*y+Math.Cos(rx)*z);return new[]{x,y,z};}
 internal static bool Inside(JsonElement point,JsonElement region){var p=Vec(point);var c=Vec(Get(region,"position"));var r=Vec(Get(region,"rotation"));var size=Vec(Get(region,"size"));if(p==null||c==null||r==null||size==null||size.Any(n=>n<=0))return false;var v=Local(p,c,r);return Math.Abs(v[0])<=size[0]/2+.02&&v[1]>=-.02&&v[1]<=size[1]+.02&&Math.Abs(v[2])<=size[2]/2+.02;}
 internal static string? BindingError(JsonElement gate,JsonElement binding){
  var category=Text(gate,"category");if(!Categories.Contains(category)||Text(binding,"category")!=category)return "door_category_unbound";
  if(Text(gate,"nativeBindingId")!=Text(binding,"id")||Text(gate,"map")!=Text(binding,"map"))return "door_identity_mismatch";
  var position=Vec(Get(binding,"assetPosition"));var rotation=Vec(Get(binding,"assetRotation"));var source=Get(binding,"source");
  if(position==null||rotation==null||source.ValueKind!=JsonValueKind.Object||Text(source,"sha256").Length!=64)return "door_native_pose_missing";
  if(!Same(Get(gate,"position"),Get(binding,"assetPosition")))return "door_native_position_mismatch";
  var actual=Vec(Get(gate,"rotation"));var offset=Get(binding,"colliderYawOffset").ValueKind==JsonValueKind.Number?Get(binding,"colliderYawOffset").GetDouble():0;
  if(actual==null||offset is not (0 or 90)||Get(gate,"yaw").ValueKind!=JsonValueKind.Number||!Angle(Get(gate,"yaw").GetDouble(),rotation[1]+offset)||Enumerable.Range(0,3).Any(i=>!Angle(actual[i],rotation[i]+(i==1?offset:0))))return "door_native_rotation_mismatch";
  if(Text(source,"completionFlag")!=Text(gate,"openFlag"))return "door_native_flag_mismatch";
  if(category=="permanent_barrier"&&Get(gate,"staticBarrier").ValueKind!=JsonValueKind.True)return "permanent_barrier_not_static";
  return null;
 }
 internal static string? OperationError(JsonElement gate,JsonElement op,JsonElement binding){
  var error=BindingError(gate,binding);if(error!=null)return error;var category=Text(binding,"category");var interaction=Get(op,"interaction");
  if(NonInteractive.Contains(category))return "door_not_directly_openable";
  if(Text(interaction,"category")!=category||Text(interaction,"bindingId")!=Text(binding,"id")||Text(op,"doorId")!=Text(gate,"id")||Text(op,"map")!=Text(binding,"map"))return "door_operation_category_mismatch";
  if(Text(op,"openFlag")!=Text(gate,"openFlag"))return "door_completion_flag_mismatch";
  if(!Same(Get(op,"position"),Get(binding,"openingPoint")))return "door_approved_point_mismatch";
  if(category=="one_way"){
   var sign=Get(binding,"openingSide");if(sign.ValueKind!=JsonValueKind.Number||sign.GetInt32() is not (-1 or 1)||Text(binding,"sideEvidence").Length==0)return "door_opening_side_missing";
   if(Local(Vec(Get(op,"position"))!,Vec(Get(binding,"assetPosition"))!,Vec(Get(binding,"assetRotation"))!)[2]*sign.GetInt32()<=.1)return "door_wrong_opening_side";
   if(Get(binding,"openingRegion").ValueKind==JsonValueKind.Object&&!Inside(Get(op,"position"),Get(binding,"openingRegion")))return "door_outside_native_open_region";
  }
  if(category=="key_locked"&&(Get(binding,"requiredGoods").ValueKind is JsonValueKind.Null or JsonValueKind.Undefined||!Deep(Get(op,"requiredGoods"),Get(binding,"requiredGoods"))))return "door_key_requirement_missing";
  if(category is "remote_mechanism" or "state_switch"){
   var controller=Get(binding,"controllerEntity");var asset=Get(Get(binding,"source"),"entity");if(controller.ValueKind!=JsonValueKind.Number||controller.GetUInt32()==0||Deep(controller,asset))return "door_controller_binding_missing";
  }
  return null;
 }
 public static void Validate(string root){
  var dir=Path.Combine(root,"data/guides");if(Convert.ToHexStringLower(SHA256.HashData(File.ReadAllBytes(Path.Combine(dir,"door-interaction-policy.json"))))!=LegacyPolicySha256)throw new Exception("不得把新增或修改的门加入旧定义兼容清单");using var gd=JsonDocument.Parse(File.ReadAllText(Path.Combine(dir,"door-links.json")));using var od=JsonDocument.Parse(File.ReadAllText(Path.Combine(dir,"door-operations.json")));using var bd=JsonDocument.Parse(File.ReadAllText(Path.Combine(dir,"door-native-bindings.json")));using var pd=JsonDocument.Parse(File.ReadAllText(Path.Combine(dir,"door-interaction-policy.json")));
  if(Get(bd.RootElement,"schemaVersion").GetInt32()!=1||Get(pd.RootElement,"schemaVersion").GetInt32()!=1)throw new Exception("门交互类别契约版本错误");
  var gates=gd.RootElement.GetProperty("links").EnumerateArray().ToDictionary(x=>Text(x,"id"));var bindings=bd.RootElement.GetProperty("bindings").EnumerateArray().ToDictionary(x=>Text(x,"id"));var oldGates=pd.RootElement.GetProperty("legacyDoors").EnumerateArray().ToDictionary(x=>Text(x,"id"));var old=pd.RootElement.GetProperty("legacy").EnumerateArray().ToDictionary(x=>Text(Get(x,"operation"),"doorId"));
  foreach(var gate in gates.Values){var id=Text(gate,"id");if(oldGates.TryGetValue(id,out var legacy)&&Deep(gate,legacy))continue;var error=BindingError(gate,bindings.GetValueOrDefault(Text(gate,"nativeBindingId")));if(error!=null)throw new Exception("门类别/原生方向检查失败："+id+" / "+error);}
  foreach(var op in od.RootElement.GetProperty("operations").EnumerateArray()){
   var id=Text(op,"doorId");var gate=gates.GetValueOrDefault(id);if(old.TryGetValue(id,out var legacy)&&Deep(op,Get(legacy,"operation"))&&Deep(gate,Get(legacy,"door")))continue;
   var error=gate.ValueKind==JsonValueKind.Undefined?"door_operation_unbound":OperationError(gate,op,bindings.GetValueOrDefault(Text(Get(op,"interaction"),"bindingId")));
   if(error!=null)throw new Exception("开门类别/可操作侧检查失败："+id+" / "+error);
  }
 }
}
