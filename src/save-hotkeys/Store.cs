using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.IO.Compression;
namespace EldenSaveHotkeys;

sealed record Snapshot(string id,DateTimeOffset at,string sha256,long length,int slot,string gameHash,Dictionary<string,string> guideHashes,int formatVersion=1,string? character=null,string? accountFingerprint=null);
sealed record RestoreReceipt(int slot,string expectedFullSha256,string beforeFullSha256,string transactionFolder,string[] preservedOtherSlots,string preservedGlobalSha256);
sealed class Store {
 public static readonly string[] GuideFiles={"hud-goal.json","active-goal-contract.json","todo-progress.json","user-confirmed-progress.json","pending-plan.json","ready-goals.json","fixed-guide-progress.json","fixed-guide-progress.json.slots.json","data/live-flag-ids.json"};
 public readonly string Root,SaveFile,Guide;
 readonly bool compressed;
 public Store(string root,string save,string guide,bool compressed=false){Root=Path.GetFullPath(root);SaveFile=Path.GetFullPath(save);Guide=Path.GetFullPath(guide);this.compressed=compressed;Directory.CreateDirectory(Root);}
 public static string Hash(byte[] b)=>Convert.ToHexString(SHA256.HashData(b));
 public static byte[] ReadSave(string file){
  using var f=new FileStream(file,FileMode.Open,FileAccess.Read,FileShare.Read);if(f.Length<1000000||f.Length>100000000)throw new Exception("存档长度异常");
  var b=new byte[checked((int)f.Length)];f.ReadExactly(b);SingleCharacterSave.Parse(b);return b;
 }
 public string Folder(string id){if(!Regex.IsMatch(id,@"^\d{8}-\d{6}-[a-f0-9]{32}$"))throw new Exception("快照标识无效");return Path.Combine(Root,id);}
 public Snapshot Create(byte[] data,int slot,bool latest,Dictionary<string,byte[]> guide,string? gameHash=null){
  var character=SingleCharacterSave.Extract(data,slot);var progress=CharacterGuideState.Extract(guide,slot);
  var payload=SingleCharacterSave.Pack(character);gameHash??=Game.Hash;if(!Game.KnownBuild(gameHash))throw new Exception("未知游戏构建，未创建快照");
  var id=DateTime.UtcNow.ToString("yyyyMMdd-HHmmss")+"-"+Guid.NewGuid().ToString("N");var path=Folder(id);Directory.CreateDirectory(path);
  if(compressed)WriteCompressed(Path.Combine(path,"character.bin.gz"),payload);else WriteDurable(Path.Combine(path,"character.bin"),payload);
  Directory.CreateDirectory(Path.Combine(path,"guide"));WriteDurable(Path.Combine(path,"guide",CharacterGuideState.Active),progress);
  var hashes=new Dictionary<string,string>{{CharacterGuideState.Active,Hash(progress)}};
  var meta=new Snapshot(id,DateTimeOffset.UtcNow,Hash(payload),payload.Length,slot,gameHash,hashes,2,character.Name,character.AccountFingerprint);
  WriteDurable(Path.Combine(path,"manifest.json"),JsonSerializer.SerializeToUtf8Bytes(meta,new JsonSerializerOptions{WriteIndented=true}));Validate(meta);
  if(latest){Atomic(Path.Combine(Root,$"latest-slot-{slot}.json"),JsonSerializer.SerializeToUtf8Bytes(meta));Atomic(Path.Combine(Root,"latest.json"),JsonSerializer.SerializeToUtf8Bytes(meta));}
  return meta;
 }
 public Snapshot Latest(int? slot=null){
  Snapshot Read(string path)=>JsonSerializer.Deserialize<Snapshot>(File.ReadAllText(path))??throw new Exception("快照指针为空");
  if(slot is int target){
   if(target is <0 or >9)throw new Exception("角色槽无效");
   var perSlot=Path.Combine(Root,$"latest-slot-{target}.json");
   if(File.Exists(perSlot)){var own=Read(perSlot);if(own.slot!=target)throw new Exception("F5 指针角色不匹配");Validate(own);return own;}
  }
  var global=Path.Combine(Root,"latest.json");
  if(File.Exists(global)){var candidate=Read(global);if(slot==null||candidate.slot==slot){Validate(candidate);return candidate;}}
  // Only explicit F5 save_completed events may rebuild old per-character pointers.
  if(slot is int prior){
   Snapshot? found=null;var history=Path.Combine(Path.GetDirectoryName(Root)!,"operations.jsonl");
   if(Path.GetFileName(Root)=="snapshots"&&File.Exists(history))using(var reader=new StreamReader(new FileStream(history,FileMode.Open,FileAccess.Read,FileShare.ReadWrite))){
    while(reader.ReadLine() is string line)try{
     using var doc=JsonDocument.Parse(line);var e=doc.RootElement;if(e.GetProperty("kind").GetString()!="save_completed")continue;
     var logged=e.GetProperty("detail").Deserialize<Snapshot>();if(logged==null||logged.slot!=prior)continue;
     var path=Path.Combine(Folder(logged.id),"manifest.json");if(!File.Exists(path))continue;var meta=Read(path);
     if(meta.slot==prior&&meta.sha256==logged.sha256&&(found==null||meta.at>found.at))found=meta;
    }catch(JsonException){}catch(KeyNotFoundException){}catch(ArgumentException){}
   }
   if(found!=null){Validate(found);return found;}
  }
  throw new Exception(slot is int i?$"角色槽 {i+1} 没有可确认的 F5 快照，请先为此角色按 F5。未选择其他角色的快照。":"没有 F5 快照");
 }
 static byte[] ReadPayload(string plain,string zipped,long expected){
  if(expected<1||expected>100000000)throw new Exception("快照长度无效");
  if(File.Exists(plain)&&File.Exists(zipped))throw new Exception("快照存在两份不同格式的载荷，未猜测使用哪份");
  if(File.Exists(plain)){var info=new FileInfo(plain);if(info.Length!=expected)throw new Exception("快照长度不匹配");return File.ReadAllBytes(plain);}
  using var file=File.OpenRead(zipped);using var zip=new GZipStream(file,CompressionMode.Decompress);var bytes=new byte[checked((int)expected)];zip.ReadExactly(bytes);if(zip.ReadByte()!=-1)throw new Exception("压缩快照解压长度异常");return bytes;
 }
 public CharacterState Validate(Snapshot s){
  if(s.slot is <0 or >9||!Game.KnownBuild(s.gameHash)||s.formatVersion is not (1 or 2))throw new Exception("快照角色槽、格式或游戏构建不匹配");
  var p=Folder(s.id);var stem=s.formatVersion==2?"character.bin":"ER0000.sl2";
  if(s.formatVersion==2&&s.length!=SingleCharacterSave.PacketSize)throw new Exception("单角色载荷长度无效");
  var data=ReadPayload(Path.Combine(p,stem),Path.Combine(p,stem+".gz"),s.length);
  if(Hash(data)!=s.sha256)throw new Exception("快照校验失败，未恢复");
  var character=s.formatVersion==2?SingleCharacterSave.Unpack(data):SingleCharacterSave.Extract(data,s.slot);
  if(character.Slot!=s.slot||s.formatVersion==2&&(s.character!=character.Name||s.accountFingerprint!=character.AccountFingerprint))throw new Exception("快照角色身份不匹配");
  var guide=SnapshotGuide(s);CharacterGuideState.Extract(guide,s.slot);return character;
 }
 Dictionary<string,byte[]> SnapshotGuide(Snapshot s){
  var result=new Dictionary<string,byte[]>();if(s.guideHashes==null)throw new Exception("快照缺少攻略校验表");
  foreach(var pair in s.guideHashes){
   if(!GuideFiles.Contains(pair.Key))throw new Exception("快照攻略路径不在允许范围");
   var p=Path.Combine(Folder(s.id),"guide",pair.Key);if(new FileInfo(p).Length>20*1024*1024)throw new Exception("攻略快照文件过大");
   var bytes=File.ReadAllBytes(p);if(Hash(bytes)!=pair.Value)throw new Exception("攻略进度快照校验失败");result[pair.Key]=bytes;
  }
  return result;
 }
 public Dictionary<string,byte[]> ReadGuide(bool includeRuntimeCaches=false){
  var result=new Dictionary<string,byte[]>();foreach(var n in GuideFiles.Concat(includeRuntimeCaches?CharacterGuideState.RuntimeCaches:Array.Empty<string>()).Distinct()){
   var p=Path.Combine(Guide,n);if(!File.Exists(p))continue;if(new FileInfo(p).Length>20*1024*1024)throw new Exception("攻略状态文件过大");
   var bytes=File.ReadAllBytes(p);if(GuideFiles.Contains(n)){using var d=JsonDocument.Parse(Encoding.UTF8.GetString(bytes).TrimStart('\uFEFF'));}result[n]=bytes;
  }return result;
 }
 sealed record Change(string Path,byte[]? Before,byte[]? After);
 static string? FileHash(string path)=>File.Exists(path)?Hash(File.ReadAllBytes(path)):null;
 void CheckUnfinishedTransactions(string root){
  if(!Directory.Exists(root))return;
  var allowed=new HashSet<string>(StringComparer.OrdinalIgnoreCase){SaveFile,SaveFile+".bak",Path.Combine(Guide,CharacterGuideState.Active),Path.Combine(Guide,CharacterGuideState.Slots)};
  foreach(var n in CharacterGuideState.RuntimeCaches)allowed.Add(Path.Combine(Guide,n));
  foreach(var file in Directory.EnumerateFiles(root,"transaction.json",SearchOption.AllDirectories)){
   using var doc=JsonDocument.Parse(File.ReadAllBytes(file));var item=doc.RootElement;var state=item.GetProperty("state").GetString();
   if(state is "committed" or "rolled_back" or "aborted_before_commit")continue;
   var rows=item.GetProperty("files").EnumerateArray().ToArray();
   if(rows.Length==0||rows[0].GetProperty("path").GetString()!=SaveFile)continue;
   if(rows.Any(r=>!allowed.Contains(r.GetProperty("path").GetString()!)))throw new IOException("旧恢复事务路径异常，未执行新恢复");
   if(rows.All(r=>FileHash(r.GetProperty("path").GetString()!)==(r.GetProperty("before").ValueKind==JsonValueKind.Null?null:r.GetProperty("before").GetString()))){
    var cleared=System.Text.Json.Nodes.JsonNode.Parse(item.GetRawText())!;cleared["state"]="aborted_before_commit";Atomic(file,JsonSerializer.SerializeToUtf8Bytes(cleared));
   }else throw new IOException("检测到上次未完成的恢复事务，未覆盖当前数据。请先核对备份："+Path.GetDirectoryName(file));
  }
 }
 public RestoreReceipt Restore(Snapshot s,Func<bool>? canCommit=null,Action<int>? commitHook=null){
  var txRoot=Path.GetFullPath(Path.Combine(Guide,"../elden-save-hotkeys/restore-transactions"));CheckUnfinishedTransactions(txRoot);
  var character=Validate(s);var targetProgress=CharacterGuideState.Extract(SnapshotGuide(s),s.slot);
  var current=ReadSave(SaveFile);var guide=ReadGuide(true);var merged=SingleCharacterSave.Merge(current,character);var guideMerge=CharacterGuideState.Merge(guide,targetProgress,s.slot);
  if(canCommit!=null&&!canCommit())throw new Exception("游戏不在安全标题状态，未写入");
  var changes=new List<Change>{new(SaveFile,current,merged.Bytes),new(SaveFile+".bak",File.Exists(SaveFile+".bak")?File.ReadAllBytes(SaveFile+".bak"):null,merged.Bytes)};
  changes.AddRange(guideMerge.Changes.Select(c=>new Change(Path.Combine(Guide,c.Name),guide.GetValueOrDefault(c.Name),c.After)));
  var tx=Path.Combine(txRoot,DateTime.UtcNow.ToString("yyyyMMdd-HHmmss")+"-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(tx);
  // Whole-file images are transaction rollback protection, not normal F5/F11 snapshots.
  for(int i=0;i<changes.Count;i++)if(changes[i].Before is byte[] bytes)WriteCompressed(Path.Combine(tx,$"before-{i:D2}.bin.gz"),bytes);
  object Record(string state,string? error=null)=>new{state,at=DateTimeOffset.UtcNow,snapshotId=s.id,slot=s.slot,error,beforeFullSha256=merged.BeforeSha256,expectedFullSha256=merged.AfterSha256,otherSlots=merged.OtherSlotHashes,globalPreserved=merged.GlobalPreservedSha256,
   files=changes.Select((c,i)=>new{index=i,path=c.Path,existed=c.Before!=null,before=c.Before==null?null:Hash(c.Before),after=c.After==null?null:Hash(c.After)})};
  Atomic(Path.Combine(tx,"transaction.json"),JsonSerializer.SerializeToUtf8Bytes(Record("prepared")));
  var committed=new List<Change>();
  try{
   foreach(var c in changes)if(FileHash(c.Path)!=(c.Before==null?null:Hash(c.Before)))throw new Exception("存档或攻略在准备期间发生变化，未覆盖新数据");
   for(int i=0;i<changes.Count;i++){
    if(canCommit!=null&&!canCommit())throw new Exception("游戏离开安全标题状态，停止写入");commitHook?.Invoke(i);
    var c=changes[i];if(FileHash(c.Path)!=(c.Before==null?null:Hash(c.Before)))throw new Exception("检测到并发写入，停止恢复");
    if(c.After==null){if(File.Exists(c.Path))File.Delete(c.Path);}else{Directory.CreateDirectory(Path.GetDirectoryName(c.Path)!);Atomic(c.Path,c.After);}committed.Add(c);
   }
   foreach(var c in changes)if(FileHash(c.Path)!=(c.After==null?null:Hash(c.After)))throw new Exception("恢复后校验失败");
   SingleCharacterSave.VerifyIsolation(current,ReadSave(SaveFile),s.slot);
   using(var index=JsonDocument.Parse(File.ReadAllBytes(Path.Combine(Guide,CharacterGuideState.Slots))))foreach(var other in guideMerge.OtherSlotRawValues)if(index.RootElement.GetProperty(other.Key).GetRawText()!=other.Value)throw new Exception("其他角色攻略记录发生变化");
   Atomic(Path.Combine(tx,"transaction.json"),JsonSerializer.SerializeToUtf8Bytes(Record("committed")));
   return new(s.slot,merged.AfterSha256,merged.BeforeSha256,tx,merged.OtherSlotHashes,merged.GlobalPreservedSha256);
  }catch(Exception error){
   var safe=committed.All(c=>FileHash(c.Path)==(c.After==null?null:Hash(c.After)))&&(committed.Count==0||canCommit==null||canCommit());
   if(safe){foreach(var c in committed.AsEnumerable().Reverse())if(c.Before==null){if(File.Exists(c.Path))File.Delete(c.Path);}else Atomic(c.Path,c.Before);}
   Atomic(Path.Combine(tx,"transaction.json"),JsonSerializer.SerializeToUtf8Bytes(Record(safe?"rolled_back":"external_write_conflict",error.Message)));
   throw new IOException(safe?"单角色恢复未完成，已还原本次写入；其他角色未回退。":"恢复期间游戏状态或文件发生变化，未覆盖外部新数据；事务备份保留于 "+tx,error);
  }
 }
 public static void WriteDurable(string path,byte[] data){using var f=new FileStream(path,FileMode.CreateNew,FileAccess.Write,FileShare.None);f.Write(data);f.Flush(true);}
 static void WriteCompressed(string path,byte[] data){using var file=new FileStream(path,FileMode.CreateNew,FileAccess.Write,FileShare.None);using(var zip=new GZipStream(file,CompressionLevel.Fastest,true))zip.Write(data);file.Flush(true);}
 public static void Atomic(string path,byte[] data){var tmp=path+".tmp-"+Guid.NewGuid().ToString("N");WriteDurable(tmp,data);try{File.Move(tmp,path,true);}finally{if(File.Exists(tmp))File.Delete(tmp);}}
 public static object Tests()=>SingleCharacterTests.RunSynthetic();
}
