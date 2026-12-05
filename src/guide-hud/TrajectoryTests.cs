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
  }finally{try{Directory.Delete(migrate,true);}catch{} TrajectoryBuffer.Reset();}
  Console.WriteLine("Trajectory ring, memory identity, unknown semantics, ladder, death, budgets, map-frame, default-off, migration and flush-gate tests passed");
 }
}
