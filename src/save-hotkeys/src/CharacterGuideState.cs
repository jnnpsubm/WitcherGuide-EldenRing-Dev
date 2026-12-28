using System.Text;
using System.Text.Json;

namespace EldenSaveHotkeys;

sealed record GuideChange(string Name,byte[]? After);
sealed record CharacterGuideMerge(GuideChange[] Changes,Dictionary<string,string> OtherSlotRawValues);

// FixedGuide's per-slot records are authoritative. Legacy global task lists,
// user facts and the live flag watch catalog are NOT per-character progress and
// must never be rolled back from another date's full snapshot.
static class CharacterGuideState {
 public const string Active="fixed-guide-progress.json",Slots="fixed-guide-progress.json.slots.json";
 public static readonly string[] RuntimeCaches={"hud-goal.json","active-goal-contract.json","ready-goals.json","pending-plan.json","hud-codex-session.json","prefetch-codex-session.json","pending-user-completion.json","observations/active.json"};
 static JsonDocument Parse(byte[] bytes)=>JsonDocument.Parse(Encoding.UTF8.GetString(bytes).TrimStart('\uFEFF'));
 static int Owner(JsonElement value){
  if(value.ValueKind!=JsonValueKind.Object||!value.TryGetProperty("slot",out var s)||!s.TryGetInt32(out var slot)||slot is <0 or >9)throw new InvalidDataException("攻略进度未明确记录角色槽，未猜测归属");
  if(!value.TryGetProperty("guideId",out var g)||g.ValueKind!=JsonValueKind.String||!value.TryGetProperty("moduleId",out var m)||m.ValueKind!=JsonValueKind.String)throw new InvalidDataException("攻略进度缺少攻略或模块标识");
  return slot;
 }
 public static byte[] Extract(Dictionary<string,byte[]> files,int slot){
  if(files.TryGetValue(Slots,out var indexed)){
   using var doc=Parse(indexed);
   if(doc.RootElement.ValueKind!=JsonValueKind.Object)throw new InvalidDataException("快照攻略角色索引无效");
   if(doc.RootElement.TryGetProperty(slot.ToString(),out var own)){
    if(Owner(own)!=slot)throw new InvalidDataException("快照攻略槽位与角色不匹配");
    return Encoding.UTF8.GetBytes(own.GetRawText());
   }
  }
  if(files.TryGetValue(Active,out var active)){
   using var doc=Parse(active);if(Owner(doc.RootElement)==slot)return Encoding.UTF8.GetBytes(doc.RootElement.GetRawText());
  }
  throw new InvalidDataException("快照没有目标角色的攻略进度，未覆盖游戏存档或其他角色进度");
 }
 public static CharacterGuideMerge Merge(Dictionary<string,byte[]> current,byte[] target,int slot){
  using var targetDoc=Parse(target);if(Owner(targetDoc.RootElement)!=slot)throw new InvalidDataException("目标攻略槽位不匹配");
  var records=new Dictionary<string,string>();
  if(current.TryGetValue(Slots,out var bytes)){
   using var doc=Parse(bytes);if(doc.RootElement.ValueKind!=JsonValueKind.Object)throw new InvalidDataException("当前攻略索引损坏，未恢复");
   foreach(var row in doc.RootElement.EnumerateObject()){
    if(!int.TryParse(row.Name,out var i)||i is <0 or >9||Owner(row.Value)!=i||!records.TryAdd(row.Name,row.Value.GetRawText()))throw new InvalidDataException("当前攻略角色索引归属错误或重复");
   }
  }
  // Preserve a current character even when its old installation has no slots index yet.
  if(current.TryGetValue(Active,out var active)){
   using var doc=Parse(active);var activeSlot=Owner(doc.RootElement);records.TryAdd(activeSlot.ToString(),doc.RootElement.GetRawText());
  }
  var others=records.Where(p=>p.Key!=slot.ToString()).ToDictionary(p=>p.Key,p=>p.Value);
  records[slot.ToString()]=targetDoc.RootElement.GetRawText();
  var merged="{"+string.Join(",",records.Select(p=>JsonSerializer.Serialize(p.Key)+":"+p.Value))+"}";
  var changes=new List<GuideChange>{new(Active,Encoding.UTF8.GetBytes(targetDoc.RootElement.GetRawText())),new(Slots,Encoding.UTF8.GetBytes(merged))};
  changes.AddRange(RuntimeCaches.Where(current.ContainsKey).Select(name=>new GuideChange(name,null)));
  using var verify=JsonDocument.Parse(merged);
  foreach(var other in others)if(verify.RootElement.GetProperty(other.Key).GetRawText()!=other.Value)throw new InvalidDataException("合并改变了其他角色攻略记录");
  return new(changes.ToArray(),others);
 }
}
