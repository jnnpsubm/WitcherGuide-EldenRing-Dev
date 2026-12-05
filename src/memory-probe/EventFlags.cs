// Bounded, read-only interpretation of the flag manager's category tree.
// Layout reference: SoulSplitter EldenRing.cs ReadEventFlag + documented disassembly.
// Unknown/missing storage returns null, never an invented false value.
internal static class EventFlags {
  internal const int MaxBatch=DetectionLimits.MaxBatch;
 public static Dictionary<uint,bool?> ReadMany(Func<long,int,byte[]> read,long manager,uint[] ids){
  if(ids.Length>MaxBatch)throw new Exception("Flag batch exceeds bound: "+ids.Length+" / "+MaxBatch);
  var result=new Dictionary<uint,bool?>();var cache=new Dictionary<(long,int),byte[]>();
  var headerBytes=read(manager+0x38,8);var header=BitConverter.ToInt64(headerBytes);var root=read(header+8,8);
  byte[] Cached(long address,int count){var key=(address,count);if(!cache.TryGetValue(key,out var bytes)){bytes=read(address,count);cache[key]=bytes;}return bytes;}
  foreach(var id in ids)result[id]=Read(Cached,manager,id);
  if(!read(manager+0x38,8).SequenceEqual(headerBytes)||!read(header+8,8).SequenceEqual(root))foreach(var id in ids)result[id]=null;
  return result;
 }
 public static object Capture(Func<long,int,byte[]> read,long manager){
  uint U(long a)=>BitConverter.ToUInt32(read(a,4));
  long P(long a){var p=BitConverter.ToInt64(read(a,8));if(p<0x10000||p>0x00007FFFFFFFFFFF)throw new Exception("Invalid event pointer");return p;}
  var divisor=U(manager+0x1c);if(divisor==0||divisor>100000)throw new Exception("Uninitialized event manager");
  var bytesPerGroup=checked((int)((divisor+7)/8));var header=P(manager+0x38);var root=P(header+8);
  var stack=new Stack<long>();stack.Push(root);var seen=new HashSet<long>();var groups=new SortedDictionary<uint,string>();int failed=0,total=0;bool capped=false;
  while(stack.Count>0){
   var node=stack.Pop();if(seen.Count>=32768||total+bytesPerGroup>8*1024*1024){capped=true;break;}
   if(!seen.Add(node))continue;
   try{
    var data=read(node,0x38);if(data[0x19]!=0)continue;
    long left=BitConverter.ToInt64(data,0),right=BitConverter.ToInt64(data,0x10);if(left>=0x10000)stack.Push(left);if(right>=0x10000)stack.Push(right);
    var category=BitConverter.ToUInt32(data,0x20);var mode=BitConverter.ToUInt32(data,0x28);long block;
    if(mode==1){var stride=U(manager+0x20);var index=BitConverter.ToUInt32(data,0x30);if(stride<bytesPerGroup||stride>100000||index>1000000){failed++;continue;}block=checked(P(manager+0x28)+(long)stride*index);}
    else if(mode==2)block=BitConverter.ToInt64(data,0x30);
    else {failed++;continue;}
    var bytes=read(block,bytesPerGroup);if(groups.ContainsKey(category)){failed++;continue;}groups[category]=Convert.ToBase64String(bytes);total+=bytes.Length;
   }catch{failed++;}
  }
  var stable=P(manager+0x38)==header&&P(header+8)==root&&U(manager+0x1c)==divisor;
  return new {schema=1,at=DateTimeOffset.UtcNow,divisor,groups,groupCount=groups.Count,bytesRead=total,unreadableGroups=failed,complete=!capped&&failed==0&&stable,structuralConsistency=stable,atomic=false,limitReached=capped,scope="allocated_event_flag_groups_only"};
 }
 public static bool? Read(Func<long,int,byte[]> read,long manager,uint id) {
  try {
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
 public static void Tests(){
  var memory=new Dictionary<long,byte>();
  void Put(long a,byte[] bytes){for(int i=0;i<bytes.Length;i++)memory[a+i]=bytes[i];}
  byte[] Read(long a,int count){var b=new byte[count];for(int i=0;i<count;i++)b[i]=memory[a+i];return b;}
  const long manager=0x10000,header=0x20000,node=0x30000,block=0x40000;
  Put(manager+0x1c,BitConverter.GetBytes(1000u));Put(manager+0x20,BitConverter.GetBytes(125u));Put(manager+0x28,BitConverter.GetBytes(block));Put(manager+0x38,BitConverter.GetBytes(header));Put(header+8,BitConverter.GetBytes(node));Put(node+0x19,new byte[]{0});Put(node+0x20,BitConverter.GetBytes(73u));Put(node+0x28,BitConverter.GetBytes(1u));Put(node+0x30,BitConverter.GetBytes(0u));Put(block+1,new byte[]{0x10});
  if(EventFlags.Read(Read,manager,73011)!=true)throw new Exception("Flag MSB index test");
  if(EventFlags.Read(Read,manager,73010)!=false)throw new Exception("False bit test");
  Put(block,new byte[125]);Put(block+1,new byte[]{0x10});
  var batch=ReadMany(Read,manager,Enumerable.Range(73000,517).Select(x=>(uint)x).ToArray());
  if(batch.Count!=517||batch[73011]!=true||batch[73010]!=false)throw new Exception("Expanded batch read regression");
  Put(node+0x28,BitConverter.GetBytes(2u));Put(node+0x30,BitConverter.GetBytes(block));if(EventFlags.Read(Read,manager,73011)!=true)throw new Exception("Direct storage test");
  Put(node+0x19,new byte[]{1});if(EventFlags.Read(Read,manager,73011)!=null)throw new Exception("Missing flag test");
  Put(manager+0x1c,BitConverter.GetBytes(0u));if(EventFlags.Read(Read,manager,73011)!=null)throw new Exception("Uninitialized flag test");
  var full=ReadMany(Read,manager,Enumerable.Range(73000,MaxBatch).Select(x=>(uint)x).ToArray());if(full.Count!=MaxBatch||full.Values.Any(v=>v!=null))throw new Exception("Bounded full-size unknown read failed");
  bool rejected=false;try{ReadMany((_,_)=>throw new Exception("Oversized batch touched memory"),manager,new uint[MaxBatch+1]);}catch(Exception e){rejected=e.Message.StartsWith("Flag batch exceeds bound:");}if(!rejected)throw new Exception("Oversized batch was not rejected before reading");
  Console.WriteLine("7 flag reader tests passed");
 }
}
