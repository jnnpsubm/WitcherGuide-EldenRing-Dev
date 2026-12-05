using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Text.Json;
using System.Text.RegularExpressions;
namespace GuideTestHud;
sealed record NavigationHandoffRule(string? id,string[] goalIds,string[]? arrivalMaps,AccessRegion arrivalRegion,bool rememberArrivalForGoal=false,AccessRegion? fromRegion=null,string? requiredOpenFlag=null,string? instruction=null);
sealed class NavigationHandoffs {
 readonly NavigationHandoffRule[] rules;readonly HashSet<string> completed=new();readonly HashSet<string> persistent=new();string identity="";
 public long Revision{get;private set;}
 public string[] Completed=>completed.OrderBy(x=>x).ToArray();
 public IEnumerable<(string flag,string name)> GraceHintsForGoal(string goalId){
  var seen=new HashSet<string>(StringComparer.Ordinal);
  foreach(var r in rules){
   if(r.id==null||r.id.StartsWith("marker.",StringComparison.Ordinal)||!r.goalIds.Contains(goalId))continue;
   if(string.IsNullOrWhiteSpace(r.requiredOpenFlag)||r.requiredOpenFlag.Length!=5||r.requiredOpenFlag[0]!='7'||!r.requiredOpenFlag.All(char.IsDigit))continue;
   var m=r.instruction!=null?Regex.Match(r.instruction,"「([^」]+)」赐福"):Match.Empty;
   if(!m.Success)continue;
   var name=m.Groups[1].Value.Trim();
   if(name.Length>0&&seen.Add(r.requiredOpenFlag))yield return (r.requiredOpenFlag,name);
  }
 }
 public NavigationHandoffs(NavigationHandoffRule[]? fixture=null){
  if(fixture!=null){rules=fixture;return;}
  using var d=JsonDocument.Parse(File.ReadAllText(Path.Combine(Hud.Root,"data/guides/travel-handoffs.json")));
  rules=d.RootElement.GetProperty("handoffs").Deserialize<NavigationHandoffRule[]>()??Array.Empty<NavigationHandoffRule>();
 }
 public void OnTeleport(){
  if(completed.RemoveWhere(id=>!persistent.Contains(id))>0)Revision++;
 }
 public void Observe(string goal,string context,string map,float[] position,bool suppressRevisionBump=false){
  var key=context+":"+goal;if(key!=identity){identity=key;completed.Clear();persistent.Clear();Revision++;}
  var world=map;var p=(float[])position.Clone();if(map.StartsWith("m60_")||map.StartsWith("m61_")){var origin=WorldMapFrame.Origin(map);p[0]+=origin[0];p[2]+=origin[2];world=map[..3]+"_00_00_00";}
  foreach(var rule in rules.Where(r=>r.id!=null&&r.goalIds.Contains(goal)&&(r.rememberArrivalForGoal||r.fromRegion==null))){
   var b=rule.arrivalRegion;var arrived=(rule.arrivalMaps??Array.Empty<string>()).Contains(map)||world==b.map&&Enumerable.Range(0,3).All(i=>p[i]>=b.min[i]&&p[i]<=b.max[i]);
   if(arrived){if(rule.rememberArrivalForGoal)persistent.Add(rule.id!);if(completed.Add(rule.id!)&&!suppressRevisionBump)Revision++;}
  }
 }
 public static void Tests(){
  var h=new NavigationHandoffs(new[]{
   new NavigationHandoffRule("east-road",new[]{"blackknife.grace"},new[]{"m30_05_00_00"},new("m60_00_00_00",new float[]{9700,150,10600},new float[]{10700,600,12700}),true),
   new NavigationHandoffRule("grace.rauh-lower",new[]{"native.pickup.2047477030"},Array.Empty<string>(),new("m61_00_00_00",new float[]{12163,295,11898},new float[]{12233,335,11968}),false,null),
   new NavigationHandoffRule("oneway.pit",new[]{"native.pickup.2047477030"},Array.Empty<string>(),new("m61_00_00_00",new float[]{12163,295,11898},new float[]{12233,335,11968}),false,new("m61_00_00_00",new float[]{11000,100,11000},new float[]{11100,150,11100}))
  });
  h.Observe("blackknife.grace","role1","m60_38_45_00",new float[]{-79,237,-124});if(h.Completed.Length!=0)throw new Exception("Handoff inferred without arrival");
  h.Observe("blackknife.grace","role1","m60_39_42_00",new float[]{0,260,0});h.Observe("blackknife.grace","role1","m60_38_45_00",new float[]{-79,237,-124});if(h.Completed.Length!=1)throw new Exception("Leaving entry rectangle reissued completed handoff");
  h.OnTeleport();if(h.Completed.Length!=1)throw new Exception("Teleport cleared persistent rememberArrivalForGoal handoff");
  h.Observe("blackknife.grace","role2","m60_38_45_00",new float[]{-79,237,-124});if(h.Completed.Length!=0)throw new Exception("Handoff leaked between characters");
  // Non-fromRegion grace handoffs must latch on arrival so walking out of arrivalRegion never re-prompts mid-run,
  // while one-way fromRegion handoffs without rememberArrivalForGoal do not latch.
  h.Observe("native.pickup.2047477030","role1","m61_47_46_00",new float[]{166,315,157}); // [12198, 315, 11933] inside arrivalRegion
  if(!h.Completed.SequenceEqual(new[]{"grace.rauh-lower"}))throw new Exception("Grace handoff did not latch or wrongly latched fromRegion rule");
  h.Observe("native.pickup.2047477030","role1","m61_47_47_16",new float[]{104,316,-17}); // 80m outside arrivalRegion mid-run
  if(!h.Completed.SequenceEqual(new[]{"grace.rauh-lower"}))throw new Exception("Leaving grace arrivalRegion dropped completed handoff mid-run");
  h.OnTeleport();if(h.Completed.Length!=0)throw new Exception("Teleport did not reset transient grace handoff");
  var rev=h.Revision;h.Observe("native.pickup.2047477030","role1","m61_47_46_00",new float[]{166,315,157},suppressRevisionBump:true);
  if(h.Revision!=rev||!h.Completed.SequenceEqual(new[]{"grace.rauh-lower"}))throw new Exception("Silent arrival latch unexpectedly bumped revision or missed completion");
  // Ticket 20261123-195025-0e392863: GraceHintsForGoal extracts verified grace handoffs and skips unverified marker.*
  var hg=new NavigationHandoffs(new[]{
   new NavigationHandoffRule("grace.native.grace.76223",new[]{"native.grace.76223"},Array.Empty<string>(),new("m60_00_00_00",new float[]{0,0,0},new float[]{1,1,1}),false,null,"76222","从地图传送到「门前镇大桥」赐福，再按地面箭头前往目标。"),
   new NavigationHandoffRule("marker.native.grace.76223",new[]{"native.grace.76223"},Array.Empty<string>(),new("m60_00_00_00",new float[]{0,0,0},new float[]{1,1,1}),false,null,"76245","从地图传送到「壶村」赐福。")
  });
  var hints=hg.GraceHintsForGoal("native.grace.76223").ToArray();
  if(hints.Length!=1||hints[0]!=("76222","门前镇大桥"))throw new Exception("GraceHintsForGoal mismatch: "+hints.Length);
 }
}
