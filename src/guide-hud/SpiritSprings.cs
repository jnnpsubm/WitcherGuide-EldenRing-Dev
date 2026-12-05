using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
namespace GuideTestHud;

sealed record TraversalSpring(string id,string map,float[] position,float jumpParameter,float radius,bool locked=false,string? requiredOpenFlag=null,string? nativeRegionId=null,string? sourceSha256=null);
sealed record TraversalLandmarks(int schemaVersion,TraversalSpring[] points);
static class SpiritSprings {
 public const int Capacity=64;
 public static TraversalSpring[] Load(string root){
  var data=JsonSerializer.Deserialize<TraversalLandmarks>(File.ReadAllText(Path.Combine(root,"data/guides/traversal-landmarks.json")))??throw new InvalidDataException("灵魂气流目录读取失败");
  Check(data.points);return data.points;
 }
 internal static void Check(TraversalSpring[] rows){
  if(rows.Length>Capacity)throw new InvalidDataException($"灵魂气流目录超过运行时容量：{rows.Length}/{Capacity}");
  if(rows.Select(r=>r.id).Distinct().Count()!=rows.Length)throw new InvalidDataException("灵魂气流身份重复");
  foreach(var r in rows)if(string.IsNullOrWhiteSpace(r.id)||r.map.Length!=12||r.position.Length!=3||!r.position.All(float.IsFinite)||!float.IsFinite(r.jumpParameter)||r.jumpParameter<1||r.jumpParameter>150||!float.IsFinite(r.radius)||r.radius<.1||r.radius>20||r.locked!=(!string.IsNullOrWhiteSpace(r.requiredOpenFlag)))throw new InvalidDataException("灵魂气流源数据不完整："+r.id);
 }
 internal static string State(TraversalSpring r,JsonElement sample){
  if(!r.locked)return "open";
  return sample.TryGetProperty("flags",out var f)&&f.TryGetProperty(r.requiredOpenFlag!,out var v)&&v.ValueKind is JsonValueKind.True or JsonValueKind.False?v.GetBoolean()?"open":"sealed":"unknown";
 }
 internal static TraversalSpring[] Select(TraversalSpring[] rows,JsonElement sample)=>rows.Where(r=>State(r,sample)=="open").ToArray();
 public static void Validate(string root,JsonElement catalog){
  var rows=Load(root);using var source=JsonDocument.Parse(File.ReadAllText(Path.Combine(root,"data/guides/spiritspring-sources.json")));
  var native=source.RootElement.GetProperty("regions").EnumerateArray().Where(r=>r.GetProperty("kind").GetString() is "MountJump" or "LockedMountJump").ToArray();
  if(rows.Length!=native.Length)throw new InvalidDataException("灵魂气流原生目录覆盖不完整");
  foreach(var r in rows){
   var n=native.SingleOrDefault(n=>n.GetProperty("sourceId").GetString()==r.nativeRegionId);
   if(n.ValueKind!=JsonValueKind.Object||n.GetProperty("map").GetString()!=r.map||!n.GetProperty("position").Deserialize<float[]>()!.SequenceEqual(r.position)||n.GetProperty("properties").GetProperty("JumpHeight").GetSingle()!=r.jumpParameter||n.GetProperty("shape").GetProperty("Radius").GetSingle()!=r.radius||n.GetProperty("sourceSha256").GetString()!=r.sourceSha256)throw new InvalidDataException("灵魂气流原生身份不匹配："+r.id);
   if(r.locked&&(n.GetProperty("properties").GetProperty("EnableEventFlagID").GetUInt32().ToString()!=r.requiredOpenFlag||!catalog.GetProperty("flags").EnumerateArray().Any(f=>f.GetProperty("id").GetString()==r.requiredOpenFlag)))throw new InvalidDataException("灵魂气流封印检测缺失："+r.id);
  }
 }
}
