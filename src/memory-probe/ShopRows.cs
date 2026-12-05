using System.Text;

// Layout sources: archived erd-tools-cpp Util/ParamEditor.h, param/defs/SHOP_LINEUP_PARAM.h;
// table slot: archived TGA Param Mods/Params/ShopLineupParam.xml. Read only, bounded,
// with runtime name/type/stride and singleton stability checks before accepting results.
static class ShopRows {
 public static object Capture(Reader r,long global){
  var root=r.Pointer(global);var cap=r.Pointer(root+0x820);
  var name=Encoding.Unicode.GetString(r.Read(r.Pointer(cap+0x18),32)).TrimEnd('\0');
  if(name!="ShopLineupParam")throw new Exception("Item lot table name mismatch: "+name);
  var info=r.Pointer(cap+0x80);var param=r.Pointer(info+0x80);var header=r.Read(param,64);
  var count=BitConverter.ToUInt16(header,10);var typeOffset=BitConverter.ToInt64(header,16);
  if(count<2||typeOffset<64||typeOffset>32*1024*1024)throw new Exception("Invalid item lot header");
  var type=Encoding.ASCII.GetString(r.Read(param+typeOffset,18)).TrimEnd('\0');
  if(type!="SHOP_LINEUP_PARAM")throw new Exception("Item lot type mismatch: "+type);
  var table=r.Read(param+64,count*24);var rows=new List<object>();
  var first=BitConverter.ToInt64(table,8);var second=BitConverter.ToInt64(table,32);
  if(second-first!=52)throw new Exception("Item lot stride mismatch");
  var seen=new HashSet<int>();
  for(var i=0;i<count;i++){
   var id=BitConverter.ToInt32(table,i*24);var offset=BitConverter.ToInt64(table,i*24+8);
   if(!seen.Add(id)||offset<64+count*24||offset>typeOffset-52)throw new Exception("Invalid item lot row");
   var row=r.Read(param+offset,52); rows.Add(new{id,equipId=BitConverter.ToInt32(row,0),price=BitConverter.ToInt32(row,4),stockFlag=BitConverter.ToUInt32(row,12),releaseFlag=BitConverter.ToUInt32(row,16),quantity=BitConverter.ToInt16(row,20),equipType=row[23],setNum=BitConverter.ToUInt16(row,26)});
  }
  if(r.Pointer(global)!=root||r.Pointer(root+0x820)!=cap||r.Pointer(cap+0x80)!=info||r.Pointer(info+0x80)!=param)throw new Exception("Item lot roots changed");
  return new{name,type,count,rowSize=52,rows};
 }
}


