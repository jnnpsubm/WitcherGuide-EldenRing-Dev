using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Text.Json;
namespace GuideTestHud;
static class GuideStreamingAudit {
 public static void Run(){
  var library=FixedGuide.Load();var results=new List<object>();
  foreach(var original in library.modules.SelectMany(m=>m.steps).Where(s=>s.status=="ready")){
   // Exercise each actual completion binding with route prerequisites isolated.
   // This is a streaming contract audit, not a claim of in-game route traversal.
   var step=original with{requires=Array.Empty<string>(),storyRequires=null,unavailableIf=null,unavailableUnless=null,unavailableWhenAll=null,phaseFlags=null,phaseAnyFlags=null,buildWeaponBaseId=null,equipmentRequirement=null,irreversibleCheckpoint=null};
   var module=new GuideModule("audit","audit",Array.Empty<string>(),true,"",new(){step});
   var guide=new FixedGuide(new(1,"audit",new(){new("audit","audit","","","",new[]{"audit"})},new(){module}),visitPlans:new VisitPlans(Array.Empty<VisitPlan>()));guide.Initialize(0,"audit-before",null);
   var stamp=DateTimeOffset.UtcNow;FixedDecision result=null!;
   for(int i=0;i<9;i++){
    bool loaded=i<3||i>=6;var at=stamp.AddMilliseconds(i*200);var flags=loaded?FixedGuide.Flags(step.plan).Where(x=>!x.StartsWith("geo|")).ToDictionary(x=>x,x=>step.plan?.mode=="flag_false"):new Dictionary<string,bool>();
    var geometry=loaded?FixedGuide.Flags(step.plan).Where(x=>x.StartsWith("geo|")).ToDictionary(x=>x[4..],x=>false):new Dictionary<string,bool>();
    var sample=JsonSerializer.SerializeToElement(new{at,hp=100,map=i<3?"audit-before":"audit-after",flags,geometry,preparation=new{known=true,equipmentIds=new[]{110000}}});
    result=guide.Evaluate(sample,at);
    if(i>=2&&(result.step?.id!=step.id||guide.Completed.Any()))throw new Exception("Streaming changed/finished target: "+step.id+" / "+result.kind);
   }
   results.Add(new{step.id,step.plan!.mode,passed=true});
  }
  File.WriteAllText(Path.Combine(Hud.Root,"all-guide-streaming-audit.json"),JsonSerializer.Serialize(new{passed=true,goals=results.Count,scope="Actual goal detector bindings; loaded -> unknown after map change -> loaded. Prerequisites isolated; no game flags or character progress written.",results}));
 }
}
