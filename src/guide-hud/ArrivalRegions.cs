using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Text.Json;
using System.Text.RegularExpressions;
namespace GuideTestHud;
sealed record ArrivalRegion(string id,string map,float[] min,float[] max,string sourceId,string evidence,string[]? completedByFlags=null);
static class ArrivalRegions {
 static Dictionary<string,ArrivalRegion>? cached;
 public static ArrivalRegion[] Load(string root){var path=Path.Combine(root,"data/guides/arrival-regions.json");return File.Exists(path)?JsonSerializer.Deserialize<ArrivalRegion[]>(File.ReadAllText(path))??Array.Empty<ArrivalRegion>():Array.Empty<ArrivalRegion>();}
 static ArrivalRegion? Find(string id){cached??=Load(Hud.Root).ToDictionary(r=>r.id);return cached.GetValueOrDefault(id);}
 public static string[] Flags(string id)=>Find(id)?.completedByFlags??Array.Empty<string>();
 static bool Position(JsonElement s,out string map,out float[] point){map="";point=Array.Empty<float>();try{map=s.GetProperty("map").GetString()??"";if(!Regex.IsMatch(map,"^m[0-9]{2}_[0-9]{2}_[0-9]{2}_[0-9]{2}$"))return false;if(map.StartsWith("m60_")||map.StartsWith("m61_"))WorldMapFrame.Origin(map);var p=s.GetProperty("position");point=new[]{p.GetProperty("x").GetSingle(),p.GetProperty("y").GetSingle(),p.GetProperty("z").GetSingle()};return point.All(float.IsFinite);}catch{return false;}}
 internal static bool Contains(ArrivalRegion r,string map,float[] point){if(point.Length!=3||!point.All(float.IsFinite))return false;var p=(float[])point.Clone();if(map.StartsWith("m60_")||map.StartsWith("m61_")){var origin=WorldMapFrame.Origin(map);p[0]+=origin[0];p[2]+=origin[2];map=map[..3]+"_00_00_00";}return map==r.map&&Enumerable.Range(0,3).All(i=>p[i]>=r.min[i]&&p[i]<=r.max[i]);}
 static bool Flag(JsonElement s,string id)=>s.TryGetProperty("flags",out var fs)&&fs.TryGetProperty(id,out var f)&&f.ValueKind==JsonValueKind.True;
 internal static bool Known(ArrivalRegion r,JsonElement s)=>Position(s,out _,out _)||(r.completedByFlags??Array.Empty<string>()).Any(id=>Flag(s,id));
 internal static bool Matches(ArrivalRegion r,JsonElement s)=>(r.completedByFlags??Array.Empty<string>()).Any(id=>Flag(s,id))||Position(s,out var map,out var p)&&Contains(r,map,p);
 public static bool Known(string id,JsonElement s)=>Find(id) is ArrivalRegion r&&Known(r,s);
 public static bool Matches(string id,JsonElement s)=>Find(id) is ArrivalRegion r&&Matches(r,s);
 public static void Validate(GuideLibrary library,string root,JsonElement catalog){
  var rows=Load(root);if(rows.Select(r=>r.id).Distinct().Count()!=rows.Length)throw new Exception("重复到达区域ID");
  var world=JsonSerializer.Deserialize<WorldTargetLibrary>(File.ReadAllText(Path.Combine(root,"data/guides/world-marker-targets.json")))!;
  var steps=library.modules.SelectMany(m=>m.steps).Where(s=>s.plan?.mode=="region_arrival").ToArray();
  foreach(var step in steps){var r=rows.SingleOrDefault(r=>r.id==step.plan!.target);if(r==null||r.map.Length!=12||r.min.Length!=3||r.max.Length!=3||!r.min.Concat(r.max).All(float.IsFinite)||Enumerable.Range(0,3).Any(i=>r.min[i]>=r.max[i])||string.IsNullOrWhiteSpace(r.sourceId)||string.IsNullOrWhiteSpace(r.evidence))throw new Exception("到达条件缺少有效区域及原生依据："+step.id);
   if(!catalog.TryGetProperty("regions",out var registered)||!registered.EnumerateArray().Any(c=>c.GetProperty("id").GetString()==r.id&&JsonSerializer.Serialize(c.Deserialize<ArrivalRegion>())==JsonSerializer.Serialize(r)))throw new Exception("到达区域检测目录与运行时表不一致："+step.id);
   if((r.completedByFlags??Array.Empty<string>()).Any(id=>!catalog.GetProperty("flags").EnumerateArray().Any(f=>f.GetProperty("id").GetString()==id)))throw new Exception("到达区域引用未登记的后续事件："+step.id);
   if(!world.targets.Any(t=>t.stepId==step.id&&t.kind=="travel"&&t.sourceId==r.sourceId&&t.flag=="region|"+r.id&&Contains(r,t.map,t.position)))throw new Exception("到达区域缺少对应来源及落点的导航目标："+step.id);
  }
 }
 public static void Tests(){var r=new ArrivalRegion("fixture","m60_00_00_00",new[]{10300f,840f,13840f},new[]{10330f,848f,13980f},"native-spawn","fixture",new[]{"1"});JsonElement S(string map,float x,float y,float z,bool flag=false)=>JsonSerializer.SerializeToElement(new{map,position=new{x,y,z},flags=new Dictionary<string,bool>{{"1",flag}}});if(!Matches(r,S("m60_40_54_00",76,844,31))||Matches(r,S("m60_40_54_00",76,820,31))||Matches(r,S("m61_40_54_00",76,844,31))||Matches(r,S("m60_40_52_00",116,829,136))||!Matches(r,S("m11_10_00_00",0,0,0,true))||Known(r,JsonSerializer.SerializeToElement(new{})))throw new Exception("Arrival condition confused portal entrance, lower bridge, other world or unreadable position with arrival");
  if(Load(Hud.Root).FirstOrDefault() is ArrivalRegion registered){
   var step=new GuideStep("arrival-test","arrival-test",new("到达北侧桥面。","region_arrival",registered.id,"fixture","fixture"),"ready",true,true,true,new[]{"fixture"},Array.Empty<string>());
   var library=new GuideLibrary(1,"p",new(){new("p","p","","","",new[]{"arrival"})},new(){new("arrival","arrival",new[]{registered.map},false,"fixture",new(){step})});
   var guide=new FixedGuide(library);guide.Initialize(0,registered.map,null);var at=DateTimeOffset.UtcNow;var flags=(registered.completedByFlags??Array.Empty<string>()).ToDictionary(f=>f,f=>false);int tick=0;
   void Feed(bool inside){for(int i=0;i<4;i++){var now=at.AddMilliseconds(tick++*200);var p=registered.min.Zip(registered.max,(a,b)=>(a+b)/2).ToArray();var sample=JsonSerializer.SerializeToElement(new{at=now,hp=100,map=inside?registered.map:"m11_10_00_00",position=new{x=p[0],y=p[1],z=p[2]},flags});guide.Evaluate(sample,now);}}
   Feed(false);if(guide.Completed.Any())throw new Exception("Arrival completed outside destination");Feed(true);if(!guide.Completed.Any())throw new Exception("Fresh actual arrival did not advance");Feed(false);if(!guide.Completed.Any())throw new Exception("Leaving destination rolled back completed travel");guide.Initialize(1,"m11_10_00_00",null);Feed(false);if(guide.Completed.Any())throw new Exception("Arrival completion leaked into another save slot");
  }
 }
}
