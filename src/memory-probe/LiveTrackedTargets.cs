using System.Text.Json;

// Read-only, build-pinned live character tracker for moving targets and guaranteed-drop enemies.
// Offsets are compile-time verified against pinned fromsoftware-rs 3c8c1d7:
//   WorldChrMan.open_field_chr_set (+0x11040), chr_set_holder_count (+0x1cc58), chr_sets (+0x1ded8)
//   ChrSet.entity_id_mapping (+0x28: DLMap<u32, NonNull<ChrSetEntry<ChrIns>>>)
//   ChrSetEntry.chr_ins (+0x00), chr_load_status (+0x08, Active == 2)
//   ChrIns.npc_id (+0x64), modules (+0x190), event_entity_id (+0x1e8)
//   ChrInsModuleContainer.data (+0x00), CSChrDataModule.owner (+0x08), hp (+0x138), max_hp (+0x13c)
//   ChrInsModuleContainer.physics (+0x68), CSChrPhysicsModule.owner (+0x08), position (+0x70)
// Havok-to-block transform matches elden-ground-guide/src/lib.rs:101,669:
//   targetBlock = playerBlock + (targetHavok - referenceHavok)
// Zero game writes; unloaded or out-of-corridor entities always report non-live states.
sealed class LiveTrackedTargets {
 internal sealed record Node(
  string stepId,
  string world,
  string map,
  uint primaryEntityId,
  int primaryNpcId,
  uint? fallbackEntityId,
  int? fallbackNpcId,
  float[] spawnPosition,
  float[] corridorMin,
  float[] corridorMax,
  float replanThresholdMeters,
  string status);
 sealed record Catalog(int schemaVersion,string exeHash,Node[] targets);
 internal sealed record Sample(string stepId,string map,float[]? position,uint? entityId,string state,string? reason=null);

 const long OpenFieldChrSetOffset=0x11040;
 const long ChrSetHolderCountOffset=0x1cc58;
 const long ChrSetsOffset=0x1ded8;
 const int MaxChrSets=196;
 const long ChrSetEntityMapOffset=0x28;
 const long ChrInsNpcIdOffset=0x64;
 const long ChrInsModulesOffset=0x190;
 const long ChrInsEventEntityIdOffset=0x1e8;
 const long ModulesDataOffset=0x00;
 const long DataOwnerOffset=0x08;
 const long DataHpOffset=0x138;
 const long DataMaxHpOffset=0x13c;
 const long ModulesPhysicsOffset=0x68;
 const long PhysicsOwnerOffset=0x08;
 const long PhysicsPositionOffset=0x70;
 const byte ChrLoadStatusActive=2;

 readonly Node[] nodes;
 readonly Node[] autoEnemyNodes;

 public LiveTrackedTargets(string path){
  var catalog=JsonSerializer.Deserialize<Catalog>(File.ReadAllText(path))??throw new Exception("Live tracked targets catalog empty");
  if(catalog.schemaVersion!=1||!KnownBuilds.Has(catalog.exeHash)||catalog.targets.Length>64)throw new Exception("Live tracked targets catalog version/capacity invalid");
  nodes=catalog.targets.Where(n=>n.status=="released").ToArray();
  if(nodes.Select(n=>n.stepId).Distinct().Count()!=nodes.Length)throw new Exception("Live tracked target stepId duplicated");
  foreach(var n in nodes){
   if(string.IsNullOrWhiteSpace(n.stepId)||n.world.Length!=12||n.map.Length!=12||n.primaryEntityId==0||n.primaryNpcId<=0
    ||n.spawnPosition.Length!=3||n.corridorMin.Length!=3||n.corridorMax.Length!=3
    ||n.spawnPosition.Concat(n.corridorMin).Concat(n.corridorMax).Any(v=>!float.IsFinite(v))
    ||Enumerable.Range(0,3).Any(i=>n.corridorMin[i]>=n.corridorMax[i])
    ||!float.IsFinite(n.replanThresholdMeters)||n.replanThresholdMeters<1||n.replanThresholdMeters>100)
    throw new Exception("Live tracked target definition invalid: "+n.stepId);
  }
  autoEnemyNodes=LoadAutoEnemyNodes(path,nodes);
 }

 static Node[] LoadAutoEnemyNodes(string trackedPath,Node[] explicitNodes){
  try{
   var dir=Path.GetDirectoryName(Path.GetFullPath(trackedPath));
   if(string.IsNullOrEmpty(dir))return Array.Empty<Node>();
   var wmtPath=Path.Combine(dir,"world-marker-targets.json");
   var atlasPath=Path.Combine(dir,"regional-atlas.json");
   if(!File.Exists(wmtPath)||!File.Exists(atlasPath))return Array.Empty<Node>();
   var explicitIds=explicitNodes.Select(n=>n.stepId).ToHashSet(StringComparer.Ordinal);
   var candidates=new List<(string stepId,string map,float[] pos,string src,string actorKey)>();
   using(var fs=File.OpenRead(wmtPath))
   using(var wmt=JsonDocument.Parse(fs)){
    var seenSteps=new HashSet<string>(explicitIds,StringComparer.Ordinal);
    foreach(var t in wmt.RootElement.GetProperty("targets").EnumerateArray()){
     var sid=t.GetProperty("stepId").GetString()??"";
     var mp=t.GetProperty("map").GetString()??"";
     var src=t.GetProperty("sourceId").GetString()??"";
     var kind=t.GetProperty("kind").GetString()??"";
     if(sid.Length==0||mp.Length!=12||seenSteps.Contains(sid))continue;
     bool isEnemy=src.Contains(":enemy:",StringComparison.Ordinal)||(src.Contains(":actor:",StringComparison.Ordinal)&&kind is "item" or "enemy-guaranteed");
     if(!isEnemy)continue;
     var pos=t.GetProperty("position").EnumerateArray().Select(v=>v.GetSingle()).ToArray();
     if(pos.Length!=3||pos.Any(v=>!float.IsFinite(v)))continue;
     var parts=src.Split(':');
     var actorKey=parts.Length>=3?string.Join(':',parts[..3]):src;
     seenSteps.Add(sid);
     candidates.Add((sid,mp,pos,src,actorKey));
    }
   }
   if(candidates.Count==0)return Array.Empty<Node>();
   var neededRecords=candidates.Select(c=>c.src).ToHashSet(StringComparer.Ordinal);
   var neededActors=candidates.Select(c=>c.actorKey).ToHashSet(StringComparer.Ordinal);
   var entityMap=new Dictionary<string,(uint entity,int npc)>(StringComparer.Ordinal);
   using(var afs=File.OpenRead(atlasPath))
   using(var atlas=JsonDocument.Parse(afs)){
    if(atlas.RootElement.TryGetProperty("records",out var recs)&&recs.ValueKind==JsonValueKind.Array){
     foreach(var r in recs.EnumerateArray()){
      var id=r.TryGetProperty("id",out var idEl)?idEl.GetString()??"":"";
      if(!neededRecords.Contains(id))continue;
      var ent=r.TryGetProperty("entity",out var eEl)&&eEl.TryGetUInt32(out var eu)?eu:0u;
      var npc=r.TryGetProperty("npc",out var nEl)&&nEl.TryGetInt32(out var ni)?ni:0;
      if(ent>0&&npc>0)entityMap[id]=(ent,npc);
     }
    }
    if(atlas.RootElement.TryGetProperty("actors",out var acts)&&acts.ValueKind==JsonValueKind.Array){
     foreach(var a in acts.EnumerateArray()){
      var id=a.TryGetProperty("id",out var idEl)?idEl.GetString()??"":"";
      if(!neededActors.Contains(id)||entityMap.ContainsKey(id))continue;
      var ent=a.TryGetProperty("entity",out var eEl)&&eEl.TryGetUInt32(out var eu)?eu:0u;
      var npc=a.TryGetProperty("npc",out var nEl)&&nEl.TryGetInt32(out var ni)?ni:0;
      if(ent>0&&npc>0)entityMap[id]=(ent,npc);
     }
    }
   }
   var built=new List<Node>(candidates.Count);
   foreach(var c in candidates){
    if(!entityMap.TryGetValue(c.src,out var pair)&&!entityMap.TryGetValue(c.actorKey,out pair))continue;
    var world=c.map.StartsWith("m60_",StringComparison.Ordinal)?"m60_00_00_00":c.map.StartsWith("m61_",StringComparison.Ordinal)?"m61_00_00_00":c.map;
    var wp=ToWorld(c.map,c.pos);
    built.Add(new Node(
     c.stepId,world,c.map,pair.entity,pair.npc,null,null,
     c.pos,
     new[]{wp[0]-220f,wp[1]-90f,wp[2]-220f},
     new[]{wp[0]+220f,wp[1]+90f,wp[2]+220f},
     6f,"released"));
   }
   return built.ToArray();
  }catch{
   return Array.Empty<Node>();
  }
 }

 static bool Pointer(long value)=>value>=0x10000&&value<=0x00007FFFFFFFFFFF;
 static long P(Func<long,int,byte[]> read,long at)=>BitConverter.ToInt64(read(at,8));
 static uint U32(Func<long,int,byte[]> read,long at)=>BitConverter.ToUInt32(read(at,4));
 static int I32(Func<long,int,byte[]> read,long at)=>BitConverter.ToInt32(read(at,4));
 static ulong U64(Func<long,int,byte[]> read,long at)=>BitConverter.ToUInt64(read(at,8));
 static float[] Vec(byte[] b,int off=0){
  var p=new[]{BitConverter.ToSingle(b,off),BitConverter.ToSingle(b,off+4),BitConverter.ToSingle(b,off+8)};
  if(p.Any(v=>!float.IsFinite(v)||Math.Abs(v)>100000))throw new Exception("tracked_position_invalid");
  return p;
 }

 public bool Relevant(string currentMap)=>currentMap.Length==12&&(nodes.Any(n=>SameWorld(n.world,currentMap))||autoEnemyNodes.Any(n=>SameWorld(n.world,currentMap)));
 public Sample[] Unavailable(string currentMap,string reason)=>nodes.Where(n=>SameWorld(n.world,currentMap)).Select(n=>new Sample(n.stepId,n.world,null,null,"unavailable",reason)).ToArray();

 internal static bool SameWorld(string world,string currentMap)=>
  currentMap.Length==12&&world.Length==12&&(
   world==currentMap
   ||(world=="m60_00_00_00"&&currentMap.StartsWith("m60_",StringComparison.Ordinal))
   ||(world=="m61_00_00_00"&&currentMap.StartsWith("m61_",StringComparison.Ordinal)));

 internal static float[] ToWorld(string currentMap,float[] blockPos){
  if(!(currentMap.StartsWith("m60_",StringComparison.Ordinal)||currentMap.StartsWith("m61_",StringComparison.Ordinal)))return (float[])blockPos.Clone();
  var parts=currentMap[1..].Split('_').Select(int.Parse).ToArray();
  var lod=parts[3]>=16?parts[3]&15:parts[3];
  if(lod>2)throw new Exception("unsupported_map_lod");
  var scale=1<<lod;
  var ox=(parts[1]+0.5f)*scale*256f-128f;
  var oz=(parts[2]+0.5f)*scale*256f-128f;
  return new[]{blockPos[0]+ox,blockPos[1],blockPos[2]+oz};
 }

 internal static float[] ConvertHavokToWorld(string currentMap,float[] playerBlock,float[] playerReferenceHavok,float[] entityHavok){
  var block=new[]{
   playerBlock[0]+(entityHavok[0]-playerReferenceHavok[0]),
   playerBlock[1]+(entityHavok[1]-playerReferenceHavok[1]),
   playerBlock[2]+(entityHavok[2]-playerReferenceHavok[2])
  };
  return ToWorld(currentMap,block);
 }

 internal static bool InsideCorridor(Node n,float[] worldPos)=>
  worldPos.Length==3&&worldPos.All(float.IsFinite)
  &&worldPos[0]>=n.corridorMin[0]&&worldPos[0]<=n.corridorMax[0]
  &&worldPos[1]>=n.corridorMin[1]&&worldPos[1]<=n.corridorMax[1]
  &&worldPos[2]>=n.corridorMin[2]&&worldPos[2]<=n.corridorMax[2];

 internal static long FindEntryInChrSet(Func<long,int,byte[]> read,long chrSet,uint entityId){
  if(!Pointer(chrSet))return 0;
  var mapBase=chrSet+ChrSetEntityMapOffset;
  var head=P(read,mapBase+0x08);
  if(!Pointer(head))return 0;
  var size=U64(read,mapBase+0x10);
  if(size==0||size>50000)return 0;
  var cursor=P(read,head+0x08);
  var seen=new HashSet<long>();
  for(int step=0;step<64&&Pointer(cursor)&&cursor!=head&&seen.Add(cursor);step++){
   var node=read(cursor,0x30);
   if(node[0x19]!=0)break;
   var key=BitConverter.ToUInt32(node,0x20);
   if(key==entityId)return BitConverter.ToInt64(node,0x28);
   cursor=BitConverter.ToInt64(node,entityId<key?0:16);
  }
  return 0;
 }

 internal static (float[]? havok,bool isDead,string? reason) TryReadEntityState(Func<long,int,byte[]> read,long worldChrMan,uint entityId,int expectedNpcId){
  long entry=FindEntryInChrSet(read,worldChrMan+OpenFieldChrSetOffset,entityId);
  if(!Pointer(entry)){
   var count=Math.Min(U32(read,worldChrMan+ChrSetHolderCountOffset),(uint)MaxChrSets);
   if(count>0){
    var ptrBytes=read(worldChrMan+ChrSetsOffset,(int)count*8);
    var visited=new HashSet<long>{worldChrMan+OpenFieldChrSetOffset};
    for(int i=0;i<count;i++){
     var chrSet=BitConverter.ToInt64(ptrBytes,i*8);
     if(!Pointer(chrSet)||!visited.Add(chrSet))continue;
     try{
      entry=FindEntryInChrSet(read,chrSet,entityId);
      if(Pointer(entry))break;
     }catch{/* Ignore transient unloading chr sets. */}
    }
   }
  }
  if(!Pointer(entry))return (null,false,"entity_not_loaded");
  var entryBytes=read(entry,0x10);
  var chr=BitConverter.ToInt64(entryBytes,0);
  var loadStatus=entryBytes[8];
  if(!Pointer(chr))return (null,false,"chr_ins_null");
  if(loadStatus==0||loadStatus>4)return (null,false,"chr_not_active");
  if(U32(read,chr+ChrInsEventEntityIdOffset)!=entityId)return (null,false,"entity_id_mismatch");
  if(I32(read,chr+ChrInsNpcIdOffset)!=expectedNpcId)return (null,false,"npc_id_mismatch");
  var modules=P(read,chr+ChrInsModulesOffset);
  if(!Pointer(modules))return (null,false,"chr_modules_unavailable");
  var dataMod=P(read,modules+ModulesDataOffset);
  bool isDead=false;
  if(Pointer(dataMod)){
   if(P(read,dataMod+DataOwnerOffset)!=chr)return (null,false,"chr_data_owner_mismatch");
   var hp=I32(read,dataMod+DataHpOffset);
   var maxHp=I32(read,dataMod+DataMaxHpOffset);
   if(maxHp<0||maxHp>5_000_000||hp<-1_000_000||hp>maxHp+100_000)return (null,false,"chr_hp_invalid");
   isDead=maxHp>0&&hp<=0;
  }
  var physics=P(read,modules+ModulesPhysicsOffset);
  if(!Pointer(physics)){
   if(isDead){
    var deadCheck=read(entry,0x10);
    if(BitConverter.ToInt64(deadCheck,0)!=chr||deadCheck[8]!=loadStatus
     ||U32(read,chr+ChrInsEventEntityIdOffset)!=entityId
     ||P(read,chr+ChrInsModulesOffset)!=modules
     ||P(read,modules+ModulesDataOffset)!=dataMod
     ||P(read,dataMod+DataOwnerOffset)!=chr)
     return (null,false,"chr_snapshot_changed");
    return (null,true,null);
   }
   return (null,false,"chr_physics_unavailable");
  }
  if(P(read,physics+PhysicsOwnerOffset)!=chr)return (null,false,"chr_physics_owner_mismatch");
  var havok=Vec(read(physics+PhysicsPositionOffset,12));
  // TOCTOU stability recheck after reading position & HP.
  var entryCheck=read(entry,0x10);
  if(BitConverter.ToInt64(entryCheck,0)!=chr||entryCheck[8]!=loadStatus
   ||U32(read,chr+ChrInsEventEntityIdOffset)!=entityId
   ||P(read,chr+ChrInsModulesOffset)!=modules
   ||(Pointer(dataMod)&&(P(read,modules+ModulesDataOffset)!=dataMod||P(read,dataMod+DataOwnerOffset)!=chr))
   ||P(read,modules+ModulesPhysicsOffset)!=physics
   ||P(read,physics+PhysicsOwnerOffset)!=chr)
   return (null,false,"chr_snapshot_changed");
  return (havok,isDead,null);
 }

 internal static Sample ObserveNode(Func<long,int,byte[]> read,long worldChrMan,Node n,string currentMap,float[] playerBlock,float[] playerReferenceHavok){
  var attempts=n.fallbackEntityId is uint fb&&n.fallbackNpcId is int fbNpc
   ?new[]{(n.primaryEntityId,n.primaryNpcId),(fb,fbNpc)}
   :new[]{(n.primaryEntityId,n.primaryNpcId)};
  string lastReason="entity_not_loaded";
  foreach(var (eid,npcId) in attempts){
   try{
    var (havok,isDead,reason)=TryReadEntityState(read,worldChrMan,eid,npcId);
    if(isDead&&havok==null)return new Sample(n.stepId,n.world,null,eid,"dead");
    if(havok==null){lastReason=reason??"entity_not_loaded";continue;}
    var worldPos=ConvertHavokToWorld(currentMap,playerBlock,playerReferenceHavok,havok);
    if(isDead)return new Sample(n.stepId,n.world,InsideCorridor(n,worldPos)?worldPos:null,eid,"dead");
    if(!InsideCorridor(n,worldPos)){lastReason="out_of_corridor";continue;}
    return new Sample(n.stepId,n.world,worldPos,eid,"live");
   }catch(Exception ex){lastReason=ex.Message;}
  }
  return new Sample(n.stepId,n.world,null,null,"not_loaded",lastReason);
 }

 public Sample[] Observe(Reader r,long worldChrMan,string currentMap,float[] playerBlock,float[] playerReferenceHavok){
  var wanted=nodes.Where(n=>SameWorld(n.world,currentMap)).ToArray();
  var results=new List<Sample>(wanted.Length+4);
  foreach(var n in wanted)results.Add(ObserveNode(r.Read,worldChrMan,n,currentMap,playerBlock,playerReferenceHavok));
  if(autoEnemyNodes.Length>0){
   float[]? pWorld=null;
   try{pWorld=ToWorld(currentMap,playerBlock);}catch{}
   foreach(var n in autoEnemyNodes){
    if(!SameWorld(n.world,currentMap))continue;
    if(pWorld!=null&&(n.world=="m60_00_00_00"||n.world=="m61_00_00_00")){
     var cx=0.5f*(n.corridorMin[0]+n.corridorMax[0]);
     var cz=0.5f*(n.corridorMin[2]+n.corridorMax[2]);
     if(MathF.Abs(cx-pWorld[0])>320f||MathF.Abs(cz-pWorld[2])>320f)continue;
    }
    var s=ObserveNode(r.Read,worldChrMan,n,currentMap,playerBlock,playerReferenceHavok);
    if(s.state is "live" or "dead")results.Add(s);
   }
  }
  return results.ToArray();
 }

 public static void Tests(){
  var node=new Node(
   "native.pickup.1049547900","m60_00_00_00","m60_12_13_02",
   1249540300u,110,1249540301u,100,
   new[]{-108.831f,1322.962f,215.465f},
   new[]{12345f,1260f,13744f},new[]{12718f,1364f,14305f},
   8f,"released");
  var mem=new Dictionary<long,byte>();
  void Put(long at,byte[] bytes){for(int i=0;i<bytes.Length;i++)mem[at+i]=bytes[i];}
  void I64(long at,long v)=>Put(at,BitConverter.GetBytes(v));
  void U64Put(long at,ulong v)=>Put(at,BitConverter.GetBytes(v));
  void U32Put(long at,uint v)=>Put(at,BitConverter.GetBytes(v));
  void I32Put(long at,int v)=>Put(at,BitConverter.GetBytes(v));
  void F32(long at,float[] v)=>Put(at,v.SelectMany(BitConverter.GetBytes).ToArray());
  byte[] Read(long at,int count)=>Enumerable.Range(0,count).Select(i=>mem.TryGetValue(at+i,out var b)?b:(byte)0).ToArray();

  const long world=0x10000000,head=0x20000000,rootNode=0x20001000,fbNode=0x20002000;
  const long entry1=0x20010000,chr1=0x20020000,mod1=0x20030000,phys1=0x20040000,data1=0x20090000;
  const long entry2=0x20050000,chr2=0x20060000,mod2=0x20070000,phys2=0x20080000;

  // Wire open_field_chr_set DLMap with 2 nodes: 1249540300 (root) -> right: 1249540301
  I64(world+OpenFieldChrSetOffset+ChrSetEntityMapOffset+0x08,head);
  U64Put(world+OpenFieldChrSetOffset+ChrSetEntityMapOffset+0x10,2);
  I64(head+0x08,rootNode);Put(head+0x19,new byte[]{1});

  I64(rootNode+0x00,head);I64(rootNode+0x08,head);I64(rootNode+0x10,fbNode);Put(rootNode+0x19,new byte[]{0});
  U32Put(rootNode+0x20,1249540300u);I64(rootNode+0x28,entry1);

  I64(fbNode+0x00,head);I64(fbNode+0x08,rootNode);I64(fbNode+0x10,head);Put(fbNode+0x19,new byte[]{0});
  U32Put(fbNode+0x20,1249540301u);I64(fbNode+0x28,entry2);

  // Primary carriage c0110 (Active)
  I64(entry1,chr1);Put(entry1+8,new byte[]{ChrLoadStatusActive});
  I32Put(chr1+ChrInsNpcIdOffset,110);U32Put(chr1+ChrInsEventEntityIdOffset,1249540300u);
  I64(chr1+ChrInsModulesOffset,mod1);I64(mod1+ModulesPhysicsOffset,phys1);I64(phys1+PhysicsOwnerOffset,chr1);
  // Player at m60_49_54_00 block [64, 1332, 121], referenceHavok [10, 20, 30]
  // Put carriage 20m north, -10m Y, +40m Z from player in Havok => world should be:
  // m60_49_54_00 origin = [(49.5*256 - 128), 0, (54.5*256 - 128)] = [12544, 0, 13824]
  // playerWorld = [12608, 1332, 13945] => carriageWorld = [12628, 1322, 13985] (inside corridor!)
  F32(phys1+PhysicsPositionOffset,new[]{30f,10f,70f});

  // Fallback leader c0100 (Active)
  I64(entry2,chr2);Put(entry2+8,new byte[]{ChrLoadStatusActive});
  I32Put(chr2+ChrInsNpcIdOffset,100);U32Put(chr2+ChrInsEventEntityIdOffset,1249540301u);
  I64(chr2+ChrInsModulesOffset,mod2);I64(mod2+ModulesPhysicsOffset,phys2);I64(phys2+PhysicsOwnerOffset,chr2);
  F32(phys2+PhysicsPositionOffset,new[]{35f,9f,82f});

  var baseline=new Dictionary<long,byte>(mem);
  var pBlock=new[]{64f,1332f,121f};var pHavok=new[]{10f,20f,30f};

  // 1. Primary live hit & exact Havok->world math
  var s1=ObserveNode(Read,world,node,"m60_49_54_00",pBlock,pHavok);
  if(s1.state!="live"||s1.entityId!=1249540300u||s1.position==null
   ||Math.Abs(s1.position[0]-12628f)>.01f||Math.Abs(s1.position[1]-1322f)>.01f||Math.Abs(s1.position[2]-13985f)>.01f)
   throw new Exception("Primary live tracked target position mismatch");

  // 2. Inactive primary falls back cleanly to active c0100 leader
  Put(entry1+8,new byte[]{0});
  var s2=ObserveNode(Read,world,node,"m60_49_54_00",pBlock,pHavok);
  if(s2.state!="live"||s2.entityId!=1249540301u||s2.position==null||Math.Abs(s2.position[0]-12633f)>.01f)
   throw new Exception("Fallback to active c0100 leader failed");

  // 3. Wrong owner back-pointer rejected
  mem=new(baseline);I64(phys1+PhysicsOwnerOffset,chr1+8);Put(entry2+8,new byte[]{0});
  var s3=ObserveNode(Read,world,node,"m60_49_54_00",pBlock,pHavok);
  if(s3.state=="live")throw new Exception("Mismatched physics owner accepted");

  // 4. Wrong npc_id rejected
  mem=new(baseline);I32Put(chr1+ChrInsNpcIdOffset,9999);Put(entry2+8,new byte[]{0});
  var s4=ObserveNode(Read,world,node,"m60_49_54_00",pBlock,pHavok);
  if(s4.state=="live")throw new Exception("Mismatched npc_id accepted");

  // 5. Out-of-corridor position rejected
  mem=new(baseline);F32(phys1+PhysicsPositionOffset,new[]{5000f,10f,70f});Put(entry2+8,new byte[]{0});
  var s5=ObserveNode(Read,world,node,"m60_49_54_00",pBlock,pHavok);
  if(s5.state=="live")throw new Exception("Out-of-corridor tracked position accepted");

  // 6. TOCTOU mid-read pointer mutation rejected
  mem=new(baseline);Put(entry2+8,new byte[]{0});bool mutated=false;
  byte[] MutatingRead(long at,int count){
   var data=Read(at,count);
   if(at==phys1+PhysicsPositionOffset&&!mutated){mutated=true;I64(entry1,chr1+16);}
   return data;
  }
  var s6=ObserveNode(MutatingRead,world,node,"m60_49_54_00",pBlock,pHavok);
  if(s6.state=="live")throw new Exception("TOCTOU mutated ChrSetEntry accepted");

  // 7. CSChrDataModule HP detection: alive (hp=850/1200) -> "live", killed (hp=0/1200) -> "dead"
  mem=new(baseline);Put(entry2+8,new byte[]{0});
  I64(mod1+ModulesDataOffset,data1);I64(data1+DataOwnerOffset,chr1);
  I32Put(data1+DataHpOffset,850);I32Put(data1+DataMaxHpOffset,1200);
  var s7Live=ObserveNode(Read,world,node,"m60_49_54_00",pBlock,pHavok);
  if(s7Live.state!="live")throw new Exception("CSChrDataModule alive enemy not reported live");
  I32Put(data1+DataHpOffset,0);
  var s7Dead=ObserveNode(Read,world,node,"m60_49_54_00",pBlock,pHavok);
  if(s7Dead.state!="dead"||s7Dead.entityId!=1249540300u)throw new Exception("CSChrDataModule killed enemy (hp=0) not reported dead");

  // 8. DumpNearbyEntities enumerates loaded ChrSets, sorts by distance, and respects maxRadius & maxCount
  mem=new(baseline);
  I64(mod1+ModulesDataOffset,data1);I64(data1+DataOwnerOffset,chr1);
  I32Put(data1+DataHpOffset,850);I32Put(data1+DataMaxHpOffset,1200);
  var dumpAll=DumpNearbyEntities(Read,world,"m60_49_54_00",pBlock,pHavok,200f,64,"req-1");
  if(dumpAll.entities.Length!=2||dumpAll.entities[0].entityId!=1249540300u||dumpAll.entities[0].hp!=850||dumpAll.entities[0].maxHp!=1200||dumpAll.entities[1].entityId!=1249540301u)
   throw new Exception("DumpNearbyEntities failed to enumerate/sort both mock entities");
  var dumpOne=DumpNearbyEntities(Read,world,"m60_49_54_00",pBlock,pHavok,200f,1,"req-2");
  if(dumpOne.entities.Length!=1||!dumpOne.truncated)throw new Exception("DumpNearbyEntities maxCount/truncated check failed");
  var dumpTight=DumpNearbyEntities(Read,world,"m60_49_54_00",pBlock,pHavok,47f,64,"req-3");
  if(dumpTight.entities.Length!=1||dumpTight.entities[0].entityId!=1249540300u)throw new Exception("DumpNearbyEntities radius filter failed");

  Console.WriteLine("7 live tracked target reader, HP state, identity checks + DumpNearbyEntities checks passed");
 }

 internal sealed record NearbyEntity(uint entityId,int npcId,int? hp,int? maxHp,bool isDead,byte loadStatus,string map,float[] worldPos,float distanceM);
 internal sealed record NearbyEntitiesDump(string schema,string? id,DateTimeOffset at,string map,float[] playerWorld,float radius,int scanned,bool truncated,NearbyEntity[] entities);

 static void CollectChrSetEntries(Func<long,int,byte[]> read,long chrSet,List<long> entries,HashSet<long> seenEntries){
  if(!Pointer(chrSet))return;
  var mapBase=chrSet+ChrSetEntityMapOffset;
  var head=P(read,mapBase+0x08);
  if(!Pointer(head))return;
  var size=U64(read,mapBase+0x10);
  if(size==0||size>50000)return;
  var root=P(read,head+0x08);
  if(!Pointer(root)||root==head)return;
  var stack=new Stack<long>();
  var seenNodes=new HashSet<long>();
  stack.Push(root);
  while(stack.Count>0&&seenNodes.Count<50000&&entries.Count<100000){
   var cur=stack.Pop();
   if(!Pointer(cur)||cur==head||!seenNodes.Add(cur))continue;
   byte[] node;
   try{node=read(cur,0x30);}catch{continue;}
   if(node[0x19]!=0)continue;
   var entry=BitConverter.ToInt64(node,0x28);
   if(Pointer(entry)&&seenEntries.Add(entry))entries.Add(entry);
   var left=BitConverter.ToInt64(node,0x00);
   var right=BitConverter.ToInt64(node,0x10);
   if(Pointer(right)&&right!=head)stack.Push(right);
   if(Pointer(left)&&left!=head)stack.Push(left);
  }
 }

 internal static NearbyEntitiesDump DumpNearbyEntities(Func<long,int,byte[]> read,long worldChrMan,string currentMap,float[] playerBlock,float[] playerReferenceHavok,float maxRadius=200f,int maxCount=64,string? requestId=null){
  maxRadius=float.IsFinite(maxRadius)?Math.Clamp(maxRadius,10f,500f):200f;
  maxCount=Math.Clamp(maxCount,1,256);
  var pWorld=ToWorld(currentMap,playerBlock);
  var entryPtrs=new List<long>();
  var seenEntries=new HashSet<long>();
  var visitedSets=new HashSet<long>();
  var openSet=worldChrMan+OpenFieldChrSetOffset;
  if(visitedSets.Add(openSet))try{CollectChrSetEntries(read,openSet,entryPtrs,seenEntries);}catch{}
  try{
   var count=Math.Min(U32(read,worldChrMan+ChrSetHolderCountOffset),(uint)MaxChrSets);
   if(count>0){
    var ptrBytes=read(worldChrMan+ChrSetsOffset,(int)count*8);
    for(int i=0;i<count;i++){
     var chrSet=BitConverter.ToInt64(ptrBytes,i*8);
     if(!Pointer(chrSet)||!visitedSets.Add(chrSet))continue;
     try{CollectChrSetEntries(read,chrSet,entryPtrs,seenEntries);}catch{}
    }
   }
  }catch{}
  var seenChr=new HashSet<long>();
  var found=new List<NearbyEntity>();
  int scanned=0;
  foreach(var entry in entryPtrs){
   scanned++;
   try{
    var eb=read(entry,0x10);
    var chr=BitConverter.ToInt64(eb,0);
    var loadStatus=eb[8];
    if(!Pointer(chr)||loadStatus==0||loadStatus>4||!seenChr.Add(chr))continue;
    var eid=U32(read,chr+ChrInsEventEntityIdOffset);
    var npcId=I32(read,chr+ChrInsNpcIdOffset);
    if(npcId<0||npcId>99999999)continue;
    var modules=P(read,chr+ChrInsModulesOffset);
    if(!Pointer(modules))continue;
    int? hp=null,maxHp=null;bool isDead=false;
    var dataMod=P(read,modules+ModulesDataOffset);
    if(Pointer(dataMod)&&P(read,dataMod+DataOwnerOffset)==chr){
     var h=I32(read,dataMod+DataHpOffset);var mh=I32(read,dataMod+DataMaxHpOffset);
     if(mh>=0&&mh<=5_000_000&&h>=-1_000_000&&h<=mh+100_000){hp=h;maxHp=mh;isDead=mh>0&&h<=0;}
    }
    var physics=P(read,modules+ModulesPhysicsOffset);
    if(!Pointer(physics)||P(read,physics+PhysicsOwnerOffset)!=chr)continue;
    var havok=Vec(read(physics+PhysicsPositionOffset,12));
    var ec=read(entry,0x10);
    if(BitConverter.ToInt64(ec,0)!=chr||ec[8]!=loadStatus||U32(read,chr+ChrInsEventEntityIdOffset)!=eid||P(read,chr+ChrInsModulesOffset)!=modules||P(read,modules+ModulesPhysicsOffset)!=physics||P(read,physics+PhysicsOwnerOffset)!=chr)continue;
    var wp=ConvertHavokToWorld(currentMap,playerBlock,playerReferenceHavok,havok);
    float dx=wp[0]-pWorld[0],dy=wp[1]-pWorld[1],dz=wp[2]-pWorld[2];
    float dist=MathF.Sqrt(dx*dx+dy*dy+dz*dz);
    if(!float.IsFinite(dist)||dist>maxRadius)continue;
    found.Add(new NearbyEntity(eid,npcId,hp,maxHp,isDead,loadStatus,currentMap,new[]{MathF.Round(wp[0],2),MathF.Round(wp[1],2),MathF.Round(wp[2],2)},MathF.Round(dist,2)));
   }catch{}
  }
  var ordered=found.OrderBy(e=>e.distanceM).ToArray();
  bool truncated=ordered.Length>maxCount;
  return new NearbyEntitiesDump("nearby-entities/v1",requestId,DateTimeOffset.UtcNow,currentMap,new[]{MathF.Round(pWorld[0],2),MathF.Round(pWorld[1],2),MathF.Round(pWorld[2],2)},maxRadius,scanned,truncated,truncated?ordered[..maxCount]:ordered);
 }
}
