using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Windows;

namespace GuideTestHud;

static class IssueBridgeTests {
    const string Id="20261114-165307-16576c12",Snapshot="20261114-085309-2a4de9f96f01465c93a7273b1aefc7a2";
    sealed class Fixture:IDisposable {
        public readonly string Root,Feedback,Folder;
        public DateTimeOffset Now=new(2026,11,16,12,0,0,TimeSpan.Zero);
        public readonly IssueBridge Bridge;
        public Fixture(string status="已修复·待实走"){
            Root=Path.Combine(Path.GetTempPath(),"issue-bridge-test-"+Guid.NewGuid().ToString("N"));Feedback=Path.Combine(Root,"feedback");Folder=Path.Combine(Feedback,Id);Directory.CreateDirectory(Folder);
            Write("report.json",new{id=Id,createdAt=Now,kind="问题",description="原始描述",status,goal="目标",folder=Folder,response="已修复：原记录",extra="must survive"});
            Write("character-save.json",new{state="saved",snapshotId=Snapshot,slot=1,character="测试角色"});
            File.WriteAllText(Path.Combine(Folder,"game.png"),"original screenshot");
            Bridge=new(Feedback,Root,()=>Now);
        }
        public void Write(string name,object value)=>IssueBridge.Atomic(Path.Combine(Folder,name),value);
        public JsonElement Sample(int slot=1)=>JsonSerializer.SerializeToElement(new{at=Now,saveSlot=slot,hp=100,map="m60_45_52_00",position=new{x=1,y=2,z=3}});
        public IssueRetestSession Activate(){var s=Bridge.BeginRestore(Id);Now=Now.AddSeconds(1);Write("character-restore.json",new{state="loaded",at=Now,snapshot=Snapshot});Bridge.Observe(Sample());return Bridge.Session!;}
        public FeedbackDraft Draft()=>new(Now,Sample(),"目标",new byte[]{1,2,3},System.Threading.Tasks.Task.FromResult(new FeedbackCapture(new byte[]{4,5,6},"fixture")));
        public JsonObject Report()=>JsonNode.Parse(File.ReadAllText(Path.Combine(Folder,"report.json")))!.AsObject();
        public void Dispose(){if(Directory.Exists(Root))Directory.Delete(Root,true);}
    }
    static void Require(bool condition,string message){if(!condition)throw new Exception(message);}
    static void Reject(Action action,string message){var rejected=false;try{action();}catch{rejected=true;}Require(rejected,message);}
    public static void ProtocolFixture(string root,string action){
        root=Path.GetFullPath(root);
        if(!File.Exists(Path.Combine(root,".isolated-feedback-bridge-test"))||string.Equals(root,Hud.Root,StringComparison.OrdinalIgnoreCase))throw new Exception("Protocol fixture requires an isolated test root");
        var feedback=Path.Combine(root,"feedback");var bridge=new IssueBridge(feedback,root);
        JsonElement Sample()=>JsonSerializer.SerializeToElement(new{at=DateTimeOffset.UtcNow,saveSlot=1,hp=100,map="m60_45_52_00",position=new{x=1,y=2,z=3}});
        if(action=="begin"){bridge.BeginRestore(Id);bridge.Heartbeat();return;}
        bridge.Observe(Sample());bridge.Heartbeat();
        if(action=="observe")return;
        var c=bridge.Next()??throw new Exception("Missing test command");
        if(c.kind=="locate"){
            var window=new FeedbackWindow(new Window(),Sample,()=>"目标",capture:false,storeOverride:new FeedbackStore(feedback),issueBridge:bridge);window.ShowIssue(c.issueId);Require(window.SelectedIssue==c.issueId,"wrong selection");window.Close();bridge.Ack(c,"selected","isolated HUD selected exact issue");
        }else if(c.kind=="user-result"){
            try{bridge.ConfirmUserResult(c);bridge.Ack(c,"applied","isolated user confirmation synchronized");}catch(Exception ex){bridge.Ack(c,"error",ex.Message);}
        }else if(c.kind=="result"){
            if(!bridge.CommandAlreadyApplied(c)){
                var draft=new FeedbackDraft(DateTimeOffset.Now,Sample(),"目标",new byte[]{1,2},System.Threading.Tasks.Task.FromResult(new FeedbackCapture(new byte[]{3,4},"isolated fixture")));
                bridge.Complete(c.issueId,c.sessionId!,c.outcome!,c.body!,draft,Sample,()=>"目标",c.requestId).GetAwaiter().GetResult();
            }
            bridge.Ack(c,"applied","isolated retest synchronized");
        }else{bridge.End();bridge.Ack(c,"applied","isolated session ended");}
    }
    public static void Run(){
        var cases=new List<string>();
        void Test(string name,Action test){test();cases.Add(name);}
        Test("stale restore cannot activate; restart retains session",()=>{
            using var f=new Fixture();f.Write("character-restore.json",new{state="loaded",at=f.Now.AddMinutes(-1),snapshot=Snapshot});var s=f.Bridge.BeginRestore(Id);f.Bridge.Observe(f.Sample());Require(f.Bridge.Session!.phase=="awaiting_restore","old restore accepted");
            var restarted=new IssueBridge(f.Feedback,f.Root,()=>f.Now);Require(restarted.Session!.attemptId==s.attemptId,"restart lost session");
            f.Now=f.Now.AddSeconds(1);f.Write("character-restore.json",new{state="loaded",at=f.Now,snapshot="wrong"});restarted.Observe(f.Sample());Require(restarted.Session!.phase=="awaiting_restore","wrong save accepted");
            f.Write("character-restore.json",new{state="loaded",at=f.Now,snapshot=Snapshot});restarted.Observe(f.Sample());Require(restarted.Session!.phase=="active","matching restore not activated");
        });
        Test("slot switch pauses and stale result cannot mutate",()=>{using var f=new Fixture();var s=f.Activate();f.Bridge.Observe(f.Sample(2));Require(f.Bridge.Session!.phase=="paused","other character accepted");Reject(()=>f.Bridge.RequireActive(Id,s.attemptId,f.Sample()),"paused result accepted");});
        Test("another restore pauses the active attempt",()=>{using var f=new Fixture();f.Activate();var ops=Path.GetFullPath(Path.Combine(f.Root,"../elden-save-hotkeys/operations.jsonl"));
            // Avoid any shared temp sibling: a nested diagnostic root owns its sibling log.
            var nested=Path.Combine(f.Root,"lab");Directory.CreateDirectory(nested);var bridge=new IssueBridge(f.Feedback,nested,()=>f.Now);
            var dir=Path.Combine(f.Root,"elden-save-hotkeys");Directory.CreateDirectory(dir);File.WriteAllText(Path.Combine(dir,"operations.jsonl"),JsonSerializer.Serialize(new{at=f.Now.AddMilliseconds(1),kind="restore_started"})+"\n");bridge.Observe(f.Sample());Require(bridge.Session!.phase=="paused","later restore ignored");
        });
        Test("pass appends evidence and preserves original bundle",()=>{using var f=new Fixture();var s=f.Activate();var original=File.ReadAllBytes(Path.Combine(f.Folder,"game.png"));
            var save=File.ReadAllBytes(Path.Combine(f.Folder,"character-save.json"));f.Bridge.Complete(Id,s.attemptId,"pass","复测通过",f.Draft(),()=>f.Sample(),()=>"目标").GetAwaiter().GetResult();
            var r=f.Report();Require(r["status"]!.GetValue<string>()==FeedbackStore.Accepted&&r["statusBeforeUserMark"]!.GetValue<string>()=="已修复·待实走","pass mark missing");
            Require(r["description"]!.GetValue<string>()=="原始描述"&&r["response"]!.GetValue<string>()=="已修复：原记录"&&r["extra"]!.GetValue<string>()=="must survive","original metadata lost");
            Require(original.SequenceEqual(File.ReadAllBytes(Path.Combine(f.Folder,"game.png")))&&save.SequenceEqual(File.ReadAllBytes(Path.Combine(f.Folder,"character-save.json"))),"original evidence overwritten");
            Require(Directory.GetFiles(f.Folder,"result.json",SearchOption.AllDirectories).Length==1,"missing outcome");Require(new FeedbackStore(f.Feedback).List().Count==1,"retest created a new issue");
            var restarted=new IssueBridge(f.Feedback,f.Root,()=>f.Now);restarted.Observe(f.Sample());Require(restarted.Session!.phase=="completed","result replay reopened session");
        });
        Test("failed retest reopens accepted issue but retains mark history",()=>{using var f=new Fixture();var s=f.Activate();f.Bridge.Complete(Id,s.attemptId,"pass","第一次通过",f.Draft(),()=>f.Sample(),()=>"目标").GetAwaiter().GetResult();
            f.Now=f.Now.AddSeconds(3);s=f.Activate();f.Bridge.Complete(Id,s.attemptId,"fail","第二次仍有问题",f.Draft(),()=>f.Sample(),()=>"目标").GetAwaiter().GetResult();
            Require(f.Report()["status"]!.GetValue<string>()=="待处理","failure not reopened");Require(Directory.GetFiles(f.Folder,"result.json",SearchOption.AllDirectories).Length==2,"previous result erased");
            var events=File.ReadAllText(Path.Combine(f.Feedback,"user-actions.jsonl"));Require(events.Contains("retest-pass")&&events.Contains("retest-failed"),"mark history lost");
        });
        Test("concurrent report update is preserved and evidence remains",()=>{using var f=new Fixture();var s=f.Activate();
            var capture=new System.Threading.Tasks.TaskCompletionSource<FeedbackCapture>();var draft=f.Draft() with{gameCapture=capture.Task};
            var pending=f.Bridge.Complete(Id,s.attemptId,"fail","并发时的现场",draft,()=>f.Sample(),()=>"目标");
            var newer=f.Report();newer["response"]="另一项最新处理说明";IssueBridge.Atomic(Path.Combine(f.Folder,"report.json"),newer);
            capture.SetResult(new FeedbackCapture(new byte[]{3,4},"fixture"));pending.GetAwaiter().GetResult();
            Require(f.Report()["response"]!.GetValue<string>()=="另一项最新处理说明"&&f.Report()["status"]!.GetValue<string>()=="已修复·待实走","concurrent update overwritten");
            Require(f.Bridge.Session!.phase=="paused"&&Directory.GetFiles(f.Folder,"result.json",SearchOption.AllDirectories).Length==1,"conflict evidence missing");
        });
        Test("durable result recovers a stale active session",()=>{using var f=new Fixture();var s=f.Activate();f.Bridge.Complete(Id,s.attemptId,"pass","通过",f.Draft(),()=>f.Sample(),()=>"目标").GetAwaiter().GetResult();
            IssueBridge.Atomic(Path.Combine(f.Bridge.Root,"session.json"),s);var restarted=new IssueBridge(f.Feedback,f.Root,()=>f.Now);restarted.Observe(f.Sample());
            Require(restarted.Session!.phase=="completed"&&Directory.GetFiles(f.Folder,"result.json",SearchOption.AllDirectories).Length==1,"recovery duplicated result");
        });
        Test("expired retest cannot accept a later character observation",()=>{using var f=new Fixture();f.Activate();f.Now=f.Now.AddHours(13);f.Bridge.Observe(f.Sample());Require(f.Bridge.Session!.phase=="ended","expired session still active");});
        Test("withdrawn ticket cannot be overridden",()=>{using var f=new Fixture(FeedbackStore.Withdrawn);Reject(()=>f.Bridge.BeginRestore(Id),"withdrawn ticket restored for test");});
        Test("unhandled ticket cannot be marked accepted",()=>{using var f=new Fixture("待处理");var s=f.Activate();Reject(()=>f.Bridge.Complete(Id,s.attemptId,"pass","通过",f.Draft(),()=>f.Sample(),()=>"目标").GetAwaiter().GetResult(),"unhandled pass accepted");});
        Test("expired commands are rejected and locate never restores",()=>{using var f=new Fixture();var requestId=Guid.NewGuid().ToString("N");
            IssueBridge.Atomic(Path.Combine(f.Bridge.Root,"requests",requestId+".json"),new{requestId,kind="locate",issueId=Id,at=f.Now.AddMinutes(-3)});
            Require(f.Bridge.Next()==null&&File.Exists(Path.Combine(f.Bridge.Root,"acks",requestId+".json")),"stale request accepted");
            requestId=Guid.NewGuid().ToString("N");IssueBridge.Atomic(Path.Combine(f.Bridge.Root,"requests",requestId+".json"),new{requestId,kind="locate",issueId=Id,at=f.Now});
            Require(f.Bridge.Next()?.issueId==Id&&f.Bridge.Session==null&&!File.Exists(Path.Combine(f.Folder,"character-restore.json")),"locate mutated restore state");
        });
        Test("wrong issue/session and invalid paths refused",()=>{using var f=new Fixture();var s=f.Activate();Reject(()=>f.Bridge.RequireActive(Id,"wrong",f.Sample()),"wrong attempt accepted");Reject(()=>f.Bridge.Folder("../outside"),"path escaped");Require(!IssueBridge.ValidNonce("../x"),"bad command id accepted");});
        Test("website origins are loopback-only",()=>{using var f=new Fixture();IssueBridge.Atomic(Path.Combine(f.Bridge.Root,"website.json"),new{origin="https://attacker.invalid"});Require(f.Bridge.IssueUrl(Id).StartsWith("http://127.0.0.1:"),"remote origin accepted");});
        Test("history can select an exact id without game access",()=>{using var f=new Fixture();var w=new FeedbackWindow(new Window(),()=>f.Sample(),()=>"目标",capture:false,storeOverride:new FeedbackStore(f.Feedback),issueBridge:f.Bridge);w.quiet=true;w.ShowIssue(Id);Require(w.SelectedIssue==Id,"history selection failed");w.Close();});
        Directory.CreateDirectory("work");File.WriteAllText("work/issue-bridge-tests.json",JsonSerializer.Serialize(new{passed=cases.Count,failed=0,cases},new JsonSerializerOptions{WriteIndented=true}));
    }
}
