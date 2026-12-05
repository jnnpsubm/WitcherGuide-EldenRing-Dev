using System.Text;
using System.Text.Json;
namespace EldenSaveHotkeys;
static class AutoRetention {
 public const int Limit=1024;
 static bool HasLink(string directory){
  if((File.GetAttributes(directory)&FileAttributes.ReparsePoint)!=0)return true;
  foreach(var p in Directory.EnumerateFileSystemEntries(directory)){
   var a=File.GetAttributes(p);if((a&FileAttributes.ReparsePoint)!=0)return true;
   if((a&FileAttributes.Directory)!=0&&HasLink(p))return true;
  }return false;
 }
 internal static bool IsNoted(string trigger){try{using var d=JsonDocument.Parse(File.ReadAllText(trigger));return d.RootElement.TryGetProperty("kind",out var k)&&k.ValueKind==JsonValueKind.String&&k.GetString()=="user_note";}catch{return false;}}
 public static int Prune(string directory,int limit=Limit){
  if(limit<1)throw new ArgumentOutOfRangeException(nameof(limit));
  var root=Path.GetFullPath(directory);if(!Directory.Exists(root))return 0;
  if((File.GetAttributes(root)&FileAttributes.ReparsePoint)!=0)throw new IOException("自动存档根目录是链接，未清理任何文件。");
  var rows=new List<(Store store,Snapshot snapshot,string folder)>();var protect=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
  foreach(var slotPath in Directory.EnumerateDirectories(root,"slot-*")){
   if((File.GetAttributes(slotPath)&FileAttributes.ReparsePoint)!=0)continue;
   if(!int.TryParse(Path.GetFileName(slotPath)[5..],out var slot)||slot is <0 or >9)continue;
   var store=new Store(slotPath,Controller.SavePath,Controller.Guide,true);
   try{var latest=JsonSerializer.Deserialize<Snapshot>(File.ReadAllText(Path.Combine(slotPath,"latest.json")));if(latest!=null)protect.Add(store.Folder(latest.id));}catch{}
   foreach(var folder in Directory.EnumerateDirectories(slotPath))try{
    if(HasLink(folder)||!File.Exists(Path.Combine(folder,"trigger.json")))continue;
    if(IsNoted(Path.Combine(folder,"trigger.json")))continue;   // user-noted snapshots: kept, not counted (Claude 2026-10-20)
    var s=JsonSerializer.Deserialize<Snapshot>(File.ReadAllText(Path.Combine(folder,"manifest.json")))!;
    if(s.slot==slot&&string.Equals(folder,store.Folder(s.id),StringComparison.OrdinalIgnoreCase))rows.Add((store,s,folder));
   }catch{/* Incomplete or damaged records stay recoverable. */}
  }
  int removed=0;foreach(var row in rows.OrderBy(x=>x.snapshot.at).ThenBy(x=>x.snapshot.id)){
   if(rows.Count-removed<=limit)break;if(protect.Contains(row.folder))continue;
   var target=Path.GetFullPath(row.folder);if(!target.StartsWith(root+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase)||HasLink(target))throw new IOException("自动存档清理边界校验失败。");
   row.store.Validate(row.snapshot);Directory.Delete(target,true);removed++;
  }return removed;
 }
 public static void Tests(){
  var root=Path.Combine(Path.GetTempPath(),"elden-retention-test-"+Guid.NewGuid().ToString("N"));var auto=Path.Combine(root,"auto");var guide=Path.Combine(root,"guide");Directory.CreateDirectory(guide);var bytes=SingleCharacterTests.Container(1);
  var current=new List<string>();for(int slot=0;slot<2;slot++){var store=new Store(Path.Combine(auto,"slot-"+slot),Path.Combine(root,"save.sl2"),guide,true);for(int i=0;i<3;i++){var s=store.Create(bytes,slot,true,SingleCharacterTests.Guides(1,slot),Game.Builds.Keys.Last());File.WriteAllText(Path.Combine(store.Folder(s.id),"trigger.json"),"{}");if(i==2)current.Add(store.Folder(s.id));}}
  var noteStore=new Store(Path.Combine(auto,"slot-3"),Path.Combine(root,"save.sl2"),guide,true);var oldNote=noteStore.Create(bytes,3,false,SingleCharacterTests.Guides(1,3),Game.Builds.Keys.Last());File.WriteAllText(Path.Combine(noteStore.Folder(oldNote.id),"trigger.json"),"{\"kind\":\"user_note\",\"note\":\"test\"}");Directory.SetCreationTimeUtc(noteStore.Folder(oldNote.id),DateTime.UtcNow.AddYears(-1));
  var manual=Path.Combine(root,"manual");Directory.CreateDirectory(manual);File.WriteAllText(Path.Combine(manual,"keep"),"manual backup");
  if(Prune(auto,3)!=3||current.Any(p=>!Directory.Exists(p))||!File.Exists(Path.Combine(manual,"keep"))||Prune(auto,3)!=0)throw new Exception("Global retention lost slot latest/manual backup or failed limit");
  if(!Directory.Exists(noteStore.Folder(oldNote.id))||!IsNoted(Path.Combine(noteStore.Folder(oldNote.id),"trigger.json")))throw new Exception("Retention removed a user-noted snapshot");
 }
}
