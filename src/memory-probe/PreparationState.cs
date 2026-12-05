using System.Text.Json;
static class PreparationState {
 const uint GoodsPrefix=0x40000000u;
 public static object Read(Reader r,long playerData,long player){
  try{
   var raw=r.Read(playerData+0x5f8,88);var ids=Enumerable.Range(0,22).Select(i=>BitConverter.ToUInt32(raw,i*4)).ToArray();
   var runes=BitConverter.ToUInt32(r.Read(playerData+0x6c,4));
   if(runes>999999999)throw new Exception("Rune bounds failed");
   var equip=playerData+0x2b0+0x158;
   var inventory=equip+8;var head=r.Pointer(inventory+8);var count=r.Int(inventory+0x10);
   if(count<0||count>4096)throw new Exception("Inventory bounds failed");
   var items=ReadItems(r,head,count);
   var keyInventory=ReadKeyGoods(r,equip,384);
   var storageKeyInventory=ReadStorageKeyGoods(r,playerData);
   if(!r.Read(playerData+0x5f8,88).SequenceEqual(raw)||r.Pointer(inventory+8)!=head||r.Int(inventory+0x10)!=count)throw new Exception("Equipment changed during sample");
   if(!ListStable(r,equip,keyInventory,384))throw new Exception("Key inventory changed during sample");
   var effects=r.Read(playerData+0x1b8,13*16);var effectIds=Enumerable.Range(0,13).Select(i=>BitConverter.ToUInt32(effects,i*16)).Where(x=>x!=0&&x!=uint.MaxValue).ToArray();var ctrl=r.Pointer(player+0x58);var weightType=r.Int(ctrl+0x18c);var effectiveEndurance=r.Int(playerData+0x290);var rightSlot=r.Int(playerData+0x2b0+0x6c+8+8);var attributes=r.Read(playerData+0x298,20);var effectiveStats=new{strength=BitConverter.ToInt32(attributes,0),dexterity=BitConverter.ToInt32(attributes,4),intelligence=BitConverter.ToInt32(attributes,8),faith=BitConverter.ToInt32(attributes,12),arcane=BitConverter.ToInt32(attributes,16)};var armStyle=r.Int(playerData+0x2b0+0x6c+8);return new{known=true,runes,equipmentIds=ids,inventory=items,keyInventory,storageKeyInventory,effectIds,weightType,effectiveEndurance,rightSlot,armStyle,effectiveStats};
  }catch(Exception e){return new{known=false,reason=e.Message};}
 }
 static List<object> ReadItems(Reader r,long head,int count){
  var items=new List<object>();
  if(count<=0)return items;
  var rows=r.Read(head,count*24);
  return ItemsFromRows(rows,count);
 }
 internal static List<object> ItemsFromRows(byte[] rows,int count){
  var items=new List<object>();
  for(var i=0;i<count;i++){
   var id=BitConverter.ToUInt32(rows,i*24+4);var quantity=BitConverter.ToUInt32(rows,i*24+8);
   if(id!=uint.MaxValue&&id!=0&&quantity>0&&quantity<=9999)items.Add(new{id,quantity});
  }
  return items;
 }
 static object ReadKeyGoods(Reader r,long equip,int hardCap){
  try{
   var cap=r.Int(equip+0x1C);var count=r.Int(equip+0x28);
   if(cap<0||cap>hardCap||count<0||count>cap)throw new Exception("Key inventory bounds failed");
   long head=0;if(count>0)head=r.Pointer(equip+0x20);
   var items=ReadItems(r,head,count);
   return new{known=true,items,cap,count};
  }catch(Exception e){return new{known=false,reason=e.Message};}
 }
 static object ReadStorageKeyGoods(Reader r,long playerData){
  try{
   var storage=r.Pointer(playerData+0x8D0);
   return ReadKeyGoods(r,storage,128);
  }catch(Exception e){return new{known=false,reason=e.Message};}
 }
 static bool ListStable(Reader r,long equip,object keyInventory,int hardCap){
  // Re-read only when the first pass was known; a failed first pass stays unknown rather than failing the whole preparation sample.
  var json=JsonSerializer.SerializeToElement(keyInventory);
  if(!json.TryGetProperty("known",out var known)||known.ValueKind!=JsonValueKind.True)return true;
  var cap=json.GetProperty("cap").GetInt32();var count=json.GetProperty("count").GetInt32();
  return r.Int(equip+0x1C)==cap&&r.Int(equip+0x28)==count&&(count==0||r.Pointer(equip+0x20)!=0);
 }
 public static void Tests(){
  var rows=new byte[48];
  BitConverter.GetBytes(0x40000000u+9422u).CopyTo(rows,4);BitConverter.GetBytes(1u).CopyTo(rows,8);
  BitConverter.GetBytes(uint.MaxValue).CopyTo(rows,28);BitConverter.GetBytes(1u).CopyTo(rows,32);
  var items=ItemsFromRows(rows,2);
  if(items.Count!=1)throw new Exception("Empty key row was kept");
  var id=JsonSerializer.SerializeToElement(items[0]).GetProperty("id").GetUInt32();
  var qty=JsonSerializer.SerializeToElement(items[0]).GetProperty("quantity").GetUInt32();
  if(id!=(GoodsPrefix|9422)||qty!=1)throw new Exception("9422 quantity/encoding mismatch");
 }
}
