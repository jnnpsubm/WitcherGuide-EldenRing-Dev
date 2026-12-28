using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.Json.Serialization;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace GuideTestHud;

sealed record SuggestedGraceOption(string flag,string name,string stepId,string map,[property:JsonIgnore(Condition=JsonIgnoreCondition.WhenWritingNull)]float? meters=null,bool autoDetected=false){
 [JsonIgnore]public string LocalizedName{
  get{
   if(!UiI18n.IsEnglish)return name;
   var en=UiI18n.GraceName(flag,name);
   if(!string.IsNullOrWhiteSpace(en)&&!System.Text.RegularExpressions.Regex.IsMatch(en,@"[\u4e00-\u9fff]"))return en;
   return string.IsNullOrWhiteSpace(flag)?"Site of Grace":$"Grace #{flag}";
  }
 }
 [JsonIgnore]public string Display{
  get{
   if(string.IsNullOrEmpty(flag))return UiI18n.T("（不指定 / 仅按截图）","(None / Use screenshot)");
   var dist=meters is float m?UiI18n.T($" · 约 {m:0.0} 米",$" · ~{m:0.0} m"):"";
   var tag=autoDetected?UiI18n.T(" [身边自动检测]"," [Auto-detected nearby]"):"";
   return $"{LocalizedName} ({flag}){dist}{tag}";
  }
 }
}
sealed record FeedbackEntry(string id,DateTimeOffset createdAt,string kind,string description,string status,string goal,string folder,string? response=null,[property:JsonIgnore(Condition=JsonIgnoreCondition.WhenWritingNull)]string? statusBeforeUserMark=null,string? categoryId=null,string? categoryLabel=null,string? categorySource=null,[property:JsonIgnore(Condition=JsonIgnoreCondition.WhenWritingNull)]string? priority=null,[property:JsonIgnore(Condition=JsonIgnoreCondition.WhenWritingNull)]int? playthrough=null,[property:JsonIgnore(Condition=JsonIgnoreCondition.WhenWritingNull)]int? clearCount=null,[property:JsonIgnore(Condition=JsonIgnoreCondition.WhenWritingNull)]SuggestedGraceOption? suggestedNearestGrace=null,[property:JsonIgnore(Condition=JsonIgnoreCondition.WhenWritingNull)]bool? saveAcceptanceRequested=null){
 public string Display{
  get{
   var catText=categoryLabel is null?"":(UiI18n.IsEnglish?"["+FeedbackCategories.EnglishLabel(categoryId,null,categoryLabel)+"] ":"【"+categoryLabel+"】 ");
   return id+"\n"+(priority is null?"":"["+FeedbackStore.PriorityShort(priority)+"] ")+(playthrough is int pt and >=1?$"[{FeedbackStore.PlaythroughLabel(pt)}] ":"")+catText+FeedbackStore.DisplayText(createdAt,FeedbackStore.KindLabel(kind),FeedbackStore.StatusLabel(status),description);
  }
 }
}
sealed record FeedbackCapture(byte[]? image,string status,DateTimeOffset? capturedAt=null,int width=0,int height=0,JsonElement? navigation=null);
sealed record FeedbackDraft(DateTimeOffset openedAt,JsonElement openedSnapshot,string openedGoal,byte[]? guideImage,Task<FeedbackCapture> gameCapture,Dictionary<string,byte[]>? openedFiles=null);

sealed class FeedbackStore {
 public readonly string Root;
 static readonly JsonSerializerOptions Json=new(){WriteIndented=true,PropertyNamingPolicy=JsonNamingPolicy.CamelCase};
 public FeedbackStore(string root){Root=Path.GetFullPath(root);}
 // Claude 2026-11-10 (user ticket 180738: “反馈系统本身增加一个撤回和用户实收通过功能，但是所有反馈单不要求用户都实收通过”):
 // the user can withdraw a ticket or mark it walked-and-passed from the history list. Both marks are the user's own, both can be undone,
 // and neither is required: a ticket the repair side has answered is finished whether or not the user ever marks it.
 public const string Withdrawn="用户撤回",Accepted="实走通过";
 public const string PriorityHigh="P1",PriorityNormal="P2",PriorityLow="P3";
 public static (string code,string label)[] PriorityOptions=>new[]{(PriorityHigh,UiI18n.T("P1 高（紧急）","P1 High (Urgent)")),(PriorityNormal,UiI18n.T("P2 中（普通）","P2 Normal")),(PriorityLow,UiI18n.T("P3 低（建议）","P3 Low (Suggestion)"))};
 public static (string code,string label)[] KindOptions=>new[]{("问题",UiI18n.T("问题","Bug / Issue")),("建议",UiI18n.T("建议","Suggestion"))};
 public static string KindLabel(string? kind)=>kind switch{"建议"=>UiI18n.T("建议","Suggestion"),"问题"=>UiI18n.T("问题","Bug / Issue"),_=>kind??""};
 public static string StatusLabel(string? status)=>status switch{
  "待处理"=>UiI18n.T("待处理","Pending"),
  "处理中"=>UiI18n.T("处理中","In Progress"),
  "已修复·待实走"=>UiI18n.T("已修复·待实走","Fixed · Pending Field Check"),
  "已实测通过"=>UiI18n.T("已实测通过","Verified"),
  Withdrawn=>UiI18n.T(Withdrawn,"Withdrawn"),
  Accepted=>UiI18n.T(Accepted,"Walked & Passed"),
  _=>status??""
 };
 public static string NormalizePriority(string? value){if(string.IsNullOrWhiteSpace(value))return PriorityNormal;var v=value.Trim().ToUpperInvariant();return v is PriorityHigh or PriorityNormal or PriorityLow?v:throw new ArgumentException(UiI18n.T("反馈优先级无效，仅支持 P1 / P2 / P3。","Invalid priority. Supported values: P1 / P2 / P3."));}
 public static string PriorityLabel(string? value)=>NormalizePriority(value) switch{PriorityHigh=>UiI18n.T("P1 高（紧急）","P1 High (Urgent)"),PriorityLow=>UiI18n.T("P3 低（建议）","P3 Low (Suggestion)"),_=>UiI18n.T("P2 中（普通）","P2 Normal")};
 public static string PriorityShort(string? value)=>NormalizePriority(value) switch{PriorityHigh=>UiI18n.T("P1 高","P1 High"),PriorityLow=>UiI18n.T("P3 低","P3 Low"),_=>UiI18n.T("P2 中","P2 Normal")};
 public static bool DefaultSaveAcceptance(string? priority)=>NormalizePriority(priority)==PriorityHigh;
 public static string PlaythroughLabel(int? playthrough)=>playthrough is int n and >=1?UiI18n.T($"第{n}周目",n==1?"NG":$"NG+{n-1}"):UiI18n.T("未知","Unknown");
 internal static (int? playthrough,int? clearCount) ExtractPlaythrough(JsonElement primary,JsonElement fallback=default){
  static (int? playthrough,int? clearCount) ReadOne(JsonElement snap){
   if(snap.ValueKind!=JsonValueKind.Object)return (null,null);
   if(snap.TryGetProperty("clearCount",out var cc)&&cc.ValueKind==JsonValueKind.Number&&cc.TryGetInt32(out var c)&&c is >=0 and <=9999)return (c+1,c);
   if(snap.TryGetProperty("playthrough",out var pt)&&pt.ValueKind==JsonValueKind.Number&&pt.TryGetInt32(out var p)&&p is >=1 and <=10000)return (p,p-1);
   return (null,null);
  }
  var first=ReadOne(primary);return first.playthrough!=null?first:ReadOne(fallback);
 }
 static readonly JsonSerializerOptions Readable=new(){WriteIndented=true,Encoder=System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping};
 static readonly JsonSerializerOptions Line=new(){Encoder=System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping};
 public static bool IsUserMark(string? status)=>status is Withdrawn or Accepted;
 public static bool CanWithdraw(string? status)=>!IsUserMark(status);
 // Walked-and-passed only means something once the ticket has been answered.
 public static bool CanAccept(string? status)=>!IsUserMark(status)&&status is not (null or "" or "待处理" or "处理中");
 internal static string DisplayText(DateTimeOffset createdAt,string kind,string status,string description)=>$"{createdAt.LocalDateTime:MM-dd HH:mm} · {kind} · {status}\n{description[..Math.Min(description.Length,72)].Replace('\r',' ').Replace('\n',' ').Trim()}";
 public FeedbackEntry UserMark(FeedbackEntry entry,string action){
  var file=Path.Combine(entry.folder,"report.json");var bytes=File.ReadAllBytes(file);
  var bom=bytes.Length>=3&&bytes[0]==0xEF&&bytes[1]==0xBB&&bytes[2]==0xBF;
  // Edit the stored report as a tree: the repair side adds keys (release, respondedAt, …) this program does not model.
  var report=JsonNode.Parse(new ReadOnlySpan<byte>(bytes,bom?3:0,bytes.Length-(bom?3:0))) as JsonObject??throw new InvalidOperationException(UiI18n.T("反馈记录文件无法读取。","Unable to read feedback report file."));
  var previous=report["status"]?.GetValue<string>()??"";var now=DateTimeOffset.Now;string next,logged;
  switch(action){
   case "withdraw":
    if(!CanWithdraw(previous))throw new InvalidOperationException(UiI18n.T($"这张单已经是“{previous}”，要改请先取消。",$"This ticket is already marked '{StatusLabel(previous)}'. Undo that mark first."));
    next=Withdrawn;logged="withdraw";report["statusBeforeUserMark"]=previous;report["userWithdrawnAt"]=now;break;
   case "accept":
    if(!CanAccept(previous))throw new InvalidOperationException(IsUserMark(previous)?UiI18n.T($"这张单已经是“{previous}”，要改请先取消。",$"This ticket is already marked '{StatusLabel(previous)}'. Undo that mark first."):UiI18n.T("这张单还没有处理，不能标实走通过。","This ticket has not been handled yet and cannot be marked Walked & Passed."));
    next=Accepted;logged="accept";report["statusBeforeUserMark"]=previous;report["userAcceptedAt"]=now;break;
   case "undo":
    if(!IsUserMark(previous))throw new InvalidOperationException(UiI18n.T("这张单没有撤回或实走通过的标记。","This ticket has no Withdrawn or Walked & Passed mark to undo."));
    next=report["statusBeforeUserMark"]?.GetValue<string>() is {Length:>0} before?before:"待处理";logged=previous==Withdrawn?"undo-withdraw":"undo-accept";
    report.Remove("statusBeforeUserMark");report.Remove("userWithdrawnAt");report.Remove("userAcceptedAt");break;
   default:throw new ArgumentException(UiI18n.T("未知的标记操作。","Unknown mark action."));
  }
  report["status"]=next;report["display"]=DisplayText(entry.createdAt,entry.kind,next,entry.description);
  var temporary=file+".tmp";File.WriteAllText(temporary,report.ToJsonString(Readable),new UTF8Encoding(bom));File.Move(temporary,file,true);
  // One line per mark at the store root, so the repair side sees what the user did without rereading every ticket.
  try{File.AppendAllText(Path.Combine(Root,"user-actions.jsonl"),JsonSerializer.Serialize(new{at=now,id=entry.id,action=logged,@from=previous,to=next,goal=entry.goal},Line)+"\n",new UTF8Encoding(false));}catch{/* The report is the record; the log only helps the repair side notice the mark. */}
  return entry with{status=next,statusBeforeUserMark=action=="undo"?null:previous};
 }
 static object NavigationSummary(Dictionary<string,byte[]> files){
  JsonElement? Read(string file,string property){try{using var d=JsonDocument.Parse(files[file]);return d.RootElement.TryGetProperty(property,out var p)?p.Clone():null;}catch{return null;}}
  var active=Read("fixed-guide-status.json","current");var requested=Read("offline-navigation-request.json","goalId");
  return new{activeGoal=active,requestedGoal=requested,requestMatchesActive=active?.ValueKind==JsonValueKind.String&&requested?.ValueKind==JsonValueKind.String?(bool?)(active.Value.GetString()==requested.Value.GetString()):null,plannerState=Read("offline-navigation-status.json","state"),plannerAt=Read("offline-navigation-status.json","at"),elapsedSeconds=Read("offline-navigation-status.json","elapsedSeconds"),rendererReason=Read("navigation-render-status.json","reason"),rendererGoal=Read("navigation-render-status.json","routeGoal"),rendererAt=Read("navigation-render-status.json","at")};
 }
 public static Dictionary<string,byte[]> CaptureContext(string root){
  var result=new Dictionary<string,byte[]>();
  foreach(var name in new[]{"fixed-guide-status.json","active-goal-contract.json","hud-goal.json","offline-navigation-status.json","offline-navigation-request.json","navigation-render-status.json","last-active-navigation-render.json","preparation-status.json","nearby-collectibles-status.json","nearby-entities.json"})try{result[name]=ReadDiagnostic(Path.Combine(root,name),1024*1024);}catch{}
  try{var path=Path.GetFullPath(Path.Combine(root,"../elden-ground-guide/bin-v45/native-status.json"));result["native-status.json"]=ReadDiagnostic(path,1024*1024);}catch{}
  return result;
 }
 internal static string RequestNearbyEntities(string root,float radius=200f,int maxCount=64){
  var id=Guid.NewGuid().ToString("N")[..12];
  try{
   var reqPath=Path.Combine(root,"nearby-entities-request.json");
   var tmp=reqPath+"."+Environment.ProcessId+".tmp";
   File.WriteAllText(tmp,JsonSerializer.Serialize(new{id,at=DateTimeOffset.UtcNow,radius,maxCount}),new UTF8Encoding(false));
   File.Move(tmp,reqPath,true);
  }catch{}
  return id;
 }
 static void WaitForNearbyEntities(string root,string? reqId,int maxWaitMs=450){
  if(string.IsNullOrEmpty(reqId))return;
  var outPath=Path.Combine(root,"nearby-entities.json");
  var sw=System.Diagnostics.Stopwatch.StartNew();
  while(sw.ElapsedMilliseconds<maxWaitMs){
   try{
    if(File.Exists(outPath)){
     using var d=JsonDocument.Parse(ReadDiagnostic(outPath,1024*1024));
     if(d.RootElement.TryGetProperty("id",out var idEl)&&idEl.GetString()==reqId)return;
    }
   }catch{}
   System.Threading.Thread.Sleep(50);
  }
 }
 public FeedbackCategories Categories=>FeedbackCategories.Load(Root);
 public List<FeedbackEntry> List(){
  var catalog=Categories;
  var rows=new List<FeedbackEntry>();if(!Directory.Exists(Root))return rows;
  foreach(var directory in Directory.EnumerateDirectories(Root))try{
   var file=Path.Combine(directory,"report.json");if(!File.Exists(file))continue;
   var entry=JsonSerializer.Deserialize<FeedbackEntry>(File.ReadAllText(file),Json);
   if(entry!=null)rows.Add(catalog.Classify(entry with{folder=directory}));
  }catch{/* A report in progress or damaged file does not hide other reports. */}
  return rows.OrderByDescending(x=>x.createdAt).ToList();
 }
 internal static object NearbyContext(JsonElement snap,string root,float radius=60f){
  if(snap.ValueKind!=JsonValueKind.Object||!snap.TryGetProperty("map",out var me)||me.ValueKind!=JsonValueKind.String||!snap.TryGetProperty("position",out var mp))return new{note="快照没有位置"};
  static bool Open(string m)=>m.StartsWith("m60_")||m.StartsWith("m61_");
  static float[] World(string m,float[] p){if(!Open(m))return p;var o=WorldMapFrame.Origin(m);return new[]{p[0]+o[0],p[1],p[2]+o[2]};}
  var map=me.GetString()!;var here=World(map,new[]{mp.GetProperty("x").GetSingle(),mp.GetProperty("y").GetSingle(),mp.GetProperty("z").GetSingle()});
  var steps=new Dictionary<string,(string module,string title)>();
  foreach(var m in JsonSerializer.Deserialize<GuideLibrary>(File.ReadAllText(Path.Combine(root,"data/guides/library.json")))!.modules)foreach(var s in m.steps)steps.TryAdd(s.id,(m.id,s.title));
  using var doc=JsonDocument.Parse(File.ReadAllText(Path.Combine(root,"data/guides/world-marker-targets.json")));
  var rows=new List<(float d,object row)>();var seen=new HashSet<string>();
  foreach(var t in doc.RootElement.GetProperty("targets").EnumerateArray()){
   var tm=t.GetProperty("map").GetString()??"";if(Open(tm)!=Open(map)||!Open(tm)&&tm!=map)continue;
   var a=t.GetProperty("position");var p=World(tm,new[]{a[0].GetSingle(),a[1].GetSingle(),a[2].GetSingle()});
   var d=MathF.Sqrt((p[0]-here[0])*(p[0]-here[0])+(p[1]-here[1])*(p[1]-here[1])+(p[2]-here[2])*(p[2]-here[2]));
   var id=t.GetProperty("stepId").GetString()??"";if(d>radius||!seen.Add(id))continue;
   var flag=t.TryGetProperty("flag",out var f)&&f.ValueKind==JsonValueKind.String?f.GetString():null;
   bool? done=flag!=null&&snap.TryGetProperty("flags",out var fs)&&fs.ValueKind==JsonValueKind.Object&&fs.TryGetProperty(flag,out var v)?v.ValueKind==JsonValueKind.True:null;
   steps.TryGetValue(id,out var st);
   rows.Add((d,new{stepId=id,title=st.title,module=st.module,kind=t.TryGetProperty("kind",out var k)?k.GetString():null,flag,done,meters=MathF.Round(d,1)}));
  }
  return new{map,world=here,radius,targets=rows.OrderBy(r=>r.d).Take(40).Select(r=>r.row).ToList()};
 }
 internal static List<SuggestedGraceOption> DetectGraceOptions(JsonElement snap,string root,float autoDetectRadius=35f){
  var byFlag=new Dictionary<string,(string name,string stepId,string map,float? meters)>(StringComparer.Ordinal);
  static bool Open(string m)=>m.StartsWith("m60_")||m.StartsWith("m61_");
  static float[] World(string m,float[] p){if(!Open(m))return p;var o=WorldMapFrame.Origin(m);return new[]{p[0]+o[0],p[1],p[2]+o[2]};}
  static string CleanGraceTitle(string? t){
   if(string.IsNullOrWhiteSpace(t))return "";
   var s=t.Trim();
   foreach(var suf in new[]{"｜触碰赐福","｜激活赐福","｜点亮赐福","｜首次抵达并触碰赐福"})if(s.EndsWith(suf,StringComparison.Ordinal))s=s[..^suf.Length].Trim();
   return s;
  }
  string? playerMap=null;float[]? here=null;
  if(snap.ValueKind==JsonValueKind.Object&&snap.TryGetProperty("map",out var me)&&me.ValueKind==JsonValueKind.String&&snap.TryGetProperty("position",out var mp)&&mp.ValueKind==JsonValueKind.Object&&mp.TryGetProperty("x",out var px)&&mp.TryGetProperty("y",out var py)&&mp.TryGetProperty("z",out var pz)){
   playerMap=me.GetString();
   if(!string.IsNullOrWhiteSpace(playerMap))here=World(playerMap,new[]{px.GetSingle(),py.GetSingle(),pz.GetSingle()});
  }
  var stepTitles=new Dictionary<string,string>(StringComparer.Ordinal);
  var graceNamesByFlag=new Dictionary<string,string>(StringComparer.Ordinal);
  try{
   var libPath=Path.Combine(root,"data/guides/library.json");
   if(File.Exists(libPath)){
    var lib=JsonSerializer.Deserialize<GuideLibrary>(File.ReadAllText(libPath));
    if(lib?.modules!=null){
     foreach(var m in lib.modules)foreach(var s in m.steps){
      stepTitles.TryAdd(s.id,CleanGraceTitle(s.title));
      if(s.backfill is JsonElement bf&&bf.ValueKind==JsonValueKind.Object&&bf.TryGetProperty("nearestGrace",out var ng)&&ng.ValueKind==JsonValueKind.Object&&ng.TryGetProperty("flag",out var ngf)&&ngf.ValueKind==JsonValueKind.String&&ng.TryGetProperty("name",out var ngn)&&ngn.ValueKind==JsonValueKind.String){
       var fl=ngf.GetString()?.Trim();var nm=ngn.GetString()?.Trim();
       if(!string.IsNullOrWhiteSpace(fl)&&!string.IsNullOrWhiteSpace(nm))graceNamesByFlag.TryAdd(fl,nm);
      }
     }
    }
   }
  }catch{}
  try{
   var wtPath=Path.Combine(root,"data/guides/world-marker-targets.json");
   if(File.Exists(wtPath)){
    using var doc=JsonDocument.Parse(File.ReadAllText(wtPath));
    if(doc.RootElement.TryGetProperty("targets",out var targets)&&targets.ValueKind==JsonValueKind.Array){
     foreach(var t in targets.EnumerateArray()){
      var kind=t.TryGetProperty("kind",out var ke)&&ke.ValueKind==JsonValueKind.String?ke.GetString():null;
      if(!string.Equals(kind,"grace",StringComparison.OrdinalIgnoreCase))continue;
      var flag=t.TryGetProperty("flag",out var fe)&&fe.ValueKind==JsonValueKind.String?fe.GetString()?.Trim():null;
      if(string.IsNullOrWhiteSpace(flag))continue;
      var stepId=t.TryGetProperty("stepId",out var se)&&se.ValueKind==JsonValueKind.String?se.GetString()??"":"";
      var tm=t.TryGetProperty("map",out var tme)&&tme.ValueKind==JsonValueKind.String?tme.GetString()??"":"";
      float? dist=null;
      if(here!=null&&playerMap!=null&&!string.IsNullOrWhiteSpace(tm)&&t.TryGetProperty("position",out var pa)&&pa.ValueKind==JsonValueKind.Array&&pa.GetArrayLength()>=3){
       bool sameRealm=Open(tm)==Open(playerMap)&&(Open(tm)||string.Equals(tm,playerMap,StringComparison.OrdinalIgnoreCase));
       if(sameRealm){
        var p=World(tm,new[]{pa[0].GetSingle(),pa[1].GetSingle(),pa[2].GetSingle()});
        dist=MathF.Round(MathF.Sqrt((p[0]-here[0])*(p[0]-here[0])+(p[1]-here[1])*(p[1]-here[1])+(p[2]-here[2])*(p[2]-here[2])),1);
       }
      }
      var gname=(stepTitles.TryGetValue(stepId,out var st)&&!string.IsNullOrWhiteSpace(st))?st:(graceNamesByFlag.TryGetValue(flag,out var gn)?gn:$"赐福 {flag}");
      if(!byFlag.TryGetValue(flag,out var prev)||(dist is float nd&&(prev.meters is null||nd<prev.meters)))byFlag[flag]=(gname,stepId,tm,dist);
     }
    }
   }
  }catch{}
  foreach(var pair in graceNamesByFlag)if(!byFlag.ContainsKey(pair.Key))byFlag[pair.Key]=(pair.Value,"","",null);
  var ordered=byFlag.Select(kv=>new SuggestedGraceOption(kv.Key,kv.Value.name,kv.Value.stepId,kv.Value.map,kv.Value.meters,kv.Value.meters is float dm&&dm<=autoDetectRadius))
   .OrderBy(o=>o.meters is null?1:0)
   .ThenBy(o=>o.meters??float.MaxValue)
   .ThenBy(o=>o.name,StringComparer.Ordinal)
   .ToList();
  if(ordered.Count>0&&!ordered.Any(o=>o.autoDetected)&&ordered[0].meters is float closest&&closest<=60f)ordered[0]=ordered[0] with{autoDetected=true};
  return ordered;
 }
 internal static string FormatSuggestedGraceSummary(SuggestedGraceOption g){
  var distZh=g.meters is float dm?$"，角色身边约 {dm:0.0} 米":"";
  var distEn=g.meters is float dme?$", ~{dme:0.0} m from player":"";
  return UiI18n.T($"建议将当前目标的最近赐福更换为：{g.name}（flag={g.flag}{distZh}）。",$"Suggested nearest Site of Grace: {g.LocalizedName} (flag={g.flag}{distEn}).");
 }
 public async Task<FeedbackEntry> Save(string kind,string description,FeedbackDraft draft,JsonElement submittedSnapshot,string submittedGoal,string diagnosticRoot,string? categoryId=null,string? priority=null,SuggestedGraceOption? suggestedNearestGrace=null,bool? saveAcceptanceRequested=null){
  var graceSelection=suggestedNearestGrace is {flag.Length:>0}?suggestedNearestGrace:null;
  var rawText=description?.Trim()??"";
  if(graceSelection!=null){
   var summary=FormatSuggestedGraceSummary(graceSelection);
   if(rawText.Length==0)description=summary;
   else if(!rawText.Contains(graceSelection.flag,StringComparison.Ordinal))description=rawText+"\n"+summary;
  }
  var resolved=Categories.ResolveDraft(description??"",categoryId);description=resolved.text;
  var normalizedPriority=NormalizePriority(priority);
  if(kind is not ("问题" or "建议"))throw new ArgumentException(UiI18n.T("反馈类型无效。","Invalid feedback type."));
  var now=DateTimeOffset.Now;var id=now.ToString("yyyyMMdd-HHmmss")+"-"+Guid.NewGuid().ToString("N")[..8];
  var directory=Path.Combine(Root,id);Directory.CreateDirectory(directory);
  var failures=new List<string>();
  void Write(string name,object value)=>File.WriteAllText(Path.Combine(directory,name),JsonSerializer.Serialize(value,Json),new UTF8Encoding(false));
  try{
   File.WriteAllText(Path.Combine(directory,"description.txt"),description,new UTF8Encoding(false));
   Write("click-context.json",new{draft.openedAt,goal=draft.openedGoal,snapshot=draft.openedSnapshot.ValueKind==JsonValueKind.Undefined?(JsonElement?)null:draft.openedSnapshot});
   Write("submit-context.json",new{at=now,goal=submittedGoal,snapshot=submittedSnapshot.ValueKind==JsonValueKind.Undefined?(JsonElement?)null:submittedSnapshot});
   if(draft.openedFiles is {Count:>0}){var openedDirectory=Path.Combine(directory,"at-open");Directory.CreateDirectory(openedDirectory);foreach(var pair in draft.openedFiles)if(Path.GetFileName(pair.Key)==pair.Key)File.WriteAllBytes(Path.Combine(openedDirectory,pair.Key),pair.Value);}
   Write("navigation-summary.json",new{atOpen=NavigationSummary(draft.openedFiles??new()),atSubmit=NavigationSummary(CaptureContext(diagnosticRoot))});
   if(draft.guideImage!=null)File.WriteAllBytes(Path.Combine(directory,"guide.png"),draft.guideImage);
   FeedbackCapture game;
   try{game=await draft.gameCapture.WaitAsync(TimeSpan.FromSeconds(2));}catch(Exception ex){game=new(null,UiI18n.T("游戏画面未取得：","Game screenshot unavailable: ")+ex.GetType().Name);}
   if(game.image!=null)File.WriteAllBytes(Path.Combine(directory,"game.png"),game.image);
   Write("game-navigation-capture.json",new{game.capturedAt,game.status,game.navigation});
   // Claude 2026-11-03 (user ticket 155601: “关于反馈系统本身如果有可以升级的地方可以直接做”): the guide's goals within 60 m of the player at
   // submit (graces included), with their section and done state, so a ticket about a nearby grace or item says where the guide keeps it.
   try{Write("nearby-context.json",NearbyContext(submittedSnapshot,diagnosticRoot));}catch(Exception ex){failures.Add("附近目标："+ex.GetType().Name);}
   if(File.Exists(Path.Combine(diagnosticRoot,"nearby-entities-request.json")))try{
    var reqId=RequestNearbyEntities(diagnosticRoot);
    WaitForNearbyEntities(diagnosticRoot,reqId,450);
   }catch{}
   // Explicit whitelist: no save file (the character save is attached separately by the save tool, see FeedbackCharacter),
   // general desktop capture, account tokens,
   // arbitrary user paths, or full process dump is attached.
   foreach(var name in new[]{"fixed-guide-status.json","active-goal-contract.json","hud-goal.json","offline-navigation-status.json","offline-navigation-request.json","navigation-render-status.json","last-active-navigation-render.json","preparation-status.json","nearby-collectibles-status.json","map-overlay-status.json","nearby-entities.json"})
    CopySmall(Path.Combine(diagnosticRoot,name),Path.Combine(directory,name),1024*1024,failures);
   CopySmall(Path.GetFullPath(Path.Combine(diagnosticRoot,"../elden-ground-guide/bin-v45/native-status.json")),Path.Combine(directory,"native-status.json"),1024*1024,failures);
   var log=Path.Combine(diagnosticRoot,"hud-trial.jsonl");
   if(File.Exists(log))try{File.WriteAllText(Path.Combine(directory,"guide-log-tail.txt"),ReadTail(log,128*1024),new UTF8Encoding(false));}catch(Exception ex){failures.Add("向导日志："+ex.GetType().Name);}
   var versions=new Dictionary<string,string>();
   foreach(var name in new[]{"hud-bin/GuideTestHud.dll","navigation/route_server.py","data/guides/library.json","data/guides/visit-plans.json","data/guides/traversal-links.json","data/guides/door-links.json"})try{
    using var stream=File.OpenRead(Path.Combine(diagnosticRoot,name));versions[name]=Convert.ToHexString(SHA256.HashData(stream));
   }catch(Exception ex){failures.Add(name+"："+ex.GetType().Name);}
   var nativeDll=ResolveNativeDllPath(diagnosticRoot);
   if(nativeDll!=null)try{
    using var stream=new FileStream(nativeDll,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete);versions["elden_ground_guide.dll"]=Convert.ToHexString(SHA256.HashData(stream));
   }catch(Exception ex){failures.Add("elden_ground_guide.dll："+ex.GetType().Name);}
   else failures.Add("elden_ground_guide.dll：FileNotFoundException");
   Write("capture-info.json",new{openedAt=draft.openedAt,submittedAt=now,gameCapture=game.status,gameCapturedAt=game.capturedAt,game.width,game.height,gameImageBytes=game.image?.Length??0,gameImageSha256=game.image==null?null:Convert.ToHexString(SHA256.HashData(game.image)),guideCapture=draft.guideImage!=null,guideImageBytes=draft.guideImage?.Length??0,guideImageSha256=draft.guideImage==null?null:Convert.ToHexString(SHA256.HashData(draft.guideImage)),versions,missing=failures});
   var (playthrough,clearCount)=ExtractPlaythrough(draft.openedSnapshot,submittedSnapshot);
   var entry=new FeedbackEntry(id,now,kind,description,"待处理",draft.openedGoal,directory,categoryId:resolved.category?.id,categoryLabel:resolved.category?.label,categorySource:resolved.category==null?null:"user",priority:normalizedPriority,playthrough:playthrough,clearCount:clearCount,suggestedNearestGrace:graceSelection,saveAcceptanceRequested:saveAcceptanceRequested);
   // Publishing the manifest last makes incomplete bundles invisible to the list.
   var temporary=Path.Combine(directory,"report.json.tmp");File.WriteAllText(temporary,JsonSerializer.Serialize(entry,Json),new UTF8Encoding(false));File.Move(temporary,Path.Combine(directory,"report.json"));
   try{TrajectoryBuffer.FlushAsync(diagnosticRoot,"feedback:"+id);}catch{}
   return entry;
  }catch{
   // Preserve partial diagnostics for recovery; never claim submission succeeded.
   throw;
  }
 }
 static string? ResolveNativeDllPath(string diagnosticRoot){
  foreach(var candidate in new[]{
   Path.Combine(diagnosticRoot,"ground-guide/elden_ground_guide.dll"),
   Path.Combine(diagnosticRoot,"elden_ground_guide.dll"),
   Path.Combine(AppContext.BaseDirectory,"elden_ground_guide.dll"),
   Path.GetFullPath(Path.Combine(diagnosticRoot,"../elden-ground-guide/bin-v45/elden_ground_guide.dll"))
  })if(File.Exists(candidate))return candidate;
  return null;
 }
 static void CopySmall(string source,string destination,long max,List<string> missing){
  try{File.WriteAllBytes(destination,ReadDiagnostic(source,max));}
  catch(Exception ex){missing.Add(Path.GetFileName(source)+"："+ex.GetType().Name);}
 }
 static byte[] ReadDiagnostic(string source,long max){
  Exception? last=null;for(int attempt=0;attempt<3;attempt++)try{if(new FileInfo(source).Length>max)throw new IOException("诊断文件超过附件限制");using var input=new FileStream(source,FileMode.Open,FileAccess.Read,FileShare.ReadWrite);using var copy=new MemoryStream();input.CopyTo(copy);if(copy.Length>max)throw new IOException("诊断文件超过附件限制");var bytes=copy.ToArray();using var json=JsonDocument.Parse(bytes);return bytes;}catch(Exception ex) when(ex is IOException or JsonException){last=ex;if(attempt<2)System.Threading.Thread.Sleep(15);}throw last??new IOException("诊断文件不可用");
 }
 static string ReadTail(string path,int maximum){using var f=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite);var skip=Math.Max(0,f.Length-maximum);f.Position=skip;using var r=new StreamReader(f,Encoding.UTF8);var text=r.ReadToEnd();if(skip>0){var n=text.IndexOf('\n');if(n>=0)text=text[(n+1)..];}return text;}
 public static void Tests(){
  FeedbackCategoryTests.Run();
  {var nr=Path.Combine(Path.GetTempPath(),"elden-feedback-nearby-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(Path.Combine(nr,"data/guides"));
   try{
    File.WriteAllText(Path.Combine(nr,"data/guides/library.json"),"{\"schemaVersion\":1,\"defaultGuideId\":\"g\",\"guides\":[],\"modules\":[{\"id\":\"mod\",\"title\":\"m\",\"maps\":[],\"coverageComplete\":true,\"coverageNote\":\"\",\"steps\":[{\"id\":\"near\",\"title\":\"附近赐福\",\"status\":\"ready\",\"detectorReady\":true,\"locationVerified\":true,\"required\":true,\"sources\":[],\"requires\":[]},{\"id\":\"far\",\"title\":\"远处\",\"status\":\"ready\",\"detectorReady\":true,\"locationVerified\":true,\"required\":true,\"sources\":[],\"requires\":[]}]}]}");
    File.WriteAllText(Path.Combine(nr,"data/guides/world-marker-targets.json"),"{\"targets\":[{\"stepId\":\"near\",\"flag\":\"7\",\"map\":\"m10_00_00_00\",\"position\":[3,0,4],\"kind\":\"grace\"},{\"stepId\":\"far\",\"flag\":\"8\",\"map\":\"m10_00_00_00\",\"position\":[300,0,0],\"kind\":\"item\"}]}");
    var s=JsonSerializer.SerializeToElement(new{map="m10_00_00_00",position=new{x=0f,y=0f,z=0f},flags=new Dictionary<string,bool>{{"7",true}}});
    var j=JsonSerializer.SerializeToElement(NearbyContext(s,nr));var t=j.GetProperty("targets").EnumerateArray().ToList();
    if(t.Count!=1||t[0].GetProperty("stepId").GetString()!="near"||t[0].GetProperty("module").GetString()!="mod"||!t[0].GetProperty("done").GetBoolean()||Math.Abs(t[0].GetProperty("meters").GetSingle()-5f)>0.01f)throw new Exception("Feedback nearby context missed the 5 m grace or listed the 300 m item");
   }finally{try{Directory.Delete(nr,true);}catch{}}}
  var root=Path.Combine(Path.GetTempPath(),"elden-feedback-test-"+Guid.NewGuid().ToString("N"));var store=new FeedbackStore(root);Directory.CreateDirectory(root);
  try{
   var snapshot=JsonSerializer.SerializeToElement(new{at=DateTimeOffset.Now,map="test",slot=2,position=new{x=1,y=2,z=3},flags=new Dictionary<string,bool?>{{"1",null}}});
   File.WriteAllText(Path.Combine(root,"offline-navigation-status.json"),"{\"goal\":\"at-click\"}");
   var draft=new FeedbackDraft(DateTimeOffset.Now,snapshot,"测试目标",null,Task.FromResult(new FeedbackCapture(null,"fixture: game not running")),CaptureContext(root));
   File.WriteAllText(Path.Combine(root,"offline-navigation-status.json"),"{\"goal\":\"at-submit\"}");
   bool rejected=false;try{store.Save("问题"," ",draft,snapshot,"测试目标",root).GetAwaiter().GetResult();}catch(ArgumentException){rejected=true;}if(!rejected||store.List().Count!=0)throw new Exception("Empty feedback published");
   var saved=store.Save("问题","导航指向墙后\n第二行 ../ remains plain text",draft,snapshot,"更新后的目标",root).GetAwaiter().GetResult();
   if(store.List().Count!=1||store.List()[0].description!=saved.description||!File.Exists(Path.Combine(saved.folder,"click-context.json"))||!File.Exists(Path.Combine(saved.folder,"submit-context.json")))throw new Exception("Feedback bundle lost description or both contexts");
   if(!File.ReadAllText(Path.Combine(saved.folder,"at-open/offline-navigation-status.json")).Contains("at-click")||!File.ReadAllText(Path.Combine(saved.folder,"offline-navigation-status.json")).Contains("at-submit"))throw new Exception("Typing-time navigation changes replaced issue-time evidence");
   Directory.CreateDirectory(Path.Combine(root,"incomplete"));if(store.List().Count!=1)throw new Exception("Partial feedback bundle appeared submitted");
   if(FeedbackCharacter.Read(saved.folder).state!="none"||FeedbackCharacter.Loadable(saved.folder))throw new Exception("Missing character save reported as attached");
   FeedbackCharacter.MarkRequested(saved.folder);if(FeedbackCharacter.Read(saved.folder).state!="requested"||FeedbackCharacter.Loadable(saved.folder))throw new Exception("Requested character save treated as loadable");
   File.WriteAllText(Path.Combine(saved.folder,"character-save.json"),"{\"state\":\"saved\",\"character\":\"测试\",\"snapshotId\":\"x\",\"at\":\"2026-10-21T19:00:00+08:00\"}");if(!FeedbackCharacter.Loadable(saved.folder)||!FeedbackCharacter.Text(saved.folder).Contains("测试"))throw new Exception("Saved character not loadable");
   var badId=false;try{FeedbackCharacter.Request("--feedback-restore","../x");}catch(ArgumentException){badId=true;}if(!badId)throw new Exception("Invalid feedback id passed to save tool");
   using var doc=JsonDocument.Parse(File.ReadAllText(Path.Combine(saved.folder,"click-context.json")));if(doc.RootElement.GetProperty("snapshot").GetProperty("flags").GetProperty("1").ValueKind!=JsonValueKind.Null)throw new Exception("Unknown flag converted to false in report");
   // Claude 2026-11-10 (user ticket 180738): the user's own withdraw / walked-and-passed marks.
   static bool Refused(Action act){try{act();return false;}catch(InvalidOperationException){return true;}}
   var reportFile=Path.Combine(saved.folder,"report.json");
   if(!Refused(()=>store.UserMark(saved,"accept")))throw new Exception("Unanswered feedback marked as walked and passed");
   var withdrawn=store.UserMark(saved,"withdraw");var listed=store.List().Single();
   if(withdrawn.status!=Withdrawn||listed.status!=Withdrawn||listed.statusBeforeUserMark!="待处理"||listed.description!=saved.description||!listed.Display.Contains(Withdrawn))throw new Exception("Withdraw did not persist or lost the report");
   if(!Refused(()=>store.UserMark(listed,"accept")))throw new Exception("Withdrawn feedback marked as walked and passed");
   var restored=store.UserMark(listed,"undo");listed=store.List().Single();
   if(restored.status!="待处理"||listed.status!="待处理"||listed.statusBeforeUserMark!=null||File.ReadAllText(reportFile).Contains("userWithdrawnAt"))throw new Exception("Undo withdraw did not restore the pending ticket");
   // The repair side answers the ticket; its byte-order mark, extra keys and wording must survive the user's mark.
   var answered=JsonNode.Parse(File.ReadAllText(reportFile))!.AsObject();answered["status"]="已修复·待实走";answered["response"]="已改";answered["release"]="batch-test";
   File.WriteAllText(reportFile,answered.ToJsonString(),new UTF8Encoding(true));
   listed=store.List().Single();var accepted=store.UserMark(listed,"accept");listed=store.List().Single();var stored=File.ReadAllText(reportFile);
   if(accepted.status!=Accepted||listed.status!=Accepted||listed.statusBeforeUserMark!="已修复·待实走"||listed.response!="已改"||File.ReadAllBytes(reportFile)[0]!=0xEF||!stored.Contains("batch-test")||!stored.Contains("已改")||!stored.Contains("userAcceptedAt")||!listed.Display.Contains(Accepted))throw new Exception("Walked-and-passed mark lost the repair side's fields or encoding");
   if(!Refused(()=>store.UserMark(listed,"withdraw")))throw new Exception("Second user mark replaced the first without undo");
   store.UserMark(listed,"undo");listed=store.List().Single();stored=File.ReadAllText(reportFile);
   if(listed.status!="已修复·待实走"||stored.Contains("userAcceptedAt")||stored.Contains("statusBeforeUserMark")||!stored.Contains("batch-test")||File.ReadAllBytes(reportFile)[0]!=0xEF)throw new Exception("Undo walked-and-passed did not restore the answered ticket");
   if(!Refused(()=>store.UserMark(listed,"undo")))throw new Exception("Undo accepted on an unmarked ticket");
   if(File.ReadAllLines(Path.Combine(root,"user-actions.jsonl")).Length!=4)throw new Exception("User marks were not logged once each");
   // 3-level priority tests (ticket 20261115-164320-2b3b8e0d)
   if(saved.priority!=PriorityNormal||!saved.Display.Contains("[P2 中]"))throw new Exception("Default priority should be P2");
   var p1=store.Save("问题","高优断线",draft,snapshot,"目标",root,priority:PriorityHigh).GetAwaiter().GetResult();
   if(p1.priority!=PriorityHigh||!p1.Display.Contains("[P1 高]")||!File.ReadAllText(Path.Combine(p1.folder,"report.json")).Contains("\"priority\": \"P1\""))throw new Exception("P1 priority did not persist");
   // Ticket 49af2fa5: optional F11 save-acceptance flag selectable for P2 (default true for P1, false for P2/P3)
   if(!DefaultSaveAcceptance(PriorityHigh)||DefaultSaveAcceptance(PriorityNormal)||DefaultSaveAcceptance(PriorityLow))throw new Exception("DefaultSaveAcceptance priority policy mismatch");
   var p2WithSave=store.Save("问题","P2 可选存档验收",draft,snapshot,"目标",root,priority:PriorityNormal,saveAcceptanceRequested:true).GetAwaiter().GetResult();
   if(p2WithSave.saveAcceptanceRequested!=true||!File.ReadAllText(Path.Combine(p2WithSave.folder,"report.json")).Contains("\"saveAcceptanceRequested\": true")||store.List().Single(x=>x.id==p2WithSave.id).saveAcceptanceRequested!=true)throw new Exception("P2 saveAcceptanceRequested did not persist");
   var p1NoSave=store.Save("问题","P1 不附带存档",draft,snapshot,"目标",root,priority:PriorityHigh,saveAcceptanceRequested:false).GetAwaiter().GetResult();
   if(p1NoSave.saveAcceptanceRequested!=false||!File.ReadAllText(Path.Combine(p1NoSave.folder,"report.json")).Contains("\"saveAcceptanceRequested\": false"))throw new Exception("Explicit saveAcceptanceRequested=false did not persist");
   var badPrio=false;try{store.Save("问题","x",draft,snapshot,"目标",root,priority:"P9").GetAwaiter().GetResult();}catch(ArgumentException){badPrio=true;}if(!badPrio)throw new Exception("Invalid priority accepted");
   // Playthrough / clearCount tests (ticket 20261122-195933-3f088a5a)
   if(saved.playthrough!=null||saved.clearCount!=null||File.ReadAllText(Path.Combine(saved.folder,"report.json")).Contains("\"playthrough\""))throw new Exception("Missing playthrough fabricated a cycle count");
   var ngSnap=JsonSerializer.SerializeToElement(new{at=DateTimeOffset.Now,map="m60_42_36_00",saveSlot=1,clearCount=2,playthrough=3,position=new{x=1,y=2,z=3}});
   var ngDraft=new FeedbackDraft(DateTimeOffset.Now,ngSnap,"测试目标",null,Task.FromResult(new FeedbackCapture(null,"fixture")));
   var ngSaved=store.Save("问题","三周目导航问题",ngDraft,ngSnap,"测试目标",root).GetAwaiter().GetResult();
   var ngJson=File.ReadAllText(Path.Combine(ngSaved.folder,"report.json"));
   if(ngSaved.playthrough!=3||ngSaved.clearCount!=2||!ngSaved.Display.Contains("[第3周目]")||!ngJson.Contains("\"playthrough\": 3")||!ngJson.Contains("\"clearCount\": 2"))throw new Exception("Playthrough did not persist or display");
   var ngMarked=store.UserMark(ngSaved,"withdraw");var ngListed=store.List().Single(x=>x.id==ngSaved.id);
   if(ngMarked.playthrough!=3||ngListed.playthrough!=3||ngListed.clearCount!=2)throw new Exception("UserMark lost playthrough metadata");
   // P1-7: capture-info.json versions must record elden_ground_guide.dll SHA256 (portable ground-guide/, diagnosticRoot, AppContext.BaseDirectory, dev bin-v45/) even while shared-opened
   var ggDir=Path.Combine(root,"ground-guide");Directory.CreateDirectory(ggDir);
   var fakeDllPath=Path.Combine(ggDir,"elden_ground_guide.dll");
   var fakeDllBytes=Encoding.UTF8.GetBytes("p1-7-native-dll-fixture");
   File.WriteAllBytes(fakeDllPath,fakeDllBytes);
   var expectedDllSha=Convert.ToHexString(SHA256.HashData(fakeDllBytes));
   using(var _hold=new FileStream(fakeDllPath,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete)){
    var dllSaved=store.Save("问题","原生DLL哈希测试",draft,snapshot,"测试目标",root).GetAwaiter().GetResult();
    using var ciDoc=JsonDocument.Parse(File.ReadAllText(Path.Combine(dllSaved.folder,"capture-info.json")));
    if(!ciDoc.RootElement.GetProperty("versions").TryGetProperty("elden_ground_guide.dll",out var gotSha)||gotSha.GetString()!=expectedDllSha)
     throw new Exception("capture-info.json missing or mismatched portable ground-guide/elden_ground_guide.dll SHA256");
   }
   Directory.Delete(ggDir,true);
   var rootDllBytes=Encoding.UTF8.GetBytes("p1-7-root-dll-fixture");
   var rootDllPath=Path.Combine(root,"elden_ground_guide.dll");
   File.WriteAllBytes(rootDllPath,rootDllBytes);
   var expectedRootSha=Convert.ToHexString(SHA256.HashData(rootDllBytes));
   var rootDllSaved=store.Save("问题","根目录原生DLL哈希测试",draft,snapshot,"测试目标",root).GetAwaiter().GetResult();
   using(var ciDoc2=JsonDocument.Parse(File.ReadAllText(Path.Combine(rootDllSaved.folder,"capture-info.json")))){
    if(!ciDoc2.RootElement.GetProperty("versions").TryGetProperty("elden_ground_guide.dll",out var gotSha2)||gotSha2.GetString()!=expectedRootSha)
     throw new Exception("capture-info.json missing or mismatched root elden_ground_guide.dll SHA256");
   }
   File.Delete(rootDllPath);
   // R236 (ticket e3a25e52): auto-detect nearby Sites of Grace & persist suggestedNearestGrace in report.json
   var grRoot=Path.Combine(Path.GetTempPath(),"elden-feedback-grace-"+Guid.NewGuid().ToString("N"));
   Directory.CreateDirectory(Path.Combine(grRoot,"data/guides"));
   try{
    File.WriteAllText(Path.Combine(grRoot,"data/guides/library.json"),"{\"schemaVersion\":1,\"defaultGuideId\":\"g\",\"guides\":[],\"modules\":[{\"id\":\"m\",\"title\":\"m\",\"maps\":[],\"coverageComplete\":true,\"coverageNote\":\"\",\"steps\":[{\"id\":\"native.grace.76223\",\"title\":\"利耶尼亚湖（东岸）赐福\",\"status\":\"ready\",\"detectorReady\":true,\"locationVerified\":true,\"required\":true,\"sources\":[],\"requires\":[]},{\"id\":\"native.grace.76222\",\"title\":\"门前镇大桥赐福\",\"status\":\"ready\",\"detectorReady\":true,\"locationVerified\":true,\"required\":true,\"sources\":[],\"requires\":[]}]}]}");
    File.WriteAllText(Path.Combine(grRoot,"data/guides/world-marker-targets.json"),"{\"targets\":[{\"stepId\":\"native.grace.76223\",\"flag\":\"76223\",\"map\":\"m60_38_45_00\",\"position\":[-32.49,237.86,-20.37],\"kind\":\"grace\"},{\"stepId\":\"native.grace.76222\",\"flag\":\"76222\",\"map\":\"m60_38_43_00\",\"position\":[0,237,0],\"kind\":\"grace\"}]}");
    var gSnap=JsonSerializer.SerializeToElement(new{map="m60_38_45_00",position=new{x=-34.35f,y=237.81f,z=-19.62f}});
    var detected=DetectGraceOptions(gSnap,grRoot);
    if(detected.Count!=2||detected[0].flag!="76223"||!detected[0].autoDetected||(detected[0].meters??99f)>5f||detected[1].autoDetected)
     throw new Exception("DetectGraceOptions failed to auto-detect closest grace 76223");
    var graceSaved=store.Save("问题","",draft,gSnap,"锻造石【３】×3",root,suggestedNearestGrace:detected[0]).GetAwaiter().GetResult();
    if(graceSaved.suggestedNearestGrace?.flag!="76223"||!graceSaved.description.Contains("76223")||!File.ReadAllText(Path.Combine(graceSaved.folder,"report.json")).Contains("\"suggestedNearestGrace\""))
     throw new Exception("Suggested nearest grace did not persist to report.json or description");
    var graceReloaded=store.List().Single(x=>x.id==graceSaved.id);
    if(graceReloaded.suggestedNearestGrace?.flag!="76223")throw new Exception("Reloaded feedback lost suggestedNearestGrace");
   }finally{try{Directory.Delete(grRoot,true);}catch{}}
  }finally{Directory.Delete(root,true);}
  FeedbackWindow.EnglishUiTests();
 }
}

static class FeedbackScreenshots {
 [DllImport("user32.dll")]static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")]static extern uint GetWindowThreadProcessId(IntPtr hwnd,out uint pid);
 static long captureUntil;
 public static bool NavigationCaptureForeground(){if(System.Threading.Volatile.Read(ref capturing)==0||Environment.TickCount64>System.Threading.Interlocked.Read(ref captureUntil))return false;GetWindowThreadProcessId(GetForegroundWindow(),out var pid);return pid==(uint)Environment.ProcessId;}
 static JsonElement? CaptureNavigation(){try{using var d=JsonDocument.Parse(File.ReadAllText(Path.GetFullPath(Path.Combine(Hud.Root,"../elden-ground-guide/bin-v45/native-status.json"))));return d.RootElement.Clone();}catch{return null;}}
 [StructLayout(LayoutKind.Sequential)]struct Rect{public int left,top,right,bottom;}
 [DllImport("user32.dll")]static extern bool GetWindowRect(IntPtr hwnd,out Rect rect);
 [DllImport("user32.dll")]static extern bool PrintWindow(IntPtr hwnd,IntPtr dc,uint flags);
 static int capturing;
 public static byte[]? Guide(Window window){try{var dpi=VisualTreeHelper.GetDpi(window);var bitmap=new RenderTargetBitmap(Math.Max(1,(int)(window.ActualWidth*dpi.DpiScaleX)),Math.Max(1,(int)(window.ActualHeight*dpi.DpiScaleY)),96*dpi.DpiScaleX,96*dpi.DpiScaleY,PixelFormats.Pbgra32);bitmap.Render(window);var png=new PngBitmapEncoder();png.Frames.Add(BitmapFrame.Create(bitmap));using var stream=new MemoryStream();png.Save(stream);return stream.ToArray();}catch{return null;}}
 public static Task<FeedbackCapture> Game()=>Task.Run(async()=>{
  if(System.Threading.Interlocked.Exchange(ref capturing,1)!=0)return new FeedbackCapture(null,UiI18n.T("上一次游戏画面读取尚未完成","Previous game capture still in progress"));
  System.Threading.Interlocked.Exchange(ref captureUntil,Environment.TickCount64+2500);
  try{
   var games=KnownBuilds.LiveGames();if(games.Length!=1){foreach(var g in games)g.Dispose();return new FeedbackCapture(null,UiI18n.T("未找到唯一游戏窗口","No unique game window found"));}
   using var game=games[0];var hwnd=game.MainWindowHandle;if(hwnd==IntPtr.Zero||!GetWindowRect(hwnd,out var r))return new FeedbackCapture(null,UiI18n.T("游戏窗口不可用","Game window unavailable"));var width=r.right-r.left;var height=r.bottom-r.top;
   if(width<100||height<100||width>8192||height>8192)return new FeedbackCapture(null,UiI18n.T("游戏窗口尺寸不可用","Game window dimensions unavailable"));
   // A UI-automation click or accessibility activation may foreground the HUD.
   // Permit the same fresh route briefly while our own app captures it, then
   // wait for the 250 ms producer tick and a native drawing frame.
   await Task.Delay(500);
   var foreground=GetForegroundWindow()==hwnd;var before=CaptureNavigation();
   using var bitmap=new System.Drawing.Bitmap(width,height,System.Drawing.Imaging.PixelFormat.Format32bppRgb);using(var graphics=System.Drawing.Graphics.FromImage(bitmap)){var dc=graphics.GetHdc();try{if(!PrintWindow(hwnd,dc,2))return new FeedbackCapture(null,UiI18n.T("游戏未提供窗口画面","Game did not provide a window frame"));}finally{graphics.ReleaseHdc(dc);}}var capturedAt=DateTimeOffset.Now;
   int low=255,high=0;for(int x=0;x<width;x+=Math.Max(1,width/24))for(int y=0;y<height;y+=Math.Max(1,height/24)){var p=bitmap.GetPixel(x,y);int v=(p.R+p.G+p.B)/3;low=Math.Min(low,v);high=Math.Max(high,v);}
   if(high-low<8)return new FeedbackCapture(null,UiI18n.T("游戏窗口画面为空，已保留向导截图与诊断数据","Game window frame was blank; HUD screenshot and diagnostics were preserved"));
   var capturedMs=capturedAt.ToUnixTimeMilliseconds();JsonElement? after=null;for(int i=0;i<8;i++){await Task.Delay(250);after=CaptureNavigation();if(after is JsonElement ae&&ae.TryGetProperty("atMs",out var am)&&am.ValueKind==JsonValueKind.Number&&am.GetDouble()>=capturedMs)break;}
   // The native renderer draws inside the game's own frames. If the game produced no frames
   // across the capture, overlay the current route as a clearly labelled top-down composite.
   var (framesAdvanced,routeDrawn)=RenderGate.CapturedFrame(before,after,capturedMs);var route=WorldMarkerBridge.LastRoute;var composited=!framesAdvanced&&route!=null&&FeedbackComposite.Draw(bitmap,route);
   var navigation=JsonSerializer.SerializeToElement(new{foregroundBefore=foreground,foregroundAfter=GetForegroundWindow()==hwnd,gameFramesAdvancedAcrossCapture=framesAdvanced,routeDrawnInCapturedFrame=routeDrawn,composited,compositeNote=composited?"游戏在采集期间未出帧；右下角路线为 HUD 合成的俯视投影，不是游戏内渲染":null,before,after,pixelVerification="请在预览中确认路线；绘制状态不代替图像核对"});
   using var output=new MemoryStream();bitmap.Save(output,System.Drawing.Imaging.ImageFormat.Png);return new FeedbackCapture(output.ToArray(),routeDrawn?UiI18n.T("游戏窗口截图；采集帧内已绘制路线","Game screenshot captured; route rendered in frame"):composited?UiI18n.T("游戏窗口截图；游戏未出帧，路线为合成叠加（非游戏内渲染）","Game screenshot captured; game idle, route composited as top-down overlay"):framesAdvanced?UiI18n.T("游戏窗口截图；采集帧内未绘制路线（见导航状态原因）","Game screenshot captured; route not drawn in frame (see nav status)"):UiI18n.T("游戏窗口截图；无法确认采集帧是否含路线","Game screenshot captured; unable to confirm route overlay in frame"),capturedAt,width,height,navigation);
  }catch(Exception ex){return new FeedbackCapture(null,UiI18n.T("游戏画面未取得：","Game screenshot unavailable: ")+ex.GetType().Name);}finally{System.Threading.Interlocked.Exchange(ref capturing,0);}
 });
}

// R219 Ticket 560db0db: prefer portable save-hotkeys/EldenSaveHotkeys.exe when bundled alongside the HUD,
// falling back to the dev repo path ../elden-save-hotkeys/bin/EldenSaveHotkeys.exe.
static class SaveHotkeysPath {
 public static string Resolve(){
  var candidates=new[]{
   Path.GetFullPath(Path.Combine(Hud.Root,"save-hotkeys","EldenSaveHotkeys.exe")),
   Path.GetFullPath(Path.Combine(Hud.Root,"..","save-hotkeys","EldenSaveHotkeys.exe")),
   Path.GetFullPath(Path.Combine(Hud.Root,"../elden-save-hotkeys/bin/EldenSaveHotkeys.exe")),
  };
  return candidates.FirstOrDefault(File.Exists)??candidates[0];
 }
}

// Claude 2026-10-21 (Xiannan): attach the character at submit time; load it back from history for acceptance.
// The save tool (elden-save-hotkeys) does the native save / title-screen restore and writes the status files.
static class FeedbackCharacter {
 static string Exe=>SaveHotkeysPath.Resolve();
 public static void Request(string flag,string id){if(!System.Text.RegularExpressions.Regex.IsMatch(id,@"^\d{8}-\d{6}-[a-f0-9]{8}$"))throw new ArgumentException(UiI18n.T("反馈编号无效","Invalid feedback ticket ID"));Process.Start(new ProcessStartInfo(Exe,flag+" "+id){UseShellExecute=true,WindowStyle=ProcessWindowStyle.Hidden});}
 public static void MarkRequested(string folder)=>File.WriteAllText(Path.Combine(folder,"character-save.json"),JsonSerializer.Serialize(new{state="requested",at=DateTimeOffset.Now}),new UTF8Encoding(false));
 public sealed record Status(string state,string? character,string? error,DateTimeOffset? at);
 public static Status Read(string folder,string file="character-save.json"){
  try{var path=Path.Combine(folder,file);if(!File.Exists(path))return new("none",null,null,null);using var d=JsonDocument.Parse(File.ReadAllText(path));var r=d.RootElement;
   string? S(string n)=>r.TryGetProperty(n,out var v)&&v.ValueKind==JsonValueKind.String?v.GetString():null;
   DateTimeOffset? at=r.TryGetProperty("at",out var a)&&a.TryGetDateTimeOffset(out var t)?t:null;
   return new(S("state")??"unknown",S("character"),S("error"),at);}
  catch{return new("unknown",null,UiI18n.T("状态文件无法读取","Unable to read status file"),null);}
 }
 public static bool Loadable(string folder)=>Read(folder).state=="saved";
 public static string Text(string folder){
  var s=Read(folder);var text=s.state switch{
   "saved"=>UiI18n.T($"已附带（{s.character}，{s.at?.LocalDateTime:MM-dd HH:mm:ss}）",$"Attached ({s.character}, {s.at?.LocalDateTime:MM-dd HH:mm:ss})"),
   "requested"=>(s.at is DateTimeOffset at&&DateTimeOffset.Now-at>TimeSpan.FromMinutes(2)?UiI18n.T("已请求，但存档工具未回应（是否在运行？）","Requested, but save tool did not respond (is it running?)"):UiI18n.T("正在保存…","Saving…")),
   "failed"=>UiI18n.T("未附带：","Not attached: ")+s.error,"none"=>UiI18n.T("未附带（旧反馈或当时未请求）","Not attached"),_=>UiI18n.T("状态未知","Unknown")};
  var r=Read(folder,"character-restore.json");
  if(r.state!="none")text+=UiI18n.T("\n最近一次载入：","\nLast restore: ")+(r.state switch{"loading"=>UiI18n.T("已保存当前角色，正在返回标题载入…","Current save backed up; returning to title to load…"),"loaded"=>UiI18n.T("已载入","Loaded"),"failed"=>UiI18n.T("失败：","Failed: ")+r.error,_=>r.state})+(r.at is DateTimeOffset ra?UiI18n.T($"（{ra.LocalDateTime:MM-dd HH:mm:ss}）",$" ({ra.LocalDateTime:MM-dd HH:mm:ss})"):"");
  return text;
 }
}

sealed partial class FeedbackWindow:Window {
 // The HUD does not activate on click. Capture while the game is still foreground;
 // showing this normal window first would withdraw the native route before capture.
 public async Task WaitForCapture(){try{await draft.gameCapture.WaitAsync(TimeSpan.FromSeconds(3));}catch{draft=draft with{gameCapture=Task.FromResult(new FeedbackCapture(null,UiI18n.T("游戏画面读取超时，未使用反馈窗口显示后的画面","Game capture timed out; skipped post-dialog frame")))};}}
 readonly FeedbackStore store;readonly Func<JsonElement> snapshot;readonly Func<string> goal;FeedbackDraft draft;
 readonly ComboBox category=new(){MinWidth=250,DisplayMemberPath="DisplayLabel",SelectedValuePath="id",HorizontalAlignment=HorizontalAlignment.Left,Margin=new Thickness(12,0,0,0)};
 readonly FeedbackCategories catalog;
 readonly ComboBox nearestGracePicker=new(){MinWidth=360,DisplayMemberPath="Display",HorizontalAlignment=HorizontalAlignment.Left,Margin=new Thickness(8,0,0,0)};
 readonly TextBlock nearestGraceHint=new(){FontSize=12,Foreground=new SolidColorBrush(Color.FromRgb(42,96,65)),TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,4,0,0)};
 readonly StackPanel nearestGracePanel=new(){Margin=new Thickness(0,10,0,0),Visibility=Visibility.Collapsed};
 SuggestedGraceOption? SelectedNearestGrace()=>nearestGracePanel.Visibility==Visibility.Visible&&nearestGracePicker.SelectedItem is SuggestedGraceOption g&&!string.IsNullOrEmpty(g.flag)?g:null;
 readonly TextBox description=new(){AcceptsReturn=true,TextWrapping=TextWrapping.Wrap,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,MinHeight=110,MaxLength=8000,Padding=new Thickness(10)};
 readonly TextBlock status=new(){TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,12,0,0)};
 readonly ListBox history=new(){DisplayMemberPath="Display"};readonly TextBox detail=new(){IsReadOnly=true,AcceptsReturn=true,TextWrapping=TextWrapping.Wrap,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,Padding=new Thickness(10)};
 readonly ComboBox kind=new(){Width=125,HorizontalAlignment=HorizontalAlignment.Left};readonly ComboBox priority=new(){MinWidth=155,HorizontalAlignment=HorizontalAlignment.Left,Margin=new Thickness(12,0,0,0)};readonly CheckBox saveAcceptance=new(){Margin=new Thickness(0,10,0,0)};readonly Button submit=new(){Padding=new Thickness(24,8,24,8),HorizontalAlignment=HorizontalAlignment.Right};
 readonly Button withdraw=new(){Padding=new Thickness(12,6,12,6),Margin=new Thickness(0,0,12,6),IsEnabled=false};
 readonly Button accept=new(){Padding=new Thickness(12,6,12,6),Margin=new Thickness(0,0,12,6),IsEnabled=false};
 bool submitting,submitted,saveAcceptanceUserTouched;
 string SelectedKind(){var opts=FeedbackStore.KindOptions;return kind.SelectedIndex>=0&&kind.SelectedIndex<opts.Length?opts[kind.SelectedIndex].code:"问题";}
 string SelectedPriorityCode(){var opts=FeedbackStore.PriorityOptions;return priority.SelectedIndex>=0&&priority.SelectedIndex<opts.Length?opts[priority.SelectedIndex].code:FeedbackStore.PriorityNormal;}
 // The interface preview drives the buttons without dialogs and lets errors surface.
 internal bool quiet;
 public FeedbackWindow(Window owner,Func<JsonElement> sample,Func<string> currentGoal,bool capture=true,FeedbackStore? storeOverride=null,IssueBridge? issueBridge=null,FeedbackCategories? categoryOverride=null){
  if(capture)Owner=owner;snapshot=sample;goal=currentGoal;store=storeOverride??new(Path.Combine(Hud.Root,"feedback"));catalog=categoryOverride??store.Categories;bridge=issueBridge??new IssueBridge(store.Root,Path.GetDirectoryName(store.Root)!);
  var opened=snapshot();if(capture)FeedbackStore.RequestNearbyEntities(Hud.Root);draft=new(DateTimeOffset.Now,opened.ValueKind==JsonValueKind.Undefined?default:opened.Clone(),goal(),capture?FeedbackScreenshots.Guide(owner):null,capture?FeedbackScreenshots.Game():Task.FromResult(new FeedbackCapture(null,UiI18n.T("界面预览，不采集游戏画面","UI preview; game capture skipped"))),capture?FeedbackStore.CaptureContext(Hud.Root):null);
  Title=UiI18n.T("问题与建议 · 赐福引路","Feedback & Bug Report · GraceTrail");Width=840;Height=650;MinWidth=650;MinHeight=500;WindowStartupLocation=WindowStartupLocation.CenterScreen;FontFamily=UiI18n.Font;FontSize=14;Background=new SolidColorBrush(Color.FromRgb(244,246,249));Foreground=Brushes.Black;
  kind.ItemsSource=FeedbackStore.KindOptions.Select(x=>x.label).ToArray();kind.SelectedIndex=0;
  priority.ToolTip=UiI18n.T("选择问题优先级（P1 高 / P2 中 / P3 低），默认 P2 中。","Select priority (P1 High / P2 Normal / P3 Low). Default: P2 Normal.");
  submit.Content=UiI18n.T("提交","Submit");
  withdraw.Content=UiI18n.T("撤回","Withdraw");withdraw.ToolTip=UiI18n.T("提错了或不用处理了：标成“用户撤回”，这张单不再处理。可以取消。","Mark as Withdrawn if filed by mistake or no longer needed. Can be undone.");
  accept.Content=UiI18n.T("实走通过","Walked & Passed");accept.ToolTip=UiI18n.T("自己走过、确认没问题时可以点。可选：不点也算处理完。可以取消。","Optional: mark as verified in-game after walking the fix. Can be undone.");
  var tabs=feedbackTabs;Content=tabs;
  var form=new Grid{Margin=new Thickness(20)};foreach(var h in new[]{GridLength.Auto,GridLength.Auto,GridLength.Auto,new GridLength(1,GridUnitType.Star),GridLength.Auto,GridLength.Auto})form.RowDefinitions.Add(new RowDefinition{Height=h});
  var context=new TextBlock{Text=UiI18n.T("当前目标：","Current Goal: ")+draft.openedGoal+"\n"+ContextText(draft.openedSnapshot),TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,0,14)};form.Children.Add(context);
  var categoryRow=new WrapPanel();categoryRow.Children.Add(kind);priority.ItemsSource=FeedbackStore.PriorityOptions.Select(x=>x.label).ToArray();priority.SelectedIndex=1;categoryRow.Children.Add(priority);category.ItemsSource=catalog.Items.Prepend(new FeedbackCategory("","选择反馈类别…","","Select category…",""));category.SelectedIndex=0;categoryRow.Children.Add(category);category.ToolTip=UiI18n.T("选择常用类别即可直接提交；其他问题请填写说明。","Choose a common category to submit directly, or add details below.");Grid.SetRow(categoryRow,1);form.Children.Add(categoryRow);
  var label=new TextBlock{Text=UiI18n.T("选择类别即可提交。补充说明可不填；其他问题请填写说明。","Select a category to submit. Extra notes are optional except for 'Other Issue'."),TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,14,0,8)};var labelPanel=new StackPanel();labelPanel.Children.Add(label);
  // R236 (ticket e3a25e52): direct nearest-grace selector with automatic nearby-grace detection around player position
  var graceOptions=FeedbackStore.DetectGraceOptions(draft.openedSnapshot,Path.GetDirectoryName(store.Root)??Hud.Root);
  var autoGrace=graceOptions.FirstOrDefault(g=>g.autoDetected);
  var pickerItems=new List<SuggestedGraceOption>{new("","","","")};pickerItems.AddRange(graceOptions);
  nearestGracePicker.ItemsSource=pickerItems;
  nearestGracePicker.SelectedIndex=autoGrace!=null?1:0;
  nearestGracePicker.ToolTip=UiI18n.T("选择希望更换为的最近赐福；若角色正站在赐福附近会自动预选该赐福。","Choose the desired nearest Site of Grace; automatically pre-selected when standing near a grace.");
  var graceRow=new WrapPanel{VerticalAlignment=VerticalAlignment.Center};
  graceRow.Children.Add(new TextBlock{Text=UiI18n.T("更换为最近赐福：","Change Nearest Grace:"),VerticalAlignment=VerticalAlignment.Center});
  graceRow.Children.Add(nearestGracePicker);
  nearestGracePanel.Children.Add(graceRow);
  nearestGraceHint.Text=autoGrace!=null
   ?UiI18n.T($"已自动检测到角色身边赐福：{autoGrace.name}（flag={autoGrace.flag}，约 {autoGrace.meters:0.0} 米），也可从下拉框更换其他赐福。",$"Auto-detected nearby grace: {autoGrace.LocalizedName} (flag={autoGrace.flag}, ~{autoGrace.meters:0.0} m). You may also choose another grace from the list.")
   :UiI18n.T("未在角色身边检测到赐福，可从下拉框手动选择希望更换的最近赐福。","No grace detected next to player; select the desired nearest grace from the list.");
  nearestGracePanel.Children.Add(nearestGraceHint);
  labelPanel.Children.Add(nearestGracePanel);
  saveAcceptance.Content=UiI18n.T("同时保存本地验收存档（写入 F11 存档管理器；P1 默认勾选，P2/P3 可选）","Also save local F11 verification snapshot (default for P1; optional for P2/P3)");
  saveAcceptance.ToolTip=UiI18n.T("勾选后会把此刻角色与攻略进度保存到本地 F11 存档管理器，方便修复后回档验收；脱敏反馈包（.wgfb.zip）本身绝不包含存档文件。","Saves a local character & guide snapshot in F11 Save Manager for re-testing after fixes. Exported .wgfb.zip packages never contain save files.");
  saveAcceptance.IsChecked=FeedbackStore.DefaultSaveAcceptance(SelectedPriorityCode());
  saveAcceptance.Click+=(_,_)=>{saveAcceptanceUserTouched=true;};
  priority.SelectionChanged+=(_,_)=>{if(!saveAcceptanceUserTouched)saveAcceptance.IsChecked=FeedbackStore.DefaultSaveAcceptance(SelectedPriorityCode());};
  labelPanel.Children.Add(saveAcceptance);
  AddIssueSubmitControls(labelPanel);AddRelatedControls(labelPanel);Grid.SetRow(labelPanel,2);form.Children.Add(labelPanel);Grid.SetRow(description,3);form.Children.Add(description);
  var footer=new DockPanel{Margin=new Thickness(0,12,0,0)};DockPanel.SetDock(submit,Dock.Right);footer.Children.Add(submit);footer.Children.Add(new TextBlock{Text=UiI18n.T("附带当前角色存档、游戏截图、攻略截图及目标、位置、路线和日志。\n可在“截图预览”检查采集状态；反馈保存在项目本地。","Attaches character snapshot, game & HUD screenshots, active goal, coordinates, route, and logs.\nInspect captures in 'Screenshot Preview'; feedback is saved locally."),FontSize=12,TextWrapping=TextWrapping.Wrap,VerticalAlignment=VerticalAlignment.Center});Grid.SetRow(footer,4);form.Children.Add(footer);Grid.SetRow(status,5);form.Children.Add(status);
  tabs.Items.Add(new TabItem{Header=UiI18n.T("提交反馈","Submit Feedback"),Content=form});
  var capturePanel=new StackPanel{Margin=new Thickness(18)};
  var captureStatus=new TextBlock{Text=UiI18n.T("正在检查游戏截图…\n攻略截图：","Checking game screenshot…\nHUD screenshot: ")+(draft.guideImage!=null?UiI18n.T("已采集","Captured"):UiI18n.T("未取得","Unavailable")),TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,0,12)};capturePanel.Children.Add(captureStatus);
  var gamePreview=new Image{MaxHeight=260,Stretch=Stretch.Uniform};var guidePreview=new Image{MaxHeight=260,Stretch=Stretch.Uniform};
  void Preview(Image target,byte[]? bytes){if(bytes==null)return;using var stream=new MemoryStream(bytes);var bitmap=new BitmapImage();bitmap.BeginInit();bitmap.CacheOption=BitmapCacheOption.OnLoad;bitmap.DecodePixelWidth=720;bitmap.StreamSource=stream;bitmap.EndInit();bitmap.Freeze();target.Source=bitmap;}
  capturePanel.Children.Add(new TextBlock{Text=UiI18n.T("游戏截图","Game Screenshot"),Margin=new Thickness(0,6,0,6)});capturePanel.Children.Add(gamePreview);capturePanel.Children.Add(new TextBlock{Text=UiI18n.T("攻略截图（打开反馈前的状态）","HUD Screenshot (captured before opening dialog)"),Margin=new Thickness(0,12,0,6)});capturePanel.Children.Add(guidePreview);Preview(guidePreview,draft.guideImage);
  tabs.Items.Add(new TabItem{Header=UiI18n.T("截图预览","Screenshot Preview"),Content=new ScrollViewer{Content=capturePanel,VerticalScrollBarVisibility=ScrollBarVisibility.Auto}});
  Loaded+=async(_,_)=>{try{var game=await draft.gameCapture.WaitAsync(TimeSpan.FromSeconds(2));Preview(gamePreview,game.image);captureStatus.Text=UiI18n.T("游戏截图：","Game screenshot: ")+(game.image!=null?UiI18n.T($"已采集 {game.width}×{game.height}",$"Captured {game.width}×{game.height}"):game.status)+UiI18n.T("\n攻略截图：","\nHUD screenshot: ")+(draft.guideImage!=null?UiI18n.T("已采集","Captured"):UiI18n.T("未取得","Unavailable"))+UiI18n.T("\n打开反馈：","\nDialog opened: ")+draft.openedAt.ToLocalTime().ToString("HH:mm:ss.fff")+(game.capturedAt is DateTimeOffset at?UiI18n.T("；游戏截图：","; Game capture: ")+at.ToLocalTime().ToString("HH:mm:ss.fff"):"");}catch(Exception ex){captureStatus.Text=UiI18n.T("游戏截图暂未取得：","Game screenshot unavailable: ")+ex.GetType().Name+UiI18n.T("\n仍可提交描述、攻略截图与诊断数据。","\nYou can still submit your description, HUD screenshot, and diagnostics.");}};
  var listGrid=new Grid{Margin=new Thickness(12)};listGrid.ColumnDefinitions.Add(new ColumnDefinition{Width=new GridLength(280)});listGrid.ColumnDefinitions.Add(new ColumnDefinition());listGrid.RowDefinitions.Add(new RowDefinition{Height=GridLength.Auto});listGrid.RowDefinitions.Add(new RowDefinition());listGrid.RowDefinitions.Add(new RowDefinition{Height=GridLength.Auto});Grid.SetRow(history,1);Grid.SetRow(detail,1);AddHistorySearch(listGrid);history.Margin=new Thickness(0,0,12,0);listGrid.Children.Add(history);Grid.SetColumn(detail,1);listGrid.Children.Add(detail);
  var bar=new WrapPanel{Margin=new Thickness(0,12,0,0)};var refresh=new Button{Content=UiI18n.T("刷新记录","Refresh"),Padding=new Thickness(12,6,12,6),Margin=new Thickness(0,0,12,6)};refresh.Click+=(_,_)=>Refresh();bar.Children.Add(refresh);var folder=new Button{Content=UiI18n.T("打开反馈文件夹","Open Folder"),Padding=new Thickness(12,6,12,6),Margin=new Thickness(0,0,12,6)};folder.Click+=(_,_)=>{var path=(history.SelectedItem as FeedbackEntry)?.folder??store.Root;Directory.CreateDirectory(path);Process.Start(new ProcessStartInfo("explorer.exe",'"'+path+'"'){UseShellExecute=true});};bar.Children.Add(folder);
  var load=new Button{Content=UiI18n.T("载入当时角色验收…","Load Snapshot Save…"),Padding=new Thickness(12,6,12,6),Margin=new Thickness(0,0,12,6),IsEnabled=false,ToolTip=UiI18n.T("先把正在玩的角色带备注保存到 F11 存档管理器，再返回标题载入提交反馈时的角色","Backs up your active save in F11 Save Manager, then returns to title to load the feedback snapshot save.")};
  load.Click+=(_,_)=>{if(history.SelectedItem is not FeedbackEntry e)return;var c=FeedbackCharacter.Read(e.folder);if(c.state!="saved"){load.IsEnabled=false;return;}
   var ok=System.Windows.MessageBox.Show(this,UiI18n.T($"将执行：\n1. 把正在玩的角色保存到 F11 存档管理器，备注“验收反馈 {e.id} 前自动保存的当前角色”。\n2. 返回标题，载入提交反馈时的角色（{c.character}，{c.at?.LocalDateTime:MM-dd HH:mm}），攻略进度也回到当时。\n\n验收完后，按 F11 选择这条备注存档即可回到现在的进度。\n继续吗？",$"This will:\n1. Back up your active character in F11 Save Manager.\n2. Return to title and load the feedback character ({c.character}, {c.at?.LocalDateTime:MM-dd HH:mm}) with its guide progress.\n\nPress F11 afterward to restore your current progress.\nContinue?"),UiI18n.T("载入反馈时的角色","Load Feedback Save"),MessageBoxButton.OKCancel,MessageBoxImage.Question);
   if(ok!=MessageBoxResult.OK)return;
   try{bridge.BeginRestore(e.id);FeedbackCharacter.Request("--feedback-restore",e.id);detail.Text+=UiI18n.T("\n\n已发送载入请求：存档工具会先保存当前角色，再返回标题载入。向导会短暂关闭并自动重开。","\n\nRestore requested: save tool will back up your current save and reload at title. The HUD will briefly restart.");load.IsEnabled=false;}catch(Exception ex){bridge.RestoreRequestFailed(ex.Message);System.Windows.MessageBox.Show(this,ex.Message,UiI18n.T("载入反馈时的角色","Load Feedback Save"));}};
  bar.Children.Add(load);AddIssueHistoryButtons(bar);
  // User ticket 180738: withdraw and walked-and-passed. Each button turns into its own undo once the ticket carries that mark.
  void Mark(string action){
   if(history.SelectedItem is not FeedbackEntry e)return;
   if(action=="withdraw"&&!quiet&&System.Windows.MessageBox.Show(this,UiI18n.T("撤回这张反馈？\n\n撤回后这张单不再处理；已经改过的内容不会自动还原。\n撤回后可以随时点“取消撤回”。","Withdraw this feedback?\n\nWithdrawn tickets are skipped; existing fixes are not reverted.\nYou can click 'Undo Withdraw' anytime."),UiI18n.T("撤回反馈","Withdraw Feedback"),MessageBoxButton.OKCancel,MessageBoxImage.Question)!=MessageBoxResult.OK)return;
   try{store.UserMark(e,action);}catch(Exception ex) when(!quiet){System.Windows.MessageBox.Show(this,ex.Message,UiI18n.T("反馈记录","Feedback History"));}
   Refresh();history.SelectedItem=(history.ItemsSource as IEnumerable<FeedbackEntry>)?.FirstOrDefault(x=>x.id==e.id);if(history.SelectedItem!=null)history.ScrollIntoView(history.SelectedItem);
  }
  withdraw.Click+=(_,_)=>Mark(history.SelectedItem is FeedbackEntry{status:FeedbackStore.Withdrawn}?"undo":"withdraw");
  accept.Click+=(_,_)=>{
   if(history.SelectedItem is FeedbackEntry e&&e.status!=FeedbackStore.Accepted&&bridge.Session is {phase:"active"} session&&session.issueId==e.id){BeginResultEntry(true);return;}
   Mark(history.SelectedItem is FeedbackEntry{status:FeedbackStore.Accepted}?"undo":"accept");
  };
  bar.Children.Add(withdraw);bar.Children.Add(accept);
  Grid.SetRow(bar,2);Grid.SetColumnSpan(bar,2);listGrid.Children.Add(bar);tabs.Items.Add(new TabItem{Header=UiI18n.T("历史记录","History"),Content=listGrid});
  history.SelectionChanged+=(_,_)=>{if(history.SelectedItem is FeedbackEntry e){
   var marked=FeedbackStore.IsUserMark(e.status)&&e.statusBeforeUserMark!=null?UiI18n.T($"（你标记的；标记前：{e.statusBeforeUserMark}）",$" (User mark; previously: {FeedbackStore.StatusLabel(e.statusBeforeUserMark)})"):"";
   var optional=FeedbackStore.CanAccept(e.status)?UiI18n.T("\n\n“实走通过”是可选的：自己走过、确认没问题可以点；不点也算处理完。","\n\n'Walked & Passed' is optional: click after verifying in-game, or leave as is."):"";
   var catDisplay=e.categoryLabel!=null?(UiI18n.IsEnglish?FeedbackCategories.EnglishLabel(e.categoryId,null,e.categoryLabel):e.categoryLabel):UiI18n.T("未分类","Uncategorized");
   var graceLine=e.suggestedNearestGrace is {flag.Length:>0} sg?UiI18n.T($"\n建议最近赐福：{sg.name}（flag={sg.flag}{(sg.meters is float sm?$"，约 {sm:0.0} 米":"")}）",$"\nSuggested Nearest Grace: {sg.LocalizedName} (flag={sg.flag}{(sg.meters is float sme?$", ~{sme:0.0} m":"")})"):"";
   var saveAccLine=e.saveAcceptanceRequested is bool reqSave?UiI18n.T($"\n本地存档验收：{(reqSave?"已勾选（写入 F11 存档管理器）":"未勾选")}",$"\nLocal F11 Save Verification: {(reqSave?"Requested":"Not requested")}"):"";
   detail.Text=UiI18n.T($"反馈单号：{e.id}\n{e.createdAt.LocalDateTime:yyyy-MM-dd HH:mm:ss}\n{e.kind} · {e.status}{marked}\n优先级：{FeedbackStore.PriorityLabel(e.priority)}\n周目：{FeedbackStore.PlaythroughLabel(e.playthrough)}\n类别：{catDisplay}{graceLine}{saveAccLine}\n目标：{e.goal}\n\n{e.description}\n\n处理说明：{e.response??"尚未处理"}{optional}\n\n角色存档：{FeedbackCharacter.Text(e.folder)}\n\n附件位置：\n{e.folder}",$"Ticket ID: {e.id}\n{e.createdAt.LocalDateTime:yyyy-MM-dd HH:mm:ss}\n{FeedbackStore.KindLabel(e.kind)} · {FeedbackStore.StatusLabel(e.status)}{marked}\nPriority: {FeedbackStore.PriorityLabel(e.priority)}\nCycle: {FeedbackStore.PlaythroughLabel(e.playthrough)}\nCategory: {catDisplay}{graceLine}{saveAccLine}\nGoal: {e.goal}\n\n{e.description}\n\nResponse: {e.response??"Pending"}{optional}\n\nCharacter Save: {FeedbackCharacter.Text(e.folder)}\n\nLocation:\n{e.folder}");load.IsEnabled=FeedbackCharacter.Loadable(e.folder);
   withdraw.Content=e.status==FeedbackStore.Withdrawn?UiI18n.T("取消撤回","Undo Withdraw"):UiI18n.T("撤回","Withdraw");withdraw.IsEnabled=e.status==FeedbackStore.Withdrawn||FeedbackStore.CanWithdraw(e.status);
   accept.Content=e.status==FeedbackStore.Accepted?UiI18n.T("取消实走通过","Undo Walked & Passed"):UiI18n.T("实走通过","Walked & Passed");accept.IsEnabled=e.status==FeedbackStore.Accepted||FeedbackStore.CanAccept(e.status);
  }else{load.IsEnabled=false;withdraw.IsEnabled=false;accept.IsEnabled=false;}};
  void UpdateSubmit(){
   var isNearestGrace=string.Equals(category.SelectedValue as string,"nearest_grace",StringComparison.Ordinal);
   nearestGracePanel.Visibility=isNearestGrace&&!IsRetestSubmission?Visibility.Visible:Visibility.Collapsed;
   nearestGracePicker.IsEnabled=!IsRetestSubmission&&!submitting&&!submitted;
   saveAcceptance.IsEnabled=!IsRetestSubmission&&!submitting&&!submitted;
   category.IsEnabled=!IsRetestSubmission&&!submitting&&!submitted;
   submit.IsEnabled=!submitting&&!submitted&&(IsRetestSubmission?!string.IsNullOrWhiteSpace(description.Text):catalog.CanSubmit(description.Text,category.SelectedValue as string)||SelectedNearestGrace()!=null);
  }
  description.TextChanged+=(_,_)=>UpdateSubmit();category.SelectionChanged+=(_,_)=>UpdateSubmit();nearestGracePicker.SelectionChanged+=(_,_)=>UpdateSubmit();submit.IsEnabled=false;submit.Click+=async(_,_)=>await Submit();PreviewKeyDown+=async(_,e)=>{if(e.Key==System.Windows.Input.Key.Enter&&System.Windows.Input.Keyboard.Modifiers.HasFlag(System.Windows.Input.ModifierKeys.Control)){e.Handled=true;await Submit();}};
  Loaded+=(_,_)=>{Refresh();description.Focus();};Closing+=(_,e)=>{if(submitting){e.Cancel=true;status.Text=UiI18n.T("正在保存反馈，请稍等。","Saving feedback, please wait.");}};
 }
 async Task Submit(){
  if(IsRetestSubmission){await SubmitRetest();return;}
  if(submitting||submitted||!catalog.CanSubmit(description.Text,category.SelectedValue as string))return;category.IsEnabled=false;submitting=true;submit.IsEnabled=false;description.IsReadOnly=true;status.Text=UiI18n.T("正在保存诊断信息…","Saving diagnostics…");
  try{var current=snapshot();var prioCode=SelectedPriorityCode();var wantSave=saveAcceptance.IsChecked==true;var entry=await store.Save(SelectedKind(),description.Text,draft,current.ValueKind==JsonValueKind.Undefined?default:current.Clone(),goal(),Hud.Root,category.SelectedValue as string,prioCode,SelectedNearestGrace(),wantSave);
   var characterNote=wantSave?UiI18n.T("角色存档：已请求保存（几秒后在“历史记录”可见）","Character save: requested (visible in History shortly)"):UiI18n.T("角色存档：未勾选附带验收存档","Character save: not requested");if(wantSave){try{FeedbackCharacter.MarkRequested(entry.folder);FeedbackCharacter.Request("--feedback-save",entry.id);}catch(Exception ex){characterNote=UiI18n.T("角色存档：未能请求存档工具（","Character save: failed to contact save tool (")+ex.Message+UiI18n.T("）",")");try{File.WriteAllText(Path.Combine(entry.folder,"character-save.json"),JsonSerializer.Serialize(new{state="failed",at=DateTimeOffset.Now,error=ex.Message}),new UTF8Encoding(false));}catch{}}}status.Text=UiI18n.T("已提交到本地，编号 "+entry.id+"。\n游戏截图："+(File.Exists(Path.Combine(entry.folder,"game.png"))?"已附带":"未取得，已保留原因")+"；攻略截图："+(File.Exists(Path.Combine(entry.folder,"guide.png"))?"已附带":"未取得")+"。\n"+characterNote+"。可以关闭页面继续游戏。","Saved locally as "+entry.id+".\nGame screenshot: "+(File.Exists(Path.Combine(entry.folder,"game.png"))?"Attached":"Unavailable (reason logged)")+"; HUD screenshot: "+(File.Exists(Path.Combine(entry.folder,"guide.png"))?"Attached":"Unavailable")+".\n"+characterNote+". You may close this window and resume playing.");submitted=true;kind.IsEnabled=false;priority.IsEnabled=false;saveAcceptance.IsEnabled=false;category.IsEnabled=false;submit.Content=UiI18n.T("已提交","Submitted");Refresh();history.SelectedItem=store.List().FirstOrDefault(x=>x.id==entry.id);}
  catch(Exception ex){status.Text=UiI18n.T("保存失败，描述仍保留：","Save failed (your text is preserved): ")+ex.Message;description.IsReadOnly=false;priority.IsEnabled=true;saveAcceptance.IsEnabled=true;category.IsEnabled=true;submit.IsEnabled=true;}
  finally{submitting=false;}
 }
 void Refresh(){var selected=(history.SelectedItem as FeedbackEntry)?.id;var q=historySearch.Text.Trim();history.ItemsSource=store.List().Where(e=>q.Length==0||$"{e.id} {e.description} {e.goal} {e.status} {FeedbackStore.StatusLabel(e.status)} {FeedbackStore.KindLabel(e.kind)} {e.categoryLabel} {FeedbackCategories.EnglishLabel(e.categoryId,null,e.categoryLabel??"")} {e.priority} {FeedbackStore.PriorityLabel(e.priority)} {FeedbackStore.PlaythroughLabel(e.playthrough)}".Contains(q,StringComparison.OrdinalIgnoreCase)).ToList();if(selected!=null)history.SelectedItem=(history.ItemsSource as IEnumerable<FeedbackEntry>)?.FirstOrDefault(e=>e.id==selected);}
 public static void RenderPreview(){
  var owner=new Window();var sample=JsonSerializer.SerializeToElement(new{at=DateTimeOffset.Now,map="m34_11_00_00",slot=0});
  // Sample tickets live in a temporary store: the preview never lists or marks real feedback.
  var temp=Path.Combine(Path.GetTempPath(),"elden-feedback-preview-"+Guid.NewGuid().ToString("N"));
  try{
   void Sample(string id,int minutesAgo,string status,string text,string? response,string? before=null){
    var d=Path.Combine(temp,id);Directory.CreateDirectory(d);var o=new JsonObject{["id"]=id,["createdAt"]=DateTimeOffset.Now.AddMinutes(-minutesAgo),["kind"]="问题",["description"]=text,["status"]=status,["goal"]="颠倒书斋｜米丽安与倒置拱桥",["folder"]=d,["response"]=response};
    if(before!=null)o["statusBeforeUserMark"]=before;File.WriteAllText(Path.Combine(d,"report.json"),o.ToJsonString(),new UTF8Encoding(false));
   }
   const string pending="20261110-180001-aaaaaaaa",answered="20261110-170001-bbbbbbbb",withdrawnId="20261110-160001-cccccccc";
   Sample(pending,5,"待处理","导航线在桥头断开",null);Sample(answered,65,"已修复·待实走","升降梯下来后箭头指向墙里","升降梯下站补了一段连接，线从门口出去。未现场核对。");Sample(withdrawnId,125,FeedbackStore.Withdrawn,"看错了，这条不用处理",null,"待处理");
   var window=new FeedbackWindow(owner,()=>sample,()=>"颠倒书斋｜米丽安与倒置拱桥",false,new FeedbackStore(temp),categoryOverride:FeedbackCategories.Load(Path.Combine(Hud.Root,"feedback"))){quiet=true};
   var root=(FrameworkElement)window.Content;var tabs=(TabControl)root;
   void Shot(string name,int w,int h){root.Measure(new Size(w,h));root.Arrange(new Rect(0,0,w,h));root.UpdateLayout();var image=new RenderTargetBitmap(w,h,96,96,PixelFormats.Pbgra32);image.Render(root);var png=new PngBitmapEncoder();png.Frames.Add(BitmapFrame.Create(image));using var file=File.Create(name);png.Save(file);}
   window.category.SelectedValue="collect_earlier";
   Shot("work/feedback-preview.png",840,620);Shot("work/feedback-preview-narrow.png",650,500);
   // History tab: pictures of the two new buttons, then a click-through of every mark and its undo.
   void Select(string id)=>window.history.SelectedItem=(window.history.ItemsSource as IEnumerable<FeedbackEntry>)?.FirstOrDefault(x=>x.id==id);
   void Click(Button b)=>b.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Primitives.ButtonBase.ClickEvent));
   void Expect(bool ok,string what){if(!ok)throw new Exception("Feedback history buttons: "+what);}
   string? Status()=>(window.history.SelectedItem as FeedbackEntry)?.status;
   string Label(Button b)=>b.Content as string??"";
   tabs.SelectedIndex=2;window.Refresh();Select(answered);
   Expect(Status()=="已修复·待实走"&&window.accept.IsEnabled&&window.withdraw.IsEnabled&&Label(window.accept)=="实走通过"&&Label(window.withdraw)=="撤回","an answered ticket offers both marks");
   Shot("work/feedback-preview-history.png",840,620);Shot("work/feedback-preview-history-narrow.png",650,500);
   Click(window.accept);Expect(Status()==FeedbackStore.Accepted&&Label(window.accept)=="取消实走通过"&&window.accept.IsEnabled&&!window.withdraw.IsEnabled,"walked-and-passed click");
   Shot("work/feedback-preview-history-accepted.png",840,620);
   Click(window.accept);Expect(Status()=="已修复·待实走"&&Label(window.accept)=="实走通过"&&window.withdraw.IsEnabled,"undo walked-and-passed click");
   Select(pending);Expect(Status()=="待处理"&&!window.accept.IsEnabled&&window.withdraw.IsEnabled,"a pending ticket can only be withdrawn");
   Click(window.withdraw);Expect(Status()==FeedbackStore.Withdrawn&&Label(window.withdraw)=="取消撤回"&&window.withdraw.IsEnabled&&!window.accept.IsEnabled,"withdraw click");
   Click(window.withdraw);Expect(Status()=="待处理"&&Label(window.withdraw)=="撤回","undo withdraw click");
   Select(withdrawnId);Expect(Status()==FeedbackStore.Withdrawn&&Label(window.withdraw)=="取消撤回"&&window.withdraw.IsEnabled&&!window.accept.IsEnabled,"a stored withdrawn ticket offers its undo");
   Click(window.withdraw);Expect(Status()=="待处理","undo of a stored withdraw");
  }finally{try{Directory.Delete(temp,true);}catch{}}
 }
 static string ContextText(JsonElement sample){try{if(sample.ValueKind!=JsonValueKind.Object)return UiI18n.T("暂未取得游戏快照，也可以提交。","Game snapshot not yet available; you can still submit.");var map=sample.TryGetProperty("map",out var m)?m.GetString():UiI18n.T("未知区域","Unknown area");var at=sample.TryGetProperty("at",out var t)?t.GetDateTimeOffset().LocalDateTime.ToString("HH:mm:ss"):UiI18n.T("未知","Unknown");var (pt,_)=FeedbackStore.ExtractPlaythrough(sample);var ng=pt is int n and >=1?UiI18n.T($" · 第{n}周目",n==1?" · NG":$" · NG+{n-1}"):"";return UiI18n.T($"快照：{at} · {map}{ng}（另会保存提交时的状态）",$"Snapshot: {at} · {map}{ng} (submit-time state is also saved)");}catch{return UiI18n.T("快照状态未知；不会解释为目标未完成。","Snapshot state unknown; will not be treated as incomplete.");}}
 // Ticket 20261205-164449-f9eb1737: verify English FeedbackWindow renders complete English UI with zero CJK leakage.
 internal static void EnglishUiTests(){
  var prevSelf=UiI18n.InSelfTest;
  var prevEnv=Environment.GetEnvironmentVariable("WITCHERGUIDE_LANG");
  var temp=Path.Combine(Path.GetTempPath(),"elden-feedback-en-test-"+Guid.NewGuid().ToString("N"));
  Directory.CreateDirectory(temp);
  try{
   UiI18n.InSelfTest=false;
   Environment.SetEnvironmentVariable("WITCHERGUIDE_LANG","en");
   UiI18n.ResetForTests();
   UiI18n.Initialize(temp);
   if(!UiI18n.IsEnglish)throw new Exception("EnglishUiTests failed to switch UiI18n to English");
   var owner=new Window();
   var sample=JsonSerializer.SerializeToElement(new{at=DateTimeOffset.Now,map="m10_00_00_00",clearCount=2,playthrough=3});
   var cats=FeedbackCategories.Load(Path.Combine(Hud.Root,"feedback"));
   var win=new FeedbackWindow(owner,()=>sample,()=>"Lump of Flesh",false,new FeedbackStore(temp),categoryOverride:cats){quiet=true};
   static bool HasCjk(string? s)=>!string.IsNullOrEmpty(s)&&System.Text.RegularExpressions.Regex.IsMatch(s,@"[\u4e00-\u9fff]");
   if(HasCjk(win.Title)||!win.Title.Contains("Feedback"))throw new Exception("English FeedbackWindow title leaked CJK or wrong: "+win.Title);
   var tabs=(TabControl)win.Content;
   var headers=tabs.Items.Cast<TabItem>().Select(ti=>ti.Header?.ToString()??"").ToArray();
   if(headers.Length!=3||headers.Any(HasCjk)||headers[0]!="Submit Feedback"||headers[1]!="Screenshot Preview"||headers[2]!="History")throw new Exception("English FeedbackWindow tab headers wrong: "+string.Join("|",headers));
   var kindLabels=(win.kind.ItemsSource as IEnumerable<string>)?.ToArray()??Array.Empty<string>();
   if(kindLabels.Length!=2||kindLabels.Any(HasCjk)||kindLabels[0]!="Bug / Issue")throw new Exception("English kind dropdown wrong: "+string.Join("|",kindLabels));
   if(win.SelectedKind()!="问题")throw new Exception("Canonical SelectedKind broke in English mode: "+win.SelectedKind());
   var prioLabels=(win.priority.ItemsSource as IEnumerable<string>)?.ToArray()??Array.Empty<string>();
   if(prioLabels.Length!=3||prioLabels.Any(HasCjk))throw new Exception("English priority dropdown leaked CJK: "+string.Join("|",prioLabels));
   var catLabels=(win.category.ItemsSource as IEnumerable<FeedbackCategory>)?.Select(c=>c.DisplayLabel).ToArray()??Array.Empty<string>();
   if(catLabels.Length<2||catLabels.Any(HasCjk))throw new Exception("English category dropdown leaked CJK: "+string.Join("|",catLabels));
   var resolvedEn=cats.ResolveDraft("","collect_earlier");
   if(HasCjk(resolvedEn.text)||string.IsNullOrWhiteSpace(resolvedEn.text))throw new Exception("English category template leaked CJK: "+resolvedEn.text);
   if(win.submit.Content?.ToString()!="Submit"||win.withdraw.Content?.ToString()!="Withdraw"||win.accept.Content?.ToString()!="Walked & Passed")throw new Exception("English FeedbackWindow buttons wrong");
   // Ticket 49af2fa5: verify save-acceptance checkbox defaults (P2 unchecked, P1 checked) and zero CJK
   if(win.saveAcceptance.IsChecked!=false)throw new Exception("Default P2 saveAcceptance should start unchecked");
   win.priority.SelectedIndex=0;if(win.saveAcceptance.IsChecked!=true)throw new Exception("Switching to P1 should auto-check saveAcceptance");
   win.priority.SelectedIndex=1;if(win.saveAcceptance.IsChecked!=false)throw new Exception("Switching back to P2 should uncheck saveAcceptance");
   win.saveAcceptance.IsChecked=true;win.saveAcceptanceUserTouched=true;win.priority.SelectedIndex=2;if(win.saveAcceptance.IsChecked!=true)throw new Exception("Explicit user toggle of saveAcceptance was overwritten");
   win.priority.SelectedIndex=1;
   void CheckTree(DependencyObject d){
    if(d is TextBlock tb&&HasCjk(tb.Text))throw new Exception("English FeedbackWindow TextBlock leaked CJK: "+tb.Text);
    if(d is ContentControl cc&&cc.Content is string cs&&HasCjk(cs))throw new Exception("English FeedbackWindow ContentControl leaked CJK: "+cs);
    if(d is FrameworkElement fe&&fe.ToolTip is string tt&&HasCjk(tt))throw new Exception("English FeedbackWindow ToolTip leaked CJK: "+tt);
    foreach(var child in LogicalTreeHelper.GetChildren(d).OfType<DependencyObject>())CheckTree(child);
   }
   foreach(TabItem ti in tabs.Items)if(ti.Content is DependencyObject dep)CheckTree(dep);
   // Verify runtime English paths: History item display/detail, English search, UserMark errors, BeginResultEntry errors, and Game capture status.
   var sampleDir=Path.Combine(temp,"20261205-120000-aabbccdd");Directory.CreateDirectory(sampleDir);
   var sampleObj=new JsonObject{["id"]="20261205-120000-aabbccdd",["createdAt"]=DateTimeOffset.Now,["kind"]="问题",["description"]="English route check",["status"]="待处理",["goal"]="Lump of Flesh",["folder"]=sampleDir,["categoryId"]="collect_earlier",["categoryLabel"]="物品提前 / 顺路收集",["priority"]="P2",["playthrough"]=3};
   File.WriteAllText(Path.Combine(sampleDir,"report.json"),sampleObj.ToJsonString(),new UTF8Encoding(false));
   var enStore=new FeedbackStore(temp);
   var enEntry=enStore.List().Single();
   if(HasCjk(enEntry.Display)||!enEntry.Display.Contains("Pending")||!enEntry.Display.Contains("Collect Earlier"))throw new Exception("English FeedbackEntry.Display leaked CJK or missed English labels: "+enEntry.Display);
   try{enStore.UserMark(enEntry,"accept");throw new Exception("Expected UserMark accept on pending ticket to fail");}catch(InvalidOperationException ex){if(HasCjk(ex.Message))throw new Exception("English UserMark error leaked CJK: "+ex.Message);}
   try{win.BeginResultEntry(true);throw new Exception("Expected BeginResultEntry without session to fail");}catch(Exception ex){if(HasCjk(ex.Message))throw new Exception("English BeginResultEntry error leaked CJK: "+ex.Message);}
   var liveGames=KnownBuilds.LiveGames();var liveCount=liveGames.Length;foreach(var g in liveGames)g.Dispose();
   if(liveCount!=1){
    var noGameCap=FeedbackScreenshots.Game().GetAwaiter().GetResult();
    if(HasCjk(noGameCap.status))throw new Exception("English FeedbackScreenshots.Game status leaked CJK: "+noGameCap.status);
   }
   win.historySearch.Text="Pending";win.Refresh();
   var listed=(win.history.ItemsSource as IEnumerable<FeedbackEntry>)?.ToArray()??Array.Empty<FeedbackEntry>();
   if(listed.Length==1){
    win.history.SelectedItem=listed[0];
    if(HasCjk(win.detail.Text)||!win.detail.Text.Contains("Ticket ID:")||!win.detail.Text.Contains("Collect Earlier"))throw new Exception("English History detail leaked CJK: "+win.detail.Text);
   }
   Console.WriteLine("PASS English FeedbackWindow UI i18n checks (zero CJK across title, tabs, dropdowns, templates, buttons, tooltips, history detail, search, errors)");
  }finally{
   UiI18n.InSelfTest=prevSelf;
   Environment.SetEnvironmentVariable("WITCHERGUIDE_LANG",prevEnv);
   UiI18n.ResetForTests();
   try{Directory.Delete(temp,true);}catch{}
  }
 }
}

static class FeedbackComposite {
 public static bool Draw(System.Drawing.Bitmap bmp,OfflineRoute route){try{
  var pts=route.points.Where(p=>p!=null&&p.Length>=3).ToArray();if(pts.Length<2)return false;
  int w=bmp.Width,h=bmp.Height;int size=Math.Min(w,h)/3;int head=size/8;int x0=w-size-24,y0=h-size-24;
  float minX=pts.Min(p=>p[0]),maxX=pts.Max(p=>p[0]),minZ=pts.Min(p=>p[2]),maxZ=pts.Max(p=>p[2]);float span=Math.Max(1f,Math.Max(maxX-minX,maxZ-minZ));float pad=size*0.1f,sc=(size-2*pad)/span;
  System.Drawing.PointF P(float[] p)=>new(x0+pad+(p[0]-minX)*sc,y0+size-pad-(p[2]-minZ)*sc);
  using var g=System.Drawing.Graphics.FromImage(bmp);g.SmoothingMode=System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
  using(var bg=new System.Drawing.SolidBrush(System.Drawing.Color.FromArgb(210,0,0,0)))g.FillRectangle(bg,x0,y0-head,size,size+head);
  using(var pen=new System.Drawing.Pen(System.Drawing.Color.FromArgb(255,90,200,255),Math.Max(2,size/120)))g.DrawLines(pen,pts.Select(P).ToArray());
  var s=P(pts[0]);var e=P(pts[^1]);using(var b=new System.Drawing.SolidBrush(System.Drawing.Color.Lime))g.FillEllipse(b,s.X-6,s.Y-6,12,12);using(var b=new System.Drawing.SolidBrush(System.Drawing.Color.OrangeRed))g.FillEllipse(b,e.X-6,e.Y-6,12,12);
  using var font=new System.Drawing.Font("Microsoft YaHei",Math.Max(10,size/30f));g.DrawString("合成叠加：游戏未出帧，非游戏内渲染（俯视投影，"+route.goalId+"）",font,System.Drawing.Brushes.Yellow,new System.Drawing.RectangleF(x0+4,y0-head+2,size-8,head));
  return true;}catch{return false;}}
}
