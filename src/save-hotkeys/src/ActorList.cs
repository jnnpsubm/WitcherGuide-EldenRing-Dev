namespace EldenSaveHotkeys;
// Kill detection source for ordinary enemies (Claude 2026-10-28, Xiannan 14:5x "击杀似乎不对，应该是游戏版本对应的问题").
// Ordinary enemies have no death event flag, so the only live signal is the character's HP in WorldChrMan's
// 16-byte actor list {ChrIns*, f32 sort key, u32 state} (fromsoftware-rs chr_inses_by_distance).
// The list sits at a fixed, per-build offset (Game.Builds.actorList); it is NEVER searched for at runtime any more:
//  - 2.7.1.0: WorldChrMan+0x1f1d8 (field-proven 2026-10-11..20; fromsoftware-rs layout).
//  - 2.7.2.0: WorldChrMan+0x1f1e8. Static proof in the installed exe (SHA256 F9118FEA...): code computes the size as
//    ([+0x1f1f0]-[+0x1f1e8])>>4 (16-byte elements), sorts begin..end, reads ChrIns at +0 and a state at +0xc.
//    WorldChrMan+0x1f1c8 on 2.7.2.0 is a different list of 8-byte ChrIns pointers ([+0x1f1d0]-[+0x1f1c8])>>3; reading
//    it with a 16-byte stride (the 2026-10-21 runtime locator) skipped every second actor and failed whenever the
//    count was odd. The other "candidates" the locator adopted (0x1e698..0x1e6d0) are head/tail pointers of linked
//    lists, not arrays, and 0x1f1d0/0x1f1f0 are [end, capacity] tails of the two lists.
// Checker correction (2026-10-28): the f32 at +8 is NOT a plain distance on 2.7.2.0. The fill code (0x510d89) stores
// 0x3ee920(chr) = ChrIns+0x40c (or another object's +0x760), and ChrIns+0x40c is written at 0x3fc1e2..0x3fc298 as
// distance*k/w(chr) plus WorldChrManDbg modifiers (+0x104 when beyond render range, +0x108 when chr+0x1c8 bit 0x10 is
// set). Those modifiers are tunables of unknown sign/size, so a negative, huge or non-finite key is legitimate and must
// NOT make the whole list "unknown" (that would blind kill detection exactly when an active enemy is close).
// The key is only a diagnostic (sortedness). The wrong-layout guard is now structural: a list of 8-byte ChrIns
// pointers read with a 16-byte stride has a user-mode pointer in the +8 qword, while the real list has
// {f32 key, u32 state 0/1} there (upper dword 0 or 1, or a float bit pattern above the user address range).
// Anything that does not validate is reported as unknown (actors=null): never inferred dead, never a guess.
static class ActorList {
 public const int Stride=16,MaxEntries=4096,LayoutSample=64;
 // keys: diagnostic range of the +8 sort key over non-empty slots (min/max of finite keys, count of negative and
 // non-finite ones), so --probe-actors shows on the live game what the key really holds.
 public sealed record KeyStats(float? min,float? max,int negative,int nonFinite);
 public sealed record Result(List<AutoActor>? actors,string? error,int entries,int candidates,double? sorted,KeyStats? keys=null);
 // Runtime ChrIns.team_type values excluded as non-combat (same set as before and as mimic-tactics/observer.py).
 public static readonly HashSet<int> NonCombatTeams=new(){0,1,2,6,10,30,47};
 public const int TorrentModel=8000;
 static long Ptr(Func<long,int,byte[]> read,long a){var p=BitConverter.ToInt64(read(a,8));if(p<0x10000||p>0x7FFFFFFFFFFF)throw new Exception("pointer");return p;}
 // +8 qword that looks like a heap pointer (>= 1 TB, inside the user range): an 8-byte pointer list misread at stride 16.
 static bool PointerLike(long q)=>q>=0x10000&&q<=0x7FFFFFFFFFFF&&(q>>32)>=0x100;
 public static Result Read(Func<long,int,byte[]> read,long world,long offset,ISet<long> friendly){
  long begin,end;
  try{begin=BitConverter.ToInt64(read(world+offset,8));end=BitConverter.ToInt64(read(world+offset+8,8));}
  catch(Exception e){return new(null,"list header unreadable: "+e.Message,0,0,null);}
  if(begin==0&&end==0)return new(new(),null,0,0,null);   // empty list: known, nobody nearby
  if(begin<0x10000||begin>0x7FFFFFFFFFFF||end<begin||(end-begin)%Stride!=0)return new(null,"list bounds",0,0,null);
  var n=(int)Math.Min((end-begin)/Stride,int.MaxValue);if(n>MaxEntries)return new(null,"list too long: "+n,n,0,null);
  var bytes=new byte[n*Stride];
  try{for(int o=0;o<bytes.Length;o+=4096)read(begin+o,Math.Min(4096,bytes.Length-o)).CopyTo(bytes,o);}
  catch(Exception e){return new(null,"list entries unreadable: "+e.Message,n,0,null);}
  // Diagnostic only: share of adjacent finite keys in ascending order (never used to accept or reject the list).
  int ordered=0,pairs=0,negative=0,nonFinite=0;float? last=null,keyMin=null,keyMax=null;
  for(int i=0;i<n;i++){
   var ch=BitConverter.ToInt64(bytes,i*Stride);if(ch<0x10000||ch>0x7FFFFFFFFFFF)continue;
   var d=BitConverter.ToSingle(bytes,i*Stride+8);if(!float.IsFinite(d)){nonFinite++;continue;}
   if(d<0)negative++;keyMin=keyMin is float a0?Math.Min(a0,d):d;keyMax=keyMax is float b0?Math.Max(b0,d):d;
   if(last is float l){pairs++;if(d>=l)ordered++;}last=d;
  }
  double? sorted=pairs>0?(double)ordered/pairs:null;var keys=new KeyStats(keyMin,keyMax,negative,nonFinite);
  var actors=new List<AutoActor>();var seen=new HashSet<long>();int checkedEntries=0,valid=0,pointerAtEight=0,candidates=0;
  for(int i=0;i<n;i++){
   var ch=BitConverter.ToInt64(bytes,i*Stride);if(ch<0x10000||ch>0x7FFFFFFFFFFF||!seen.Add(ch))continue;
   var sampled=checkedEntries<LayoutSample;
   if(sampled){checkedEntries++;if(PointerLike(BitConverter.ToInt64(bytes,i*Stride+8)))pointerAtEight++;}
   try{
    var modules=Ptr(read,ch+0x190);var data=Ptr(read,modules);if(Ptr(read,data+8)!=ch)continue;
    if(sampled)valid++;
    if(friendly.Contains(ch))continue;
    var tag=read(ch+0x60,13);var npc=BitConverter.ToInt32(tag,0);var model=BitConverter.ToInt32(tag,4);var team=tag[12];
    if(model==TorrentModel||NonCombatTeams.Contains(team))continue;
    var hpmax=read(data+0x138,8);var hp=BitConverter.ToInt32(hpmax,0);var max=BitConverter.ToInt32(hpmax,4);
    if(hp<0||max<=0||hp>max||max>10000000)continue;
    candidates++;
    actors.Add(new(ch.ToString("X")+":"+Convert.ToHexString(read(ch+8,8)),npc,hp,max));
   }catch{ /* An unreadable actor is absent this sample, never inferred dead. */ }
  }
  // Most entries of a genuine actor list are live ChrIns (module owner points back). Far fewer => wrong layout.
  if(checkedEntries>=4&&valid*2<checkedEntries)return new(null,$"list entries are not characters ({valid}/{checkedEntries})",n,0,sorted,keys);
  // The +8 qword of most entries is a pointer => this is an 8-byte ChrIns* list read with a 16-byte stride. A genuine
  // entry never has one there ({f32 key, u32 state 0/1}), so this applies to short lists too.
  if(pointerAtEight>0&&pointerAtEight*2>=checkedEntries)return new(null,$"list holds 8-byte pointers, wrong layout ({pointerAtEight}/{checkedEntries})",n,0,sorted,keys);
  try{if(BitConverter.ToInt64(read(world+offset,8))!=begin||BitConverter.ToInt64(read(world+offset+8,8))!=end)return new(null,"list changed during read",n,0,sorted,keys);}
  catch(Exception e){return new(null,"list header unreadable: "+e.Message,n,0,sorted,keys);}
  return new(actors,null,n,candidates,sorted,keys);
 }

 // ---- tests on synthetic memory (no game access) ----
 sealed class FakeMemory {
  readonly Dictionary<long,byte> bytes=new();public int Reads;public Action<long>? OnRead;
  public void Put(long a,byte[] b){for(int i=0;i<b.Length;i++)bytes[a+i]=b[i];}
  public void Q(long a,long v)=>Put(a,BitConverter.GetBytes(v));
  public void I(long a,int v)=>Put(a,BitConverter.GetBytes(v));
  public void F(long a,float v)=>Put(a,BitConverter.GetBytes(v));
  public byte[] Read(long a,int n){Reads++;OnRead?.Invoke(a);var r=new byte[n];for(int i=0;i<n;i++){if(!bytes.TryGetValue(a+i,out var v))throw new Exception("unmapped "+(a+i).ToString("X"));r[i]=v;}return r;}
 }
 // Heap-like addresses as observed for real ChrIns (e.g. 0x7FF4B32DE320). ActorsLow puts the low dword's top bit clear,
 // so a misread pointer is a tiny POSITIVE float: the structural +8 guard must still reject it.
 const long World=0x7FF4A0000000,Actors=0x7FF4B3200000,ActorsLow=0x7FF433200000,ListBuf=0x7FF4C0000000,Decoy=0x7FF4D0000000;
 static long Chr(FakeMemory m,int i,int npc,int hp,int max,int team=7,int model=3000,bool owner=true,long @base=Actors){
  long ch=@base+i*0x1000,modules=ch+0x800,data=ch+0x900;
  m.Q(ch+8,0x0C03000010A00000L+i);m.I(ch+0x60,npc);m.I(ch+0x64,model);m.I(ch+0x68,5);m.Put(ch+0x6c,new[]{(byte)team});
  m.Q(ch+0x190,modules);m.Q(modules,data);m.Q(data+8,owner?ch:ch+0x10);m.I(data+0x138,hp);m.I(data+0x13c,max);return ch;
 }
 static void List(FakeMemory m,long offset,long buffer,(long ch,float d)[] entries,int state=1){
  for(int i=0;i<entries.Length;i++){m.Q(buffer+i*16,entries[i].ch);m.F(buffer+i*16+8,entries[i].d);m.I(buffer+i*16+12,state);}
  m.Q(World+offset,buffer);m.Q(World+offset+8,buffer+entries.Length*16);
 }
 public static int Tests(){
  int passed=0;void Check(bool ok,string what){if(!ok)throw new Exception("ActorList: "+what);passed++;}
  var friendly=new HashSet<long>();
  // 1. Per-build 16-byte list is read; an 8-byte decoy list at the old locator's favourite (0x1f1c8) is ignored.
  var m=new FakeMemory();var a=Chr(m,1,43000320,500,800);var b=Chr(m,2,43001120,0,900);var p=Chr(m,3,0,1000,1000,team:1);
  List(m,0x1f1e8,ListBuf,new[]{(a,3.5f),(b,7.25f),(p,9f)});
  m.Q(Decoy,p);m.Q(Decoy+8,a);m.Q(Decoy+16,b);m.Q(World+0x1f1c8,Decoy);m.Q(World+0x1f1d0,Decoy+24);
  var r=Read(m.Read,World,0x1f1e8,friendly);
  Check(r.actors!=null&&r.error==null&&r.entries==3,"valid list rejected: "+r.error);
  Check(r.actors!.Count==2&&r.actors.Any(x=>x.npc==43000320&&x.hp==500)&&r.actors.Any(x=>x.npc==43001120&&x.hp==0),"actors/hp not read");
  Check(r.actors.All(x=>x.identity.Contains(':')&&x.identity.Length>17),"identity lost ChrIns address or handle");
  Check(r.sorted==1.0,"sortedness not measured");
  // 2. The 8-byte list read as a 16-byte list (odd size) must be unknown, not an empty list.
  var odd=Read(m.Read,World,0x1f1c8,friendly);Check(odd.actors==null&&odd.error=="list bounds","odd 8-byte list accepted");
  // 3. Even-sized 8-byte list misread at stride 16: the +8 qword is a pointer -> rejected as wrong layout.
  m.Q(Decoy+24,a);m.Q(World+0x1f1d0,Decoy+32);var even=Read(m.Read,World,0x1f1c8,friendly);
  Check(even.actors==null&&even.error!.StartsWith("list holds 8-byte pointers"),"misread 8-byte list accepted: "+even.error);
  // 4. Friendly, Torrent and non-combat teams are filtered; a broken owner pointer is absent, not dead.
  var t=Chr(m,4,80000000,100,100,model:8000);var s=Chr(m,5,100000010,15000,15000);var n=Chr(m,6,1,10,10,team:6);var x=Chr(m,7,43000320,10,10,owner:false);
  List(m,0x1f1e8,ListBuf,new[]{(a,1f),(t,2f),(s,3f),(n,4f),(x,5f)});
  r=Read(m.Read,World,0x1f1e8,new HashSet<long>{s});
  Check(r.actors!=null&&r.actors.Count==1&&r.actors[0].npc==43000320,"filters failed");
  // 5. Empty list (begin=end=0) is a known empty sample.
  m.Q(World+0x1f1e8,0);m.Q(World+0x1f1f0,0);r=Read(m.Read,World,0x1f1e8,friendly);Check(r.actors is {Count:0}&&r.error==null,"empty list not known-empty");
  // 6. The list growing while it is read => unknown for this sample (no exception, no partial list).
  List(m,0x1f1e8,ListBuf,new[]{(a,1f),(b,2f)});var flips=0;
  m.OnRead=addr=>{if(addr==Actors+2*0x1000+0x190&&flips++==0)m.Q(World+0x1f1f0,ListBuf+48);};
  r=Read(m.Read,World,0x1f1e8,friendly);m.OnRead=null;Check(r.actors==null&&r.error=="list changed during read","list change not detected");
  // 7. Unreadable list header => unknown with reason.
  r=Read(m.Read,World,0x1f000,friendly);Check(r.actors==null&&r.error!.StartsWith("list header unreadable"),"unreadable header not reported");
  // 8. A list of non-characters (owner check fails for most entries) => unknown.
  var junk=new List<(long,float)>();for(int i=0;i<8;i++)junk.Add((Chr(m,20+i,1,1,1,owner:false),i));List(m,0x1f1e8,ListBuf,junk.ToArray());
  r=Read(m.Read,World,0x1f1e8,friendly);Check(r.actors==null&&r.error!.StartsWith("list entries are not characters"),"non-character list accepted");
  // 9. Over-long list is refused before reading entries.
  m.Q(World+0x1f1e8,ListBuf);m.Q(World+0x1f1f0,ListBuf+16L*(MaxEntries+1));var before=m.Reads;r=Read(m.Read,World,0x1f1e8,friendly);
  Check(r.actors==null&&r.error!.StartsWith("list too long")&&m.Reads-before==2,"oversized list read");
  // 10. An empty slot (null character, garbage key) does not invalidate the rest of the list.
  List(m,0x1f1e8,ListBuf,new[]{(a,1f),(0L,float.NaN),(b,2f)});r=Read(m.Read,World,0x1f1e8,friendly);
  Check(r.actors!=null&&r.actors.Count==2&&r.sorted==1.0,"empty slot invalidated the list: "+r.error);
  // 11. (checker) Negative, huge and non-finite sort keys are legitimate on 2.7.2.0 (activation priority plus
  //     WorldChrManDbg modifiers): the list must still be read, the dying enemy included.
  var c2=Chr(m,8,43120020,0,700);
  List(m,0x1f1e8,ListBuf,new[]{(a,-12.5f),(b,-0.25f),(c2,float.PositiveInfinity),(x,3e9f)});r=Read(m.Read,World,0x1f1e8,friendly);
  Check(r.actors!=null&&r.error==null&&r.actors.Any(e=>e.npc==43120020&&e.hp==0)&&r.actors.Any(e=>e.npc==43001120),"legitimate negative/huge/inf keys rejected the list: "+r.error);
  Check(r.keys is {negative:2,nonFinite:1,min:-12.5f,max:3e9f},"key diagnostics wrong: "+r.keys);
  List(m,0x1f1e8,ListBuf,new[]{(a,float.NaN),(b,-1f)},state:0);r=Read(m.Read,World,0x1f1e8,friendly);
  Check(r.actors is {Count:2},"NaN key or state 0 rejected the list: "+r.error);
  // 12. (checker) 8-byte misread whose pointers have the low dword's top bit CLEAR (key reads as a tiny positive
  //     float, which a float-range check accepts): the structural guard must still reject it.
  var l1=Chr(m,1,43000320,500,800,@base:ActorsLow);var l2=Chr(m,2,43001120,0,900,@base:ActorsLow);var l3=Chr(m,3,43000320,400,800,@base:ActorsLow);var l4=Chr(m,4,43001120,300,900,@base:ActorsLow);
  m.Q(Decoy,l1);m.Q(Decoy+8,l2);m.Q(Decoy+16,l3);m.Q(Decoy+24,l4);m.Q(Decoy+32,l1+0x10000);m.Q(Decoy+40,l2+0x10000);m.Q(Decoy+48,l3+0x10000);m.Q(Decoy+56,l4+0x10000);
  m.Q(World+0x1f1c8,Decoy);m.Q(World+0x1f1d0,Decoy+64);
  for(int i=0;i<4;i++){var word=BitConverter.ToInt64(m.Read(Decoy+i*16+8,8));Check(BitConverter.ToSingle(BitConverter.GetBytes(word),0)>0,"fixture: low-dword pointer is not a positive float");}
  Chr(m,0x11,43000320,500,800,@base:ActorsLow);Chr(m,0x12,43001120,10,900,@base:ActorsLow);Chr(m,0x13,43000320,400,800,@base:ActorsLow);Chr(m,0x14,43001120,300,900,@base:ActorsLow);
  r=Read(m.Read,World,0x1f1c8,friendly);
  Check(r.actors==null&&r.error!.StartsWith("list holds 8-byte pointers"),"positive-float 8-byte misread accepted: "+r.error);
  // 13. (2026-11-28) SummonBuddy ChrSet capacity can exceed 256 (observed 520 = 0x208 on 2.7.2.0); chunked read must
  //     cover all slots up to Game.MaxSummonEntries, accept empty (n=0), and still reject out-of-range capacities.
  const long SummonMgr=0x7FF4A1000000,SummonSet=0x7FF4A2000000,SummonBuf=0x7FF4A3000000;
  m.Q(World+Game.SummonBuddyManager,SummonMgr);m.Q(SummonMgr+0x30,SummonSet);
  m.I(SummonSet+0x10,520);m.Q(SummonSet+0x18,SummonBuf);
  m.Put(SummonBuf,new byte[520*16]);
  m.Q(SummonBuf,s);m.Q(SummonBuf+519*16,t);
  var f520=Game.ReadFriendly(m.Read,World,p);
  Check(f520.Count==3&&f520.Contains(p)&&f520.Contains(s)&&f520.Contains(t),"520-slot summon set not read cleanly");
  m.I(SummonSet+0x10,0);m.Q(SummonSet+0x18,0);
  var f0=Game.ReadFriendly(m.Read,World,p);
  Check(f0.Count==1&&f0.Contains(p),"empty summon set failed");
  m.I(SummonSet+0x10,Game.MaxSummonEntries+1);
  bool badCap=false;try{Game.ReadFriendly(m.Read,World,p);}catch(Exception ex){badCap=ex.Message.StartsWith("summon set bounds:");}
  Check(badCap,"oversized summon set capacity accepted");
  return passed;
 }
}
