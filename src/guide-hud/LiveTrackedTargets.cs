using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace GuideTestHud;

sealed record LiveTrackedTargetSource(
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
 string liveHint,
 string unloadedHint,
 string status,
 bool patrolRouteToTerminal=false);

sealed class LiveTrackedTargetTracker {
 readonly Dictionary<string,LiveTrackedTargetSource> catalog;
 readonly Dictionary<string,(string flag,bool isEnemyDrop)> enemySteps;
 string latchedStepId="";
 float[]? latchedPosition;
 long latchedAtMs;
 const long HoldWindowMs=10000;

 public LiveTrackedTargetTracker(LiveTrackedTargetSource[] sources,Dictionary<string,(string flag,bool isEnemyDrop)>? enemyMeta=null){
  catalog=sources.Where(s=>s.status=="released").ToDictionary(s=>s.stepId);
  enemySteps=enemyMeta??LoadEnemySteps(Hud.Root);
 }

 static Dictionary<string,(string flag,bool isEnemyDrop)> LoadEnemySteps(string root){
  var dict=new Dictionary<string,(string flag,bool isEnemyDrop)>();
  try{
   var path=Path.Combine(root,"data/guides/world-marker-targets.json");
   if(!File.Exists(path))return dict;
   using var d=JsonDocument.Parse(File.ReadAllText(path));
   foreach(var t in d.RootElement.GetProperty("targets").EnumerateArray()){
    var sid=t.GetProperty("stepId").GetString()??"";
    var flag=t.GetProperty("flag").GetString()??"";
    var src=t.GetProperty("sourceId").GetString()??"";
    var kind=t.GetProperty("kind").GetString()??"";
    if(sid.Length==0||flag.Length==0)continue;
    bool isEnemy=src.Contains(":enemy:",StringComparison.Ordinal)||src.Contains(":actor:",StringComparison.Ordinal)&&kind is "item" or "enemy-guaranteed";
    if(isEnemy&&!dict.ContainsKey(sid))dict[sid]=(flag,true);
   }
  }catch{}
  return dict;
 }

 public static LiveTrackedTargetSource[] Load()=>Load(Hud.Root);
 public static LiveTrackedTargetSource[] Load(string root){
  var path=Path.Combine(root,"data/guides/live-tracked-targets.json");
  if(!File.Exists(path))return Array.Empty<LiveTrackedTargetSource>();
  using var d=JsonDocument.Parse(File.ReadAllText(path));
  return d.RootElement.GetProperty("targets").Deserialize<LiveTrackedTargetSource[]>()??Array.Empty<LiveTrackedTargetSource>();
 }

 static float Distance(float[] a,float[] b){
  float dx=a[0]-b[0],dy=a[1]-b[1],dz=a[2]-b[2];
  return MathF.Sqrt(dx*dx+dy*dy+dz*dz);
 }

 static bool InsideCorridor(LiveTrackedTargetSource spec,float[] p)=>
  p.Length==3&&p.All(float.IsFinite)
  &&p[0]>=spec.corridorMin[0]&&p[0]<=spec.corridorMax[0]
  &&p[1]>=spec.corridorMin[1]&&p[1]<=spec.corridorMax[1]
  &&p[2]>=spec.corridorMin[2]&&p[2]<=spec.corridorMax[2];

 static bool SameWorld(string a,string b)=>
  a.Length==12&&b.Length==12&&(a==b||(a.StartsWith("m60_",StringComparison.Ordinal)&&b.StartsWith("m60_",StringComparison.Ordinal))||(a.StartsWith("m61_",StringComparison.Ordinal)&&b.StartsWith("m61_",StringComparison.Ordinal)));

 static (string map,float[] position)? FindGroundDropOrb(string targetMap,string expectedFlag,JsonElement sample){
  if(string.IsNullOrEmpty(expectedFlag)||expectedFlag=="0")return null;
  if(sample.TryGetProperty("flags",out var fl)&&fl.TryGetProperty(expectedFlag,out var fv)&&fv.ValueKind==JsonValueKind.True)return null;
  if(!sample.TryGetProperty("groundLoot",out var gl)||!gl.TryGetProperty("known",out var kn)||kn.ValueKind!=JsonValueKind.True||!gl.TryGetProperty("entries",out var entries)||entries.ValueKind!=JsonValueKind.Array)return null;
  foreach(var item in entries.EnumerateArray()){
   var flag=item.TryGetProperty("flag",out var fe)?fe.GetString()??"":"";
   if(flag!=expectedFlag)continue;
   var mp=item.TryGetProperty("map",out var me)?me.GetString()??"":"";
   if(!SameWorld(mp,targetMap))continue;
   if(!item.TryGetProperty("position",out var pe)||pe.ValueKind!=JsonValueKind.Array)continue;
   var pos=pe.EnumerateArray().Select(v=>v.GetSingle()).ToArray();
   if(pos.Length==3&&pos.All(float.IsFinite))return (mp,pos);
  }
  return null;
 }

 public WorldTarget[] Resolve(WorldTarget[] targets,JsonElement sample,out string hint,out bool isLive,long? nowOverrideMs=null){
  hint="";isLive=false;
  if(targets.Length==0||targets[0].kind is "visit_entry" or "walk_return" or "entrance" or "exit"){
   latchedStepId="";latchedPosition=null;return targets;
  }
  var stepId=targets[0].id;
  // 1. Ticket 20261127-153930-c8adc1ed: if the target enemy has already been killed and its unpicked loot orb is on the ground
  // (potentially far from spawn after chasing the player), redirect navigation straight to the actual ground loot orb!
  if(enemySteps.TryGetValue(stepId,out var em)&&FindGroundDropOrb(targets[0].map,em.flag,sample) is {} dropOrb){
   latchedStepId=stepId;latchedPosition=(float[])dropOrb.position.Clone();latchedAtMs=nowOverrideMs??Environment.TickCount64;
   hint="实时检测：目标敌人已击杀，掉落物光球在另一位置，已自动重指导航至地面掉落物。";
   isLive=true;
   var dropUpdated=(WorldTarget[])targets.Clone();
   dropUpdated[0]=targets[0] with{map=dropOrb.map,position=(float[])dropOrb.position.Clone(),kind="item"};
   return dropUpdated;
  }

  // Check sample.liveTrackedTargets for both explicit live-tracked-targets.json specs AND auto-detected regional-atlas enemy drops!
  string? sampledState=null;string? sampledMap=null;float[]? sampledPos=null;
  if(sample.TryGetProperty("liveTrackedTargets",out var rows)&&rows.ValueKind==JsonValueKind.Array){
   foreach(var row in rows.EnumerateArray()){
    if(!row.TryGetProperty("stepId",out var sid)||sid.GetString()!=stepId)continue;
    sampledState=row.TryGetProperty("state",out var st)?st.GetString():null;
    sampledMap=row.TryGetProperty("map",out var mp)?mp.GetString():null;
    if(row.TryGetProperty("position",out var posEl)&&posEl.ValueKind==JsonValueKind.Array){
     var p=posEl.EnumerateArray().Select(v=>v.GetSingle()).ToArray();
     if(p.Length==3&&p.All(float.IsFinite))sampledPos=p;
    }
    break;
   }
  }

  if(!catalog.TryGetValue(stepId,out var spec)){
   // Auto-tracked guaranteed enemy drop (not in live-tracked-targets.json): handle dead / displaced live enemy!
   if(enemySteps.ContainsKey(stepId)){
    if(sampledState=="dead"){
     latchedStepId="";latchedPosition=null;
     hint="实时检测：目标敌人已击杀，当前附近未见掉落物光球；若尚未拾取，请就近坐赐福刷新重生。";
     return targets;
    }
    if(sampledState=="live"&&sampledPos!=null&&!string.IsNullOrEmpty(sampledMap)&&SameWorld(sampledMap!,targets[0].map)){
     var nowAuto=nowOverrideMs??Environment.TickCount64;
     if(latchedStepId!=stepId||latchedPosition==null||Distance(latchedPosition,sampledPos)>=6f){
      latchedStepId=stepId;latchedPosition=(float[])sampledPos.Clone();
     }
     latchedAtMs=nowAuto;
     hint="实时检测：已锁定目标敌人当前存活位置，击败后拾取掉落物。";
     isLive=true;
     var autoUpd=(WorldTarget[])targets.Clone();
     autoUpd[0]=targets[0] with{map=sampledMap!,position=(float[])latchedPosition.Clone(),kind="item"};
     return autoUpd;
    }
   }
   latchedStepId="";latchedPosition=null;return targets;
  }

  var nowMs=nowOverrideMs??Environment.TickCount64;
  float[]? livePos=null;
  if(sampledState=="live"&&sampledMap==spec.world&&sampledPos!=null&&InsideCorridor(spec,sampledPos)){
   livePos=sampledPos;
  }
  if(spec.patrolRouteToTerminal){
   hint=livePos!=null?spec.liveHint:spec.unloadedHint;
   isLive=false;
   return targets;
  }
  if(sampledState=="dead"){
   latchedStepId="";latchedPosition=null;
   hint="实时检测：目标敌人已击杀，当前附近未见掉落物光球；若尚未拾取，请就近坐赐福刷新重生。";
   isLive=false;
   var deadFallback=(WorldTarget[])targets.Clone();
   deadFallback[0]=targets[0] with{map=spec.map,position=(float[])spec.spawnPosition.Clone()};
   return deadFallback;
  }
  if(livePos!=null){
   if(latchedStepId!=spec.stepId||latchedPosition==null||Distance(latchedPosition,livePos)>=spec.replanThresholdMeters){
    latchedStepId=spec.stepId;
    latchedPosition=(float[])livePos.Clone();
   }
   latchedAtMs=nowMs;
   hint=spec.liveHint;
   isLive=true;
   var updated=(WorldTarget[])targets.Clone();
   updated[0]=targets[0] with{map=spec.world,position=(float[])latchedPosition.Clone(),kind="item"};
   return updated;
  }
  if(latchedStepId==spec.stepId&&latchedPosition!=null&&nowMs-latchedAtMs<=HoldWindowMs){
   hint=spec.liveHint;
   isLive=true;
   var held=(WorldTarget[])targets.Clone();
   held[0]=targets[0] with{map=spec.world,position=(float[])latchedPosition.Clone(),kind="item"};
   return held;
  }
  latchedStepId="";latchedPosition=null;
  hint=spec.unloadedHint;
  isLive=false;
  var fallback=(WorldTarget[])targets.Clone();
  fallback[0]=targets[0] with{map=spec.map,position=(float[])spec.spawnPosition.Clone()};
  return fallback;
 }

 public static void Validate(GuideLibrary library,string root){
  var path=Path.Combine(root,"data/guides/live-tracked-targets.json");
  if(!File.Exists(path))return;
  using var d=JsonDocument.Parse(File.ReadAllText(path));
  var rows=d.RootElement.GetProperty("targets").EnumerateArray().ToArray();
  if(d.RootElement.GetProperty("schemaVersion").GetInt32()!=1||rows.Length>64)
   throw new Exception("实时追踪目标目录版本或容量无效");
  using var manifest=JsonDocument.Parse(File.ReadAllText(Path.Combine(root,"data/navmesh/source-manifest.json")));
  if(!string.Equals(d.RootElement.GetProperty("exeHash").GetString(),manifest.RootElement.GetProperty("exeHash").GetString(),StringComparison.OrdinalIgnoreCase))
   throw new Exception("实时追踪目标构建身份不匹配");
  var seen=new HashSet<string>();
  foreach(var row in rows){
   var spec=row.Deserialize<LiveTrackedTargetSource>()!;
   if(!seen.Add(spec.stepId))throw new Exception("实时追踪目标重复："+spec.stepId);
   if(spec.status!="released"||spec.world.Length!=12||spec.map.Length!=12||spec.primaryEntityId==0||spec.primaryNpcId<=0
    ||spec.spawnPosition.Length!=3||spec.corridorMin.Length!=3||spec.corridorMax.Length!=3
    ||spec.spawnPosition.Concat(spec.corridorMin).Concat(spec.corridorMax).Any(v=>!float.IsFinite(v))
    ||Enumerable.Range(0,3).Any(i=>spec.corridorMin[i]>=spec.corridorMax[i])
    ||!float.IsFinite(spec.replanThresholdMeters)||spec.replanThresholdMeters<1||spec.replanThresholdMeters>100
    ||string.IsNullOrWhiteSpace(spec.liveHint)||string.IsNullOrWhiteSpace(spec.unloadedHint)||!row.TryGetProperty("source",out _))
    throw new Exception("实时追踪目标定义无效："+spec.stepId);
   if(!library.modules.SelectMany(m=>m.steps).Any(s=>s.id==spec.stepId&&s.status=="ready"))
    throw new Exception("实时追踪目标引用未知步骤："+spec.stepId);
  }
 }

 public static void Tests(){
  var spec=new LiveTrackedTargetSource(
   "native.pickup.1049547900","m60_00_00_00","m60_12_13_02",
   1249540300u,110,1249540301u,100,
   new[]{-108.831f,1322.962f,215.465f},
   new[]{12345f,1260f,13744f},new[]{12718f,1364f,14305f},
   8f,"live-hint","unloaded-hint","released");
  var enemyMeta=new Dictionary<string,(string flag,bool isEnemyDrop)>{{"native.pickup.1035547980",("1035547980",true)}};
  var tracker=new LiveTrackedTargetTracker(new[]{spec},enemyMeta);
  var orig=new[]{new WorldTarget(spec.stepId,spec.map,new[]{-206.305f,1316.642f,168.24f},"item")};

  // 1. Unloaded falls back to spawnPosition
  var unloaded=JsonSerializer.SerializeToElement(new{liveTrackedTargets=new[]{new{stepId=spec.stepId,map=spec.world,position=(float[]?)null,state="not_loaded"}}});
  var r0=tracker.Resolve(orig,unloaded,out var h0,out var l0,1000);
  if(l0||h0!="unloaded-hint"||!r0[0].position.SequenceEqual(spec.spawnPosition))throw new Exception("Unloaded tracked target did not fall back to carriage spawn");

  // 2. Live locks immediately
  var live1=JsonSerializer.SerializeToElement(new{liveTrackedTargets=new[]{new{stepId=spec.stepId,map=spec.world,position=new[]{12560f,1315f,13960f},state="live"}}});
  var r1=tracker.Resolve(orig,live1,out var h1,out var l1,2000);
  if(!l1||h1!="live-hint"||r1[0].map!=spec.world||r1[0].position[2]!=13960f)throw new Exception("Live tracked target failed to lock");

  // 3. Small movement (< 8m) keeps latched position to avoid planner thrash
  var live2=JsonSerializer.SerializeToElement(new{liveTrackedTargets=new[]{new{stepId=spec.stepId,map=spec.world,position=new[]{12560f,1315f,13965f},state="live"}}});
  var r2=tracker.Resolve(orig,live2,out _,out var l2,4000);
  if(!l2||r2[0].position[2]!=13960f)throw new Exception("Live tracked target hysteresis failed on small movement");

  // 4. Movement >= 8m updates latched position
  var live3=JsonSerializer.SerializeToElement(new{liveTrackedTargets=new[]{new{stepId=spec.stepId,map=spec.world,position=new[]{12560f,1315f,13970f},state="live"}}});
  var r3=tracker.Resolve(orig,live3,out _,out var l3,6000);
  if(!l3||r3[0].position[2]!=13970f)throw new Exception("Live tracked target failed to advance after threshold");

  // 5. Brief dropout (< 10s) holds last live position; expiry (> 10s) falls back cleanly
  var r4=tracker.Resolve(orig,unloaded,out _,out var l4,12000);
  if(!l4||r4[0].position[2]!=13970f)throw new Exception("Live tracked target hold window failed");
  var r5=tracker.Resolve(orig,unloaded,out var h5,out var l5,17000);
  if(l5||h5!="unloaded-hint"||!r5[0].position.SequenceEqual(spec.spawnPosition))throw new Exception("Expired live target did not revert to spawn");

  // 6. Out-of-corridor live position rejected
  var bad=JsonSerializer.SerializeToElement(new{liveTrackedTargets=new[]{new{stepId=spec.stepId,map=spec.world,position=new[]{1000f,1315f,13970f},state="live"}}});
  var r6=tracker.Resolve(orig,bad,out _,out var l6,18000);
  if(l6||!r6[0].position.SequenceEqual(spec.spawnPosition))throw new Exception("Out-of-corridor live position accepted by HUD");

  // 7. patrolRouteToTerminal keeps target anchored on terminal route while still updating live/unloaded hints
  var termSpec=spec with{patrolRouteToTerminal=true};
  var termTracker=new LiveTrackedTargetTracker(new[]{termSpec},enemyMeta);
  var rt0=termTracker.Resolve(orig,unloaded,out var th0,out var tl0,20000);
  var rt1=termTracker.Resolve(orig,live1,out var th1,out var tl1,21000);
  if(tl0||tl1||th0!="unloaded-hint"||th1!="live-hint"||!rt0[0].position.SequenceEqual(orig[0].position)||!rt1[0].position.SequenceEqual(orig[0].position))
   throw new Exception("Patrol-to-terminal mode mutated canonical terminal target");

  // 8. Killed enemy with groundLoot orb elsewhere redirects straight to the ground orb; dead without orb warns to rest at grace!
  var enemyOrig=new[]{new WorldTarget("native.pickup.1035547980","m60_35_54_00",new[]{98.7f,983.3f,-17.7f},"item")};
  var dropShot=JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{{"1035547980",false}},groundLoot=new{known=true,state="ready",entries=new[]{new{id="ground:2:18",source="enemy_drop",map="m60_35_54_00",position=new[]{135f,970f,-45f},flag="1035547980"}}}});
  var rdDrop=tracker.Resolve(enemyOrig,dropShot,out var hDrop,out var lDrop,22000);
  if(!lDrop||rdDrop[0].position[0]!=135f||!hDrop.Contains("掉落物光球"))throw new Exception("Enemy drop orb elsewhere did not redirect navigation target");
  var deadShot=JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{{"1035547980",false}},liveTrackedTargets=new[]{new{stepId="native.pickup.1035547980",map="m60_00_00_00",position=(float[]?)null,state="dead"}}});
  var rdDead=tracker.Resolve(enemyOrig,deadShot,out var hDead,out var lDead,23000);
  if(lDead||!hDead.Contains("坐赐福刷新"))throw new Exception("Dead enemy without ground orb did not warn player to rest at grace");

  // 9. R226 Ticket ext-20261209-182824-edcbd829: shipped native.pickup.1048557900 (Flowing Curved Sword carriage) has live tracking enabled (patrolRouteToTerminal=false)
  var shippedPath=Path.Combine(Hud.Root,"data/guides/live-tracked-targets.json");
  if(File.Exists(shippedPath)){
   using var shippedDoc=JsonDocument.Parse(File.ReadAllText(shippedPath));
   var shippedRows=shippedDoc.RootElement.GetProperty("targets").Deserialize<LiveTrackedTargetSource[]>();
   var sfSpec=shippedRows?.FirstOrDefault(t=>t.stepId=="native.pickup.1048557900");
   if(sfSpec==null||sfSpec.patrolRouteToTerminal||sfSpec.primaryEntityId!=1248550300||MathF.Abs(sfSpec.spawnPosition[0]-(-280.917f))>1f)
    throw new Exception("R226 #4 native.pickup.1048557900 must have live carriage tracking enabled with true MSB spawnPosition");
   var sfTracker=new LiveTrackedTargetTracker(new[]{sfSpec},enemyMeta);
   var sfOrig=new[]{new WorldTarget(sfSpec.stepId,sfSpec.map,sfSpec.spawnPosition,"item")};
   var sfLive=JsonSerializer.SerializeToElement(new{liveTrackedTargets=new[]{new{stepId=sfSpec.stepId,map=sfSpec.world,position=new[]{12300f,1280f,14200f},state="live"}}});
   var sfRes=sfTracker.Resolve(sfOrig,sfLive,out _,out var sfIsLive,24000);
   if(!sfIsLive||sfRes[0].map!=sfSpec.world||sfRes[0].position[2]!=14200f)
    throw new Exception("R226 #4 native.pickup.1048557900 failed to lock onto live carriage position");
  }

  Console.WriteLine("10 HUD live tracked target & enemy drop resolver checks passed");
 }
}
