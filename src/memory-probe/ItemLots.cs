using System.Text;

// Layout sources: archived erd-tools-cpp Util/ParamEditor.h, param/defs/ITEMLOT_PARAM_ST.h;
// table slot: archived TGA Param Mods/Params/ItemLotParam_map.xml. Read only, bounded,
// with runtime name/type/stride and singleton stability checks before accepting results.
static class ItemLots {
 public static object Capture(Reader r,long global,bool enemy=false){
  var root=r.Pointer(global);var slot=enemy?0x628:0x670;var expected=enemy?"ItemLotParam_enemy":"ItemLotParam_map";var cap=r.Pointer(root+slot);
  var name=Encoding.Unicode.GetString(r.Read(r.Pointer(cap+0x18),(expected.Length+1)*2)).TrimEnd('\0');
  if(name!=expected)throw new Exception("Item lot table name mismatch: "+name);
  var info=r.Pointer(cap+0x80);var param=r.Pointer(info+0x80);var header=r.Read(param,64);
  var count=BitConverter.ToUInt16(header,10);var typeOffset=BitConverter.ToInt64(header,16);
  if(count<2||typeOffset<64||typeOffset>32*1024*1024)throw new Exception("Invalid item lot header");
  var type=Encoding.ASCII.GetString(r.Read(param+typeOffset,17)).TrimEnd('\0');
  if(type!="ITEMLOT_PARAM_ST")throw new Exception("Item lot type mismatch: "+type);
  var table=r.Read(param+64,count*24);var rows=new List<object>();
  var first=BitConverter.ToInt64(table,8);var second=BitConverter.ToInt64(table,32);
  if(second-first!=152)throw new Exception("Item lot stride mismatch");
  var seen=new HashSet<int>();
  for(var i=0;i<count;i++){
   var id=BitConverter.ToInt32(table,i*24);var offset=BitConverter.ToInt64(table,i*24+8);
   if(!seen.Add(id)||offset<64+count*24||offset>typeOffset-152)throw new Exception("Invalid item lot row");
   var row=r.Read(param+offset,152);var items=new List<object>();var totalPoints=0;
   for(var j=0;j<8;j++){
    var itemId=BitConverter.ToInt32(row,j*4);var category=BitConverter.ToInt32(row,32+j*4);
    var chance=BitConverter.ToUInt16(row,64+j*2);var flag=BitConverter.ToUInt32(row,96+j*4);
    totalPoints+=chance;
    if(itemId>0&&chance>0)items.Add(new{itemId,category,points=chance,quantity=row[138+j],itemFlag=flag});
   }
   rows.Add(new{id,flag=BitConverter.ToUInt32(row,128),totalPoints,items});
  }
  if(r.Pointer(global)!=root||r.Pointer(root+slot)!=cap||r.Pointer(cap+0x80)!=info||r.Pointer(info+0x80)!=param)throw new Exception("Item lot roots changed");
  return new{name,type,count,rowSize=152,rows};
 }
}
