using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
namespace GuideTestHud;
// Read-only event snapshot ring: last 3000 samples (10 min at 5 Hz, 100 s at 30 Hz).
// TrajectoryRecorder separately persists the complete continuous stream. Exports snapshots to
// <Root>/field-traces on: pickup completion, a sharp HP drop, a map change, or a manual export
// request file <Root>/trajectory-export.request. Disk writes happen on a background task.
static class TrajectoryBuffer {
 public const int Capacity=3000;public const double IntervalSeconds=0.2;
 public sealed record Row(DateTimeOffset at,string map,float x,float y,float z,int hp,int maxHp,string session,int? saveSlot,long segment,string positionSource,bool? mounted=null,bool? grounded=null,object? detail=null);
 static readonly Row[] ring=new Row[Capacity];static int head,count;static readonly object gate=new();
 static DateTimeOffset lastAdd=DateTimeOffset.MinValue;static string lastMap="",session="";static int? saveSlot;static int lastHp=-1;static long segment;static DateTimeOffset? pendingAt;static string pendingReason="";
 public static string Directory(string root)=>Path.Combine(root,"field-traces");
 static void ResetWindow(){head=0;count=0;lastAdd=DateTimeOffset.MinValue;lastMap="";lastHp=-1;pendingAt=null;pendingReason="";segment++;}
 public static void Reset(){lock(gate){ResetWindow();session="";saveSlot=null;}}
 public static void BeginSession(string identity,int? slot){lock(gate){if(session!=identity||saveSlot!=slot){ResetWindow();session=identity;saveSlot=slot;}}}
 public static void BreakContinuity(){lock(gate)ResetWindow();}
 public static int Count{get{lock(gate)return count;}}
 // Returns the flush reason that fired (for tests); null if none.
 public static string? Add(DateTimeOffset at,string map,float x,float y,float z,int hp,int maxHp,string? root=null,string positionSource="unknown_legacy",bool? mounted=null,bool? grounded=null,object? detail=null,double intervalSeconds=IntervalSeconds,long? externalSegment=null){
  string? fire=null;bool boundary=false;
  lock(gate){
   if(!(float.IsFinite(x)&&float.IsFinite(y)&&float.IsFinite(z))||hp<0||maxHp<hp){ResetWindow();return null;}
   if(count>0){
    var previous=ring[(head-1+Capacity)%Capacity];var dt=(at-lastAdd).TotalSeconds;
    var distance=Math.Sqrt(Math.Pow(x-previous.x,2)+Math.Pow(y-previous.y,2)+Math.Pow(z-previous.z,2));
    // Sampling continuity guard only. This never authorizes a jump/drop or
    // modifies planner limits. Export the old window before starting a new one.
    var discontinuity=map!=lastMap?"map_change:"+lastMap+"->"+map:previous.positionSource!=positionSource?"position_source_changed":dt<=0||dt>1||distance>20||previous.maxHp!=maxHp?"sample_discontinuity":null;
    if(discontinuity!=null){var old=Snapshot();if(root!=null)FlushRowsAsync(root,discontinuity,old);ResetWindow();fire=discontinuity;boundary=true;}
   }
   if(pendingAt is DateTimeOffset due&&at>=due){fire=pendingReason;pendingAt=null;}
   if((at-lastAdd).TotalSeconds<intervalSeconds-0.005&&map==lastMap&&!(lastHp>=0&&hp<lastHp))return Fire(fire,root);
   ring[head]=new Row(at,map,x,y,z,hp,maxHp,session,saveSlot,externalSegment??segment,positionSource,mounted,grounded,detail);head=(head+1)%Capacity;if(count<Capacity)count++;lastAdd=at;
   // Sharp HP drop: >=15% of max in one sample. Flush 3 s later so the landing is included.
   if(lastHp>0&&maxHp>0&&lastHp-hp>=Math.Max(1,maxHp*0.15)&&pendingAt==null){pendingAt=at.AddSeconds(3);pendingReason="hp_drop:"+lastHp+"->"+hp;}
   lastMap=map;lastHp=hp;
  }
  return boundary?fire:Fire(fire,root);
 }
 static string? Fire(string? reason,string? root){if(reason!=null&&root!=null)FlushAsync(root,reason);return reason;}
 public static Row[] Snapshot(){lock(gate){var a=new Row[count];for(int i=0;i<count;i++)a[i]=ring[(head-count+i+Capacity)%Capacity];return a;}}
 public static string Serialize(Row r,string reason)=>JsonSerializer.Serialize(new{at=r.at,map=r.map,pos=new{x=r.x,y=r.y,z=r.z},hp=r.hp,maxHp=r.maxHp,r.session,r.saveSlot,r.segment,r.positionSource,mounted=r.mounted,grounded=r.grounded,r.detail,source="hud-trajectory-buffer",reason});
 public static string? FlushNow(string root,string reason){
  return FlushRows(root,reason,Snapshot());
 }
 static string? FlushRows(string root,string reason,Row[] rows){
  if(rows.Length==0)return null;
  System.IO.Directory.CreateDirectory(Directory(root));
  var safe=new string(reason.Select(c=>char.IsLetterOrDigit(c)||c=='-'||c=='_'?c:'_').ToArray());if(safe.Length>60)safe=safe[..60];
  var path=Path.Combine(Directory(root),$"trace-{DateTimeOffset.UtcNow:yyyyMMdd-HHmmss-fff}-{safe}-{Guid.NewGuid():N}.jsonl");
  File.WriteAllLines(path,rows.Select(r=>Serialize(r,reason)));return path;
 }
 static int exportJobs;public static long ExportFailures;
 static void FlushRowsAsync(string root,string reason,Row[] rows){
  if(System.Threading.Interlocked.Increment(ref exportJobs)>2){System.Threading.Interlocked.Decrement(ref exportJobs);System.Threading.Interlocked.Increment(ref ExportFailures);return;}
  new System.Threading.Thread(()=>{try{FlushRows(root,reason,rows);}catch{System.Threading.Interlocked.Increment(ref ExportFailures);}finally{System.Threading.Interlocked.Decrement(ref exportJobs);}}){IsBackground=true,Priority=System.Threading.ThreadPriority.BelowNormal,Name="Guide trajectory export"}.Start();
 }
 public static void FlushAsync(string root,string reason){if(!TrajectorySettings.RecordingEnabled(root))return;FlushRowsAsync(root,reason,Snapshot());}
 public static void CheckManualExport(string root){try{var f=Path.Combine(root,"trajectory-export.request");if(File.Exists(f)){File.Delete(f);FlushAsync(root,"manual_export");}}catch{}}
 public static void Tests(){
  var tmp=Path.Combine(Path.GetTempPath(),"hud-traj-test-"+Guid.NewGuid().ToString("N"));
  try{
   Reset();var t0=DateTimeOffset.UtcNow;
   for(int i=0;i<50;i++)Add(t0.AddMilliseconds(i*50),"m60_43_35_00",i,0,0,1000,1000);
   if(Count!=13)throw new Exception("trajectory throttle: expected 13 rows at 5 Hz, got "+Count);
   Reset();for(int i=0;i<Capacity+500;i++)Add(t0.AddSeconds(i*0.2),"m60_43_35_00",i,0,0,1000,1000);
   if(Count!=Capacity||Snapshot()[0].x!=500)throw new Exception("trajectory ring overwrite");
   Reset();Add(t0,"m60_43_35_00",0,0,0,1000,1000);
   if(Add(t0.AddSeconds(1),"m60_44_35_00",1,0,0,1000,1000)?.StartsWith("map_change")!=true)throw new Exception("trajectory map change flush");
   if(Count!=1||Snapshot()[0].map!="m60_44_35_00")throw new Exception("trajectory mixed maps");
   BeginSession("game-session-1",0);Add(t0,"m60_43_35_00",0,10,0,1000,1000);
   BeginSession("game-session-2",0);if(Count!=0)throw new Exception("trajectory NG/session reset");
   Add(t0,"m60_43_35_00",0,10,0,1000,1000);BeginSession("game-session-2",1);
   if(Count!=0)throw new Exception("trajectory slot reset");
   Add(t0,"m60_43_35_00",0,10,0,1000,1000);Add(t0.AddSeconds(.2),"m60_43_35_00",100,0,0,1000,1000);
   if(Count!=1)throw new Exception("trajectory same-map teleport must split");
   BreakContinuity();if(Count!=0)throw new Exception("trajectory unavailable must split");
   Add(t0,"m60_43_35_00",0,10,0,1000,1000,positionSource:"legacy_safe_block_position");
   if(Add(t0.AddSeconds(.2),"m60_43_35_00",0,11,0,1000,1000,positionSource:"current_block_position")!="position_source_changed"||Count!=1||Snapshot()[0].positionSource!="current_block_position")throw new Exception("trajectory mixed safe and current positions");
   using(var source=JsonDocument.Parse(Serialize(Snapshot()[0],"source-test")))if(source.RootElement.GetProperty("positionSource").GetString()!="current_block_position")throw new Exception("trajectory export lost current position provenance");
   Reset();Add(t0,"m60_43_35_00",0,10,0,1000,1000);Add(t0.AddSeconds(.2),"m60_43_35_00",0,0,0,700,1000);
   if(Add(t0.AddSeconds(1),"m60_43_35_00",0,0,0,700,1000)!=null)throw new Exception("trajectory hp flush too early");
   for(double sec=1.6;sec<3.3;sec+=.6)Add(t0.AddSeconds(sec),"m60_43_35_00",0,0,0,700,1000);
   if(Add(t0.AddSeconds(3.4),"m60_43_35_00",0,0,0,700,1000)?.StartsWith("hp_drop")!=true)throw new Exception("trajectory hp drop flush");
   Reset();Add(t0,"m60_43_35_00",0,0,0,1000,1000);Add(t0.AddSeconds(.2),"m60_43_35_00",0,0,0,950,1000);
   for(double sec=.4;sec<4.1;sec+=.2)if(Add(t0.AddSeconds(sec),"m60_43_35_00",0,0,0,950,1000)!=null)throw new Exception("trajectory small hp change flushed");
   var p=FlushNow(tmp,"pickup:native.pickup.1043357030")??throw new Exception("trajectory flush empty");
   using(var d=JsonDocument.Parse(File.ReadLines(p).First())){var pos=d.RootElement.GetProperty("pos");if(pos.GetProperty("x").ValueKind!=JsonValueKind.Number||d.RootElement.GetProperty("hp").GetInt32()!=1000)throw new Exception("trajectory row format");}
   var sw=System.Diagnostics.Stopwatch.StartNew();Reset();for(int i=0;i<100000;i++)Add(t0.AddSeconds(i*0.2),"m60_43_35_00",i,0,0,1000,1000);
   if(sw.Elapsed.TotalMilliseconds>2000)throw new Exception("trajectory buffer too slow");
  }finally{Reset();try{System.IO.Directory.Delete(tmp,true);}catch{}}
 }
}
