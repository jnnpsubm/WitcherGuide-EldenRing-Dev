// Read-only current-build motion fields. Offsets are backed by pinned
// fromsoftware-rs 3c8c1d7 PlayerIns, ChrInsModuleContainer, physics and ride types.
// PlayerIns+6d4 is safe_block_pos, not a continuously updated airborne position.
using System.Text.Json;
static class LiveMotion {
 const string Build="1A3547101327F65D0C76DA2F9190AC0AA66871EA42BAE2AECC61E11A8B597891";
 static float[] Vec(byte[] b,int off=0){var p=new[]{BitConverter.ToSingle(b,off),BitConverter.ToSingle(b,off+4),BitConverter.ToSingle(b,off+8)};if(p.Any(x=>!float.IsFinite(x)||Math.Abs(x)>100000))throw new Exception("Motion position invalid");return p;}
 static bool Bool(byte value){if(value>1)throw new Exception("Motion boolean invalid");return value!=0;}
 public static object Read(Reader r,long player,string exeHash,out float[] current,out int currentMap)=>Capture(r.Read,r.Pointer,player,exeHash,out current,out currentMap,out _);
 public static object Read(Reader r,long player,string exeHash,out float[] current,out int currentMap,out float[] referenceHavok)=>Capture(r.Read,r.Pointer,player,exeHash,out current,out currentMap,out referenceHavok);
 static object Capture(Func<long,int,byte[]> read,Func<long,long> ptr,long player,string exeHash,out float[] current,out int currentMap)=>Capture(read,ptr,player,exeHash,out current,out currentMap,out _);
 static object Capture(Func<long,int,byte[]> read,Func<long,long> ptr,long player,string exeHash,out float[] current,out int currentMap,out float[] referenceHavok){
  if(!KnownBuilds.Has(exeHash))throw new Exception("Current motion build unverified");
  var modules=ptr(player+0x190);var physics=ptr(modules+0x68);var ride=ptr(modules+0xe8);
  if(ptr(physics+8)!=player||ptr(ride+8)!=player)throw new Exception("Motion module owner changed");
  var block=read(player+0x6c0,0x14);current=Vec(block);currentMap=BitConverter.ToInt32(block,0x10);var saved=Vec(read(player+0x6d4,12));
  var physical=Vec(read(physics+0x70,12));var ground=read(physics+0x92,2);var riding=read(ride+0x162,2);var mounted=Bool(riding[1]);
  var mount=mounted?Vec(read(ride+0xd0,12)):null;var mountState=mounted?read(ride+0x134,4):null;
  referenceHavok=mount??physical;
  if(ptr(player+0x190)!=modules||ptr(modules+0x68)!=physics||ptr(modules+0xe8)!=ride)throw new Exception("Motion identity changed");
  return new{currentBlockPosition=current,safeBlockPosition=saved,physicsPosition=physical,
   standingOnSolidGround=Bool(ground[0]),touchingSolidGround=Bool(ground[1]),mounting=Bool(riding[0]),mounted,
   mountPhysicsPosition=mount,mountTouchingSolidGround=mountState==null?(bool?)null:Bool(mountState[0]),mountFalling=mountState==null?(bool?)null:Bool(mountState[2]),
   units="meters",coordinateFrames="block-local current/safe; physics uses a translated Havok frame",source="fromsoftware-rs 3c8c1d7 / current-build owner-checked read",inputButtonsObserved=false};
 }
 public static void Tests(){
  var b=new byte[12];BitConverter.GetBytes(1.25f).CopyTo(b,0);BitConverter.GetBytes(-2.5f).CopyTo(b,4);BitConverter.GetBytes(3.75f).CopyTo(b,8);if(!Vec(b).SequenceEqual(new[]{1.25f,-2.5f,3.75f}))throw new Exception("Motion vector test");
  if(Bool(0)||!Bool(1))throw new Exception("Motion bool test");
  try{Bool(2);throw new Exception("accepted invalid boolean");}catch(Exception e)when(e.Message=="Motion boolean invalid"){}
  BitConverter.GetBytes(float.NaN).CopyTo(b,0);try{Vec(b);throw new Exception("accepted invalid vector");}catch(Exception e)when(e.Message=="Motion position invalid"){}
  var memory=new byte[0x60000];long player=0x10000,modules=0x20000,physics=0x30000,ride=0x40000;
  void I64(long at,long x)=>BitConverter.GetBytes(x).CopyTo(memory,(int)at);
  void F32(long at,float x)=>BitConverter.GetBytes(x).CopyTo(memory,(int)at);
  byte[] Read(long at,int count)=>memory.AsSpan((int)at,count).ToArray();
  long Pointer(long at)=>BitConverter.ToInt64(Read(at,8));
  I64(player+0x190,modules);I64(modules+0x68,physics);I64(modules+0xe8,ride);I64(physics+8,player);I64(ride+8,player);
  F32(player+0x6c0,10);F32(player+0x6c4,12);F32(player+0x6c8,20);BitConverter.GetBytes(0x3c2b2200).CopyTo(memory,(int)player+0x6d0);
  F32(player+0x6d4,100);F32(player+0x6d8,200);F32(player+0x6dc,300);F32(ride+0xd4,-4);memory[ride+0x163]=1;
  var sample=JsonSerializer.SerializeToElement(Capture(Read,Pointer,player,Build,out var live,out var map));
  if(!live.SequenceEqual(new[]{10f,12f,20f})||map!=0x3c2b2200||sample.GetProperty("safeBlockPosition")[1].GetSingle()!=200||sample.GetProperty("mountPhysicsPosition")[1].GetSingle()!=-4)throw new Exception("Current/safe/physics field separation failed");
  memory[ride+0x163]=0;sample=JsonSerializer.SerializeToElement(Capture(Read,Pointer,player,Build,out _,out _));if(sample.GetProperty("mounted").GetBoolean()||sample.GetProperty("mountPhysicsPosition").ValueKind!=JsonValueKind.Null)throw new Exception("On-foot sample leaked stale mount position");
  try{Capture(Read,Pointer,player,"unknown",out _,out _);throw new Exception("accepted unknown build");}catch(Exception e)when(e.Message=="Current motion build unverified"){}
  I64(ride+8,player+16);try{Capture(Read,Pointer,player,Build,out _,out _);throw new Exception("accepted wrong owner");}catch(Exception e)when(e.Message=="Motion module owner changed"){}I64(ride+8,player);
  int reads=0;long Changed(long at)=>at==modules+0x68&&++reads==2?physics+0x100:Pointer(at);
  try{Capture(Read,Changed,player,Build,out _,out _);throw new Exception("accepted changing physics pointer");}catch(Exception e)when(e.Message=="Motion identity changed"){}
  memory[ride+0x163]=2;try{Capture(Read,Pointer,player,Build,out _,out _);throw new Exception("accepted invalid mounted state");}catch(Exception e)when(e.Message=="Motion boolean invalid"){}
  Console.WriteLine("10 current motion decoder and identity tests passed");
 }
}
