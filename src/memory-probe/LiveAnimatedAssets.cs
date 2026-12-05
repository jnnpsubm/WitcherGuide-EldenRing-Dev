using System.Text;
using System.Text.Json;

// Read-only, build-pinned rigid asset pose. A map placement is not an animation
// pose: use CSGeomModelIns -> CSFD4ModelItem -> LocationMtx43ArrayEntity.
// Native accessors at RVA B43730/B437C0 prove count +68, array +70, stride 48.
// See work/regressions/impaler-catacombs-20261016/model-matrix-accessors.txt.
sealed class LiveAnimatedAssets {
 internal sealed record Node(string id,string map,string assetPart,int instance,int modelNode,
  float[] msbPosition,float minimumClearRise,float maximumRise,int matrixCountMaximum,float restTolerance);
 sealed record Catalog(int schemaVersion,string exeHash,Node[] passages);
 internal sealed record Pose(string id,string map,string state,float? rise=null,string? reason=null);
 sealed record Cached(long Slot,long Instance,long Part);
 readonly Node[] nodes;
 readonly Dictionary<string,Cached> cache=new();
 const string SupportedHash="1A3547101327F65D0C76DA2F9190AC0AA66871EA42BAE2AECC61E11A8B597891";
 public LiveAnimatedAssets(string path){
  var catalog=JsonSerializer.Deserialize<Catalog>(File.ReadAllText(path))??throw new Exception("Moving passage catalog empty");
  if(catalog.schemaVersion!=1||!KnownBuilds.Has(catalog.exeHash)||catalog.passages.Length>64)throw new Exception("Moving passage catalog version/capacity invalid");
  nodes=catalog.passages;
  if(nodes.Select(n=>n.id).Distinct().Count()!=nodes.Length||nodes.Any(n=>n.map.Length!=12||!n.assetPart.EndsWith("_"+n.instance.ToString("D4"))||n.modelNode<0||n.matrixCountMaximum is <1 or >256||n.modelNode>=n.matrixCountMaximum||n.msbPosition.Length!=3||n.msbPosition.Any(v=>!float.IsFinite(v))||!float.IsFinite(n.minimumClearRise)||!float.IsFinite(n.maximumRise)||n.minimumClearRise<=0||n.maximumRise<n.minimumClearRise||!float.IsFinite(n.restTolerance)||n.restTolerance<=0||n.restTolerance>=n.minimumClearRise))throw new Exception("Moving passage identity/pose bounds invalid");
 }
 public bool Relevant(string map)=>nodes.Any(n=>n.map==map);
 public Pose[] Unavailable(string map,string reason)=>nodes.Where(n=>n.map==map).Select(n=>new Pose(n.id,n.map,"unknown",reason:reason)).ToArray();
 static long P(Func<long,int,byte[]> read,long at)=>BitConverter.ToInt64(read(at,8));
 static float[] Floats(byte[] data)=>Enumerable.Range(0,data.Length/4).Select(i=>BitConverter.ToSingle(data,i*4)).ToArray();
 static bool Pointer(long value)=>value>=0x10000&&value<=0x00007FFFFFFFFFFF;
 static string Rtti(Func<long,int,byte[]> read,long at,long baseAddress,int moduleSize){
  var vf=P(read,at);if(vf<baseAddress||vf>=baseAddress+moduleSize)throw new Exception("Asset vtable outside pinned executable");
  var col=P(read,vf-8);var description=read(col,24);
  if(BitConverter.ToInt32(description)!=1)throw new Exception("Asset RTTI layout unsupported");
  var typeRva=BitConverter.ToUInt32(description,12);if(typeRva>=moduleSize-160)throw new Exception("Asset RTTI outside pinned executable");
  return Encoding.ASCII.GetString(read(baseAddress+typeRva+16,128)).Split('\0')[0];
 }
 internal static Pose Decode(Node n,float[] root,float[] pose){
  if(root.Length!=16||pose.Length!=12||root.Concat(pose).Any(v=>!float.IsFinite(v)||Math.Abs(v)>1000000))return new(n.id,n.map,"unknown",reason:"invalid_pose_matrix");
  if(Math.Abs(root[15]-1)>.001||Math.Abs(root[3])+Math.Abs(root[7])+Math.Abs(root[11])>.001)return new(n.id,n.map,"unknown",reason:"invalid_root_matrix");
  for(int r=0;r<3;r++){
   var norm=0f;for(int c=0;c<3;c++){if(Math.Abs(pose[r*4+c]-root[c*4+r])>.025)return new(n.id,n.map,"unknown",reason:"unexpected_asset_rotation_or_scale");norm+=root[c*4+r]*root[c*4+r];}
   if(Math.Abs(norm-1)>.025)return new(n.id,n.map,"unknown",reason:"non_rigid_asset_basis");
   for(int s=r+1;s<3;s++){var dot=0f;for(int c=0;c<3;c++)dot+=root[c*4+r]*root[c*4+s];if(Math.Abs(dot)>.025)return new(n.id,n.map,"unknown",reason:"non_orthogonal_asset_basis");}
  }
  var dx=pose[3]-root[12];var rise=pose[7]-root[13];var dz=pose[11]-root[14];
  if(Math.Abs(dx)>.1||Math.Abs(dz)>.1||rise<-.2||rise>n.maximumRise)return new(n.id,n.map,"unknown",reason:"pose_outside_source_bound_motion");
  return new(n.id,n.map,rise>=n.minimumClearRise?"clear":Math.Abs(rise)<=n.restTolerance?"blocked":"moving",rise);
 }
 internal static Pose ReadPose(Func<long,int,byte[]> read,Node n,long slot,long instance,long part,long baseAddress,int moduleSize){
  long Required(long at,string reason){var value=P(read,at);if(!Pointer(value))throw new Exception(reason);return value;}
  if(P(read,slot)!=instance||P(read,instance+0x48)!=part||BitConverter.ToInt32(read(part+8,4))!=n.instance)throw new Exception("asset_identity_changed");
  var name=Encoding.Unicode.GetString(read(Required(part,"part_name_unavailable"),126)).Split('\0')[0];
  if(name!=n.assetPart)throw new Exception("asset_name_changed");
  var placement=Floats(read(part+0x20,12));if(placement.Where((v,i)=>!float.IsFinite(v)||Math.Abs(v-n.msbPosition[i])>.02).Any())throw new Exception("asset_placement_mismatch");
  if(Rtti(read,instance,baseAddress,moduleSize)!=".?AVCSWorldGeomDynamicIns@CS@@")throw new Exception("unsupported_asset_instance_type");
  var model=Required(instance+0x1d0,"asset_model_not_loaded");
  if(Rtti(read,model,baseAddress,moduleSize)!=".?AVCSGeomModelIns@CS@@")throw new Exception("unsupported_asset_model_type");
  var item=Required(model+0x10,"asset_model_item_unavailable");
  if(Rtti(read,item,baseAddress,moduleSize)!=".?AVCSFD4ModelItem@CS@@")throw new Exception("unsupported_model_item_type");
  var entity=Required(item+0x640,"asset_pose_array_unavailable");
  if(Rtti(read,entity,baseAddress,moduleSize)!=".?AVCSFD4LocationMtx43ArrayEntity@CS@@")throw new Exception("unsupported_pose_array_type");
  var count=BitConverter.ToInt32(read(entity+0x68,4));if(count<=n.modelNode||count>n.matrixCountMaximum)throw new Exception("asset_pose_count_invalid");
  var array=Required(entity+0x70,"asset_pose_buffer_unavailable");var root=read(instance+0x220,64);var pose=read(array+n.modelNode*48,48);
  if(P(read,slot)!=instance||P(read,instance+0x48)!=part||P(read,instance+0x1d0)!=model||P(read,model+0x10)!=item||P(read,item+0x640)!=entity||P(read,entity+0x70)!=array||BitConverter.ToInt32(read(entity+0x68,4))!=count||!root.SequenceEqual(read(instance+0x220,64)))throw new Exception("asset_pose_snapshot_changed");
  return Decode(n,Floats(root),Floats(pose));
 }
 public Pose[] Observe(Reader r,long global,long baseAddress,int moduleSize,string map){
  var wanted=nodes.Where(n=>n.map==map).ToArray();if(wanted.Length==0){cache.Clear();return Array.Empty<Pose>();}
  var manager=r.Pointer(global);var head=r.Pointer(manager+0x20);if(BitConverter.ToUInt64(r.Read(manager+0x28,8))>1000)throw new Exception("Animated asset map count invalid");
  var mapParts=map[1..].Split('_').Select(uint.Parse).ToArray();var key=mapParts[0]<<24|mapParts[1]<<16|mapParts[2]<<8|mapParts[3];var cursor=P(r.Read,head+8);long block=0;var seen=new HashSet<long>();
  for(int j=0;j<64&&Pointer(cursor)&&cursor!=head&&seen.Add(cursor);j++){
   var b=r.Read(cursor,0x30);if(b[0x19]!=0)break;var found=BitConverter.ToUInt32(b,0x20);if(found==key){block=BitConverter.ToInt64(b,0x28);break;}cursor=BitConverter.ToInt64(b,key<found?0:16);
  }
  if(!Pointer(block)){cache.Clear();return Unavailable(map,"asset_map_not_loaded");}
  var begin=P(r.Read,block+0x290);var end=P(r.Read,block+0x298);if(!LiveGeometry.ValidVector(begin,end))throw new Exception("Animated asset vector invalid or exceeds 50000 entries");
  foreach(var n in wanted){if(cache.TryGetValue(n.id,out var c)&&(c.Slot<begin||c.Slot>=end||P(r.Read,c.Slot)!=c.Instance||P(r.Read,c.Instance+0x48)!=c.Part))cache.Remove(n.id);}
  var missing=wanted.Where(n=>!cache.ContainsKey(n.id)).ToDictionary(n=>n.assetPart);
  if(missing.Count>0&&end>begin){var pointers=r.Read(begin,checked((int)(end-begin)));for(int i=0;i<pointers.Length/8&&missing.Count>0;i++){
   var instance=BitConverter.ToInt64(pointers,i*8);if(!Pointer(instance))continue;
   try{var part=r.Pointer(instance+0x48);var np=r.Pointer(part);var name=Encoding.Unicode.GetString(r.Read(np,126)).Split('\0')[0];if(!missing.TryGetValue(name,out var n)||r.Int(part+8)!=n.instance)continue;cache[n.id]=new(begin+i*8,instance,part);missing.Remove(name);}catch{/* A missing/lazy asset remains unknown. */}
  }}
  var result=wanted.Select(n=>{if(!cache.TryGetValue(n.id,out var c))return new Pose(n.id,n.map,"unknown",reason:"asset_instance_not_loaded");try{return ReadPose(r.Read,n,c.Slot,c.Instance,c.Part,baseAddress,moduleSize);}catch(Exception e){return new Pose(n.id,n.map,"unknown",reason:e.Message);}}).ToArray();
  if(r.Pointer(global)!=manager||P(r.Read,block+0x290)!=begin||P(r.Read,block+0x298)!=end){cache.Clear();return Unavailable(map,"asset_map_changed_during_read");}
  foreach(var id in cache.Keys.Where(id=>!wanted.Any(n=>n.id==id)).ToArray())cache.Remove(id);
  return result;
 }
 public static void Tests(){
  var n=new Node("floor","m30_01_00_00","AEG027_004_1000",1000,0,new[]{-8.378937f,26.399529f,-104.486206f},3,12,5,.15f);
  var root=new[]{1f,0,0,0,0,1,0,0,0,0,1,0,31.6f,-21.6f,-48.5f,1};
  float[] Matrix(float rise)=>new[]{1f,0,0,root[12],0,1,0,root[13]+rise,0,0,1,root[14]};
  foreach(var test in new[]{(0f,"blocked"),(2.99f,"moving"),(3f,"clear"),(8f,"clear"),(12f,"clear"),(12.1f,"unknown"),(-.3f,"unknown")})if(Decode(n,root,Matrix(test.Item1)).state!=test.Item2)throw new Exception("Animated clearance threshold failed");
  var invalid=Matrix(8);invalid[3]+=.2f;if(Decode(n,root,invalid).state!="unknown")throw new Exception("Lateral movement accepted as floor rise");
  invalid=Matrix(8);invalid[0]=.8f;if(Decode(n,root,invalid).state!="unknown")throw new Exception("Different bone rotation accepted as floor rise");
  invalid=Matrix(8);invalid[7]=float.NaN;if(Decode(n,root,invalid).state!="unknown")throw new Exception("NaN pose accepted");
  var badRoot=(float[])root.Clone();badRoot[15]=0;if(Decode(n,badRoot,Matrix(8)).state!="unknown")throw new Exception("Invalid affine root accepted");
  // World origin rebasing moves both matrices equally, never the actual rise.
  var rebased=Matrix(5);var shifted=(float[])root.Clone();shifted[12]+=1000;shifted[13]-=200;shifted[14]+=300;rebased[3]+=1000;rebased[7]-=200;rebased[11]+=300;
  if(Decode(n,shifted,rebased) is not {state:"clear",rise:5})throw new Exception("World origin rebase changed clearance");
  SnapshotTests(n,root,Matrix(5));
  Console.WriteLine("20 animated asset pose and snapshot checks passed");
 }
 static void SnapshotTests(Node n,float[] root,float[] pose){
  const long image=0x10000000,slot=0x20000000,instance=0x20010000,part=0x20020000,model=0x20030000,item=0x20040000,entity=0x20050000,array=0x20060000,name=0x20070000;
  var memory=new Dictionary<long,byte>();
  void Put(long at,byte[] bytes){for(int i=0;i<bytes.Length;i++)memory[at+i]=bytes[i];}
  void I64(long at,long value)=>Put(at,BitConverter.GetBytes(value));
  void I32(long at,int value)=>Put(at,BitConverter.GetBytes(value));
  void F32(long at,float[] value)=>Put(at,value.SelectMany(BitConverter.GetBytes).ToArray());
  byte[] Read(long at,int count)=>Enumerable.Range(0,count).Select(i=>memory.TryGetValue(at+i,out var b)?b:throw new Exception("fixture_read_unavailable")).ToArray();
  void Type(long at,int index,string value){var vf=image+0x1000+index*0x100;var col=image+0x2000+index*0x100;var desc=0x4000+index*0x100;I64(at,vf);I64(vf-8,col);Put(col,new byte[24]);I32(col,1);I32(col+12,desc);Put(image+desc+16,new byte[128]);Put(image+desc+16,Encoding.ASCII.GetBytes(value));}
  I64(slot,instance);I64(instance+0x48,part);I64(part,name);Put(name,new byte[126]);Put(name,Encoding.Unicode.GetBytes(n.assetPart));I32(part+8,n.instance);F32(part+0x20,n.msbPosition);
  I64(instance+0x1d0,model);I64(model+0x10,item);I64(item+0x640,entity);I32(entity+0x68,5);I64(entity+0x70,array);F32(instance+0x220,root);F32(array,pose);
  Type(instance,0,".?AVCSWorldGeomDynamicIns@CS@@");Type(model,1,".?AVCSGeomModelIns@CS@@");Type(item,2,".?AVCSFD4ModelItem@CS@@");Type(entity,3,".?AVCSFD4LocationMtx43ArrayEntity@CS@@");
  var baseline=new Dictionary<long,byte>(memory);
  Pose Run(Func<long,int,byte[]>? reader=null)=>ReadPose(reader??Read,n,slot,instance,part,image,0x100000);
  void Reject(Action mutation,string expected){memory=new(baseline);mutation();try{Run();}catch(Exception e){if(e.Message.Contains(expected))return;throw;}throw new Exception("Unsafe animated snapshot accepted: "+expected);}
  if(Run() is not {state:"clear",rise:5})throw new Exception("Bounded pose pointer chain failed");
  Reject(()=>I64(instance+0x1d0,0),"asset_model_not_loaded");
  Reject(()=>I32(entity+0x68,6),"asset_pose_count_invalid");
  Reject(()=>I64(slot,instance+8),"asset_identity_changed");
  Reject(()=>F32(part+0x20,new[]{0f,0,0}),"asset_placement_mismatch");
  Reject(()=>Type(entity,3,".?AVWrongPose@CS@@"),"unsupported_pose_array_type");
  memory=new(baseline);bool changed=false;
  byte[] ChangeArray(long at,int count){var b=Read(at,count);if(at==array&&!changed){changed=true;I64(entity+0x70,array+48);}return b;}
  try{Run(ChangeArray);throw new Exception("Changed pose buffer accepted");}catch(Exception e)when(e.Message=="asset_pose_snapshot_changed"){}
  memory=new(baseline);int roots=0;
  byte[] Rebase(long at,int count){if(at==instance+0x220&&++roots==2){var next=(float[])root.Clone();next[13]+=1;F32(at,next);}return Read(at,count);}
  try{Run(Rebase);throw new Exception("Mid-read world rebase accepted");}catch(Exception e)when(e.Message=="asset_pose_snapshot_changed"){}
 }
}
