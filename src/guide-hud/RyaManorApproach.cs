using System;using System.Linq;using System.Text.Json;
namespace GuideTestHud;
// Optional field approach to the manor grace and dynamic Lift vs Hill placement for story.rya.manor-teleport.
internal static class RyaManorApproach {
 internal const string Goal="gelmir.volcano-manor.gate";
 internal const string TeleportGoal="story.rya.manor-teleport";
 internal record Site(string Map,string Source,float[] Position,double U,double V,string Permanent,string Local);
 // Source: native MSB actors 1038500700 and 1038510700; events 1038503700 / 1038513700.
 internal static readonly Site Lift=new("m60_38_50_00","m60_38_50_00:actor:c0000_9004:1038500700",new[]{66.353f,759.1f,-4.718f},2754.353,3716.718,"1038509205","1038502700");
 internal static readonly Site Hill=new("m60_38_51_00","m60_38_51_00:actor:c0000_9001:1038510700",new[]{-17.17f,766.269f,34.004f},2670.83,3421.996,"1038519207","1038512720");
 internal static bool IsRyaManorGoal(string? goal)=>goal is Goal or TeleportGoal;
 internal static string[] Watch(string? goal)=>IsRyaManorGoal(goal)?new[]{"3420","3426","400090","1038519205","16009208","76301","76302",Lift.Permanent,Lift.Local,Hill.Permanent,Hill.Local}:Array.Empty<string>();
 static bool? Flag(JsonElement f,string id)=>f.TryGetProperty(id,out var v)&&v.ValueKind is JsonValueKind.True or JsonValueKind.False?v.GetBoolean():null;
 internal static Site? Resolve(string? goal,JsonElement s){if(!IsRyaManorGoal(goal)||s.ValueKind!=JsonValueKind.Object||!s.TryGetProperty("flags",out var f)||f.ValueKind!=JsonValueKind.Object)return null;
 if(goal==TeleportGoal){if(Flag(f,Lift.Permanent)==true||Flag(f,Lift.Local)==true)return Lift;return null;}
 if(!s.TryGetProperty("map",out var map))return null;
 var site=map.GetString()==Lift.Map?Lift:map.GetString()==Hill.Map?Hill:null;if(site==null||Flag(f,"71602")!=false||Flag(f,"400090")!=true||Flag(f,"3420")!=true||Flag(f,"3426")!=true||Flag(f,"16009208")!=false||Flag(f,"1038519205")!=false)return null;
 return Flag(f,site.Permanent)==true||Flag(f,site.Local)==true?site:null;}
 internal static (string flag,string name)? NearestGrace(string? goal,JsonElement s)=>goal==TeleportGoal&&Resolve(goal,s)==Lift?("76301","亚坛高原"):null;
 internal static GuideMapPoint MapPoint(Site s,string? goal=null)=>goal==TeleportGoal
  ?new(TeleportGoal,"1038519205",UiI18n.T("菈雅｜升降机上层传送进入火山官邸","Rya | Warp to Volcano Manor (Grand Lift)"),s.U,s.V,0,s.Position[1],s.Map,"npc",s.Source,"native-phase-actor")
  :new(Goal,"71602",UiI18n.T("可选接引：与菈雅交谈前往火山官邸","Optional: Talk to Rya to Warp to Volcano Manor"),s.U,s.V,0,s.Position[1],s.Map,"npc",s.Source,"native-phase-actor");
 internal static WorldTarget Approach(WorldTarget target,Site s)=>target with{map=s.Map,position=s.Position,kind="npc"};
}
