using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace GuideTestHud;
sealed record WorldAnnotation(string id,string map,float[] position,string source,string schedule,bool stateKnown,string title,string? goalId=null);
sealed record NearbyResult(WorldAnnotation[] annotations,string[] watchIds,int candidates,string groundState);

// Nearby annotations never enter the navigator's target queue. A source binding
// is required: inventory ownership and a similarly named item are insufficient.
sealed class NearbyCollectibles {
 internal sealed record MapItemSnapshot(string id,string stepId,string title,string map,float[] position,string schedule,bool stateKnown);
 internal const int Limit=64,WatchLimit=128;
 const float CellSize=128f;
 sealed record Candidate(string id,string stepId,string moduleId,string title,string flag,string map,float[] position,string source);
 readonly struct IndexedCandidate {
  public readonly Candidate c;
  public readonly float wx,wy,wz;
  public readonly bool isOverworld;
  public IndexedCandidate(Candidate c,float wx,float wy,float wz,bool isOverworld){this.c=c;this.wx=wx;this.wy=wy;this.wz=wz;this.isOverworld=isOverworld;}
 }
 readonly Candidate[] catalog;
 readonly Dictionary<string,IndexedCandidate[]> fixedByDungeon=new(StringComparer.Ordinal);
 readonly Dictionary<(string prefix,int gx,int gz),List<IndexedCandidate>> fixedOverworldGrid=new();
 readonly Dictionary<string,List<Candidate>> catalogByFlag=new(StringComparer.Ordinal);
 NearbyCollectibles(Candidate[] candidates){catalog=candidates;BuildSpatialIndex();}
 internal static string ClassifySource(string? kind,string? model)=>
  kind is "treasure" or "gathering"||(kind=="scripted-reward"&&string.Equals(model,"c4191",StringComparison.OrdinalIgnoreCase))?"fixed":"enemy_drop";
 public NearbyCollectibles(GuideLibrary library,string root){
  var steps=library.modules.SelectMany(m=>m.steps.Select(s=>(module:m,step:s))).ToDictionary(x=>x.step.id);
  using var atlas=JsonDocument.Parse(File.ReadAllText(Path.Combine(root,"data/guides/regional-atlas.json")));
  var records=atlas.RootElement.GetProperty("records").EnumerateArray().GroupBy(r=>r.GetProperty("id").GetString()!).ToDictionary(g=>g.Key,g=>g.First());
  var world=JsonSerializer.Deserialize<WorldTargetLibrary>(File.ReadAllText(Path.Combine(root,"data/guides/world-marker-targets.json")))!;
  catalog=world.targets.Where(t=>steps.ContainsKey(t.stepId)&&steps[t.stepId].step.status=="ready"&&records.ContainsKey(t.sourceId)).Select(t=>{
   var native=records[t.sourceId];var kind=native.GetProperty("kind").GetString();var row=steps[t.stepId];
   var model=native.TryGetProperty("model",out var mEl)&&mEl.ValueKind==JsonValueKind.String?mEl.GetString():null;
   // Enemy spawn points are potential rewards. Only a live resolved drop can
   // annotate those as an item on the ground.
   // Teardrop Scarabs (kind=="scripted-reward", model=="c4191") award permanent one-time
   // rewards directly into inventory on defeat without spawning a groundLoot item, so they
   // are classified as fixed nearby collectibles while their reward flag remains false.
   if(native.GetProperty("map").GetString()!=t.map)return null;
   var position=native.GetProperty("localPosition").EnumerateArray().Select(x=>x.GetSingle()).ToArray();
   if(!position.SequenceEqual(t.position))return null;
   var flag=kind=="gathering"?"geo|"+native.GetProperty("geometryKey").GetString():native.GetProperty("flag").GetUInt32().ToString();
   if(flag=="0"||flag!=t.flag)return null;
   return new Candidate(t.sourceId,t.stepId,row.module.id,row.step.title,flag,t.map,position,ClassifySource(kind,model));
  }).Where(c=>c!=null).Select(c=>c!).DistinctBy(c=>c.id+":"+c.flag+":"+c.stepId).ToArray();
  BuildSpatialIndex();
 }
 void BuildSpatialIndex(){
  var dungeonLists=new Dictionary<string,List<IndexedCandidate>>(StringComparer.Ordinal);
  foreach(var c in catalog){
   if(!catalogByFlag.TryGetValue(c.flag,out var flList)){flList=new List<Candidate>();catalogByFlag[c.flag]=flList;}
   flList.Add(c);
   if(c.source!="fixed"||c.map.Length!=12||c.position.Length!=3||!float.IsFinite(c.position[0])||!float.IsFinite(c.position[1])||!float.IsFinite(c.position[2]))continue;
   var prefix=c.map[..3];
   if(prefix is "m60" or "m61"){
    if(!WorldMapFrame.TryOriginXZ(c.map,out var ox,out var oz))continue;
    var wx=c.position[0]+ox;var wy=c.position[1];var wz=c.position[2]+oz;
    var gx=(int)MathF.Floor(wx/CellSize);var gz=(int)MathF.Floor(wz/CellSize);
    var key=(prefix,gx,gz);
    if(!fixedOverworldGrid.TryGetValue(key,out var cell)){cell=new List<IndexedCandidate>();fixedOverworldGrid[key]=cell;}
    cell.Add(new IndexedCandidate(c,wx,wy,wz,true));
   }else{
    if(!dungeonLists.TryGetValue(c.map,out var dl)){dl=new List<IndexedCandidate>();dungeonLists[c.map]=dl;}
    dl.Add(new IndexedCandidate(c,c.position[0],c.position[1],c.position[2],false));
   }
  }
  foreach(var kv in dungeonLists)fixedByDungeon[kv.Key]=kv.Value.ToArray();
 }
 internal static bool? Flag(JsonElement sample,string id)=>SampleFlags.GetFlagOrGeometry(sample,id);
 internal static float[]? Local(string source,float[] p,string map){
  if(p.Length!=3||!float.IsFinite(p[0])||!float.IsFinite(p[1])||!float.IsFinite(p[2])||source.Length!=12||map.Length!=12)return null;
  if(source==map)return p;
  if(source[..3]!=map[..3]||source[..3] is not ("m60" or "m61"))return null;
  if(!WorldMapFrame.TryOriginXZ(source,out var ax,out var az)||!WorldMapFrame.TryOriginXZ(map,out var bx,out var bz))return null;
  return new[]{p[0]+ax-bx,p[1],p[2]+az-bz};
 }
 public NearbyResult Observe(FixedGuide guide,JsonElement sample,string? activeGoalId=null){
  if(!sample.TryGetProperty("map",out var m)||!sample.TryGetProperty("position",out var pos))return new(Array.Empty<WorldAnnotation>(),Array.Empty<string>(),0,"position_unavailable");
  var map=m.GetString()??"";
  var px=pos.GetProperty("x").GetSingle();var py=pos.GetProperty("y").GetSingle();var pz=pos.GetProperty("z").GetSingle();
  bool mapValid=map.Length==12;
  string? overworldPrefix=mapValid&&(map.StartsWith("m60_",StringComparison.Ordinal)||map.StartsWith("m61_",StringComparison.Ordinal))?map[..3]:null;
  float pox=0,poz=0;
  bool overworldOk=overworldPrefix!=null&&WorldMapFrame.TryOriginXZ(map,out pox,out poz);
  float pwx=overworldOk?px+pox:px,pwy=py,pwz=overworldOk?pz+poz:pz;
  double DistanceSq(string source,float[] p){
   if(!mapValid||p.Length!=3||!float.IsFinite(p[0])||!float.IsFinite(p[1])||!float.IsFinite(p[2])||source.Length!=12)return double.MaxValue;
   if(source==map){double dx=p[0]-px,dy=p[1]-py,dz=p[2]-pz;return dx*dx+dy*dy+dz*dz;}
   if(!overworldOk||!source.StartsWith(overworldPrefix!,StringComparison.Ordinal)||!WorldMapFrame.TryOriginXZ(source,out var ax,out var az))return double.MaxValue;
   double wx=(p[0]+ax-pox)-px,wy=p[1]-py,wz=(p[2]+az-poz)-pz;return wx*wx+wy*wy+wz*wz;
  }
  static double LocalDistSq(string srcA,float[] pA,string srcB,float[] pB){
   if(pA.Length!=3||pB.Length!=3||srcA.Length!=12||srcB.Length!=12)return double.MaxValue;
   if(srcA==srcB){double lx=pA[0]-pB[0],ly=pA[1]-pB[1],lz=pA[2]-pB[2];return lx*lx+ly*ly+lz*lz;}
   if(srcA[..3]!=srcB[..3]||srcA[..3] is not ("m60" or "m61"))return double.MaxValue;
   if(!WorldMapFrame.TryOriginXZ(srcA,out var ax,out var az)||!WorldMapFrame.TryOriginXZ(srcB,out var bx,out var bz))return double.MaxValue;
   double ox=(pA[0]+ax-bx)-pB[0],oy=pA[1]-pB[1],oz=(pA[2]+az-bz)-pB[2];return ox*ox+oy*oy+oz*oz;
  }
  var modules=guide.ProfileModuleSet;var steps=guide.StepsById;
  var nearHits=new List<(Candidate c,double d2)>();
  if(overworldOk){
   var gx=(int)MathF.Floor(pwx/CellSize);var gz=(int)MathF.Floor(pwz/CellSize);
   for(var dxCell=-1;dxCell<=1;dxCell++)
   for(var dzCell=-1;dzCell<=1;dzCell++){
    if(!fixedOverworldGrid.TryGetValue((overworldPrefix!,gx+dxCell,gz+dzCell),out var cell))continue;
    for(var i=0;i<cell.Count;i++){
     var ic=cell[i];
     if(!modules.Contains(ic.c.moduleId))continue;
     double dx=ic.wx-pwx,dy=ic.wy-pwy,dz=ic.wz-pwz;
     double d2=dx*dx+dy*dy+dz*dz;
     if(d2<=6400.0)nearHits.Add((ic.c,d2));
    }
   }
  }else if(mapValid&&fixedByDungeon.TryGetValue(map,out var dList)){
   for(var i=0;i<dList.Length;i++){
    var ic=dList[i];
    if(!modules.Contains(ic.c.moduleId))continue;
    double dx=ic.wx-px,dy=ic.wy-py,dz=ic.wz-pz;
    double d2=dx*dx+dy*dy+dz*dz;
    if(d2<=6400.0)nearHits.Add((ic.c,d2));
   }
  }
  nearHits.Sort(static (a,b)=>a.d2.CompareTo(b.d2));
  var watchSet=new HashSet<string>(StringComparer.Ordinal);
  var watch=new List<string>();var annotations=new List<WorldAnnotation>();
  var nearFlagsById=new Dictionary<string,string>(nearHits.Count,StringComparer.Ordinal);
  var curModuleId=guide.Module.id;
  for(var i=0;i<nearHits.Count;i++){
   var c=nearHits[i].c;
   nearFlagsById[c.id]=c.flag;
   var flagVal=Flag(sample,c.flag);
   if(flagVal==true)continue;
   if(watch.Count<WatchLimit&&watchSet.Add(c.flag))watch.Add(c.flag);
   var step=steps[c.stepId];
   var now=c.moduleId==curModuleId&&guide.PrerequisitesMet(step)&&!guide.IsUnavailable(step)&&!guide.IsManuallySkipped(step.id);
   if(now&&step.phaseFlags is {Length:>0} pf){for(var pi=0;pi<pf.Length;pi++)if(Flag(sample,pf[pi])!=true){now=false;break;}}
   if(now&&step.phaseAnyFlags is {Length:>0} paf){bool any=false;for(var pi=0;pi<paf.Length;pi++)if(Flag(sample,paf[pi])==true){any=true;break;}if(!any)now=false;}
   annotations.Add(new(c.id,c.map,c.position,c.source,now?"current":"later",flagVal!=null,c.title,c.stepId));
  }
  var groundState="reader_unavailable";
  if(sample.TryGetProperty("groundLoot",out var ground)&&ground.TryGetProperty("known",out var known)&&known.ValueKind==JsonValueKind.True){
   groundState=ground.GetProperty("state").GetString()??"unknown";
   foreach(var item in ground.GetProperty("entries").EnumerateArray()){
    var source=item.GetProperty("source").GetString()??"unknown_drop";var nativeMap=item.GetProperty("map").GetString()??"";
    var posEl=item.GetProperty("position");
    var p=new float[3];var idx=0;foreach(var v in posEl.EnumerateArray())if(idx<3)p[idx++]=v.GetSingle();
    if(idx!=3||DistanceSq(nativeMap,p)>6400.0)continue;
    var flag=item.GetProperty("flag").GetString()??"0";var readable=uint.TryParse(flag,out var f)&&f is >0 and <uint.MaxValue;
    var flagVal=readable?Flag(sample,flag):null;
    if(readable&&flagVal==true)continue;
    if(readable&&watch.Count<WatchLimit&&watchSet.Add(flag))watch.Add(flag);
    var match=-1;
    for(var ai=0;ai<annotations.Count;ai++){
     var a=annotations[ai];
     if(nearFlagsById.TryGetValue(a.id,out var nf)&&nf==flag&&DistanceSq(a.map,a.position)<double.MaxValue&&LocalDistSq(a.map,a.position,nativeMap,p)<9.0){match=ai;break;}
    }
    if(match>=0){var old=annotations[match];annotations[match]=old with{position=p,map=nativeMap,source=source};continue;}
    Candidate? bound=null;
    if(catalogByFlag.TryGetValue(flag,out var flagCandidates)){
     double maxD2=source=="enemy_drop"?10000.0:9.0;
     for(var ci=0;ci<flagCandidates.Count;ci++){
      var fc=flagCandidates[ci];
      if(modules.Contains(fc.moduleId)&&LocalDistSq(fc.map,fc.position,nativeMap,p)<maxD2){bound=fc;break;}
     }
    }
    var schedule=bound==null?"unlisted":bound.moduleId==curModuleId?"current":"later";
    annotations.Add(new(item.GetProperty("id").GetString()!,nativeMap,p,source,schedule,!readable||flagVal!=null,bound?.title??(source=="enemy_drop"?"怪物实际掉落":source=="fixed"?"固定物品·未收录":"掉落物·来源待确认"),bound?.stepId));
   }
  }else if(sample.TryGetProperty("groundLoot",out ground)&&ground.TryGetProperty("state",out var state))groundState=state.GetString()??groundState;
  if(annotations.Count==0)return new(Array.Empty<WorldAnnotation>(),watch.ToArray(),0,groundState);
  // Multiple rewards on one corpse need one visible symbol, with any pending
  // source keeping it present. Prefer the current visit when sources overlap.
  var grouped=annotations.GroupBy(a=>(a.map,(int)MathF.Round(a.position[0]*5),(int)MathF.Round(a.position[1]*5),(int)MathF.Round(a.position[2]*5)))
   .Select(g=>g.OrderBy(a=>activeGoalId!=null&&a.goalId==activeGoalId?-1:a.schedule=="current"?0:a.schedule=="later"?1:2).First()).OrderBy(a=>DistanceSq(a.map,a.position)).ToArray();
  return new(grouped.Length<=Limit?grouped:grouped[..Limit],watch.ToArray(),grouped.Length,groundState);
 }
 public (List<MapItemSnapshot> items,string[] watchIds) ObserveForMapOverlay(FixedGuide guide,JsonElement sample,OfflineRoute? route,double playerRadiusM,double routePadM,string? activeGoalId=null){
  var outList=new List<MapItemSnapshot>();
  var watchOut=new List<string>();
  var watchSeen=new HashSet<string>(StringComparer.Ordinal);
  if(!sample.TryGetProperty("map",out var m)||!sample.TryGetProperty("position",out var pos))return (outList,Array.Empty<string>());
  var map=m.GetString()??"";
  if(map.Length!=12)return (outList,Array.Empty<string>());
  var px=pos.GetProperty("x").GetSingle();var py=pos.GetProperty("y").GetSingle();var pz=pos.GetProperty("z").GetSingle();
  string? overworldPrefix=(map.StartsWith("m60_",StringComparison.Ordinal)||map.StartsWith("m61_",StringComparison.Ordinal))?map[..3]:null;
  float pox=0,poz=0;
  bool overworldOk=overworldPrefix!=null&&WorldMapFrame.TryOriginXZ(map,out pox,out poz);
  float pwx=overworldOk?px+pox:px,pwz=overworldOk?pz+poz:pz;
  var modules=guide.ProfileModuleSet;var steps=guide.StepsById;var curModuleId=guide.Module.id;
  var seen=new HashSet<string>(StringComparer.Ordinal);
  double minX=pwx-playerRadiusM,maxX=pwx+playerRadiusM,minZ=pwz-playerRadiusM,maxZ=pwz+playerRadiusM;
  if(route?.points is {Length:>=2} rpts){
   bool routeMatches=overworldOk?(route.map==overworldPrefix+"_00_00_00"):(route.map==map);
   if(routeMatches){
    for(int i=0;i<rpts.Length;i++){
     var pt=rpts[i];
     if(pt[0]-routePadM<minX)minX=pt[0]-routePadM;
     if(pt[0]+routePadM>maxX)maxX=pt[0]+routePadM;
     if(pt[2]-routePadM<minZ)minZ=pt[2]-routePadM;
     if(pt[2]+routePadM>maxZ)maxZ=pt[2]+routePadM;
    }
   }
  }
  void Visit(IndexedCandidate ic){
   if(!modules.Contains(ic.c.moduleId))return;
   if(ic.wx<minX||ic.wx>maxX||ic.wz<minZ||ic.wz>maxZ)return;
   if(activeGoalId!=null&&ic.c.stepId==activeGoalId)return;
   var flagVal=Flag(sample,ic.c.flag);
   if(flagVal==true)return;
   if(watchOut.Count<96&&watchSeen.Add(ic.c.flag))watchOut.Add(ic.c.flag);
   // Strictly require live-confirmed uncollected (flagVal == false). Never render unread/unknown flags
   // that would flash already-collected items (e.g. NG+ pots or post-warp lag) before disappearing.
   if(flagVal!=false)return;
   if(!seen.Add(ic.c.id+":"+ic.c.flag))return;
   var step=steps[ic.c.stepId];
   var now=ic.c.moduleId==curModuleId&&guide.PrerequisitesMet(step)&&!guide.IsUnavailable(step)&&!guide.IsManuallySkipped(step.id);
   outList.Add(new MapItemSnapshot(ic.c.id,ic.c.stepId,UiI18n.StepTitle(step),ic.c.map,ic.c.position,now?"current":"later",true));
  }
  if(overworldOk){
   int gx0=(int)MathF.Floor((float)minX/CellSize),gx1=(int)MathF.Floor((float)maxX/CellSize);
   int gz0=(int)MathF.Floor((float)minZ/CellSize),gz1=(int)MathF.Floor((float)maxZ/CellSize);
   if((gx1-gx0+1)*(gz1-gz0+1)<=160){
    for(int gx=gx0;gx<=gx1;gx++)
    for(int gz=gz0;gz<=gz1;gz++){
     if(!fixedOverworldGrid.TryGetValue((overworldPrefix!,gx,gz),out var cell))continue;
     for(int i=0;i<cell.Count;i++)Visit(cell[i]);
    }
   }else{
    int pgx=(int)MathF.Floor(pwx/CellSize),pgz=(int)MathF.Floor(pwz/CellSize);
    for(int dx=-2;dx<=2;dx++)
    for(int dz=-2;dz<=2;dz++){
     if(!fixedOverworldGrid.TryGetValue((overworldPrefix!,pgx+dx,pgz+dz),out var cell))continue;
     for(int i=0;i<cell.Count;i++)Visit(cell[i]);
    }
   }
  }else if(fixedByDungeon.TryGetValue(map,out var dList)){
   for(int i=0;i<dList.Length;i++)Visit(dList[i]);
  }
  return (outList,watchOut.ToArray());
 }
 public static void Tests(){
  var sample=JsonSerializer.SerializeToElement(new{flags=new Dictionary<string,bool>{{"1",true},{"2",false}},geometry=new Dictionary<string,bool>{{"map:part",false}}});
  if(Flag(sample,"1")!=true||Flag(sample,"2")!=false||Flag(sample,"3")!=null||Flag(sample,"geo|map:part")!=false)throw new Exception("Nearby item unknown-state handling failed");
  var p=Local("m60_45_36_00",new[]{1f,2f,3f},"m60_45_36_16");if(p==null||!p.SequenceEqual(new[]{1f,2f,3f})||Local("m14_00_00_00",new float[3],"m60_45_36_00")!=null)throw new Exception("Nearby item map frame isolation failed");
  GuideStep Step(string id,string flag)=>new(id,id,new("拾取物品","flag_true",flag,"source",""),"ready",true,true,true,new[]{"fixture"},Array.Empty<string>());
  var one=Step("one","1");var two=Step("two","2");var enemy=Step("enemy","4");
  var library=new GuideLibrary(1,"test",new(){new("test","test","","","",new[]{"first","later"})},new(){new("first","first",new[]{"m14_00_00_00"},true,"",new(){one}),new("later","later",new[]{"m14_00_00_00"},true,"",new(){two,enemy})});
  var guide=new FixedGuide(library,visitPlans:new(Array.Empty<VisitPlan>()));guide.Initialize(0,"m14_00_00_00",null);guide.SelectModule("first");
  var annotations=new NearbyCollectibles(new[]{new Candidate("one","one","first","one","1","m14_00_00_00",new[]{1f,0f,0f},"fixed"),new Candidate("two","two","later","two","2","m14_00_00_00",new[]{2f,0f,0f},"fixed"),new Candidate("enemy","enemy","later","enemy","4","m14_00_00_00",new[]{3f,0f,0f},"enemy_drop")});
  JsonElement Shot(bool collected,bool drop)=>JsonSerializer.SerializeToElement(new{map="m14_00_00_00",position=new{x=0f,y=0f,z=0f},flags=new Dictionary<string,bool>{{"1",collected},{"2",false},{"4",false}},groundLoot=new{known=true,state="ready",entries=drop?new[]{new{id="actual-drop",source="enemy_drop",map="m14_00_00_00",position=new[]{3f,0f,0f},flag="4"}}:Array.Empty<object>()}});
  var before=annotations.Observe(guide,Shot(false,false));if(before.annotations.Length!=2||before.annotations.Single(a=>a.id=="one").schedule!="current"||before.annotations.Single(a=>a.id=="two").schedule!="later")throw new Exception("Nearby visit scheduling or potential-enemy-loot filter failed");
  if(before.annotations.Single(a=>a.id=="one").goalId!="one"||before.annotations.Single(a=>a.id=="two").goalId!="two")throw new Exception("Annotation lost exact goal/source binding");
  var after=annotations.Observe(guide,Shot(true,true));if(after.annotations.Length!=2||after.annotations.Any(a=>a.id=="one")||after.annotations.Single(a=>a.source=="enemy_drop").schedule!="later")throw new Exception("Collected annotation retained or resolved guaranteed drop lost guide binding");
  var shared=new NearbyCollectibles(new[]{new Candidate("source-one","one","first","one","1","m14_00_00_00",new[]{1f,0f,0f},"fixed"),new Candidate("source-two","two","later","two","2","m14_00_00_00",new[]{1f,0f,0f},"fixed")});
  if(shared.Observe(guide,Shot(false,false),"two").annotations.Single().goalId!="two")throw new Exception("Grouped corpse hid the active source");
  if(shared.Observe(guide,Shot(false,false),"one").annotations.Single().goalId!="one")throw new Exception("Target switch kept old grouped source");
  if(shared.Observe(guide,Shot(true,false),"one").annotations.Any(a=>a.goalId=="one"))throw new Exception("Collected active source remained highlighted");
  if(after.annotations.Single(a=>a.source=="enemy_drop").goalId!="enemy")throw new Exception("Actual enemy drop lost atomic goal binding");
  // QA P0-3 / Ticket 20261205-141303-3bcef3b7: live Teardrop Scarabs (scripted-reward c4191) must surface as fixed nearby collectibles while uncollected and clear once defeated, while normal enemies stay enemy_drop.
  if(ClassifySource("treasure",null)!="fixed"||ClassifySource("gathering",null)!="fixed")throw new Exception("Treasure/gathering classification regressed");
  if(ClassifySource("scripted-reward","c4191")!="fixed")throw new Exception("Teardrop Scarab (scripted-reward c4191) must classify as fixed nearby collectible");
  if(ClassifySource("enemy-guaranteed","c4240")!="enemy_drop"||ClassifySource("scripted-reward","c4810")!="enemy_drop")throw new Exception("Non-scarab enemy spawn must remain enemy_drop");
  var libPath=Path.Combine(Hud.Root,"data/guides/library.json");
  var atlasPath=Path.Combine(Hud.Root,"data/guides/regional-atlas.json");
  var wmtPath=Path.Combine(Hud.Root,"data/guides/world-marker-targets.json");
  if(File.Exists(libPath)&&File.Exists(atlasPath)&&File.Exists(wmtPath)){
   var shippedLib=JsonSerializer.Deserialize<GuideLibrary>(File.ReadAllText(libPath))!;
   var shippedNearby=new NearbyCollectibles(shippedLib,Hud.Root);
   var scarabFixed=shippedNearby.catalog.Where(c=>c.id.Contains(":actor:c4191_",StringComparison.OrdinalIgnoreCase)&&c.source=="fixed").ToArray();
   if(scarabFixed.Length<80)throw new Exception($"Expected >=80 c4191 Teardrop Scarabs indexed as fixed, got {scarabFixed.Length}");
   if(!scarabFixed.Any(c=>c.stepId=="native.pickup.540136"&&c.flag=="540136"))throw new Exception("Ticket 3bcef3b7 scarab native.pickup.540136 missing from fixed nearby catalog");
   var shippedGuide=new FixedGuide(shippedLib,visitPlans:VisitPlans.Load(shippedLib,Hud.Root));
   shippedGuide.Initialize(0,"m60_43_33_00",null);
   shippedGuide.SelectModule("limgrave.weeping-valley");
   var shotUncollected=JsonSerializer.SerializeToElement(new{map="m60_43_33_00",position=new{x=54.0f,y=46.0f,z=-75.0f},flags=new Dictionary<string,bool>{{"540136",false}}});
   var resUncollected=shippedNearby.Observe(shippedGuide,shotUncollected);
   if(!resUncollected.annotations.Any(a=>a.goalId=="native.pickup.540136"&&a.source=="fixed"))throw new Exception("3bcef3b7 live scarab 540136 not surfaced within 80m before defeat");
   var shotCollected=JsonSerializer.SerializeToElement(new{map="m60_43_33_00",position=new{x=54.0f,y=46.0f,z=-75.0f},flags=new Dictionary<string,bool>{{"540136",true}}});
   var resCollected=shippedNearby.Observe(shippedGuide,shotCollected);
   if(resCollected.annotations.Any(a=>a.goalId=="native.pickup.540136"))throw new Exception("3bcef3b7 scarab 540136 remained after flag=true");
   Console.WriteLine($"PASS NearbyCollectibles c4191 Teardrop Scarab checks ({scarabFixed.Length} fixed scarabs indexed; 540136 surfaced & cleared)");
  }
 }
}
