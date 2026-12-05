using System;
using System.IO;
using System.Linq;
using System.Text.Json;
namespace GuideTestHud;
sealed class NativeRecoveryGraces {
 public const int Limit=25;
 readonly (RecoveryGrace grace,string world,float[] point)[] rows;
 public NativeRecoveryGraces(){
  var path=Path.Combine(Hud.Root,"data/guides/native-recovery-graces.json");
  if(!File.Exists(path)){rows=Array.Empty<(RecoveryGrace,string,float[])>();return;}
  using var d=JsonDocument.Parse(File.ReadAllText(path));var entries=d.RootElement.GetProperty("records").Deserialize<RecoveryGrace[]>()??Array.Empty<RecoveryGrace>();
  rows=entries.Where(g=>g.map.StartsWith("m60_")||g.map.StartsWith("m61_")).Select(g=>(g,g.map[..3],Point(g.map,g.position))).ToArray();
 }
 static float[] Point(string map,float[] p){var o=WorldMapFrame.Origin(map);return new[]{p[0]+o[0],p[1],p[2]+o[2]};}
 public RecoveryGrace[] Candidates(WorldTarget? target){
  if(target==null||!(target.map.StartsWith("m60_")||target.map.StartsWith("m61_")))return Array.Empty<RecoveryGrace>();
  var p=Point(target.map,target.position);
  double Distance(float[] a)=>Math.Sqrt(a.Zip(p,(x,y)=>(double)(x-y)*(x-y)).Sum());
  return rows.Where(r=>r.world==target.map[..3]&&Distance(r.point)<2500).OrderBy(r=>Distance(r.point)+4*Math.Abs(r.point[1]-p[1])).Take(Limit).Select(r=>r.grace).ToArray();
 }
}
