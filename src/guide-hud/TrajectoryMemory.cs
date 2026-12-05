using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;

namespace GuideTestHud;

// Layout source: pinned fromsoftware-rs 3c8c1d7, ChrInsModuleContainer,
// CSChrPhysicsModule, CSChrActionFlagModule, CSChrLadderModule and CSChrRideModule.
// Shares the existing detector's resolved globals; never scans/writes game memory.
sealed class TrajectoryMemory : ITrajectorySource {
 internal sealed record Sample(DateTimeOffset at,string session,int saveSlot,string map,float[] pos,int hp,int maxHp,bool? mounted,bool? grounded,object motion,bool rapid){public long capturedMonotonicTicks{get;}=Stopwatch.GetTimestamp();}
 readonly Process? game; readonly IntPtr handle; readonly long worldGlobal,dataGlobal,slotGlobal;
 readonly Func<long,int,byte[]>? fixtureRead;
 public long Reads {get;private set;} public long ReadBytes {get;private set;}
 readonly string identity;
 internal TrajectoryMemory(Func<long,int,byte[]> fixtureRead,long worldGlobal,long dataGlobal,long slotGlobal){this.fixtureRead=fixtureRead;this.worldGlobal=worldGlobal;this.dataGlobal=dataGlobal;this.slotGlobal=slotGlobal;identity="fixture-only";}
 public TrajectoryMemory(JsonElement attachment) {
  var hash=attachment.GetProperty("exeHash").GetString();
  if(!KnownBuilds.Has(hash))throw new Exception("trajectory_build_unknown");
  if(Process.GetProcesses().Any(p=>p.ProcessName.StartsWith("EasyAntiCheat",StringComparison.OrdinalIgnoreCase)))throw new Exception("trajectory_eac_active");
  game=Process.GetProcessById(attachment.GetProperty("processId").GetInt32());
  try {
   if(game.ProcessName!="eldenring"||game.StartTime.ToUniversalTime()!=attachment.GetProperty("processStart").GetDateTime().ToUniversalTime())throw new Exception("trajectory_process_changed");
   var module=game.MainModule??throw new Exception("trajectory_module_unknown");
   using(var file=File.OpenRead(module.FileName))if(!string.Equals(Convert.ToHexString(SHA256.HashData(file)),hash,StringComparison.OrdinalIgnoreCase))throw new Exception("trajectory_hash_changed");
   long Global(string name){var rva=attachment.GetProperty(name).GetInt64();if(rva<0||rva>module.ModuleMemorySize-8)throw new Exception("trajectory_global_invalid");return module.BaseAddress.ToInt64()+rva;}
   worldGlobal=Global("worldGlobalRva");dataGlobal=Global("dataGlobalRva");slotGlobal=module.BaseAddress.ToInt64()+KnownBuilds.Rva(hash,0x3d6d988,0x3d709a8);
   identity=$"{game.Id}:{game.StartTime.ToUniversalTime():O}";
   handle=OpenProcess(0x410,false,game.Id);if(handle==IntPtr.Zero)throw new Exception("trajectory_open_read_failed");
  }catch{game.Dispose();throw;}
 }
 byte[] Read(long address,int count){
  if(address<0x10000||address>0x7fffffffffff-count||count<1||count>4096)throw new Exception("trajectory_read_range");
  Reads++;ReadBytes+=count;if(fixtureRead!=null)return fixtureRead(address,count);var bytes=new byte[count];
  if(!ReadProcessMemory(handle,(IntPtr)address,bytes,(nuint)count,out var got)||got!=(nuint)count)throw new Exception("trajectory_read_unavailable");
  return bytes;
 }
 long P(long a){var p=BitConverter.ToInt64(Read(a,8));if(p<0x10000||p>0x7fffffffffff)throw new Exception("trajectory_pointer_unavailable");return p;}
 int I(long a)=>BitConverter.ToInt32(Read(a,4));
 static bool? B(byte b)=>b<=1?b==1:null;
 static float[] Vec(byte[] b,int off,int n=3){var a=Enumerable.Range(0,n).Select(i=>BitConverter.ToSingle(b,off+4*i)).ToArray();if(a.Any(x=>!float.IsFinite(x)||Math.Abs(x)>100000))throw new Exception("trajectory_vector_invalid");return a;}
 public Sample ReadSample(){
  var at=DateTimeOffset.UtcNow;var slotOwner=P(slotGlobal);var slot=I(slotOwner+0xac0);if(slot<0||slot>9)throw new Exception("trajectory_slot_unknown");
  var w=P(worldGlobal);var player=P(w+0x1e508);var data=P(dataGlobal);var pd=P(data+8);var hpBytes=Read(pd+0x10,8);var hp=BitConverter.ToInt32(hpBytes);var max=BitConverter.ToInt32(hpBytes,4);
  var modules=P(player+0x190);var physics=P(modules+0x68);var ride=P(modules+0xe8);
  if(P(physics+8)!=player||P(ride+8)!=player)throw new Exception("trajectory_owner_changed");
  var block=Read(player+0x6c0,0x20);var pos=Vec(block,0);var map=BitConverter.ToInt32(block,0x10);
  if(map==-1||((uint)map>>24)==255||hp<0||max<1||max>100000||hp>max)throw new Exception("trajectory_loading_or_invalid");
  var body=Read(physics+0x50,0x1a0);var riding=Read(ride+0x134,0x30);
  bool? mounted=B(riding[0x2f]),grounded=B(body[0x42]),touching=B(body[0x43]),falling=B(body[0x180]),groundContact=B(body[0x181]);
  float[]? orientation=null;try{var q=Vec(body,0,4);var norm=q.Sum(x=>x*x);if(norm>.8&&norm<1.2)orientation=q;}catch{}
  object? actionRaw=null;bool? dodge=null,jumpFrames=null;uint? damageType=null;
  try{var action=P(modules+8);var bytes=Read(action,0x48);if(BitConverter.ToInt64(bytes,8)!=player||P(modules+8)!=action)throw new Exception();var bits=BitConverter.ToUInt64(bytes,0x40);dodge=(bits&2)!=0;jumpFrames=(bits&16)!=0;damageType=BitConverter.ToUInt32(bytes,0x34);actionRaw=new{modifiers=bits,animationFlags=BitConverter.ToUInt32(bytes,0x10)};}catch{}
  int? ladderState=null;string? ladderHandle=null;
  try{var ladder=P(modules+0x78);var bytes=Read(ladder,0x20);if(BitConverter.ToInt64(bytes,8)!=player||P(modules+0x78)!=ladder)throw new Exception();var state=(sbyte)bytes[0x18];if(state==-1||(state>=0&&state<=22&&state!=17&&state!=19)){ladderState=state;ladderHandle=Convert.ToHexString(bytes.AsSpan(0x10,8));}}catch{}
  float[]? mountPosition=null,mountVelocity=null;
  if(mounted==true)try{var m=Read(ride+0xd0,0x40);mountPosition=Vec(m,0);mountVelocity=Vec(m,0x30);}catch{}
  object? bodyDimensions=null;
  try{var sizes=Read(physics+0x2e0,0x18);var a=BitConverter.ToSingle(sizes);var b=BitConverter.ToSingle(sizes,4);var c=BitConverter.ToSingle(sizes,0x10);var d=BitConverter.ToSingle(sizes,0x14);if(new[]{a,b,c,d}.All(x=>float.IsFinite(x)&&x>0&&x<20))bodyDimensions=new{chrHitHeight=a,chrHitRadius=b,hitHeight=c,hitRadius=d,source="physics+2e0/2e4/2f0/2f4; raw parameters, not a measured foot contact"};}catch{}
  // Recheck roots, map AND slot; no cross-character or loading-frame splice.
  if(P(worldGlobal)!=w||P(w+0x1e508)!=player||P(dataGlobal)!=data||P(data+8)!=pd||P(player+0x190)!=modules||P(modules+0x68)!=physics||P(modules+0xe8)!=ride||I(player+0x6d0)!=map||P(slotGlobal)!=slotOwner||I(slotOwner+0xac0)!=slot)throw new Exception("trajectory_identity_changed");
  var climbing=ladderState is >=0;
  var motion=new {
   source="fromsoftware-rs@3c8c1d7; owner/root/slot checked",decoder="trajectory-v2",
   currentBlockPosition=pos,physicsPosition=Vec(body,0x20),orientationQuaternion=orientation,bodyDimensions,mountPhysicsPosition=mountPosition,mountVelocity,
   standingOnSolidGround=grounded,touchingSolidGround=touching,isFalling=falling,isTouchingGround=groundContact,
   mounted,mounting=B(riding[0x2e]),mountFalling=mounted==true?B(riding[2]):null,mountTouchingSolidGround=mounted==true?B(riding[0]):null,
   ladderState,ladderHandle,actionRaw,jumpFramesLowerBodyIframes=jumpFrames,dodgingFlag=dodge,receivedDamageTypeRaw=damageType,
   action=new{state=climbing?"ladder":"unknown",confidence=climbing?"source_decoded":"unknown",jump="unknown",roll="unknown",attack="unknown",interaction="unknown",mountJump="unknown",doubleJump="unknown"},
   footContactPoint=(object?)null,footContactStatus="unknown",damageCause="unknown",interactionEntityId=(int?)null,
   coordinateFrames="currentBlockPosition: map-local; physicsPosition: translated Havok; quaternion: physics orientation",
   caveat="ground flags and jump iframe bits alone do not prove a complete walk/jump action; damage type may be stale"
  };
  return new(at,identity,slot,$"m{(map>>24)&255:D2}_{(map>>16)&255:D2}_{(map>>8)&255:D2}_{map&255:D2}",pos,hp,max,mounted,grounded,motion,climbing||jumpFrames==true||dodge==true||falling==true||grounded==false||mounted==true&&B(riding[2])==true);
 }
 public void Dispose(){if(handle!=IntPtr.Zero)CloseHandle(handle);game?.Dispose();}
 [DllImport("kernel32.dll",SetLastError=true)] static extern IntPtr OpenProcess(uint access,bool inherit,int pid);
 [DllImport("kernel32.dll",SetLastError=true)] static extern bool ReadProcessMemory(IntPtr h,IntPtr a,byte[] b,nuint n,out nuint read);
 [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
}
