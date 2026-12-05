using System.Text.Json;
namespace EldenSaveHotkeys;
// Kill detection source for bosses / unique enemies that DO have a defeat event flag (Claude 2026-10-28).
// Reader: same bounded, read-only flag-tree walk as the HUD (outputs/elden-guide-lab/memory/EventFlags.cs, SoulSplitter
// layout); unknown or missing storage returns null, never an invented false. Manager global = CSFD4VirtualMemoryFlag:
// 2.7.1.0 0x3d6c4b8 (practice-tool BASE_ADDRESSES_2_07_1.csfd4_virtual_memory_flag), 2.7.2.0 0x3d6f4d8 (HUD pattern
// "48 8B 3D ? ? ? ? 48 85 FF ? ? 32 C0 E9" resolved once and uniquely in the installed exe; = 2.7.1.0 + 0x3020).
// Catalog: data/kill-flags.json, generated from the guide's own boss-goal detectors (library.json bossGoal plan targets
// and detection-catalog boss/bosses). A false->true transition is only an autosave trigger, never a completion claim.
static class KillFlags {
 public const int MaxBatch=1024;
 public sealed record Entry(uint id,string name);
 public sealed class Catalog {
  public readonly uint[] Ids;public readonly Dictionary<uint,string> Names;
  public Catalog(IEnumerable<Entry> entries){var list=entries.GroupBy(e=>e.id).Select(g=>g.First()).Take(MaxBatch).ToList();Ids=list.Select(e=>e.id).ToArray();Names=list.ToDictionary(e=>e.id,e=>e.name);}
  public static Catalog? Load(string path){
   try{
    if(!File.Exists(path))return null;using var doc=JsonDocument.Parse(File.ReadAllText(path));
    var rows=new List<Entry>();
    foreach(var f in doc.RootElement.GetProperty("flags").EnumerateArray()){
     var id=f.GetProperty("id").GetUInt32();if(id==0)continue;
     var name=f.TryGetProperty("name",out var n)&&n.ValueKind==JsonValueKind.String?n.GetString()!:"头目标记 "+id;rows.Add(new(id,name));
    }
    return rows.Count==0?null:new Catalog(rows);
   }catch{return null;}
  }
 }
 public static Dictionary<uint,bool?> ReadMany(Func<long,int,byte[]> read,long manager,uint[] ids){
  if(ids.Length>MaxBatch)throw new Exception("Flag batch exceeds bound: "+ids.Length+" / "+MaxBatch);
  var result=new Dictionary<uint,bool?>();var cache=new Dictionary<(long,int),byte[]>();
  var headerBytes=read(manager+0x38,8);var header=BitConverter.ToInt64(headerBytes);var root=read(header+8,8);
  byte[] Cached(long address,int count){var key=(address,count);if(!cache.TryGetValue(key,out var bytes)){bytes=read(address,count);cache[key]=bytes;}return bytes;}
  foreach(var id in ids)result[id]=Read(Cached,manager,id);
  if(!read(manager+0x38,8).SequenceEqual(headerBytes)||!read(header+8,8).SequenceEqual(root))foreach(var id in ids)result[id]=null;
  return result;
 }
 public static bool? Read(Func<long,int,byte[]> read,long manager,uint id){
  try{
   long P(long a){var p=BitConverter.ToInt64(read(a,8));if(p<0x10000||p>0x00007FFFFFFFFFFF)throw new Exception("Invalid flag pointer");return p;}
   uint U(long a)=>BitConverter.ToUInt32(read(a,4));
   var divisor=U(manager+0x1c);if(divisor==0||divisor>100000)return null;
   var category=id/divisor;var bit=id%divisor;var header=P(manager+0x38);var node=P(header+8);var visited=new HashSet<long>();
   for(var depth=0;depth<64;depth++){
    if(!visited.Add(node)||read(node+0x19,1)[0]!=0)return null;
    var key=U(node+0x20);
    if(key!=category){node=P(node+(category<key?0:0x10));continue;}
    var mode=U(node+0x28);long block;
    if(mode==1){var stride=U(manager+0x20);var index=U(node+0x30);if(stride==0||stride>100000||index>1000000)return null;block=checked(P(manager+0x28)+(long)stride*index);}
    else if(mode==2)block=P(node+0x30);
    else return null;
    var result=(read(block+(bit>>3),1)[0]&(1<<(7-(int)(bit&7))))!=0;
    if(P(manager+0x38)!=header)return null;
    return result;
   }
   return null;
  }catch{return null;}
 }
 // Tests copied from the HUD reader (same fixture) plus catalog loading.
 public static int Tests(){
  int passed=0;void Check(bool ok,string what){if(!ok)throw new Exception("KillFlags: "+what);passed++;}
  var memory=new Dictionary<long,byte>();
  void Put(long a,byte[] bytes){for(int i=0;i<bytes.Length;i++)memory[a+i]=bytes[i];}
  byte[] R(long a,int count){var b=new byte[count];for(int i=0;i<count;i++)b[i]=memory[a+i];return b;}
  const long manager=0x10000,header=0x20000,node=0x30000,block=0x40000;
  Put(manager+0x1c,BitConverter.GetBytes(1000u));Put(manager+0x20,BitConverter.GetBytes(125u));Put(manager+0x28,BitConverter.GetBytes(block));Put(manager+0x38,BitConverter.GetBytes(header));Put(header+8,BitConverter.GetBytes(node));Put(node+0x19,new byte[]{0});Put(node+0x20,BitConverter.GetBytes(73u));Put(node+0x28,BitConverter.GetBytes(1u));Put(node+0x30,BitConverter.GetBytes(0u));Put(block,new byte[125]);Put(block+1,new byte[]{0x10});
  Check(Read(R,manager,73011)==true,"MSB bit order");
  Check(Read(R,manager,73010)==false,"false bit");
  var batch=ReadMany(R,manager,new uint[]{73011,73010,99000});
  Check(batch[73011]==true&&batch[73010]==false&&batch[99000]==null,"batch / missing category is unknown");
  Put(node+0x28,BitConverter.GetBytes(2u));Put(node+0x30,BitConverter.GetBytes(block));Check(Read(R,manager,73011)==true,"direct storage");
  Put(node+0x19,new byte[]{1});Check(Read(R,manager,73011)==null,"missing node is unknown");
  Put(manager+0x1c,BitConverter.GetBytes(0u));Check(Read(R,manager,73011)==null,"uninitialised manager is unknown");
  bool rejected=false;try{ReadMany((_,_)=>throw new Exception("touched"),manager,new uint[MaxBatch+1]);}catch(Exception e){rejected=e.Message.StartsWith("Flag batch exceeds bound:");}Check(rejected,"oversized batch read");
  var dir=Path.Combine(Path.GetTempPath(),"elden-killflags-test-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(dir);
  try{
   var file=Path.Combine(dir,"kill-flags.json");
   File.WriteAllText(file,"{\"schema\":1,\"flags\":[{\"id\":12090800,\"name\":\"祖灵之王\"},{\"id\":12090800,\"name\":\"dup\"},{\"id\":31030800}]}");
   var c=Catalog.Load(file);Check(c!=null&&c.Ids.Length==2&&c.Names[12090800]=="祖灵之王"&&c.Names[31030800]=="头目标记 31030800","catalog load/dedupe/default name");
   File.WriteAllText(file,"not json");Check(Catalog.Load(file)==null,"corrupt catalog must be off, not empty-but-on");
   Check(Catalog.Load(Path.Combine(dir,"missing.json"))==null,"missing catalog must be off");
  }finally{Directory.Delete(dir,true);}
  return passed;
 }
}
