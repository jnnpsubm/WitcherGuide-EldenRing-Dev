using System.Text.Json;
using System.Text.RegularExpressions;
namespace EldenSaveHotkeys;
// Claude 2026-10-21 (Xiannan): attach the current character to a HUD feedback ticket, and load it back for acceptance.
// The HUD launches "EldenSaveHotkeys.exe --feedback-save|--feedback-restore <id>"; that writes requests/<kind>-<id>.request
// which the running tray host executes when idle. Feedback snapshots live in feedback-snapshots/ (never pruned by AutoRetention).
// Status is written back into the ticket folder: character-save.json (attach) and character-restore.json (last load attempt).
static class FeedbackSaves {
 public static string StoreRoot=>Path.Combine(Program.Root,"feedback-snapshots");
 public static string FeedbackRoot=>Path.Combine(Controller.Guide,"feedback");
 public static string RequestDir=>Path.Combine(Program.Root,"requests");
 // A save request older than this would attach a later character than the one the ticket describes;
 // a stale restore would yank the player to the title screen unexpectedly.
 public static readonly TimeSpan SaveMaxAge=TimeSpan.FromMinutes(10),RestoreMaxAge=TimeSpan.FromMinutes(2);
 static readonly JsonSerializerOptions Indented=new(){WriteIndented=true};
 public static bool ValidId(string? id)=>id!=null&&Regex.IsMatch(id,@"^\d{8}-\d{6}-[a-f0-9]{8}$");
 public static string Folder(string id){if(!ValidId(id))throw new Exception("反馈编号无效");return Path.Combine(FeedbackRoot,id);}
 public static Store OpenStore()=>new(StoreRoot,Controller.SavePath,Controller.Guide,true);
 public static void Enqueue(string kind,string id,string? dir=null){
  if(kind is not ("save" or "restore"))throw new Exception("未知反馈请求");if(!ValidId(id))throw new Exception("反馈编号无效");
  dir??=RequestDir;Directory.CreateDirectory(dir);Store.Atomic(Path.Combine(dir,$"feedback-{kind}-{id}.request"),JsonSerializer.SerializeToUtf8Bytes(new{kind,id,at=DateTimeOffset.UtcNow}));
 }
 public sealed record Request(string kind,string id,DateTimeOffset at,string path,bool expired);
 public static Request? Next(string? dir=null,DateTimeOffset? now=null){
  dir??=RequestDir;if(!Directory.Exists(dir))return null;var clock=now??DateTimeOffset.UtcNow;
  foreach(var path in Directory.EnumerateFiles(dir,"feedback-*.request").OrderBy(File.GetLastWriteTimeUtc)){
   var m=Regex.Match(Path.GetFileName(path),@"^feedback-(save|restore)-(\d{8}-\d{6}-[a-f0-9]{8})\.request$");
   if(!m.Success){try{File.Delete(path);}catch{}continue;}
   DateTimeOffset at;try{at=JsonDocument.Parse(File.ReadAllText(path)).RootElement.GetProperty("at").GetDateTimeOffset();}catch{at=File.GetLastWriteTimeUtc(path);}
   var kind=m.Groups[1].Value;var age=clock-at;return new(kind,m.Groups[2].Value,at,path,age>(kind=="save"?SaveMaxAge:RestoreMaxAge)||age<TimeSpan.FromMinutes(-5));
  }
  return null;
 }
 public static void WriteStatus(string id,string file,object value){var folder=Folder(id);if(!Directory.Exists(folder))return;Store.Atomic(Path.Combine(folder,file),JsonSerializer.SerializeToUtf8Bytes(value,Indented));}
 public static Snapshot Read(string id){
  var file=Path.Combine(Folder(id),"character-save.json");if(!File.Exists(file))throw new Exception("这条反馈没有附带角色存档。");
  using var doc=JsonDocument.Parse(File.ReadAllText(file));var root=doc.RootElement;
  if(!root.TryGetProperty("state",out var st)||st.GetString()!="saved")throw new Exception("这条反馈的角色存档未保存成功。");
  var snapshotId=root.GetProperty("snapshotId").GetString()!;var store=OpenStore();
  var snap=JsonSerializer.Deserialize<Snapshot>(File.ReadAllText(Path.Combine(store.Folder(snapshotId),"manifest.json")))??throw new Exception("反馈存档清单为空");
  if(snap.id!=snapshotId)throw new Exception("反馈存档清单不匹配");return snap;
 }
 public static void Tests(){
  if(!ValidId("20261021-190012-0a1b2c3d")||ValidId("../20261021-190012-0a1b2c3d")||ValidId("20261021-190012-0A1B2C3D")||ValidId(null))throw new Exception("Feedback id validation failed");
  var bad=false;try{Folder("..\\x");}catch{bad=true;}if(!bad)throw new Exception("Feedback path traversal accepted");
  var dir=Path.Combine(Path.GetTempPath(),"elden-feedback-req-"+Guid.NewGuid().ToString("N"));
  try{
   Enqueue("save","20261021-190012-0a1b2c3d",dir);var r=Next(dir);
   if(r==null||r.kind!="save"||r.id!="20261021-190012-0a1b2c3d"||r.expired)throw new Exception("Fresh feedback request not read");
   if(Next(dir,DateTimeOffset.UtcNow.AddMinutes(11))?.expired!=true)throw new Exception("Stale save request accepted");
   File.Delete(r.path);Enqueue("restore","20261021-190012-0a1b2c3d",dir);
   if(Next(dir,DateTimeOffset.UtcNow.AddMinutes(3))?.expired!=true)throw new Exception("Stale restore request accepted");
   File.WriteAllText(Path.Combine(dir,"feedback-save-..%5cx.request"),"{}");var rejectedKind=false;try{Enqueue("delete","20261021-190012-0a1b2c3d",dir);}catch{rejectedKind=true;}if(!rejectedKind)throw new Exception("Unknown request kind accepted");
  }finally{Directory.Delete(dir,true);}
 }
}
