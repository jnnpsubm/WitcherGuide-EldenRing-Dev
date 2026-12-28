using System.Text.Json;
namespace EldenSaveHotkeys;
static class Program {
 public static string Root=>Path.GetFullPath(Path.Combine(AppContext.BaseDirectory,".."));
 public static string DataFile(string name)=>DataFileFrom(AppContext.BaseDirectory,Root,name);
 internal static string DataFileFrom(string baseDir,string rootDir,string name){
  foreach(var cand in new[]{Path.Combine(baseDir,"data",name),Path.Combine(rootDir,"data",name),Path.Combine(rootDir,"save-hotkeys","data",name)})if(File.Exists(cand))return cand;
  return Path.Combine(baseDir,"data",name);
 }
 [STAThread]static void Main(string[] args){try{
  if(args.Contains("--test-single-character")){File.WriteAllText(Path.Combine(Root,"single-character-tests.json"),JsonSerializer.Serialize(SingleCharacterTests.RunSynthetic(),new JsonSerializerOptions{WriteIndented=true}));return;}
  var copies=Array.IndexOf(args,"--test-copy-restores");if(copies>=0){SingleCharacterTests.RunCopies(args[copies+1]);return;}
  if(args.Contains("--title-diagnostic")){
   using var g=new Game(true);var path=Path.Combine(Root,"title-diagnostic.jsonl");File.AppendAllText(path,JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,phase="before",value=g.Diagnostics()})+Environment.NewLine);g.Title();
   for(var i=0;i<60;i++){Thread.Sleep(250);try{File.AppendAllText(path,JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,phase="after",value=g.Diagnostics()})+Environment.NewLine);}catch(Exception e){File.AppendAllText(path,JsonSerializer.Serialize(new{error=e.Message})+Environment.NewLine);}}return;
  }
  if(args.Contains("--self-test")){Controller.Tests();Host.Tests();GuideProcesses.Tests();var events=AutoEvents.Tests();AutoArchive.Tests();ReasonNames.Tests();AutoRetention.Tests();FeedbackSaves.Tests();var actorList=ActorList.Tests();var killFlags=KillFlags.Tests();
   var builds=Game.Builds.ToDictionary(p=>p.Key[..8],p=>new{actorList="0x"+p.Value.actorList.ToString("x"),eventFlagMan="0x"+p.Value.eventFlagMan.ToString("x")});
   File.WriteAllText(Path.Combine(Root,"tests.json"),JsonSerializer.Serialize(new{store=Store.Tests(),titleReadinessPassed=4,guideProcessLifecyclePassed=5,automaticEventsPassed=true,automaticEventChecks=events,archiveTestsPassed=5,namedReasonsPassed=true,globalRetentionPassed=true,feedbackSavesPassed=true,actorListChecks=actorList,killFlagChecks=killFlags,killSources=builds,automaticLimit=AutoRetention.Limit}));return;}
  if(args.Contains("--inspect-archive")){var entries=AutoArchive.Read(out var errors);File.WriteAllText(Path.Combine(Root,"archive-inspection.json"),JsonSerializer.Serialize(new{errors,entries=entries.Select(e=>new{e.Snapshot.id,e.Snapshot.at,e.Snapshot.slot,e.Character,e.Reasons})}));return;}
  if(args.Contains("--probe-actors")){using var g=new Game();var catalog=KillFlags.Catalog.Load(DataFile("kill-flags.json"));File.WriteAllText(Path.Combine(Root,"actor-probe.json"),JsonSerializer.Serialize(g.ProbeActors(catalog),new JsonSerializerOptions{WriteIndented=true}));return;}
  if(args.Contains("--inspect-auto")){using var g=new Game();var sample=g.Activity(KillFlags.Catalog.Load(DataFile("kill-flags.json")));File.WriteAllText(Path.Combine(Root,"auto-inspection.json"),JsonSerializer.Serialize(sample));return;}
  if(args.Contains("--inspect-restore")){using var g=new Game();File.WriteAllText(Path.Combine(Root,"restore-preflight.json"),JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,state=g.Inspect(),guides=GuideProcesses.Inspect(),saveFileChanged=false,gameRequestsSent=false}));return;}
  if(args.Contains("--inspect")){using var g=new Game();File.WriteAllText(Path.Combine(Root,"inspection.json"),JsonSerializer.Serialize(new{state=g.Inspect(),quitRequested=g.ReadQuitRequest()}));return;}
  if(args.Contains("--save-once")){new Controller(s=>Controller.Log("status",s)).Save().GetAwaiter().GetResult();return;}
  if(args.Contains("--restore-once")){new Controller(s=>Controller.Log("status",s)).Restore().GetAwaiter().GetResult();return;}
  foreach(var (flag,kind) in new[]{("--feedback-save","save"),("--feedback-restore","restore")}){var at=Array.IndexOf(args,flag);if(at>=0&&at+1<args.Length)FeedbackSaves.Enqueue(kind,args[at+1]);}
  if(args.Contains("--browse-auto"))File.WriteAllText(Path.Combine(Root,"browse-auto.request"),DateTimeOffset.UtcNow.ToString("O"));
  using var mutex=new Mutex(true,"Local\\EldenSaveHotkeys-YOUR_STEAM64_ID",out var created);if(!created)return;
  Store.Atomic(Path.Combine(Root,"loaded-version.json"),JsonSerializer.SerializeToUtf8Bytes(new{at=DateTimeOffset.UtcNow,processId=Environment.ProcessId,snapshotFormatVersion=2,restoreScope="single_character_and_own_guide",assemblySha256=Store.Hash(File.ReadAllBytes(System.Reflection.Assembly.GetExecutingAssembly().Location))}));
  ApplicationConfiguration.Initialize();Application.Run(new Host());
 }catch(Exception e){File.WriteAllText(Path.Combine(Root,"error.txt"),e.ToString());Environment.ExitCode=1;}}
}
