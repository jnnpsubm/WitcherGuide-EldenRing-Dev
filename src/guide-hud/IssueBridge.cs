using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
using System.Threading.Tasks;

namespace GuideTestHud;

sealed record IssueRetestSession(string issueId,string attemptId,DateTimeOffset requestedAt,
    DateTimeOffset expiresAt,string snapshotId,int slot,string character,string phase,
    DateTimeOffset? loadedAt=null,string? reason=null);
sealed record IssueBridgeCommand(string requestId,string kind,string issueId,DateTimeOffset at,
    string? sessionId=null,string? outcome=null,string? body=null,string? reportSha256=null);

// The HUD is the only writer of retest sessions, outcomes and feedback user marks.
// The website only queues commands. Original screenshots and saved characters are immutable.
sealed class IssueBridge {
    public const int Protocol=1;
    public readonly string FeedbackRoot,Root,DiagnosticRoot;
    static readonly JsonSerializerOptions Json=new(){WriteIndented=true};
    static readonly JsonSerializerOptions Readable=new(){WriteIndented=true,Encoder=System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping};
    static readonly Regex TicketId=new(@"^\d{8}-\d{6}-[a-f0-9]{8}$"),Nonce=new(@"^[a-f0-9]{32}$");
    readonly Func<DateTimeOffset> clock;
    bool saving;
    public IssueBridge(string feedbackRoot,string diagnosticRoot,Func<DateTimeOffset>? clock=null){
        FeedbackRoot=Path.GetFullPath(feedbackRoot);DiagnosticRoot=Path.GetFullPath(diagnosticRoot);
        Root=Path.Combine(FeedbackRoot,"_issue-bridge");this.clock=clock??(()=>DateTimeOffset.UtcNow);
    }
    public static bool ValidIssue(string? id)=>id!=null&&TicketId.IsMatch(id);
    public static bool ValidNonce(string? id)=>id!=null&&Nonce.IsMatch(id);
    public string Folder(string id){if(!ValidIssue(id))throw new ArgumentException("反馈编号无效");return Path.Combine(FeedbackRoot,id);}
    string Attempt(IssueRetestSession s){if(!ValidNonce(s.attemptId))throw new ArgumentException("复测编号无效");return Path.Combine(Folder(s.issueId),"retests",s.attemptId);}
    static JsonObject ReadObject(string file)=>JsonNode.Parse(File.ReadAllText(file,Encoding.UTF8)) as JsonObject??throw new Exception("记录格式无效");
    static string Hash(byte[] bytes)=>Convert.ToHexString(SHA256.HashData(bytes));
    internal static void Atomic(string path,object value,bool replace=true){
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        var tmp=path+".tmp-"+Guid.NewGuid().ToString("N");
        try{
            using(var stream=new FileStream(tmp,FileMode.CreateNew,FileAccess.Write,FileShare.None)){
                var bytes=Encoding.UTF8.GetBytes(JsonSerializer.Serialize(value,Readable));stream.Write(bytes);stream.Flush(true);
            }
            File.Move(tmp,path,replace);
        }finally{if(File.Exists(tmp))File.Delete(tmp);}
    }
    public IssueRetestSession? Session {
        get{
            var path=Path.Combine(Root,"session.json");if(!File.Exists(path))return null;
            var s=JsonSerializer.Deserialize<IssueRetestSession>(File.ReadAllText(path),Json)??throw new Exception("复测会话损坏");
            if(!ValidIssue(s.issueId)||!ValidNonce(s.attemptId)||s.slot<0||s.slot>9)throw new Exception("复测会话编号或角色槽无效");
            return s;
        }
    }
    public bool IsOpen(IssueRetestSession? s)=>s!=null&&s.phase is "awaiting_restore" or "active" or "saving_result" or "paused";
    void WriteSession(IssueRetestSession s)=>Atomic(Path.Combine(Root,"session.json"),s);
    void Event(IssueRetestSession s,string kind,object? detail=null){
        var id=Guid.NewGuid().ToString("N");Atomic(Path.Combine(Attempt(s),"events",id+".json"),new{eventId=id,issueId=s.issueId,attemptId=s.attemptId,at=clock(),kind,detail},false);
    }
    public IssueRetestSession BeginRestore(string issueId){
        var report=ReadObject(Path.Combine(Folder(issueId),"report.json"));
        if(report["status"]?.GetValue<string>()==FeedbackStore.Withdrawn)throw new Exception("请先取消撤回，再开始复测。");
        var save=ReadObject(Path.Combine(Folder(issueId),"character-save.json"));
        var snapshot=save["snapshotId"]?.GetValue<string>();var slot=save["slot"]?.GetValue<int>()??-1;
        if(save["state"]?.GetValue<string>()!="saved"||snapshot==null||!Regex.IsMatch(snapshot,@"^\d{8}-\d{6}-[a-f0-9]{32}$")||slot<0||slot>9)throw new Exception("此反馈没有有效角色存档，未开始复测。");
        var previous=Session;if(IsOpen(previous))End("被用户开始的新复测替代");
        var s=new IssueRetestSession(issueId,Guid.NewGuid().ToString("N"),clock(),clock().AddHours(12),snapshot,slot,save["character"]?.GetValue<string>()??"未知角色","awaiting_restore");
        Atomic(Path.Combine(Attempt(s),"session-start.json"),s,false);WriteSession(s);Event(s,"restore_requested");return s;
    }
    public void RestoreRequestFailed(string reason){var s=Session;if(s!=null&&s.phase=="awaiting_restore"){WriteSession(s with{phase="restore_failed",reason=reason});Event(s,"restore_failed",new{reason});}}
    public void End(string reason="用户结束复测"){
        var s=Session;if(!IsOpen(s))return;
        Event(s!,"ended",new{reason});WriteSession(s! with{phase="ended",reason=reason});
    }
    static bool Fresh(JsonElement sample,DateTimeOffset now,out int slot){
        slot=-1;
        if(sample.ValueKind!=JsonValueKind.Object||!sample.TryGetProperty("at",out var a)||!a.TryGetDateTimeOffset(out var at)||now-at>TimeSpan.FromSeconds(4)||at>now.AddSeconds(1))return false;
        if(!sample.TryGetProperty("saveSlot",out var sl)||!sl.TryGetInt32(out slot)||slot<0)return false;
        return sample.TryGetProperty("hp",out var hp)&&hp.TryGetInt32(out var health)&&health>0;
    }
    public void Observe(JsonElement sample){
        var s=Session;if(!IsOpen(s))return;
        if(s!.expiresAt<clock()){End("复测会话已超过12小时，请重新载入");return;}
        // Recover the narrow crash window after publishing an outcome but before updating session.json.
        if(s.phase=="active"&&File.Exists(Path.Combine(Attempt(s),"result.json"))){WriteSession(s with{phase="saving_result"});ApplyResult(s);return;}
        if(s.phase=="saving_result"){ApplyResult(s);return;}
        if(s.phase=="awaiting_restore"){
            var file=Path.Combine(Folder(s.issueId),"character-restore.json");if(!File.Exists(file))return;
            var r=ReadObject(file);if(!DateTimeOffset.TryParse(r["at"]?.GetValue<string>(),out var at)||at<s.requestedAt)return;
            var state=r["state"]?.GetValue<string>();
            if(state=="failed"){RestoreRequestFailed(r["error"]?.GetValue<string>()??"读档失败");return;}
            if(state!="loaded"||r["snapshot"]?.GetValue<string>()!=s.snapshotId||!Fresh(sample,clock(),out var slot)||slot!=s.slot)return;
            var active=s with{phase="active",loadedAt=at};WriteSession(active);Event(active,"restore_loaded",new{restore=r,runtime=RuntimeVersions()});return;
        }
        if(s.phase=="active"){
            string? reason=null;
            if(Fresh(sample,clock(),out var slot)&&slot!=s.slot)reason="角色槽已切换，请重新载入本单再复测";
            if(HasLaterRestore(s))reason="发生了另一次读档，请重新载入本单再复测";
            if(reason!=null){WriteSession(s with{phase="paused",reason=reason});Event(s,"paused",new{reason});}
        }
    }
    bool HasLaterRestore(IssueRetestSession s){
        if(s.loadedAt==null)return false;
        var path=Path.GetFullPath(Path.Combine(DiagnosticRoot,"../elden-save-hotkeys/operations.jsonl"));
        if(!File.Exists(path))return false;
        using var stream=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite);
        var start=Math.Max(0,stream.Length-256*1024);stream.Seek(start,SeekOrigin.Begin);using var reader=new StreamReader(stream);
        if(start>0)reader.ReadLine();
        while(reader.ReadLine() is string line){
            try{using var d=JsonDocument.Parse(line);var r=d.RootElement;
                if(r.TryGetProperty("kind",out var kind)&&kind.GetString()=="restore_started"&&r.GetProperty("at").GetDateTimeOffset()>s.loadedAt)return true;
            }catch(JsonException){/* An incomplete append is not a completed restore. */}
        }
        return false;
    }
    public IssueRetestSession RequireActive(string issueId,string attemptId,JsonElement sample){
        Observe(sample);var s=Session;
        if(s==null||s.issueId!=issueId||s.attemptId!=attemptId||s.phase!="active")throw new Exception("当前复测会话不匹配，或尚未确认读档成功。请在历史记录中重新载入这张单。");
        if(!Fresh(sample,clock(),out var slot)||slot!=s.slot)throw new Exception("角色状态尚未稳定，未记录复测结果。");
        return s;
    }
    public object RuntimeVersions(){
        var path=Assembly.GetExecutingAssembly().Location;
        JsonNode? loaded=null;bool known=false;
        try{loaded=ReadObject(Path.Combine(DiagnosticRoot,"loaded-content-status.json"));known=loaded["processId"]?.GetValue<int>()==Environment.ProcessId;}catch{}
        return new{processId=Environment.ProcessId,hudAssemblySha256=File.Exists(path)?Hash(File.ReadAllBytes(path)):null,loadedContentKnown=known,loadedContent=loaded};
    }
    public async Task<string> Complete(string issueId,string attemptId,string outcome,string body,FeedbackDraft draft,Func<JsonElement> sample,Func<string> goal,string? requestId=null){
        if(saving)throw new Exception("已有复测结果正在保存，请稍后重试。");
        saving=true;
        try{return await CompleteCore(issueId,attemptId,outcome,body,draft,sample,goal,requestId);}
        finally{saving=false;}
    }
    async Task<string> CompleteCore(string issueId,string attemptId,string outcome,string body,FeedbackDraft draft,Func<JsonElement> sample,Func<string> goal,string? requestId){
        if(outcome is not ("pass" or "fail"))throw new ArgumentException("复测结果无效");
        body=body.Trim();if(body.Length==0||body.Length>8000)throw new ArgumentException("请填写复测结果，最多8000字。");
        var s=RequireActive(issueId,attemptId,sample());
        var reportPath=Path.Combine(Folder(issueId),"report.json");var beforeBytes=File.ReadAllBytes(reportPath);var before=ReadObject(reportPath);var status=before["status"]?.GetValue<string>()??"";
        if(status==FeedbackStore.Withdrawn)throw new Exception("此单已撤回；请先取消撤回。");
        if(outcome=="pass"&&status!=FeedbackStore.Accepted&&!FeedbackStore.CanAccept(status))throw new Exception("此单尚未处理，按现有规则不能标实走通过。");
        var captureStore=new FeedbackStore(Path.Combine(Attempt(s),"evidence"));
        var captured=await captureStore.Save("问题",body,draft,sample(),goal(),DiagnosticRoot);
        RequireActive(issueId,attemptId,sample()); // A character switch while capturing must not attest another session.
        var eventId=Guid.NewGuid().ToString("N");
        var record=new{eventId,issueId,attemptId,requestId,at=clock(),kind="result",outcome,body,statusBefore=status,
            expectedReportSha256=Hash(beforeBytes),reportBefore=before,
            evidencePath=Path.GetRelativePath(Folder(issueId),captured.folder).Replace('\\','/'),
            runtime=RuntimeVersions(),snapshotId=s.snapshotId,slot=s.slot,character=s.character};
        Atomic(Path.Combine(Attempt(s),"result.json"),record,false);
        WriteSession(s with{phase="saving_result"});ApplyResult(s);return eventId;
    }
    void ApplyResult(IssueRetestSession s){
        var result=ReadObject(Path.Combine(Attempt(s),"result.json"));var eventId=result["eventId"]!.GetValue<string>();
        var path=Path.Combine(Folder(s.issueId),"report.json");var bytes=File.ReadAllBytes(path);var report=ReadObject(path);
        if(report["lastRetestEvent"]?.GetValue<string>()!=eventId){
            if(Hash(bytes)!=result["expectedReportSha256"]?.GetValue<string>()){
                Atomic(Path.Combine(Attempt(s),"sync.json"),new{state="conflict",at=clock(),error="原反馈在采集期间已更新，证据已保存，状态未覆盖"});
                WriteSession(s with{phase="paused",reason="复测证据已保存，但反馈状态并发更新，请检查网站记录"});return;
            }
            var prior=report["status"]?.GetValue<string>()??"";var passed=result["outcome"]?.GetValue<string>()=="pass";
            if(prior==FeedbackStore.Withdrawn)throw new Exception("此单已撤回，复测结果不能覆盖撤回标记。");
            var next=passed?FeedbackStore.Accepted:"待处理";
            if(passed&&prior!=FeedbackStore.Accepted){report["statusBeforeUserMark"]=prior;report["userAcceptedAt"]=clock();}
            if(!passed){report.Remove("statusBeforeUserMark");report.Remove("userAcceptedAt");report.Remove("userWithdrawnAt");}
            report["status"]=next;report["lastRetestEvent"]=eventId;
            var entry=JsonSerializer.Deserialize<FeedbackEntry>(report.ToJsonString())!;
            report["display"]=FeedbackStore.DisplayText(entry.createdAt,entry.kind,next,entry.description);
            var tmp=path+".retest-"+eventId;
            File.WriteAllText(tmp,report.ToJsonString(Readable),new UTF8Encoding(bytes.Length>=3&&bytes[0]==0xEF&&bytes[1]==0xBB&&bytes[2]==0xBF));
            File.Move(tmp,path,true);
            // The outcome file remains authoritative if this auxiliary history append fails.
            try{File.AppendAllText(Path.Combine(FeedbackRoot,"user-actions.jsonl"),JsonSerializer.Serialize(new{at=clock(),id=s.issueId,action=passed?"retest-pass":"retest-failed",@from=prior,to=next,eventId,attemptId=s.attemptId,goal=entry.goal})+"\n",new UTF8Encoding(false));}catch{}
        }
        Atomic(Path.Combine(Attempt(s),"sync.json"),new{state="applied",at=clock(),eventId});
        WriteSession(s with{phase="completed",reason=result["outcome"]?.GetValue<string>()=="pass"?"用户复测通过":"用户复测失败，已重新待处理"});
    }
    // A user can confirm a repair during normal play, without restoring a save.
    // This records their statement only: no borrowed session, screenshot or slot.
    public string ConfirmUserResult(IssueBridgeCommand c,string evidencePath="",object? capturedRuntime=null,int? capturedSlot=null){
        if(saving||Session is {phase:"saving_result"} pending&&pending.issueId==c.issueId)throw new Exception("已有复测结果正在保存，请稍后重试。");
        if(c.kind!="user-result"||!ValidIssue(c.issueId)||!ValidNonce(c.requestId)||c.outcome is not ("pass" or "fail")||string.IsNullOrWhiteSpace(c.body)||c.body.Length>8000||c.reportSha256 is not {Length:64})throw new Exception("用户确认内容无效，请刷新后重试。");
        var dir=Path.Combine(Folder(c.issueId),"retests",c.requestId);var outcomeFile=Path.Combine(dir,"result.json");var reportFile=Path.Combine(Folder(c.issueId),"report.json");
        var bytes=File.ReadAllBytes(reportFile);var report=ReadObject(reportFile);var prior=report["status"]?.GetValue<string>()??"";
        var eventId=c.requestId;var applied=report["lastRetestEvent"]?.GetValue<string>()==eventId;
        if(!applied){
            if(!string.Equals(Hash(bytes),c.reportSha256,StringComparison.OrdinalIgnoreCase))throw new Exception("原反馈刚刚发生变化，未覆盖状态；请刷新后重新提交。");
            if(prior==FeedbackStore.Withdrawn)throw new Exception("这张单已撤回，请先取消撤回。");
            if(c.outcome=="pass"&&prior!=FeedbackStore.Accepted&&!FeedbackStore.CanAccept(prior))throw new Exception("这张单还没有处理，不能标复测通过。");
        }
        if(File.Exists(outcomeFile)){
            var old=ReadObject(outcomeFile);
            if(old["requestId"]?.GetValue<string>()!=c.requestId||old["captureMode"]?.GetValue<string>()!="user_confirmation"||old["outcome"]?.GetValue<string>()!=c.outcome||old["body"]?.GetValue<string>()!=c.body.Trim())throw new Exception("请求编号与已保存的用户确认不一致。");
        }else{
            Atomic(outcomeFile,new{eventId,issueId=c.issueId,attemptId=c.requestId,requestId=c.requestId,at=clock(),kind="result",outcome=c.outcome,body=c.body.Trim(),statusBefore=prior,
                captureMode="user_confirmation",evidencePath,snapshotId=(string?)null,slot=capturedSlot,runtime=capturedRuntime,expectedReportSha256=c.reportSha256},false);
        }
        if(!applied){
            // No await between fresh report check and atomic update: HUD marks are
            // handled on this same dispatcher. Also detect external report edits.
            if(!string.Equals(Hash(File.ReadAllBytes(reportFile)),c.reportSha256,StringComparison.OrdinalIgnoreCase)){Atomic(Path.Combine(dir,"sync.json"),new{state="conflict",at=clock(),error="原反馈已变化，用户确认保留但状态未覆盖"});throw new Exception("原反馈已变化，未覆盖状态；请刷新后重试。");}
            var passed=c.outcome=="pass";var next=passed?FeedbackStore.Accepted:"待处理";
            if(passed&&prior!=FeedbackStore.Accepted){report["statusBeforeUserMark"]=prior;report["userAcceptedAt"]=clock();}
            if(!passed){report.Remove("statusBeforeUserMark");report.Remove("userAcceptedAt");report.Remove("userWithdrawnAt");}
            report["status"]=next;report["lastRetestEvent"]=eventId;
            var entry=JsonSerializer.Deserialize<FeedbackEntry>(report.ToJsonString())!;
            report["display"]=FeedbackStore.DisplayText(entry.createdAt,entry.kind,next,entry.description);
            Atomic(reportFile,report);
            try{File.AppendAllText(Path.Combine(FeedbackRoot,"user-actions.jsonl"),JsonSerializer.Serialize(new{at=clock(),id=c.issueId,action=passed?"retest-pass":"retest-failed",@from=prior,to=next,eventId,attemptId=c.requestId,goal=entry.goal,source="website_user_confirmation"})+"\n",new UTF8Encoding(false));}catch{}
        }
        Atomic(Path.Combine(dir,"sync.json"),new{state="applied",at=clock(),eventId,captureMode="user_confirmation"});
        return eventId;
    }
    public void Heartbeat(){
        Atomic(Path.Combine(Root,"hud.json"),new{protocolVersion=Protocol,at=clock(),processId=Environment.ProcessId,capabilities=new[]{"locate","retest","result","user-result","end"}});
    }
    public IssueBridgeCommand? Next(){
        var dir=Path.Combine(Root,"requests");if(!Directory.Exists(dir))return null;
        foreach(var path in Directory.EnumerateFiles(dir,"*.json").OrderBy(File.GetLastWriteTimeUtc)){
            var id=Path.GetFileNameWithoutExtension(path);if(!ValidNonce(id))continue;
            if(File.Exists(Path.Combine(Root,"acks",id+".json")))continue;
            IssueBridgeCommand? c=null;
            try{
                if(new FileInfo(path).Length>50000)throw new Exception("请求过大");
                c=JsonSerializer.Deserialize<IssueBridgeCommand>(File.ReadAllText(path),Json);
                if(c==null||c.requestId!=id||!ValidIssue(c.issueId)||c.kind is not ("locate" or "result" or "user-result" or "end")||!File.Exists(Path.Combine(Folder(c.issueId),"report.json")))throw new Exception("请求无效");
                if(clock()-c.at>TimeSpan.FromMinutes(2)||c.at>clock().AddSeconds(5))throw new Exception("请求已过期，请在网站重新点击");
                return c;
            }catch(Exception ex){Atomic(Path.Combine(Root,"acks",id+".json"),new{requestId=id,issueId=c?.issueId,state="error",at=clock(),message=ex.Message});}
        }
        return null;
    }
    public void Ack(IssueBridgeCommand c,string state,string message)=>Atomic(Path.Combine(Root,"acks",c.requestId+".json"),new{c.requestId,c.issueId,state,at=clock(),message});
    public bool CommandAlreadyApplied(IssueBridgeCommand c){
        if(!ValidNonce(c.sessionId))return false;
        var dir=Path.Combine(Folder(c.issueId),"retests",c.sessionId!);
        if(!File.Exists(Path.Combine(dir,"result.json"))||!File.Exists(Path.Combine(dir,"sync.json")))return false;
        return ReadObject(Path.Combine(dir,"result.json"))["requestId"]?.GetValue<string>()==c.requestId&&ReadObject(Path.Combine(dir,"sync.json"))["state"]?.GetValue<string>()=="applied";
    }
    public string IssueUrl(string issueId){
        if(!ValidIssue(issueId))throw new ArgumentException("反馈编号无效");
        var origin="http://127.0.0.1:8766";
        try{var value=ReadObject(Path.Combine(Root,"website.json"))["origin"]?.GetValue<string>();
            if(Uri.TryCreate(value,UriKind.Absolute,out var uri)&&uri.Scheme=="http"&&uri.Host=="127.0.0.1"&&uri.AbsolutePath=="/"&&uri.Query.Length==0&&uri.Fragment.Length==0&&uri.UserInfo.Length==0)origin=uri.GetLeftPart(UriPartial.Authority);
        }catch{}
        return origin+"/#issue/"+issueId;
    }
    public void OpenWebsite(string issueId)=>Process.Start(new ProcessStartInfo(IssueUrl(issueId)){UseShellExecute=true});
}
