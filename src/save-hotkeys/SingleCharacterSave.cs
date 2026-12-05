using System.Buffers.Binary;
using System.Security.Cryptography;
using System.Text;

namespace EldenSaveHotkeys;

sealed record CharacterState(int Slot,uint SummaryVersion,ulong Account,byte[] Entry,byte[] Profile,byte Active) {
 public string Name=>Encoding.Unicode.GetString(Profile,0,32).Split('\0')[0];
 public string AccountFingerprint=>Convert.ToHexString(SHA256.HashData(BitConverter.GetBytes(Account)));
}
sealed record SaveEntry(int Offset,int Size);
sealed record SaveLayout(SaveEntry[] Entries,int ActiveOffset,int ProfilesOffset,uint Version,ulong Account);
sealed record CharacterMerge(byte[] Bytes,int Slot,string BeforeSha256,string AfterSha256,string[] OtherSlotHashes,string GlobalPreservedSha256);

// PC SL2 format is backed by the repository's er_save.py plus ER-Save-Lib's
// UserData10/ProfileSummary and import_character. Only a named character entry,
// its occupied byte, its 0x24c-byte summary and the summary MD5 may change.
// No account reassignment, regulation replacement, or global setting rollback.
static class SingleCharacterSave {
 public const int SlotCount=10,ProfileSize=0x24c,CharacterEntrySize=0x280010;
 static readonly byte[] Magic=Encoding.ASCII.GetBytes("ERSLOT2\0");
 public const int PacketSize=37+CharacterEntrySize+ProfileSize;
 static uint U32(byte[] b,int p)=>BinaryPrimitives.ReadUInt32LittleEndian(b.AsSpan(p,4));
 static ulong U64(byte[] b,int p)=>BinaryPrimitives.ReadUInt64LittleEndian(b.AsSpan(p,8));
 static string Sha(ReadOnlySpan<byte> data)=>Convert.ToHexString(SHA256.HashData(data));
 static void Need(bool condition,string message){if(!condition)throw new InvalidDataException(message);}
 public static SaveLayout Parse(byte[] data){
  Need(data.Length>=0x300&&data.Length<=100000000&&data.AsSpan(0,4).SequenceEqual("BND4"u8),"不是受支持的 BND4 存档");
  Need(U32(data,12)==12&&U64(data,16)==0x40,"存档目录格式改变，未进行单角色合并");
  var entries=new SaveEntry[12];
  for(int i=0;i<12;i++){
   int h=0x40+i*0x20;ulong length=U64(data,h+8);uint offset=U32(data,h+16),name=U32(data,h+20);
   Need(length==(ulong)(i<10?CharacterEntrySize:i==10?0x60010:0x240020),"角色或全局分区长度不受支持");
   Need(offset>=0x300&&(ulong)offset+length<=(ulong)data.Length,"存档分区越界");
   Need(name>=0x1c0&&name+26<=0x300,"存档分区名称越界");
   var expected=$"USER_DATA{i:D3}\0";
   Need(Encoding.Unicode.GetString(data,(int)name,26)==expected,"存档分区顺序或名称异常");
   entries[i]=new((int)offset,(int)length);
   var e=entries[i];Need(MD5.HashData(data.AsSpan(e.Offset+16,e.Size-16)).AsSpan().SequenceEqual(data.AsSpan(e.Offset,16)),"存档分区校验失败（可能尚未写完），未恢复");
  }
  var ordered=entries.OrderBy(e=>e.Offset).ToArray();for(int i=1;i<ordered.Length;i++)Need(ordered[i-1].Offset+ordered[i-1].Size<=ordered[i].Offset,"存档分区重叠");
  var summary=entries[10];int payload=summary.Offset+16;uint version=U32(data,payload);ulong account=U64(data,payload+4);
  Need(version>0&&version<10000&&account!=0,"存档版本或账号字段无效");
  uint menuLength=U32(data,payload+0x14c+4);
  Need(menuLength<=summary.Size-16-0x154-10-SlotCount*ProfileSize,"角色摘要边界无效");
  int active=checked(payload+0x154+(int)menuLength),profiles=active+10;
  for(int i=0;i<10;i++)Need(data[active+i]<=1,"角色占用标记无效");
  return new(entries,active,profiles,version,account);
 }
 public static CharacterState Extract(byte[] data,int slot){
  Need(slot>=0&&slot<10,"角色槽无效");var layout=Parse(data);
  Need(data[layout.ActiveOffset+slot]==1,"目标角色槽为空，未创建角色快照");
  var e=layout.Entries[slot];var state=new CharacterState(slot,layout.Version,layout.Account,data.AsSpan(e.Offset,e.Size).ToArray(),data.AsSpan(layout.ProfilesOffset+slot*ProfileSize,ProfileSize).ToArray(),1);
  ValidateCharacter(state);return state;
 }
 public static void ValidateCharacter(CharacterState state){
  Need(state.Slot is >=0 and <10&&state.Active==1&&state.Account!=0&&state.SummaryVersion>0,"角色快照身份无效");
  Need(state.Entry.Length==CharacterEntrySize&&state.Profile.Length==ProfileSize,"角色快照长度无效");
  Need(MD5.HashData(state.Entry.AsSpan(16)).AsSpan().SequenceEqual(state.Entry.AsSpan(0,16)),"角色快照 MD5 校验失败");
  var version=U32(state.Entry,16);Need(version>0&&version<=state.SummaryVersion,"角色版本与摘要版本不兼容");
  Need(!string.IsNullOrWhiteSpace(state.Name)&&!state.Name.Any(char.IsControl),"角色名称无效");
 }
 public static byte[] Pack(CharacterState state){
  ValidateCharacter(state);using var ms=new MemoryStream(PacketSize);using var w=new BinaryWriter(ms,Encoding.UTF8,true);
  w.Write(Magic);w.Write(2);w.Write(state.Slot);w.Write(state.SummaryVersion);w.Write(state.Account);w.Write(state.Entry.Length);w.Write(state.Profile.Length);w.Write(state.Active);w.Write(state.Entry);w.Write(state.Profile);return ms.ToArray();
 }
 public static CharacterState Unpack(byte[] bytes){
  Need(bytes.Length==PacketSize,"单角色快照包长度无效");using var r=new BinaryReader(new MemoryStream(bytes));
  Need(r.ReadBytes(8).SequenceEqual(Magic)&&r.ReadInt32()==2,"单角色快照包版本无效");
  int slot=r.ReadInt32();uint version=r.ReadUInt32();ulong account=r.ReadUInt64();int entry=r.ReadInt32(),profile=r.ReadInt32();byte active=r.ReadByte();
  Need(entry==CharacterEntrySize&&profile==ProfileSize,"单角色快照包结构异常");
  var result=new CharacterState(slot,version,account,r.ReadBytes(entry),r.ReadBytes(profile),active);ValidateCharacter(result);return result;
 }
 public static CharacterMerge Merge(byte[] current,CharacterState snapshot){
  ValidateCharacter(snapshot);var layout=Parse(current);int slot=snapshot.Slot;
  Need(layout.Account==snapshot.Account,"快照属于不同账号，拒绝修改账号或其他角色");
  Need(snapshot.SummaryVersion<=layout.Version,"快照版本高于当前存档版本，未执行降级合并");
  if(current[layout.ActiveOffset+slot]==1){
   var currentName=Encoding.Unicode.GetString(current,layout.ProfilesOffset+slot*ProfileSize,32).Split('\0')[0];
   Need(currentName==snapshot.Name,"该槽位现在是另一名称的角色，未覆盖；本功能不做跨角色导入");
  }
  var result=(byte[])current.Clone();var entry=layout.Entries[slot];snapshot.Entry.CopyTo(result,entry.Offset);
  result[layout.ActiveOffset+slot]=snapshot.Active;snapshot.Profile.CopyTo(result,layout.ProfilesOffset+slot*ProfileSize);
  var global=layout.Entries[10];MD5.HashData(result.AsSpan(global.Offset+16,global.Size-16)).CopyTo(result,global.Offset);
  VerifyIsolation(current,result,slot);
  var other=Enumerable.Range(0,10).Where(i=>i!=slot).Select(i=>Sha(current.AsSpan(layout.Entries[i].Offset,layout.Entries[i].Size))).ToArray();
  // Hash all unchanged global bytes (settings, other profiles, regulation/header and padding), not just other slots.
  return new(result,slot,Sha(current),Sha(result),other,GlobalPreservedHash(current,layout,slot));
 }
 static (int from,int end)[] Allowed(SaveLayout l,int slot)=>new[]{(l.Entries[slot].Offset,l.Entries[slot].Offset+l.Entries[slot].Size),(l.Entries[10].Offset,l.Entries[10].Offset+16),(l.ActiveOffset+slot,l.ActiveOffset+slot+1),(l.ProfilesOffset+slot*ProfileSize,l.ProfilesOffset+(slot+1)*ProfileSize)};
 static string GlobalPreservedHash(byte[] bytes,SaveLayout l,int slot){
  using var hash=IncrementalHash.CreateHash(HashAlgorithmName.SHA256);int start=0;
  foreach(var (from,end) in Allowed(l,slot).OrderBy(r=>r.from)){hash.AppendData(bytes.AsSpan(start,from-start));start=end;}
  hash.AppendData(bytes.AsSpan(start));return Convert.ToHexString(hash.GetHashAndReset());
 }
 public static void VerifyIsolation(byte[] before,byte[] after,int slot){
  Need(before.Length==after.Length,"合并改变了容器长度");var a=Parse(before);var b=Parse(after);
  Need(a.Entries.SequenceEqual(b.Entries)&&a.ActiveOffset==b.ActiveOffset&&a.ProfilesOffset==b.ProfilesOffset,"合并改变了存档目录或摘要布局");
  var allowed=Allowed(a,slot).OrderBy(r=>r.from).ToArray();int start=0;
  foreach(var (from,end) in allowed){Need(before.AsSpan(start,from-start).SequenceEqual(after.AsSpan(start,from-start)),"合并涉及目标角色之外的数据");start=end;}
  Need(before.AsSpan(start).SequenceEqual(after.AsSpan(start)),"合并改变了其他角色或共享数据");
 }
}
