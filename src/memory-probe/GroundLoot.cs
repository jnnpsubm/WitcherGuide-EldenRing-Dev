using System.Diagnostics;
using System.Text.Json;

// Read-only MapItemManImpl lists, fingerprinted against the installed executable.
// 55AB60 copies the resolved item record to node+20. 562B10 dispatches native
// types: 1 -> list20 (temporary), 2 -> list40 (ChrIns loot), 3 -> list30 (MSB
// treasure), 4 -> list50 (asset loot), 5 -> list60 (not a ground marker here).
// 55CE/5600D7 resolve type2's owner through WorldChrMan before attaching its loot
// effect. These are resolved drops, not NPC spawn positions or possible drops.
// Evidence: work/oct14-drop-re/*.txt and fingerprinted read-only nodes.json.
sealed class GroundLoot {
 internal const string Build="1A3547101327F65D0C76DA2F9190AC0AA66871EA42BAE2AECC61E11A8B597891";
 internal const long GlobalRva=0x3d6bac0;
 internal const int Limit=64;
 public sealed record Item(uint id,uint quantity);
 public sealed record Entry(string id,string source,string map,float[] position,string flag,Item[] items);
 public sealed record Snapshot(bool known,string state,Entry[] entries,int candidates,int visited,double readMs);
 public Snapshot Read(Reader reader,long image,string hash,string map,float[] position){
  if(!KnownBuilds.Has(hash))return new(false,"unsupported_build",Array.Empty<Entry>(),0,0,0);
  var captured=Stopwatch.GetTimestamp();
  try{return Capture(reader.Read,image+KnownBuilds.Rva(hash,GlobalRva,0x3d6eae0),map,position);}
  catch(Exception e){return new(false,e.Message,Array.Empty<Entry>(),0,0,Stopwatch.GetElapsedTime(captured).TotalMilliseconds);}
 }
 internal static string Source(int type)=>type switch{2=>"enemy_drop",3=>"fixed",4=>"asset_drop",_=>"unknown_drop"};
 internal static bool ValidMap(string map)=>System.Text.RegularExpressions.Regex.IsMatch(map,@"^m\d{2}_\d{2}_\d{2}_\d{2}$")&&int.Parse(map.AsSpan(1,2)) is >=10 and <=61;
 internal static float[]? Rebase(string map,float[] p,string current){
  if(!ValidMap(map)||!ValidMap(current)||p.Length!=3||p.Any(x=>!float.IsFinite(x)||Math.Abs(x)>50000))return null;
  if(map==current)return p;
  if(map[..3]!=current[..3]||map[..3] is not ("m60" or "m61"))return null;
  var a=map[1..].Split('_').Select(int.Parse).ToArray();var b=current[1..].Split('_').Select(int.Parse).ToArray();if(a[3]>2||b[3]>2)return null;
  return new[]{p[0]+(a[1]+.5f)*(1<<a[3])*256-(b[1]+.5f)*(1<<b[3])*256,p[1],p[2]+(a[2]+.5f)*(1<<a[3])*256-(b[2]+.5f)*(1<<b[3])*256};
 }
 internal static Snapshot Capture(Func<long,int,byte[]> read,long slot,string map,float[] position){
  var clock=Stopwatch.StartNew();long Ptr(long p){var n=BitConverter.ToInt64(read(p,8));if(n!=0&&(n<0x10000||n>0x00007FFFFFFFFFFF))throw new Exception("ground_loot_invalid_pointer");return n;}
  var root=Ptr(slot);if(root==0)throw new Exception("ground_loot_not_loaded");var header=read(root,0x70);var rows=new List<Entry>();var checks=new List<(long at,uint identity,int count)>();var visited=new HashSet<long>();
  foreach(var (offset,type) in new[]{(0x20,1),(0x30,3),(0x40,2),(0x50,4)}){
   var node=BitConverter.ToInt64(header,offset);long prior=0;
   while(node!=0){
    if(node<0x10000||node>0x00007FFFFFFFFFFF||!visited.Add(node))throw new Exception("ground_loot_list_changed");
    if(visited.Count>4096)throw new Exception("ground_loot_capacity_exceeded");
    if(clock.ElapsedMilliseconds>150)throw new Exception("ground_loot_read_timeout");
    var b=read(node,0x108);uint U(int o)=>BitConverter.ToUInt32(b,o);var id=U(0x20);var count=BitConverter.ToInt32(b,0x60);
    if(BitConverter.ToInt64(b,8)!=prior||(id&15)!=type||count is <0 or >10)throw new Exception("ground_loot_identity_changed");
    var tile=U(0x38);var sourceMap=$"m{tile>>24:D2}_{tile>>16&255:D2}_{tile>>8&255:D2}_{tile&255:D2}";var p=new[]{BitConverter.ToSingle(b,0x3c),BitConverter.ToSingle(b,0x40),BitConverter.ToSingle(b,0x44)};var local=Rebase(sourceMap,p,map);
    var maxDistSq=type==2?220f*220f:80f*80f;
    if(count>0&&local!=null&&local.Zip(position,(a,c)=>(a-c)*(a-c)).Sum()<=maxDistSq){
     var items=Enumerable.Range(0,count).Select(i=>new Item(U(0x64+i*16),U(0x68+i*16))).ToArray();
     if(items.Any(i=>i.id==uint.MaxValue||i.quantity is 0 or >9999))throw new Exception("ground_loot_item_record_invalid");
     rows.Add(new("ground:"+type+":"+id,Source(type),sourceMap,p,U(0x28).ToString(),items));checks.Add((node,id,count));
    }
    prior=node;node=BitConverter.ToInt64(b,0);
   }
   if(prior!=BitConverter.ToInt64(header,offset+8)||Ptr(root+offset)!=BitConverter.ToInt64(header,offset)||Ptr(root+offset+8)!=prior)throw new Exception("ground_loot_list_changed");
  }
  if(Ptr(slot)!=root)throw new Exception("ground_loot_root_changed");
  foreach(var (at,identity,count) in checks)if(BitConverter.ToUInt32(read(at+0x20,4))!=identity||BitConverter.ToInt32(read(at+0x60,4))!=count)throw new Exception("ground_loot_identity_changed");
  var ordered=rows.OrderBy(r=>Rebase(r.map,r.position,map)!.Zip(position,(a,b)=>(a-b)*(a-b)).Sum()).Take(Limit).ToArray();
  return new(true,rows.Count>Limit?"nearest_64":"ready",ordered,rows.Count,visited.Count,clock.Elapsed.TotalMilliseconds);
 }
 public static void Tests(){
  if(Source(2)!="enemy_drop"||Source(3)!="fixed"||Source(1)!="unknown_drop")throw new Exception("Ground loot source classification failed");
  if(Rebase("m60_42_36_00",new[]{1f,2f,3f},"m60_43_36_00") is not { } a||a[0]!=-255||a[2]!=3||Rebase("m14_00_00_00",new float[3],"m60_42_36_00")!=null)throw new Exception("Ground loot coordinate frame failed");
  var memory=new Dictionary<long,byte[]>();long root=0x20000,node=0x30000;var h=new byte[0x70];BitConverter.GetBytes(node).CopyTo(h,0x40);BitConverter.GetBytes(node).CopyTo(h,0x48);memory[0x10000]=BitConverter.GetBytes(root);memory[root]=h;var b=new byte[0x108];BitConverter.GetBytes(0x12u).CopyTo(b,0x20);BitConverter.GetBytes(0x0e000000u).CopyTo(b,0x38);BitConverter.GetBytes(1).CopyTo(b,0x60);BitConverter.GetBytes(0x40002710u).CopyTo(b,0x64);BitConverter.GetBytes(1u).CopyTo(b,0x68);memory[node]=b;
  byte[] Read(long address,int count){var match=memory.Single(p=>address>=p.Key&&address+count<=p.Key+p.Value.Length);return match.Value.AsSpan((int)(address-match.Key),count).ToArray();}
  var result=Capture(Read,0x10000,"m14_00_00_00",new float[3]);if(!result.known||result.entries.Single().source!="enemy_drop")throw new Exception("Resolved enemy loot node missing");
  BitConverter.GetBytes(node).CopyTo(b,0);bool rejected=false;try{Capture(Read,0x10000,"m14_00_00_00",new float[3]);}catch{rejected=true;}if(!rejected)throw new Exception("Cyclic item list accepted");
  Console.WriteLine("Ground loot identity, source, frame and cycle tests passed");
 }
}
