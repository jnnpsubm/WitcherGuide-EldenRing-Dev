using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Threading;

namespace GuideTestHud;

interface ITrajectorySource : IDisposable {
 long Reads {get;} long ReadBytes {get;}
 TrajectoryMemory.Sample ReadSample();
}

sealed record TrajectorySettings(bool enabled=false,int groundHz=5,int activeHz=25,int maxReadsPerSecond=1500,double maxSampleMs=12,double maxThreadCpuMsPerSecond=20,int queueCapacity=4096,int rotateMiB=16,string? mode=null) {
 public const string ModeOff="off";
 public const string ModeVerifyOnly="verify_only";
 public const string ModeFull="full";
 public static string NormalizeMode(string? raw,bool legacyEnabled){
  if(!string.IsNullOrWhiteSpace(raw)){
   var m=raw.Trim().ToLowerInvariant();
   if(m is ModeOff or ModeVerifyOnly or ModeFull)return m;
  }
  return legacyEnabled?ModeFull:ModeOff;
 }
 public static string NextMode(string? current)=>NormalizeMode(current,false) switch{
  ModeOff=>ModeVerifyOnly,
  ModeVerifyOnly=>ModeFull,
  _=>ModeOff
 };
 [System.Text.Json.Serialization.JsonIgnore] public string EffectiveMode=>NormalizeMode(mode,enabled);
 [System.Text.Json.Serialization.JsonIgnore] public bool IsVerifyOnly=>EffectiveMode==ModeVerifyOnly;
 [System.Text.Json.Serialization.JsonIgnore] public bool IsFull=>EffectiveMode==ModeFull;
 public TrajectorySettings Bounded(){
  var eff=NormalizeMode(mode,enabled);
  return this with {enabled=eff!=ModeOff,mode=eff,groundHz=Math.Clamp(groundHz,1,10),activeHz=Math.Clamp(activeHz,5,30),maxReadsPerSecond=Math.Clamp(maxReadsPerSecond,100,2000),maxSampleMs=Math.Clamp(maxSampleMs,2,50),maxThreadCpuMsPerSecond=Math.Clamp(maxThreadCpuMsPerSecond,5,100),queueCapacity=Math.Clamp(queueCapacity,128,8192),rotateMiB=Math.Clamp(rotateMiB,1,64)};
 }
 public static string PathFor(string root)=>Path.Combine(root,"trajectory-settings.json");
 // Missing file or unreadable file uses the new default (off). An existing file is respected as an explicit choice and is never rewritten here.
 public static TrajectorySettings Load(string root){try{var p=PathFor(root);if(!File.Exists(p))return new TrajectorySettings().Bounded();return (System.Text.Json.JsonSerializer.Deserialize<TrajectorySettings>(File.ReadAllText(p))??new TrajectorySettings()).Bounded();}catch{return new TrajectorySettings().Bounded();}}
 public static bool RecordingEnabled(string root)=>Load(root).enabled;
}

// One sampler and one writer in the HUD process. UI publishes immutable context only.
// A blocked RPM can stall this background sampler, never the UI; no replacement
// reader threads are spawned. Its timeout/missed deadlines are recorded on return.
sealed class TrajectoryRecorder : IDisposable {
 sealed record Context(JsonElement snapshot,string? goal,DateTimeOffset at,bool? stepNeedsVerification=null);
 sealed record Pending(TrajectoryMemory.Sample? sample,long sequence,long segment,string? boundary,object metrics,Context? context,OfflineRoute? route=null);
 sealed class VerifiedStepsIndex {
  public HashSet<string> Verified {get;}=new(StringComparer.Ordinal);
  public HashSet<string> Pending {get;}=new(StringComparer.Ordinal);
  public Dictionary<string,string> VerifiedRouteHashes {get;}=new(StringComparer.Ordinal);
  public DateTime LastWriteUtc;
  public long CheckedTick;
 }
 static readonly ConcurrentDictionary<string,VerifiedStepsIndex> verifiedCache=new(StringComparer.OrdinalIgnoreCase);
 static VerifiedStepsIndex GetVerifiedIndex(string root){
  var now=Environment.TickCount64;
  if(verifiedCache.TryGetValue(root,out var cached)&&now-cached.CheckedTick<2000)return cached;
  var path=File.Exists(Path.Combine(root,"verified-steps.json"))?Path.Combine(root,"verified-steps.json"):Path.Combine(root,"data/guides/verified-steps.json");
  var mtime=File.Exists(path)?File.GetLastWriteTimeUtc(path):DateTime.MinValue;
  if(cached!=null&&cached.LastWriteUtc==mtime){cached.CheckedTick=now;return cached;}
  var idx=new VerifiedStepsIndex{LastWriteUtc=mtime,CheckedTick=now};
  if(File.Exists(path)){
   try{
    using var doc=JsonDocument.Parse(File.ReadAllText(path));
    var el=doc.RootElement;
    if(el.TryGetProperty("verifiedSteps",out var vs)&&vs.ValueKind==JsonValueKind.Array){
     foreach(var item in vs.EnumerateArray())if(item.ValueKind==JsonValueKind.String&&!string.IsNullOrWhiteSpace(item.GetString()))idx.Verified.Add(item.GetString()!);
    }
    if(el.TryGetProperty("pendingVerifySteps",out var pv)&&pv.ValueKind==JsonValueKind.Array){
     foreach(var item in pv.EnumerateArray())if(item.ValueKind==JsonValueKind.String&&!string.IsNullOrWhiteSpace(item.GetString()))idx.Pending.Add(item.GetString()!);
    }
    if(el.TryGetProperty("verifiedRouteHashes",out var vh)&&vh.ValueKind==JsonValueKind.Object){
     foreach(var prop in vh.EnumerateObject()){
      if(prop.Value.ValueKind==JsonValueKind.String&&!string.IsNullOrWhiteSpace(prop.Value.GetString())){
       idx.Verified.Add(prop.Name);
       idx.VerifiedRouteHashes[prop.Name]=prop.Value.GetString()!;
      }
     }
    }
   }catch{}
  }
  verifiedCache[root]=idx;
  return idx;
 }
 internal static void InvalidateVerifiedCache(string root)=>verifiedCache.TryRemove(root,out _);
 internal static bool NeedsContinuousVerification(string root,string? goal,string? routeHash,bool? explicitNeedsVerification){
  if(explicitNeedsVerification==true)return true;
  var idx=GetVerifiedIndex(root);
  if(string.IsNullOrWhiteSpace(goal))return explicitNeedsVerification??false;
  if(idx.Pending.Contains(goal))return true;
  if(idx.VerifiedRouteHashes.TryGetValue(goal,out var expectedHash)&&!string.IsNullOrEmpty(routeHash)&&!string.Equals(expectedHash,routeHash,StringComparison.OrdinalIgnoreCase))return true;
  if(explicitNeedsVerification==false)return false;
  if(idx.Verified.Contains(goal))return false;
  return true;
 }
 internal static bool IsStationarySuppressed(TrajectoryMemory.Sample? previous,TrajectoryMemory.Sample current,string? previousGoal,string? currentGoal,string? previousRouteHash,string? currentRouteHash,bool hasBoundary){
  if(previous==null||hasBoundary||current.rapid)return false;
  if(previous.session!=current.session||previous.saveSlot!=current.saveSlot||previous.map!=current.map)return false;
  if(previous.hp!=current.hp||previous.maxHp!=current.maxHp)return false;
  if(previous.grounded!=current.grounded||previous.mounted!=current.mounted)return false;
  if(previousGoal!=currentGoal||previousRouteHash!=currentRouteHash)return false;
  var dt=(current.at-previous.at).TotalSeconds;
  if(dt<0||dt>=2.0)return false;
  double dx=current.pos[0]-previous.pos[0],dy=Math.Abs(current.pos[1]-previous.pos[1]),dz=current.pos[2]-previous.pos[2];
  return Math.Sqrt(dx*dx+dz*dz)<0.15&&dy<0.15;
 }
 static int activeReader;static readonly ConcurrentDictionary<string,TrajectoryRecorder> instances=new();
 readonly string root,recorderId=Guid.NewGuid().ToString("N");readonly JsonElement attachment;
 int ownsLease;
 readonly Func<ITrajectorySource>? sourceFactory;readonly Action? writerHook;
 readonly BlockingCollection<Pending> queue;readonly ManualResetEvent stop=new(false);readonly Thread sampler,writer;
 TrajectorySettings settings;Context? context;int disposed;long sequence,segment,dropped,failures,lateSamples,writeErrors,writtenBytes,suppressedSamples;
 double writerCpuMs;long writerBytesPerSecond;
 public TrajectoryRecorder(string root,JsonElement attachment,TrajectorySettings? initial=null,Func<ITrajectorySource>? sourceFactory=null,Action? writerHook=null){
  this.sourceFactory=sourceFactory;this.writerHook=writerHook;
  this.root=root;this.attachment=attachment.Clone();settings=(initial??new()).Bounded();queue=new(settings.queueCapacity);
  writer=new Thread(WriteLoop){IsBackground=true,Priority=ThreadPriority.BelowNormal,Name="Guide trajectory writer"};
  sampler=new Thread(SampleLoop){IsBackground=true,Priority=ThreadPriority.BelowNormal,Name="Guide trajectory sampler"};
  instances.TryAdd(recorderId,this);writer.Start();sampler.Start();
 }
 internal long Dropped=>Interlocked.Read(ref dropped);
 internal long SuppressedSamples=>Interlocked.Read(ref suppressedSamples);
 public void Publish(JsonElement value,string? goal,bool? stepNeedsVerification=null)=>Volatile.Write(ref context,new(value.Clone(),goal,value.GetProperty("at").GetDateTimeOffset(),stepNeedsVerification));
 static double CpuMs(){return GetThreadTimes(GetCurrentThread(),out _,out _,out var kernel,out var user)?(kernel+user)/10000.0:double.NaN;}
 void Enqueue(Pending row){if(!queue.TryAdd(row)){Interlocked.Increment(ref dropped);}}
 void SampleLoop(){
  var acquired=false;
  try{
   while(!stop.WaitOne(0)&&!(acquired=Interlocked.CompareExchange(ref activeReader,1,0)==0))stop.WaitOne(100);
   if(!acquired)return;Interlocked.Exchange(ref ownsLease,1);
   using var memory=sourceFactory?.Invoke()??new TrajectoryMemory(attachment);TrajectoryMemory.Sample? previous=null;
   long nextConfig=0,windowStart=Environment.TickCount64,readsStart=memory.Reads;double cpuStart=CpuMs();int missed=0;double readMs=0,windowCpu=0;long windowReads=0;bool degraded=false,wasEnabled=settings.enabled,everRecorded=settings.enabled;
   string? boundary="recorder_start";string? lastError=null;var configError=(string?)null;
   while(!stop.WaitOne(0)){
    var now=Environment.TickCount64;
    if(now>=nextConfig){nextConfig=now+1000;try{var p=Path.Combine(root,"trajectory-settings.json");if(File.Exists(p))settings=(JsonSerializer.Deserialize<TrajectorySettings>(File.ReadAllText(p))??throw new Exception("empty_settings")).Bounded() with{queueCapacity=queue.BoundedCapacity};configError=null;}catch(Exception ex){configError=ex.GetType().Name;}}
    var cfg=settings;
    if(!cfg.enabled){if(wasEnabled){segment++;Enqueue(new(null,++sequence,segment,"recording_disabled",new{dropped,failures},null));previous=null;}wasEnabled=false;stop.WaitOne(200);continue;}
    if(!wasEnabled){wasEnabled=true;everRecorded=true;boundary="recording_enabled";}
    if(now-windowStart>=1000){windowCpu=CpuMs()-cpuStart;windowReads=memory.Reads-readsStart;degraded=windowCpu+Volatile.Read(ref writerCpuMs)>cfg.maxThreadCpuMsPerSecond||readMs>cfg.maxSampleMs;windowStart=now;cpuStart=CpuMs();readsStart=memory.Reads;}
    // Leave a whole sample's upper bound before the cap. All optional reads are bounded.
    if(memory.Reads-readsStart+64>cfg.maxReadsPerSecond){missed++;stop.WaitOne((int)Math.Clamp(1000-(now-windowStart),1,1000));boundary="read_budget_gap";continue;}
    var started=Stopwatch.GetTimestamp();TrajectoryMemory.Sample? sample=null;sequence++;
    try{sample=memory.ReadSample();readMs=Stopwatch.GetElapsedTime(started).TotalMilliseconds;if(readMs>cfg.maxSampleMs){lateSamples++;throw new Exception("sample_deadline_exceeded");}lastError=null;}
    catch(Exception ex){failures++;segment++;boundary=ex.Message;previous=null;if(lastError!=ex.Message){Enqueue(new(null,sequence,segment,"read_gap",new{error=ex.Message,readMs,dropped,failures,lateSamples},null));lastError=ex.Message;}stop.WaitOne(200);continue;}
    double dt=previous==null?0:(sample.at-previous.at).TotalSeconds;
    if(previous!=null){
     if(sample.session!=previous.session||sample.saveSlot!=previous.saveSlot)boundary="character_session_change";
     else if(sample.map!=previous.map)boundary="map_change";
     else if(dt<=0||dt>1)boundary="sample_time_gap";
     else if(Distance(sample.pos,previous.pos)>20)boundary="position_discontinuity_possible_teleport";
     else if(sample.hp==0||previous.hp==0)boundary="death_or_respawn";
     else if(sample.maxHp!=previous.maxHp)boundary="max_hp_changed";
    }
    if(boundary!=null)segment++;
    var vertical=previous!=null&&boundary==null&&dt>0?Math.Abs(sample.pos[1]-previous.pos[1])/dt:0;
    var hz=degraded?Math.Min(2,cfg.groundHz):sample.rapid||vertical>.5?cfg.activeHz:cfg.groundHz;
    var metrics=new{readCalls=memory.Reads,readBytes=memory.ReadBytes,readMs,previousWindowReads=windowReads,previousWindowThreadCpuMs=double.IsFinite(windowCpu)?(double?)windowCpu:null,threadCpuAvailable=double.IsFinite(windowCpu),previousWindowWriterCpuMs=Volatile.Read(ref writerCpuMs),previousWindowWriteBytes=Interlocked.Read(ref writerBytesPerSecond),droppedSamples=Interlocked.Read(ref dropped),suppressedSamples=Interlocked.Read(ref suppressedSamples),readFailures=failures,lateSamples,missedDeadlines=missed,writeErrors=Interlocked.Read(ref writeErrors),exportFailures=Interlocked.Read(ref TrajectoryBuffer.ExportFailures),writtenBytes=Interlocked.Read(ref writtenBytes),queueDepth=queue.Count,requestedHz=hz,mode=cfg.EffectiveMode,degraded,configError};
    Enqueue(new(sample,sequence,segment,boundary,metrics,Volatile.Read(ref context),WorldMarkerBridge.LastRoute));boundary=null;previous=sample;
    var remaining=1000.0/hz-Stopwatch.GetElapsedTime(started).TotalMilliseconds;if(remaining<0)missed++;else stop.WaitOne((int)Math.Ceiling(remaining));
   }
   if(everRecorded)Enqueue(new(null,++sequence,++segment,"recorder_stopped",new{dropped,failures,lateSamples,writtenBytes,writeErrors},null));
  }catch(Exception ex){if(settings.enabled)Enqueue(new(null,++sequence,++segment,"recorder_unavailable",new{error=ex.Message,dropped,failures},null));}
  finally{queue.CompleteAdding();}
 }
 static double Distance(float[] a,float[] b)=>Math.Sqrt(a.Zip(b,(x,y)=>(double)(x-y)*(x-y)).Sum());
 static float[] InRouteFrame(string sampleMap,float[] p,string routeMap){
  if(sampleMap==routeMap)return p;
  var s=sampleMap.Split('_');if(s.Length==4&&routeMap==s[0]+"_00_00_00"&&(s[0]=="m60"||s[0]=="m61")&&int.TryParse(s[1],out var x)&&int.TryParse(s[2],out var z))return new[]{p[0]+256*x,p[1],p[2]+256*z};
  return Array.Empty<float>();
 }
 internal static double? Deviation(string map,float[] pos,OfflineRoute? route){
  if(route==null||route.points.Length==0)return null;var p=InRouteFrame(map,pos,route.map);if(p.Length!=3)return null;
  double best=double.PositiveInfinity;for(int i=0;i<route.points.Length;i++){var a=route.points[i];if(a.Length!=3)continue;var b=route.points[Math.Min(i+1,route.points.Length-1)];if(b.Length!=3)continue;double len=0,dot=0;for(int j=0;j<3;j++){len+=(b[j]-a[j])*(b[j]-a[j]);dot+=(p[j]-a[j])*(b[j]-a[j]);}var t=len>1e-9?Math.Clamp(dot/len,0,1):0;double d=0;for(int j=0;j<3;j++)d+=Math.Pow(p[j]-a[j]-t*(b[j]-a[j]),2);best=Math.Min(best,Math.Sqrt(d));}return double.IsFinite(best)?best:null;
 }
 static string ContextFingerprint(Context ctx){
  using var h=IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
  void Add(string s)=>h.AppendData(Encoding.UTF8.GetBytes(s));
  Add(ctx.goal??"");Add("\0");
  if(ctx.snapshot.ValueKind==JsonValueKind.Object){
   foreach(var key in new[]{"saveSlot","map","flags","geometry","shopStocks","preparation"}){
    Add(key);Add("=");
    if(ctx.snapshot.TryGetProperty(key,out var prop))Add(prop.GetRawText());
    Add("\0");
   }
  }
  return Convert.ToHexString(h.GetHashAndReset());
 }
 void WriteLoop(){
  FileStream? file=null;StreamWriter? output=null;string? previousFile=null;int part=0;long fileBytes=0,lastFlush=Environment.TickCount64,lastDurable=lastFlush,lastConfig=0,lastSeq=0,cpuAt=lastFlush,bytesAt=0;double cpuBefore=CpuMs();
  TrajectoryMemory.Sample? previous=null;long previousSegment=-1;OfflineRoute? lastRoute=null;string? routeHash=null,releaseHash=null,lastContextKey=null,lastEmittedGoal=null,lastEmittedRouteHash=null;Context? lastContext=null;
  string Serialize(object value)=>JsonSerializer.Serialize(value);
  void Line(string line){output!.WriteLine(line);var bytes=Encoding.UTF8.GetByteCount(line)+1;fileBytes+=bytes;Interlocked.Add(ref writtenBytes,bytes);}
  void CloseOutput(){if(output==null&&file==null)return;try{output?.Flush();file?.Flush(true);}catch{Interlocked.Increment(ref writeErrors);}try{output?.Dispose();}catch{Interlocked.Increment(ref writeErrors);}try{file?.Dispose();}catch{Interlocked.Increment(ref writeErrors);}output=null;file=null;fileBytes=0;lastRoute=null;routeHash=null;lastContext=null;lastContextKey=null;}
  void Open(){
   System.IO.Directory.CreateDirectory(TrajectoryBuffer.Directory(root));var name=$"trajectory-{DateTimeOffset.UtcNow:yyyyMMdd-HHmmss}-{recorderId}-{part++:D4}.jsonl";
   file=new FileStream(Path.Combine(TrajectoryBuffer.Directory(root),name),FileMode.CreateNew,FileAccess.Write,FileShare.Read,65536,FileOptions.SequentialScan);output=new StreamWriter(file,new UTF8Encoding(false),65536,true){NewLine="\n"};fileBytes=0;
   Line(Serialize(new{type="metadata",schemaVersion=2,at=DateTimeOffset.UtcNow,recorderId,part=part-1,previousFile,positionSource="current_block_position",monotonicFrequency=Stopwatch.Frequency,settings,readOnly=true}));previousFile=name;lastRoute=null;routeHash=null;lastContext=null;lastContextKey=null;
  }
  try{
   while(!queue.IsCompleted){
    if(queue.TryTake(out var pending,200)){
     try{
      writerHook?.Invoke();
      var cfg=settings;
      var verifyOnly=cfg.IsVerifyOnly;
      if(pending.sample is not TrajectoryMemory.Sample s){
       if(output!=null||!verifyOnly){
        if(output==null)Open();
        Line(Serialize(new{type="event",schemaVersion=2,at=DateTimeOffset.UtcNow,recorderId,pending.sequence,pending.segment,pending.boundary,pending.metrics}));
       }
       previous=null;lastEmittedGoal=null;lastEmittedRouteHash=null;lastSeq=pending.sequence;
       if(pending.boundary=="recording_disabled"){TrajectoryBuffer.BreakContinuity();CloseOutput();}
       continue;
      }
      var now=Environment.TickCount64;if(now-lastConfig>=1000){lastConfig=now;try{var path=Path.Combine(root,"data/guides/content-release.json");releaseHash=Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(path)));}catch{releaseHash=null;}TrajectoryBuffer.CheckManualExport(root);}
      var ctx=pending.context;
      if(ctx!=null&&(!ctx.snapshot.TryGetProperty("saveSlot",out var cs)||cs.ValueKind!=JsonValueKind.Number||cs.GetInt32()!=s.saveSlot))ctx=null;
      var route=pending.route;
      // Resolve against immutable sampled context, never attach a later/different goal's line.
      if(ctx==null||(s.at-ctx.at).TotalSeconds>3||route?.goalId!=ctx.goal)route=null;
      var resolvedRouteHash=ReferenceEquals(lastRoute,route)?routeHash:(route==null?null:Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(Serialize(route)))));
      var streamToDisk=!verifyOnly||NeedsContinuousVerification(root,ctx?.goal,resolvedRouteHash,ctx?.stepNeedsVerification);
      var gap=pending.boundary??(lastSeq!=0&&pending.sequence!=lastSeq+1?"queue_or_read_gap":null);
      if(IsStationarySuppressed(previous,s,lastEmittedGoal,ctx?.goal,lastEmittedRouteHash,resolvedRouteHash,gap!=null)){
       Interlocked.Increment(ref suppressedSamples);
       lastSeq=pending.sequence;
       TrajectoryBuffer.TickPendingFlush(s.at,root,verifyOnly?30:0);
       continue;
      }
      if(!streamToDisk){
       // Verify-only on already-verified stable step: ZERO continuous disk writes;
       // maintain lightweight 30s in-memory ring buffer and flush ONLY on >=15% HP drop, fatal fall (HP->0), or manual feedback export.
       if(output!=null)CloseOutput();
       var sameV=previous!=null&&gap==null&&previousSegment==pending.segment&&previous.session==s.session&&previous.saveSlot==s.saveSlot&&previous.map==s.map;
       var dtV=sameV?(s.at-previous!.at).TotalSeconds:0;
       var velV=sameV&&dtV>0&&dtV<=2.5?s.pos.Zip(previous!.pos,(x,y)=>(x-y)/dtV).ToArray():null;
       var extraV=new{schemaVersion=2,recorderId,sequence=pending.sequence,sampleMonotonicTicks=s.capturedMonotonicTicks,monotonicWriteTicks=Stopwatch.GetTimestamp(),boundary=gap,motion=s.motion,velocity=velV,velocitySource=velV==null?"unknown":"consecutive_map_local_positions",hpDelta=previous!=null&&previous.session==s.session&&previous.saveSlot==s.saveSlot?(int?)(s.hp-previous.hp):null,damageCause="unknown",contextAt=ctx?.at,contextAgeSeconds=ctx==null?(double?)null:(s.at-ctx.at).TotalSeconds,goal=ctx?.goal,contentReleaseSha256=releaseHash,routeHash=resolvedRouteHash,routeDeviationMeters=Deviation(s.map,s.pos,route),metrics=pending.metrics};
       TrajectoryBuffer.BeginSession(s.session,s.saveSlot);
       if(gap=="death_or_respawn"&&s.hp==0&&previous!=null&&previous.hp>0&&previous.session==s.session&&previous.saveSlot==s.saveSlot){
        TrajectoryBuffer.FlushRecentOnDeath(s.at,s.map,s.pos[0],s.pos[1],s.pos[2],s.hp,s.maxHp,root,"current_block_position",s.mounted,s.grounded,extraV,pending.segment,$"hp_drop:{previous.hp}->0",30);
       }else{
        if(gap!=null){TrajectoryBuffer.FlushPendingIfAny(root,30);TrajectoryBuffer.BreakContinuity();}
        TrajectoryBuffer.Add(s.at,s.map,s.pos[0],s.pos[1],s.pos[2],s.hp,s.maxHp,root,"current_block_position",s.mounted,s.grounded,extraV,0,pending.segment,maxGapSeconds:3.5,allowDiskFlush:false,allowHpDropFlush:true,hpDropWindowSeconds:30);
       }
       previous=s;previousSegment=pending.segment;lastSeq=pending.sequence;lastEmittedGoal=ctx?.goal;lastEmittedRouteHash=resolvedRouteHash;lastRoute=route;routeHash=resolvedRouteHash;
       continue;
      }
      if(output==null)Open();
      if(fileBytes>=settings.rotateMiB*1024L*1024){CloseOutput();Open();}
      if(ctx!=null&&!ReferenceEquals(lastContext,ctx)){
       var ctxKey=ContextFingerprint(ctx);
       if(ctxKey!=lastContextKey){Line(Serialize(new{type="context",schemaVersion=2,recorderId,at=ctx.at,goal=ctx.goal,snapshot=ctx.snapshot}));lastContextKey=ctxKey;}
       lastContext=ctx;
      }
      if(!ReferenceEquals(lastRoute,route)){routeHash=resolvedRouteHash;if(route!=null)Line(Serialize(new{type="route",schemaVersion=2,recorderId,at=s.at,routeHash,route}));lastRoute=route;}
      var same=previous!=null&&gap==null&&previousSegment==pending.segment&&previous.session==s.session&&previous.saveSlot==s.saveSlot&&previous.map==s.map;
      var dt=same?(s.at-previous!.at).TotalSeconds:0;
      var velocity=same&&dt>0&&dt<=2.5?s.pos.Zip(previous!.pos,(x,y)=>(x-y)/dt).ToArray():null;
      var extra=new{schemaVersion=2,recorderId,sequence=pending.sequence,sampleMonotonicTicks=s.capturedMonotonicTicks,monotonicWriteTicks=Stopwatch.GetTimestamp(),boundary=gap,motion=s.motion,velocity,velocitySource=velocity==null?"unknown":"consecutive_map_local_positions",hpDelta=same?(int?)(s.hp-previous!.hp):null,damageCause="unknown",contextAt=ctx?.at,contextAgeSeconds=ctx==null?(double?)null:(s.at-ctx.at).TotalSeconds,goal=ctx?.goal,contentReleaseSha256=releaseHash,routeHash,routeDeviationMeters=Deviation(s.map,s.pos,route),metrics=pending.metrics};
      TrajectoryBuffer.BeginSession(s.session,s.saveSlot);
      if(gap!=null){TrajectoryBuffer.FlushPendingIfAny(root,verifyOnly?30:0);TrajectoryBuffer.BreakContinuity();}
      TrajectoryBuffer.Add(s.at,s.map,s.pos[0],s.pos[1],s.pos[2],s.hp,s.maxHp,root,"current_block_position",s.mounted,s.grounded,extra,0,pending.segment,maxGapSeconds:3.5,allowDiskFlush:true,allowHpDropFlush:true,hpDropWindowSeconds:verifyOnly?30:0);
      var row=new TrajectoryBuffer.Row(s.at,s.map,s.pos[0],s.pos[1],s.pos[2],s.hp,s.maxHp,s.session,s.saveSlot,pending.segment,"current_block_position",s.mounted,s.grounded,extra);
      Line(TrajectoryBuffer.Serialize(row,"continuous"));previous=s;previousSegment=pending.segment;lastSeq=pending.sequence;lastEmittedGoal=ctx?.goal;lastEmittedRouteHash=routeHash;
     }catch{Interlocked.Increment(ref writeErrors);Interlocked.Increment(ref dropped);previous=null;lastEmittedGoal=null;lastEmittedRouteHash=null;try{output?.Dispose();file?.Dispose();}catch{}output=null;file=null;stop.WaitOne(200);}
    }
    var tick=Environment.TickCount64;
    if(tick-cpuAt>=1000){var c=CpuMs();Volatile.Write(ref writerCpuMs,double.IsFinite(c-cpuBefore)?c-cpuBefore:0);Interlocked.Exchange(ref writerBytesPerSecond,Interlocked.Read(ref writtenBytes)-bytesAt);bytesAt=Interlocked.Read(ref writtenBytes);cpuAt=tick;cpuBefore=c;}
    if(output!=null&&tick-lastFlush>=1000){try{output.Flush();lastFlush=tick;if(tick-lastDurable>=5000){file!.Flush(true);lastDurable=tick;}}catch{Interlocked.Increment(ref writeErrors);}}
   }
  }finally{CloseOutput();if(Interlocked.Exchange(ref ownsLease,0)==1)Interlocked.Exchange(ref activeReader,0);instances.TryRemove(recorderId,out _);}
 }
 public void Dispose(){if(Interlocked.Exchange(ref disposed,1)!=0)return;stop.Set();/* Do not join on the HUD dispatcher. Final process drain is bounded separately. */}
 public static void DrainAll(int milliseconds){var sw=Stopwatch.StartNew();foreach(var i in instances.Values.ToArray()){i.Dispose();i.sampler.Join(Math.Max(0,milliseconds-(int)sw.ElapsedMilliseconds));i.writer.Join(Math.Max(0,milliseconds-(int)sw.ElapsedMilliseconds));}}
 [DllImport("kernel32.dll")] static extern IntPtr GetCurrentThread();
 [DllImport("kernel32.dll")] static extern bool GetThreadTimes(IntPtr thread,out long creation,out long exit,out long kernel,out long user);
}
