using System.Buffers.Binary;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace EldenSaveHotkeys;

static class SingleCharacterTests {
 const string Build="F9118FEA2CFD8FA3901E8060BFADB1552CB2471771DED8A5B662C4E298FFB328";
 static void Need(bool condition,string message){if(!condition)throw new Exception(message);}
 static void Refuse(Action action,string message){bool refused=false;try{action();}catch{refused=true;}Need(refused,message);}
 static void U32(byte[] b,int p,uint n)=>BinaryPrimitives.WriteUInt32LittleEndian(b.AsSpan(p,4),n);
 static void U64(byte[] b,int p,ulong n)=>BinaryPrimitives.WriteUInt64LittleEndian(b.AsSpan(p,8),n);
 internal static byte[] Container(int seed,int menuLength=256){
  var bytes=new byte[28967888];"BND4"u8.CopyTo(bytes);U32(bytes,12,12);U64(bytes,16,64);int offset=0x300;
  for(int i=0;i<12;i++){
   int h=64+i*32,size=i<10?0x280010:i==10?0x60010:0x240020;U64(bytes,h,0xffffffff00000050);U64(bytes,h+8,(ulong)size);U32(bytes,h+16,(uint)offset);U32(bytes,h+20,(uint)(0x1c0+i*26));Encoding.Unicode.GetBytes($"USER_DATA{i:D3}\0").CopyTo(bytes,0x1c0+i*26);
   for(int j=16;j<size;j+=4096)bytes[offset+j]=(byte)(seed+i);
   U32(bytes,offset+16,262);
   if(i==10){
    U64(bytes,offset+20,76561190000000001UL);U32(bytes,offset+16+0x150,(uint)menuLength);int active=offset+16+0x154+menuLength;
    for(int slot=0;slot<10;slot++){bytes[active+slot]=1;Encoding.Unicode.GetBytes($"Role{slot}\0").CopyTo(bytes,active+10+slot*0x24c);U32(bytes,active+10+slot*0x24c+34,(uint)(100*seed+slot));}
   }
   MD5.HashData(bytes.AsSpan(offset+16,size-16)).CopyTo(bytes,offset);offset+=size;
  }
  return bytes;
 }
 static void Rehash(byte[] bytes,int index){int h=64+index*32,offset=(int)BitConverter.ToUInt32(bytes,h+16),size=(int)BitConverter.ToInt64(bytes,h+8);MD5.HashData(bytes.AsSpan(offset+16,size-16)).CopyTo(bytes,offset);}
 internal static Dictionary<string,byte[]> Guides(int seed,int active=1){
  string Row(int i)=>JsonSerializer.Serialize(new{guideId="test",moduleId=$"module-{seed}-{i}",slot=i,preferredStep=$"goal-{seed}-{i}",manualSkips=new[]{"skip-"+seed},choices=new Dictionary<string,string>{{"branch","choice-"+seed}}});
  var slots="{\n"+string.Join(",\n",Enumerable.Range(0,10).Select(i=>$"  \"{i}\": {Row(i)}"))+"\n}";
  return new(){[CharacterGuideState.Active]=Encoding.UTF8.GetBytes(Row(active)),[CharacterGuideState.Slots]=Encoding.UTF8.GetBytes(slots),["hud-goal.json"]=Encoding.UTF8.GetBytes("{\"goal\":\"current-context\"}"),["data/live-flag-ids.json"]=Encoding.UTF8.GetBytes("[\"123\"]"),["todo-progress.json"]=Encoding.UTF8.GetBytes("[\"shared-current\"]"),["user-confirmed-progress.json"]=Encoding.UTF8.GetBytes("{\"facts\":\"keep-current\"}")};
 }
 sealed class Fixture:IDisposable {
  public readonly string Root,Guide,Save;public readonly Store Store;
  public Fixture(){Root=Path.Combine(Path.GetTempPath(),"single-character-test-"+Guid.NewGuid().ToString("N"));Guide=Path.Combine(Root,"guide");Save=Path.Combine(Root,"ER0000.sl2");Directory.CreateDirectory(Guide);Store=new(Path.Combine(Root,"snapshots"),Save,Guide);}
  public void Seed(byte[] data,Dictionary<string,byte[]> guide){File.WriteAllBytes(Save,data);File.WriteAllBytes(Save+".bak",data);foreach(var p in guide){var dest=Path.Combine(Guide,p.Key);Directory.CreateDirectory(Path.GetDirectoryName(dest)!);File.WriteAllBytes(dest,p.Value);}}
  public void Dispose(){Directory.Delete(Root,true);}
 }
 static Snapshot Legacy(Store store,byte[] data,int slot,Dictionary<string,byte[]> guide,bool compressed){
  var id=DateTime.UtcNow.ToString("yyyyMMdd-HHmmss")+"-"+Guid.NewGuid().ToString("N");var dir=store.Folder(id);Directory.CreateDirectory(dir);
  if(compressed){using var zip=new GZipStream(File.Create(Path.Combine(dir,"ER0000.sl2.gz")),CompressionLevel.Fastest);zip.Write(data);}else File.WriteAllBytes(Path.Combine(dir,"ER0000.sl2"),data);
  var hashes=new Dictionary<string,string>();foreach(var p in guide.Where(p=>Store.GuideFiles.Contains(p.Key))){var file=Path.Combine(dir,"guide",p.Key);Directory.CreateDirectory(Path.GetDirectoryName(file)!);File.WriteAllBytes(file,p.Value);hashes[p.Key]=Store.Hash(p.Value);}
  var old=new{id,at=DateTimeOffset.UtcNow,sha256=Store.Hash(data),length=(long)data.Length,slot,gameHash=Build,guideHashes=hashes};
  var manifest=JsonSerializer.Serialize(old);File.WriteAllText(Path.Combine(dir,"manifest.json"),manifest);return JsonSerializer.Deserialize<Snapshot>(manifest)!;
 }
 static Dictionary<string,string> FileHashes(string root)=>Directory.GetFiles(root,"*",SearchOption.AllDirectories).ToDictionary(p=>p,p=>Store.Hash(File.ReadAllBytes(p)));
 static void CheckOtherGuides(Dictionary<string,byte[]> before,string guide,int slot){
  using var a=JsonDocument.Parse(before[CharacterGuideState.Slots]);using var b=JsonDocument.Parse(File.ReadAllBytes(Path.Combine(guide,CharacterGuideState.Slots)));
  foreach(var p in a.RootElement.EnumerateObject())if(p.Name!=slot.ToString())Need(p.Value.GetRawText()==b.RootElement.GetProperty(p.Name).GetRawText(),"another guide slot changed");
  foreach(var name in new[]{"todo-progress.json","user-confirmed-progress.json","data/live-flag-ids.json"})Need(before[name].SequenceEqual(File.ReadAllBytes(Path.Combine(guide,name))),"shared guide file rolled back");
 }
 public static object RunSynthetic(){
  var cases=new List<string>();void Test(string name,Action action){action();cases.Add(name);}
  var old=Container(1);var current=Container(2,512);var oldGuide=Guides(1);var currentGuide=Guides(2,3);
  Test("all ten slots preserve every byte outside target ranges",()=>{
   for(int slot=0;slot<10;slot++){
    var target=SingleCharacterSave.Extract(old,slot);var merge=SingleCharacterSave.Merge(current,target);SingleCharacterSave.VerifyIsolation(current,merge.Bytes,slot);
    var result=SingleCharacterSave.Extract(merge.Bytes,slot);Need(result.Entry.SequenceEqual(target.Entry)&&result.Profile.SequenceEqual(target.Profile),"target not restored");
   }
  });
  Test("packet contains one character and round-trips",()=>{var state=SingleCharacterSave.Extract(old,1);var pack=SingleCharacterSave.Pack(state);var got=SingleCharacterSave.Unpack(pack);Need(pack.Length==SingleCharacterSave.PacketSize&&got.Entry.SequenceEqual(state.Entry)&&got.Profile.SequenceEqual(state.Profile),"packet roundtrip");});
  Test("plain and gzip old snapshots restore only requested character and guide",()=>{
   foreach(bool zip in new[]{false,true})using(var f=new Fixture()){
    f.Seed(current,currentGuide);var snap=Legacy(f.Store,old,1,oldGuide,zip);var original=FileHashes(f.Store.Folder(snap.id));var receipt=f.Store.Restore(snap,()=>true);
    var restored=File.ReadAllBytes(f.Save);SingleCharacterSave.VerifyIsolation(current,restored,1);Need(Store.Hash(restored)==receipt.expectedFullSha256,"wrong merged hash");CheckOtherGuides(currentGuide,f.Guide,1);
    Need(original.All(p=>File.Exists(p.Key)&&Store.Hash(File.ReadAllBytes(p.Key))==p.Value),"old snapshot rewritten");
    var target=CharacterGuideState.Extract(oldGuide,1);Need(target.SequenceEqual(File.ReadAllBytes(Path.Combine(f.Guide,CharacterGuideState.Active))),"target guide not restored");
   }
  });
  Test("new manual/compressed snapshots exclude other characters and index",()=>{using var f=new Fixture();f.Seed(current,currentGuide);
   var a=f.Store.Create(old,1,true,oldGuide,Build);Need(a.formatVersion==2&&!File.Exists(Path.Combine(f.Store.Folder(a.id),"ER0000.sl2"))&&a.guideHashes.Keys.SequenceEqual(new[]{CharacterGuideState.Active}),"new snapshot is still whole-account");
   var automatic=new Store(Path.Combine(f.Root,"auto-snapshots","slot-1"),f.Save,f.Guide,true);var b=automatic.Create(old,1,true,oldGuide,Build);Need(File.Exists(Path.Combine(automatic.Folder(b.id),"character.bin.gz"))&&automatic.Validate(b).Slot==1,"compressed character snapshot failed");
   automatic.Restore(b,()=>true);SingleCharacterSave.VerifyIsolation(current,File.ReadAllBytes(f.Save),1);CheckOtherGuides(currentGuide,f.Guide,1);
  });
  Test("F5 latest pointers remain independent",()=>{using var f=new Fixture();var a=f.Store.Create(old,1,true,oldGuide,Build);var b=f.Store.Create(old,3,true,oldGuide,Build);Need(f.Store.Latest(1).id==a.id&&f.Store.Latest(3).id==b.id,"cross-character F5 pointer");Refuse(()=>f.Store.Latest(2),"selected another character F5");});
  Test("legacy F5 pointer recovered only from explicit save events",()=>{using var f=new Fixture();var a=Legacy(f.Store,old,1,oldGuide,false);var b=Legacy(f.Store,old,3,oldGuide,false);_ = Legacy(f.Store,current,1,currentGuide,false);Store.Atomic(Path.Combine(f.Store.Root,"latest.json"),JsonSerializer.SerializeToUtf8Bytes(b));File.WriteAllText(Path.Combine(f.Root,"operations.jsonl"),JsonSerializer.Serialize(new{kind="save_completed",detail=a})+"\n");Need(f.Store.Latest(1).id==a.id,"backup mistaken for F5 snapshot");});
  Test("bad checksum, wrong account, reused name and higher version refused",()=>{
   var target=SingleCharacterSave.Extract(old,1);var bad=(byte[])current.Clone();bad[1000]^=1;Refuse(()=>SingleCharacterSave.Merge(bad,target),"bad MD5 accepted");
   Refuse(()=>SingleCharacterSave.Merge(current,target with{Account=target.Account+1}),"wrong account accepted");
   var profile=(byte[])target.Profile.Clone();Encoding.Unicode.GetBytes("Other\0").CopyTo(profile,0);Refuse(()=>SingleCharacterSave.Merge(current,target with{Profile=profile}),"another named character overwritten");
   Refuse(()=>SingleCharacterSave.Merge(current,target with{SummaryVersion=300}),"future version accepted");
  });
  Test("restoring a deleted target slot leaves existing characters intact",()=>{var empty=(byte[])current.Clone();var layout=SingleCharacterSave.Parse(empty);empty[layout.ActiveOffset+1]=0;Rehash(empty,10);var merged=SingleCharacterSave.Merge(empty,SingleCharacterSave.Extract(old,1));SingleCharacterSave.VerifyIsolation(empty,merged.Bytes,1);Need(SingleCharacterSave.Extract(merged.Bytes,1).Name=="Role1","empty target not restored");});
  Test("missing scoped guide or unsafe state cannot write",()=>{using var f=new Fixture();f.Seed(current,currentGuide);var snap=f.Store.Create(old,1,true,oldGuide,Build);Refuse(()=>f.Store.Restore(snap,()=>false),"unsafe commit accepted");Need(File.ReadAllBytes(f.Save).SequenceEqual(current),"unsafe restore changed save");var legacy=Legacy(f.Store,old,1,new(){["todo-progress.json"]=oldGuide["todo-progress.json"]},false);Refuse(()=>f.Store.Restore(legacy,()=>true),"unscoped guide accepted");Need(File.ReadAllBytes(f.Save).SequenceEqual(current),"missing guide changed save");});
  Test("write failure rolls back save bak and all guide updates",()=>{foreach(int failAt in new[]{1,3,4})using(var f=new Fixture()){
    f.Seed(current,currentGuide);var snap=f.Store.Create(old,1,true,oldGuide,Build);var guideBefore=FileHashes(f.Guide);Refuse(()=>f.Store.Restore(snap,()=>true,i=>{if(i==failAt)throw new IOException("injected");}),"injected failure ignored");
    Need(File.ReadAllBytes(f.Save).SequenceEqual(current)&&File.ReadAllBytes(f.Save+".bak").SequenceEqual(current),"partial save rollback");Need(guideBefore.All(p=>File.Exists(p.Key)&&Store.Hash(File.ReadAllBytes(p.Key))==p.Value),"partial guide rollback");
   }});
  Test("external writer is not clobbered by rollback",()=>{using var f=new Fixture();f.Seed(current,currentGuide);var snap=f.Store.Create(old,1,true,oldGuide,Build);var external=Container(3);Refuse(()=>f.Store.Restore(snap,()=>true,i=>{if(i==1){File.WriteAllBytes(f.Save,external);throw new IOException("external writer");}}),"external write ignored");Need(File.ReadAllBytes(f.Save).SequenceEqual(external),"external data overwritten by rollback");});
  Test("leaving title never triggers an unsafe rollback or a second restore",()=>{using var f=new Fixture();f.Seed(current,currentGuide);var snap=f.Store.Create(old,1,true,oldGuide,Build);bool title=true;
   Refuse(()=>f.Store.Restore(snap,()=>title,i=>{if(i==1){title=false;throw new IOException("left title");}}),"unsafe state ignored");
   var after=File.ReadAllBytes(f.Save);SingleCharacterSave.VerifyIsolation(current,after,1);
   Refuse(()=>f.Store.Restore(snap,()=>true),"unfinished transaction ignored");Need(File.ReadAllBytes(f.Save).SequenceEqual(after),"new restore overwrote pending transaction");
  });
  Test("source tamper and path escape refused",()=>{using var f=new Fixture();f.Seed(current,currentGuide);var snap=f.Store.Create(old,1,true,oldGuide,Build);var path=Path.Combine(f.Store.Folder(snap.id),"character.bin");var bytes=File.ReadAllBytes(path);bytes[^1]^=1;File.WriteAllBytes(path,bytes);Refuse(()=>f.Store.Restore(snap,()=>true),"tampered snapshot accepted");Refuse(()=>f.Store.Folder("../outside"),"path escape accepted");Need(File.ReadAllBytes(f.Save).SequenceEqual(current),"tamper affected current save");});
  Test("auto continue only for same loaded role",()=>{var state=new Game.State(1,1,-1,0,false,false,false,true,100);Need(Controller.ShouldAutoContinue(state,1)&&!Controller.ShouldAutoContinue(state,3)&&!Controller.ShouldAutoContinue(state with{loaded=false},1),"cross-character blind continue");});
  return new{passed=cases.Count,failed=0,slotIsolationCases=10,cases};
 }
 public static void RunCopies(string manifestPath){
  var root=Path.GetDirectoryName(Path.GetFullPath(manifestPath))!;
  if(!File.Exists(Path.Combine(root,".isolated-save-tests")))throw new Exception("Copy test requires an isolated fixture marker");
  using var doc=JsonDocument.Parse(File.ReadAllBytes(manifestPath));var config=doc.RootElement;
  string Safe(string relative){var p=Path.GetFullPath(Path.Combine(root,relative));if(!p.StartsWith(root+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))throw new Exception("Copy test path escapes fixture");return p;}
  var baseFile=Safe(config.GetProperty("baseSave").GetString()!);var current=Store.ReadSave(baseFile);
  var currentGuide=new Dictionary<string,byte[]>();foreach(var name in Store.GuideFiles){var p=Path.Combine(Safe(config.GetProperty("baseGuide").GetString()!),name);if(File.Exists(p))currentGuide[name]=File.ReadAllBytes(p);}
  var results=new List<object>();
  foreach(var row in config.GetProperty("cases").EnumerateArray()){
   var source=Safe(row.GetProperty("source").GetString()!);var meta=JsonSerializer.Deserialize<Snapshot>(File.ReadAllText(Path.Combine(source,"manifest.json")))!;
   var output=Safe("results/"+meta.id);Directory.CreateDirectory(output);var guide=Path.Combine(output,"guide");Directory.CreateDirectory(guide);var save=Path.Combine(output,"ER0000.sl2");File.WriteAllBytes(save,current);File.WriteAllBytes(save+".bak",current);
   foreach(var pair in currentGuide){var file=Path.Combine(guide,pair.Key);Directory.CreateDirectory(Path.GetDirectoryName(file)!);File.WriteAllBytes(file,pair.Value);}
   var store=new Store(Path.GetDirectoryName(source)!,save,guide);var sourceHashes=FileHashes(source);
   var receipt=store.Restore(meta,()=>true);var after=Store.ReadSave(save);SingleCharacterSave.VerifyIsolation(current,after,meta.slot);CheckOtherGuides(currentGuide,guide,meta.slot);
   var desired=store.Validate(meta);var actual=SingleCharacterSave.Extract(after,meta.slot);Need(actual.Entry.SequenceEqual(desired.Entry)&&actual.Profile.SequenceEqual(desired.Profile),"real target differs");
   Need(sourceHashes.All(p=>Store.Hash(File.ReadAllBytes(p.Key))==p.Value),"legacy source modified");
   results.Add(new{id=meta.id,slot=meta.slot,character=actual.Name,sourceFormat=meta.formatVersion,otherCharactersByteIdentical=true,otherGuidesRawIdentical=true,sourceSnapshotUnchanged=true,receipt});
  }
  File.WriteAllText(Path.Combine(root,"copy-test-results.json"),JsonSerializer.Serialize(new{passed=results.Count,failed=0,actualGameLoaded=false,results},new JsonSerializerOptions{WriteIndented=true}));
 }
}
