using System.Text;
using System.Text.Json;

// Bounded read-only subset of MapForGoblins' CSWorldGeomMan pass, for immediate
// pickup changes before the persistent GEOF snapshot catches up. Absence is NEVER
// treated as collection. Every cached pointer is rechecked against its vector slot.
sealed class LiveGeometry {
 // Large dungeon maps exceed 10,000 loaded assets (Deeproot: 11,141).
 // Still bound the pointer snapshot to 400 KiB and reject malformed vectors.
 internal static bool ValidVector(long begin,long end)=>begin>=0x10000&&end>=begin&&(end-begin)%8==0&&(end-begin)/8<=50000;
 sealed record Node(string id,string map,string part,int instance);
 sealed record Cached(long Slot,long Instance,long Part);
 readonly Dictionary<string,Node> nodes;readonly Dictionary<string,Cached> cache=new();
 readonly bool diagnostics;
 public List<object> Details{get;}=new();
 void Detail(Reader r,string id,long part,byte[] flags){if(!diagnostics)return;var p=r.Read(part+0x20,12);Details.Add(new{id,position=new[]{BitConverter.ToSingle(p,0),BitConverter.ToSingle(p,4),BitConverter.ToSingle(p,8)},aliveBits=flags[0],pickupBits=flags[8]});}
 public LiveGeometry(string path,bool diagnostics=false){this.diagnostics=diagnostics;nodes=(JsonSerializer.Deserialize<Node[]>(File.ReadAllText(path))??Array.Empty<Node>()).ToDictionary(n=>n.id);}
 // +0x26B bit4 is immediate and resets on map reload. A positively matched,
 // initialized gathering instance also carries its persistent alive bit at
 // +0x263 bit1. Do not confuse a missing/uninitialized object with collection.
 public static bool? Collected(byte alive,byte pickup){if((pickup&0x10)!=0)return true;if((alive&0x7c)!=0x7c)return null;return (alive&0x02)==0;}
 public static void Tests(){if(Collected(0x7c,6)!=true||Collected(0x7e,6)!=false||Collected(0x7d,6)!=true||Collected(0x7f,6)!=false||Collected(0x7f,0x16)!=true||Collected(0,0)!=null||Collected(1,0)!=null)throw new Exception("Geometry reload/alive-state decoding failed");if(!ValidVector(0x10000,0x10000+11141*8)||!ValidVector(0x10000,0x10000+50000*8)||ValidVector(0x10000,0x10000+50001*8)||ValidVector(0x10000,0x10001)||ValidVector(0x10000,0xffff)||ValidVector(0,8))throw new Exception("Geometry vector bounds failed");Console.WriteLine("13 geometry alive-state and vector bounds tests passed");}
 static uint Tile(string map){var p=map[1..].Split('_').Select(uint.Parse).ToArray();if(p.Length!=4||p.Any(n=>n>255))throw new Exception("Invalid geometry map");return p[0]<<24|p[1]<<16|p[2]<<8|p[3];}
 static long P(Reader r,long at)=>BitConverter.ToInt64(r.Read(at,8));
 public Dictionary<string,bool> Observe(Reader r,long global,IEnumerable<string> requested){
  Details.Clear();var result=new Dictionary<string,bool>();var wanted=requested.Distinct().ToArray();
  if(wanted.Any(id=>!nodes.ContainsKey(id)))throw new Exception("Missing live geometry catalog identities: "+string.Join(',',wanted.Where(id=>!nodes.ContainsKey(id))));
  var manager=r.Pointer(global);var head=r.Pointer(manager+0x20);var size=BitConverter.ToUInt64(r.Read(manager+0x28,8));if(size>1000)throw new Exception("Geometry live map count invalid");
  foreach(var group in wanted.GroupBy(id=>nodes[id].map)){
   var key=Tile(group.Key);var cursor=P(r,head+8);long block=0;var seen=new HashSet<long>();
   for(var j=0;j<64&&cursor>=0x10000&&cursor!=head&&seen.Add(cursor);j++){
    var n=r.Read(cursor,0x30);if(n[0x19]!=0)break;var found=BitConverter.ToUInt32(n,0x20);
    if(found==key){block=BitConverter.ToInt64(n,0x28);break;}
    cursor=BitConverter.ToInt64(n,key<found?0:16);
   }
   if(block<0x10000){foreach(var id in group)cache.Remove(id);continue;}
   var begin=P(r,block+0x290);var end=P(r,block+0x298);if(!ValidVector(begin,end))throw new Exception("Geometry live asset vector invalid or exceeds 50000 entries");
   var unknown=new HashSet<string>();
   foreach(var id in group){
    if(cache.TryGetValue(id,out var c)){
     try{if(c.Slot>=begin&&c.Slot<end&&P(r,c.Slot)==c.Instance&&P(r,c.Instance+0x48)==c.Part&&r.Int(c.Part+8)==nodes[id].instance){var flags=r.Read(c.Instance+0x263,9);Detail(r,id,c.Part,flags);if(Collected(flags[0],flags[8]) is bool value)result[id]=value;continue;}}catch{}
     cache.Remove(id);
    }unknown.Add(id);
   }
   if(unknown.Count==0)continue;
   var pointers=end==begin?Array.Empty<byte>():r.Read(begin,checked((int)(end-begin)));
   var names=unknown.ToDictionary(id=>nodes[id].part,id=>id);
   for(var i=0;i<pointers.Length/8&&names.Count>0;i++){
    var instance=BitConverter.ToInt64(pointers,i*8);if(instance<0x10000)continue;
    try{
     var part=P(r,instance+0x48);if(part<0x10000)continue;var data=r.Read(part,0x2c);var namePointer=BitConverter.ToInt64(data,0);if(namePointer<0x10000)continue;
     var name=Encoding.Unicode.GetString(r.Read(namePointer,126)).Split('\0')[0];if(!names.TryGetValue(name,out var id)||BitConverter.ToInt32(data,8)!=nodes[id].instance)continue;
     var flags=r.Read(instance+0x263,9);Detail(r,id,part,flags);cache[id]=new(begin+i*8,instance,part);if(Collected(flags[0],flags[8]) is bool value)result[id]=value;names.Remove(name);
    }catch{/* Unloaded/lazy objects stay unknown, never become collected. */}
   }
   if(P(r,block+0x290)!=begin||P(r,block+0x298)!=end){foreach(var id in group){result.Remove(id);cache.Remove(id);}}
  }
  if(r.Pointer(global)!=manager)throw new Exception("Live geometry changed during capture");
  foreach(var id in cache.Keys.Where(id=>!wanted.Contains(id)).ToArray())cache.Remove(id);
  return result;
 }
}
