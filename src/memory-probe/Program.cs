using System.Diagnostics;
using System.Reflection.PortableExecutable;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;

// Independent read-only probe. Patterns/position offsets researched from SoulSplitter:
// https://github.com/FrankvdStam/SoulSplitter/blob/main/src/SoulMemory/EldenRing/EldenRing.cs
// Alternative GameDataMan signature from:
// https://github.com/egormagurin/EldenRingMap/blob/main/tools/live_memory.py
// No remote code execution, injection, debug privileges, writes, or game input.
internal static class Program {
 sealed record CachedPattern(long hitRva,long globalRva,string pattern);
 sealed record ProbeCache(int schemaVersion,int processId,long processStartUtcTicks,string exePath,long exeLength,long exeLastWriteUtcTicks,string exeHash,CachedPattern world,CachedPattern data,CachedPattern flag,CachedPattern? menu,CachedPattern? remo,CachedPattern? fe,CachedPattern? geometry,CachedPattern? liveGeometry);
 const int CacheSchemaVersion=2;
 static string CachePath=>Path.Combine(Path.GetTempPath(),"witcherguide-probe-cache-v2.json");
 static byte?[] ParsePattern(string pattern)=>pattern.Split(' ').Select(s=>s=="?"?(byte?)null:Convert.ToByte(s,16)).ToArray();
 internal static bool PatternMatchesBytes(ReadOnlySpan<byte> slice,string pattern){
  var p=ParsePattern(pattern);if(slice.Length<p.Length)return false;
  for(var j=0;j<p.Length;j++)if(p[j] is byte b&&slice[j]!=b)return false;
  return true;
 }
 internal static bool PatternAllowed(string? actual,string expected,string? alt=null)=>!string.IsNullOrWhiteSpace(actual)&&(string.Equals(actual,expected,StringComparison.Ordinal)||(!string.IsNullOrEmpty(alt)&&string.Equals(actual,alt,StringComparison.Ordinal)));
 static bool VerifyCached(Reader reader,long baseAddress,CachedPattern? c,string expectedPattern,string? altPattern=null){
  if(c==null||c.hitRva<=0||c.globalRva<=0||!PatternAllowed(c.pattern,expectedPattern,altPattern))return false;
  try{
   var p=ParsePattern(c.pattern);if(p.Length<7)return false;
   var slice=reader.Read(baseAddress+c.hitRva,p.Length);
   for(var j=0;j<p.Length;j++)if(p[j] is byte b&&slice[j]!=b)return false;
   var resolved=checked(baseAddress+c.hitRva+7+BitConverter.ToInt32(slice,3));
   return resolved==baseAddress+c.globalRva;
  }catch{return false;}
 }
 static ProbeCache? TryLoadCache(int pid,long startTicks,string exePath,long exeLen,long exeMtimeTicks){
  try{
   if(!File.Exists(CachePath))return null;
   var c=JsonSerializer.Deserialize<ProbeCache>(File.ReadAllText(CachePath));
   if(c==null||c.schemaVersion!=CacheSchemaVersion||c.processId!=pid||c.processStartUtcTicks!=startTicks||c.exeLength!=exeLen||c.exeLastWriteUtcTicks!=exeMtimeTicks||!string.Equals(c.exePath,exePath,StringComparison.OrdinalIgnoreCase)||!KnownBuilds.Has(c.exeHash))return null;
   return c;
  }catch{return null;}
 }
 static void SaveCache(ProbeCache cache){
  try{
   var tmp=CachePath+"."+Environment.ProcessId+".tmp";
   File.WriteAllText(tmp,JsonSerializer.Serialize(cache));
   File.Move(tmp,CachePath,true);
  }catch{}
 }
 static int Main(string[] args) {
  try {
   if(args.Contains("--self-test")){SelfTest();PresentationState.Tests();EventFlags.Tests();LiveGeometry.Tests();GroundLoot.Tests();LiveAnimatedAssets.Tests();LiveTrackedTargets.Tests();LiveMotion.Tests();PreparationState.Tests();return 0;}
   if(!args.Contains("--read-only"))throw new Exception("Explicit --read-only is required.");
   if(Process.GetProcesses().Any(p=>p.ProcessName.StartsWith("EasyAntiCheat",StringComparison.OrdinalIgnoreCase)))throw new Exception("EAC is running; no process attachment attempted.");
   var games=KnownBuilds.LiveGames();if(games.Length!=1){foreach(var g in games)g.Dispose();throw new Exception("Expected exactly one Elden Ring process.");}
   using var game=games[0];var module=game.MainModule??throw new Exception("Module unavailable");
   var exePath=module.FileName;var exeInfo=new FileInfo(exePath);var startUtc=game.StartTime.ToUniversalTime();
   using var file=File.OpenRead(exePath);using var pe=new PEReader(file);
   var sections=pe.PEHeaders.SectionHeaders.Where(s=>s.Name==".text").ToArray();
   if(sections.Length==0||sections.Sum(s=>(long)s.VirtualSize)>128*1024*1024)throw new Exception("Unsupported text section size");
   using var reader=new Reader(game.Id);var baseAddress=module.BaseAddress.ToInt64();
   (int rva,byte[] bytes)[]? texts=null;
   (int rva,byte[] bytes)[] EnsureTexts()=>texts??=sections.Select(s=>(rva:s.VirtualAddress,bytes:reader.Read(baseAddress+s.VirtualAddress,s.VirtualSize))).ToArray();
   var worldPattern="48 8B 35 ? ? ? ? 48 85 F6 ? ? BB 01 00 00 00 89 5C 24 20 48 8B B6";
   var dataPattern="48 8B 05 ? ? ? ? 48 8D 4D C0 41 B8 10 00 00 00 48 8B 10 48 83 C2 1C";
   var dataAltPattern="48 8B 05 ? ? ? ? 48 85 C0 74 05 48 8B 40 58 C3 C3";
   var flagPattern="48 8B 3D ? ? ? ? 48 85 FF ? ? 32 C0 E9";
   var menuPattern="48 8B 05 ? ? ? ? 33 DB 48 89 74 24";
   var remoPattern="48 8B 0D ? ? ? ? 48 85 C9 74 18 BE 01 00 00 00 89 74 24 20 E8";
   var fePattern="48 8B 05 ? ? ? ? 48 85 C0 74 11 8B 80 3C 65 00 00";
   var geometryPattern="48 8B 3D ? ? ? ? 33 F6 48 85 FF 74 ? 48 8B CF E8 ? ? ? ? 4C 8B 07";
   var liveGeometryPattern="48 8B 0D ? ? ? ? 48 8D 53 10 E8 ? ? ? ? 4C 8B E8";
   (long global,long hitRva) FindWithHit(string pattern){var hits=EnsureTexts().SelectMany(t=>Scan(t.bytes,pattern).Select(i=>(rva:(long)t.rva+i,addr:baseAddress+t.rva+i))).Distinct().ToArray();if(hits.Length!=1)throw new Exception($"Signature expected one match, got {hits.Length}: {pattern}");var hit=hits[0];return (checked(hit.addr+7+reader.Int(hit.addr+3)),hit.rva);}
   long Find(string pattern)=>FindWithHit(pattern).global;
   var isCaptureMode=args.Contains("--capture-menu")||args.Contains("--capture-geometry")||args.Contains("--capture-itemlots")||args.Contains("--capture-enemy-lots")||args.Contains("--capture-shops")||args.Contains("--capture-flags");
   long worldGlobal=0,dataGlobal=0,flagGlobal=0,menuGlobal=0,remoGlobal=0,feGlobal=0,geometryGlobal=0,liveGeometryGlobal=0;
   string? exeHash=null;
   var cacheHit=false;
   if(!isCaptureMode&&TryLoadCache(game.Id,startUtc.Ticks,exePath,exeInfo.Length,exeInfo.LastWriteTimeUtc.Ticks) is {} cached
      &&VerifyCached(reader,baseAddress,cached.world,worldPattern)
      &&VerifyCached(reader,baseAddress,cached.data,dataPattern,dataAltPattern)
      &&VerifyCached(reader,baseAddress,cached.flag,flagPattern)
      &&(cached.menu==null||VerifyCached(reader,baseAddress,cached.menu,menuPattern))
      &&(cached.remo==null||VerifyCached(reader,baseAddress,cached.remo,remoPattern))
      &&(cached.fe==null||VerifyCached(reader,baseAddress,cached.fe,fePattern))
      &&(cached.geometry==null||VerifyCached(reader,baseAddress,cached.geometry,geometryPattern))
      &&(cached.liveGeometry==null||VerifyCached(reader,baseAddress,cached.liveGeometry,liveGeometryPattern))){
    exeHash=cached.exeHash;
    worldGlobal=baseAddress+cached.world.globalRva;
    dataGlobal=baseAddress+cached.data.globalRva;
    flagGlobal=baseAddress+cached.flag.globalRva;
    menuGlobal=cached.menu!=null?baseAddress+cached.menu.globalRva:0;
    remoGlobal=cached.remo!=null?baseAddress+cached.remo.globalRva:0;
    feGlobal=cached.fe!=null?baseAddress+cached.fe.globalRva:0;
    geometryGlobal=cached.geometry!=null?baseAddress+cached.geometry.globalRva:0;
    liveGeometryGlobal=cached.liveGeometry!=null?baseAddress+cached.liveGeometry.globalRva:0;
    cacheHit=true;
   }
   if(!cacheHit){
    if(args.Contains("--capture-menu")){file.Position=0;if(!KnownBuilds.Has(Convert.ToHexString(SHA256.HashData(file))))throw new Exception("Unverified menu build");var slot=Find(menuPattern);Console.WriteLine(Convert.ToHexString(reader.Read(reader.Pointer(slot),0x900)));return 0;}
    var wFound=FindWithHit(worldPattern);worldGlobal=wFound.global;
    string usedDataPattern=dataPattern;(long global,long hitRva) dFound;
    try{dFound=FindWithHit(dataPattern);}catch{usedDataPattern=dataAltPattern;dFound=FindWithHit(dataAltPattern);}
    dataGlobal=dFound.global;
    var fFound=FindWithHit(flagPattern);flagGlobal=fFound.global;
    if(args.Contains("--capture-geometry")){file.Position=0;var geometryHash=Convert.ToHexString(SHA256.HashData(file));if(!KnownBuilds.Has(geometryHash))throw new Exception("Unverified geometry build");var captureGeometryGlobal=Find("48 8B 3D ? ? ? ? 33 F6 48 85 FF 74 ? 48 8B CF E8 ? ? ? ? 4C 8B 07");Console.WriteLine(JsonSerializer.Serialize(new{at=DateTimeOffset.UtcNow,exeHash=geometryHash,geometry=GeometryPickups.Capture(reader,captureGeometryGlobal)}));return 0;}
    if(args.Contains("--capture-itemlots")||args.Contains("--capture-enemy-lots")||args.Contains("--capture-shops")){
     file.Position=0;var hash=Convert.ToHexString(SHA256.HashData(file));
     if(!KnownBuilds.Has(hash))throw new Exception("Unverified item lot build");
     var global=Find("48 8B 0D ? ? ? ? 48 85 C9 0F 84 ? ? ? ? 45 33 C0 BA 90");
     Console.WriteLine(JsonSerializer.Serialize(new{exeHash=hash,at=DateTimeOffset.UtcNow,access="read_only",table=args.Contains("--capture-shops")?ShopRows.Capture(reader,global):ItemLots.Capture(reader,global,args.Contains("--capture-enemy-lots"))}));return 0;
    }
    if(args.Contains("--capture-flags")){file.Position=0;var captureHash=Convert.ToHexString(SHA256.HashData(file));Console.WriteLine(JsonSerializer.Serialize(new{processId=game.Id,processStart=startUtc,exeHash=captureHash,snapshot=EventFlags.Capture(reader.Read,reader.Pointer(flagGlobal))}));return 0;}
    file.Position=0;exeHash=Convert.ToHexString(SHA256.HashData(file));
    CachedPattern? cMenu=null,cRemo=null,cFe=null,cGeo=null,cLiveGeo=null;
    if(KnownBuilds.Has(exeHash)){
     try{var m=FindWithHit(menuPattern);menuGlobal=m.global;cMenu=new(m.hitRva,m.global-baseAddress,menuPattern);}catch{}
     try{var r=FindWithHit(remoPattern);remoGlobal=r.global;cRemo=new(r.hitRva,r.global-baseAddress,remoPattern);}catch{}
     try{var fe=FindWithHit(fePattern);feGlobal=fe.global;cFe=new(fe.hitRva,fe.global-baseAddress,fePattern);}catch{}
     try{var g=FindWithHit(geometryPattern);geometryGlobal=g.global;cGeo=new(g.hitRva,g.global-baseAddress,geometryPattern);}catch{}
     try{var lg=FindWithHit(liveGeometryPattern);liveGeometryGlobal=lg.global;cLiveGeo=new(lg.hitRva,lg.global-baseAddress,liveGeometryPattern);}catch{}
     SaveCache(new ProbeCache(CacheSchemaVersion,game.Id,startUtc.Ticks,exePath,exeInfo.Length,exeInfo.LastWriteTimeUtc.Ticks,exeHash,
      new(wFound.hitRva,wFound.global-baseAddress,worldPattern),
      new(dFound.hitRva,dFound.global-baseAddress,usedDataPattern),
      new(fFound.hitRva,fFound.global-baseAddress,flagPattern),
      cMenu,cRemo,cFe,cGeo,cLiveGeo));
    }
   }
   var flagIds=new uint[]{50,6001,60100,60110,60120,60130,73011,73103,30110800,31030800,520030,520330};
   var flagOption=Array.IndexOf(args,"--flags");if(flagOption>=0){flagIds=args[flagOption+1].Split(',').Select(uint.Parse).Distinct().ToArray();if(flagIds.Length>EventFlags.MaxBatch)throw new Exception("Too many flags requested");}
   var geometryIds=Array.Empty<string>();var baseFlags=flagIds;var flagsFileOption=Array.IndexOf(args,"--flags-file");
   void LoadRequested(){
    var requested=JsonSerializer.Deserialize<string[]>(File.ReadAllText(args[flagsFileOption+1]))??Array.Empty<string>();
    if(requested.Length>EventFlags.MaxBatch)throw new Exception("Flag catalog exceeds capacity: "+requested.Length+" / "+EventFlags.MaxBatch);
    var next=baseFlags.Concat(requested.Where(x=>!x.StartsWith("geo|")).Select(uint.Parse)).Distinct().ToArray();
    if(next.Length>EventFlags.MaxBatch)throw new Exception("Merged flag catalog exceeds capacity: "+next.Length+" / "+EventFlags.MaxBatch);
    flagIds=next;geometryIds=requested.Where(x=>x.StartsWith("geo|")).Select(x=>x[4..]).Distinct().ToArray();
   }
   if(flagsFileOption>=0)LoadRequested();
   var duration=5;var at=Array.IndexOf(args,"--seconds");if(at>=0)duration=Math.Clamp(int.Parse(args[at+1]),1,60);
   Console.WriteLine(JsonSerializer.Serialize(new {type="attachment",processId=game.Id,processStart=startUtc,access="PROCESS_QUERY_INFORMATION | PROCESS_VM_READ",mask="0x0410",flagCapacity=EventFlags.MaxBatch,exeHash,fileVersion=module.FileVersionInfo.FileVersion,worldGlobalRva=worldGlobal-baseAddress,dataGlobalRva=dataGlobal-baseAddress,flagGlobalRva=flagGlobal-baseAddress,rvaCacheHit=cacheHit,positionValidation="current_build_owner_checked",positionSource="current_block_position",persistentWrites=false}));
   LiveGeometry? liveGeometry=null;
   var animatedPath=Path.GetFullPath(Path.Combine(AppContext.BaseDirectory,"../data/guides/moving-passages.json"));var animatedOption=Array.IndexOf(args,"--animated-catalog");if(animatedOption>=0)animatedPath=args[animatedOption+1];var animatedAssets=File.Exists(animatedPath)?new LiveAnimatedAssets(animatedPath):null;
   var trackedPath=Path.GetFullPath(Path.Combine(AppContext.BaseDirectory,"../data/guides/live-tracked-targets.json"));var trackedOption=Array.IndexOf(args,"--tracked-catalog");if(trackedOption>=0)trackedPath=args[trackedOption+1];var trackedTargets=File.Exists(trackedPath)?new LiveTrackedTargets(trackedPath):null;
   if(flagsFileOption>=0){var path=Path.Combine(Path.GetDirectoryName(Path.GetFullPath(args[flagsFileOption+1]))!,"guides/geometry-nodes.json");var overrideAt=Array.IndexOf(args,"--geometry-catalog");if(overrideAt>=0)path=args[overrideAt+1];if(File.Exists(path))liveGeometry=new LiveGeometry(path,args.Contains("--geometry-details"));}
   var groundLoot=new GroundLoot();var until=Stopwatch.StartNew();var watch=args.Contains("--watch");var checks=0;
   var diagRoot=flagsFileOption>=0?Path.GetDirectoryName(Path.GetDirectoryName(Path.GetFullPath(args[flagsFileOption+1])))??Path.GetFullPath(Path.Combine(AppContext.BaseDirectory,"..")):Path.GetFullPath(Path.Combine(AppContext.BaseDirectory,".."));
   var nearbyReqPath=Path.Combine(diagRoot,"nearby-entities-request.json");
   var nearbyOutPath=Path.Combine(diagRoot,"nearby-entities.json");
   var lastNearbyReqId="";
   while(watch||until.Elapsed.TotalSeconds<duration) {
    try {
     if(!KnownBuilds.IsLive(game))break;
     if(flagsFileOption>=0&&checks%5==0)LoadRequested(); // Invalid updates produce unavailable, never stale coverage.
     if(checks++%100==0&&Process.GetProcesses().Any(p=>p.ProcessName.StartsWith("EasyAntiCheat",StringComparison.OrdinalIgnoreCase)))throw new InvalidOperationException("EAC became active; stopping reader.");
     var w=reader.Pointer(worldGlobal);var player=reader.Pointer(w+0x1e508);var data=reader.Pointer(dataGlobal);var playerData=reader.Pointer(data+8);
     var values=reader.Read(playerData,0x90);int I(int o)=>BitConverter.ToInt32(values,o);
     var stats=new {vigor=I(0x3c),mind=I(0x40),endurance=I(0x44),strength=I(0x48),dexterity=I(0x4c),intelligence=I(0x50),faith=I(0x54),arcane=I(0x58)};
     var motion=LiveMotion.Read(reader,player,exeHash!,out var currentPosition,out var currentBlockId,out var referenceHavok);var x=currentPosition[0];var y=currentPosition[1];var z=currentPosition[2];
     var map=currentBlockId;var level=I(0x68);var hp=I(0x10);var maxHp=I(0x14);
     if(map==-1||((uint)map>>24)==255)throw new Exception("Map not loaded (title/loading screen)");
     var flags=new Dictionary<uint,bool?>();long flagManager=0;var flagReadTimer=Stopwatch.StartNew();string? flagReadError=null;
     try{flagManager=reader.Pointer(flagGlobal);flags=EventFlags.ReadMany(reader.Read,flagManager,flagIds);if(reader.Pointer(flagGlobal)!=flagManager)foreach(var id in flagIds)flags[id]=null;}catch(Exception ex){flagReadError=ex.Message;foreach(var id in flagIds)flags[id]=null;}
     var flagsReadMs=flagReadTimer.Elapsed.TotalMilliseconds;
     var geometry=new Dictionary<string,bool?>();var geometryLiveKnown=0;string? geometryLiveError=null;
     if(geometryIds.Length>0){try{
      if(!KnownBuilds.Has(exeHash!))throw new Exception("Geometry build unsupported");
      if(geometryGlobal==0)geometryGlobal=Find("48 8B 3D ? ? ? ? 33 F6 48 85 FF 74 ? 48 8B CF E8 ? ? ? ? 4C 8B 07");
      var acquired=GeometryPickups.Capture(reader,geometryGlobal);foreach(var id in geometryIds)geometry[id]=acquired.ContainsKey(id)?true:null;
      try{if(liveGeometry==null)throw new Exception("Live geometry catalog unavailable");if(liveGeometryGlobal==0)liveGeometryGlobal=Find("48 8B 0D ? ? ? ? 48 8D 53 10 E8 ? ? ? ? 4C 8B E8");var immediate=liveGeometry.Observe(reader,liveGeometryGlobal,geometryIds.Where(id=>geometry[id]!=true));geometryLiveKnown=immediate.Count;foreach(var pair in immediate)geometry[pair.Key]=pair.Value;}catch(Exception ex){geometryLiveError=ex.Message;foreach(var id in geometryIds)if(geometry[id]!=true)geometry[id]=null;/* Keep positive persistent evidence, but failed observation is unknown. */}
     }catch(Exception ex){geometryLiveError=ex.Message;foreach(var id in geometryIds)geometry[id]=null;}}
     if(level<1||level>713||maxHp<1||maxHp>100000||hp<0||hp>maxHp||!float.IsFinite(x)||!float.IsFinite(y)||!float.IsFinite(z)||Math.Abs(x)>100000||Math.Abs(y)>100000||Math.Abs(z)>100000)throw new Exception("Sanity validation failed");
     var currentMap=$"m{(map>>24)&255:D2}_{(map>>16)&255:D2}_{(map>>8)&255:D2}_{map&255:D2}";
     var movingPassages=Array.Empty<LiveAnimatedAssets.Pose>();string? movingPassageError=null;
     if(animatedAssets?.Relevant(currentMap)==true){try{
      if(!KnownBuilds.Has(exeHash!))throw new Exception("Animated asset build unsupported");
      if(liveGeometryGlobal==0)liveGeometryGlobal=Find("48 8B 0D ? ? ? ? 48 8D 53 10 E8 ? ? ? ? 4C 8B E8");
      movingPassages=animatedAssets.Observe(reader,liveGeometryGlobal,baseAddress,module.ModuleMemorySize,currentMap);
     }catch(Exception ex){movingPassageError=ex.Message;movingPassages=animatedAssets.Unavailable(currentMap,ex.Message);}}
     var liveTracked=Array.Empty<LiveTrackedTargets.Sample>();string? liveTrackedError=null;
     if(trackedTargets?.Relevant(currentMap)==true){try{
      if(!KnownBuilds.Has(exeHash!))throw new Exception("Live tracked targets build unsupported");
      liveTracked=trackedTargets.Observe(reader,w,currentMap,currentPosition,referenceHavok);
     }catch(Exception ex){liveTrackedError=ex.Message;liveTracked=trackedTargets.Unavailable(currentMap,ex.Message);}}
     if(File.Exists(nearbyReqPath)&&KnownBuilds.Has(exeHash!)){
      try{
       using var reqDoc=JsonDocument.Parse(File.ReadAllText(nearbyReqPath));
       var rr=reqDoc.RootElement;
       var reqId=rr.TryGetProperty("id",out var idEl)?idEl.GetString()??"":"";
       if(reqId.Length>0&&reqId!=lastNearbyReqId){
        lastNearbyReqId=reqId;
        var rad=rr.TryGetProperty("radius",out var radEl)&&radEl.TryGetSingle(out var rv)?rv:200f;
        var maxN=rr.TryGetProperty("maxCount",out var mcEl)&&mcEl.TryGetInt32(out var mv)?mv:64;
        var dump=LiveTrackedTargets.DumpNearbyEntities(reader.Read,w,currentMap,currentPosition,referenceHavok,rad,maxN,reqId);
        var tmpOut=nearbyOutPath+"."+Environment.ProcessId+".tmp";
        File.WriteAllText(tmpOut,JsonSerializer.Serialize(dump));
        File.Move(tmpOut,nearbyOutPath,true);
       }
      }catch{}
     }
     var nearbyGroundLoot=groundLoot.Read(reader,baseAddress,exeHash!,currentMap,new[]{x,y,z});
     var preparation=KnownBuilds.Has(exeHash!)?PreparationState.Read(reader,playerData,player):null;
     // Recheck identity roots to reject a load transition during the read.
     if(reader.Int(player+0x6d0)!=map||reader.Pointer(worldGlobal)!=w||reader.Pointer(w+0x1e508)!=player||reader.Pointer(dataGlobal)!=data||reader.Pointer(data+8)!=playerData)throw new Exception("Snapshot changed during sampling");
     int? saveSlot=null;
     (bool known,bool online,bool remote) sessionState=(false,false,false);
     if(KnownBuilds.Has(exeHash!))try{var gameMan=reader.Pointer(baseAddress+KnownBuilds.Rva(exeHash!,0x3d6d988,0x3d709a8));var gmBlock=reader.Read(gameMan+0xac0,0x10c);var slot=BitConverter.ToInt32(gmBlock,0);if(slot>=0&&slot<=9)saveSlot=slot;sessionState=ParseSessionState(gmBlock);}catch{}
     int? clearCount=null,playthrough=null;
     if(KnownBuilds.Has(exeHash!))try{var cc=ParseClearCount(reader.Read(data+0x120,0x1a));if(cc is int c){clearCount=c;playthrough=c+1;}}catch{}
     Console.WriteLine(JsonSerializer.Serialize(new {type="sample",at=DateTimeOffset.UtcNow,elapsedMs=until.ElapsedMilliseconds,saveSlot,clearCount,playthrough,session=new{sessionState.known,sessionState.online,sessionState.remote},level,hp,maxHp,stats,ui=MenuState.Read(reader,menuGlobal),combat=CombatState.Read(reader,baseAddress,exeHash!),presentation=PresentationState.Read(reader,feGlobal,menuGlobal,remoGlobal),map=$"m{(map>>24)&255:D2}_{(map>>16)&255:D2}_{(map>>8)&255:D2}_{map&255:D2}",position=new {x,y,z},positionSource="current_block_position",motion,flags,flagsReadMs,flagsRequested=flagIds.Length,flagReadError,geometry,geometryLiveKnown,geometryLiveError,preparation,groundLoot=nearbyGroundLoot,movingPassages,movingPassageError,liveTrackedTargets=liveTracked,liveTrackedTargetError=liveTrackedError,geometryDetails=args.Contains("--geometry-details")?liveGeometry?.Details:null,validation="candidate",autoAdvanceAllowed=false}));
    }catch(InvalidOperationException){throw;}
    catch(Exception e){Console.WriteLine(JsonSerializer.Serialize(new {type="unavailable",message=e.Message,ui=MenuState.Read(reader,menuGlobal),presentation=PresentationState.Read(reader,feGlobal,menuGlobal,remoGlobal),autoAdvanceAllowed=false}));}
    var intervalAt=Array.IndexOf(args,"--interval-ms");Thread.Sleep(intervalAt>=0?Math.Clamp(int.Parse(args[intervalAt+1]),20,1000):200);
   }
   return 0;
  }catch(Exception e){Console.Error.WriteLine(JsonSerializer.Serialize(new {error=e.Message}));return 1;}
 }
 // SIMD-accelerated AOB scanner: uses ReadOnlySpan<byte>.IndexOf on first fixed byte (~5-8x faster on 100 MB .text).
 static List<int> Scan(byte[] bytes,string pattern){
  var p=ParsePattern(pattern);var hits=new List<int>();
  if(p.Length==0||bytes.Length<p.Length)return hits;
  var limit=bytes.Length-p.Length;
  if(p[0] is byte first){
   var span=bytes.AsSpan();
   var offset=0;
   while(offset<=limit){
    var rel=span.Slice(offset,limit-offset+1).IndexOf(first);
    if(rel<0)break;
    var i=offset+rel;
    var match=true;
    for(var j=1;j<p.Length;j++)if(p[j] is byte b&&bytes[i+j]!=b){match=false;break;}
    if(match)hits.Add(i);
    offset=i+1;
   }
   return hits;
  }
  for(var i=0;i<=limit;i++){var match=true;for(var j=0;j<p.Length;j++)if(p[j] is byte b&&bytes[i+j]!=b){match=false;break;}if(match)hits.Add(i);}
  return hits;
 }
 // Verified in installed eldenring.exe (2.7.2.0): RVA 0x255FE0 (GameDataMan+0x139 ? +0x130 : +0x120) and RVA 0x5EBC20 (clamp 0..9999).
 internal static int? ParseClearCount(ReadOnlySpan<byte> block){
  if(block.Length<0x1a)return null;
  var overrideFlag=block[0x19];if(overrideFlag>1)return null;
  var raw=BitConverter.ToInt32(block[..4]);var own=BitConverter.ToInt32(block.Slice(0x10,4));
  var clear=overrideFlag!=0?own:raw;
  return clear is >=0 and <=9999?clear:null;
 }
 // Verified in GameMan+0xac0..0xbcc (matching EldenSaveHotkeys Game.cs): +0xbc8 online, +0xbca remote (NPC invasion / red-sign assist / phantom guest world).
 internal static (bool known,bool online,bool remote) ParseSessionState(ReadOnlySpan<byte> gameManBlock){
  if(gameManBlock.Length<0x10b)return (false,false,false);
  var online=gameManBlock[0xbc8-0xac0];
  var remote=gameManBlock[0xbca-0xac0];
  if(online>1||remote>1)return (false,false,false);
  return (true,online!=0,remote!=0);
 }
 static void SelfTest(){
  if(Scan(new byte[]{0x48,1,3,0x48,2,3},"48 ? 03").Count!=2)throw new Exception("Wildcard test failed");
  if(Scan(new byte[]{1,2},"01 02 03").Count!=0)throw new Exception("Boundary test failed");
  if(Scan(new byte[]{1,2,3},"02 03").Single()!=1)throw new Exception("End test failed");
  if(!PatternMatchesBytes(new byte[]{0x48,0x8B,0x35,0x11,0x22,0x33,0x44},"48 8B 35 ? ? ? ?"))throw new Exception("PatternMatchesBytes positive failed");
  if(PatternMatchesBytes(new byte[]{0x48,0x8B,0x05,0x11,0x22,0x33,0x44},"48 8B 35 ? ? ? ?"))throw new Exception("PatternMatchesBytes negative failed");
  if(!PatternAllowed("48 8B 35","48 8B 35")||!PatternAllowed("ALT","MAIN","ALT")||PatternAllowed("SPOOFED","48 8B 35"))throw new Exception("PatternAllowed validation failed");
  var b=new byte[0x1a];
  if(ParseClearCount(b)!=0)throw new Exception("NG0 clearCount failed");
  BitConverter.GetBytes(2).CopyTo(b,0);if(ParseClearCount(b)!=2)throw new Exception("NG+2 clearCount failed");
  BitConverter.GetBytes(5).CopyTo(b,0x10);b[0x19]=1;if(ParseClearCount(b)!=5)throw new Exception("Multiplayer override clearCount failed");
  b[0x19]=2;if(ParseClearCount(b)!=null)throw new Exception("Invalid override byte accepted");
  b[0x19]=0;BitConverter.GetBytes(10000).CopyTo(b,0);if(ParseClearCount(b)!=null)throw new Exception("Out-of-range clearCount accepted");
  var gm=new byte[0x10c];
  if(ParseSessionState(gm)!=(true,false,false))throw new Exception("Local session state failed");
  gm[0xbca-0xac0]=1;if(ParseSessionState(gm)!=(true,false,true))throw new Exception("NPC invasion/remote session state failed");
  gm[0xbc8-0xac0]=1;if(ParseSessionState(gm)!=(true,true,true))throw new Exception("Online remote session state failed");
  gm[0xbca-0xac0]=2;if(ParseSessionState(gm).known)throw new Exception("Invalid remote byte accepted");
  Console.WriteLine("5 pattern/cache scanner tests, 5 playthrough clearCount tests, and 4 session state tests passed");
 }
}
sealed class Reader:IDisposable {
 readonly IntPtr handle;
 public Reader(int pid){handle=OpenProcess(0x0410,false,pid);if(handle==IntPtr.Zero)throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());}
 public byte[] Read(long address,int count){if(address<0x10000||address>0x00007FFFFFFFFFFF||count<1||count>128*1024*1024)throw new Exception("Invalid read range");var data=new byte[count];if(!ReadProcessMemory(handle,(IntPtr)address,data,(nuint)count,out var read)||read!=(nuint)count)throw new Exception($"Memory read unavailable ({Marshal.GetLastWin32Error()})");return data;}
 public long Pointer(long address){var p=BitConverter.ToInt64(Read(address,8));if(p<0x10000||p>0x00007FFFFFFFFFFF)throw new Exception("Pointer unavailable (loading or not in game)");return p;}
 public int Int(long address)=>BitConverter.ToInt32(Read(address,4));
 public void Dispose()=>CloseHandle(handle);
 [DllImport("kernel32.dll",SetLastError=true)]static extern IntPtr OpenProcess(uint access,bool inherit,int pid);
 [DllImport("kernel32.dll",SetLastError=true)]static extern bool ReadProcessMemory(IntPtr process,IntPtr address,[Out]byte[] buffer,nuint size,out nuint read);
 [DllImport("kernel32.dll")]static extern bool CloseHandle(IntPtr handle);
}
