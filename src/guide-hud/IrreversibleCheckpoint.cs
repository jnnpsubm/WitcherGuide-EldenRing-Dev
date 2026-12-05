using System;
using System.Linq;
namespace GuideTestHud;
// A complete affected-set is required independently of individual completion.
// Missing, unavailable and unknown are never substitutes for collected.
sealed record IrreversibleCheckpoint(string title,bool coverageComplete,string[] affectedSteps,string warning);
static class IrreversibleChecks {
 public static bool Cleared(IrreversibleCheckpoint? c,Func<string,bool> done)=>c==null||(c.coverageComplete&&c.affectedSteps.Length>0&&c.affectedSteps.All(done));
 public static string Explain(IrreversibleCheckpoint c,Func<string,bool> done)=>"不可逆操作检查："+c.title+"。"+c.warning+(!c.coverageComplete?" 受影响清单尚未核对完整，不能确认安全推进。":"")+" 尚未确认完成："+c.affectedSteps.Count(id=>!done(id))+" 项。";
 public static void Tests(){
  var c=new IrreversibleCheckpoint("test",false,new[]{"a"},"");
  if(Cleared(c,_=>true)||Cleared(c with{coverageComplete=true},_=>false)||Cleared(c with{coverageComplete=true,affectedSteps=Array.Empty<string>()},_=>true)||!Cleared(c with{coverageComplete=true},_=>true))throw new Exception("Irreversible checkpoint accepted incomplete/unknown collection");
 }
}
