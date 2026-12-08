using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Diagnostics;

namespace GuideTestHud;
static class TrajectoryTests {
 sealed class FakeSource : ITrajectorySource {
  public long Reads{get;private set;}public long ReadBytes=>Reads*8;public int count;public int delayAt=-1;public int failAt=-1;public int paddingBytes;
  public TrajectoryMemory.Sample ReadSample(){Reads+=32;count++;if(count==failAt)throw new Exception("fixture_read_failure");if(count==delayAt)Thread.Sleep(80);return new(DateTimeOffset.UtcNow,"fixture-process",3,"m14_00_00_00",new[]{count*.01f,10f,0f},1000,1000,false,true,new{action=new{state="unknown",confidence="unknown"},padding=paddingBytes==0?null:new string('x',paddingBytes)},true);}
  public void Dispose(){}
 }
 static JsonElement[] Rows(string root)=>Directory.GetFiles(Path.Combine(root,"field-traces"),"trajectory-*.jsonl").OrderBy(x=>x).SelectMany(f=>File.ReadLines(f)).Select(l=>JsonDocument.Parse(l).RootElement.Clone()).ToArray();
 public static void Faults(){
  var temp=Path.Combine(Path.GetTempPath(),"trajectory-faults-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(temp);
  var dummy=JsonSerializer.SerializeToElement(new{});
  try{
   var source=new FakeSource{delayAt=3,failAt=7};var path=Path.Combine(temp,"gap");Directory.CreateDirectory(path);
   using(var recorder=new TrajectoryRecorder(path,dummy,new(enabled:true,activeHz:30),()=>source)){
    Thread.Sleep(1100);File.WriteAllText(Path.Combine(path,"trajectory-settings.json"),"{\"enabled\":false}");Thread.Sleep(1400);var before=source.count;Thread.Sleep(350);if(source.count!=before)throw new Exception("disabled recorder still reads");
    var sw=Stopwatch.StartNew();recorder.Dispose();if(sw.ElapsedMilliseconds>50)throw new Exception("Dispose blocked UI");TrajectoryRecorder.DrainAll(2000);
   }
   var rows=Rows(path);if(!rows.Any(r=>r.TryGetProperty("boundary",out var x)&&x.GetString()=="recording_disabled"))throw new Exception("disable event missing");
   if(!rows.Any(r=>r.TryGetProperty("metrics",out var m)&&m.TryGetProperty("error",out var e)&&e.GetString()=="sample_deadline_exceeded"))throw new Exception("late read not discarded/marked");
   if(!rows.Any(r=>r.TryGetProperty("metrics",out var m)&&m.TryGetProperty("error",out var e)&&e.GetString()=="fixture_read_failure"))throw new Exception("read failure missing");
   var overflow=Path.Combine(temp,"overflow");using var release=new ManualResetEventSlim(false);int hooks=0;source=new FakeSource();
   using(var recorder=new TrajectoryRecorder(overflow,dummy,new(enabled:true,activeHz:30,queueCapacity:128,maxThreadCpuMsPerSecond:100,maxSampleMs:50),()=>source,()=>{if(Interlocked.Increment(ref hooks)==1)release.Wait(15000);})){var wait=Stopwatch.StartNew();while(recorder.Dropped==0&&wait.ElapsedMilliseconds<11000)Thread.Sleep(50);release.Set();Thread.Sleep(500);recorder.Dispose();TrajectoryRecorder.DrainAll(3000);}
   rows=Rows(overflow);if(!rows.Any(r=>r.TryGetProperty("detail",out var d)&&d.GetProperty("metrics").GetProperty("droppedSamples").GetInt64()>0))throw new Exception("full queue loss not counted");
   if(!rows.Any(r=>r.TryGetProperty("detail",out var d)&&d.GetProperty("boundary").GetString()=="queue_or_read_gap"))throw new Exception("full queue gap not marked");
   var failure=Path.Combine(temp,"disk");hooks=0;source=new FakeSource();
   using(var recorder=new TrajectoryRecorder(failure,dummy,new(enabled:true,activeHz:30),()=>source,()=>{if(Interlocked.Increment(ref hooks)==4)throw new IOException("fixture disk error");})){Thread.Sleep(700);recorder.Dispose();TrajectoryRecorder.DrainAll(2000);}
   rows=Rows(failure);if(!rows.Any(r=>r.TryGetProperty("detail",out var d)&&d.GetProperty("metrics").GetProperty("writeErrors").GetInt64()>0))throw new Exception("write error not counted after recovery");
   var restart=Path.Combine(temp,"restart");using var releaseOld=new ManualResetEventSlim(false);hooks=0;var first=new FakeSource();var second=new FakeSource();
   using(var old=new TrajectoryRecorder(restart,dummy,new(enabled:true,activeHz:30),()=>first,()=>{if(Interlocked.Increment(ref hooks)==1)releaseOld.Wait(5000);})){
    Thread.Sleep(150);old.Dispose();
    using(var fresh=new TrajectoryRecorder(restart,dummy,new(enabled:true,activeHz:30),()=>second)){Thread.Sleep(200);if(second.count!=0)throw new Exception("restart overlapped old writer/ring");releaseOld.Set();Thread.Sleep(350);if(second.count==0)throw new Exception("restart did not resume after drain");fresh.Dispose();TrajectoryRecorder.DrainAll(2000);}
   }
   var rotation=Path.Combine(temp,"rotation");source=new FakeSource{paddingBytes=80000};
   using(var recorder=new TrajectoryRecorder(rotation,dummy,new(enabled:true,activeHz:30,rotateMiB:1,maxThreadCpuMsPerSecond:100),()=>source)){Thread.Sleep(1700);recorder.Dispose();TrajectoryRecorder.DrainAll(2000);}
   var parts=Directory.GetFiles(Path.Combine(rotation,"field-traces"),"trajectory-*.jsonl").OrderBy(x=>x).ToArray();if(parts.Length<2)throw new Exception("rotation missing");
   for(int i=1;i<parts.Length;i++){using var header=JsonDocument.Parse(File.ReadLines(parts[i]).First());if(header.RootElement.GetProperty("previousFile").GetString()!=Path.GetFileName(parts[i-1]))throw new Exception("rotation chain broken");}
   Console.WriteLine("Trajectory slow read, read failure, disable, bounded stop, queue overflow, write recovery, exclusive restart and rotation tests passed");
  }finally{TrajectoryRecorder.DrainAll(2000);try{Directory.Delete(temp,true);}catch{}}
 }
 public static void Run(){
  TrajectoryBuffer.Tests();
  var b=new byte[0x200000];long worldGlobal=0x10000,dataGlobal=0x10008,slotGlobal=0x10010,w=0x20000,p=0x50000,data=0x60000,pd=0x70000,slot=0x80000,modules=0x90000,physics=0xa0000,ride=0xb0000,action=0xc0000,ladder=0xd0000;
  void L(long a,long v)=>BitConverter.GetBytes(v).CopyTo(b,(int)a);void I(long a,int v)=>BitConverter.GetBytes(v).CopyTo(b,(int)a);void F(long a,float v)=>BitConverter.GetBytes(v).CopyTo(b,(int)a);
  L(worldGlobal,w);L(w+0x1e508,p);L(dataGlobal,data);L(data+8,pd);L(slotGlobal,slot);I(slot+0xac0,3);I(pd+0x10,1000);I(pd+0x14,1000);
  L(p+0x190,modules);L(modules+0x68,physics);L(modules+0xe8,ride);L(modules+8,action);L(modules+0x78,ladder);
  foreach(var a in new[]{physics,ride,action,ladder})L(a+8,p);
  F(p+0x6c0,10);F(p+0x6c4,20);F(p+0x6c8,30);I(p+0x6d0,0x3c273600);F(physics+0x5c,1);b[physics+0x92]=1;b[ladder+0x18]=255;
  byte[] Read(long a,int n)=>b.AsSpan((int)a,n).ToArray();
  using var memory=new TrajectoryMemory(Read,worldGlobal,dataGlobal,slotGlobal);
  var sample=memory.ReadSample();if(sample.saveSlot!=3||sample.map!="m60_39_54_00"||!sample.pos.SequenceEqual(new[]{10f,20f,30f}))throw new Exception("trajectory identity/coordinates");
  using(var j=JsonDocument.Parse(JsonSerializer.Serialize(sample.motion))){var m=j.RootElement;if(m.GetProperty("action").GetProperty("state").GetString()!="unknown"||m.GetProperty("footContactPoint").ValueKind!=JsonValueKind.Null||m.GetProperty("damageCause").GetString()!="unknown")throw new Exception("trajectory guessed semantics");}
  b[physics+0x1d0]=1;L(action+0x40,16);sample=memory.ReadSample();if(!sample.rapid||sample.grounded!=true)throw new Exception("trajectory jump signal with grounded true");
  using(var j=JsonDocument.Parse(JsonSerializer.Serialize(sample.motion)))if(j.RootElement.GetProperty("action").GetProperty("jump").GetString()!="unknown")throw new Exception("iframe incorrectly claimed full jump");
  b[ladder+0x18]=2;sample=memory.ReadSample();using(var j=JsonDocument.Parse(JsonSerializer.Serialize(sample.motion)))if(j.RootElement.GetProperty("action").GetProperty("state").GetString()!="ladder")throw new Exception("ladder decode");
  L(ladder+8,p+1);sample=memory.ReadSample();using(var j=JsonDocument.Parse(JsonSerializer.Serialize(sample.motion)))if(j.RootElement.GetProperty("ladderState").ValueKind!=JsonValueKind.Null)throw new Exception("foreign ladder owner accepted");L(ladder+8,p);
  int slots=0;byte[] Changing(long a,int n){if(a==slot+0xac0&&++slots==2)I(a,2);return Read(a,n);}
  using(var changing=new TrajectoryMemory(Changing,worldGlobal,dataGlobal,slotGlobal)){try{changing.ReadSample();throw new Exception("accepted mixed slot");}catch(Exception e)when(e.Message=="trajectory_identity_changed"){} }I(slot+0xac0,3);
  L(physics+8,p+1);try{memory.ReadSample();throw new Exception("accepted foreign physics");}catch(Exception e)when(e.Message=="trajectory_owner_changed"){}L(physics+8,p);
  I(pd+0x10,0);if(memory.ReadSample().hp!=0)throw new Exception("death sample lost");
  var cfg=new TrajectorySettings(groundHz:999,activeHz:999,maxReadsPerSecond:int.MaxValue,queueCapacity:1).Bounded();if(cfg.activeHz!=30||cfg.groundHz!=10||cfg.maxReadsPerSecond!=2000||cfg.queueCapacity!=128)throw new Exception("budget bounds");
  var route=new OfflineRoute("goal","m60_00_00_00",new float[3],new[]{new[]{9984f,20f,13824f},new[]{9984f,20f,13834f}},1,0,Array.Empty<OfflineAction>());
  if(Math.Abs(TrajectoryRecorder.Deviation("m60_39_54_00",new[]{3f,20f,5f},route)!.Value-3)>.001||TrajectoryRecorder.Deviation("m14_00_00_00",new float[3],route)!=null)throw new Exception("route frame distance");

  if(new TrajectorySettings().enabled)throw new Exception("fresh default must be off");
  if(new TrajectorySettings(enabled:true).Bounded().enabled!=true)throw new Exception("explicit on was not kept");
  var migrate=Path.Combine(Path.GetTempPath(),"traj-migrate-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(migrate);
  try{
   if(TrajectorySettings.Load(migrate).enabled)throw new Exception("missing settings must migrate to off");
   File.WriteAllText(TrajectorySettings.PathFor(migrate),"{\"enabled\":true,\"groundHz\":5}");
   if(!TrajectorySettings.Load(migrate).enabled)throw new Exception("explicit enabled true was overwritten");
   File.WriteAllText(TrajectorySettings.PathFor(migrate),"{\"enabled\":false}");
   if(TrajectorySettings.Load(migrate).enabled)throw new Exception("explicit enabled false was lost");
   TrajectoryBuffer.Reset();var tOff=DateTimeOffset.UtcNow;
   TrajectoryBuffer.Add(tOff,"m60_43_35_00",0,0,0,1000,1000);
   var before=Directory.Exists(TrajectoryBuffer.Directory(migrate))?Directory.GetFiles(TrajectoryBuffer.Directory(migrate),"trace-*.jsonl").Length:0;
   TrajectoryBuffer.FlushAsync(migrate,"pickup:native.pickup.test");
   Thread.Sleep(300);
   var after=Directory.Exists(TrajectoryBuffer.Directory(migrate))?Directory.GetFiles(TrajectoryBuffer.Directory(migrate),"trace-*.jsonl").Length:0;
   if(after!=before)throw new Exception("pickup flush wrote while recording off");
   File.WriteAllText(TrajectorySettings.PathFor(migrate),"{\"enabled\":true}");
   var flushed=TrajectoryBuffer.FlushNow(migrate,"pickup:native.pickup.test-on");
   if(flushed==null||!File.Exists(flushed))throw new Exception("enabled flush/continue existing records failed");
   var freshOff=Path.Combine(Path.GetTempPath(),"traj-default-off-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(freshOff);
   try{var sourceOff=new FakeSource();
    using(var recorder=new TrajectoryRecorder(freshOff,JsonSerializer.SerializeToElement(new{}),new(),()=>sourceOff)){Thread.Sleep(400);if(sourceOff.count!=0)throw new Exception("fresh default recorder still samples");recorder.Dispose();TrajectoryRecorder.DrainAll(1000);}
    if(Directory.Exists(TrajectoryBuffer.Directory(freshOff))&&Directory.GetFiles(TrajectoryBuffer.Directory(freshOff),"trajectory-*.jsonl").Length>0)throw new Exception("fresh default wrote trajectory files");
   }finally{try{Directory.Delete(freshOff,true);}catch{}}
   var source=new FakeSource();
   File.WriteAllText(TrajectorySettings.PathFor(migrate),"{\"enabled\":true}");
   using(var recorder=new TrajectoryRecorder(migrate,JsonSerializer.SerializeToElement(new{}),TrajectorySettings.Load(migrate),()=>source)){Thread.Sleep(500);if(source.count==0)throw new Exception("explicit on did not resume recording");recorder.Dispose();TrajectoryRecorder.DrainAll(1000);}
   if(Hud.TrajectoryToggleLabel(false)!="角色实走记录：关"||Hud.TrajectoryToggleLabel(true)!="角色实走记录：开")throw new Exception("toggle label");
   var toggleRoot=Path.Combine(Path.GetTempPath(),"traj-toggle-persist-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(toggleRoot);
   try{
    var traces=Path.Combine(toggleRoot,"field-traces");Directory.CreateDirectory(traces);
    var kept=Path.Combine(traces,"trajectory-existing.jsonl");File.WriteAllText(kept,"{kept}\n");
    var keptLen=new FileInfo(kept).Length;
    if(TrajectorySettings.RecordingEnabled(toggleRoot))throw new Exception("missing settings should start off");
    if(Hud.PersistTrajectoryToggle(toggleRoot)!=true)throw new Exception("button persist did not turn on");
    if(!File.Exists(TrajectorySettings.PathFor(toggleRoot))||!TrajectorySettings.Load(toggleRoot).enabled)throw new Exception("toggle did not persist enabled=true");
    if(Hud.PersistTrajectoryToggle(toggleRoot)!=false)throw new Exception("button persist did not turn off");
    var loadedOff=TrajectorySettings.Load(toggleRoot);if(loadedOff.enabled)throw new Exception("toggle did not persist enabled=false");
    if(!File.Exists(TrajectorySettings.PathFor(toggleRoot)))throw new Exception("off must keep the settings file");
    if(!File.Exists(kept)||new FileInfo(kept).Length!=keptLen)throw new Exception("toggle deleted or changed existing records");
   }finally{try{Directory.Delete(toggleRoot,true);}catch{}}
   TrajectoryBuffer.Reset();
   var iso=Path.Combine(Path.GetTempPath(),"traj-buffer-iso-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(iso);
   try{
    var t0=DateTimeOffset.UtcNow;
    for(int i=0;i<10;i++)TrajectoryBuffer.Add(t0.AddSeconds(i*0.2),"m60_43_35_00",i,0,0,1000,1000);
    if(TrajectoryBuffer.Count==0)throw new Exception("pre-off buffer empty");
    TrajectoryBuffer.BreakContinuity();
    if(TrajectoryBuffer.Count!=0)throw new Exception("disable did not isolate buffer");
    if(TrajectoryBuffer.FlushNow(iso,"pickup:after-off")!=null)throw new Exception("flush after disable wrote leftover pre-off samples");
    TrajectoryBuffer.Add(t0.AddSeconds(30),"m60_43_35_00",20,0,0,1000,1000);
    var snap=TrajectoryBuffer.Snapshot();
    if(snap.Length!=1||Math.Abs(snap[0].x-20)>0.01)throw new Exception("re-enable mixed pre-off buffer samples");
   }finally{TrajectoryBuffer.Reset();try{Directory.Delete(iso,true);}catch{}}
   var recIso=Path.Combine(Path.GetTempPath(),"traj-rec-iso-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(recIso);
   try{
    File.WriteAllText(TrajectorySettings.PathFor(recIso),"{\"enabled\":true}");
    var sourceIso=new FakeSource();
    using(var recorder=new TrajectoryRecorder(recIso,JsonSerializer.SerializeToElement(new{}),TrajectorySettings.Load(recIso),()=>sourceIso)){
     var until=Environment.TickCount64+2000;while(Environment.TickCount64<until&&TrajectoryBuffer.Count==0)Thread.Sleep(50);
     if(sourceIso.count==0||TrajectoryBuffer.Count==0)throw new Exception("recorder isolation setup did not sample");
     File.WriteAllText(TrajectorySettings.PathFor(recIso),"{\"enabled\":false}");
     until=Environment.TickCount64+2500;while(Environment.TickCount64<until&&TrajectoryBuffer.Count!=0)Thread.Sleep(50);
     if(TrajectoryBuffer.Count!=0)throw new Exception("recorder disable left buffer samples");
     recorder.Dispose();TrajectoryRecorder.DrainAll(1000);
    }
    if(TrajectoryBuffer.Count!=0)throw new Exception("buffer not empty after disabled recorder drain");
   }finally{try{Directory.Delete(recIso,true);}catch{} TrajectoryBuffer.Reset();}
   var dedupDir=Path.Combine(Path.GetTempPath(),"traj-ctx-dedup-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(dedupDir);
   try{
    File.WriteAllText(TrajectorySettings.PathFor(dedupDir),"{\"enabled\":true}");
    var srcDedup=new FakeSource();
    using(var recorder=new TrajectoryRecorder(dedupDir,JsonSerializer.SerializeToElement(new{}),TrajectorySettings.Load(dedupDir),()=>srcDedup)){
     var tBase=DateTimeOffset.UtcNow;
     recorder.Publish(JsonSerializer.SerializeToElement(new{at=tBase,saveSlot=3,map="m14_00_00_00",flags=new System.Collections.Generic.Dictionary<string,bool>{{"1",false}},position=new{x=1f,y=2f,z=3f}}),"goal.a");
     Thread.Sleep(150);
     recorder.Publish(JsonSerializer.SerializeToElement(new{at=tBase.AddMilliseconds(200),saveSlot=3,map="m14_00_00_00",flags=new System.Collections.Generic.Dictionary<string,bool>{{"1",false}},position=new{x=2f,y=2f,z=3f}}),"goal.a");
     Thread.Sleep(150);
     recorder.Publish(JsonSerializer.SerializeToElement(new{at=tBase.AddMilliseconds(400),saveSlot=3,map="m14_00_00_00",flags=new System.Collections.Generic.Dictionary<string,bool>{{"1",true}},position=new{x=3f,y=2f,z=3f}}),"goal.a");
     Thread.Sleep(200);
     recorder.Dispose();TrajectoryRecorder.DrainAll(1500);
    }
    var ctxCount=Rows(dedupDir).Count(r=>r.TryGetProperty("type",out var tp)&&tp.GetString()=="context");
    if(ctxCount!=2)throw new Exception("context dedup failed: expected 2 context rows, got "+ctxCount);
   }finally{try{Directory.Delete(dedupDir,true);}catch{} TrajectoryBuffer.Reset();}
   // Part 2 unit tests: 3-mode persistence & backward compatibility, stationary suppression, verify_only gating + HP-drop ring flush
   var modeRoot=Path.Combine(Path.GetTempPath(),"traj-3mode-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(modeRoot);
   try{
    if(TrajectorySettings.Load(modeRoot).EffectiveMode!=TrajectorySettings.ModeOff)throw new Exception("missing settings mode must be off");
    File.WriteAllText(TrajectorySettings.PathFor(modeRoot),"{\"enabled\":true}");
    var legacyOn=TrajectorySettings.Load(modeRoot);
    if(!legacyOn.enabled||legacyOn.EffectiveMode!=TrajectorySettings.ModeFull)throw new Exception("legacy enabled=true must map to full mode");
    File.WriteAllText(TrajectorySettings.PathFor(modeRoot),"{\"mode\":\"verify_only\"}");
    var verifyOnlyCfg=TrajectorySettings.Load(modeRoot);
    if(!verifyOnlyCfg.enabled||!verifyOnlyCfg.IsVerifyOnly||verifyOnlyCfg.EffectiveMode!=TrajectorySettings.ModeVerifyOnly)throw new Exception("mode=verify_only must sync enabled=true");
    File.Delete(TrajectorySettings.PathFor(modeRoot));
    if(Hud.CycleTrajectoryMode(modeRoot)!=TrajectorySettings.ModeVerifyOnly)throw new Exception("cycle 1 must be verify_only");
    if(!TrajectorySettings.Load(modeRoot).IsVerifyOnly||!TrajectorySettings.Load(modeRoot).enabled)throw new Exception("cycle 1 persist failed");
    if(Hud.CycleTrajectoryMode(modeRoot)!=TrajectorySettings.ModeFull)throw new Exception("cycle 2 must be full");
    if(!TrajectorySettings.Load(modeRoot).IsFull||!TrajectorySettings.Load(modeRoot).enabled)throw new Exception("cycle 2 persist failed");
    if(Hud.CycleTrajectoryMode(modeRoot)!=TrajectorySettings.ModeOff)throw new Exception("cycle 3 must be off");
    if(TrajectorySettings.Load(modeRoot).enabled||TrajectorySettings.Load(modeRoot).EffectiveMode!=TrajectorySettings.ModeOff)throw new Exception("cycle 3 persist failed");
    if(!Hud.TrajectoryModeLabel("off").Contains("关闭")||!Hud.TrajectoryModeLabel("verify_only").Contains("按需验收")||!Hud.TrajectoryModeLabel("full").Contains("全量录制"))throw new Exception("3-mode zh labels mismatch");
    var prevLang=WorldMarkerBridge.IsEnglishUi();
    var prevSelfTest=UiI18n.InSelfTest;
    try{
     UiI18n.InSelfTest=false;
     WorldMarkerBridge.SetEnglishUi(true);
     if(!Hud.TrajectoryModeLabel("off").Contains("Off")||!Hud.TrajectoryModeLabel("verify_only").Contains("Verify Only")||!Hud.TrajectoryModeLabel("full").Contains("Full"))throw new Exception("3-mode en labels mismatch");
    }finally{WorldMarkerBridge.SetEnglishUi(prevLang);UiI18n.InSelfTest=prevSelfTest;}
    // Stationary suppression unit checks
    var tStat=DateTimeOffset.UtcNow;
    var sBase=new TrajectoryMemory.Sample(tStat,"sess-s",1,"m10_00_00_00",new[]{10f,5f,20f},1000,1000,false,true,new{},false);
    var sStill=new TrajectoryMemory.Sample(tStat.AddMilliseconds(400),"sess-s",1,"m10_00_00_00",new[]{10.05f,5.02f,20.04f},1000,1000,false,true,new{},false);
    var sHeartbeat=new TrajectoryMemory.Sample(tStat.AddSeconds(2.1),"sess-s",1,"m10_00_00_00",new[]{10.05f,5.02f,20.04f},1000,1000,false,true,new{},false);
    var sMoved=new TrajectoryMemory.Sample(tStat.AddMilliseconds(400),"sess-s",1,"m10_00_00_00",new[]{10.25f,5.02f,20.04f},1000,1000,false,true,new{},false);
    var sHpDrop=new TrajectoryMemory.Sample(tStat.AddMilliseconds(400),"sess-s",1,"m10_00_00_00",new[]{10.02f,5.0f,20.0f},800,1000,false,true,new{},false);
    var sAir=new TrajectoryMemory.Sample(tStat.AddMilliseconds(400),"sess-s",1,"m10_00_00_00",new[]{10.02f,5.0f,20.0f},1000,1000,false,false,new{},false);
    if(!TrajectoryRecorder.IsStationarySuppressed(sBase,sStill,"g1","g1","h1","h1",false))throw new Exception("stationary sample <0.15m <2s must be suppressed");
    if(TrajectoryRecorder.IsStationarySuppressed(sBase,sHeartbeat,"g1","g1","h1","h1",false))throw new Exception("2.0s stationary heartbeat must NOT be suppressed");
    if(TrajectoryRecorder.IsStationarySuppressed(sBase,sMoved,"g1","g1","h1","h1",false))throw new Exception("horizontal move >=0.15m must NOT be suppressed");
    if(TrajectoryRecorder.IsStationarySuppressed(sBase,sHpDrop,"g1","g1","h1","h1",false))throw new Exception("HP change must NOT be suppressed");
    if(TrajectoryRecorder.IsStationarySuppressed(sBase,sAir,"g1","g1","h1","h1",false))throw new Exception("grounded change must NOT be suppressed");
    // End-to-end stationary suppression in full mode
    var statDir=Path.Combine(modeRoot,"stationary");Directory.CreateDirectory(statDir);
    File.WriteAllText(TrajectorySettings.PathFor(statDir),"{\"enabled\":true,\"mode\":\"full\"}");
    var statSrc=new StationaryFakeSource();
    using(var recorder=new TrajectoryRecorder(statDir,JsonSerializer.SerializeToElement(new{}),TrajectorySettings.Load(statDir),()=>statSrc)){
     Thread.Sleep(1100);
     recorder.Dispose();TrajectoryRecorder.DrainAll(1500);
     if(recorder.SuppressedSamples==0)throw new Exception("stationary suppression did not suppress idle samples");
     var writtenSamples=Rows(statDir).Count(r=>r.TryGetProperty("reason",out var rr)&&rr.GetString()=="continuous");
     if(writtenSamples>=statSrc.count)throw new Exception($"stationary suppression wrote too many rows: {writtenSamples} vs {statSrc.count}");
    }
    // Verify-only continuous-stream gating: verified step -> ZERO trajectory-*.jsonl writes; HP drop -> flushes ring to trace-*.jsonl!
    var voDir=Path.Combine(modeRoot,"verify-only");Directory.CreateDirectory(voDir);
    File.WriteAllText(TrajectorySettings.PathFor(voDir),"{\"mode\":\"verify_only\"}");
    File.WriteAllText(Path.Combine(voDir,"verified-steps.json"),"{\"verifiedSteps\":[\"step.verified.1\"],\"pendingVerifySteps\":[\"step.pending.2\"]}");
    TrajectoryRecorder.InvalidateVerifiedCache(voDir);
    TrajectoryBuffer.Reset();
    var voSrc=new VerifyOnlyFakeSource{dropHpAtTick=4};
    using(var recorder=new TrajectoryRecorder(voDir,JsonSerializer.SerializeToElement(new{}),TrajectorySettings.Load(voDir),()=>voSrc)){
     var tNow=DateTimeOffset.UtcNow;
     recorder.Publish(JsonSerializer.SerializeToElement(new{at=tNow,saveSlot=3,map="m14_00_00_00",position=new{x=0f,y=10f,z=0f}}),"step.verified.1");
     var deadline=Environment.TickCount64+4500;
     while(Environment.TickCount64<deadline&&!(Directory.Exists(TrajectoryBuffer.Directory(voDir))&&Directory.GetFiles(TrajectoryBuffer.Directory(voDir),"trace-*hp_drop*.jsonl").Length>0)){
      recorder.Publish(JsonSerializer.SerializeToElement(new{at=DateTimeOffset.UtcNow,saveSlot=3,map="m14_00_00_00",position=new{x=0f,y=10f,z=0f}}),"step.verified.1");
      Thread.Sleep(100);
     }
     recorder.Dispose();TrajectoryRecorder.DrainAll(1500);
    }
    var voTrajFiles=Directory.Exists(TrajectoryBuffer.Directory(voDir))?Directory.GetFiles(TrajectoryBuffer.Directory(voDir),"trajectory-*.jsonl"):Array.Empty<string>();
    var voHpFiles=Directory.Exists(TrajectoryBuffer.Directory(voDir))?Directory.GetFiles(TrajectoryBuffer.Directory(voDir),"trace-*hp_drop*.jsonl"):Array.Empty<string>();
    if(voTrajFiles.Length!=0)throw new Exception("verify_only wrote continuous trajectory file on already-verified step");
    if(voHpFiles.Length==0)throw new Exception("verify_only failed to flush 30s ring buffer on >=15% HP drop");
    // Verify-only on unverified/pending step -> MUST stream continuous trajectory-*.jsonl!
    var voPendingDir=Path.Combine(modeRoot,"verify-only-pending");Directory.CreateDirectory(voPendingDir);
    File.WriteAllText(TrajectorySettings.PathFor(voPendingDir),"{\"mode\":\"verify_only\"}");
    File.WriteAllText(Path.Combine(voPendingDir,"verified-steps.json"),"{\"verifiedSteps\":[\"step.verified.1\"],\"pendingVerifySteps\":[\"step.pending.2\"]}");
    TrajectoryRecorder.InvalidateVerifiedCache(voPendingDir);
    TrajectoryBuffer.Reset();
    var voPendingSrc=new FakeSource();
    using(var recorder=new TrajectoryRecorder(voPendingDir,JsonSerializer.SerializeToElement(new{}),TrajectorySettings.Load(voPendingDir),()=>voPendingSrc)){
     recorder.Publish(JsonSerializer.SerializeToElement(new{at=DateTimeOffset.UtcNow,saveSlot=3,map="m14_00_00_00",position=new{x=0f,y=10f,z=0f}}),"step.pending.2");
     Thread.Sleep(500);
     recorder.Dispose();TrajectoryRecorder.DrainAll(1500);
    }
    var pendingTraj=Directory.Exists(TrajectoryBuffer.Directory(voPendingDir))?Directory.GetFiles(TrajectoryBuffer.Directory(voPendingDir),"trajectory-*.jsonl"):Array.Empty<string>();
    if(pendingTraj.Length==0)throw new Exception("verify_only did not stream continuous trajectory on pending/unverified step");
    // Verify-only fatal one-shot fall (HP 1000->0, boundary=death_or_respawn) on verified step MUST flush 30s ring buffer with ZERO trajectory-*.jsonl!
    var voDeathDir=Path.Combine(modeRoot,"verify-only-death");Directory.CreateDirectory(voDeathDir);
    File.WriteAllText(TrajectorySettings.PathFor(voDeathDir),"{\"mode\":\"verify_only\"}");
    File.WriteAllText(Path.Combine(voDeathDir,"verified-steps.json"),"{\"verifiedSteps\":[\"step.verified.1\"]}");
    TrajectoryRecorder.InvalidateVerifiedCache(voDeathDir);
    TrajectoryBuffer.Reset();
    var voDeathSrc=new VerifyOnlyFakeSource{dropHpAtTick=4,dropToHp=0};
    using(var recorder=new TrajectoryRecorder(voDeathDir,JsonSerializer.SerializeToElement(new{}),TrajectorySettings.Load(voDeathDir),()=>voDeathSrc)){
     var deadline=Environment.TickCount64+3500;
     while(Environment.TickCount64<deadline&&!(Directory.Exists(TrajectoryBuffer.Directory(voDeathDir))&&Directory.GetFiles(TrajectoryBuffer.Directory(voDeathDir),"trace-*hp_drop*.jsonl").Length>0)){
      recorder.Publish(JsonSerializer.SerializeToElement(new{at=DateTimeOffset.UtcNow,saveSlot=3,map="m14_00_00_00",position=new{x=0f,y=10f,z=0f}}),"step.verified.1");
      Thread.Sleep(80);
     }
     recorder.Dispose();TrajectoryRecorder.DrainAll(1500);
    }
    var voDeathTraj=Directory.Exists(TrajectoryBuffer.Directory(voDeathDir))?Directory.GetFiles(TrajectoryBuffer.Directory(voDeathDir),"trajectory-*.jsonl"):Array.Empty<string>();
    var voDeathFiles=Directory.Exists(TrajectoryBuffer.Directory(voDeathDir))?Directory.GetFiles(TrajectoryBuffer.Directory(voDeathDir),"trace-*hp_drop*.jsonl"):Array.Empty<string>();
    if(voDeathTraj.Length!=0)throw new Exception("verify_only wrote continuous trajectory file on fatal-fall verified step");
    if(voDeathFiles.Length==0)throw new Exception("verify_only lost 30s ring buffer on fatal one-shot fall (HP->0)");
    var deathRows=File.ReadLines(voDeathFiles[0]).Select(l=>JsonDocument.Parse(l).RootElement.Clone()).ToArray();
    if(deathRows.Length<2||!deathRows.Any(r=>r.GetProperty("hp").GetInt32()==0)||!deathRows.Any(r=>r.GetProperty("hp").GetInt32()==1000))throw new Exception("verify_only fatal fall dump missing pre-fall or hp=0 landing rows");
    // Verify-only pending HP drop interrupted by map_change BEFORE 3s delay MUST STILL flush (never wiped by BreakContinuity)!
    var voMapDir=Path.Combine(modeRoot,"verify-only-mapchange");Directory.CreateDirectory(voMapDir);
    File.WriteAllText(TrajectorySettings.PathFor(voMapDir),"{\"mode\":\"verify_only\"}");
    File.WriteAllText(Path.Combine(voMapDir,"verified-steps.json"),"{\"verifiedSteps\":[\"step.verified.1\"]}");
    TrajectoryRecorder.InvalidateVerifiedCache(voMapDir);
    TrajectoryBuffer.Reset();
    var voMapSrc=new VerifyOnlyFakeSource{dropHpAtTick=3,dropToHp=700,switchMapAtTick=5};
    using(var recorder=new TrajectoryRecorder(voMapDir,JsonSerializer.SerializeToElement(new{}),TrajectorySettings.Load(voMapDir),()=>voMapSrc)){
     var deadline=Environment.TickCount64+3000;
     while(Environment.TickCount64<deadline&&!(Directory.Exists(TrajectoryBuffer.Directory(voMapDir))&&Directory.GetFiles(TrajectoryBuffer.Directory(voMapDir),"trace-*hp_drop*.jsonl").Length>0)){
      recorder.Publish(JsonSerializer.SerializeToElement(new{at=DateTimeOffset.UtcNow,saveSlot=3,map="m14_00_00_00",position=new{x=0f,y=10f,z=0f}}),"step.verified.1");
      Thread.Sleep(80);
     }
     recorder.Dispose();TrajectoryRecorder.DrainAll(1500);
    }
    var voMapTraj=Directory.Exists(TrajectoryBuffer.Directory(voMapDir))?Directory.GetFiles(TrajectoryBuffer.Directory(voMapDir),"trajectory-*.jsonl"):Array.Empty<string>();
    var voMapFiles=Directory.Exists(TrajectoryBuffer.Directory(voMapDir))?Directory.GetFiles(TrajectoryBuffer.Directory(voMapDir),"trace-*hp_drop*.jsonl"):Array.Empty<string>();
    if(voMapTraj.Length!=0)throw new Exception("verify_only wrote continuous trajectory on map-change verified step");
    if(voMapFiles.Length==0)throw new Exception("verify_only lost pending HP-drop ring buffer on subsequent map_change");
    // Verify-only manual feedback export MUST flush 30s ring buffer to field-traces/ with ZERO trajectory-*.jsonl!
    var voFbDir=Path.Combine(modeRoot,"verify-only-feedback");Directory.CreateDirectory(voFbDir);
    File.WriteAllText(TrajectorySettings.PathFor(voFbDir),"{\"mode\":\"verify_only\"}");
    TrajectoryBuffer.Reset();
    var tFb=DateTimeOffset.UtcNow;
    TrajectoryBuffer.BeginSession("fb-sess",1);
    for(int i=0;i<5;i++)TrajectoryBuffer.Add(tFb.AddSeconds(i*0.2),"m14_00_00_00",i,10,0,1000,1000,voFbDir,"current_block_position",false,true,null,0,1,3.5,allowDiskFlush:false,allowHpDropFlush:true,hpDropWindowSeconds:30);
    var fbStore=new FeedbackStore(Path.Combine(voFbDir,"feedback"));
    var fbSnap=JsonSerializer.SerializeToElement(new{at=tFb,map="m14_00_00_00",saveSlot=1,position=new{x=1f,y=10f,z=0f}});
    var fbDraft=new FeedbackDraft(tFb,fbSnap,"step.verified.1",null,System.Threading.Tasks.Task.FromResult(new FeedbackCapture(null,"fixture")));
    fbStore.Save("问题","测试反馈触发30s环形缓冲导出",fbDraft,fbSnap,"step.verified.1",voFbDir).GetAwaiter().GetResult();
    var fbDeadline=Environment.TickCount64+2500;
    while(Environment.TickCount64<fbDeadline&&!(Directory.Exists(TrajectoryBuffer.Directory(voFbDir))&&Directory.GetFiles(TrajectoryBuffer.Directory(voFbDir),"trace-*feedback*.jsonl").Length>0))Thread.Sleep(50);
    var voFbFiles=Directory.Exists(TrajectoryBuffer.Directory(voFbDir))?Directory.GetFiles(TrajectoryBuffer.Directory(voFbDir),"trace-*feedback*.jsonl"):Array.Empty<string>();
    if(voFbFiles.Length==0)throw new Exception("verify_only manual feedback export did not flush 30s ring buffer");
    // Production verified-steps.json sanity: must exist in Hud.Root/data/guides and gate verified vs pending steps cleanly!
    var prodVsPath=Path.Combine(Hud.Root,"data/guides/verified-steps.json");
    if(!File.Exists(prodVsPath))throw new Exception("Production data/guides/verified-steps.json missing: verify_only would degenerate to full mode");
    using(var vsDoc=JsonDocument.Parse(File.ReadAllText(prodVsPath))){
     var vArr=vsDoc.RootElement.GetProperty("verifiedSteps").EnumerateArray().Select(e=>e.GetString()).Where(s=>!string.IsNullOrWhiteSpace(s)).ToArray();
     var pArr=vsDoc.RootElement.GetProperty("pendingVerifySteps").EnumerateArray().Select(e=>e.GetString()).Where(s=>!string.IsNullOrWhiteSpace(s)).ToArray();
     if(vArr.Length==0||pArr.Length==0)throw new Exception($"Production verified-steps.json must have non-empty verified ({vArr.Length}) and pending ({pArr.Length}) sets");
     TrajectoryRecorder.InvalidateVerifiedCache(Hud.Root);
     if(TrajectoryRecorder.NeedsContinuousVerification(Hud.Root,vArr[0],null,null))throw new Exception("Production verified step was NOT gated off in verify_only mode: "+vArr[0]);
     if(!TrajectoryRecorder.NeedsContinuousVerification(Hud.Root,pArr[0],null,null))throw new Exception("Production pending step was NOT enabled for continuous stream in verify_only mode: "+pArr[0]);
    }
   }finally{try{Directory.Delete(modeRoot,true);}catch{} TrajectoryBuffer.Reset();}
  }finally{try{Directory.Delete(migrate,true);}catch{} TrajectoryBuffer.Reset();}
  Console.WriteLine("Trajectory ring, memory identity, unknown semantics, ladder, death, budgets, map-frame, default-off, migration, flush-gate, 3-mode, stationary-suppression and verify-only tests passed");
 }
 sealed class StationaryFakeSource : ITrajectorySource {
  public long Reads{get;private set;}public long ReadBytes=>Reads*8;public int count;
  public TrajectoryMemory.Sample ReadSample(){Reads+=16;count++;return new(DateTimeOffset.UtcNow,"fixture-still",3,"m14_00_00_00",new[]{10.0f,10.0f,0.0f},1000,1000,false,true,new{action=new{state="unknown"}},false);}
  public void Dispose(){}
 }
 sealed class VerifyOnlyFakeSource : ITrajectorySource {
  public long Reads{get;private set;}public long ReadBytes=>Reads*8;public int count;public int dropHpAtTick=4;public int dropToHp=700;public int switchMapAtTick=-1;
  public TrajectoryMemory.Sample ReadSample(){
   Reads+=16;count++;
   var hp=count>=dropHpAtTick?dropToHp:1000;
   var map=switchMapAtTick>0&&count>=switchMapAtTick?"m15_00_00_00":"m14_00_00_00";
   return new(DateTimeOffset.UtcNow,"fixture-vo",3,map,new[]{count*0.3f,10.0f,0.0f},hp,1000,false,true,new{action=new{state="unknown"}},false);
  }
  public void Dispose(){}
 }
}
