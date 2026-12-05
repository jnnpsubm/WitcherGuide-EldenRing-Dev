using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Security.Cryptography;

namespace EldenSaveHotkeys;

// Sources: archived fromsoftware-rs eldenring/src/cs/game_man.rs + rva/rva_ww.rs,
// practice-tool BASE_ADDRESSES_2_07_1, and TGA SaveLoad2 save/reload scripts.
// No injection or remote function execution. Only save, title and load requests.
// Title, loading screen, character switch, online: no character to sample. AutoMonitor resets its baseline on this.
sealed class NotStableException:Exception{public NotStableException(string message):base(message){}}
sealed class Game : IDisposable {
 // Known builds -> global RVAs (GameMan, CSMenuManImp, WorldChrMan, GameDataMan, CSFD4VirtualMemoryFlag) and the
 // WorldChrMan offset of the 16-byte actor list used for kill detection (see ActorList.cs for the evidence).
 // 2.7.2.0 (Claude 2026-10-21): every global moved by +0x3020. GameMan/GameDataMan from claude/tools/port/er_rva_mapper.py
 // (fromsoftware-rs mapper-profile), WorldChrMan/GameDataMan match er_memory.py's AOB results in the passive recorder,
 // CSMenuManImp = old+0x3020 confirmed by 959 RIP-relative references to it in the 2.7.2.0 .text (0 at +-8).
 // 2026-10-28 (Claude): WorldChrMan/GameDataMan/flag manager re-resolved from the installed 2.7.2.0 exe file with the
 // HUD reader's own patterns (unique hits: 0x3d6d018, 0x3d64fb8, 0x3d6f4d8). The actor list is the only WorldChrMan
 // struct change that matters here: 16-byte list at +0x1f1d8 on 2.7.1.0, at +0x1f1e8 on 2.7.2.0 (static code proof).
 // The 2026-10-21 runtime locator that searched WorldChrMan for "a vector of ChrIns" is gone: it adopted the wrong
 // structures (8-byte list at +0x1f1c8 read with a 16-byte stride, linked-list heads at +0x1e698..+0x1e6d0, unused
 // capacity tails at +0x1f1d0/+0x1f1f0) and switched between them 3614 times between 10-21 and 10-28; the correct list
 // was in use only 22.7% of the monitored time.
 public record Rvas(long gameMan,long menuMan,long worldChrMan,long gameDataMan,long eventFlagMan,long actorList);
 public static readonly Dictionary<string,Rvas> Builds=new(){
  ["1A3547101327F65D0C76DA2F9190AC0AA66871EA42BAE2AECC61E11A8B597891"]=new(0x3d6d988,0x3d6f820,0x3d69ff8,0x3d61f98,0x3d6c4b8,0x1f1d8), // 2.7.1.0
  ["F9118FEA2CFD8FA3901E8060BFADB1552CB2471771DED8A5B662C4E298FFB328"]=new(0x3d709a8,0x3d72840,0x3d6d018,0x3d64fb8,0x3d6f4d8,0x1f1e8), // 2.7.2.0
 };
 public const long MainPlayer=0x1e508,SummonBuddyManager=0x1e538;
 static string? hash;
 public static string Hash{get{if(hash==null){using var file=File.OpenRead(Exe);hash=Convert.ToHexString(SHA256.HashData(file));}return hash;}}
 public static bool KnownBuild(string h)=>Builds.ContainsKey(h);
 readonly Rvas rva;
 public const string Exe=@"C:\Program Files (x86)\Steam\steamapps\common\ELDEN RING\Game\eldenring.exe";
 public readonly Process Process;readonly IntPtr handle;readonly long module;readonly bool writable;
 public static Process[] LiveProcesses(){
  var all=Process.GetProcessesByName("eldenring");
  var live=new List<Process>(all.Length);
  foreach(var p in all){bool ok=false;try{p.Refresh();ok=!p.HasExited&&p.Threads.Count>0;}catch{}if(ok)live.Add(p);else p.Dispose();}
  return live.ToArray();
 }
 public Game(bool write=false){
  RejectEac();var games=LiveProcesses();if(games.Length!=1){foreach(var g in games)g.Dispose();throw new Exception("需要一个已启动的离线法环进程。");}Process=games[0];
  var mod=Process.MainModule??throw new Exception("无法读取游戏模块");
  if(!string.Equals(mod.FileName,Exe,StringComparison.OrdinalIgnoreCase))throw new Exception("游戏路径不匹配");
  if(!Builds.TryGetValue(Hash,out var known))throw new Exception("游戏版本已变化，快捷存档已停止，需重新验证。");rva=known;
  module=mod.BaseAddress.ToInt64();writable=write;
  handle=OpenProcess(write?0x0438u:0x0410u,false,Process.Id);if(handle==IntPtr.Zero)throw new Exception("无法访问游戏进程");
  try{var state=Inspect();if(state.online||state.remote)throw new Exception("仅支持离线本地角色。");}catch{Dispose();throw;}
 }
 public static void RejectEac(){if(Process.GetProcesses().Any(p=>p.ProcessName.StartsWith("EasyAntiCheat",StringComparison.OrdinalIgnoreCase)||p.ProcessName=="start_protected_game"))throw new Exception("检测到受保护启动器或EAC，停止快捷存档。");}
 public byte[] Read(long a,int size){if(a<0x10000||a>0x7FFFFFFFFFFF||size<1||size>4096)throw new Exception("非法读取范围");var b=new byte[size];if(!ReadProcessMemory(handle,(IntPtr)a,b,(nuint)size,out var got)||got!=(nuint)size)throw new Exception("游戏状态暂不可读");return b;}
 long Ptr(long a){var n=BitConverter.ToInt64(Read(a,8));if(n<0x10000||n>0x7FFFFFFFFFFF)throw new Exception("游戏正在加载");return n;}
 long Manager=>Ptr(module+rva.gameMan);
 // practice-tool 2.07.1: quitout = pointer_chain!(cs_menu_man_imp, 0x8, 0x5d).
 // GameMan+0x10 is a warp/reload request in this build, NOT the menu quitout field.
 long QuitAddress=>Ptr(Ptr(module+rva.menuMan)+8)+0x5d;
 public byte ReadQuitRequest()=>Read(QuitAddress,1)[0];
 public object Diagnostics(){var menu=Ptr(module+rva.menuMan);var world=Ptr(module+rva.worldChrMan);return new{state=Inspect(),quit=ReadQuitRequest(),ui=Read(menu+0x90,0x46).Select((v,i)=>new{i,v}).Where(x=>x.v!=0).ToArray(),worldPlayer=BitConverter.ToInt64(Read(world+0x1e508,8)),worldPlayerArea=Convert.ToHexString(Read(world+0x1e500,32))};}
 public record State(int pid,int slot,int requestedSlot,int saveState,bool saveRequested,bool online,bool remote,bool loaded,int hp);
 public State Inspect(){
  var g=Manager;var b=Read(g+0xac0,0x10c);int I(int offset)=>BitConverter.ToInt32(b,offset-0xac0);
  var slot=I(0xac0);var requested=I(0xb78);var state=I(0xb80);var online=b[0xbc8-0xac0];var remote=b[0xbca-0xac0];
  if(slot< -1||slot>9||requested< -1||requested>9||state<0||state>16||online>1||remote>1||b[0xb72-0xac0]>1)throw new Exception("原生保存结构校验失败");
  bool loaded=false;int hp=0;
  try{var world=Ptr(module+rva.worldChrMan);_ = Ptr(world+0x1e508);var data=Ptr(Ptr(module+rva.gameDataMan)+8);var v=Read(data+0x10,0x5c);hp=BitConverter.ToInt32(v);var max=BitConverter.ToInt32(v,4);var level=BitConverter.ToInt32(v,0x58);loaded=slot>=0&&hp>=0&&max>0&&hp<=max&&level>=1&&level<=713;}catch{}
  if(Manager!=g)throw new Exception("游戏正在切换状态");
  return new(Process.Id,slot,requested,state,b[0xb72-0xac0]!=0,online!=0,remote!=0,loaded,hp);
 }
 void Request(int offset,byte[] bytes){
  if(!writable)throw new Exception("未启用保存请求权限");RejectEac();var s=Inspect();if(s.online||s.remote)throw new Exception("非离线状态");
  if(!((offset==0xb72&&bytes.Length==1&&bytes[0]==1)||(offset==0xb78&&bytes.Length==4&&BitConverter.ToInt32(bytes)>=0&&BitConverter.ToInt32(bytes)<=9)))throw new Exception("请求不在允许范围内");
  var address=Manager+offset;if(!WriteProcessMemory(handle,(IntPtr)address,bytes,(nuint)bytes.Length,out var n)||n!=(nuint)bytes.Length)throw new Exception("原生请求写入失败");
 }
 public void Save(){var s=Inspect();if(!s.loaded||s.hp<=0||s.saveState!=0||s.saveRequested)throw new Exception("请等待角色存活且游戏保存结束后再按F5。");Request(0xb72,new byte[]{1});}
 // Kill detection (Claude 2026-10-28): the 16-byte actor list at the per-build offset (Builds.actorList), validated every
 // sample by ActorList.Read. If it does not validate, enemies=null (unknown) for that sample: no kill is inferred and
 // the item trigger keeps working. The summon set (spirit ashes) must be readable too, otherwise a dying summon could
 // be mistaken for a kill, so an unreadable summon set also makes the actor part unknown.
 public long ActorListOffset=>rva.actorList;
 public const int MaxSummonEntries=4096;
 public static HashSet<long> ReadFriendly(Func<long,int,byte[]> read,long world,long player){
  long P(long a){var p=BitConverter.ToInt64(read(a,8));if(p<0x10000||p>0x7FFFFFFFFFFF)throw new Exception("pointer");return p;}
  var friendly=new HashSet<long>{player};
  var manager=P(world+SummonBuddyManager);var set=P(manager+0x30);var n=BitConverter.ToInt32(read(set+0x10,4));
  if(n<0||n>MaxSummonEntries)throw new Exception("summon set bounds: "+n);
  if(n==0)return friendly;
  var entries=P(set+0x18);
  var bytes=new byte[n*16];
  for(int o=0;o<bytes.Length;o+=4096)read(entries+o,Math.Min(4096,bytes.Length-o)).CopyTo(bytes,o);
  for(int i=0;i<n;i++){var ch=BitConverter.ToInt64(bytes,i*16);if(ch>=0x10000&&ch<=0x7FFFFFFFFFFF)friendly.Add(ch);}
  return friendly;
 }
 HashSet<long> Friendly(long world,long player)=>ReadFriendly(Read,world,player);
 ActorList.Result Actors(long world,long player){
  HashSet<long> friendly;try{friendly=Friendly(world,player);}catch(Exception e){return new(null,"summon set unreadable: "+e.Message,0,0,null);}
  return ActorList.Read(Read,world,rva.actorList,friendly);
 }
 Dictionary<uint,bool?>? Flags(KillFlags.Catalog? catalog,out string? error){
  error=null;if(catalog==null||catalog.Ids.Length==0)return null;
  try{var manager=Ptr(module+rva.eventFlagMan);var values=KillFlags.ReadMany(Read,manager,catalog.Ids);if(Ptr(module+rva.eventFlagMan)!=manager)return null;return values;}
  catch(Exception e){error="flags: "+e.Message;return null;}
 }
 // Read-only diagnostic (--probe-actors): what the per-build list holds now, plus the raw headers of the structures the
 // 2026-10-21 locator used to adopt, so a future build change is visible before kills silently stop.
 public object ProbeActors(KillFlags.Catalog? catalog=null){
  var world=Ptr(module+rva.worldChrMan);var player=Ptr(world+MainPlayer);var r=Actors(world,player);
  object Raw(long offset){try{var b=BitConverter.ToInt64(Read(world+offset,8));var e=BitConverter.ToInt64(Read(world+offset+8,8));return new{offset="0x"+offset.ToString("x"),begin="0x"+b.ToString("x"),end="0x"+e.ToString("x"),bytes=e-b,multipleOf16=(e-b)%16==0,multipleOf8=(e-b)%8==0};}catch(Exception x){return new{offset="0x"+offset.ToString("x"),error=x.Message};}}
  var flags=Flags(catalog,out var flagError);
  return new{at=DateTimeOffset.UtcNow,build=Hash,actorListOffset="0x"+rva.actorList.ToString("x"),actorsKnown=r.actors!=null,r.error,r.entries,r.candidates,distanceSortedShare=r.sorted,sortKey=r.keys,
   alive=r.actors?.Count(a=>a.hp>0),dead=r.actors?.Count(a=>a.hp==0),sample=r.actors?.Take(16),
   compare=new[]{Raw(rva.actorList),Raw(0x1f1c8),Raw(0x1f1d8),Raw(0x1f1e8)},
   flagCatalog=catalog?.Ids.Length,flagsKnown=flags?.Count(p=>p.Value!=null),flagsTrue=flags?.Count(p=>p.Value==true),flagError};
 }
 public AutoSample Activity(KillFlags.Catalog? catalog=null){
  var state=Inspect();if(!state.loaded||state.online||state.remote||state.requestedSlot!=-1)throw new NotStableException("Not a stable offline character");
  int I(long a)=>BitConverter.ToInt32(Read(a,4));uint U(long a)=>BitConverter.ToUInt32(Read(a,4));long P(long a)=>Ptr(a);
  var world=P(module+rva.worldChrMan);var player=P(world+MainPlayer);var map=U(player+0x6d0);
  if(map==uint.MaxValue||(map>>24)==0xFF)throw new NotStableException("Map not loaded");
  var dataRoot=P(module+rva.gameDataMan);var data=P(dataRoot+8);var inv=data+0x410;var items=new Dictionary<uint,long>();
  // Offline normal and key-item arrays. Read allocated slots so holes cannot
  // hide trailing items; scan both inventories, including keys/tears/pots.
  foreach(var offsets in new[]{(cap:4,head:8,len:16),(cap:20,head:24,len:32)}){
   var cap=I(inv+offsets.cap);var used=I(inv+offsets.len);if(cap<0||cap>4096||used<0||used>cap)throw new Exception("Inventory bounds");if(cap==0)continue;
   var head=P(inv+offsets.head);var inventoryBytes=new byte[cap*24];
   for(int offset=0;offset<inventoryBytes.Length;offset+=4096)Read(head+offset,Math.Min(4096,inventoryBytes.Length-offset)).CopyTo(inventoryBytes,offset);
   for(int i=0;i<cap;i++){var id=BitConverter.ToUInt32(inventoryBytes,i*24+4);var qty=BitConverter.ToUInt32(inventoryBytes,i*24+8);if(id!=uint.MaxValue&&qty is >0 and <=9999)items[id]=items.GetValueOrDefault(id)+qty;}
   if(P(inv+offsets.head)!=head||I(inv+offsets.cap)!=cap||I(inv+offsets.len)!=used)throw new Exception("Inventory changed");
  }
  var actors=Actors(world,player);var flags=Flags(catalog,out var flagError);
  if(P(module+rva.worldChrMan)!=world||P(world+MainPlayer)!=player||P(module+rva.gameDataMan)!=dataRoot||P(dataRoot+8)!=data||Inspect().slot!=state.slot)throw new Exception("Scene changed");
  return new(Process.Id,state.slot,map,state.hp,items,actors.actors,actors.actors!=null?"0x"+rva.actorList.ToString("x"):null,flags,actors.error??flagError);
 }
 public void Load(int slot){var s=Inspect();if(s.loaded||s.saveState!=0||s.requestedSlot!=-1)throw new Exception("尚未进入可加载角色的标题状态");Request(0xb78,BitConverter.GetBytes(slot));}
 public void Title(){
  if(!writable)throw new Exception("未启用标题请求权限");RejectEac();var s=Inspect();
  if(!s.loaded||s.saveState!=0||s.online||s.remote)throw new Exception("请等待离线角色加载和保存结束。");
  var address=QuitAddress;if(Read(address,1)[0]!=0)throw new Exception("游戏正在退出，请稍候。");
  if(QuitAddress!=address)throw new Exception("菜单状态正在变化");
  if(!WriteProcessMemory(handle,(IntPtr)address,new byte[]{1},1,out var n)||n!=1)throw new Exception("菜单退出请求失败");
 }
 public void Dispose(){if(handle!=IntPtr.Zero)CloseHandle(handle);Process.Dispose();}
 [DllImport("kernel32.dll",SetLastError=true)]static extern IntPtr OpenProcess(uint access,bool inherit,int pid);
 [DllImport("kernel32.dll",SetLastError=true)]static extern bool ReadProcessMemory(IntPtr h,IntPtr a,[Out]byte[] b,nuint size,out nuint read);
 [DllImport("kernel32.dll",SetLastError=true)]static extern bool WriteProcessMemory(IntPtr h,IntPtr a,byte[] b,nuint size,out nuint written);
 [DllImport("kernel32.dll")]static extern bool CloseHandle(IntPtr h);
}
