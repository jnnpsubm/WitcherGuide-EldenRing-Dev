using System;
using System.Collections.Concurrent;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace GuideTestHud;

sealed class Backend : IDisposable {
    readonly ConcurrentDictionary<int, TaskCompletionSource<JsonElement>> pending = new();
    readonly SemaphoreSlim writerLock = new(1,1);
    Process? process;
    int sequence;
    string? threadId, turnId;
    TaskCompletionSource<string>? completion;
    readonly StringBuilder answer = new();
    public event Action<string>? Delta;
    public event Action<string>? Status;
    public string Model { get; private set; } = "Codex";
    public static string Root => Path.GetFullPath(Path.Combine(AppContext.BaseDirectory,".."));
    readonly string sessionFile;
    public Backend(string sessionFile="hud-codex-session.json"){this.sessionFile=sessionFile;}
    string StatePath => Path.Combine(Root,sessionFile);
    const string Instructions = "你是艾尔登法环中文攻略向导。用户喜欢单线指引，所有场所均按全收集规划，避免错过任务。到达新场所先核对固定拾取清单，宝箱、尸体光点、强化材料、普通消耗品和保证奖励不能因价值低而略过，收齐已知固定点后才安排离开。只拿关键奖励不能代表地点清完；缺点位、映射或当前状态的条目标为未核对。随机掉落、可再生采集及邻近区域分别说明，不混作已完成。按请求的JSON schema输出，每个目标是一个有明确结束条件的交互单元，120字左右。同一NPC快速连续对话应合并到最终回应，不拆成逐句待办。批量预备路线可以给多个有先后依赖的小目标，但假设将来完成不等于玩家已经完成。请求可能包含本地只读内存提供的地图、等级、血量，以及用户确认。明确区分读到的状态和用户报告；不要把到达区域等同于完成交谈、交付、获得奖励或全收集。不要假设背包物品、死根数量或未提供的任务状态。不要运行命令、修改文件或游戏、发送外部消息。只能用随附资料研究检测，不得编造事件ID。清单核对和资料研究是后台责任，不得将检查一圈、记录光点或确认没有遗漏作为玩家待办。只给出具体对象和可验收事件的行动。";

    public static string FindCodex() {
        var baseDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"OpenAI","Codex","bin");
        if (Directory.Exists(baseDir)) {
            var files = Directory.GetFiles(baseDir,"codex.exe",SearchOption.AllDirectories);
            Array.Sort(files,(a,b)=>File.GetLastWriteTimeUtc(b).CompareTo(File.GetLastWriteTimeUtc(a)));
            if (files.Length>0) return files[0];
        }
        throw new InvalidOperationException("未找到桌面版 Codex 后端，请安装或启动 Codex 后重试。");
    }
    public async Task ConnectAsync() {
        if(process is {HasExited:false}) return;
        var psi = new ProcessStartInfo(FindCodex()) { UseShellExecute=false, RedirectStandardInput=true, RedirectStandardOutput=true, RedirectStandardError=true, CreateNoWindow=true, WorkingDirectory=Root, StandardOutputEncoding=Encoding.UTF8, StandardErrorEncoding=Encoding.UTF8 };
        psi.ArgumentList.Add("app-server"); psi.ArgumentList.Add("--stdio");
        foreach(var setting in new[]{"mcp_servers={}","features.shell_tool=false","features.unified_exec=false","features.apply_patch_freeform=false","web_search=\"disabled\""}) { psi.ArgumentList.Add("-c"); psi.ArgumentList.Add(setting); }
        process=Process.Start(psi) ?? throw new Exception("Codex 后端启动失败。");
        _=ReadAsync(process);
        _=Task.Run(async()=> { while(await process.StandardError.ReadLineAsync() is not null) { /* Drain without retaining credential-bearing diagnostics. */ } });
        await CallAsync("initialize",new {clientInfo=new {name="elden_guide_hud",title="Elden Codex",version="0.1.0"}});
        await WriteAsync(new {method="initialized",@params=new {}});
        var account = await CallAsync("account/read",new {});
        if(!account.TryGetProperty("account",out var a) || a.ValueKind==JsonValueKind.Null) throw new Exception("请先在 Codex 中登录 ChatGPT，然后退出并重开此窗口。");
        if(File.Exists(StatePath)) {
            try { using var doc=JsonDocument.Parse(await File.ReadAllTextAsync(StatePath)); threadId=doc.RootElement.GetProperty("threadId").GetString(); } catch { threadId=null; }
        }
        JsonElement result;
        if(threadId!=null) {
            try { result=await CallAsync("thread/resume",new {threadId,cwd=Root,approvalPolicy="never",sandbox="read-only",developerInstructions=Instructions}); }
            catch { threadId=null; result=await NewThreadAsync(); }
        } else result=await NewThreadAsync();
        threadId=result.GetProperty("thread").GetProperty("id").GetString();
        if(result.TryGetProperty("model",out var model)) Model=model.GetString()??"Codex";
        await File.WriteAllTextAsync(StatePath,JsonSerializer.Serialize(new {threadId}),Encoding.UTF8);
        Status?.Invoke("已连接 · " + Model);
    }
    Task<JsonElement> NewThreadAsync()=>CallAsync("thread/start",new {cwd=Root,approvalPolicy="never",sandbox="read-only",developerInstructions=Instructions});
    public async Task<string> AskAsync(string text, object? outputSchema=null) {
        await ConnectAsync();
        answer.Clear(); turnId=null;
        completion=new(TaskCreationOptions.RunContinuationsAsynchronously);
        var result=await CallAsync("turn/start",new {threadId,input=new[]{new {type="text",text}},outputSchema});
        turnId=result.GetProperty("turn").GetProperty("id").GetString();
        try { return await completion.Task.WaitAsync(TimeSpan.FromMinutes(3)); }
        catch(TimeoutException) { await InterruptAsync(); throw new Exception("本次响应超时，已请求停止。请稍后重试。"); }
        finally { turnId=null; }
    }
    public async Task InterruptAsync() { if(turnId!=null && threadId!=null) await CallAsync("turn/interrupt",new {threadId,turnId}); }
    async Task<JsonElement> CallAsync(string method,object parameters) {
        var id=Interlocked.Increment(ref sequence); var tcs=new TaskCompletionSource<JsonElement>(TaskCreationOptions.RunContinuationsAsynchronously); pending[id]=tcs;
        try { await WriteAsync(new {id,method,@params=parameters}); return await tcs.Task.WaitAsync(TimeSpan.FromSeconds(45)); }
        finally {pending.TryRemove(id,out _);}
    }
    async Task WriteAsync(object value) {
        await writerLock.WaitAsync();
        try { if(process==null || process.HasExited) throw new Exception("Codex 连接已断开。"); await process.StandardInput.WriteLineAsync(JsonSerializer.Serialize(value)); await process.StandardInput.FlushAsync(); }
        finally { writerLock.Release(); }
    }
    async Task ReadAsync(Process p) {
        try {
            while(await p.StandardOutput.ReadLineAsync() is string line) {
                using var doc=JsonDocument.Parse(line); var root=doc.RootElement;
                if(root.TryGetProperty("id",out var id) && !root.TryGetProperty("method",out _)) {
                    if(id.TryGetInt32(out var n) && pending.TryRemove(n,out var tcs)) {
                        if(root.TryGetProperty("error",out var error)) tcs.TrySetException(new Exception(error.TryGetProperty("message",out var msg)?msg.GetString():"Codex 请求失败"));
                        else tcs.TrySetResult(root.GetProperty("result").Clone());
                    }
                    continue;
                }
                if(!root.TryGetProperty("method",out var m)) continue;
                // This client never grants a tool approval or executes a server-requested tool.
                if(root.TryGetProperty("id",out var requestId)) {
                    await WriteAsync(new {id=requestId.Clone(),error=new {code=-32601,message="This game chat client does not support tool execution or approvals."}}); continue;
                }
                var method=m.GetString(); if(!root.TryGetProperty("params",out var param)) continue;
                if(method=="item/agentMessage/delta") { var delta=param.GetProperty("delta").GetString()??""; answer.Append(delta); Delta?.Invoke(delta); }
                if(method=="turn/completed") {
                    var turn=param.GetProperty("turn"); var status=turn.GetProperty("status").GetString();
                    if(status=="failed") { var detail=turn.TryGetProperty("error",out var e)&&e.ValueKind==JsonValueKind.Object&&e.TryGetProperty("message",out var em)?em.GetString():"请求失败"; completion?.TrySetException(new Exception(detail)); }
                    else completion?.TrySetResult(answer.Length>0?answer.ToString():status=="interrupted"?"已停止回答。":"未收到文本回答。");
                }
            }
        } catch(Exception ex) { Fail(ex); }
        finally { Fail(new Exception("Codex 后端连接已结束，请退出并重开向导。")); }
    }
    void Fail(Exception ex) { foreach(var pair in pending) pair.Value.TrySetException(ex); completion?.TrySetException(ex); }
    public void Dispose() { try { if(process is {HasExited:false}) process.Kill(true); } catch {} process?.Dispose(); }
}



